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


class CoversNamesTest(Base):
    """covers entries that name an entity of a file; sem is a stub that prints $STUB_ENTITIES."""

    ENTITIES = [
        {"name": "load", "type": "function", "start_line": 10, "end_line": 20, "parent_id": None},
        {"name": "Store", "type": "struct", "start_line": 30, "end_line": 35, "parent_id": None},
        {"name": "Store", "type": "impl", "start_line": 37, "end_line": 60, "parent_id": None},
        {"name": "load", "type": "function", "start_line": 40, "end_line": 50,
         "parent_id": "src/a.py::impl::Store<'t>"},
        {"name": "default", "type": "function", "start_line": 55, "end_line": 58,
         "parent_id": "src/a.py::impl::Default for Store"},
        {"name": "alpha", "type": "function", "start_line": 70, "end_line": 75, "parent_id": None},
    ]

    def setUp(self):
        super().setUp()
        (self.root / "src" / "a.py").write_text("load Store default\n")
        self.sem = self.root / "sem"
        self.sem.write_text('#!/bin/sh\nprintf "%s" "$STUB_ENTITIES"\n')
        self.sem.chmod(0o755)
        env = mock.patch.dict(os.environ, {"IMP_SEM": str(self.sem)})
        env.start()
        self.addCleanup(env.stop)
        self.stub(json.dumps(self.ENTITIES))
        self.write("file", covers=["src/a.py"])
        self.write("func", tests=["alpha"], covers=["src/a.py::load"])
        self.write("method", covers=["src/*.py::Store::load", "src/a.py::Store::default"])
        self.write("type", covers=["src/a.py::Store"])

    def stub(self, text):
        os.environ["STUB_ENTITIES"] = text
        self.addCleanup(os.environ.pop, "STUB_ENTITIES", None)

    def ids(self, *argv):
        code, out, err = self.r("covers", *argv)
        self.assertEqual(code, 0, err)
        return [c["id"] for c in json.loads(out)]

    def test_lines_list_only_what_they_touch(self):
        for lines, want in (("12", ["file", "func"]), ("20-21", ["file", "func"]), ("21-29", ["file"]),
                            ("45", ["file", "method"]), ("55-56", ["file", "method"]),
                            ("31", ["file", "type"]), ("38", ["file", "method"]), ("60", ["file"]),
                            ("1,15,31", ["file", "func", "type"]),
                            ("72", ["file", "func"])):  # a test that the Contract lists
            with self.subTest(lines):
                self.assertEqual(self.ids("--lines", lines, "src/a.py"), want)

    def test_lines_above_an_entity_and_the_header_of_its_block_are_part_of_it(self):
        text = ["use x;", "", "// Doc.", "#[inline]", "fn load() {", "}", "", "// About the block.",
                "impl<T> Store<T> {", "    #[cold]", "    fn load() {", "    }",
                "    fn other() {", "    }", "}"]
        (self.root / "src" / "a.py").write_text("\n".join(text) + "\n// Store default\n")
        block = {"parent_id": "src/a.py::impl::Store<T>@L9", "type": "function"}
        self.stub(json.dumps([
            {"name": "load", "type": "function", "start_line": 5, "end_line": 6, "parent_id": None},
            {"name": "Store<T>", "type": "impl", "start_line": 9, "end_line": 15, "parent_id": None},
            {"name": "load", "start_line": 11, "end_line": 12, **block},
            {"name": "default", "start_line": 13, "end_line": 14, **block},
        ]))
        (self.root / "docs" / "contract" / "type.md").unlink()
        self.write("other", covers=["src/a.py::Store::default"])
        for lines, want in (("1", ["file"]), ("3", ["file", "func"]), ("4", ["file", "func"]),
                            ("7", ["file"]), ("8", ["file", "method", "other"]),
                            ("9", ["file", "method", "other"]), ("13", ["file", "method", "other"]),
                            ("15", ["file"])):
            with self.subTest(lines):
                self.assertEqual(self.ids("--lines", lines, "src/a.py"), want)

    def test_the_header_and_the_fields_of_a_class_are_part_of_its_members(self):
        (self.root / "docs" / "contract" / "func.md").unlink()
        self.write("method", covers=["src/a.py::Store::load"])
        for kind in ("class", "trait", "interface"):
            self.stub(json.dumps([
                {"name": "Store", "type": kind, "start_line": 1, "end_line": 9, "parent_id": None},
                {"name": "load", "type": "function", "start_line": 5, "end_line": 6,
                 "parent_id": f"src/a.py::{kind}::Store"},
            ]))
            for lines, want in (("1", ["file", "method", "type"]), ("8", ["file", "type"])):
                with self.subTest(f"{kind} {lines}"):
                    self.assertEqual(self.ids("--lines", lines, "src/a.py"), want)

    def test_names_come_from_each_form_of_a_parent(self):
        for parent, want in (("impl::Git@L3", "Git::x"), ("impl::Gen<std::path::PathBuf>", "Gen::x"),
                             ("impl::fmt::Display for Side<'_>@L9", "Side::x"), ("type::S[T]", "S::x"),
                             ("impl::From<Vec<T>> for Json", "Json::x"), ("class::Svc", "Svc::x"),
                             ("impl::Run for &'a mut Git", "Git::x"), ("impl::dyn Git", "Git::x"),
                             ("impl::W<fn(u8) -> u8>@L3", "W::x"),
                             ("function::load", "load::x")):
            with self.subTest(parent):
                self.assertEqual(imp_check.entity_name({"name": "x", "parent_id": f"src/g.rs::{parent}"}), want)

    def test_without_lines_each_contract_of_the_file_is_listed(self):
        self.assertEqual(self.ids("src/a.py"), ["file", "func", "method", "type"])

    def test_a_name_that_sem_does_not_find_keeps_its_contract_in_the_list(self):
        self.stub(json.dumps(self.ENTITIES[1:]))
        self.assertEqual(self.ids("--lines", "21-29", "src/a.py"), ["file", "func"])
        for broken in ("", "not json", "{}"):
            with self.subTest(broken):
                self.stub(broken)
                self.assertEqual(self.ids("--lines", "25", "src/a.py"), ["file", "func", "method", "type"])

    def test_a_listed_test_without_an_entity_keeps_its_contract_in_the_list(self):
        self.stub(json.dumps([e for e in self.ENTITIES if e["name"] != "alpha"]))
        self.assertEqual(self.ids("--lines", "25", "src/a.py"), ["file"])
        with (self.root / "src" / "a.py").open("a") as f:
            f.write("proptest! { fn alpha() {} }\n")
        self.assertEqual(self.ids("--lines", "25", "src/a.py"), ["file", "func"])

    def test_a_missing_sem_lists_each_contract(self):
        os.environ["IMP_SEM"] = str(self.root / "no-sem")
        self.assertEqual(self.ids("--lines", "25", "src/a.py"), ["file", "func", "method", "type"])

    def test_invalid_lines_exit_2(self):
        for argv in (("--lines", "x", "src/a.py"), ("--lines", "5-3", "src/a.py"), ("--lines", "0", "src/a.py"),
                     ("--lines", "1", "src/a.py", "src/b.py")):
            with self.subTest(argv):
                self.assertEqual(self.r("covers", *argv)[0], 2)

    def test_check_finds_a_name_that_left_the_file(self):
        self.write("func", tests=["alpha"], covers=["src/a.py::load", "src/a.py::loa", "src/a.py::Store::gone",
                                                    "src/a.py::"])
        self.assertEqual(imp_check.validate(self.root, imp_check.load_config(self.root)), [
            "docs/contract/func.md: covers name not found in the file: src/a.py::loa",
            "docs/contract/func.md: covers name not found in the file: src/a.py::Store::gone",
            "docs/contract/func.md: covers name is empty: src/a.py::",
        ])

    def test_a_change_elsewhere_in_the_file_voids_the_receipt(self):
        self.assertEqual(self.r("run", "func")[0], 0)
        self.assertEqual(self.r("verify", "func")[0], 0)
        with (self.root / "src" / "a.py").open("a") as f:
            f.write("other\n")
        self.assertEqual(self.r("verify", "func")[0], 1)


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
