import importlib.util
import sys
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
parse_frontmatter = imp_check.parse_frontmatter
load_config = imp_check.load_config


class FrontmatterTest(unittest.TestCase):
    def test_scalar_and_inline_lists(self):
        fm, body = parse_frontmatter("---\nid: a\ntests: []\nbehaviors: [x.y, x.z]\n---\n# T\n")
        self.assertEqual(fm, {"id": "a", "tests": [], "behaviors": ["x.y", "x.z"]})
        self.assertEqual(body, "# T\n")

    def test_block_list(self):
        fm, _ = parse_frontmatter("---\nid: a\ntests:\n  - TestA\n  - TestB\n---\n")
        self.assertEqual(fm["tests"], ["TestA", "TestB"])

    def test_trailing_comment_ignored(self):
        fm, _ = parse_frontmatter("---\nid: a\ntests: []   # names\n---\n")
        self.assertEqual(fm["tests"], [])

    def test_quoted_hash_and_comma_kept(self):
        fm, _ = parse_frontmatter(
            '---\nid: a\ntests: ["case, detail", "issue #90", other]  # names\n'
            'behaviors:\n  - "issue #91"  # note\n  - don\'t #x\n---\n'
        )
        self.assertEqual(fm["tests"], ["case, detail", "issue #90", "other"])
        self.assertEqual(fm["behaviors"], ["issue #91", "don't"])

    def test_double_quote_escapes_decoded(self):
        fm, _ = parse_frontmatter(
            '---\nid: a\ntests: ["rejects \\"bad\\"", "a\\\\b", \'c\\\\d\']\n'
            'behaviors:\n  - "rejects \\"bad\\""\n---\n'
        )
        self.assertEqual(fm["tests"], ['rejects "bad"', "a\\b", "c\\\\d"])
        self.assertEqual(fm["behaviors"], ['rejects "bad"'])

    def test_hash_inside_value_kept(self):
        fm, _ = parse_frontmatter("---\nid: a#b\n---\n")
        self.assertEqual(fm["id"], "a#b")

    def test_crlf_frontmatter(self):
        fm, _ = parse_frontmatter("---\r\nid: a\r\ntests: [T1]\r\n---\r\n")
        self.assertEqual(fm, {"id": "a", "tests": ["T1"]})

    def test_unsupported_form_rejected(self):
        with self.assertRaises(ImpError):
            parse_frontmatter("---\nid: a\nmeta: {k: v}\n---\n")
        with self.assertRaises(ImpError):
            parse_frontmatter("# no frontmatter\n")

    def test_duplicate_key_rejected(self):
        with self.assertRaises(ImpError):
            parse_frontmatter("---\nid: a\nid: b\n---\n")

    def test_nested_inline_list_rejected(self):
        with self.assertRaises(ImpError):
            parse_frontmatter("---\ntests: [[a], b]\n---\n")

    def test_unterminated_rejected(self):
        with self.assertRaises(ImpError):
            parse_frontmatter("---\nid: a\n")


class ConfigTest(unittest.TestCase):
    def _root(self, toml=None):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        root = Path(d.name)
        if toml is not None:
            (root / ".imp.toml").write_text(toml)
        return root

    def test_load_config(self):
        root = self._root(
            'approvals = 2\n'
            '[[tests]]\nglob = "**/*_test.go"\nregex = \'^func (Test\\w+)\'\n'
            '[[tests]]\nglob = "tests/**/*.py"\nregex = \'def (test_\\w+)\'\n'
        )
        cfg = load_config(root)
        self.assertEqual(cfg.approvals, 2)
        self.assertEqual(len(cfg.tests), 2)
        self.assertIn("docs/**", cfg.phase_ignore)

    def test_defaults(self):
        cfg = load_config(self._root(""))
        self.assertEqual(cfg.approvals, 0)
        self.assertEqual(cfg.tests, [])

    def test_phase_ignore_override(self):
        cfg = load_config(self._root('[phase]\nignore = ["x/**"]\n'))
        self.assertEqual(cfg.phase_ignore, ["x/**"])

    def test_glob_outside_root_rejected(self):
        for glob in ("/abs/**/*.go", "../up/*.go", "a/../../b/*.go"):
            with self.subTest(glob=glob), self.assertRaises(ImpError):
                load_config(self._root(f'[[tests]]\nglob = "{glob}"\nregex = \'(T)\'\n'))

    def test_regex_without_group_rejected(self):
        root = self._root('[[tests]]\nglob = "*.go"\nregex = \'^func Test\\w+\'\n')
        with self.assertRaises(ImpError):
            load_config(root)

    def test_bad_types_rejected(self):
        for toml in ('[phase]\nignore = "docs/**"\n', 'approvals = "x"\n',
                     'approvals = true\n', 'tests = "x"\n', 'phase = "x"\n',
                     '[[tests]]\nglob = 1\nregex = 2\n'):
            with self.subTest(toml=toml), self.assertRaises(ImpError):
                load_config(self._root(toml))

    def test_unreadable_config_rejected(self):
        root = self._root()
        (root / ".imp.toml").mkdir()
        with self.assertRaises(ImpError):
            load_config(root)
        root2 = self._root()
        (root2 / ".imp.toml").write_bytes(b"\xff\xfe")
        with self.assertRaises(ImpError):
            load_config(root2)

    def test_missing_config_rejected(self):
        with self.assertRaises(ImpError):
            load_config(self._root())


if __name__ == "__main__":
    unittest.main()
