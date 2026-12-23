from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from tests.helpers import GIT_ENV, HOOKS, git_repo, temp_home
from tests.test_kill_switch import KILL_TEXT, named_text

ASK_TAIL = (
    ". Approving runs this one command without the check. Every command asks until {hook} is fixed; "
    "to stop the prompts, the owner runs: touch ~/.claude/harness.off"
)


def ask_reason(hook: str, error: str) -> str:
    return f"{hook}: internal error, the check did not run: {error}" + ASK_TAIL.format(hook=hook)


def check_failed_reason(hook: str, error: str) -> str:
    return (
        f"{hook}: the check for protected paths of the harness failed on this command ({error}). "
        "The command is denied; write it in a simpler form."
    )


def run_home_hook(name: str, payload: dict | str, home: Path, env: dict | None = None) -> subprocess.CompletedProcess:
    """Run the hook that sits in the hooks folder of the temp home, so a broken helper there is loaded."""
    full_env = {**os.environ, **GIT_ENV, "HOME": str(home), **(env or {})}
    stdin = payload if isinstance(payload, str) else json.dumps(payload)
    return subprocess.run(
        [sys.executable, str(home / ".claude" / "hooks" / name)],
        input=stdin, capture_output=True, text=True, env=full_env, timeout=60,
    )


class GuardErrorTest(unittest.TestCase):
    """Temp home with copies of the hooks, a git repo as the folder, session A without a focus contract or marks."""

    def setUp(self):
        self.home = temp_home()
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        self.repo = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)
        git_repo(self.repo)

    def break_helper(self, name: str, message: str = "boom") -> None:
        (self.home / ".claude" / "hooks" / name).write_text(f"raise RuntimeError({message!r})\n")

    def bash_payload(self, command: str, event: str = "PreToolUse") -> dict:
        return {
            "hook_event_name": event, "session_id": "A", "cwd": str(self.repo),
            "tool_name": "Bash", "tool_input": {"command": command},
        }

    def write_payload(self, path: str, event: str = "PreToolUse") -> dict:
        return {
            "hook_event_name": event, "session_id": "A", "cwd": str(self.repo),
            "tool_name": "Write", "tool_input": {"file_path": path, "content": "x"},
        }

    def decision(self, cp: subprocess.CompletedProcess) -> tuple[str, str]:
        spec = json.loads(cp.stdout)["hookSpecificOutput"]
        return spec["permissionDecision"], spec["permissionDecisionReason"]

    def test_broken_helper_asks(self):
        self.break_helper("_destructive.py")
        cp = run_home_hook("bash_guard.py", self.bash_payload("ls"), self.home)
        self.assertEqual(self.decision(cp), ("ask", ask_reason("bash_guard", "RuntimeError: boom")))
        self.break_helper("_paths.py")
        cp = run_home_hook("config_gate.py", self.write_payload(str(self.home / ".claude" / "x")), self.home)
        self.assertEqual(self.decision(cp), ("ask", ask_reason("config_gate", "RuntimeError: boom")))

    def test_brace_expansion_over_cap_denies(self):
        groups = "{a,b}" * 22
        for name, payload in (
            ("bash_guard.py", self.bash_payload(f"echo x > x{groups}; touch ~/.claude/harness.o''ff")),
            ("config_gate.py", self.write_payload(str(self.home / ".claude" / "hooks" / "a") + groups)),
        ):
            hook = name[:-3]
            with self.subTest(hook=hook):
                started = time.monotonic()
                cp = run_home_hook(name, payload, self.home)
                self.assertLess(time.monotonic() - started, 2)
                self.assertEqual((cp.returncode, cp.stderr), (0, ""))
                reason = check_failed_reason(hook, "ValueError: the brace expansion exceeds 4096 words")
                self.assertEqual(self.decision(cp), ("deny", reason))

    def test_kill_switch_works_with_broken_helper(self):
        self.break_helper("_paths.py")
        (self.home / ".claude" / "harness.off").touch()
        for name, payload in (
            ("bash_guard.py", self.bash_payload("ls")),
            ("config_gate.py", self.write_payload(str(self.home / ".claude" / "x"))),
        ):
            with self.subTest(hook=name):
                cp = run_home_hook(name, payload, self.home)
                self.assertEqual((cp.stdout, cp.returncode), ("", 0))

if __name__ == "__main__":
    unittest.main()
