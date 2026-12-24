"""Tests for stage.py cycle next."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.stage_helpers import PLAN_REL, SPEC_REL, approve_spec, run_stage, stage_repo

CMD = "python3 ~/.claude/tools/stage.py"
NAME = "2026-10-19-x"
DEAD_PID = 2**22 + 12345
GRANT = " --grant-" + "config"


class CycleNextTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        stage_repo(self.repo)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.folder = self.repo / ".superpowers" / "stages" / NAME

    def state(self, stage, **fields):
        (self.folder / f"{stage}.json").write_text(json.dumps({"status": "done", "docs": [], **fields}))

    def next(self):
        proc = run_stage(["cycle", "next", "--spec", SPEC_REL], self.repo, self.home)
        return proc.returncode, proc.stdout, proc.stderr

    def assertOutput(self, text):
        self.assertEqual(self.next(), (0, text, ""))

    def test_a_started_cycle_needs_only_the_two_approvals(self):
        spec = self.repo / SPEC_REL
        spec_next = f"run: {CMD} spec next --spec {SPEC_REL}\n"
        spec.write_text("# Spec with a format defect\n")
        approve_spec(self.repo)
        self.assertOutput(spec_next)
        self.state("plan")
        self.assertOutput(f"run: {CMD} start execution --plan {PLAN_REL}\n")
        with spec.open("a") as handle:
            handle.write("x")
        self.assertOutput(spec_next)
        spec.unlink()
        self.assertOutput(spec_next)

    def test_execution_start_follows_the_grant_need(self):
        self.state("plan")
        (self.folder / "plan-result.json").write_text(json.dumps({"needs": {"config": True}}))
        self.assertOutput(f"run: {CMD} start execution --plan {PLAN_REL}{GRANT}\n")

    def test_final_review_done(self):
        for stage in ("plan", "execution", "final-review"):
            self.state(stage)
        self.assertOutput(f"show: {self.folder}/final-review-message.md\n"
                          "end of cycle: deferred operations, pull request, merge\n")

    def test_a_plan_for_an_earlier_spec(self):
        update = f"{CMD} start plan --update --spec {SPEC_REL}"
        rows = [
            ("a stage runs with an old approval", False, {}, {"status": "running", "runner_pid": os.getpid()},
             "wait: execution\n"),
            ("no update started", True, {}, {"status": "failed"}, f"run: {update}\n"),
            ("interrupted", True, {"status": "running", "update": True, "runner_pid": DEAD_PID}, {}, f"run: {update}\n"),
            ("questions", True, {"status": "questions", "update": True}, {}, f"relay: {self.folder}/plan-questions.json\n"),
            ("failed", True, {"status": "failed", "update": True, "reason": "r"}, {}, "ask: plan failed: r\n"),
        ]
        spec = self.repo / SPEC_REL
        for name, approved, plan, execution, expected in rows:
            with self.subTest(name):
                self.state("plan", spec_sha256="earlier", **plan)
                self.state("execution", **execution)
                spec.write_text(f"{spec.read_text()}\nOne more rule.\n")
                if approved:
                    approve_spec(self.repo)
                self.assertOutput(expected)
                shown = run_stage(["show", "plan", "--spec", SPEC_REL], self.repo, self.home).stdout
                self.assertEqual(f"To go on, run: {update}\n" in shown, plan.get("status") == "failed")


if __name__ == "__main__":
    unittest.main()
