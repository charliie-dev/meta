import contextlib
import importlib.util
import sys
import io
import json
import tempfile
import unittest
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "imp_check", Path(__file__).resolve().parents[3] / ".mise" / "tasks" / "lib" / "imp-check.py"
)
imp_check = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = imp_check
_spec.loader.exec_module(imp_check)
coverage = imp_check.coverage
main = imp_check.main
load_contracts = imp_check.load_contracts
load_behaviors = imp_check.load_behaviors

TOML = """[[tests]]
glob = "**/*_test.go"
regex = '^func (Test\\w+)'
"""


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(list(argv))
    return code, out.getvalue(), err.getvalue()


class CliTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        (self.root / ".imp.toml").write_text(TOML)

    def put(self, rel, text):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    def populate(self):
        self.put("x_test.go", "func TestA(t *testing.T) {}\n")
        self.put("docs/contract/behaviors.md",
                 "## g2\n- `y.a`: y\n\n## g1\n- `x.a`: a\n- `x.b`: b\n")
        self.put("docs/contract/a.md", "---\nid: a\ntests: [TestA]\nbehaviors: [x.a]\n---\n")
        self.put("docs/contract/b.md", "---\nid: b\ntests: []\n---\n")
        self.put("docs/contract/c.md", "---\nid: c\nowner: up\nbehaviors: [y.a]\n---\n")

    def test_coverage_counts(self):
        self.populate()
        cov = coverage(load_contracts(self.root), load_behaviors(self.root))
        self.assertEqual(cov["behaviors"]["total"], 3)
        self.assertEqual(cov["behaviors"]["covered"], 1)
        self.assertEqual(cov["behaviors"]["groups"]["g1"], {"total": 2, "covered": 1})
        self.assertEqual(cov["behaviors"]["groups"]["g2"], {"total": 1, "covered": 0})
        self.assertEqual(cov["contracts"], {"total": 2, "with_tests": 1})
        self.assertEqual(cov["without_behaviors"], ["b"])

    def test_json_keeps_group_order(self):
        self.populate()
        code, out, _ = run("--root", str(self.root), "--json")
        self.assertEqual(code, 0)
        self.assertEqual(list(json.loads(out)["behaviors"]["groups"]), ["g2", "g1"])

    def test_text_output(self):
        self.populate()
        code, out, _ = run("--root", str(self.root))
        self.assertEqual(code, 0)
        self.assertIn("g1: 1/2 (50%)", out)

    def test_empty_repo_coverage(self):
        code, out, _ = run("--root", str(self.root), "--json")
        self.assertEqual(code, 0)
        cov = json.loads(out)
        self.assertEqual(cov["behaviors"]["total"], 0)
        self.assertEqual(cov["contracts"]["total"], 0)
        code, out, _ = run("--root", str(self.root))
        self.assertEqual(code, 0)
        self.assertIn("-", out)

    def test_main_returns_1_on_error(self):
        self.put("docs/contract/a.md", "---\nid: a\ntests: [TestGone]\n---\n")
        code, out, err = run("--root", str(self.root))
        self.assertEqual(code, 1)
        self.assertIn("TestGone", err)
        self.assertEqual(out, "")

    def test_missing_config_returns_1(self):
        (self.root / ".imp.toml").unlink()
        code, _, err = run("--root", str(self.root))
        self.assertEqual(code, 1)
        self.assertIn(".imp.toml", err)

    def test_bad_base_returns_1(self):
        code, _, err = run("--root", str(self.root), "--base", "nope")
        self.assertEqual(code, 1)
        self.assertTrue(err)

    def test_version_flag(self):
        (self.root / ".imp.toml").unlink()
        code, out, _ = run("--root", str(self.root), "--version")
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), imp_check.VERSION)


if __name__ == "__main__":
    unittest.main()
