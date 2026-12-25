from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.helpers import GIT_ENV, HookCase, hook_json, run_hook


class ConfigGateTest(HookCase):
    def call(self, event: str, path: Path, cwd: Path | None = None):
        payload = {
            "hook_event_name": event,
            "session_id": "S",
            "cwd": str(cwd or self.repo),
            "tool_name": "Write",
            "tool_input": {"file_path": str(path)},
        }
        return hook_json(run_hook("config_gate.py", payload, self.home))

    def worktree(self) -> Path:
        folder = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        work = folder / "W"
        subprocess.run(
            ["git", "worktree", "add", "-q", str(work)],
            cwd=self.repo, env={**os.environ, **GIT_ENV}, check=True,
        )
        return work

    def test_config_gate_does_not_ask_for_focus_file(self):
        out = self.call("PreToolUse", self.repo / ".claude" / "focus" / "A.json")
        self.assertEqual(out, {})

    def test_marker_from_main_covers_worktree(self):
        work = self.worktree()
        target = self.home / ".claude" / "x"
        self.call("PostToolUse", target)
        self.assertEqual(self.call("PreToolUse", target, cwd=work), {})

    def test_grant_opens_settings_and_not_the_files_of_the_owner(self):
        grants = self.home / ".claude" / "state" / "stage-grants"
        grants.mkdir(parents=True)
        (grants / "S").write_text("")
        record = self.repo / ".superpowers" / "stages" / "c" / "spec.json"
        record.parent.mkdir(parents=True)
        record.write_text("{}")
        out = self.call("PreToolUse", record, cwd=self.worktree())
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "ask")
        self.assertEqual(self.call("PreToolUse", self.repo / ".claude" / "settings.json"), {})
        out = self.call("PreToolUse", self.home / ".claude" / "disk-space.json")
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")


if __name__ == "__main__":
    unittest.main()
