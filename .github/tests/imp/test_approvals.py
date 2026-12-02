import contextlib
import importlib.util
import sys
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

_LIB = Path(__file__).resolve().parents[3] / ".mise" / "tasks" / "lib"
_spec = importlib.util.spec_from_file_location("imp_approvals", _LIB / "imp-approvals.py")
approvals = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = approvals
_spec.loader.exec_module(approvals)
count_approvals = approvals.count_approvals
required_approvals = approvals.required_approvals
earliest_approval_oid = approvals.earliest_approval_oid
contract_diff = approvals.contract_diff

_ENV = {
    **os.environ,
    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com",
}


def rv(login, state, n, bot=False, oid="c", association="MEMBER"):
    return {
        "user": {"login": login, "type": "Bot" if bot else "User"},
        "author_association": association,
        "state": state,
        "commit_id": f"{oid}{n}",
        "submitted_at": f"2026-01-01T00:00:{n:02d}Z",
    }


class CountTest(unittest.TestCase):
    def test_latest_non_comment_review_wins(self):
        reviews = [rv("a", "APPROVED", 1), rv("a", "CHANGES_REQUESTED", 2), rv("a", "COMMENTED", 3),
                   rv("b", "APPROVED", 1), rv("bot", "APPROVED", 1, bot=True)]
        self.assertEqual(count_approvals(reviews), 1)

    def test_dismissed_cancels_approval(self):
        self.assertEqual(count_approvals([rv("a", "APPROVED", 1), rv("a", "DISMISSED", 2)]), 0)

    def test_order_by_submitted_at_not_list_order(self):
        self.assertEqual(count_approvals([rv("a", "CHANGES_REQUESTED", 2), rv("a", "APPROVED", 1)]), 0)

    def test_list_order_without_timestamps(self):
        reviews = [{"user": {"login": "a", "type": "User"}, "author_association": "MEMBER", "state": s} for s in ("CHANGES_REQUESTED", "APPROVED")]
        self.assertEqual(count_approvals(reviews), 1)


class AssociationTest(unittest.TestCase):
    def test_reviewer_without_write_access_not_counted(self):
        reviews = [rv("a", "APPROVED", 1), rv("b", "APPROVED", 2, association="NONE"),
                   rv("c", "APPROVED", 3, association="CONTRIBUTOR"),
                   rv("d", "APPROVED", 4, association="COLLABORATOR")]
        self.assertEqual(count_approvals(reviews), 2)


class RequiredTest(unittest.TestCase):
    def test_required_takes_max(self):
        rules = [{"type": "pull_request", "parameters": {"required_approving_review_count": 1,
                  "required_reviewers": [{"minimum_approvals": 2}]}}]
        self.assertEqual(required_approvals(rules, 0), 2)

    def test_required_count_alone(self):
        rules = [{"type": "pull_request", "parameters": {"required_approving_review_count": 2}}]
        self.assertEqual(required_approvals(rules, 0), 2)

    def test_required_without_pull_request_rule(self):
        self.assertEqual(required_approvals([{"type": "deletion"}], 3), 3)

    def test_minimum_raises_a_lower_rule(self):
        rules = [{"type": "pull_request", "parameters": {"required_approving_review_count": 1}}]
        self.assertEqual(required_approvals(rules, 2), 2)

    def test_rule_raises_a_lower_minimum(self):
        rules = [{"type": "pull_request", "parameters": {"required_approving_review_count": 3}}]
        self.assertEqual(required_approvals(rules, 2), 3)


class EarliestTest(unittest.TestCase):
    def test_earliest_approval(self):
        reviews = [rv("b", "APPROVED", 5), rv("bot", "APPROVED", 1, bot=True),
                   rv("a", "COMMENTED", 2), rv("a", "APPROVED", 3)]
        self.assertEqual(earliest_approval_oid(reviews), "c3")

    def test_outside_approval_not_the_baseline(self):
        reviews = [rv("x", "APPROVED", 1, association="NONE"), rv("a", "APPROVED", 2)]
        self.assertEqual(earliest_approval_oid(reviews), "c2")

    def test_none_without_approval(self):
        self.assertIsNone(earliest_approval_oid([rv("a", "COMMENTED", 1)]))


class ContractDiffTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.git("init", "-q")

    def git(self, *args):
        return subprocess.run(
            ["git", "-C", str(self.root), "-c", "commit.gpgsign=false", *args],
            check=True, capture_output=True, text=True, env=_ENV,
        ).stdout.strip()

    def commit(self, files):
        for rel, text in files.items():
            p = self.root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "c")
        return self.git("rev-parse", "HEAD")

    @staticmethod
    def doc(tests, body="must do X\n"):
        return f"---\nid: a\ntests: [{tests}]\n---\n{body}"

    def test_ignores_tests_field(self):
        c1 = self.commit({"docs/contract/a.md": self.doc("")})
        self.commit({"docs/contract/a.md": self.doc("TestA")})
        self.assertEqual(contract_diff(self.root, c1), "")

    def test_shows_obligation_change(self):
        c1 = self.commit({"docs/contract/a.md": self.doc("")})
        self.commit({"docs/contract/a.md": self.doc("", "must do Y\n")})
        out = contract_diff(self.root, c1)
        self.assertIn("--- a/docs/contract/a.md", out)
        self.assertIn("+must do Y", out)
        self.assertIn("-must do X", out)

    def test_list_item_boundaries_kept(self):
        one = "---\nid: a\ntests: []\nbehaviors: [\"x.a, x.b\"]\n---\nbody\n"
        two = "---\nid: a\ntests: [T]\nbehaviors: [x.a, x.b]\n---\nbody\n"
        self.assertNotEqual(approvals._normalize(one), approvals._normalize(two))
        self.assertEqual(approvals._normalize(two), approvals._normalize(two.replace("[T]", "[]")))

    def test_frontmatter_and_body_kept_apart(self):
        # `id` sorts after `behaviors`, so without a separator the body line reads as the last key.
        in_fm = "---\nbehaviors: [x.a]\nid: a\n---\nbody\n"
        in_body = '---\nbehaviors: [x.a]\n---\nid: "a"\nbody\n'
        self.assertNotEqual(approvals._normalize(in_fm), approvals._normalize(in_body))

    def test_reads_committed_text_not_working_tree(self):
        c1 = self.commit({"docs/contract/a.md": self.doc("")})
        self.commit({"docs/contract/a.md": self.doc("", "must do Y\n")})
        (self.root / "docs/contract/a.md").write_text(self.doc(""), encoding="utf-8")
        self.assertIn("+must do Y", contract_diff(self.root, c1))

    def test_added_and_removed_files_and_behaviors_excluded(self):
        c1 = self.commit({"docs/contract/old.md": self.doc(""), "README.md": "x"})
        self.commit({"docs/contract/new.md": self.doc(""), "docs/contract/behaviors.md": "- `b`: x\n"})
        self.git("rm", "-q", "docs/contract/old.md")
        self.git("commit", "-q", "-m", "rm")
        out = contract_diff(self.root, c1)
        self.assertIn("+must do X", out)
        self.assertIn("-must do X", out)
        self.assertNotIn("behaviors.md", out)


class GateMainTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        (self.root / ".imp.toml").write_text("approvals = 0\n")
        review = json.dumps(rv("a", "APPROVED", 1))
        self.calls = []

        def fake(*args):
            self.calls.append(args)
            if "/rules/branches/" in args[0]:
                return "[]"
            if "/contents/.imp.toml?ref=" in args[0]:
                if self.base_toml is None:
                    raise approvals.ImpError("gh api: Not Found (HTTP 404)")
                return self.base_toml
            return review + "\n"
        self.base_toml = "approvals = 2\n"
        orig, approvals._gh = approvals._gh, fake
        self.addCleanup(setattr, approvals, "_gh", orig)

    def gate(self, *extra):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = approvals.main(["gate", "o/r", "1", "dev", *extra])
        return code, json.loads(out.getvalue())

    def test_minimum_read_from_base_branch_not_working_tree(self):
        self.assertEqual(self.gate(), (1, {"approved": 1, "required": 2}))

    def test_explicit_minimum_wins(self):
        self.assertEqual(self.gate("--minimum", "1"), (0, {"approved": 1, "required": 1}))
        self.assertFalse(any("/contents/" in c[0] for c in self.calls))

    def test_base_name_encoded(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            approvals.main(["gate", "o/r", "1", "a&ref=main#x"])
        urls = [c[0] for c in self.calls]
        self.assertIn("repos/o/r/contents/.imp.toml?ref=a%26ref%3Dmain%23x", urls)
        self.assertIn("repos/o/r/rules/branches/a%26ref%3Dmain%23x", urls)

    def test_base_without_config_exits_2(self):
        self.base_toml = None
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(approvals.main(["gate", "o/r", "1", "dev"]), 2)


if __name__ == "__main__":
    unittest.main()
