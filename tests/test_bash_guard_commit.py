from __future__ import annotations

import unittest

from tests.helpers import HookCase, hook_json, run_hook

TASK_COMMENT = "def f():\n    # Task 3 fix\n    return 1\n"


class BashGuardCommitTest(HookCase):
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

    def test_heredoc_commit_message_extracted(self):
        command = "git commit -m \"$(cat <<'EOF'\nAdd parser\n\nA robust parser.\nEOF\n)\""
        reason = self.reason(self.call(command))
        self.assertIn("commit-message:3: banned-word", reason)

    def test_add_then_commit_in_one_command_checks_added_file(self):
        (self.repo / "a.py").write_text(TASK_COMMENT)
        self.assertEqual(self.call('git commit -m "Add a"'), {})
        reason = self.reason(self.call('git add a.py && git commit -m "Add a"'))
        self.assertIn("a.py:2: task-reference", reason)


if __name__ == "__main__":
    unittest.main()
