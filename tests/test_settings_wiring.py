"""The exported settings register the guards and deny a read of the key files."""
from __future__ import annotations

import json
import unittest

from tests.helpers import REPO

SETTINGS = json.loads((REPO / "claude" / "settings.json").read_text())

EDITS = "Edit|Write|MultiEdit|NotebookEdit"
REGISTERED = (
    ("PreToolUse", EDITS, "hooks/focus_guard.py"),
    ("PreToolUse", EDITS, "hooks/config_gate.py"),
    ("PostToolUse", EDITS, "hooks/config_gate.py"),
    ("PostToolUseFailure", EDITS, "hooks/config_gate.py"),
    ("PreToolUse", "Bash", "hooks/bash_guard.py"),
    ("PostToolUse", "Bash", "hooks/bash_guard.py"),
    ("PostToolUseFailure", "Bash", "hooks/bash_guard.py"),
    ("PreToolUse", "Agent|SendMessage", "hooks/agent_guard.py"),
    ("PreToolUse", "SubagentHandback", "hooks/report_gate.py"),
    ("PostToolUse", "Skill", "hooks/workflow_context.py"),
    ("UserPromptExpansion", "*", "hooks/workflow_context.py"),
    ("SessionStart", "*", "hooks/workflow_context.py"),
    ("SubagentStart", None, "hooks/subagent_context.py"),
    ("Stop", None, "tools/deferred.py remind"),
)


def commands(event: str, matcher: str | None) -> list:
    return [
        hook["command"]
        for entry in SETTINGS["hooks"].get(event, [])
        if entry.get("matcher") == matcher
        for hook in entry["hooks"]
    ]


class SettingsWiringTest(unittest.TestCase):
    def test_each_guard_is_registered(self):
        for event, matcher, suffix in REGISTERED:
            with self.subTest(event=event, matcher=matcher, hook=suffix):
                self.assertTrue(any(c.endswith(suffix) for c in commands(event, matcher)), commands(event, matcher))

    def test_key_files_denied_to_read(self):
        deny = SETTINGS["permissions"]["deny"]
        for rule in (
            "Read(~/.env/**)",
            "Read(~/.ssh/**)",
            "Read(~/.aws/credentials)",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, deny)


if __name__ == "__main__":
    unittest.main()
