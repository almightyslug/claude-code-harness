"""An approval for a guard file of the harness holds for that one file."""
from __future__ import annotations

import json
import os
import time
import unittest
from pathlib import Path

from tests.helpers import HookCase, hook_json, run_hook

GUARD_TEXT = (
    "this edits a guard of the harness ({path}). "
    "Approving allows edits of this one file for the rest of this session."
)
REPEAT_TEXT = (
    "the approval prompt for {path} was shown less than 2 minutes ago. "
    "If the prompt is still open, wait for the owner's answer; "
    "if the owner declined it, retry after 2 minutes."
)
FOLDER_TEXT = "this edits the guard folder {path} of the harness. Approving allows this one command."


class ConfigGateGuardTest(HookCase):
    """Temp home, git repo without a focus contract, session S, Write payloads to config_gate.py."""

    def setUp(self):
        super().setUp()
        self.hooks = self.home / ".claude" / "hooks"

    def call(self, event: str, path: Path) -> dict:
        payload = {
            "hook_event_name": event,
            "session_id": "S",
            "cwd": str(self.repo),
            "tool_name": "Write",
            "tool_input": {"file_path": str(path)},
        }
        return hook_json(run_hook("config_gate.py", payload, self.home))

    def assert_decision(self, out: dict, kind: str, reason: str) -> None:
        spec = out["hookSpecificOutput"]
        self.assertEqual(spec["permissionDecision"], kind)
        self.assertEqual(spec["permissionDecisionReason"], "config_gate: " + reason)

    def test_guard_file_asks_per_file(self):
        target = self.hooks / "a.py"
        self.assert_decision(
            self.call("PreToolUse", target), "ask", GUARD_TEXT.format(path="~/.claude/hooks/a.py"))
        self.call("PostToolUse", target)
        self.assertEqual(self.call("PreToolUse", target), {})
        self.assert_decision(
            self.call("PreToolUse", self.hooks / "b.py"), "ask",
            GUARD_TEXT.format(path="~/.claude/hooks/b.py"))

    def test_each_settings_file_is_a_guard(self):
        ordinary = self.home / ".claude" / "skills" / "x.md"
        self.call("PreToolUse", ordinary)
        self.call("PostToolUse", ordinary)
        rows = [
            (self.home / ".claude" / "settings.json", "~/.claude/settings.json"),
            (self.repo / ".claude" / "settings.local.json", ".claude/settings.local.json"),
        ]
        for target, shown in rows:
            with self.subTest(target=shown):
                self.assert_decision(self.call("PreToolUse", target), "ask", GUARD_TEXT.format(path=shown))

    def test_guard_approval_writes_no_session_mark(self):
        self.call("PostToolUse", self.hooks / "a.py")
        out = self.call("PreToolUse", self.home / ".claude" / "skills" / "x.md")
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "ask")

    def test_second_edit_is_denied_for_two_minutes(self):
        target = self.hooks / "a.py"
        self.assertEqual(self.call("PreToolUse", target)["hookSpecificOutput"]["permissionDecision"], "ask")
        self.assert_decision(
            self.call("PreToolUse", target), "deny", REPEAT_TEXT.format(path="~/.claude/hooks/a.py"))
        [mark] = (self.home / ".claude" / "state" / "config-gate").glob("*.prompt")
        old = time.time() - 121
        os.utime(mark, (old, old))
        self.assertEqual(self.call("PreToolUse", target)["hookSpecificOutput"]["permissionDecision"], "ask")

    def test_grant_passes_guard_file(self):
        grants = self.home / ".claude" / "state" / "stage-grants"
        grants.mkdir(parents=True)
        (grants / "S").touch()
        self.assertEqual(self.call("PreToolUse", self.hooks / "a.py"), {})


class BashGuardGuardTest(HookCase):
    """Temp home, git repo, TMPDIR in a temp folder; session A has a focus contract for src/a.py,
    session B has none."""

    def setUp(self):
        super().setUp()
        focus_dir = self.repo / ".claude" / "focus"
        focus_dir.mkdir(parents=True)
        (focus_dir / "A.json").write_text(json.dumps(
            {"symptom": "s", "task": "t", "files": ["src/a.py"]}))

    def call(self, command: str, event: str = "PreToolUse", session: str = "A") -> dict:
        payload = {
            "hook_event_name": event,
            "session_id": session,
            "cwd": str(self.repo),
            "tool_name": "Bash",
            "tool_input": {"command": command},
        }
        # The repo lives under the default TMPDIR, which the guard treats as a safe location.
        cp = run_hook("bash_guard.py", payload, self.home, env={"TMPDIR": str(self.tmpdir)})
        return hook_json(cp)

    def assert_decision(self, out: dict, kind: str, reason: str) -> None:
        spec = out["hookSpecificOutput"]
        self.assertEqual(spec["permissionDecision"], kind)
        self.assertEqual(spec["permissionDecisionReason"], "bash_guard: " + reason)

    def test_bash_guard_file_asks_per_file(self):
        command = "echo x > ~/.claude/hooks/a.py"
        self.assert_decision(self.call(command), "ask", GUARD_TEXT.format(path="~/.claude/hooks/a.py"))
        self.call(command, event="PostToolUse")
        self.assertEqual(self.call(command), {})
        self.assert_decision(
            self.call("echo x > ~/.claude/hooks/b.py"), "ask", GUARD_TEXT.format(path="~/.claude/hooks/b.py"))

    def test_joined_prompt(self):
        command = "echo x > ~/.claude/hooks/a.py; echo y > ~/.claude/settings.json; echo z > ~/.claude/skills/n.md"
        self.assert_decision(self.call(command), "ask", (
            "this edits a guard of the harness (~/.claude/hooks/a.py).\n"
            "this edits a guard of the harness (~/.claude/settings.json).\n"
            "this command writes agent configuration (.claude/skills/n.md).\n"
            "Approving allows, for the rest of this session: edits of ~/.claude/hooks/a.py, "
            "~/.claude/settings.json; and every other edit of agent configuration in this project."
        ))
        self.call(command, event="PostToolUse")
        self.assertEqual(self.call("echo x > ~/.claude/hooks/a.py"), {})
        self.assertEqual(self.call("echo x > ~/.claude/skills/m.md"), {})
        self.assert_decision(
            self.call("echo x > ~/.claude/hooks/c.py"), "ask", GUARD_TEXT.format(path="~/.claude/hooks/c.py"))

    def test_folder_guard_asks_every_run(self):
        reason = FOLDER_TEXT.format(path="~/.claude/hooks")
        command = "mv ~/.claude/hooks /tmp/old-hooks"
        self.assert_decision(self.call(command, session="B"), "ask", reason)
        self.call(command, event="PostToolUse", session="B")
        self.assert_decision(self.call(command, session="B"), "ask", reason)


if __name__ == "__main__":
    unittest.main()
