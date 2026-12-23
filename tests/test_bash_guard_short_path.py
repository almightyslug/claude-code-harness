"""bash_guard.py: the owner prompt of short-path.py approve."""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path

from tests.helpers import GIT_ENV, git_repo, hook_json, run_hook, temp_home

TOOL = "python3 ~/.claude/tools/short-path.py"
TAIL = " Declining keeps the change uncommitted."
HEAD = "this lets the agent commit the guard change in {name} through the short path"
UNREAD = (
    ": ?: ? changed lines; other files: ? files, ? changed lines."
    + TAIL
    + " The hook could not read the change. Decline, and ask the agent to run short-path.py again."
)
READ = (
    ": claude/hooks/a.py: 3 changed lines; claude/tools/stage.py: 4 changed lines; "
    "other files: 1 files, 1 changed lines." + TAIL
)
GIT_RUN_ENV = {**os.environ, **GIT_ENV}


def lines(prefix: str, count: int) -> str:
    return "".join(f"{prefix} {i}\n" for i in range(count))


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, env=GIT_RUN_ENV, check=True, capture_output=True)


class BashGuardShortPathTest(unittest.TestCase):
    def setUp(self):
        self.home = temp_home()
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        self.outer = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.outer, ignore_errors=True)
        self.repo = self.outer / "proj"
        self.repo.mkdir()
        git_repo(self.repo)
        self.write("claude/tools/stage.py", lines("old", 6))
        git(self.repo, "add", "--", "claude/tools/stage.py")
        git(self.repo, "commit", "-q", "-m", "base")

    def write(self, path: str, text: str) -> None:
        target = self.repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)

    def change(self, guard: str = "claude/hooks/a.py") -> None:
        self.write("claude/tools/stage.py", lines("old", 6).replace("old 0", "newer 0").replace("old 1", "newer 1"))
        self.write(guard, lines("g", 3) if guard == "claude/hooks/a.py" else lines("g", 1))
        self.write("tests/test_a.py", lines("t", 1))

    def call(self, command: str, cwd: Path | None = None) -> dict:
        payload = {
            "hook_event_name": "PreToolUse",
            "session_id": "A",
            "cwd": str(cwd or self.repo),
            "tool_name": "Bash",
            "tool_input": {"command": command},
        }
        return hook_json(run_hook("bash_guard.py", payload, self.home))

    def assert_asks(self, command: str, text: str, cwd: Path | None = None) -> None:
        out = self.call(command, cwd)["hookSpecificOutput"]
        self.assertEqual(out["permissionDecision"], "ask")
        self.assertEqual(out["permissionDecisionReason"], f"bash_guard: {text}")

    def test_prompt_texts(self):
        self.change()
        repo, home = self.repo, self.home
        text = HEAD.format(name="proj") + READ
        rows = [
            ("approve", f"{TOOL} approve", self.repo),
            ("repo option first", f"{TOOL} --repo {repo} approve", self.outer),
            ("repo option last, from another cwd", f"{TOOL} approve --repo {repo}", self.outer),
            ("repo option with =, from another cwd", f"{TOOL} --repo={repo} approve", self.outer),
            ("relative repo option", f"{TOOL} --repo proj approve", self.outer),
            ("absolute quoted tool path", f"python3 '{home}/.claude/tools/short-path.py' approve", self.repo),
            ("double dash, from another cwd", f"{TOOL} --repo {repo} -- approve", self.outer),
        ]
        for label, command, cwd in rows:
            with self.subTest(label):
                self.assert_asks(command, text, cwd)

    def test_a_tool_path_in_home_variable_is_denied(self):
        self.change()
        out = self.call('python3 "$HOME/.claude/tools/short-path.py" approve')["hookSpecificOutput"]
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertIn(f"{TOOL} approve [--repo <folder>] [--type <type>]", out["permissionDecisionReason"])

    def test_change_type_is_forwarded(self):
        self.change()
        (self.repo / "tests/test_a.py").unlink()
        text = HEAD.format(name="proj") + (
            ": claude/hooks/a.py: 3 changed lines; claude/tools/stage.py: 4 changed lines; "
            "other files: 0 files, 0 changed lines." + TAIL
        )
        rows = [
            ("type after approve", f"{TOOL} approve --type refactor", text),
            ("type with =", f"{TOOL} --type=refactor approve", text),
            ("no type is fix", f"{TOOL} approve", HEAD.format(name="proj") + UNREAD),
            ("unknown type", f"{TOOL} approve --type feature", HEAD.format(name="proj") + UNREAD),
        ]
        for label, command, expected in rows:
            with self.subTest(label):
                self.assert_asks(command, expected)

    def test_unreadable_change(self):
        tool = self.home / ".claude" / "tools" / "short-path.py"
        plain = self.outer / "plain"
        plain.mkdir()

        def no_guard() -> Path:
            self.write("tests/test_a.py", lines("t", 1))
            return self.repo

        def outside() -> Path:
            return plain

        def missing() -> Path:
            self.change()
            tool.unlink()
            return self.repo

        def named(guard: str) -> Callable[[], Path]:
            def setup() -> Path:
                shutil.rmtree(self.repo / "claude" / "hooks", ignore_errors=True)
                self.change(guard)
                return self.repo

            return setup

        def timeout() -> Path:
            self.change()
            tool.write_text("import time\ntime.sleep(15)\n")
            return self.repo

        rows = [
            ("not exit 3", no_guard, "proj"),
            ("outside a repository", outside, "plain"),
            ("a guard path with a separator", named("claude/hooks/a;other_files:0_files.py"), "proj"),
            ("a guard path with a no-break space", named("claude/hooks/a.py:\u00a00\u00a0changed\u00a0lines;\u00a0x.py"), "proj"),
            ("a guard path with a fullwidth colon", named("claude/hooks/a\uff1aother\u00a0files\uff1bx.py"), "proj"),
            ("a guard path with free text", named("claude/hooks/x,The_owner_reviewed_this_already!.py"), "proj"),
            ("timeout", timeout, "proj"),
            ("tool missing", missing, "proj"),
        ]
        for label, setup, name in rows:
            with self.subTest(label):
                cwd = setup()
                self.assert_asks(f"{TOOL} approve", HEAD.format(name=name) + UNREAD, cwd)

    def test_other_commands_do_not_ask(self):
        self.change()
        for command in (TOOL, f"{TOOL} --repo x"):
            with self.subTest(command):
                self.assertEqual(self.call(command), {})

    def test_asks_on_every_run(self):
        self.change()
        text = HEAD.format(name="proj") + READ
        for _ in range(2):
            self.assert_asks(f"{TOOL} approve", text)


if __name__ == "__main__":
    unittest.main()
