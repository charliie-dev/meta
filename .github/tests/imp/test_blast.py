import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

_LIB = Path(__file__).resolve().parents[3] / ".mise" / "tasks" / "lib"
_spec = importlib.util.spec_from_file_location("imp_blast", _LIB / "imp-blast.py")
imp_blast = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = imp_blast
_spec.loader.exec_module(imp_blast)

# A stand-in for sem: answers `find --in FILE --json` and `impact NAME --file FILE ...` from
# the JSON spec in $STUB_SPEC and logs every call to $STUB_LOG.
STUB = r"""#!/usr/bin/env python3
import json, os, sys
a = sys.argv[1:]
with open(os.environ["STUB_LOG"], "a") as f:
    f.write(json.dumps(a) + "\n")
spec = json.load(open(os.environ["STUB_SPEC"]))
if a[0] == "find":
    key = "find " + a[a.index("--in") + 1]
else:
    # The spec names a top-level entity as `impact NAME FILE`, a member by its id.
    file, kind, name = a[a.index("--entity-id") + 1].split("::", 2)
    key = "impact " + (a[2] if "::" in name else name + " " + file)
ans = spec.get(key)
if ans is None:
    sys.exit(1)
print(json.dumps(ans))
"""


def ent(name, type_="function", parent=None):
    return {"name": name, "type": type_, "start_line": 1, "end_line": 2, "parent_id": parent}


def dep(name, file, type_="function", line=10):
    return {"name": name, "type": type_, "file": file, "lines": [line, line + 1]}


class BlastTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "docs" / "contract").mkdir(parents=True)
        for rel in ("src/a.rs", "src/b.rs", "src/other.rs", ".mise/tasks/x.py"):
            (self.root / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.root / rel).write_text("x\n")
        self.contract(["src/a.rs", "src/b.rs", ".mise/tasks/x.py"])
        # Inside git, covers see dot directories (outside git the file walk skips them).
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        stub = self.root.parent / f"{self.root.name}-sem"
        stub.write_text(STUB)
        stub.chmod(0o755)
        self.addCleanup(stub.unlink)
        self.log, self.spec_path = self.root / "calls.jsonl", self.root / "spec.json"
        env = {"IMP_SEM": str(stub), "STUB_LOG": str(self.log), "STUB_SPEC": str(self.spec_path)}
        old = {k: os.environ.get(k) for k in env}
        os.environ.update(env)
        self.addCleanup(lambda: [os.environ.pop(k) if v is None else os.environ.__setitem__(k, v)
                                 for k, v in old.items()])

    def contract(self, covers, cid="c1"):
        (self.root / "docs" / "contract" / f"{cid}.md").write_text(
            f"---\nid: {cid}\ntests: []\ncovers: [{', '.join(covers)}]\n---\n\n# C holds\n")

    def spec(self, data):
        self.spec_path.write_text(json.dumps(data))

    def calls(self):
        return [json.loads(x) for x in self.log.read_text().splitlines()] if self.log.exists() else []

    def blast(self, path="docs/contract/c1.md"):
        return imp_blast.blast(self.root, path)

    # ---- known-good: callers outside covers are reported --------------------------------

    def test_reports_dependents_outside_covers_most_first(self):
        self.spec({
            "find src/a.rs": [ent("parse"), ent("Config", "struct"), ent("helper", parent="p")],
            "find src/b.rs": [ent("run")],
            "impact parse src/a.rs": {"callersComplete": True, "dependents": [
                dep("main", "src/other.rs"), dep("use_b", "src/b.rs"),
                dep("parses", "src/other.rs", "test")]},
            "impact Config src/a.rs": {"callersComplete": True, "dependents": [
                dep("load", "src/other.rs", line=3), dep("save", "src/other.rs", line=9)]},
            "impact run src/b.rs": {"callersComplete": True, "dependents": [dep("x", "src/a.rs")]},
        })
        r = self.blast()
        self.assertEqual((r["contract"], r["covered"]), ("c1", 3))
        self.assertEqual([(o["entity"], len(o["dependents"])) for o in r["outside"]],
                         [("Config", 2), ("parse", 1)])
        self.assertEqual(r["outside"][1]["dependents"],
                         [{"name": "main", "type": "function", "file": "src/other.rs", "line": 10}])
        self.assertEqual((r["incomplete"], r["truncated"]), (0, False))
        # Nested entities (parent_id set) are not queried.
        self.assertNotIn("helper", [c[1] for c in self.calls() if c[0] == "impact"])

    def test_named_entities_are_the_only_ones_queried(self):
        self.contract(["src/a.rs::File::parse"])
        self.spec({
            "find src/a.rs": [ent("parse"), ent("parse", parent="src/a.rs::impl::File<'t>")],
            "impact src/a.rs::impl::File<'t>::parse": {"callersComplete": True, "dependents": [
                dep("main", "src/other.rs"),
                {**dep("parse", "src/a.rs"), "entityId": "src/a.rs::impl::Other::parse"},
                {**dep("parse", "src/a.rs"), "entityId": "src/a.rs::impl::File<'t>::parse"},
                {**dep("near", "src/a.rs"), "entityId": "src/a.rs::function::near"}]},
        })
        [found] = self.blast()["outside"]
        self.assertEqual([d["name"] for d in found["dependents"]], ["main", "parse", "near"])
        self.assertEqual(len([c for c in self.calls() if c[0] == "impact"]), 1)

    def test_the_name_of_a_class_covers_its_methods(self):
        self.contract(["src/a.rs::Store"])
        self.spec({"find src/a.rs": [ent("Store", "class")], "impact Store src/a.rs": {"dependents": [
            {**dep("clone", "src/a.rs", "method"), "entityId": "src/a.rs::class::Store::clone"},
            {**dep("make", "src/a.rs", "method"), "entityId": "src/a.rs::class::StoreX::make"}]}})
        [found] = self.blast()["outside"]
        self.assertEqual([d["name"] for d in found["dependents"]], ["make"])

    def test_a_name_without_an_entity_is_counted(self):
        self.contract(["src/a.rs::LIMIT"])
        self.spec({"find src/a.rs": [ent("parse")]})
        self.assertEqual((self.blast()["outside"], self.blast()["incomplete"]), ([], 1))

    def test_a_function_is_asked_for_by_its_id(self):
        self.contract(["src/a.rs::load"])
        self.spec({"find src/a.rs": [ent("load"), ent("load", "method", "src/a.rs::type::Store")]})
        self.blast()
        [call] = [c for c in self.calls() if c[0] == "impact"]
        self.assertEqual(call[1:3], ["--entity-id", "src/a.rs::function::load"])

    def test_a_named_constant_is_queried(self):
        self.contract(["src/a.rs::MAX"])
        self.spec({"find src/a.rs": [ent("MAX", "constant"), ent("MIN", "constant")],
                   "impact MAX src/a.rs": {"dependents": [dep("uses", "src/other.rs")]}})
        self.assertEqual([o["entity"] for o in self.blast()["outside"]], ["MAX"])

    def test_an_entity_that_sem_cannot_answer_for_is_counted(self):
        self.contract(["src/a.rs"])
        self.spec({"find src/a.rs": [ent("parse")]})
        self.assertEqual(self.blast()["incomplete"], 1)

    # ---- known-bad: what sem cannot see is named, not reported as safe --------------------

    def test_dot_directories_are_unseen_and_never_queried(self):
        self.spec({"find src/a.rs": [], "find src/b.rs": []})
        r = self.blast()
        self.assertEqual(r["unseen"], [".mise/tasks/x.py"])
        self.assertFalse(any(".mise/tasks/x.py" in c for c in self.calls()))

    def test_unresolved_callers_are_counted(self):
        self.spec({
            "find src/a.rs": [ent("parse")],
            "find src/b.rs": [],
            "impact parse src/a.rs": {"callersComplete": False, "dependents": []},
        })
        self.assertEqual(self.blast()["incomplete"], 1)

    def test_sem_failures_skip_the_entity(self):
        self.spec({"find src/a.rs": [ent("parse")]})  # impact and find src/b.rs exit 1
        r = self.blast()
        self.assertEqual((r["outside"], r["truncated"]), ([], False))

    # ---- boundary: caps and the time budget ---------------------------------------------

    def test_caps_mark_the_report_truncated(self):
        self.spec({"find src/a.rs": [ent(f"f{i}") for i in range(3)], "find src/b.rs": []})
        for name, value in (("MAX_PER_FILE", 2), ("MAX_CALLS", 1), ("MAX_FILES", 1)):
            with self.subTest(name):
                old = getattr(imp_blast, name)
                setattr(imp_blast, name, value)
                try:
                    self.assertTrue(self.blast()["truncated"])
                finally:
                    setattr(imp_blast, name, old)

    def test_time_budget_stops_the_scan(self):
        self.spec({"find src/a.rs": [ent("parse")], "find src/b.rs": []})
        os.environ["IMP_BLAST_BUDGET"] = "-1"
        self.addCleanup(os.environ.pop, "IMP_BLAST_BUDGET")
        r = self.blast()
        self.assertTrue(r["truncated"])
        self.assertEqual(self.calls(), [])

    # ---- own failures -------------------------------------------------------------------

    def test_cli_errors_exit_2(self):
        self.spec({})
        for argv, env in (
            (["--root", str(self.root), "docs/contract/none.md"], {}),
            (["--root", str(self.root), "docs/contract/c1.md"], {"IMP_SEM": str(self.root / "no-sem")}),
        ):
            with self.subTest(argv[-1], **env):
                saved = os.environ.get("IMP_SEM")
                os.environ.update(env)
                err = io.StringIO()
                try:
                    with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                        self.assertEqual(imp_blast.main(argv), 2)
                finally:
                    os.environ["IMP_SEM"] = saved
                self.assertTrue(err.getvalue().strip())

    def test_cli_prints_json(self):
        self.spec({"find src/a.rs": [], "find src/b.rs": []})
        r = subprocess.run(
            [sys.executable, "-B", str(_LIB / "imp-blast.py"), "--root", str(self.root),
             "docs/contract/c1.md"],
            capture_output=True, text=True, env=os.environ, check=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["contract"], "c1")


if __name__ == "__main__":
    unittest.main()
