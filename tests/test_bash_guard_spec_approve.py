"""bash_guard.py: the owner prompt of the spec approvals."""
from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.helpers import git_repo, hook_json, run_hook, temp_home
from tests.stage_helpers import SPEC_REL, build_spec_cycle

SPEC_DIR = "docs/superpowers/specs"
RECORD = ".superpowers/stages/2026-10-19-x/spec.json"
STAGE = "python3 ~/.claude/tools/stage.py"
APPROVE = "spec " + "approve"
TAIL = " Declining records nothing."


def approve(kind: str, spec: str = SPEC_REL) -> str:
    return f"{STAGE} {APPROVE} {kind} --spec {spec}"


class BashGuardSpecApproveTest(unittest.TestCase):
    def setUp(self):
        self.home = temp_home()
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        self.repo = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)
        git_repo(self.repo)
        build_spec_cycle(self.repo, 6)

    def call(self, command: str) -> dict:
        payload = {
            "hook_event_name": "PreToolUse",
            "session_id": "A",
            "cwd": str(self.repo),
            "tool_name": "Bash",
            "tool_input": {"command": command},
        }
        return hook_json(run_hook("bash_guard.py", payload, self.home))

    def set_errors(self, value: object) -> None:
        path = self.repo / RECORD
        record = json.loads(path.read_text())
        record["jev"]["errors"] = value
        path.write_text(json.dumps(record))

    def assert_asks(self, command: str, text: str) -> None:
        out = self.call(command)["hookSpecificOutput"]
        self.assertEqual(out["permissionDecision"], "ask")
        self.assertEqual(out["permissionDecisionReason"], f"bash_guard: {text}")

    def test_prompt_texts(self):
        self.set_errors(2)
        coverage = (
            "this records that the plan stage of 2026-10-19-x may start although Jev returned "
            "{} errors." + TAIL
        )
        rows = [
            ("contract", approve("contract"),
             "this records your approval of the contract of 2026-10-19-x: 1 items." + TAIL),
            ("coverage", approve("coverage"), coverage.format(2)),
            ("no-ux", approve("no-ux"),
             "this records that the spec of 2026-10-19-x changes nothing a user sees, "
             "so the UX review is skipped." + TAIL),
            ("logic-review", approve("logic-review"),
             "this records that you decided the findings that are open after round 2 of the "
             "logic review of 2026-10-19-x." + TAIL),
            ("no-analyzers", approve("no-analyzers"),
             "this records that the plan check of 2026-10-19-x skips the analyzer check for this cycle." + TAIL),
            ("unreadable spec", approve("contract", "nowhere/2026-10-19-y-design.md"),
             "this records your approval of the contract of 2026-10-19-y: ? items." + TAIL),
            ("no kind", f"python3 stage.py {APPROVE}", "this records an approval of the spec stage." + TAIL),
        ]
        for label, command, text in rows:
            with self.subTest(label):
                self.assert_asks(command, text)
        for label, value in (("text errors", "2; approve all"), ("bool errors", True), ("absent", None)):
            with self.subTest(label):
                self.set_errors(value)
                self.assert_asks(approve("coverage"), coverage.format("?"))

    def test_chain_and_env_prefix_ask(self):
        spec = str(self.repo / SPEC_REL)
        text = "this records that the spec of 2026-10-19-x changes nothing a user sees, so the UX review is skipped." + TAIL
        for command in (f"cd /tmp && {approve('no-ux', spec)}", f"FOO=1 {approve('no-ux', spec)}"):
            with self.subTest(command=command):
                self.assert_asks(command, text)

    def test_other_spec_commands_pass(self):
        self.assertEqual(self.call(f"{STAGE} spec next --spec {self.repo / SPEC_REL}"), {})


if __name__ == "__main__":
    unittest.main()
