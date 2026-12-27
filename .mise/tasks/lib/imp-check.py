#!/usr/bin/env python3
"""Checker for Contract markdown files. Stdlib only and self-contained: the
imp:check atom runs this file in place, and repositories keep no copy of their
own. Contract bodies are never parsed for headings."""
from __future__ import annotations

import argparse
import functools
import json
import os
import re
import string
import subprocess
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

VERSION = "0.4.0"

DEFAULT_PHASE_IGNORE = ["docs/**", "*.md", ".github/**"]

_KEY_RE = re.compile(r"^([a-z_][a-z0-9_]*):(?:\s+(.*))?$")


class ImpError(Exception):
    pass


def _unquoted(s: str):
    """Yield (index, char) for each char outside a quoted scalar.

    A quote opens a scalar only at a token start, so an apostrophe inside a plain
    word such as don't stays literal; a backslash escapes inside double quotes."""
    quote, escaped = None, False
    for i, c in enumerate(s):
        if quote:
            if escaped:
                escaped = False
            elif quote == '"' and c == "\\":
                escaped = True
            elif c == quote:
                quote = None
        elif c in "'\"" and (i == 0 or s[i - 1].isspace() or s[i - 1] in ",["):
            quote = c
        else:
            yield i, c


def _strip_comment(s: str) -> str:
    # A '#' starts a comment only outside quotes and at line start or after whitespace.
    for i, c in _unquoted(s):
        if c == "#" and (i == 0 or s[i - 1].isspace()):
            return s[:i].strip()
    return s.strip()


def _split_items(inner: str) -> list[str]:
    cuts = [i for i, c in _unquoted(inner) if c == ","]
    bounds = zip([-1] + cuts, cuts + [len(inner)])
    return [inner[a + 1:b].strip() for a, b in bounds]


def _scalar(v: str) -> str:
    # Double quotes decode \\ and \" to match _unquoted; other escapes and single quotes stay literal.
    if len(v) >= 2 and v[0] == v[-1] == '"':
        return re.sub(r'\\([\\"])', r"\1", v[1:-1])
    if len(v) >= 2 and v[0] == v[-1] == "'":
        return v[1:-1]
    return v


def _value(raw: str, line: str):
    if raw.startswith("["):
        if not raw.endswith("]"):
            raise ImpError(f"unsupported frontmatter line: {line!r}")
        inner = raw[1:-1].strip()
        items = [x for x in _split_items(inner) if x]
        if any(x[0] in "[{" for x in items):
            raise ImpError(f"unsupported frontmatter line: {line!r}")
        return [_scalar(x) for x in items]
    if raw[0] in "{|>&*!":
        raise ImpError(f"unsupported frontmatter line: {line!r}")
    return _scalar(raw)


def parse_frontmatter(text: str) -> tuple[dict[str, str | list[str]], str]:
    lines = text.replace("\r\n", "\n").split("\n")
    if lines[0].rstrip() != "---":
        raise ImpError("missing frontmatter: file must start with '---'")
    try:
        end = next(i for i in range(1, len(lines)) if lines[i].rstrip() == "---")
    except StopIteration:
        raise ImpError("unterminated frontmatter: no closing '---'") from None

    fm: dict[str, str | list[str]] = {}
    block_key: str | None = None
    for line in lines[1:end]:
        content = _strip_comment(line)
        if not content:
            continue
        if line[0] in " \t":
            if block_key is None or not content.startswith("- "):
                raise ImpError(f"unsupported frontmatter line: {line!r}")
            fm[block_key].append(_scalar(content[2:].strip()))  # type: ignore[union-attr]
            continue
        m = _KEY_RE.match(content)
        if not m:
            raise ImpError(f"unsupported frontmatter line: {line!r}")
        key, raw = m.group(1), m.group(2)
        if key in fm:
            raise ImpError(f"duplicate frontmatter key: {key!r}")
        if raw is None or not raw.strip():
            fm[key] = []
            block_key = key
        else:
            fm[key] = _value(raw.strip(), line)
            block_key = None
    return fm, "\n".join(lines[end + 1:])


@dataclass
class TestPattern:
    __test__ = False  # not a unittest/pytest test class
    glob: str
    regex: re.Pattern
    # Shell template that runs one test; {file}, {name} and {name_re} are substituted
    # shell-quoted (see imp-receipt.py). None when the entry declares no `run`.
    run: str | None = None


@dataclass
class Config:
    approvals: int = 0
    tests: list[TestPattern] = field(default_factory=list)
    phase_ignore: list[str] = field(default_factory=lambda: list(DEFAULT_PHASE_IGNORE))


def load_config(root: Path) -> Config:
    path = Path(root) / ".imp.toml"
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise ImpError(f"missing config: {path}") from None
    except (OSError, UnicodeDecodeError) as e:
        raise ImpError(f"cannot read {path}: {e}") from None
    return parse_config(text, str(path))


def base_config(root: Path, base: str) -> Config | None:
    """The base ref's config, or None when the base has no .imp.toml yet.

    Test patterns and phase rules come from the base ref, so a PR cannot loosen the rules it
    is judged by. Without a base config the branch's own config is used."""
    if base.startswith("-"):
        raise ImpError(f"invalid base ref: {base!r}")
    def git(*args: str) -> subprocess.CompletedProcess:
        try:
            return subprocess.run(["git", "-C", str(root), *args],
                                  capture_output=True, text=True, encoding="utf-8")
        except OSError as e:
            raise ImpError(f"cannot run git: {e}") from None

    if git("rev-parse", "--verify", "--quiet", f"{base}^{{commit}}").returncode != 0:
        raise ImpError(f"unknown base ref: {base!r}")
    r = git("show", f"{base}:.imp.toml")
    if r.returncode != 0:
        return None
    return parse_config(r.stdout, f"{base}:.imp.toml")


def parse_config(text: str, source: str) -> Config:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise ImpError(f"invalid {source}: {e}") from None

    approvals = data.get("approvals", 0)
    if not isinstance(approvals, int) or isinstance(approvals, bool):
        raise ImpError(f"approvals must be an integer: {approvals!r}")

    phase = data.get("phase", {})
    if not isinstance(phase, dict):
        raise ImpError("phase must be a table")
    ignore = phase.get("ignore", DEFAULT_PHASE_IGNORE)
    if not isinstance(ignore, list) or not all(isinstance(x, str) for x in ignore):
        raise ImpError(f"phase.ignore must be a list of strings: {ignore!r}")

    raw_tests = data.get("tests", [])
    if not isinstance(raw_tests, list) or not all(isinstance(t, dict) for t in raw_tests):
        raise ImpError("tests must be an array of tables")
    tests = []
    for t in raw_tests:
        glob, pat = t.get("glob"), t.get("regex")
        if not isinstance(glob, str) or not isinstance(pat, str):
            raise ImpError(f"[[tests]] entry needs string glob and regex: {t!r}")
        if glob.startswith("/") or ".." in glob.split("/"):
            raise ImpError(f"[[tests]] glob must stay inside the repo: {glob!r}")
        try:
            rx = re.compile(pat)
        except re.error as e:
            raise ImpError(f"invalid regex {pat!r}: {e}") from None
        if rx.groups < 1:
            raise ImpError(f"regex needs a capture group: {pat!r}")
        run = t.get("run")
        if run is not None:
            _check_run_template(run)
        tests.append(TestPattern(glob, rx, run))
    return Config(approvals=approvals, tests=tests, phase_ignore=list(ignore))


RUN_FIELDS = {"file", "name", "name_re"}


def _check_run_template(run) -> None:
    if not isinstance(run, str) or not run.strip():
        raise ImpError(f"[[tests]] run must be a non-empty string: {run!r}")
    try:
        fields = {f for _, f, _, _ in string.Formatter().parse(run) if f is not None}
    except ValueError as e:
        raise ImpError(f"[[tests]] run {run!r}: {e}") from None
    bad = sorted(fields - RUN_FIELDS)
    if bad:
        raise ImpError(f"[[tests]] run {run!r}: unknown placeholder(s) {bad}; "
                       f"use {sorted(RUN_FIELDS)}")


@dataclass
class Contract:
    id: str
    path: Path
    tests: list[str]
    behaviors: list[str]
    owner: str | None
    body: str
    covers: list[str] = field(default_factory=list)

    @property
    def title(self) -> str:
        return next((ln[2:].strip() for ln in self.body.splitlines() if ln.startswith("# ")), "")


_CONTRACT_DIR = Path("docs") / "contract"
_BEHAVIORS_FILE = "behaviors.md"
_BEHAVIOR_RE = re.compile(r"^\s*-\s+`([^`]+)`\s*[:：]")


def _rel(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


def _contract_files(root: Path) -> list[Path]:
    d = Path(root) / _CONTRACT_DIR
    return sorted(p for p in d.glob("*.md") if p.is_file() and p.name != _BEHAVIORS_FILE)


def _load_contract(root: Path, path: Path) -> Contract:
    rel = _rel(root, path)
    try:
        fm, body = parse_frontmatter(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as e:
        raise ImpError(f"{rel}: cannot read: {e}") from None
    except ImpError as e:
        raise ImpError(f"{rel}: {e}") from None
    cid = fm.get("id")
    if not isinstance(cid, str) or not cid:
        raise ImpError(f"{rel}: missing frontmatter 'id'")
    lists = {}
    for key in ("tests", "behaviors", "covers"):
        v = fm.get(key, [])
        if not isinstance(v, list):
            raise ImpError(f"{rel}: '{key}' must be a list")
        lists[key] = v
    owner = fm.get("owner")
    if owner is not None and not isinstance(owner, str):
        raise ImpError(f"{rel}: 'owner' must be a string")
    for g in lists["covers"]:
        if not g or g.startswith("/") or ".." in g.split("/"):
            raise ImpError(f"{rel}: covers glob must stay inside the repo: {g!r}")
    return Contract(cid, path, lists["tests"], lists["behaviors"], owner, body, lists["covers"])


def load_contracts(root: Path) -> list[Contract]:
    root = Path(root)
    return [_load_contract(root, p) for p in _contract_files(root)]


def load_behaviors(root: Path) -> dict[str, str]:
    path = Path(root) / _CONTRACT_DIR / _BEHAVIORS_FILE
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeDecodeError) as e:
        raise ImpError(f"{_rel(Path(root), path)}: cannot read: {e}") from None
    out: dict[str, str] = {}
    group = ""
    for line in text.splitlines():
        if line.startswith("## "):
            group = line[3:].strip()
            continue
        m = _BEHAVIOR_RE.match(line)
        if m:
            bid = m.group(1)
            if bid in out:
                raise ImpError(f"{_rel(Path(root), path)}: duplicate behavior id {bid!r}")
            out[bid] = group
    return out


_WALK_SKIP = {"node_modules", "vendor"}


def _repo_files(root: Path) -> list[str]:
    # Inside git: tracked plus untracked-not-ignored files, which leaves out nested
    # worktrees and checkouts. Outside git: walk, skipping dot, dependency and vendor dirs.
    try:
        r = subprocess.run(
            ["git", "-C", str(root), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
            capture_output=True, text=True, encoding="utf-8",
        )
        if r.returncode == 0:
            return [f for f in r.stdout.split("\0") if f]
    except OSError:
        # No git executable: the os.walk below lists the files instead.
        pass
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".") and d not in _WALK_SKIP]
        out += [_rel(root, Path(dirpath) / f) for f in filenames]
    return out


def locate_tests(root: Path, cfg: Config) -> dict[str, list[tuple[str, TestPattern]]]:
    """Each test name with the (file, [[tests]] entry) pairs that declare it, in repo order."""
    root = Path(root)
    found: dict[str, list[tuple[str, TestPattern]]] = {}
    files = _repo_files(root) if cfg.tests else []
    for pat in cfg.tests:
        for rel in files:
            f = root / rel
            if not _glob_match(pat.glob, rel) or not f.is_file():
                continue
            for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
                m = pat.regex.search(line)
                if m:
                    locs = found.setdefault(m.group(1), [])
                    if (rel, pat) not in locs:
                        locs.append((rel, pat))
    return found


def collect_test_names(root: Path, cfg: Config) -> set[str]:
    return set(locate_tests(root, cfg))


def split_cover(cover: str) -> tuple[str, str | None]:
    """A covers entry as (file glob, entity name); the name is None for a whole file.

    `src/a.rs::load` names one entity of the file, `src/a.rs::Store::load` a member of one."""
    glob, sep, name = cover.partition("::")
    return glob, name if sep else None


def covers_file(contract: Contract, rel: str) -> bool:
    return any(_glob_match(split_cover(c)[0], rel) for c in contract.covers)


def covered_names(contract: Contract, rel: str) -> set[str] | None:
    """The entities of rel that the Contract covers; None when it covers the whole file."""
    names = {name for glob, name in map(split_cover, contract.covers) if _glob_match(glob, rel)}
    return None if None in names else names


def covered_files(root: Path, contract: Contract, files: list[str] | None = None) -> list[str]:
    """Repo files matched by any of the Contract's covers globs, sorted."""
    files = _repo_files(Path(root)) if files is None else files
    return sorted(f for f in files if covers_file(contract, f))


def sem(root: Path, args: list[str], timeout: float = 20):
    """The JSON that sem (Ataraxy-Labs/sem, `$IMP_SEM` or `sem` on PATH) prints, or None when it
    fails, times out or prints none. Raises ImpError when there is no sem."""
    exe = os.environ.get("IMP_SEM") or "sem"
    try:
        r = subprocess.run([exe, *args], check=False, cwd=root, capture_output=True, text=True,
                           encoding="utf-8", timeout=timeout)
    except OSError as e:
        raise ImpError(f"cannot run sem: {e}") from None
    except subprocess.TimeoutExpired:
        return None
    if r.returncode != 0 or not r.stdout.strip():
        return None
    try:
        return json.loads(r.stdout)
    except ValueError:
        return None


def entity_name(entity: dict) -> str | None:
    """The covers name of a sem entity, qualified by its parent. A Rust impl block has none: its
    type's name means the declaration, and each method has a name of its own.

    sem's parent_id is `<file>::<kind>::<parent>`. The parent can be `File<'t>`, `S[T]`,
    `fmt::Display for &'a mut Config` or, when a file has several impl blocks of one type,
    `Git@L3`; the covers name has only the type."""
    if entity.get("type") == "impl":
        return None
    parent = str(entity.get("parent_id") or "").split("::", 2)[-1]
    parent, nested = parent.replace("->", ""), None
    while nested != parent:
        nested, parent = parent, re.sub(r"<[^<>]*>|\[[^\[\]]*\]", "", parent)
    parent = re.sub(r"@L\d+$", "", parent.rsplit(" for ", 1)[-1])
    parent = re.sub(r"^(?:[&*\s]|'\w+\s|mut\s|const\s|dyn\s)+", "", parent).rsplit("::", 1)[-1].strip()
    return f"{parent}::{entity.get('name')}" if parent else entity.get("name")


def _name_errors(root: Path, contract: Contract, files: list[str]) -> list[str]:
    # The checker runs without sem, so it asks only that each part of the name is still a word in a
    # matching file. It misses a rename that leaves the old name in a comment or in a call.
    errors = []
    for cover in contract.covers:
        glob, name = split_cover(cover)
        if name is None:
            continue
        if not all(name.split("::")):
            errors.append(f"covers name is empty: {cover}")
            continue
        texts = [(root / f).read_text(encoding="utf-8", errors="replace")
                 for f in files if _glob_match(glob, f) and (root / f).is_file()]
        if texts and not any(all(re.search(rf"(?<!\w){re.escape(part)}(?!\w)", t)
                                 for part in name.split("::")) for t in texts):
            errors.append(f"covers name not found in the file: {cover}")
    return errors


def validate(root: Path, cfg: Config) -> list[str]:
    root = Path(root)
    errors: list[str] = []
    try:
        behaviors = load_behaviors(root)
    except ImpError as e:
        errors.append(str(e))
        behaviors = {}
    located = locate_tests(root, cfg)
    files: list[str] | None = None
    for path in _contract_files(root):
        rel = _rel(root, path)
        try:
            c = _load_contract(root, path)
        except ImpError as e:
            errors.append(str(e))
            continue
        if c.id != path.stem:
            errors.append(f"{rel}: id {c.id!r} does not match filename {path.stem!r}")
        errors += [f"{rel}: test not found: {t}" for t in c.tests if t not in located]
        errors += [f"{rel}: unknown behavior: {b}" for b in c.behaviors if b not in behaviors]
        if c.covers:
            files = _repo_files(root) if files is None else files
            errors += [f"{rel}: covers glob matches no file: {g}" for g in c.covers
                       if not any(_glob_match(split_cover(g)[0], f) for f in files)]
            errors += [f"{rel}: {e}" for e in _name_errors(root, c, files)]
            # A covered Contract's tests are run by imp:run, so each needs a run template.
            errors += [f"{rel}: test {t} has no run template in .imp.toml" for t in c.tests
                       if t in located and any(p.run is None for _, p in located[t])]
    return errors


def _glob_match(pattern: str, path: str) -> bool:
    # '**' crosses directories, '*' and '?' stay within one segment, and a
    # pattern without '/' is matched against the basename at any depth.
    if "/" not in pattern:
        path = path.rsplit("/", 1)[-1]
    return _glob_regex(pattern).fullmatch(path) is not None


@functools.lru_cache(maxsize=None)
def _glob_regex(pattern: str) -> re.Pattern:
    # Runs of '*' and of '**/' collapse first: adjacent '.*' groups backtrack exponentially.
    pattern = re.sub(r"(?:\*\*/)+", "**/", re.sub(r"\*{3,}", "**", pattern))
    pattern = re.sub(r"(?:\*\*/)+\*\*(?!/)", "**", pattern)
    rx, i = "", 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            rx += "(?:.*/)?"
            i += 3
        elif pattern.startswith("**", i):
            rx += ".*"
            i += 2
        elif pattern[i] == "*":
            rx += "[^/]*"
            i += 1
        elif pattern[i] == "?":
            rx += "[^/]"
            i += 1
        else:
            rx += re.escape(pattern[i])
            i += 1
    return re.compile(rx)


def _changed_files(root: Path, base: str) -> list[str]:
    if base.startswith("-"):
        raise ImpError(f"invalid base ref: {base!r}")
    try:
        r = subprocess.run(
            ["git", "-C", str(root), "diff", "--name-only", "--relative", "-z", f"{base}...HEAD"],
            capture_output=True, text=True, encoding="utf-8",
        )
    except OSError as e:
        raise ImpError(f"cannot run git: {e}") from None
    if r.returncode != 0:
        raise ImpError(f"git diff {base}...HEAD failed: {r.stderr.strip()}")
    return [f for f in r.stdout.split("\0") if f]


def phase_errors(root: Path, cfg: Config, base: str) -> list[str]:
    root = Path(root)
    changed = _changed_files(root, base)
    if all(any(_glob_match(g, f) for g in cfg.phase_ignore) for f in changed):
        return []  # contract phase: only contracts/docs changed
    errors: list[str] = []
    for f in sorted(changed):
        path = root / f
        if (
            Path(f).parent != _CONTRACT_DIR
            or path.suffix != ".md"
            or path.name == _BEHAVIORS_FILE
            or not path.is_file()
        ):
            continue
        try:
            c = _load_contract(root, path)
        except ImpError as e:
            errors.append(str(e))
            continue
        if not c.owner and not c.tests:
            errors.append(f"{f}: tests is empty but this PR changes code")
    return errors


def coverage(contracts: list[Contract], behaviors: dict[str, str]) -> dict:
    local = [c for c in contracts if not c.owner]
    claimed = {b for c in local for b in c.behaviors}
    groups: dict[str, dict[str, int]] = {}
    for bid, group in behaviors.items():
        g = groups.setdefault(group, {"total": 0, "covered": 0})
        g["total"] += 1
        g["covered"] += bid in claimed
    return {
        "behaviors": {
            "total": len(behaviors),
            "covered": sum(g["covered"] for g in groups.values()),
            "groups": groups,
        },
        "contracts": {"total": len(local), "with_tests": sum(1 for c in local if c.tests)},
        "without_behaviors": [c.id for c in local if not c.behaviors],
    }


def _ratio(covered: int, total: int) -> str:
    pct = "-" if total == 0 else f"{covered * 100 // total}%"
    return f"{covered}/{total} ({pct})"


def format_coverage(cov: dict) -> str:
    lines = [f"{name}: {_ratio(g['covered'], g['total'])}" for name, g in cov["behaviors"]["groups"].items()]
    lines.append(f"behaviors: {_ratio(cov['behaviors']['covered'], cov['behaviors']['total'])}")
    lines.append(f"contracts with tests: {_ratio(cov['contracts']['with_tests'], cov['contracts']['total'])}")
    if cov["without_behaviors"]:
        lines.append("contracts without behaviors: " + ", ".join(cov["without_behaviors"]))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="imp_check.py", description="Check Contract files and report behavior coverage.")
    ap.add_argument("--root", default=".", help="repo root containing .imp.toml (default: .)")
    ap.add_argument("--base", help="git ref; judge with its .imp.toml and check the contract phase against base...HEAD")
    ap.add_argument("--json", action="store_true", help="print coverage as JSON")
    ap.add_argument("--version", action="store_true", help="print the checker version and exit")
    args = ap.parse_args(argv)
    if args.version:
        print(VERSION)
        return 0
    root = Path(args.root)
    try:
        cfg = load_config(root)
        # With --base, the base branch's config judges the PR: test patterns and phase rules
        # come from it, so a PR cannot loosen the rules it is checked against.
        base_cfg = base_config(root, args.base) if args.base else None
        errors = validate(root, base_cfg if base_cfg is not None else cfg)
        if base_cfg is not None:
            errors += phase_errors(root, base_cfg, args.base)
        if not errors:
            cov = coverage(load_contracts(root), load_behaviors(root))
    except ImpError as e:
        print(e, file=sys.stderr)
        return 1
    if errors:
        for e in errors:
            print(e, file=sys.stderr)
        return 1
    print(json.dumps(cov, ensure_ascii=False, indent=2) if args.json else format_coverage(cov))
    return 0


if __name__ == "__main__":
    sys.exit(main())
