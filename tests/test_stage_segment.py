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
            ({"spec.json": {"step": 4}}, "spec 4/9 contract approval"),
            ({"spec.json": {"step": 9}}, "spec 9/9 spec approval"),
            ({"spec.json": {"step": 10}}, "spec done"),
            ({"plan.json": {**running, "step": "review"}}, "plan review"),
            ({"plan.json": running}, "plan"),
            ({"plan.json": {"status": "questions"}}, Y + "plan questions" + O),
            ({"plan.json": {"status": "blocked"}}, Y + "plan blocked" + O),
            ({"plan.json": {"status": "failed"}}, R + "plan failed" + O),
            ({"plan.json": {"status": "done"}}, "plan done"),
            ({"final-review.json": running}, "final-review"),
            ({"final-review.json": {"status": "failed"}}, R + "final-review failed" + O),
            ({"final-review.json": {"status": "done"}}, ""),
            ({"spec.json": {"step": 10}, "plan.json": {**running, "step": "fix"}}, "plan fix"),
        ]
        for files, expected in rows:
            with self.subTest(files=files):
                self.check(files, expected)
                for path in self.cycle().iterdir():
                    path.unlink()

    def test_execution_counts_ledger_tasks(self):
        self.ledger(["Task 1 done", "note", "Task 2 started"])
        self.check({"execution.json": {"status": "running", "docs": [{"path": PLAN_REL}]}}, "execution 2/3")

    def test_execution_without_task_line(self):
        self.ledger(["note"])
        self.check({"execution.json": {"status": "running", "docs": [{"path": PLAN_REL}]}}, "execution")


class TestNewestCycleFolderWins(SegmentCase):
    def test_newest_cycle_folder_wins(self):
        old, new = self.cycle("old"), self.cycle("new")
        old_file = self.write(old, "spec.json", {"step": 2})
        new_file = self.write(new, "spec.json", {"step": 5})
        now = time.time()
        os.utime(old_file, (now - 100, now - 100))
        os.utime(new_file, (now - 10, now - 10))
        self.assertEqual(self.segment().stdout, "spec 5/9 spec format")
        os.utime(old_file, (now, now))
        self.assertEqual(self.segment().stdout, "spec 2/9 questions")


class TestSegmentPrintsNothing(SegmentCase):
    def check(self, expected: str = "", cwd: Path | None = None):
        cp = self.segment(cwd)
        self.assertEqual((cp.returncode, cp.stderr, cp.stdout), (0, "", expected))

    def test_segment_prints_nothing(self):
        with tempfile.TemporaryDirectory() as outside:
            self.check(cwd=Path(outside))
        self.check()
        folder = self.cycle()
        path = self.write(folder, "plan.json", "")
        self.check()
        self.write(folder, "plan.json", [])
        self.check()
        self.write(folder, "plan.json", {"status": "running", "step": "fix", "x": 1})
        old = time.time() - 15 * 86400
        os.utime(path, (old, old))
        self.check()
        path.unlink()
        self.write(folder, "spec.json", {"step": 11})
        self.check()
        self.write(folder, "spec.json", {"step": True})
        self.check()
        (folder / "spec.json").unlink()
        self.write(folder, "execution.json", {"status": "running", "docs": [{"path": PLAN_REL}]})
        self.check()
        (folder / "execution.json").unlink()
        self.write(folder, "plan.json", "{broken")
        old = time.time() - 100
        os.utime(folder / "plan.json", (old, old))
        self.write(self.cycle("newer"), "spec.json", {"step": 2})
        self.check("spec 2/9 questions")

    def test_cycle_folder_with_only_a_lock(self):
        self.write(self.cycle(), "plan.lock", "")
        self.check()

    def test_missing_cwd(self):
        gone = self.repo / "gone"
        gone.mkdir()
        code = (
            f"import os, subprocess, sys; os.chdir({str(gone)!r}); os.rmdir({str(gone)!r});"
            f"sys.exit(subprocess.call([sys.executable, {str(TOOLS / 'stage.py')!r}, 'segment']))"
        )
        cp = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                            env=stage_env(self.home), timeout=60)
        self.assertEqual((cp.returncode, cp.stderr, cp.stdout), (0, "", ""))


if __name__ == "__main__":
    unittest.main()
