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

CODE = """class Files:
    def is_office(self):
        kinds = {first}
        return kinds

    def is_picture(self):
        kinds = {second}
        return kinds
"""


def code(first: int = 0, second: int = 0) -> str:
    return CODE.format(first=first, second=second)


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

    def test_a_fix_of_the_lines_of_an_earlier_fix_stops_the_work(self) -> None:
        self.commit("fix(files): one", "files.py", code(first=1))
        self.assertIn("independent task-reviewer", self.context())
        self.commit("refactor: other lines", "other.py", "x = 1\n")
        self.commit("fix: two", "files.py", code(first=2))
        self.assertEqual("block", self.answer()["decision"])

    def test_two_fixes_that_each_add_a_test_next_to_the_other_go_on(self) -> None:
        tests = "\n#[cfg(test)]\nmod tests {\n    fn first() {}\n"
        self.commit("fix: one", "lib.rs", "fn a() {}\n" + tests)
        self.commit("fix: two", "lib.rs", "fn a() {}\n" + tests + "    fn second() {}\n")
        self.assertNotIn("decision", self.answer())

    def test_a_fix_of_another_method_of_the_class_goes_on(self) -> None:
        self.commit("fix: one", "files.py", code(first=1))
        self.commit("fix: two", "files.py", code(first=1, second=1))
        self.assertNotIn("decision", self.answer())

    def test_a_migration_names_the_rules_for_a_schema(self) -> None:
        self.commit("refactor: drop a column", "migrations/0034_copy.sql", "alter table builds drop column kept;\n")
        self.assertIn("Database schema", self.context())


if __name__ == "__main__":
    unittest.main()
