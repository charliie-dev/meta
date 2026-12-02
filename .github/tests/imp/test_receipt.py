import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_LIB = Path(__file__).resolve().parents[3] / ".mise" / "tasks" / "lib"
_spec = importlib.util.spec_from_file_location("imp_receipt", _LIB / "imp-receipt.py")
imp_receipt = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = imp_receipt
_spec.loader.exec_module(imp_receipt)
imp_check = imp_receipt.imp

TOML = """[[tests]]
glob = "tests/*.sh"
regex = '^# test: (.+)$'
run = "bash {file} {name}"
"""

# A test file whose named case exits with the code stored in tests/<name>.code.
RUNNER = """# test: alpha
# test: beta.v2
# test: slow
case "$1" in slow) sleep 5 ;; esac
exit "$(cat "tests/$1.code" 2>/dev/null || echo 0)"
"""


def contract(cid, tests=(), covers=(), title="A Contract holds"):
    lines = ["---", f"id: {cid}", f"tests: [{', '.join(tests)}]"]
    if covers:
        lines.append(f"covers: [{', '.join(covers)}]")
    return "\n".join([*lines, "---", "", f"# {title}", "", "body", ""])


def call(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = imp_receipt.main(list(argv))
    return code, out.getvalue(), err.getvalue()


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "repo"
        (self.root / "docs" / "contract").mkdir(parents=True)
        (self.root / "src").mkdir()
        (self.root / "tests").mkdir()
        (self.root / ".imp.toml").write_text(TOML)
        (self.root / "src" / "a.py").write_text("A = 1\n")
        (self.root / "src" / "b.py").write_text("B = 1\n")
        (self.root / "tests" / "cases.sh").write_text(RUNNER)
        self.receipts = Path(tmp.name).resolve() / "receipts"
        env = mock.patch.dict(os.environ, {"IMP_RECEIPTS_DIR": str(self.receipts)})
        env.start()
        self.addCleanup(env.stop)
        # imp-receipt.py writes test output to the real stderr fd; keep the runner quiet.
        self.cwd = os.getcwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, self.cwd)

    def write(self, cid, **kw):
        (self.root / "docs" / "contract" / f"{cid}.md").write_text(contract(cid, **kw))

    def r(self, *argv):
        return call("--root", str(self.root), *argv)


class ValidateTest(Base):
    def errors(self):
        return imp_check.validate(self.root, imp_check.load_config(self.root))

    def test_covers_glob_must_match_a_file(self):
        self.write("c1", tests=["alpha"], covers=["src/*.py", "lib/**"])
        self.assertEqual(self.errors(), ["docs/contract/c1.md: covers glob matches no file: lib/**"])

    def test_covered_contract_tests_need_a_run_template(self):
        (self.root / ".imp.toml").write_text(TOML.replace('run = "bash {file} {name}"\n', ""))
        self.write("c1", tests=["alpha"], covers=["src/a.py"])
        self.write("c2", tests=["alpha"])  # no covers: run is not required
        self.assertEqual(self.errors(), ["docs/contract/c1.md: test alpha has no run template in .imp.toml"])

    def test_covers_glob_must_stay_inside_the_repo(self):
        self.write("c1", covers=["../x"])
        self.assertEqual(self.errors(), ["docs/contract/c1.md: covers glob must stay inside the repo: '../x'"])

    def test_run_template_placeholders(self):
        for bad, msg in (('run = "x {path}"', "unknown placeholder"), ('run = ""', "non-empty"),
                         ('run = "x {"', "Single '{'")):
            with self.subTest(bad=bad):
                text = TOML.replace('run = "bash {file} {name}"', bad)
                with self.assertRaisesRegex(imp_check.ImpError, msg):
                    imp_check.parse_config(text, "t")
        cfg = imp_check.parse_config(TOML.replace("{name}", "{name_re} {{literal}}"), "t")
        self.assertEqual(cfg.tests[0].run, "bash {file} {name_re} {{literal}}")


class CoversTest(Base):
    def test_matches_globs_own_file_and_ignores_outside_paths(self):
        self.write("c1", tests=["alpha"], covers=["src/a.py"], title="Alpha holds")
        self.write("c2", tests=["beta.v2"], covers=["src/**"])
        self.write("c3", tests=["alpha"])  # no covers: never reported
        code, out, _ = self.r("covers", "src/a.py")
        self.assertEqual(code, 0)
        self.assertEqual([c["id"] for c in json.loads(out)], ["c1", "c2"])
        self.assertEqual(json.loads(out)[0], {"id": "c1", "title": "Alpha holds", "tests": ["alpha"],
                                              "path": "docs/contract/c1.md"})
        self.assertEqual(json.loads(self.r("covers", "src/b.py")[1])[0]["id"], "c2")
        self.assertEqual(json.loads(self.r("covers", str(self.root / "docs/contract/c1.md"))[1])[0]["id"], "c1")
        self.assertEqual(json.loads(self.r("covers", "docs/contract/c3.md")[1]), [])
        self.assertEqual(json.loads(self.r("covers", "/etc/hosts", "../outside")[1]), [])

    def test_broken_contract_exits_2(self):
        (self.root / "docs" / "contract" / "bad.md").write_text("no frontmatter\n")
        code, out, err = self.r("covers", "src/a.py")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("missing frontmatter", err)


class RunVerifyTest(Base):
    def setUp(self):
        super().setUp()
        self.write("c1", tests=["alpha", "beta.v2"], covers=["src/a.py"])

    def verify(self, *ids):
        code, out, _ = self.r("verify", *(ids or ("c1",)))
        return code, json.loads(out)["missing"]

    def test_pass_records_receipt_and_verify_accepts_it(self):
        self.assertEqual(self.verify(), (1, [{"id": "c1", "title": "A Contract holds", "reason": "no receipt",
                                              "command": "mise run imp:run c1"}]))
        code, out, _ = self.r("run", "c1")
        self.assertEqual((code, out), (0, "IMP-RUN-PASS c1\n"))
        self.assertEqual(self.verify(), (0, []))
        rec = json.loads(next(self.receipts.glob("*.jsonl")).read_text().splitlines()[-1])
        self.assertEqual(rec["commands"], ["bash tests/cases.sh alpha", "bash tests/cases.sh beta.v2"])
        self.assertEqual(sorted(rec["digests"]), ["src/a.py", "tests/cases.sh"])

    def test_failing_test_fails_the_run_and_verify(self):
        (self.root / "tests" / "beta.v2.code").write_text("3")
        code, out, _ = self.r("run", "c1")
        self.assertEqual((code, out), (1, "IMP-RUN-FAIL c1\n"))
        self.assertEqual(self.verify()[1][0]["reason"], "last run failed")

    def test_edit_after_run_makes_receipt_stale(self):
        self.r("run", "c1")
        (self.root / "src" / "b.py").write_text("B = 2\n")  # not covered: still valid
        self.assertEqual(self.verify(), (0, []))
        (self.root / "src" / "a.py").write_text("A = 2\n")
        self.assertEqual(self.verify()[1][0]["reason"], "files changed since the last run: src/a.py")
        self.r("run", "c1")
        self.assertEqual(self.verify(), (0, []))

    def test_test_file_edit_new_covered_file_and_test_list_change_are_stale(self):
        self.write("c1", tests=["alpha"], covers=["src/*.py"])
        self.r("run", "c1")
        (self.root / "src" / "c.py").write_text("C = 1\n")
        self.assertIn("src/c.py", self.verify()[1][0]["reason"])
        self.r("run", "c1")
        (self.root / "tests" / "cases.sh").write_text(RUNNER + "\n")
        self.assertIn("tests/cases.sh", self.verify()[1][0]["reason"])
        self.r("run", "c1")
        self.write("c1", tests=["alpha", "beta.v2"], covers=["src/*.py"])
        self.assertEqual(self.verify()[1][0]["reason"], "tests or run commands changed since the last run")

    def test_run_template_change_is_stale(self):
        self.r("run", "c1")
        (self.root / ".imp.toml").write_text(TOML.replace("bash {file}", "bash -e {file}"))
        self.assertEqual(self.verify()[1][0]["reason"], "tests or run commands changed since the last run")

    def test_no_tests_and_unknown_contracts_need_no_receipt(self):
        self.write("c0", covers=["src/a.py"])
        self.assertEqual(self.verify("c0", "gone"), (0, []))
        self.assertEqual(self.r("run", "c0")[1], "IMP-RUN-PASS c0\n")
        self.assertEqual(self.r("run", "gone")[:2], (1, "IMP-RUN-FAIL gone\n"))

    def test_timeout_kills_the_test_and_fails(self):
        self.write("c1", tests=["slow"], covers=["src/a.py"])
        with mock.patch.dict(os.environ, {"IMP_RUN_TIMEOUT": "0.5"}):
            code, out, _ = self.r("run", "c1")
        self.assertEqual((code, out), (1, "IMP-RUN-FAIL c1\n"))
        rec = json.loads(next(self.receipts.glob("*.jsonl")).read_text().splitlines()[-1])
        self.assertTrue(rec["results"][0]["timed_out"])
        self.assertLess(rec["results"][0]["seconds"], 4)

    def test_name_is_shell_quoted_and_name_re_is_anchored(self):
        (self.root / ".imp.toml").write_text(TOML.replace("{name}", "{name_re}"))
        self.r("run", "c1")
        rec = json.loads(next(self.receipts.glob("*.jsonl")).read_text().splitlines()[-1])
        self.assertEqual(rec["commands"][1], "bash tests/cases.sh '^beta\\.v2$'")
        self.assertEqual(imp_receipt.ere_anchor("a (b)$"), "^a \\(b\\)\\$$")

    def test_receipts_symlink_and_fifo_are_refused(self):
        self.receipts.mkdir()
        target = self.root / "elsewhere.jsonl"
        target.write_text("")
        path = imp_receipt.receipts_path(self.root)
        path.symlink_to(target)
        code, _, _ = self.r("run", "c1")
        self.assertEqual(code, 2)
        self.assertEqual(target.read_text(), "")
        self.assertEqual(self.r("verify", "c1")[0], 2)
        path.unlink()
        os.mkfifo(path)
        self.assertEqual(self.r("run", "c1")[0], 2)
        self.assertEqual(self.r("verify", "c1")[0], 2)

    def test_atoms_run_end_to_end(self):
        atoms = _LIB.parent / "imp"
        for name in ("covers", "run", "verify"):
            self.assertTrue(os.access(atoms / name, os.X_OK), name)
        # The atoms run the lib through uv; here the lib runs directly the same way.
        r = subprocess.run([sys.executable, "-I", str(_LIB / "imp-receipt.py"), "--root", str(self.root),
                            "run", "c1"], check=False, capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stdout), (0, "IMP-RUN-PASS c1\n"))


if __name__ == "__main__":
    unittest.main()
