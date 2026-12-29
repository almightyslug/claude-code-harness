"""Tests of the small plan rule and the final review prompt."""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.helpers import GIT_ENV, git_repo
from tests.stage_helpers import PLAN_REL, SPEC_REL, load_stage_module


def plan_text(tasks: int, risky: int | None = None) -> str:
    lines = ["# Plan", "", f"**Spec:** `{SPEC_REL}`", ""]
    for number in range(1, tasks + 1):
        lines += [f"### Task {number}: T{number}", "", "**Model:** sonnet", ""]
        if number == risky:
            lines += ["**Review:** risky", ""]
    return "\n".join(lines) + "\n"


def git(path: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=path, env={**os.environ, **GIT_ENV}, check=True, capture_output=True)


def write(path: Path, rel: str) -> None:
    target = path / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("x\n")


def prompt(repo: Path) -> tuple[int | None, str]:
    stage = load_stage_module()
    cycle = stage.find_cycle("final-review", None, PLAN_REL, repo)
    return stage.small_plan_tasks(cycle), stage.build_prompt(cycle, "final-review", False)


class SmallPlanTest(unittest.TestCase):
    def make_repo(self, tasks=2, risky=None, changes=(), moves=(), branch="main", origin_head=False):
        path = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, path, ignore_errors=True)
        git_repo(path)
        for rel, text in ((SPEC_REL, "# Spec\n"), (PLAN_REL, plan_text(tasks, risky))):
            target = path / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text)
        for source, _ in moves:
            write(path, source)
        git(path, "add", "-f", "docs", *[source for source, _ in moves])
        git(path, "commit", "-q", "-m", "docs")
        if branch != "main":
            git(path, "branch", "-m", "main", branch)
        git(path, "update-ref", "refs/remotes/origin/trunk", "HEAD")
        if origin_head:
            git(path, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk")
        git(path, "checkout", "-q", "-b", "feature")
        for rel in changes:
            write(path, rel)
        for source, target in moves:
            (path / target).parent.mkdir(parents=True, exist_ok=True)
            git(path, "mv", source, target)
        git(path, "add", "-A")
        git(path, "commit", "-q", "--allow-empty", "-m", "work")
        return path

    def test_small_plan_table(self):
        rows = [
            ("origin HEAD", dict(changes=["src/a.py"], branch="work", origin_head=True), 2),
            ("five tasks", dict(tasks=5, changes=["src/a.py"]), None),
            ("risky task", dict(risky=2, changes=["src/a.py"]), None),
            ("hook", dict(changes=["claude/hooks/x.py"]), None),
            ("moved hook", dict(moves=[("claude/hooks/x.py", "claude/other/x.py")]), None),
            ("merge-base fails", dict(changes=["src/a.py"], branch="trunk"), None),
        ]
        for name, options, expected in rows:
            with self.subTest(name):
                tasks, text = prompt(self.make_repo(**options))
                self.assertEqual(tasks, expected)
                self.assertEqual("Run end of cycle steps 1 to 3 of end-of-cycle.md" in text, expected is None)
                self.assertEqual("Skip end of cycle steps 1 and 2" in text, expected is not None)


if __name__ == "__main__":
    unittest.main()
