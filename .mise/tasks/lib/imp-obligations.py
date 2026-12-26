#!/usr/bin/env python3
"""What does this branch change in the text of the Contracts, against its base?

Stdlib only; the imp:obligations atom runs this file in place.

  imp-obligations.py [--root DIR] --base REF

Compares every Markdown file under docs/contract/ in HEAD with the commit where the branch left
REF and prints what is gone (-) and new (+), in the order of the file. It judges nothing: whether
a new wording asks for less is for a person to say, and no other check reads the prose. Exit 0
with or without changes, 2 on a usage or read error.

It leaves out one thing: how many blank lines follow each other. Whether a line break has a
meaning depends on all of Markdown, so this file does not decide it. For the reader only, the
lines of a paragraph or a list item are printed as one, except in a file with a code block, a
table or the like. A ⏎ is a break that can matter: at the start of a text, a blank line before it;
in a text, a hard break, or each break when the same words are both gone and new in the file (they
moved, or only their breaks changed). The text in brackets above a change is the heading and the
list items it is under. It is a help to find the place, and not a full reading of Markdown: with
HTML tags or deep indentation it can name another heading. The list itself does not depend on it.
"""
from __future__ import annotations

import argparse
import difflib
import io
import re
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

_DIR = "docs/contract"
_BLANK = " \t\r"  # what Markdown takes for white space in a line, and nothing else
_ITEM_RE = re.compile(r"( *)([-*+]|\d{1,9}[.)]) {1,4}(?=\S)")
# The start of a line that can be more than the next words of a paragraph.
_OTHER_RE = re.compile(r"[#>|<\t]|[-*+](\s|$)|([-=*_]\s*)+$|\d+[.)]")
# In a file with one of these, each line is printed on its own: a fence, the second row of a table,
# a footnote.
_BREAKS_RE = re.compile(r"```|~~~|\[\^|^[ >|:-]*-[ ]*\|[ |:-]*\r?$"
                        r"|^[ >]*\|[ :]*-[ |:-]*\r?$", re.MULTILINE)
_HEADING_RE = re.compile(r"#{1,6}(\s|$)")
_UNDERLINE_RE = re.compile(r" {0,3}(=+|-+)\s*$")
_FENCE_RE = re.compile(r"`{3,}(?!.*`)|~{3,}")
# HTML that goes on after a blank line, and what ends it.
_HTML_RE = re.compile(r"<(?:(!--)|(?:pre|script|style|textarea)(?=[\s>]|$))", re.IGNORECASE)
_HTML_END_RE = re.compile(r"</(?:pre|script|style|textarea)>", re.IGNORECASE)


class Block(NamedTuple):
    lines: tuple[str, ...]  # as they are in the file
    gap: bool  # a blank line is before it
    under: tuple[str, ...]

    @property
    def text(self) -> str:
        return " ".join([self.lines[0].rstrip(_BLANK), *(line.strip(_BLANK) for line in self.lines[1:])])

    def shown(self, breaks: bool) -> str:
        out = "⏎" * self.gap + shown(self.lines[0] if breaks else self.lines[0].rstrip(_BLANK))
        for before, line in zip(self.lines, self.lines[1:]):
            hard = before.removesuffix("\r").endswith(("  ", "\\"))
            out += f"⏎{shown(line)}" if breaks else ("⏎" if hard else " ") + shown(line.strip(_BLANK))
        return out


def blocks(text: str, join: bool = True) -> list[Block]:
    out: list[Block] = []
    heading: list[str] = []
    parents: list[tuple[int, str]] = []  # (indentation, text) of the list items above
    room = -1  # the largest indentation of a line that continues the last block; -1: none does
    named = False  # the last block is the text of the last item in `parents`
    lines = text.split("\n")
    gap = False
    fence = ""
    html: re.Pattern[str] | None = None  # the end of the HTML around the line
    prose = False  # the last line can be the text of a heading that the next line underlines
    edge = 0  # the column where the text of the list item around the line starts
    bars = [i for i, line in enumerate(lines) if line.rstrip() == "---"]
    front = bars[1] if len(bars) > 1 and bars[0] == 0 else -1

    for number, line in enumerate(lines):
        words = line.lstrip(" ")
        indent = len(line) - len(words)
        if not line.strip(_BLANK):
            room, gap = -1, bool(out)
            continue
        if number <= front:
            out.append(Block((line,), gap, ()))
            gap = False
            continue
        if join and indent <= room and not _OTHER_RE.match(words):
            out[-1] = out[-1]._replace(lines=(*out[-1].lines, line))
            if named:
                parents[-1] = (parents[-1][0], out[-1].text.strip())
            continue
        if (fence or html) and indent >= edge:  # with less, the list item ends, and this with it
            end = line.strip(_BLANK)
            if html:
                html = None if html.search(line) else html
            elif indent < edge + 4 and len(end) >= len(fence) and not end.strip(fence[0]):
                fence = ""
            out.append(Block((line,), gap, (*heading, *(name for _, name in parents))))
            gap = prose = False
            continue
        # Four more spaces than the text around it make a line code: it starts nothing.
        starts = (at + _ITEM_RE.match(name).end() for at, name in parents)
        edge = max((start for start in starts if start <= indent), default=0)
        code = indent >= edge + 4
        start = indent
        while not code and (inner := _ITEM_RE.match(line, start)):
            start = edge = inner.end()
        mark = _FENCE_RE.match(line, start) if not code else None
        fence = mark[0] if mark else ""
        tag = None if code else _HTML_RE.match(line, start)
        html = (re.compile("-->") if tag[1] else _HTML_END_RE) if tag else None
        if html and html.search(line, start):
            html = None
        while parents and parents[-1][0] >= indent:
            parents.pop()
        item = None if code else _ITEM_RE.match(line)
        title = None if code else _HEADING_RE.match(words)
        rule = _UNDERLINE_RE.match(line)
        below = not gap and not (named and indent < room)  # in the same paragraph as the last line
        underlined = out[-1].text.strip() if rule and prose and below else ""
        if title or underlined:
            heading, parents = [], []
        out.append(Block((line,), gap, (*heading, *(name for _, name in parents))))
        gap, room, named = False, -1, bool(item)
        prose = not (title or rule or tag or code)
        if title or underlined:
            heading = [underlined or line.strip()]
        elif item:
            room = item.end()
            parents.append((indent, words.strip()))
        elif not _OTHER_RE.match(words) and indent < 4:
            room = indent
    return out


def compare(before: str, after: str) -> list[tuple[str, Block]]:
    join = not (_BREAKS_RE.search(before) or _BREAKS_RE.search(after))
    old, new = blocks(before, join), blocks(after, join)
    a, b = [x[:2] for x in old], [x[:2] for x in new]
    out: list[tuple[str, Block]] = []
    for kind, a1, a2, b1, b2 in difflib.SequenceMatcher(None, a, b).get_opcodes():
        if kind == "equal":
            continue
        # As many old as new ones in one place: most often each is a new wording of the other.
        if a2 - a1 == b2 - b1:
            for x, y in zip(old[a1:a2], new[b1:b2]):
                out += [("-", x), ("+", y)]
        else:
            out += [("-", x) for x in old[a1:a2]] + [("+", y) for y in new[b1:b2]]
    return out


class Failed(Exception):
    pass


def _git(root: Path, *args: str, empty: str = "") -> str:
    try:
        r = subprocess.run(["git", "-C", str(root), *args], capture_output=True)
    except OSError as e:
        raise Failed(f"cannot run git: {e}") from None
    if r.returncode != 0:
        why = r.stderr.decode(errors="backslashreplace").strip() or empty
        raise Failed(f"git {' '.join(args[:3])} failed: {why}")
    return r.stdout.decode("utf-8", "surrogateescape")


def shown(text: str) -> str:
    """One line in which no character acts on a terminal, changes the order, commands a runner or
    looks like a mark of this file: each such character is printed as ‹U+…›."""
    text = "".join(c if c.isprintable() and c not in "⏎‹" else f"‹U+{ord(c):04X}›" for c in text)
    # GitHub's runner takes `##[command]` anywhere in a line for a command to itself.
    return text.replace("##[", "##‹U+005B›")


def _files(root: Path, commit: str) -> dict[str, str]:
    """The files under docs/contract/ in `commit`, each with the id of its content."""
    for path in ("docs", _DIR):
        entry = _git(root, "ls-tree", "-z", commit, "--", f"./{path}")
        if entry and entry.split()[1] != "tree":
            raise Failed(f"{path} is not a directory in {commit}")
    listed = _git(root, "ls-tree", "-r", "-z", commit, "--", f"{_DIR}/").split("\0")
    entries = (entry.split("\t", 1) for entry in listed if entry)
    found = {}
    for meta, path in entries:
        mode, kind, content = meta.split()
        if kind != "blob" or mode == "120000":
            raise Failed(f"{path} is not a regular file in {commit}: its text is somewhere else")
        found[path] = content
    return found


def report(root: Path, base: str) -> str:
    if base.startswith("-"):
        raise Failed(f"invalid base ref: {base!r}")
    start = _git(root, "merge-base", base, "HEAD",
                 empty=f"HEAD and {base} have no common commit here; fetch the full history").strip()
    before, after = _files(root, start), _files(root, "HEAD")
    changes: dict[str, list[tuple[str, Block]]] = {}
    others: list[str] = []
    for rel in sorted(before.keys() | after.keys()):
        if before.get(rel) == after.get(rel):
            continue
        if not rel.lower().endswith(".md"):
            others += ["", f"@@ {shown(rel)} (changed, and not Markdown: its text is not in this list)"]
            continue
        # ./ keeps the path relative to the root, which can be below the top of the repository.
        old, new = (_git(root, "show", f"{commit}:./{rel}") if rel in files else ""
                    for commit, files in ((start, before), ("HEAD", after)))
        found = compare(old, new)
        if found:
            changes[rel] = found
    arrived: dict[str, set[str]] = {}
    for rel, found in changes.items():
        for sign, block in found:
            if sign == "+":
                arrived.setdefault(block.text.strip(), set()).add(rel)

    lines = others
    for rel, found in changes.items():
        kind = " (new file)" if rel not in before else " (deleted file)" if rel not in after else ""
        lines += ["", f"@@ {shown(rel)}{kind}"]
        under: tuple[str, ...] | None = None
        texts = {way: {b.text for sign, b in found if sign == way} for way in "-+"}
        for sign, block in found:
            if block.under != under:
                under = block.under
                lines.append(f"  [{shown(' > '.join(u.strip() for u in under)) or 'top'}]")
            both = block.text in texts["-"] & texts["+"]
            lines.append(f"{sign} {block.shown(breaks=both)}")
            if sign == "-" and not both and block.text.strip() in arrived:
                lines.append(f"  ^ new in {shown(', '.join(sorted(arrived[block.text.strip()])))}")
    signs = [sign for found in changes.values() for sign, _ in found]
    head = (f"{len(changes)} file(s) changed: {signs.count('-')} gone, {signs.count('+')} new"
            if changes or others else "no text of a Contract changed")
    # Whatever the user's configuration says: with these, no setting hides a file or stops git.
    if _git(root, "-c", "diff.orderFile=/dev/null", "status", "--porcelain", "--untracked-files=all",
            "--", f"{_DIR}/"):
        head += "\nnote: uncommitted changes under docs/contract/ are not in this list"
    return "\n".join([head, *lines])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="imp-obligations.py", description=__doc__.split("\n", 1)[0])
    ap.add_argument("--root", default=".", help="repo root containing docs/contract/ (default: .)")
    ap.add_argument("--base", required=True, help="git ref that the branch started from")
    args = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(errors="backslashreplace")
    try:
        print(report(Path(args.root).resolve(), args.base))
    except Failed as e:
        print(shown(str(e)), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
