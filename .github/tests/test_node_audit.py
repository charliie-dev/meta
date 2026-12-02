"""Run the node:audit atom against a stub nub that replays canned JSON reports.

Run with: python3 .github/tests/test_node_audit.py
The stub answers `nub audit --json` and `nub audit --json --ignore-unfixable`
with canned reports and records the arguments of the final, gating `nub audit`
call, so each case asserts what is warned and what gates. The atom reads the
reports with node, which must be on PATH.
"""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ATOM = ROOT / ".mise/tasks/node/audit"
STUB = """#!/usr/bin/env bash
case " $* " in
  *" --json --ignore-unfixable "*) cat "$STUB_FIXABLE"; exit "$STUB_REPORT_RC" ;;
  *" --json "*) cat "$STUB_ALL"; exit "$STUB_REPORT_RC" ;;
esac
printf '%s\\n' "$@" > "$STUB_ARGS"
exit "$STUB_GATE_RC"
"""


def advisory(ghsa, numeric):
    return {"id": numeric, "github_advisory_id": ghsa, "title": "t", "severity": "high"}


def report(*advisories, as_list=False):
    if as_list:
        return json.dumps({"advisories": list(advisories)})
    return json.dumps({"advisories": {str(a["id"]): a for a in advisories}})


def run_atom(all_report, fixable_report, report_rc=1, gate_rc=0):
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (tmp / "nub").write_text(STUB)
        (tmp / "nub").chmod(0o755)
        (tmp / "all").write_text(all_report)
        (tmp / "fixable").write_text(fixable_report)
        env = dict(
            os.environ,
            PATH=f"{tmp}{os.pathsep}{os.environ['PATH']}",
            STUB_ALL=str(tmp / "all"),
            STUB_FIXABLE=str(tmp / "fixable"),
            STUB_REPORT_RC=str(report_rc),
            STUB_GATE_RC=str(gate_rc),
            STUB_ARGS=str(tmp / "args"),
        )
        result = subprocess.run(
            ["bash", str(ATOM)], env=env, capture_output=True, text=True
        )
        args = (tmp / "args").read_text().split()
    return result, args


def warned(result):
    prefix = "::warning::no published fix for "
    return [
        line[len(prefix) :].split(",")[0]
        for line in result.stdout.splitlines()
        if line.startswith(prefix)
    ]


@unittest.skipUnless(shutil.which("node"), "node is not on PATH")
class NodeAuditTests(unittest.TestCase):
    def test_warns_advisories_without_a_fix(self):
        braces = advisory("GHSA-vfj7-8cjw-p6xm", 1001)
        xlsx = advisory("GHSA-4r6h-8v6p-xvw6", 1002)
        no_ghsa = advisory(None, 1234)
        lodash = advisory("GHSA-35jh-r3h4-6jhm", 1003)
        for as_list in (False, True):
            with self.subTest(as_list=as_list):
                result, args = run_atom(
                    report(braces, xlsx, no_ghsa, lodash, as_list=as_list),
                    report(lodash, as_list=as_list),
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(args, ["audit", "--ignore-unfixable"])
                self.assertEqual(
                    warned(result),
                    ["1234", "GHSA-4r6h-8v6p-xvw6", "GHSA-vfj7-8cjw-p6xm"],
                )

    def test_fixable_advisories_are_not_warned(self):
        lodash = advisory("GHSA-35jh-r3h4-6jhm", 1003)
        minimist = advisory("GHSA-xvch-5gv4-984h", 5678)
        result, args = run_atom(report(lodash, minimist), report(lodash, minimist))
        self.assertEqual(args, ["audit", "--ignore-unfixable"])
        self.assertEqual(warned(result), [])

    def test_gate_status_is_the_atom_status(self):
        lodash = advisory("GHSA-35jh-r3h4-6jhm", 1003)
        result, args = run_atom(report(lodash), report(lodash), gate_rc=1)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(args, ["audit", "--ignore-unfixable"])

    def test_unreadable_reports_warn_nothing(self):
        lodash = report(advisory("GHSA-35jh-r3h4-6jhm", 1003))
        for all_report, fixable_report, rc in [
            ("", "", 1),
            ("error: ConnectionRefused downloading advisories\n", "", 1),
            (lodash, "", 1),
            (lodash, '{"advisories": null}', 1),
            (lodash, '{"metadata": {}}', 1),
            (report({"id": "not-an-id"}), report(), 1),
            ("", "", 139),
        ]:
            with self.subTest(all=all_report, fixable=fixable_report, rc=rc):
                result, args = run_atom(all_report, fixable_report, rc)
                self.assertEqual(args, ["audit", "--ignore-unfixable"])
                self.assertEqual(warned(result), [])


if __name__ == "__main__":
    unittest.main()
