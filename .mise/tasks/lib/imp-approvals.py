#!/usr/bin/env python3
"""Approval gate and post-approval Contract diff, run by the imp:gate atom.
Stdlib only. Review and rule dicts follow the GitHub REST response shapes."""
from __future__ import annotations

import argparse
import difflib
import importlib.util
import json
import subprocess
import sys
import urllib.parse
from pathlib import Path

# The checker's filename is hyphenated, so it loads by path rather than by import.
_spec = importlib.util.spec_from_file_location(
    "_imp_check", Path(__file__).resolve().parent / "imp-check.py"
)
_imp_check = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = _imp_check
_spec.loader.exec_module(_imp_check)
ImpError = _imp_check.ImpError
parse_config = _imp_check.parse_config
parse_frontmatter = _imp_check.parse_frontmatter

_CONTRACT_DIR = "docs/contract/"
_BEHAVIORS_FILE = "behaviors.md"
# Only owners, org members and collaborators count. The reviews API gives no permission level,
# so this stops outside accounts, not read-only members.
_TRUSTED_ASSOCIATIONS = {"OWNER", "MEMBER", "COLLABORATOR"}


def _is_bot(review: dict) -> bool:
    return (review.get("user") or {}).get("type") == "Bot"


def _counts(review: dict) -> bool:
    return not _is_bot(review) and review.get("author_association") in _TRUSTED_ASSOCIATIONS


def _chronological(reviews: list[dict]) -> list[dict]:
    # sorted() is stable, so reviews without a timestamp keep list order.
    return sorted(reviews, key=lambda r: r.get("submitted_at") or "")


def count_approvals(reviews: list[dict]) -> int:
    # The latest non-COMMENTED review per author decides; DISMISSED counts as a state.
    latest: dict[str, str] = {}
    for r in _chronological(reviews):
        if not _counts(r) or r.get("state") == "COMMENTED":
            continue
        latest[(r.get("user") or {}).get("login", "")] = r.get("state", "")
    return sum(1 for s in latest.values() if s == "APPROVED")


def required_approvals(rules: list[dict], minimum: int) -> int:
    found = []
    for rule in rules:
        if rule.get("type") != "pull_request":
            continue
        p = rule.get("parameters") or {}
        found.append(max(
            [p.get("required_approving_review_count", 0)]
            + [x.get("minimum_approvals", 0) for x in p.get("required_reviewers") or []]
        ))
    return max(found + [minimum])


def earliest_approval_oid(reviews: list[dict]) -> str | None:
    for r in _chronological(reviews):
        if r.get("state") == "APPROVED" and _counts(r):
            return r.get("commit_id")
    return None


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            ["git", "-C", str(root), *args], capture_output=True, text=True, encoding="utf-8"
        )
    except OSError as e:
        raise ImpError(f"cannot run git: {e}") from None


def _normalize(text: str) -> str:
    # Frontmatter without `tests` as sorted key lines, a `---` line, then the body. Values are
    # JSON so list item boundaries survive, and no key line can read as `---`, so a body line
    # never passes for frontmatter.
    try:
        fm, body = parse_frontmatter(text)
    except ImpError:
        return text
    fm.pop("tests", None)
    head = "".join(
        f"{k}: {json.dumps(v, ensure_ascii=False)}\n" for k, v in sorted(fm.items())
    )
    return head + "---\n" + body


def contract_diff(root: Path, oid: str) -> str:
    root = Path(root)
    r = _git(root, "diff", "--name-only", "--no-renames", "-z", f"{oid}..HEAD", "--", _CONTRACT_DIR)
    if r.returncode != 0:
        raise ImpError(f"git diff {oid}..HEAD failed: {r.stderr.strip()}")
    paths = sorted(
        p for p in r.stdout.split("\0")
        if p.endswith(".md") and p.count("/") == _CONTRACT_DIR.count("/")
        and Path(p).name != _BEHAVIORS_FILE
    )
    out = []
    for p in paths:
        old = _git(root, "show", f"{oid}:{p}")
        new = _git(root, "show", f"HEAD:{p}")
        out.extend(difflib.unified_diff(
            _normalize(old.stdout if old.returncode == 0 else "").splitlines(keepends=True),
            _normalize(new.stdout if new.returncode == 0 else "").splitlines(keepends=True),
            fromfile=f"a/{p}", tofile=f"b/{p}",
        ))
    return "".join(out)


def _gh(*args: str) -> str:
    try:
        r = subprocess.run(["gh", "api", *args], capture_output=True, text=True, encoding="utf-8")
    except OSError as e:
        raise ImpError(f"cannot run gh: {e}") from None
    if r.returncode != 0:
        raise ImpError(f"gh api {' '.join(args)} failed: {r.stderr.strip()}")
    return r.stdout


def _base_minimum(repo: str, base: str) -> int:
    # Read from the base branch, so a PR cannot lower its own requirement.
    # Encoded so a branch name holding & # ? = cannot change which ref is read.
    ref = urllib.parse.quote(base, safe="")
    out = _gh(f"repos/{repo}/contents/.imp.toml?ref={ref}", "-H", "Accept: application/vnd.github.raw")
    return parse_config(out, f"{base}:.imp.toml").approvals


def _reviews(repo: str, pr: str) -> list[dict]:
    # --jq '.[]' makes the paginated output one JSON object per line.
    out = _gh("--paginate", f"repos/{repo}/pulls/{pr}/reviews", "--jq", ".[]")
    return [json.loads(line) for line in out.splitlines() if line.strip()]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="imp-approvals.py", description="PR approval gate and post-approval Contract diff.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("gate", help="print approval counts; exit 1 when below the requirement")
    g.add_argument("repo", help="owner/repo")
    g.add_argument("pr")
    g.add_argument("base", help="base branch whose rules set the requirement")
    g.add_argument("--minimum", type=int,
                   help="lowest requirement; a pull_request rule can raise it (default: approvals in the base branch's .imp.toml)")
    d = sub.add_parser("diff", help="print Contract changes since the earliest approval")
    d.add_argument("repo", help="owner/repo")
    d.add_argument("pr")
    d.add_argument("--root", default=".")
    args = ap.parse_args(argv)
    try:
        reviews = _reviews(args.repo, args.pr)
        if args.cmd == "gate":
            # The rules endpoint does not see classic branch protection; the minimum covers it.
            minimum = args.minimum if args.minimum is not None else _base_minimum(args.repo, args.base)
            rules = json.loads(_gh(f"repos/{args.repo}/rules/branches/{urllib.parse.quote(args.base, safe='/')}") or "[]")
            n, m = count_approvals(reviews), required_approvals(rules, minimum)
            print(json.dumps({"approved": n, "required": m}))
            return 0 if n >= m else 1
        oid = earliest_approval_oid(reviews)
        if oid:
            sys.stdout.write(contract_diff(Path(args.root), oid))
        return 0
    except (ImpError, json.JSONDecodeError) as e:
        print(e, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
