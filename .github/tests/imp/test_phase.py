import contextlib
import importlib.util
import io
import sys
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "imp_check", Path(__file__).resolve().parents[3] / ".mise" / "tasks" / "lib" / "imp-check.py"
)
imp_check = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = imp_check
_spec.loader.exec_module(imp_check)
ImpError = imp_check.ImpError
Config = imp_check.Config
phase_errors = imp_check.phase_errors
base_config = imp_check.base_config
_glob_match = imp_check._glob_match

_ENV = {
    **os.environ,
    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com",
}


EMPTY_TESTS = "docs/contract/a.md: tests is empty but this PR changes code"


def contract(cid, extra=""):
    return f"---\nid: {cid}\ntests: []\n{extra}---\n# {cid}\n"


class GlobTest(unittest.TestCase):
    def test_patterns(self):
        self.assertTrue(_glob_match("docs/**", "docs/a.md"))
        self.assertTrue(_glob_match("docs/**", "docs/contract/a.md"))
        self.assertFalse(_glob_match("docs/**", "src/docs/a.md"))
        self.assertTrue(_glob_match("*.md", "README.md"))
        self.assertTrue(_glob_match("*.md", "sub/dir/README.md"))
        self.assertFalse(_glob_match("*.md", "a.go"))
        self.assertTrue(_glob_match(".github/**", ".github/workflows/ci.yml"))
        self.assertTrue(_glob_match("scripts/imp-check.py", "scripts/imp-check.py"))
        self.assertFalse(_glob_match("scripts/imp-check.py", "scripts/other.py"))
        self.assertFalse(_glob_match("src/*.go", "src/a/b.go"))
        self.assertTrue(_glob_match("a/**/**/b", "a/x/y/b"))

    def test_repeated_double_star_is_fast(self):
        start = time.monotonic()
        self.assertFalse(_glob_match("**/" * 30 + "x", "a/" * 40 + "y"))
        self.assertFalse(_glob_match("a" + "**" * 30 + "x", "a" * 60 + "y"))
        self.assertLess(time.monotonic() - start, 1)


class PhaseTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.git("init", "-q")
        self.write("README.md", "base\n")

    def git(self, *args):
        subprocess.run(
            ["git", "-C", str(self.root), "-c", "commit.gpgsign=false", *args],
            check=True, capture_output=True, env=_ENV,
        )

    def write(self, rel, text):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    def commit(self, msg):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", msg)

    def base(self):
        # A branch, not a tag: `git tag` follows the developer's tag.gpgSign setting.
        self.commit("base")
        self.git("branch", "base")

    def errs(self):
        self.commit("change")
        return phase_errors(self.root, Config(), "base")

    def test_contract_only_diff_allows_empty_tests(self):
        self.base()
        self.write("docs/contract/a.md", contract("a"))
        self.assertEqual(self.errs(), [])

    def test_code_change_requires_tests(self):
        self.base()
        self.write("docs/contract/a.md", contract("a"))
        self.write("x.go", "package x\n")
        errs = self.errs()
        self.assertEqual(len(errs), 1)
        self.assertTrue(errs[0].startswith("docs/contract/a.md"))

    def test_owner_entry_exempt(self):
        self.base()
        self.write("docs/contract/a.md", contract("a", "owner: upstream\n"))
        self.write("x.go", "package x\n")
        self.assertEqual(self.errs(), [])

    def test_base_without_config_has_no_phase_rules(self):
        self.base()
        self.write(".imp.toml", "approvals = 0\n")
        self.commit("init")
        self.assertIsNone(base_config(self.root, "base"))

    def test_phase_rules_come_from_base(self):
        self.write(".imp.toml", "approvals = 0\n")
        self.base()
        self.write(".imp.toml", 'approvals = 0\n[phase]\nignore = ["**"]\n')
        self.write("docs/contract/a.md", contract("a"))
        self.write("x.go", "package x\n")
        self.commit("change")
        cfg = base_config(self.root, "base")
        self.assertEqual(len(phase_errors(self.root, cfg, "base")), 1)

    def test_test_patterns_come_from_base(self):
        strict = '[[tests]]\nglob = "*_test.go"\nregex = \'^func (Test\\w+)\'\n'
        self.write(".imp.toml", "approvals = 0\n" + strict)
        self.write("a_test.go", "func TestReal(t *T) {}\n")
        self.base()
        self.write(".imp.toml", "approvals = 0\n" + strict.replace("^func (Test\\w+)", "(.+)"))
        self.write("docs/contract/a.md", "---\nid: a\ntests: [Fake]\n---\n# a\n")
        self.write("a_test.go", "func TestReal(t *T) {}\nFake\n")
        self.commit("loosen")
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(imp_check.main(["--root", str(self.root)]), 0)
            self.assertEqual(imp_check.main(["--root", str(self.root), "--base", "base"]), 1)
        self.assertIn("Fake", err.getvalue())

    def cli(self):
        """Commits the PR, then runs the checker with --base as CI does: (exit code, stderr)."""
        self.commit("change")
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
            code = imp_check.main(["--root", str(self.root), "--base", "base"])
        return code, err.getvalue()

    def test_cli_pr_config_cannot_loosen_phase_rules(self):
        self.write(".imp.toml", "approvals = 0\n")
        self.base()
        self.write(".imp.toml", 'approvals = 0\n[phase]\nignore = ["**"]\n')
        self.write("docs/contract/a.md", contract("a"))
        self.write("x.go", "package x\n")
        code, err = self.cli()
        self.assertEqual(code, 1)
        self.assertIn(EMPTY_TESTS, err)

    def test_cli_base_config_judges_even_when_pr_config_is_stricter(self):
        self.write(".imp.toml", 'approvals = 0\n[phase]\nignore = ["**"]\n')
        self.base()
        self.write(".imp.toml", "approvals = 0\n")
        self.write("docs/contract/a.md", contract("a"))
        self.write("x.go", "package x\n")
        self.assertEqual(self.cli(), (0, ""))

    def test_cli_contract_only_pr_keeps_empty_tests(self):
        self.write(".imp.toml", "approvals = 0\n")
        self.base()
        self.write("docs/contract/a.md", contract("a"))
        self.assertEqual(self.cli(), (0, ""))

    def test_cli_code_with_ownerless_empty_contract_fails(self):
        self.write(".imp.toml", "approvals = 0\n")
        self.base()
        self.write("docs/contract/a.md", contract("a"))
        self.write("x.go", "package x\n")
        code, err = self.cli()
        self.assertEqual(code, 1)
        self.assertEqual(err.strip(), EMPTY_TESTS)

    def test_cli_code_with_owned_empty_contract_passes(self):
        self.write(".imp.toml", "approvals = 0\n")
        self.base()
        self.write("docs/contract/a.md", contract("a", "owner: upstream\n"))
        self.write("x.go", "package x\n")
        self.assertEqual(self.cli(), (0, ""))

    def test_checker_and_config_changes_count_as_code(self):
        self.base()
        self.write(".imp.toml", "approvals = 0\n")
        self.write("scripts/imp-check.py", "#\n")
        self.write("docs/contract/a.md", contract("a"))
        self.assertEqual(len(self.errs()), 1)

    def test_option_like_base_rejected(self):
        self.base()
        for fn in (lambda: base_config(self.root, "--output=x"),
                   lambda: phase_errors(self.root, Config(), "--output=x")):
            with self.assertRaises(ImpError):
                fn()

    def test_unchanged_contract_not_checked(self):
        self.write("docs/contract/a.md", contract("a"))
        self.base()
        self.write("x.go", "package x\n")
        self.assertEqual(self.errs(), [])

    def test_deleted_contract_ignored(self):
        self.write("docs/contract/a.md", contract("a"))
        self.base()
        (self.root / "docs/contract/a.md").unlink()
        self.write("x.go", "package x\n")
        self.assertEqual(self.errs(), [])

    def test_behaviors_file_not_a_contract(self):
        self.base()
        self.write("docs/contract/behaviors.md", "## g\n- `x`: y\n")
        self.write("x.go", "package x\n")
        self.assertEqual(self.errs(), [])

    def test_unparsable_changed_contract_is_error_line(self):
        self.base()
        self.write("docs/contract/a.md", "no frontmatter\n")
        self.write("x.go", "package x\n")
        errs = self.errs()
        self.assertEqual(len(errs), 1)
        self.assertTrue(errs[0].startswith("docs/contract/a.md"))

    def test_non_ascii_doc_path_is_ignored(self):
        self.base()
        self.write("docs/設計.md", "x\n")
        self.write("docs/contract/a.md", contract("a"))
        self.assertEqual(self.errs(), [])

    def test_bad_base_fails(self):
        self.base()
        with self.assertRaises(ImpError):
            phase_errors(self.root, Config(), "no-such-ref")


if __name__ == "__main__":
    unittest.main()
