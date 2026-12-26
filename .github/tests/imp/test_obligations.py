import contextlib
import importlib.util
import io
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

_LIB = Path(__file__).resolve().parents[3] / ".mise" / "tasks" / "lib"
_spec = importlib.util.spec_from_file_location("imp_obligations", _LIB / "imp-obligations.py")
imp_obligations = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = imp_obligations
_spec.loader.exec_module(imp_obligations)

TEXT = """---
id: c1
tests: [a]
---

# The hook asks at most 2 times.

## Contract

- The hook asks for at most 2 reviews in a row for each session. The third
  Stop asks for none, and ends with exit status
  0. Then stderr is empty.
- It refuses these files:
  - a file that others can write
- It accepts these files:
  - a file that root owns

Rotter uses the first of these:

1. the flag
2. the file

### On Linux

| case | exit |
| --- | --- |
| ok | 0 |

```yaml
limits:
  strict: true
```

## Why

- More requests disturb the user.
"""


class ObligationsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.top = Path(tmp.name)
        self.root = self.top
        self.git("init", "-q", "-b", "main")

    def git(self, *args):
        env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
        subprocess.run(["git", "-C", str(self.top), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                       check=True, capture_output=True, env=env)

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", "x")

    def put(self, name, text):
        path = self.root / "docs" / "contract" / f"{name}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def start(self):
        self.put("c1", TEXT)
        self.put("c2", "# Another Contract.\n\n- It has one obligation.\n")
        self.commit()
        self.git("switch", "-q", "-C", "work")

    def run_main(self, base="main"):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = imp_obligations.main(["--root", str(self.root), f"--base={base}"])
        return code, out.getvalue() or err.getvalue()

    def lines(self):
        code, text = self.run_main()
        self.assertEqual(code, 0, text)
        return text.splitlines()

    def changed(self, new, old=TEXT):
        return [f"{sign} {b.text}" for sign, b in imp_obligations.compare(old, new)]

    def printed(self, new, old):
        """What the report says about one file with these two texts, without its first lines."""
        self.start()
        self.put("c1", old)
        self.commit()
        self.git("branch", "-f", "main")
        self.put("c1", new)
        self.commit()
        return self.lines()[3:]

    def swap(self, a, b):
        self.assertIn(a, TEXT)
        self.assertIn(b, TEXT)
        return TEXT.replace(a, "\0").replace(b, a).replace("\0", b)

    def test_a_weaker_wording_is_shown_with_the_old_one_and_its_place(self):
        self.start()
        self.put("c1", TEXT.replace("a file that others can write", "a file that root cannot read"))
        self.commit()
        self.assertEqual(self.lines(), [
            "1 file(s) changed: 1 gone, 1 new",
            "",
            "@@ docs/contract/c1.md",
            "  [## Contract > - It refuses these files:]",
            "-   - a file that others can write",
            "+   - a file that root cannot read",
        ])

    def test_the_same_words_with_other_line_breaks_show_the_breaks(self):
        self.start()
        self.put("c1", TEXT[:TEXT.index("### On")].replace("The third\n  Stop", "The\n  third Stop"))
        self.put("c2", "# Another Contract.\n\n- a\u23ceb\n  c\n\n- It has one obligation.\n")
        self.commit()
        self.git("branch", "-f", "main")
        self.put("c1", TEXT[:TEXT.index("### On")])
        self.put("c2", "# Another Contract.\n\n- a\u23ceb c\n- It has one obligation.\n")
        self.commit()
        found = self.lines()
        self.assertIn("+ ⏎- The hook asks for at most 2 reviews in a row for each session. The third"
                      "⏎  Stop asks for none, and ends with exit status", found)
        self.assertIn("- ⏎- a‹U+23CE›b⏎  c", found)
        self.assertIn("+ ⏎- a‹U+23CE›b c", found)
        self.assertIn("- ⏎- It has one obligation.", found)
        self.assertIn("+ - It has one obligation.", found)

    def test_only_the_number_of_blank_lines_is_left_out(self):
        self.assertEqual(self.changed("\n" + TEXT.replace("\n\n", "\n \n\t\n\r\n") + "\n\n"), [])

    def test_no_change_of_a_character_is_left_out(self):
        for at, char in enumerate(TEXT):
            for new in ("", "x" if char != "x" else "y", char + "x", char + " x", "\u00a0" + char):
                other = TEXT[:at] + new + TEXT[at + 1:]
                if TEXT[at:].strip("\n") or new:
                    self.assertTrue(self.changed(other), (at, char, new))

    def test_no_line_break_is_left_out(self):
        for at, char in enumerate(TEXT.rstrip()):
            if char == "\n":
                new = " "
            elif char == " ":
                new = "\n"
            else:
                continue
            self.assertTrue(self.changed(TEXT[:at] + new + TEXT[at + 1:]), (at, char))

    def test_the_lines_of_a_paragraph_are_printed_as_one(self):
        self.assertEqual(self.changed("- one\n  `two`\n  -C *three*\n4\n- five\n", "- five\n"),
                         ["+ - one `two` -C *three* 4"])

    def test_the_lines_of_code_and_tables_are_printed_one_by_one(self):
        for new in ("a\n```\nx # y\nz\n```\n", "a\n~~~\nx # y\nz\n~~~\n", "a | b\n- | -\nx # y\nz\n",
                    "| a\n| -\nx # y\nz\n", "x # y\nz\n\n[^1]: a\n", "<PRE>\nx # y\nz\n</PRE>\n",
                    "    x # y\n    z\n"):
            with self.subTest(new):
                self.assertIn("+ z", [line.replace("     ", " ") for line in self.changed(new, "")])

    def test_two_rules_are_not_a_frontmatter(self):
        self.assertEqual(self.changed("a\n\n---\n\nb\nc\n\n---\n", "a\n\n---\n\n---\n"), ["+ b c"])

    def test_as_many_old_as_new_lines_are_shown_in_pairs(self):
        self.assertEqual(self.changed("- c\n- d\n", "- a\n- b\n"), ["- - a", "+ - c", "- - b", "+ - d"])

    def test_no_swap_of_two_lines_is_left_out(self):
        lines = TEXT.splitlines()
        for i, a in enumerate(lines):
            for j in range(i + 1, len(lines)):
                if a.strip() and lines[j].strip() and a != lines[j]:
                    new = list(lines)
                    new[i], new[j] = new[j], new[i]
                    self.assertTrue(self.changed("\n".join(new)), (a, lines[j]))

    def test_a_change_that_only_markdown_sees_is_shown(self):
        for name, new in {
            "a number at the start of a wrapped line": TEXT.replace("  0. Then", "  2. Then"),
            "the heading of a platform": TEXT.replace("On Linux", "On Windows"),
            "a heading that ends the section": TEXT.replace("## Contract", "## Not in force"),
            "a section after the reasons": TEXT + "\nExceptions\n----------\n- None of this applies.\n",
            "a heading with a space before it": TEXT + "\n ## Exceptions\n- None of this applies.\n",
            "a comment around an obligation": TEXT.replace("- It refuses", "<!--\n- It refuses"),
            "the items of two lists": self.swap("a file that others can write", "a file that root owns"),
            "the order of a list": self.swap("the flag", "the file"),
            "an item that becomes a sibling": TEXT.replace("  - a file that root", "- a file that root"),
            "the indentation of code": TEXT.replace("  strict: true", "strict: true"),
            "a table of one column": TEXT.replace("Rotter uses the first of these:", "Rotter\n:-"),
            "a break at the end of a line": TEXT.replace("The third\n", "The third\\\n"),
            "a line separator": TEXT.replace("the flag", "the flag\u2028### This is void."),
        }.items():
            with self.subTest(name):
                self.assertNotEqual(new, TEXT)
                self.assertTrue(self.changed(new))

    def test_the_frontmatter_is_compared(self):
        self.assertEqual(self.changed(TEXT.replace("tests: [a]", "tests: []")),
                         ["- tests: [a]", "+ tests: []"])
        # In a file whose lines are joined too, and after a blank line.
        old = "---\n\nid: a\ntests: [a]\n---\n"
        self.assertEqual(self.changed(old.replace("[a]", "[]"), old), ["- tests: [a]", "+ tests: []"])
        self.assertEqual([b.gap for b in imp_obligations.blocks(old)], [False, True, False, False])

    def test_an_obligation_that_moves_names_the_file_it_is_new_in(self):
        self.start()
        self.put("c3", "- It has one obligation.\n")
        self.commit()
        self.git("branch", "-f", "main")
        (self.root / "docs" / "contract" / "c2.md").unlink()
        self.commit()
        text = "\n".join(self.lines())
        self.assertIn("@@ docs/contract/c2.md (deleted file)", text)
        self.assertNotIn("^ new in", text)  # c3 had it before
        self.put("c1", TEXT + "- It has one obligation.\n")
        self.commit()
        self.put("c4", "- It has one obligation.\n")
        self.commit()
        found = self.lines()
        at = found.index("- ⏎- It has one obligation.")
        self.assertEqual(found[at + 1], "  ^ new in docs/contract/c1.md, docs/contract/c4.md")
        self.assertEqual(sum(line.endswith("- It has one obligation.") for line in found), 3)

    def test_an_item_that_moves_in_its_file_has_no_note(self):
        self.start()
        self.put("c1", self.swap("- It refuses these files:\n  - a file that others can write\n",
                                 "- It accepts these files:\n  - a file that root owns\n"))
        self.commit()
        self.assertNotIn("^ new in", "\n".join(self.lines()))

    def test_a_second_paragraph_does_not_rename_its_item(self):
        old = "- It refuses these files:\n\n  It accepts\n  nothing else.\n  - x\n"
        (_, gone), _ = imp_obligations.compare(old, old.replace("- x", "- y"))
        self.assertEqual(gone.under, ("- It refuses these files:",))

    def test_a_break_with_a_meaning_shows_when_the_words_change_too(self):
        self.assertEqual(self.printed("It is void.\n-----\n", "It is void.\n\n---\n")[-2:], ["- ⏎---", "+ -----"])
        self.assertEqual(self.printed("- a\n  b c\n", "- a  \n  b\n")[-2:], ["- - a⏎b", "+ - a b c"])
        self.assertEqual(self.printed("- a\n  b c\n", "- a\\\n  b\n")[-2:], ["- - a\\⏎b", "+ - a b c"])

    def test_a_file_with_carriage_returns_shows_its_breaks(self):
        self.assertEqual(self.printed("- a\r\n  b c\r\n", "- a  \r\n  b\r\n")[-2:], ["- - a⏎b", "+ - a b c"])
        for rule in ("- | -", "| -"):
            self.assertEqual(self.changed(f"a | b\r\n{rule}\r\nx | y\r\nz\r\n", "")[-2:], ["+ x | y", "+ z"])

    def test_a_space_that_markdown_keeps_is_printed(self):
        self.assertEqual(self.printed("- a c\x0c\u00a0\n  d\u2028\n\n\u00a0\n", "- a b\n")[-2:],
                         ["+ - a c‹U+000C›‹U+00A0› d‹U+2028›", "+ ⏎‹U+00A0›"])
        self.assertEqual(self.changed("a\u00a0\n", ""), ["+ a\u00a0"])

    def test_the_place_above_a_change_is_the_heading_that_markdown_sees(self):
        for before, heading in {
            "## A\n\n```sh\n# no heading\n```\n\n": "## A",
            "## A\n\n~~~\n```\n# no heading\n~~~\n\n": "## A",
            "## A\n\n````md\n```\n# no heading\n````\n\n": "## A",
            "## A\n\n```\n```md\n# no heading\n`````\n\n": "## A",
            "## A\n\n- ```sh\n  # no heading\n  ```\n\n## B\n\n": "## B",
            "## A\n\n    ```\n\n## B\n\n": "## B",
            "## A\n\n```\n    ```\n# no heading\n```\n\n": "## A",
            "## A\n\n1. a\n\n   - b\n\n     ```\n# B\n\n": "# B",
            "## A\n\n1. a\n\n   - b\n\n        ```\n     # no heading\n        ```\n\n## B\n\n": "## B",
            "## A\n\n- a\n\n      ```\n\n## B\n\n": "## B",
            "## A\n\n- - ```\n    # no heading\n    ```\n\n## B\n\n": "## B",
            "## A\n\n- a\n    ## B\n\n": "## B",
            "## A\n\n    ## no heading\n\n": "## A",
            "## A\n\n    - a\n      ## no heading\n\n": "## A",
            "## A\n\n1. a\n  ```\n  # no heading\n  ```\n\n": "## A",
            "## A\n\n- - ```\n    # no heading\n    ```\n\n": "## A",
            "## A\n\n<!--\n# no heading\n-->\n\n": "## A",
            "## A\n\n<!-- a -->\n## B\n\n": "## B",
            "## A\n\n<!--\na\n-->\n## B\n\n": "## B",
            "## A\n\n<PRE>\n\n# no heading\na</PRE>\n## B\n\n": "## B",
            "## A\n\n<prefix>\n\n## B\n\n": "## B",
            "## A\n\n- <!--\n  # no heading\n\n## B\n\n": "## B",
            "## A\n\n    <!--\n\n## B\n\n": "## B",
            "## A\n\n<pre>\n\n# no heading\n</pre>\n\n": "## A",
            "## A\n\n<!--\na\n-->\n---\n\n": "## A",
            "## A\n\n```\na\n```\n---\n\n": "## A",
            "## A\n\n- a\n---\n\n": "## A",
            "## A\n\n---\n---\n\n": "## A",
            "## A\n\n```a``` b\n\n## B\n\n": "## B",
            "## A\n\nNot in force\n------------\n\n": "Not in force",
            "## A\n\n ## Not in force\n\n": "## Not in force",
            "## A\n\ntext\n\n---\n\n": "## A",
        }.items():
            with self.subTest(before):
                (_, gone), _ = imp_obligations.compare(before + "- x\n", before + "- y\n")
                self.assertEqual(gone.under, (heading,))

    def test_marks_cannot_be_written_in_a_contract(self):
        old = "- a\n- b ^ new in x\n- ‹U+202E›\n"
        self.assertEqual(self.printed("- a\n- \u202e\n", old)[1:], [
            "- - b ^ new in x", "- - ‹U+2039›U+202E›", "+ - ‹U+202E›"])

    def test_many_equal_lines_take_no_time(self):
        start = time.monotonic()
        self.assertTrue(self.changed("- x\n- z\n" * 2000, "- x\n- y\n" * 2000))
        self.assertLess(time.monotonic() - start, 5)

    def test_another_kind_of_file_is_named(self):
        self.start()
        (self.root / "docs" / "contract" / "a.MD").write_text("# A.\n")
        (self.root / "docs" / "contract" / "a.txt").write_text("a\n")
        self.commit()
        found = self.lines()
        self.assertIn("+ # A.", found)
        self.assertIn("@@ docs/contract/a.txt (changed, and not Markdown: its text is not in this list)", found)

    def test_a_heading_is_not_under_the_heading_before_it(self):
        (_, gone), _ = imp_obligations.compare("# A\n\n## B\n", "# A\n\n## C\n")
        self.assertEqual(gone.under, ())

    def test_a_link_is_an_error_because_its_text_is_somewhere_else(self):
        self.start()
        contracts = self.root / "docs" / "contract"
        (contracts / "c3.md").symlink_to("../../notes.md")
        self.commit()
        code, text = self.run_main()
        self.assertEqual(code, 2)
        self.assertIn("docs/contract/c3.md is not a regular file", text)
        (contracts / "c3.md").unlink()
        contracts.rename(self.root / "real")
        contracts.symlink_to("../real")
        self.commit()
        code, text = self.run_main()
        self.assertEqual(code, 2)
        self.assertIn("docs/contract is not a directory", text)

    def test_a_new_file_shows_all_its_text(self):
        self.start()
        self.put("c3", "# Notes.\n\n- The limit of c1 does not apply on Linux.\n")
        self.commit()
        self.assertEqual(self.lines()[2:], [
            "@@ docs/contract/c3.md (new file)", "  [top]", "+ # Notes.", "  [# Notes.]",
            "+ ⏎- The limit of c1 does not apply on Linux."])

    def test_the_list_is_about_the_commit_and_says_when_the_tree_differs(self):
        self.start()
        self.put("c1", TEXT.replace("at most 2", "at most 9"))
        self.commit()
        before = self.lines()
        self.put("c1", TEXT)
        after = self.lines()
        self.assertEqual(after.pop(1), "note: uncommitted changes under docs/contract/ are not in this list")
        self.assertEqual(after, before)
        self.git("checkout", "-q", "--", ".")
        self.git("config", "status.showUntrackedFiles", "no")
        self.git("config", "diff.orderFile", "/nonexistent")
        self.put("c9", "# New.\n")
        self.assertIn("note: uncommitted", self.lines()[1])
        self.put("c1", TEXT)
        self.git("add", "docs/contract/c1.md")
        self.assertIn("note: uncommitted", self.lines()[1])

    def test_only_the_changes_of_the_branch_count(self):
        self.start()
        self.git("switch", "-q", "main")
        self.put("c2", "# Another Contract.\n\n- Main changed this.\n")
        self.commit()
        self.git("switch", "-q", "work")
        self.assertEqual(self.lines(), ["no text of a Contract changed"])

    def test_the_root_can_be_below_the_top_level(self):
        self.root = self.top / "sub"
        self.start()
        self.put("c1", TEXT.replace("the flag", "the option"))
        self.commit()
        self.assertIn("+ ⏎1. the option", self.lines())

    def test_characters_that_act_on_a_terminal_or_a_runner_are_escaped(self):
        self.start()
        self.put("c1", TEXT.replace("the flag", "the\u202e \x1b[2J\x9bflag ##[add-mask]x"))
        self.commit()
        self.assertIn("+ ⏎1. the‹U+202E› ‹U+001B›[2J‹U+009B›flag ##‹U+005B›add-mask]x", self.lines())

    def test_no_line_starts_as_a_command_of_the_runner(self):
        self.start()
        self.put("c1", TEXT + "::add-mask::x\n\n::stop-commands::y\n\n## ::error::z\n\n::notice::a\n")
        self.put("::warning::b", "::debug::c\n")
        self.commit()
        found = self.lines()
        self.assertTrue(any("::stop-commands::y" in line for line in found))
        self.assertEqual([line for line in found if line.lstrip().startswith("::")], [])

    def test_a_file_that_is_not_utf8_still_shows(self):
        self.start()
        (self.root / "docs" / "contract" / "c2.md").write_bytes(b"# A\xff\n")
        self.commit()
        self.assertIn("+ # A‹U+DCFF›", self.lines())

    def test_errors_exit_2(self):
        self.start()
        self.assertEqual(self.run_main("missing")[0], 2)
        self.assertEqual(self.run_main("--independent"), (2, "invalid base ref: '--independent'\n"))
        self.git("switch", "-q", "--orphan", "alone")
        self.commit()
        code, text = self.run_main()
        self.assertEqual(code, 2)
        self.assertIn("no common commit", text)


if __name__ == "__main__":
    unittest.main()
