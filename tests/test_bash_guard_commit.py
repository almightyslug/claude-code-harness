from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.helpers import GIT_ENV, git_repo, hook_json, run_hook, temp_home

REASON = "Fix the message before the commit."
TASK_COMMENT = "def f():\n    # Task 3 fix\n    return 1\n"


class BashGuardCommitTest(unittest.TestCase):
    def setUp(self):
        self.home = temp_home()
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        self.repo = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)
        self.tmpdir = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmpdir, ignore_errors=True)
        git_repo(self.repo)

    def call(self, command: str) -> dict:
        payload = {
            "hook_event_name": "PreToolUse",
            "session_id": "A",
            "cwd": str(self.repo),
            "tool_name": "Bash",
            "tool_input": {"command": command},
        }
        cp = run_hook("bash_guard.py", payload, self.home, env={"TMPDIR": str(self.tmpdir)})
        return hook_json(cp)

    def reason(self, out: dict) -> str:
        spec = out["hookSpecificOutput"]
        self.assertEqual(spec["permissionDecision"], "deny")
        return spec["permissionDecisionReason"]

    def git(self, *args: str) -> None:
        subprocess.run(["git", *args], cwd=self.repo, env={**os.environ, **GIT_ENV}, check=True, capture_output=True)

    def test_commit_with_long_dash_rejected(self):
        reason = self.reason(self.call('git commit -m "Add parser — fast"'))
        self.assertIn(REASON, reason)
        self.assertIn("commit-message:1: long-dash", reason)

    def test_heredoc_commit_message_extracted(self):
        command = "git commit -m \"$(cat <<'EOF'\nAdd parser\n\nA robust parser.\nEOF\n)\""
        reason = self.reason(self.call(command))
        self.assertIn("commit-message:3: banned-word", reason)

    def test_clean_message_passes(self):
        self.assertEqual(self.call('git commit -m "Add parser"'), {})

    def test_message_file_checked(self):
        (self.repo / "msg.txt").write_text("Add a seamless parser\n")
        self.assertIn("banned-word", self.reason(self.call("git commit -F msg.txt")))

    def test_staged_file_checked(self):
        (self.repo / "a.py").write_text(TASK_COMMENT)
        self.git("add", "a.py")
        reason = self.reason(self.call('git commit -m "Add a"'))
        self.assertIn("a.py:2: task-reference", reason)

    def test_add_then_commit_in_one_command_checks_added_file(self):
        (self.repo / "a.py").write_text(TASK_COMMENT)
        self.assertEqual(self.call('git commit -m "Add a"'), {})
        reason = self.reason(self.call('git add a.py && git commit -m "Add a"'))
        self.assertIn("a.py:2: task-reference", reason)

    def test_text_lint_off_lets_the_commit_pass(self):
        payload = {
            "hook_event_name": "PreToolUse",
            "session_id": "A",
            "cwd": str(self.repo),
            "tool_name": "Bash",
            "tool_input": {"command": 'git commit -m "Add — x"'},
        }
        cp = run_hook("bash_guard.py", payload, self.home, env={"TMPDIR": str(self.tmpdir), "TEXT_LINT_OFF": "1"})
        self.assertEqual(hook_json(cp), {})


if __name__ == "__main__":
    unittest.main()
