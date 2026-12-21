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

    def test_message_cut_at_300(self):
        self.break_helper("_destructive.py", "x" * 400)
        cp = run_home_hook("bash_guard.py", self.bash_payload("ls"), self.home)
        self.assertEqual(self.decision(cp)[1], ask_reason("bash_guard", "RuntimeError: " + "x" * 300))

    def test_post_events_stay_silent(self):
        self.break_helper("_destructive.py")
        self.break_helper("_paths.py")
        for event in ("PostToolUse", "PostToolUseFailure"):
            for name, payload in (
                ("bash_guard.py", self.bash_payload("ls", event)),
                ("config_gate.py", self.write_payload(str(self.home / ".claude" / "x"), event)),
            ):
                with self.subTest(event=event, hook=name):
                    cp = run_home_hook(name, payload, self.home)
                    self.assertEqual((cp.stdout, cp.returncode), ("", 0))

    def test_failed_git_diff_asks(self):
        plain = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, plain, ignore_errors=True)
        (plain / "missing").mkdir()
        payload = {**self.bash_payload('git -C missing commit -m "x"'), "cwd": str(plain)}
        cp = run_home_hook("bash_guard.py", payload, self.home)
        kind, reason = self.decision(cp)
        self.assertEqual(kind, "ask")
        self.assertTrue(
            reason.startswith("bash_guard: internal error, the check did not run: RuntimeError: "), reason,
        )

    def test_broken_helper_still_denies_kill_switch(self):
        touch = "touch ~/.claude/harness.off"
        quoted = "cd ~/.claude && touch harness.o''ff"
        self.break_helper("_paths.py")
        cp = run_home_hook("bash_guard.py", self.bash_payload(touch), self.home)
        self.assertEqual(self.decision(cp), ("deny", "bash_guard: " + named_text("harness.off")))
        cp = run_home_hook("config_gate.py", self.write_payload(str(self.home / ".claude" / "harness.off")), self.home)
        self.assertEqual(self.decision(cp), ("deny", "config_gate: " + KILL_TEXT))
        for helper in ("_secrets.py", "_deferred.py"):
            for name in ("_paths.py", "_secrets.py", "_deferred.py"):
                shutil.copy(HOOKS / name, self.home / ".claude" / "hooks" / name)
            self.break_helper(helper)
            for command in (touch, quoted):
                with self.subTest(helper=helper, command=command):
                    cp = run_home_hook("bash_guard.py", self.bash_payload(command), self.home)
                    self.assertEqual(self.decision(cp), ("deny", "bash_guard: " + KILL_TEXT))

    def test_failed_protected_check_denies(self):
        protect = self.home / ".claude" / "hooks" / "_protect.py"
        protect.write_text(protect.read_text() + "\n\ndef protected_denial(real):\n    raise RuntimeError('x' * 400)\n")
        for name, payload in (
            ("bash_guard.py", self.bash_payload("touch notes.txt")),
            ("config_gate.py", self.write_payload(str(self.repo / "notes.txt"))),
        ):
            with self.subTest(hook=name):
                cp = run_home_hook(name, payload, self.home)
                self.assertEqual(self.decision(cp), ("deny", check_failed_reason(name[:-3], "RuntimeError: " + "x" * 300)))

    def test_deep_brace_write_decides(self):
        path = str(self.home / ".claude" / "hooks" / "a") + "{," * 1000 + "}" * 1000
        cp = run_home_hook("config_gate.py", self.write_payload(path), self.home)
        self.assertEqual((cp.returncode, cp.stderr), (0, ""))
        self.assertEqual(self.decision(cp)[0], "ask")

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

    def test_protected_match_bounded(self):
        hooks = str(self.home / ".claude" / "hooks")
        kill = "; touch ~/.claude/harness.o''ff"
        many_groups = " ".join(f"x{i}" + "{a,b}" * 12 for i in range(40))
        long_leaves = " ".join(f"/t{i}" + "/a" * 1500 + "{a,b}" * 6 + "/*" for i in range(8))
        wide_group = "{" + ",".join(str(i) for i in range(38)) + "}"
        rows = [
            ("bash_guard.py", self.bash_payload("touch " + many_groups + kill),
             ("deny", check_failed_reason("bash_guard", "ValueError: the brace expansion exceeds 4096 words"))),
            ("bash_guard.py", self.bash_payload("touch " + long_leaves + kill),
             ("deny", check_failed_reason("bash_guard", "ValueError: the brace expansion exceeds 2097152 characters"))),
            ("config_gate.py", self.write_payload(hooks + "/a" * 25000 + wide_group),
             ("deny", check_failed_reason("config_gate", "ValueError: the pattern exceeds 8192 characters"))),
            ("config_gate.py", self.write_payload(hooks + "/a" + "{" * 8000), None),
        ]
        plain = {"bash_guard.py": self.bash_payload("true"),
                 "config_gate.py": self.write_payload(str(self.home / "plain.txt"))}

        def elapsed(name, payload):
            started = time.monotonic()
            return run_home_hook(name, payload, self.home), time.monotonic() - started

        for name, payload, expected in rows:
            with self.subTest(hook=name, tool_input=str(payload["tool_input"])[:80]):
                # The bound is on the matching work: a slow machine pays the interpreter start in both calls.
                _, startup = elapsed(name, plain[name])
                cp, total = elapsed(name, payload)
                self.assertLess(total - startup, 10)
                self.assertEqual((cp.returncode, cp.stderr), (0, ""))
                decision = self.decision(cp)
                if expected is None:
                    self.assertEqual(decision[0], "ask")
                else:
                    self.assertEqual(decision, expected)

    def test_brace_expansion_under_cap_decides(self):
        groups = "{a,b}" * 12
        cp = run_home_hook("bash_guard.py", self.bash_payload(f"echo x > x{groups}; touch ~/.claude/harness.o''ff"), self.home)
        self.assertEqual(self.decision(cp), ("deny", "bash_guard: " + KILL_TEXT))
        cp = run_home_hook("config_gate.py", self.write_payload(str(self.home / ".claude" / "hooks" / "a") + groups), self.home)
        self.assertEqual(self.decision(cp)[0], "ask")

    def test_unterminated_quote_passes(self):
        cp = run_home_hook("bash_guard.py", self.bash_payload('echo "unterminated'), self.home)
        self.assertEqual((cp.stdout, cp.returncode), ("", 0))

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

    def test_malformed_input_passes(self):
        for name, stdin in (
            ("bash_guard.py", "not json"),
            ("bash_guard.py", self.bash_payload("")),
            ("config_gate.py", "not json"),
            ("config_gate.py", self.write_payload("")),
        ):
            with self.subTest(hook=name, stdin=stdin):
                cp = run_home_hook(name, stdin, self.home)
                self.assertEqual((cp.stdout, cp.returncode), ("", 0))


if __name__ == "__main__":
    unittest.main()
