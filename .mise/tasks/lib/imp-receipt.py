#!/usr/bin/env python3
"""Which Contracts cover a file, run a Contract's tests, and check the run's receipt.

Stdlib only; the imp:covers, imp:run and imp:verify atoms run this file in place and
it loads the checker (imp-check.py) next to it, so a repository keeps no copy of either.

  covers PATH...  JSON list of the Contracts whose `covers` globs match any PATH. A
                  Contract with covers also covers its own file. Exit 0.
  run ID...       Runs each listed test through its [[tests]] `run` template, appends a
                  receipt, prints IMP-RUN-PASS <id> or IMP-RUN-FAIL <id> on stdout.
                  Exit 0 only when every Contract passed.
  verify ID...    JSON {"missing": [...]} on stdout: Contracts whose last receipt failed,
                  is absent, or no longer matches the tests, the run commands or the
                  covered and test files' content. Exit 0 when none is missing, 1 otherwise.
                  A Contract with no tests or that no longer exists needs no receipt.

Receipts are local run records, not proof: anyone who can write the receipts file can
fake one. They live outside the repository, in
${IMP_RECEIPTS_DIR:-${XDG_CACHE_HOME:-~/.cache}/imp/receipts}/<hash of the repo root>.jsonl,
so a sandboxed agent can write them and they are never committed.
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import importlib.util
import json
import os
import shlex
import signal
import stat
import subprocess
import sys
import time
from pathlib import Path

_spec = importlib.util.spec_from_file_location("imp_check", Path(__file__).with_name("imp-check.py"))
imp = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = imp
_spec.loader.exec_module(imp)

ImpError = imp.ImpError
DEFAULT_TIMEOUT = 300  # IMP_RUN_TIMEOUT, seconds per test command
_ERE_SPECIAL = set(".[]()*+?{}|^$\\")


def ere_anchor(name: str) -> str:
    """The name as an anchored POSIX ERE that matches only itself (bats -f, grep -E)."""
    return "^" + "".join("\\" + c if c in _ERE_SPECIAL else c for c in name) + "$"


def _rel_inside(root: Path, raw: str) -> str | None:
    p = Path(raw)
    if not p.is_absolute():
        p = Path.cwd() / p
    try:
        return Path(os.path.realpath(p)).relative_to(root).as_posix()
    except ValueError:
        return None


def covering(root: Path, paths: list[str]) -> list[dict]:
    root = root.resolve()
    rels = [r for r in (_rel_inside(root, p) for p in paths) if r]
    out = []
    for c in imp.load_contracts(root):
        if not c.covers:
            continue
        own = imp._rel(root, c.path)
        if any(r == own or any(imp._glob_match(g, r) for g in c.covers) for r in rels):
            out.append({"id": c.id, "title": c.title, "tests": c.tests, "path": own})
    return out


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def plan(root: Path, cfg, contract, located, files) -> tuple[list[dict], list[str], dict[str, str]]:
    """(commands, errors, digests) for one Contract: each test's shell command, problems
    that stop it from running, and the content digest of every covered and test file."""
    commands, errors, watched = [], [], set(imp.covered_files(root, contract, files))
    for name in contract.tests:
        locs = located.get(name)
        if not locs:
            errors.append(f"test not found: {name}")
            continue
        for rel, pat in locs:
            if pat.run is None:
                errors.append(f"test {name} has no run template in .imp.toml")
                continue
            cmd = pat.run.format(file=shlex.quote(rel), name=shlex.quote(name),
                                 name_re=shlex.quote(ere_anchor(name)))
            commands.append({"name": name, "file": rel, "cmd": cmd})
            watched.add(rel)
    digests = {}
    for rel in sorted(watched):
        try:
            digests[rel] = _sha(root / rel)
        except OSError:
            digests[rel] = "unreadable"
    return commands, errors, digests


def receipts_path(root: Path) -> Path:
    base = os.environ.get("IMP_RECEIPTS_DIR")
    if not base:
        cache = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
        base = str(Path(cache) / "imp" / "receipts")
    key = hashlib.sha256(str(root.resolve()).encode()).hexdigest()[:16]
    return Path(base) / f"{key}.jsonl"


def _append(path: Path, record: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # O_NOFOLLOW and the regular-file check refuse a symlink, FIFO or device planted
    # in place of the receipts file; O_NONBLOCK keeps a FIFO from hanging the open.
    try:
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    except OSError as e:
        raise ImpError(f"cannot write receipts {path}: {e}") from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            raise ImpError(f"refusing to write receipts to non-regular file: {path}")
        os.write(fd, (json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n").encode())
    finally:
        os.close(fd)


def last_receipts(path: Path) -> dict[str, dict]:
    out: dict[str, dict] = {}
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return out
    except OSError as e:
        raise ImpError(f"cannot read receipts {path}: {e}") from None
    with os.fdopen(fd, "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise ImpError(f"receipts file is not a regular file: {path}")
        for line in f.read().decode("utf-8", "replace").splitlines():
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(rec, dict) and isinstance(rec.get("id"), str):
                out[rec["id"]] = rec
    return out


def _run_one(root: Path, cmd: str, timeout: float) -> tuple[int, bool, float]:
    start = time.monotonic()
    # Test output goes to stderr so stdout carries only the IMP-RUN lines.
    proc = subprocess.Popen(["bash", "-c", cmd], cwd=root, stdin=subprocess.DEVNULL,
                            stdout=2, start_new_session=True)
    try:
        code, timed_out = proc.wait(timeout=timeout), False
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        code, timed_out = proc.wait(), True
    return code, timed_out, round(time.monotonic() - start, 3)


def _contracts_by_id(root: Path) -> dict:
    return {c.id: c for c in imp.load_contracts(root)}


def cmd_run(root: Path, ids: list[str]) -> int:
    cfg = imp.load_config(root)
    contracts = _contracts_by_id(root)
    located, files = imp.locate_tests(root, cfg), imp._repo_files(root)
    timeout = float(os.environ.get("IMP_RUN_TIMEOUT") or DEFAULT_TIMEOUT)
    all_ok = True
    for cid in ids:
        c = contracts.get(cid)
        if c is None:
            print(f"imp:run: unknown Contract id: {cid}", file=sys.stderr)
            print(f"IMP-RUN-FAIL {cid}")
            all_ok = False
            continue
        if not c.tests:
            print(f"imp:run: {cid} lists no tests; nothing to run", file=sys.stderr)
            print(f"IMP-RUN-PASS {cid}")
            continue
        commands, errors, digests = plan(root, cfg, c, located, files)
        results = []
        for item in commands:
            print(f"imp:run: {cid}: {item['cmd']}", file=sys.stderr, flush=True)
            code, timed_out, secs = _run_one(root, item["cmd"], timeout)
            results.append({**item, "exit": code, "timed_out": timed_out, "seconds": secs})
        ok = not errors and bool(results) and all(r["exit"] == 0 and not r["timed_out"] for r in results)
        for e in errors:
            print(f"imp:run: {cid}: {e}", file=sys.stderr)
        for r in results:
            if r["exit"] != 0 or r["timed_out"]:
                why = f"timed out after {timeout:g}s" if r["timed_out"] else f"exit {r['exit']}"
                print(f"imp:run: {cid}: FAILED ({why}): {r['cmd']}", file=sys.stderr)
        # Digests are taken before the run: a test that rewrites a covered file leaves a
        # receipt that verify rejects, rather than one that blesses the rewritten file.
        _append(receipts_path(root), {
            "id": cid, "ok": ok, "tests": c.tests, "commands": [x["cmd"] for x in commands],
            "results": results, "errors": errors, "digests": digests,
            "at": datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds"),
        })
        print(f"IMP-RUN-{'PASS' if ok else 'FAIL'} {cid}")
        all_ok &= ok
    return 0 if all_ok else 1


def missing(root: Path, ids: list[str]) -> list[dict]:
    cfg = imp.load_config(root)
    contracts = _contracts_by_id(root)
    located, files = imp.locate_tests(root, cfg), imp._repo_files(root)
    receipts = last_receipts(receipts_path(root))
    out = []
    for cid in dict.fromkeys(ids):
        c = contracts.get(cid)
        if c is None or not c.tests:
            continue
        commands, errors, digests = plan(root, cfg, c, located, files)
        rec = receipts.get(cid)
        if errors:
            reason = "; ".join(errors)
        elif rec is None:
            reason = "no receipt"
        elif not rec.get("ok"):
            reason = "last run failed"
        elif rec.get("tests") != c.tests or rec.get("commands") != [x["cmd"] for x in commands]:
            reason = "tests or run commands changed since the last run"
        elif rec.get("digests") != digests:
            old = rec.get("digests") or {}
            changed = sorted(k for k in set(old) | set(digests) if old.get(k) != digests.get(k))
            more = f" (+{len(changed) - 5} more)" if len(changed) > 5 else ""
            reason = "files changed since the last run: " + ", ".join(changed[:5]) + more
        else:
            continue
        out.append({"id": cid, "title": c.title, "reason": reason, "command": f"mise run imp:run {cid}"})
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="imp-receipt.py", description=__doc__.split("\n", 1)[0])
    ap.add_argument("--root", default=".", help="repo root containing .imp.toml (default: .)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, meta in (("covers", "PATH"), ("run", "ID"), ("verify", "ID")):
        sub.add_parser(name).add_argument("args", nargs="+", metavar=meta)
    args = ap.parse_args(argv)
    root = Path(args.root).resolve()
    try:
        if args.cmd == "covers":
            print(json.dumps(covering(root, args.args), ensure_ascii=False))
            return 0
        if args.cmd == "run":
            return cmd_run(root, args.args)
        gaps = missing(root, args.args)
    except ImpError as e:
        print(e, file=sys.stderr)
        return 2
    print(json.dumps({"missing": gaps}, ensure_ascii=False))
    return 1 if gaps else 0


if __name__ == "__main__":
    sys.exit(main())
