"""Tests for claude/hooks/after_commit.py, which says what a git commit still needs."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.helpers import GIT_ENV, run_hook, temp_home

CODE = "def is_office({arguments}):\n    return {first}\n\n\ndef is_picture(data):\n    return {second}\n"


def code(first: int = 0, second: int = 0, arguments: str = "data") -> str:
    return CODE.format(first=first, second=second, arguments=arguments)


class AfterCommitTest(unittest.TestCase):
    def setUp(self) -> None:
        self.home = temp_home()
        self.repo = Path(tempfile.mkdtemp())
        for folder in (self.home, self.repo):
            self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        self.git("init", "-q", "-b", "main")
        self.commit("feat: start", "files.py", code())
        self.git("switch", "-q", "-c", "work")

    def git(self, *args: str) -> None:
        subprocess.run(["git", *args], cwd=self.repo, env={**os.environ, **GIT_ENV}, check=True)

    def commit(self, subject: str, path: str, text: str) -> None:
        (self.repo / path).parent.mkdir(exist_ok=True)
        (self.repo / path).write_text(text, encoding="utf-8")
        self.git("add", path)
        self.git("commit", "-q", "-m", subject)

    def answer(self) -> dict:
        command = f"cd {self.repo} && git add files.py && rtk git commit -q -m x"
        payload = {"hook_event_name": "PostToolUse", "cwd": "/", "tool_input": {"command": command}}
        done = run_hook("after_commit.py", payload, self.home)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout or "{}")

    def context(self) -> str:
        return self.answer()["hookSpecificOutput"]["additionalContext"]

    def test_a_second_fix_of_one_function_stops_the_work(self) -> None:
        self.commit("fix(files): one", "files.py", code(first=1))
        self.assertIn("independent task-reviewer", self.context())
        self.commit("refactor: more arguments", "files.py", code(first=1, arguments="data, limit"))
        self.commit("fix: two", "files.py", code(first=2, arguments="data, limit"))
        self.assertEqual("block", self.answer()["decision"])

    def test_a_fix_of_another_function_goes_on(self) -> None:
        self.commit("fix: one", "files.py", code(first=1))
        self.commit("fix: two", "files.py", code(first=1, second=1))
        self.assertNotIn("decision", self.answer())

    def test_a_migration_names_the_rules_for_a_schema(self) -> None:
        self.commit("refactor: drop a column", "migrations/0034_copy.sql", "alter table builds drop column kept;\n")
        self.assertIn("Database schema", self.context())


if __name__ == "__main__":
    unittest.main()
