#!/usr/bin/env python3
"""Which callers outside a Contract's covers reach the code it covers?

Stdlib only; the imp:blast atom runs this file in place and it loads the checker
(imp-check.py) next to it, so Contract parsing and covers matching live in one place.

  imp-blast.py [--root DIR] PATH

PATH is the Contract, relative to the repo root (docs/contract/<id>.md). For each file its
covers globs match, sem (Ataraxy-Labs/sem, `$IMP_SEM` or `sem` on PATH) lists the top-level
entities, or only those that the covers name, and, per entity, its direct dependents. Prints
one JSON object:

  contract     the Contract id
  covered      how many files the covers globs match
  outside      entities with dependents that the covers do not match, most first:
               {"entity", "type", "file", "dependents": [{"name", "type", "file", "line"}]}
  unseen       covered files under a dot directory: sem's graph leaves them out, so no
               answer about them is a finding
  incomplete   how many entities sem could not find all callers of
  truncated    true when a cap or the time budget stopped the scan early

Tests are not judged: the Contract's own tests and imp:verify do that. Exit 0 with the
report, 2 on a usage or read error or when sem cannot run.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
import time
from pathlib import Path

_spec = importlib.util.spec_from_file_location("imp_check", Path(__file__).with_name("imp-check.py"))
imp = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = imp
_spec.loader.exec_module(imp)

KINDS = {"function", "method", "class", "struct", "enum", "trait", "interface"}
# What a Contract can also name; not asked for when it covers a whole file.
NAMED_KINDS = KINDS | {"constant", "static", "variable", "type"}
MAX_FILES = 15
MAX_PER_FILE = 10
MAX_CALLS = 40
MAX_REPORTED = 10


def _budget() -> float:
    try:
        return float(os.environ.get("IMP_BLAST_BUDGET", "45"))
    except ValueError:
        return 45.0


def _unnamed(contract, dependent: dict) -> bool:
    """Whether the covers name entities of the dependent's file, but not the dependent."""
    file = str(dependent.get("file"))
    names = imp.covered_names(contract, file)
    # `<file>::<kind>::<name>` at the top level, `<file>::<kind>::<parent>::<name>` for a member.
    owner = str(dependent.get("entityId") or "").removesuffix(f"::{dependent.get('name')}")
    member = owner.removeprefix(f"{file}::").count("::") > 0
    entity = {**dependent, "parent_id": owner if member else None}
    # The lines of a class hold its methods, so the name of the class covers them.
    return (names is not None and imp.entity_name(entity) not in names
            and not any(f"{owner}::".startswith(f"{file}::class::{name}::") for name in names))


def _contract(root: Path, path: str):
    target = (root / path).resolve()
    for c in imp.load_contracts(root):
        if c.path.resolve() == target:
            return c
    raise imp.ImpError(f"not a Contract: {path}")


def blast(root: Path, path: str) -> dict:
    root = root.resolve()
    c = _contract(root, path)
    covered = imp.covered_files(root, c)
    covered_set = set(covered)
    unseen = [f for f in covered if any(p.startswith(".") for p in f.split("/")[:-1])]
    report = {"contract": c.id, "covered": len(covered), "outside": [], "unseen": unseen,
              "incomplete": 0, "truncated": False}
    seen = [f for f in covered if f not in unseen]
    if len(seen) > MAX_FILES:
        seen, report["truncated"] = seen[:MAX_FILES], True
    deadline = time.monotonic() + _budget()
    targets = []
    for f in seen:
        if time.monotonic() > deadline:
            report["truncated"] = True
            break
        ents = imp.sem(root, ["find", "--in", f, "--json"])
        if not isinstance(ents, list):
            continue
        names = imp.covered_names(c, f)
        if names is not None:
            report["incomplete"] += len(names - {imp.entity_name(e) for e in ents if isinstance(e, dict)})
        tops = [e for e in ents if isinstance(e, dict)
                and e.get("type") in (KINDS if names is None else NAMED_KINDS)
                and isinstance(e.get("name"), str)
                and (e.get("parent_id") is None if names is None
                     else imp.entity_name(e) in names)]
        if len(tops) > MAX_PER_FILE:
            tops, report["truncated"] = tops[:MAX_PER_FILE], True
        targets += [(f, e) for e in tops]
    if len(targets) > MAX_CALLS:
        targets, report["truncated"] = targets[:MAX_CALLS], True
    for f, e in targets:
        if time.monotonic() > deadline:
            report["truncated"] = True
            break
        # By id: a function and a method of one file can share a name.
        owner = e.get("parent_id") or f"{f}::{e['type']}"
        res = imp.sem(root, ["impact", "--entity-id", f"{owner}::{e['name']}",
                             "--dependents", "--format", "json"])
        if not isinstance(res, dict):
            report["incomplete"] += 1
            continue
        if res.get("callersComplete") is False:
            report["incomplete"] += 1
        deps = [
            {"name": d.get("name"), "type": d.get("type"), "file": d.get("file"),
             "line": (d.get("lines") or [None])[0]}
            for d in res.get("dependents") or []
            if isinstance(d, dict) and d.get("type") != "test"
            and (d.get("file") not in covered_set or _unnamed(c, d))
        ]
        if deps:
            report["outside"].append({"entity": e["name"], "type": e["type"], "file": f,
                                      "dependents": deps})
    report["outside"].sort(key=lambda x: -len(x["dependents"]))
    report["outside"] = report["outside"][:MAX_REPORTED]
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="imp-blast.py", description=__doc__.split("\n", 1)[0])
    ap.add_argument("--root", default=".", help="repo root containing .imp.toml (default: .)")
    ap.add_argument("path", help="the Contract, relative to the repo root")
    args = ap.parse_args(argv)
    try:
        print(json.dumps(blast(Path(args.root), args.path), ensure_ascii=False))
    except imp.ImpError as e:
        print(e, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
