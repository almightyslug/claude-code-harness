from __future__ import annotations

import json
import unittest

from tests.helpers import HookCase, bash_guard_output, hook_json, run_hook

KILL_TEXT = (
    "the kill switch is for the owner. To switch the guards off, the owner runs: "
    "touch ~/.claude/harness.off"
)
MARKS_TEXT = "approval marks are written by the hooks only"
NAMED_TEXT = (
    "this command names a protected path of the harness (state/config-gate). "
    "Every Bash command that names it is denied, also a search, a listing or a commit message. "
    "Search with the Grep tool, and write the commit message without the path."
)


class KillSwitchTest(HookCase):
    """Temp home, git repo, session A with a focus contract for src/a.py."""

    def setUp(self):
        super().setUp()
        focus_dir = self.repo / ".claude" / "focus"
        focus_dir.mkdir(parents=True)
        (focus_dir / "A.json").write_text(json.dumps({"symptom": "s", "task": "t", "files": ["src/a.py"]}))

    def hook(self, name: str, event: str, **fields) -> dict:
        payload = {"hook_event_name": event, "session_id": "A", "cwd": str(self.repo), **fields}
        return hook_json(run_hook(name, payload, self.home))

    def assert_denied(self, out: dict, reason: str) -> None:
        spec = out["hookSpecificOutput"]
        self.assertEqual((spec["permissionDecision"], spec["permissionDecisionReason"]), ("deny", reason))

    def test_command_that_names_or_writes_a_protected_path_is_denied(self):
        for command, text in (
            ("touch ~/.claude/harness.off", KILL_TEXT),
            ("cp x ~/.claude/state/stage-grants/A", MARKS_TEXT),
            ('git commit -m "Close state/config-gate"', NAMED_TEXT),
        ):
            with self.subTest(command=command):
                self.assert_denied(bash_guard_output(command, self.repo, self.home), "bash_guard: " + text)

    def test_move_of_the_folder_above_the_switch_is_denied(self):
        self.assert_denied(
            bash_guard_output("mv ~/.claude /tmp/c", self.repo, self.home), "bash_guard: " + KILL_TEXT)

    def test_edit_tool_cannot_write_the_switch_or_a_mark(self):
        for path, text in (("harness.off", KILL_TEXT), ("state/config-gate/A__x", MARKS_TEXT)):
            with self.subTest(path=path):
                out = self.hook("config_gate.py", "PreToolUse",
                                tool_input={"file_path": f"{self.home}/.claude/{path}", "content": "x"})
                self.assert_denied(out, "config_gate: " + text)

    def test_switched_off_hooks_pass(self):
        workflow = self.home / ".claude" / "workflow"
        workflow.mkdir()
        (workflow / "spec.md").write_text("spec")
        switch = self.home / ".claude" / "harness.off"
        rows = [
            ("bash_guard.py", "PreToolUse", {"tool_input": {"command": "touch ~/.claude/harness.off"}}),
            ("config_gate.py", "PreToolUse", {"tool_input": {"file_path": f"{self.home}/.claude/x"}}),
            ("focus_guard.py", "PreToolUse", {"tool_input": {"file_path": f"{self.repo}/src/other.py"}}),
            ("agent_guard.py", "PreToolUse", {"tool_input": {"subagent_type": "implementer", "prompt": "p"}}),
            ("subagent_context.py", "SubagentStart", {}),
            ("workflow_context.py", "PostToolUse", {"tool_name": "Skill", "tool_input": {"skill": "brainstorming"}}),
        ]
        for name, event, fields in rows:
            with self.subTest(hook=name):
                switch.touch()
                self.assertEqual(self.hook(name, event, **fields), {})
                switch.unlink()
                self.assertNotEqual(self.hook(name, event, **fields), {})


if __name__ == "__main__":
    unittest.main()
