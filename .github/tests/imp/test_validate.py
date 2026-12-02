import importlib.util
import sys
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "imp_check", Path(__file__).resolve().parents[3] / ".mise" / "tasks" / "lib" / "imp-check.py"
)
imp_check = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = imp_check
_spec.loader.exec_module(imp_check)
ImpError = imp_check.ImpError
load_config = imp_check.load_config
load_contracts = imp_check.load_contracts
load_behaviors = imp_check.load_behaviors
collect_test_names = imp_check.collect_test_names
validate = imp_check.validate

_ENV = {
    **os.environ,
    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com",
}

TOML = """[[tests]]
glob = "**/*_test.go"
regex = '^func (?:\\([^)]*\\) )?(Test\\w+)'
"""


class ValidateTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        (self.root / ".imp.toml").write_text(TOML)
        (self.root / "docs" / "contract").mkdir(parents=True)

    def put(self, rel, text):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    def contract(self, name, fm):
        self.put(f"docs/contract/{name}.md", f"---\n{fm}\n---\n# T\n")

    def errs(self):
        return validate(self.root, load_config(self.root))

    def test_valid_repo_has_no_errors(self):
        self.contract("a", "id: a\ntests: [TestA]\nbehaviors: [x.a]")
        self.put("x_test.go", "func TestA(t *testing.T) {}\n")
        self.put("docs/contract/behaviors.md", "## X\n\n- `x.a`：does a\n")
        self.assertEqual(self.errs(), [])

    def test_method_receiver_test_found(self):
        self.put("x_test.go", "func (s *Suite) TestM(t *testing.T) {}\n")
        self.assertIn("TestM", collect_test_names(self.root, load_config(self.root)))

    def test_missing_test_name_reported(self):
        self.contract("a", "id: a\ntests: [TestGone]")
        errs = self.errs()
        self.assertTrue(any("TestGone" in e and e.startswith("docs/contract/a.md") for e in errs))

    def test_unknown_behavior_reported(self):
        self.contract("a", "id: a\ntests: []\nbehaviors: [x.gone]")
        self.put("docs/contract/behaviors.md", "## X\n- `x.a`: a\n")
        self.assertTrue(any("x.gone" in e for e in self.errs()))

    def test_behaviors_optional(self):
        self.contract("a", "id: a\ntests: []")
        self.assertEqual(self.errs(), [])

    def test_id_must_match_filename(self):
        self.contract("b", "id: a\ntests: []")
        self.assertTrue(any("b.md" in e for e in self.errs()))

    def test_missing_id_reported(self):
        self.contract("a", "tests: []")
        self.assertTrue(any("a.md" in e and "id" in e for e in self.errs()))

    def test_scalar_tests_rejected(self):
        self.contract("a", "id: a\ntests: TestA")
        self.assertTrue(any("a.md" in e for e in self.errs()))

    def test_bad_frontmatter_does_not_hide_others(self):
        self.put("docs/contract/bad.md", "no frontmatter\n")
        self.contract("a", "id: a\ntests: [TestGone]")
        errs = self.errs()
        self.assertTrue(any("bad.md" in e for e in errs))
        self.assertTrue(any("TestGone" in e for e in errs))

    def test_subdirectory_and_behaviors_file_ignored(self):
        self.put("docs/contract/sub/z.md", "garbage")
        self.put("docs/contract/behaviors.md", "## X\n- `x.a`: a\n")
        self.contract("a", "id: a\ntests: []")
        self.assertEqual([c.id for c in load_contracts(self.root)], ["a"])

    def test_behaviors_groups_ordered_and_both_colons(self):
        self.put("docs/contract/behaviors.md", "## G1\n- `a.1`：x\n## G2\n- `a.2`: y\n")
        self.assertEqual(list(load_behaviors(self.root).items()), [("a.1", "G1"), ("a.2", "G2")])

    def test_no_behaviors_file(self):
        self.assertEqual(load_behaviors(self.root), {})

    def test_duplicate_behavior_id_rejected(self):
        self.put("docs/contract/behaviors.md", "## G\n- `a.1`: x\n- `a.1`: y\n")
        with self.assertRaises(ImpError):
            load_behaviors(self.root)

    def test_fallback_skips_dot_dirs_node_modules_vendor(self):
        for d in (".worktree/other/pkg", "node_modules/m", "vendor/v"):
            self.put(f"{d}/x_test.go", "func TestGhost(t *testing.T) {}\n")
        self.put("pkg/.hidden_test.go", "func TestHidden(t *testing.T) {}\n")
        names = collect_test_names(self.root, load_config(self.root))
        self.assertNotIn("TestGhost", names)
        self.assertIn("TestHidden", names)


class GitTestNamesTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        (self.root / ".imp.toml").write_text(TOML)
        self.git(self.root, "init", "-q")

    @staticmethod
    def git(root, *args):
        subprocess.run(["git", "-C", str(root), "-c", "commit.gpgsign=false", *args],
                       check=True, capture_output=True, env=_ENV)

    def put(self, rel, text):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    def names(self):
        return collect_test_names(self.root, load_config(self.root))

    def test_nested_worktree_test_not_found(self):
        self.put(".worktree/other/pkg/x_test.go", "func TestGhost(t *testing.T) {}\n")
        self.git(self.root / ".worktree" / "other", "init", "-q")
        self.assertNotIn("TestGhost", self.names())

    def test_tracked_and_untracked_found_ignored_not(self):
        self.put("pkg/a_test.go", "func TestTracked(t *testing.T) {}\n")
        self.git(self.root, "add", "pkg/a_test.go")
        self.put("pkg/b_test.go", "func TestNew(t *testing.T) {}\n")
        self.put(".gitignore", "gen/\n")
        self.put("gen/c_test.go", "func TestIgnored(t *testing.T) {}\n")
        names = self.names()
        self.assertIn("TestTracked", names)
        self.assertIn("TestNew", names)
        self.assertNotIn("TestIgnored", names)

    def test_dot_dir_tracked_file_found(self):
        self.put(".worktree/pkg/x_test.go", "func TestGhost(t *testing.T) {}\n")
        self.git(self.root, "add", "-f", ".worktree/pkg/x_test.go")
        self.assertIn("TestGhost", self.names())


if __name__ == "__main__":
    unittest.main()
