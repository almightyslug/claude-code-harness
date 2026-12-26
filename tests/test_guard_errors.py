from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path

from tests.helpers import GIT_ENV, HookCase

ASK_TAIL = (
    ". Approving runs this one command without the check. Every command asks until {hook} is fixed; "
    "to stop the prompts, the owner runs: touch ~/.claude/harness.off"
)


def ask_reason(hook: str, error: str) -> str:
    return f"{hook}: internal error, the check did not run: {error}" + ASK_TAIL.format(hook=hook)


def run_home_hook(
    name: str, payload: dict, home: Path, env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess:
    """Run the hook that sits in the hooks folder of the temp home, so a broken helper there is loaded."""
    full_env = {**os.environ, **GIT_ENV, "HOME": str(home), **(env or {})}
    return subprocess.run(
        [sys.executable, str(home / ".claude" / "hooks" / name)],
        input=json.dumps(payload), capture_output=True, text=True, env=full_env, timeout=60,
    )


class GuardErrorTest(HookCase):
    """Temp home with copies of the hooks, a git repo as the folder, session A without a focus contract or marks."""

    def break_helper(self, name: str) -> None:
        (self.home / ".claude" / "hooks" / name).write_text("raise RuntimeError('boom')\n")

    def bash_payload(self, command: str) -> dict:
        return {
            "hook_event_name": "PreToolUse", "session_id": "A", "cwd": str(self.repo),
            "tool_name": "Bash", "tool_input": {"command": command},
        }

    def write_payload(self, path: str) -> dict:
        return {
            "hook_event_name": "PreToolUse", "session_id": "A", "cwd": str(self.repo),
            "tool_name": "Write", "tool_input": {"file_path": path, "content": "x"},
        }

    def decision(self, cp: subprocess.CompletedProcess) -> tuple[str, str]:
        spec = json.loads(cp.stdout)["hookSpecificOutput"]
        return spec["permissionDecision"], spec["permissionDecisionReason"]

    def test_broken_helper_asks(self):
        self.break_helper("_danger.py")
        cp = run_home_hook("bash_guard.py", self.bash_payload("ls"), self.home)
        self.assertEqual(self.decision(cp), ("ask", ask_reason("bash_guard", "RuntimeError: boom")))
        self.break_helper("_paths.py")
        cp = run_home_hook("config_gate.py", self.write_payload(str(self.home / ".claude" / "x")), self.home)
        self.assertEqual(self.decision(cp), ("ask", ask_reason("config_gate", "RuntimeError: boom")))
        (self.home / ".claude" / "harness.off").touch()
        cp = run_home_hook("bash_guard.py", self.bash_payload("ls"), self.home)
        self.assertEqual((cp.stdout, cp.returncode), ("", 0))
        cp = run_home_hook("config_gate.py", self.write_payload(str(self.home / ".claude" / "x")), self.home)
        self.assertEqual((cp.stdout, cp.returncode), ("", 0))

    def test_no_decision_of_cc_safety_net_asks(self):
        # /usr/bin and /bin hold git and no node.
        cp = run_home_hook("bash_guard.py", self.bash_payload("ls"), self.home, {"PATH": "/usr/bin:/bin"})
        error = "FileNotFoundError: [Errno 2] No such file or directory: 'node'"
        self.assertEqual(self.decision(cp), ("ask", ask_reason("bash_guard", error)))
        rules = self.home / ".claude/hooks/cc-safety-net/config/rules/harness/rulebook.json"
        rules.write_text("{")
        cp = run_home_hook("bash_guard.py", self.bash_payload("ls"), self.home)
        error = "RuntimeError: cc-safety-net gave no decision: Error: the rulebook of the harness did not load"
        self.assertEqual(self.decision(cp), ("ask", ask_reason("bash_guard", error)))

    def test_brace_expansion_over_cap_denies(self):
        command = "echo x > x" + "{a,b}" * 22 + "; touch ~/.claude/harness.o''ff"
        started = time.monotonic()
        cp = run_home_hook("bash_guard.py", self.bash_payload(command), self.home)
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual((cp.returncode, cp.stderr), (0, ""))
        self.assertEqual(self.decision(cp), ("deny", (
            "bash_guard: the check for protected paths of the harness failed on this command "
            "(ValueError: the brace expansion exceeds 4096 words). "
            "The command is denied; write it in a simpler form."
        )))


if __name__ == "__main__":
    unittest.main()
