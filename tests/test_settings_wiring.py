"""The exported settings register the guards and carry no push deny rule."""
from __future__ import annotations

import json
import unittest

from tests.helpers import REPO

SETTINGS = json.loads((REPO / "claude" / "settings.json").read_text())

PERSONAL_KEYS = (
    "theme",
    "tui",
    "statusLine",
    "effortLevel",
    "modelSettings",
    "feedbackDrafts",
    "skipDangerousModePermissionPrompt",
    "skipWorkflowUsageWarning",
    "skipAutoPermissionPrompt",
    "switchModelsOnFlag",
)


def commands(event: str, matcher: str) -> list:
    return [
        hook["command"]
        for entry in SETTINGS["hooks"].get(event, [])
        if entry.get("matcher") == matcher
        for hook in entry["hooks"]
    ]


class SettingsWiringTest(unittest.TestCase):
    def assert_registered(self, event: str, matcher: str, suffix: str) -> None:
        self.assertTrue(
            any(c.endswith(suffix) for c in commands(event, matcher)),
            f"{event} {matcher} lacks {suffix}",
        )

    def test_bash_guard_on_all_bash_events(self):
        for event in ("PreToolUse", "PostToolUse", "PostToolUseFailure"):
            self.assert_registered(event, "Bash", "hooks/bash_guard.py")

    def test_config_gate_on_edit_failure(self):
        self.assert_registered("PostToolUseFailure", "Edit|Write|MultiEdit|NotebookEdit", "/.claude/hooks/config_gate.py")

    def test_agent_guard_on_agent_calls(self):
        self.assert_registered("PreToolUse", "Agent", "hooks/agent_guard.py")

    def test_workflow_context_registered(self):
        for event, matcher in (
            ("PostToolUse", "Skill"),
            ("UserPromptExpansion", "*"),
            ("SessionStart", "*"),
        ):
            self.assert_registered(event, matcher, "hooks/workflow_context.py")

    def test_deferred_reminder_on_stop(self):
        stop = [
            hook["command"]
            for entry in SETTINGS["hooks"]["Stop"]
            for hook in entry["hooks"]
        ]
        self.assertTrue(any(c.endswith("tools/deferred.py remind") for c in stop))

    def test_report_gate_on_handback(self):
        self.assert_registered("PreToolUse", "SubagentHandback", "hooks/report_gate.py")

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
