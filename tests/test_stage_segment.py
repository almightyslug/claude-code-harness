"""Tests of the stage.py segment command."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tests.helpers import git_repo
from tests.stage_helpers import run_stage

Y, R, O = "\033[33m", "\033[31m", "\033[0m"
PLAN_REL = "docs/superpowers/plans/2026-11-11-x.md"


class TestSegmentTable(unittest.TestCase):
    def test_segment_table(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home, repo = Path(tmp.name) / "home", Path(tmp.name) / "repo"
        folder = repo / ".superpowers" / "stages" / "2026-11-11-x"
        ledger = repo / ".superpowers" / "sdd" / "2026-11-11-x" / "progress.md"
        home.mkdir()
        repo.mkdir()
        git_repo(repo)
        for path in (folder / "x", ledger, repo / PLAN_REL):
            path.parent.mkdir(parents=True, exist_ok=True)
        (repo / PLAN_REL).write_text("# Plan\n\n### Task 1: a\n\n### Task 2: b\n\n### Task 3: c\n")
        ledger.write_text("Task 1 done\nnote\nTask 2 started\n")
        running = {"status": "running"}
        rows = [
            ({"spec.json": {"step": 3}}, "spec 3/8 contract approval"),
            ({"plan.json": {**running, "step": "review"}}, "plan review"),
            ({"plan.json": {"status": "questions"}}, Y + "plan questions" + O),
            ({"plan.json": {"status": "failed"}}, R + "plan failed" + O),
            ({"execution.json": {**running, "docs": [{"path": PLAN_REL}]}}, "execution 2/3"),
            ({"final-review.json": {"status": "done"}}, ""),
            ({"spec.json": {"step": 9}, "plan.json": {**running, "step": "fix"}}, "plan fix"),
        ]
        for files, expected in rows:
            with self.subTest(files=files):
                for path in folder.iterdir():
                    path.unlink()
                for name, data in files.items():
                    (folder / name).write_text(json.dumps(data))
                cp = run_stage(["segment"], repo, home)
                self.assertEqual((cp.returncode, cp.stderr, cp.stdout), (0, "", expected))


if __name__ == "__main__":
    unittest.main()
