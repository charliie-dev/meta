import importlib.util
import pathlib
import unittest

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "license-inventory.py"
spec = importlib.util.spec_from_file_location("license_inventory", SCRIPT)
inventory = importlib.util.module_from_spec(spec)
spec.loader.exec_module(inventory)

DENY = {"GPL-2.0-only", "SSPL-1.0"}


class AllowedTests(unittest.TestCase):
    def test_single_licenses(self):
        self.assertTrue(inventory.allowed("MIT", DENY))
        self.assertFalse(inventory.allowed("GPL-2.0-only", DENY))
        self.assertTrue(inventory.allowed("GPL-2.0-or-later", DENY))

    def test_deprecated_bare_id_counts_as_only(self):
        self.assertFalse(inventory.allowed("GPL-2.0", DENY))
        self.assertFalse(inventory.allowed("MIT AND GPL-2.0", DENY))
        self.assertTrue(inventory.allowed("GPL-2.0+", DENY))
        self.assertTrue(inventory.allowed("GPL-3.0", DENY))

    def test_identifiers_match_without_regard_to_case(self):
        self.assertFalse(inventory.allowed("MIT AND sspl-1.0", DENY))
        self.assertFalse(inventory.allowed("gpl-2.0", DENY))
        self.assertFalse(inventory.allowed("MIT", {"mit"}))
        self.assertTrue(inventory.allowed("gpl-2.0-or-later", DENY))

    def test_deprecated_with_exception_ids_match_their_replacement(self):
        deny = {"GPL-2.0-only", "GPL-3.0-only"}
        pairs = {
            "GPL-2.0-with-autoconf-exception": "GPL-2.0-only WITH Autoconf-exception-2.0",
            "GPL-2.0-with-bison-exception": "GPL-2.0-only WITH Bison-exception-2.2",
            "GPL-2.0-with-classpath-exception": "GPL-2.0-only WITH Classpath-exception-2.0",
            "GPL-2.0-with-font-exception": "GPL-2.0-only WITH Font-exception-2.0",
            "GPL-2.0-with-GCC-exception": "GPL-2.0-only WITH GCC-exception-2.0",
            "GPL-3.0-with-autoconf-exception": "GPL-3.0-only WITH Autoconf-exception-3.0",
            "GPL-3.0-with-GCC-exception": "GPL-3.0-only WITH GCC-exception-3.1",
        }
        self.assertEqual(set(pairs), {k for k in pairs if k.casefold() in inventory.DEPRECATED_WITH})
        for deprecated, replacement in pairs.items():
            self.assertFalse(inventory.allowed(deprecated, deny), deprecated)
            self.assertEqual(inventory.allowed(deprecated, deny), inventory.allowed(replacement, deny))
            self.assertTrue(inventory.allowed(deprecated, {"MIT"}), deprecated)

    def test_unknown_values_are_not_denied(self):
        for value in ("", "NOASSERTION", "LicenseRef-NVIDIA-Proprietary", None):
            self.assertTrue(inventory.allowed(value, DENY), value)

    def test_or_passes_when_any_operand_is_allowed(self):
        self.assertTrue(inventory.allowed("MIT OR GPL-2.0-only", DENY))
        self.assertTrue(inventory.allowed("(GPL-2.0-only OR Apache-2.0)", DENY))
        self.assertFalse(inventory.allowed("GPL-2.0-only OR SSPL-1.0", DENY))

    def test_and_fails_when_any_operand_is_denied(self):
        self.assertFalse(inventory.allowed("MIT AND GPL-2.0-only", DENY))
        self.assertTrue(inventory.allowed("MIT AND Apache-2.0 AND BSD-3-Clause", DENY))

    def test_precedence_and_parentheses(self):
        # AND binds tighter than OR: MIT OR (GPL AND SSPL) -> allowed via MIT.
        self.assertTrue(inventory.allowed("MIT OR GPL-2.0-only AND SSPL-1.0", DENY))
        self.assertFalse(inventory.allowed("(MIT OR GPL-2.0-only) AND SSPL-1.0", DENY))

    def test_with_exception_follows_base_license(self):
        self.assertFalse(inventory.allowed("GPL-2.0-only WITH Classpath-exception-2.0", DENY))
        self.assertTrue(inventory.allowed("Apache-2.0 WITH LLVM-exception", DENY))

    def test_truncated_expression_does_not_raise(self):
        self.assertTrue(inventory.allowed("MIT AND", DENY))


class ParseListTests(unittest.TestCase):
    def test_trims_and_drops_empty(self):
        self.assertEqual(inventory.parse_list(" A, B ,,C "), {"A", "B", "C"})


class ListRepositoriesTests(unittest.TestCase):
    def test_lists_only_public_non_archived_non_fork_repositories_of_owner(self):
        def repo(name, owner="me", **flags):
            return {"name": name, "owner": {"login": owner}, **flags}

        pages = [
            [repo("b"), repo("archived", archived=True), repo("fork", fork=True)],
            [repo("secret", private=True), repo("other", owner="someone"), repo("a")],
        ]
        calls = []

        def fake_gh_json(path, paginate=False):
            calls.append((path, paginate))
            return pages, None

        original = inventory.gh_json
        inventory.gh_json = fake_gh_json
        try:
            self.assertEqual(inventory.list_repositories("me"), ["a", "b"])
        finally:
            inventory.gh_json = original
        self.assertEqual(calls, [("/users/me/repos?type=owner&per_page=100", True)])

    def test_listing_failure_exits(self):
        original = inventory.gh_json
        inventory.gh_json = lambda path, paginate=False: (None, "HTTP 404")
        try:
            with self.assertRaises(SystemExit):
                inventory.list_repositories("me")
        finally:
            inventory.gh_json = original


if __name__ == "__main__":
    unittest.main()
