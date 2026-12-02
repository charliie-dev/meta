"""Runs the imp:gate atom in a scratch repository whose origin is a local bare
repository, with stub gh and uv on PATH: gh answers the pull request and REST
queries from environment variables, and uv runs the named script with this
interpreter. git, the checker and the approvals helper are the real ones."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

_ATOM = Path(__file__).resolve().parents[3] / ".mise" / "tasks" / "imp" / "gate"
_ENV = {
    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com",
}
_REVIEW = json.dumps({
    "user": {"login": "a", "type": "User"}, "author_association": "MEMBER",
    "state": "APPROVED", "commit_id": "c", "submitted_at": "2026-01-01T00:00:01Z",
})
_GH = """#!/bin/sh
[ -n "$GH_FAIL" ] && { echo "gh: auth required" >&2; exit 1; }
case "$*" in
  *nameWithOwner*) echo o/r ;;
  *baseRefName*) echo "1 dev" ;;
  *headRefOid*) echo "$PR_HEAD" ;;
  *pulls/1/reviews*) printf '%s\\n' "$REVIEW" ;;
  *contents/.imp.toml*)
    [ -n "$BASE_APPROVALS" ] || { echo "gh: Not Found (HTTP 404)" >&2; exit 1; }
    printf 'approvals = %s\\n' "$BASE_APPROVALS" ;;
  *rules/branches/dev*) echo '[]' ;;
  *) echo "unexpected gh call: $*" >&2; exit 1 ;;
esac
"""
# Stands in for `uv run [options] <script> [args]`: runs <script> with $PYTHON.
_UV = """#!/bin/sh
[ "$1" = run ] || exit 1
while [ $# -gt 0 ]; do case "$1" in *.py) break ;; esac; shift; done
exec "$PYTHON" "$@"
"""
_CONTRACT = "---\nid: a\ntests: []\n---\n# a\n"


class GateTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        tmp = Path(d.name)
        bindir = tmp / "bin"
        bindir.mkdir()
        for name, body in (("gh", _GH), ("uv", _UV)):
            (bindir / name).write_text(body)
            (bindir / name).chmod(0o755)
        self.env = {
            **os.environ, **_ENV,
            "PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}",
            "PYTHON": sys.executable, "REVIEW": _REVIEW, "BASE_APPROVALS": "1",
        }
        for key in ("GH_FAIL", "GITHUB_EVENT_NAME"):
            self.env.pop(key, None)
        self.root = tmp / "repo"
        self.root.mkdir()
        self.git("init", "-q")
        self.put(".imp.toml", "approvals = 0\n")
        self.put("docs/contract/a.md", _CONTRACT)
        self.commit()
        self.git("init", "-q", "--bare", str(tmp / "origin.git"))
        self.git("remote", "add", "origin", str(tmp / "origin.git"))
        self.git("push", "-q", "origin", "HEAD:refs/heads/dev")
        self.env["PR_HEAD"] = self.git("rev-parse", "HEAD")

    def git(self, *args):
        return subprocess.run(
            ["git", "-c", "commit.gpgsign=false", *args], cwd=self.root, env=self.env,
            check=True, capture_output=True, text=True,
        ).stdout.strip()

    def put(self, rel, text):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "c")

    def run_gate(self, **env):
        return subprocess.run(["bash", str(_ATOM)], cwd=self.root, env={**self.env, **env},
                              capture_output=True, text=True)

    def test_approved_pull_request_passes(self):
        r = self.run_gate()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), {"approved": 1, "required": 1})

    def test_too_few_approvals_exit_1_with_counts(self):
        r = self.run_gate(BASE_APPROVALS="2")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertEqual(json.loads(r.stdout), {"approved": 1, "required": 2})

    def test_base_without_config_exits_2(self):
        r = self.run_gate(BASE_APPROVALS="")
        self.assertEqual(r.returncode, 2)
        self.assertIn("Not Found", r.stderr)

    def test_checker_error_stops_before_approvals(self):
        self.put("docs/contract/b.md", _CONTRACT.replace("id: a", "id: b"))
        self.put("x.go", "package x\n")
        self.commit()
        r = self.run_gate(PR_HEAD=self.git("rev-parse", "HEAD"))
        self.assertEqual(r.returncode, 1)
        self.assertIn("docs/contract/b.md: tests is empty", r.stderr)
        self.assertEqual(r.stdout, "")

    def test_uncommitted_change_exits_3(self):
        self.put("contract.md", "x\n")
        self.assertEqual(self.run_gate().returncode, 3)

    def test_unpushed_head_exits_3(self):
        self.assertEqual(self.run_gate(PR_HEAD="0" * 40).returncode, 3)

    def test_gh_failure_exits_3(self):
        r = self.run_gate(GH_FAIL="1")
        self.assertEqual(r.returncode, 3)
        self.assertIn("auth required", r.stderr)


if __name__ == "__main__":
    unittest.main()
