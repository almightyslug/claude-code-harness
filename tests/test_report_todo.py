"""Tests for report.py todo."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.helpers import GIT_ENV, TOOLS, git_repo

SLUG = "plan-x"


def entry(number: int, title: str, where: str, what: str, source: str) -> str:
    return (f"## F{number}. {title}\n\n- Where: {where}\n- What is wrong: {what}\n"
            f"- Risk: r.\n- Cost: small.\n- Source: {source}\n- Class: c{number}\n")


MINOR = entry(1, "Minor title", "src/a.py:1", "minor what.", "Task 1 (minor)")
IMPORTANT = entry(2, "Important title", "src/b.py:2", "important what.", "Task 1 (important)")
OUTSIDE = entry(3, "Outside title", "src/c.py:3", "outside what.", "Task 2 (important)")
PLAN_REVIEW_MINOR = entry(4, "Plan title", "docs/p.md:4", "plan what.", "plan review (minor)")
MINOR_ITEM = "- Minor title (plan-x): minor what. Where: src/a.py:1."


class ReportTodoTest(unittest.TestCase):
    def setUp(self) -> None:
        self.work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.work, ignore_errors=True)
        self.repo = self.work / "repo"
        self.repo.mkdir()
        git_repo(self.repo)
        self.log = self.repo / "docs" / "superpowers" / "findings" / (SLUG + ".md")
        self.log.parent.mkdir(parents=True)
        self.todo = self.repo / "TODO.md"
        self.plan = self.repo / "docs" / (SLUG + ".md")

    def write_log(self, *entries: str) -> None:
        self.log.write_text("# Findings log: plan-x\n\n" + "\n".join(entries))

    def todo_run(self) -> subprocess.CompletedProcess:
        env = {**os.environ, **GIT_ENV}
        return subprocess.run([sys.executable, str(TOOLS / "report.py"), "todo", "--plan", str(self.plan)],
                              cwd=self.repo, env=env, capture_output=True, text=True, timeout=60)

    def test_adds_minor_only(self) -> None:
        self.write_log(MINOR, IMPORTANT, OUTSIDE)
        res = self.todo_run()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(res.stdout.strip(), "todo: 1 added, 1 minor in the log")
        items = [l for l in self.todo.read_text().splitlines() if l.startswith("- ")]
        self.assertEqual(items, [MINOR_ITEM])

    def test_skips_plan_review_minor(self) -> None:
        self.write_log(PLAN_REVIEW_MINOR, MINOR)
        res = self.todo_run()
        self.assertEqual(res.stdout.strip(), "todo: 1 added, 1 minor in the log")
        items = [l for l in self.todo.read_text().splitlines() if l.startswith("- ")]
        self.assertEqual(items, [MINOR_ITEM])

    def test_creates_file_and_section(self) -> None:
        self.write_log(MINOR, IMPORTANT, OUTSIDE)
        self.todo_run()
        text = self.todo.read_text()
        self.assertTrue(text.startswith("# TODO"))
        self.assertIn("## Minor findings\n", text)

    def test_appends_inside_existing_section(self) -> None:
        self.write_log(MINOR, IMPORTANT, OUTSIDE)
        self.todo.write_text("# TODO\n\n## Minor findings\n\n- Old item.\n\n## Later\n\n- Later item.\n")
        self.todo_run()
        lines = self.todo.read_text().splitlines()
        self.assertEqual(lines[lines.index("## Later") - 2:lines.index("## Later")], [MINOR_ITEM, ""])
        self.assertIn("- Old item.", lines[:lines.index(MINOR_ITEM)])
        self.assertEqual(lines[-1], "- Later item.")

    def test_second_run_adds_nothing(self) -> None:
        self.write_log(MINOR, IMPORTANT, OUTSIDE)
        self.todo_run()
        before = self.todo.read_text()
        res = self.todo_run()
        self.assertEqual(res.stdout.strip(), "todo: 0 added, 1 minor in the log")
        self.assertEqual(self.todo.read_text(), before)

    def test_punctuation_and_line_breaks(self) -> None:
        self.write_log(entry(1, "T", "src/a.py:1.", "first line\nsecond line", "Task 1 (minor)"))
        self.todo_run()
        self.assertIn("- T (plan-x): first line second line. Where: src/a.py:1.\n", self.todo.read_text())

    def test_absolute_paths_become_repository_and_home_relative(self) -> None:
        root = os.path.realpath(self.repo)
        home = str(self.work / "home")
        where = f"{root}/src/a.py:1; {home}/.claude/x; {root}/src/b.py:2"
        self.write_log(entry(1, "T", where, f"see {root}/src/c.py.", "Task 1 (minor)"))
        env = {**os.environ, **GIT_ENV, "HOME": home}
        subprocess.run([sys.executable, str(TOOLS / "report.py"), "todo", "--plan", str(self.plan)], cwd=self.repo,
                       env=env, capture_output=True, text=True, timeout=60, check=True)
        self.assertIn("- T (plan-x): see src/c.py. Where: src/a.py:1; ~/.claude/x; src/b.py:2.\n",
                      self.todo.read_text())

    def test_missing_log(self) -> None:
        res = self.todo_run()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(res.stdout.strip(), "todo: 0 added, 0 minor in the log")
        self.assertFalse(self.todo.exists())

    def test_unreadable_log(self) -> None:
        self.log.mkdir()
        res = self.todo_run()
        self.assertEqual(res.returncode, 1)
        self.assertIn(str(self.log), res.stdout + res.stderr)


if __name__ == "__main__":
    unittest.main()
