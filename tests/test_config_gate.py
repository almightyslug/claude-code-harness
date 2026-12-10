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

    def spec_record(self, name: str = "spec.json") -> Path:
        record = self.repo / ".superpowers" / "stages" / "c" / name
        record.parent.mkdir(parents=True, exist_ok=True)
        record.write_text("{}")
        return record

    def grant(self, session: str) -> None:
        grants = self.home / ".claude" / "state" / "stage-grants"
        grants.mkdir(parents=True, exist_ok=True)
        (grants / session).write_text("")

    def decision(self, out: dict) -> str | None:
        return out.get("hookSpecificOutput", {}).get("permissionDecision")

    def test_spec_record_write_asks(self):
        work = self.worktree()
        record = self.spec_record()
        driver = self.spec_record("driver.json")
        settings = self.repo / ".claude" / "settings.json"
        rows = [
            ("main checkout", record, self.repo, False, "ask"),
            ("worktree to main record", record, work, False, "ask"),
            ("main checkout under grant", record, self.repo, True, "ask"),
            ("worktree under grant", record, work, True, "ask"),
            ("driver record", driver, self.repo, False, None),
            ("driver record under grant", driver, self.repo, True, None),
            ("settings under grant", settings, self.repo, True, None),
            ("settings without grant", settings, self.repo, False, "ask"),
        ]
        for index, (name, target, cwd, granted, expected) in enumerate(rows):
            session = f"S{index}"
            if granted:
                self.grant(session)
            with self.subTest(name):
                self.assertEqual(self.decision(self.call("PreToolUse", target, session=session, cwd=cwd)), expected)

    def test_spec_record_approval_holds_under_grant(self):
        record = self.spec_record()
        self.grant("G")
        self.assertEqual(self.decision(self.call("PreToolUse", record, session="G")), "ask")
        self.call("PostToolUse", record, session="G")
        self.assertEqual(self.call("PreToolUse", record, session="G"), {})


if __name__ == "__main__":
    unittest.main()
