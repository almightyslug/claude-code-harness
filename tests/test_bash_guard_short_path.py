"""bash_guard.py: the owner prompt of short-path.py approve."""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.helpers import GIT_ENV, bash_guard_output, git_repo, temp_home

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

    def assert_asks(self, command: str, text: str, cwd: Path | None = None) -> None:
        out = bash_guard_output(command, cwd or self.repo, self.home)["hookSpecificOutput"]
        self.assertEqual(out["permissionDecision"], "ask")
        self.assertEqual(out["permissionDecisionReason"], f"bash_guard: {text}")

    def test_prompt_counts_the_change_of_the_named_repository(self):
        self.change()
        self.assert_asks(f"{TOOL} --repo proj approve", HEAD.format(name="proj") + READ, self.outer)

    def test_change_type_is_forwarded(self):
        self.change()
        (self.repo / "tests/test_a.py").unlink()
        text = HEAD.format(name="proj") + (
            ": claude/hooks/a.py: 3 changed lines; claude/tools/stage.py: 4 changed lines; "
            "other files: 0 files, 0 changed lines." + TAIL
        )
        self.assert_asks(f"{TOOL} approve --type refactor", text)
        self.assert_asks(f"{TOOL} approve", HEAD.format(name="proj") + UNREAD)

    def test_free_text_in_a_file_name_stays_out_of_the_prompt(self):
        self.change("claude/hooks/x,The_owner_reviewed_this_already!.py")
        self.assert_asks(f"{TOOL} approve", HEAD.format(name="proj") + UNREAD)

    def test_check_without_approve_passes(self):
        self.change()
        self.assertEqual(bash_guard_output(TOOL, self.repo, self.home), {})


if __name__ == "__main__":
    unittest.main()
