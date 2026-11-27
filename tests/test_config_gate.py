from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.helpers import GIT_ENV, git_repo, hook_json, run_hook, temp_home


class ConfigGateTest(unittest.TestCase):
    def setUp(self):
        self.home = temp_home()
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        self.repo = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)
        git_repo(self.repo)

    def call(self, event: str, path: Path, session: str = "S", cwd: Path | None = None):
        payload = {
            "hook_event_name": event,
            "session_id": session,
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

    def test_config_gate_asks_once_per_session(self):
        target = self.repo / ".claude" / "settings.json"
        first = self.call("PreToolUse", target)
        self.assertEqual(first["hookSpecificOutput"]["permissionDecision"], "ask")
        self.call("PostToolUse", target)
        self.assertEqual(self.call("PreToolUse", target), {})

    def test_marker_from_main_covers_worktree(self):
        work = self.worktree()
        target = self.home / ".claude" / "x"
        self.call("PostToolUse", target)
        self.assertEqual(self.call("PreToolUse", target, cwd=work), {})

    def test_marker_from_worktree_covers_main(self):
        work = self.worktree()
        target = self.home / ".claude" / "x"
        self.call("PostToolUse", target, cwd=work)
        self.assertEqual(self.call("PreToolUse", target), {})

    def test_worktree_claude_folder_still_protected(self):
        work = self.worktree()
        out = self.call("PreToolUse", work / ".claude" / "settings.json", session="N", cwd=work)
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "ask")


if __name__ == "__main__":
    unittest.main()
