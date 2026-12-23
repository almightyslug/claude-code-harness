from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

from tests.helpers import hook_json, run_hook, temp_home

REPLACE = "bash_guard: this command replaces the guards in ~/.claude with the files of the repository"


class BashGuardInstallTest(unittest.TestCase):
    """Session "A" has no focus contract and no stage grant. H holds install.sh and claude/hooks; P holds install.sh only."""

    def setUp(self):
        self.home = temp_home()
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        base = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, base, ignore_errors=True)
        self.h = base / "H"
        self.p = base / "P"
        (self.h / "claude" / "hooks").mkdir(parents=True)
        self.p.mkdir()
        for folder in (self.h, self.p):
            (folder / "install.sh").write_text("#!/bin/sh\n")

    def call(self, command: str, cwd: Path, event: str = "PreToolUse") -> dict:
        payload = {
            "hook_event_name": event,
            "session_id": "A",
            "cwd": str(cwd),
            "tool_name": "Bash",
            "tool_input": {"command": command},
        }
        return hook_json(run_hook("bash_guard.py", payload, self.home))

    def assert_ask(self, out: dict, reason: str) -> None:
        spec = out["hookSpecificOutput"]
        self.assertEqual(spec["permissionDecision"], "ask")
        self.assertEqual(spec["permissionDecisionReason"], reason)

    def test_installer_asks_every_run(self):
        self.assert_ask(self.call("./install.sh", self.h), REPLACE)
        self.call("./install.sh", self.h, event="PostToolUse")
        self.assert_ask(self.call("./install.sh", self.h), REPLACE)

    def test_other_installers_pass(self):
        self.assertEqual(self.call("./install.sh", self.p), {})
        self.assertEqual(self.call(f"cat {self.h}/install.sh", self.p), {})

    def test_grant_passes_installer(self):
        grants = self.home / ".claude" / "state" / "stage-grants"
        grants.mkdir(parents=True)
        (grants / "A").write_text("")
        self.assertEqual(self.call("./install.sh", self.h), {})
