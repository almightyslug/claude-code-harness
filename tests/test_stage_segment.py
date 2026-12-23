"""Tests of the stage.py segment command."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from tests.helpers import TOOLS, git_repo
from tests.stage_helpers import run_stage, stage_env

Y, R, O = "\033[33m", "\033[31m", "\033[0m"
PLAN_REL = "docs/superpowers/plans/2026-11-11-x.md"
PLAN_TEXT = "# Plan\n\n### Task 1: a\n\n### Task 2: b\n\n### Task 3: c\n"


class SegmentCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "home"
        self.home.mkdir()
        repo = Path(tmp.name) / "repo"
        repo.mkdir()
        self.repo = git_repo(repo)

    def cycle(self, name: str = "2026-11-11-x") -> Path:
        folder = self.repo / ".superpowers" / "stages" / name
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def segment(self, cwd: Path | None = None):
        return run_stage(["segment"], cwd or self.repo, self.home)

    def write(self, folder: Path, name: str, data) -> Path:
        path = folder / name
        path.write_text(data if isinstance(data, str) else json.dumps(data))
        return path

    def ledger(self, lines: list[str]):
        plan = self.repo / PLAN_REL
        plan.parent.mkdir(parents=True, exist_ok=True)
        plan.write_text(PLAN_TEXT)
        sdd = self.repo / ".superpowers" / "sdd" / plan.stem
        sdd.mkdir(parents=True, exist_ok=True)
        (sdd / "progress.md").write_text("\n".join(lines) + "\n")


class TestSegmentTable(SegmentCase):
    def check(self, files: dict, expected: str):
        folder = self.cycle()
        for name, data in files.items():
            self.write(folder, name, data)
        cp = self.segment()
        self.assertEqual((cp.returncode, cp.stderr, cp.stdout), (0, "", expected))

    def test_segment_table(self):
        running = {"status": "running"}
        execution = {"status": "running", "docs": [{"path": PLAN_REL}]}
        rows = [
            ({"spec.json": {"step": 3}}, "spec 3/8 contract approval"),
            ({"spec.json": {"step": 8}}, "spec 8/8 spec approval"),
            ({"spec.json": {"step": 9}}, "spec done"),
            ({"plan.json": {**running, "step": "review"}}, "plan review"),
            ({"plan.json": running}, "plan"),
            ({"plan.json": {"status": "questions"}}, Y + "plan questions" + O),
            ({"plan.json": {"status": "blocked"}}, Y + "plan blocked" + O),
            ({"plan.json": {"status": "failed"}}, R + "plan failed" + O),
            ({"plan.json": {"status": "done"}}, "plan done"),
            ({"final-review.json": running}, "final-review"),
            ({"final-review.json": {"status": "failed"}}, R + "final-review failed" + O),
            ({"final-review.json": {"status": "done"}}, ""),
            ({"spec.json": {"step": 9}, "plan.json": {**running, "step": "fix"}}, "plan fix"),
        ]
        for files, expected in rows:
            with self.subTest(files=files):
                self.check(files, expected)
                for path in self.cycle().iterdir():
                    path.unlink()

    def test_execution_counts_ledger_tasks(self):
        self.ledger(["Task 1 done", "note", "Task 2 started"])
        self.check({"execution.json": {"status": "running", "docs": [{"path": PLAN_REL}]}}, "execution 2/3")

class TestNewestCycleFolderWins(SegmentCase):
class TestSegmentPrintsNothing(SegmentCase):
    def check(self, expected: str = "", cwd: Path | None = None):
        cp = self.segment(cwd)
        self.assertEqual((cp.returncode, cp.stderr, cp.stdout), (0, "", expected))

if __name__ == "__main__":
    unittest.main()
