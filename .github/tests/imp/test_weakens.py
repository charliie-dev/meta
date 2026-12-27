import contextlib
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

_LIB = Path(__file__).resolve().parents[3] / ".mise" / "tasks" / "lib"
_spec = importlib.util.spec_from_file_location("imp_weakens", _LIB / "imp-weakens.py")
imp_weakens = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = imp_weakens
_spec.loader.exec_module(imp_weakens)


def contract(cid="c1", tests=("a", "b"), covers=("src/**",), owner=None):
    lines = ["---", f"id: {cid}", f"tests: [{', '.join(tests)}]", f"covers: [{', '.join(covers)}]"]
    if owner:
        lines.append(f"owner: {owner}")
    return "\n".join([*lines, "---", "", "# C holds", ""])


TOML = """approvals = 1

[phase]
ignore = ["docs/**"]

[[tests]]
glob = "tests/*.bats"
regex = '^@test "(.+)" \\{'
run = "bats {file} -f {name_re}"
"""


class WeakensTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "docs" / "contract").mkdir(parents=True)
        (self.root / ".imp.toml").write_text(TOML)
        (self.root / "docs" / "contract" / "c1.md").write_text(contract())
        self.new = self.root / "new"

    def run_main(self, rel, new):
        self.new.write_text(new)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = imp_weakens.main(["--root", str(self.root), rel, str(self.new)])
        return code, (json.loads(out.getvalue())["weakens"] if out.getvalue() else err.getvalue())

    def c(self, new):
        return self.run_main("docs/contract/c1.md", new)

    def t(self, new):
        return self.run_main(".imp.toml", new)

    def test_contract_tightening_and_prose_pass(self):
        self.assertEqual(self.c(contract(tests=("a", "b", "c"))), (0, []))
        self.assertEqual(self.c(contract(covers=("src/**", "lib/**"))), (0, []))
        self.assertEqual(self.c(contract().replace("# C holds", "# C holds, reworded")), (0, []))
        self.assertEqual(self.run_main("docs/contract/new.md", "anything"), (0, []))

    def test_contract_loosening_is_reported(self):
        self.assertEqual(self.c(contract(tests=("a",))), (1, ["test removed: b"]))
        self.assertEqual(self.c(contract(covers=("src/a.py",))), (1, ["covers glob removed: src/**"]))
        # A whole file takes the place of a name in it.
        named = contract(covers=("src/a.py::load",))
        self.assertEqual(imp_weakens.contract_weakens(named, contract(covers=("src/a.py",))), [])
        # Narrowing a file to one of its functions loosens too.
        self.assertEqual(self.c(contract(covers=("src/**::load",))), (1, ["covers glob removed: src/**"]))
        self.assertEqual(self.c(contract(cid="c2")), (1, ["id changed: 'c1' -> 'c2'"]))
        self.assertEqual(self.c(contract(owner="upstream")), (1, ["owner added: upstream"]))
        code, reasons = self.c("no frontmatter")
        self.assertEqual(code, 1)
        self.assertIn("new content does not parse", reasons[0])

    def test_broken_current_contract_can_be_repaired(self):
        (self.root / "docs" / "contract" / "c1.md").write_text("broken")
        self.assertEqual(self.c(contract(tests=())), (0, []))

    def test_config_tightening_passes(self):
        self.assertEqual(self.t(TOML.replace("approvals = 1", "approvals = 2")), (0, []))
        self.assertEqual(self.t(TOML + '\n[[tests]]\nglob = "x"\nregex = "(y)"\n'), (0, []))
        self.assertEqual(self.t(TOML.replace('ignore = ["docs/**"]', "ignore = []")), (0, []))

    def test_config_loosening_is_reported(self):
        self.assertEqual(self.t(TOML.replace("approvals = 1", "approvals = 0")),
                         (1, ["approvals lowered: 1 -> 0"]))
        code, reasons = self.t(TOML.replace("bats {file}", "true {file}"))
        self.assertEqual(code, 1)
        self.assertIn("[[tests]] entry removed or changed", reasons[0])
        self.assertEqual(self.t(TOML.replace('["docs/**"]', '["docs/**", "src/**"]')),
                         (1, ["phase.ignore pattern added: src/**"]))
        # Dropping [phase] falls back to the default ignore list, which adds patterns.
        code, reasons = self.t(TOML.replace('[phase]\nignore = ["docs/**"]\n', ""))
        self.assertEqual(code, 1)
        self.assertIn("phase.ignore pattern added: *.md", reasons)
        self.assertEqual(self.t("approvals = ")[0], 1)

    def test_other_paths_are_usage_errors(self):
        self.assertEqual(self.run_main("src/a.py", "x")[0], 2)
        self.assertEqual(self.run_main("docs/contract/behaviors.md", "x")[0], 2)
        self.assertEqual(self.run_main("docs/contract/sub/c.md", "x")[0], 2)


if __name__ == "__main__":
    unittest.main()
