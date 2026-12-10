from __future__ import annotations

import json
import shutil
import unittest
from pathlib import Path

from tests.helpers import bash_guard_output, temp_home

MANAGED = Path("Library", "Application Support", "ClaudeCode")


def denial_text(pattern: str, single: str) -> str:
    return (
        f"bash_guard: `{pattern}` runs outside the sandbox only when the whole command is one such call. "
        "Inside this command it runs in the sandbox and fails with a misleading error. "
        f"Run it as its own Bash call: `{single}`. Put no |, &&, ;, cd or VAR= around it, "
        "and process its output in the next call."
    )


class BashGuardExcludedTest(unittest.TestCase):
    """Managed settings exclude `acme *` and `gh *`; a drop-in excludes `node scan.mjs *`."""

    def setUp(self):
        self.home = temp_home()
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        self.prefix = self.home / "root"
        managed = self.prefix / MANAGED
        (managed / "managed-settings.d").mkdir(parents=True)
        (managed / "managed-settings.json").write_text(
            json.dumps({"sandbox": {"excludedCommands": ["acme *", "gh *"]}})
        )
        (managed / "managed-settings.d" / "60-x.json").write_text(
            json.dumps({"sandbox": {"excludedCommands": ["node scan.mjs *"]}})
        )

    def call(self, command: str) -> dict:
        return bash_guard_output(command, self.home, self.home, {"HARNESS_ROOT_PREFIX": str(self.prefix)})

    def test_compound_excluded_command_is_denied_with_its_single_form(self):
        for command, pattern, single in (
            ("acme account list 2>&1 | head -5", "acme *", "acme account list 2>&1"),
            ("cd /tmp && gh pr list", "gh *", "gh pr list"),
            ("gh pr list; echo done", "gh *", "gh pr list"),
            ("FOO=1 acme exec x", "acme *", "acme exec x"),
            ("rtk gh pr view 1 | head", "gh *", "gh pr view 1"),
            ("node scan.mjs --all | tail -3", "node scan.mjs *", "node scan.mjs --all"),
            ("env A=1 gh pr list", "gh *", "gh pr list"),
        ):
            with self.subTest(command=command):
                spec = self.call(command)["hookSpecificOutput"]
                self.assertEqual(spec["permissionDecision"], "deny")
                self.assertEqual(spec["permissionDecisionReason"], denial_text(pattern, single))

    def test_single_excluded_command_and_other_commands_pass(self):
        for command in (
            "acme account list 2>&1",
            "gh pr list --limit 1",
            "rtk gh pr list",
            "ps aux | grep widget",
            "node other.mjs | head",
            "echo acme | cat",
        ):
            with self.subTest(command=command):
                self.assertEqual(self.call(command), {})

    def test_no_managed_settings_pass(self):
        shutil.rmtree(self.prefix / MANAGED)
        self.assertEqual(self.call("acme account list | head"), {})


if __name__ == "__main__":
    unittest.main()
