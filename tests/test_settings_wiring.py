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

    def test_existing_hooks_kept(self):
        every = [
            hook["command"]
            for entries in SETTINGS["hooks"].values()
            for entry in entries
            for hook in entry["hooks"]
        ]
        for suffix in (
            "hooks/bash_guard.py",
            "hooks/agent_guard.py",
            "hooks/config_gate.py",
            "hooks/subagent_context.py",
            "tools/deferred.py remind",
        ):
            self.assertTrue(any(c.endswith(suffix) for c in every), suffix)

    def test_personal_choices_are_not_in_the_harness_settings(self):
        for key in PERSONAL_KEYS:
            with self.subTest(key=key):
                self.assertNotIn(key, SETTINGS)

    def test_no_personal_plugins_or_hooks(self):
        with self.subTest(item="plugin"):
            self.assertNotIn("humanizer@humanizer", SETTINGS.get("enabledPlugins", {}))
        with self.subTest(item="marketplace"):
            self.assertNotIn("humanizer", SETTINGS.get("extraKnownMarketplaces", {}))
        with self.subTest(item="hook"):
            named = [
                hook["command"]
                for entries in SETTINGS["hooks"].values()
                for entry in entries
                for hook in entry["hooks"]
                if "keep_awake.sh" in hook["command"]
            ]
            self.assertEqual(named, [])
        for path in ("claude/statusline-command.sh", "claude/hooks/keep_awake.sh"):
            with self.subTest(path=path):
                self.assertFalse((REPO / path).exists())

    def test_no_report_quarantine_left(self):
        named = [
            hook["command"]
            for entries in SETTINGS["hooks"].values()
            for entry in entries
            for hook in entry["hooks"]
            if "report_quarantine.py" in hook["command"]
        ]
        self.assertEqual(named, [])

    def test_no_orca_hooks(self):
        for event, entries in SETTINGS["hooks"].items():
            with self.subTest(event=event):
                self.assertTrue(entries)
                for entry in entries:
                    for hook in entry["hooks"]:
                        self.assertNotIn(".orca/", hook["command"])

    def test_no_push_deny_rule(self):
        deny = SETTINGS["permissions"]["deny"]
        self.assertEqual([d for d in deny if "push" in d], [])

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
