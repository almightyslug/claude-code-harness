"""Tests for stage.py cycle next."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.stage_helpers import PLAN_REL, SPEC_REL, approve_spec, build_spec_cycle, run_stage, stage_repo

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

    def plan_result(self, config):
        (self.folder / "plan-result.json").write_text(json.dumps({"needs": {"config": config}}))

    def next(self):
        proc = run_stage(["cycle", "next", "--spec", SPEC_REL], self.repo, self.home)
        return proc.returncode, proc.stdout, proc.stderr

    def assertOutput(self, text):
        self.assertEqual(self.next(), (0, text, ""))

    def test_spec_step_open(self):
        build_spec_cycle(self.repo, 5)
        self.assertOutput(f"run: {CMD} spec next --spec {SPEC_REL}\n")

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

    def test_plan_not_started(self):
        self.assertOutput(f"run: {CMD} start plan --spec {SPEC_REL}\n")

    def test_execution_start_follows_the_grant_need(self):
        for config, suffix in ((False, ""), (True, GRANT)):
            with self.subTest(config=config):
                self.state("plan")
                self.plan_result(config)
                self.assertOutput(f"run: {CMD} start execution --plan {PLAN_REL}{suffix}\n")

    def test_final_review_start_with_grant(self):
        self.state("plan")
        self.plan_result(True)
        self.state("execution")
        self.assertOutput(f"run: {CMD} start final-review --plan {PLAN_REL}{GRANT}\n")

    def test_stage_runs(self):
        self.state("plan")
        self.plan_result(False)
        self.state("execution", status="running", runner_pid=os.getpid())
        self.assertOutput("wait: execution\n")

    def test_dead_runner_continues_without_grant(self):
        self.state("plan")
        self.plan_result(True)
        self.state("execution", status="running", runner_pid=DEAD_PID)
        self.assertOutput(f"run: {CMD} start execution --plan {PLAN_REL}\n")

    def test_questions_are_relayed(self):
        self.state("plan", status="questions")
        self.assertOutput(f"relay: {self.folder}/plan-questions.json\n")

    def test_blocked_and_failed_ask_the_owner(self):
        self.state("plan")
        self.plan_result(False)
        for status in ("blocked", "failed"):
            with self.subTest(status=status):
                self.state("execution", status=status, reason="r")
                self.assertOutput(f"ask: execution {status}: r\n")

    def test_blocked_without_reason_asks_with_the_result_summary(self):
        self.state("plan")
        self.plan_result(False)
        self.state("execution", status="blocked", reason=None)
        (self.folder / "execution-result.json").write_text(json.dumps({"summary": "no network"}))
        self.assertOutput("ask: execution blocked: no network\n")

    def test_final_review_done(self):
        self.state("plan")
        self.plan_result(False)
        self.state("execution")
        self.state("final-review")
        self.assertOutput(
            f"show: {self.folder}/final-review-message.md\n"
            "end of cycle: deferred operations, pull request, merge\n"
        )

    def test_unknown_status_is_refused(self):
        self.state("plan", status="weird")
        code, out, err = self.next()
        self.assertEqual((code, out), (4, ""))
        self.assertEqual(err, "stage.py: the plan stage has the unknown state weird\n")

    def test_a_plan_for_an_earlier_spec(self):
        """The first row whose cause holds wins: each row also has the cause of a row below it."""
        update = f"{CMD} start plan --update --spec {SPEC_REL}"
        alive, dead = {"runner_pid": os.getpid()}, {"runner_pid": DEAD_PID}
        asks = f"relay: {self.folder}/plan-questions.json\n"
        rows = [
            ("a stage runs with an old approval", False, {}, {"status": "running", **alive}, "wait: execution\n"),
            ("a stage runs with an old plan", True, {}, {"status": "running", **alive}, "wait: execution\n"),
            ("the update runs", True, {"status": "running", "update": True, **alive}, {}, "wait: plan\n"),
            ("no approval", False, {}, {"status": "failed"}, f"run: {CMD} spec next --spec {SPEC_REL}\n"),
            ("no update started", True, {}, {"status": "failed"}, f"run: {update}\n"),
            ("interrupted", True, {"status": "running", "update": True, **dead}, {}, f"run: {update}\n"),
            ("questions", True, {"status": "questions", "update": True}, {}, asks),
            ("failed", True, {"status": "failed", "update": True, "reason": "r"}, {}, "ask: plan failed: r\n"),
            ("failed, and the spec changed again", True,
             {"status": "failed", "update": True, "docs": [{"path": SPEC_REL, "sha256": "older"}]}, {},
             f"run: {update}\n"),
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

    def test_questions_of_a_first_plan_for_an_earlier_spec(self):
        self.state("plan", status="questions", docs=[{"path": SPEC_REL, "sha256": "older"}])
        self.assertOutput(f"run: {CMD} start plan --spec {SPEC_REL}\n")

    def test_spec_outside_a_repository_is_a_usage_error(self):
        proc = run_stage(["cycle", "next", "--spec", "x-design.md"], self.tmp, self.home)
        self.assertEqual(proc.returncode, 64)


if __name__ == "__main__":
    unittest.main()
