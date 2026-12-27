#!/usr/bin/env python3
"""Does a proposed change to a Contract or .imp.toml loosen what it requires?

Stdlib only; the imp:weakens atom runs this file in place and it loads the checker
(imp-check.py) next to it, so the rules live in one place.

  imp-weakens.py [--root DIR] PATH NEW_FILE

PATH is the file being changed, relative to the repo root (docs/contract/<id>.md or
.imp.toml); NEW_FILE holds its proposed content. The current content is read from PATH.
Prints {"weakens": [reason, ...]} on stdout; exit 0 when the change loosens nothing,
1 when it does, 2 on a usage or read error.

Loosening, for a Contract: new content that does not parse, a changed id, a test or a
covers glob removed, or an owner added (owner Contracts skip the phase rule). For
.imp.toml: new content that does not parse, approvals lowered, a [[tests]] entry removed or
changed, or a phase.ignore pattern added. A new file loosens nothing; neither does a change
to a file that does not parse today, so a broken Contract can be repaired. The prose of a
Contract is not judged: a reviewer reads it.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
from pathlib import Path

_spec = importlib.util.spec_from_file_location("imp_check", Path(__file__).with_name("imp-check.py"))
imp = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = imp
_spec.loader.exec_module(imp)

_CONTRACT_RE = re.compile(r"docs/contract/[^/]+\.md")


def _contract(text: str):
    fm, _ = imp.parse_frontmatter(text)
    lists = {k: fm.get(k, []) for k in ("tests", "covers")}
    if not all(isinstance(v, list) for v in lists.values()):
        raise imp.ImpError("tests and covers must be lists")
    return fm.get("id"), lists["tests"], lists["covers"], fm.get("owner")


def contract_weakens(old: str, new: str) -> list[str]:
    try:
        o_id, o_tests, o_covers, o_owner = _contract(old)
    except imp.ImpError:
        return []
    try:
        n_id, n_tests, n_covers, n_owner = _contract(new)
    except imp.ImpError as e:
        return [f"new content does not parse: {e}"]
    out = []
    if n_id != o_id:
        out.append(f"id changed: {o_id!r} -> {n_id!r}")
    out += [f"test removed: {t}" for t in o_tests if t not in n_tests]
    # `src/a.rs` covers each name in it, so it can take the place of `src/a.rs::load`.
    out += [f"covers glob removed: {g}" for g in o_covers
            if g not in n_covers and imp.split_cover(g)[0] not in n_covers]
    if n_owner and not o_owner:
        out.append(f"owner added: {n_owner}")
    return out


def _entries(cfg) -> list[tuple]:
    return [(t.glob, t.regex.pattern, t.run) for t in cfg.tests]


def config_weakens(old: str, new: str) -> list[str]:
    try:
        o = imp.parse_config(old, "current .imp.toml")
    except imp.ImpError:
        return []
    try:
        n = imp.parse_config(new, "new .imp.toml")
    except imp.ImpError as e:
        return [f"new content does not parse: {e}"]
    out = []
    if n.approvals < o.approvals:
        out.append(f"approvals lowered: {o.approvals} -> {n.approvals}")
    new_entries = _entries(n)
    out += [f"[[tests]] entry removed or changed: glob={g!r} regex={r!r} run={c!r}"
            for g, r, c in _entries(o) if (g, r, c) not in new_entries]
    out += [f"phase.ignore pattern added: {p}" for p in n.phase_ignore if p not in o.phase_ignore]
    return out


def weakens(root: Path, rel: str, new: str) -> list[str]:
    if rel != ".imp.toml" and (not _CONTRACT_RE.fullmatch(rel) or rel.endswith("/behaviors.md")):
        raise imp.ImpError(f"not a Contract or .imp.toml: {rel}")
    path = root / rel
    try:
        old = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    except (OSError, UnicodeDecodeError) as e:
        raise imp.ImpError(f"cannot read {rel}: {e}") from None
    return config_weakens(old, new) if rel == ".imp.toml" else contract_weakens(old, new)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="imp-weakens.py", description=__doc__.split("\n", 1)[0])
    ap.add_argument("--root", default=".", help="repo root containing .imp.toml (default: .)")
    ap.add_argument("path", help="the file being changed, relative to the root")
    ap.add_argument("new_file", help="file holding the proposed content")
    args = ap.parse_args(argv)
    try:
        new = Path(args.new_file).read_text(encoding="utf-8")
        found = weakens(Path(args.root).resolve(), Path(args.path).as_posix(), new)
    except (OSError, UnicodeDecodeError, imp.ImpError) as e:
        print(e, file=sys.stderr)
        return 2
    print(json.dumps({"weakens": found}, ensure_ascii=False))
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
