"""Tests for the execution stage and the final review after an update of the plan."""
from __future__ import annotations

import json
import subprocess
import unittest

from tests import test_plan_update as updates
from tests.stage_helpers import PLAN_REL, SPEC_REL, run_stage
from tests.test_plan_update import BEFORE, FIVE, changed, driver, plan, task
from tests.test_stage_resume import CONTINUE_PROMPT, DEAD_PID, GRANT_LINE, ResumeCase
from tests.test_stage_start import STAGE_DIR, earlier_answer, questions_file, result_file, sha256, writes

CMD = "python3 ~/.claude/tools/stage.py"
SPEC_CHANGED = "The spec and the plan changed. Read both again before you go on.\n"
GRANT = "--grant-config"
SIX = plan(*FIVE.values(), task(6))
START = f"{CMD} start execution --plan {PLAN_REL}"
START_REVIEW = f"{CMD} start final-review --plan {PLAN_REL}"
DEAD = {"status": "running", "runner_pid": DEAD_PID, "claude_pid": DEAD_PID}
MESSAGE = f"{STAGE_DIR}/final-review-message.md"


class AfterUpdateCase(ResumeCase):
    approve = updates.UpdateStageTest.approve
    change_spec = updates.UpdateStageTest.change_spec
    finished_plan = updates.UpdateStageTest.finished_plan
    put_driver = updates.UpdateStageTest.put_driver
    steps = updates.UpdateStageTest.steps
    refused = updates.UpdateStageTest.refused

    def setUp(self):
        super().setUp()
        self.plan = self.repo / PLAN_REL
        self.first_spec = (self.repo / SPEC_REL).read_text()

    def documents(self) -> list[dict]:
        return [{"path": rel, "sha256": sha256(self.repo / rel)} for rel in (PLAN_REL, SPEC_REL)]

    def before_update(self, position: dict | None, states: dict[str, dict]) -> None:
        """Store a cycle with a finished plan, the driver state and the states of the later stages."""
        for name in ("execution", "final-review"):
            for path in self.folder.glob(f"{name}*"):
                path.unlink()
        (self.folder / "driver.json").unlink(missing_ok=True)
        self.plan.write_text(BEFORE)
        self.approve(self.first_spec)
        self.finished_plan()
        if position:
            files = {"brief": str(self.repo / "task-brief.md")}
            tasks = {number: {**fields, "files": files} for number, fields in position["tasks"].items()}
            self.put_driver({**position, "tasks": tasks})
        for stage, fields in states.items():
            self.put_state(stage, **{"docs": self.documents(), "calls": 2, "grant_config": False, **fields})
            if fields.get("status") == "questions":
                (self.folder / f"{stage}-questions.json").write_text(json.dumps(questions_file(stage)))
                answers = {"answers": {"date-format": {"option": 1}}}
                (self.folder / f"{stage}-answers.json").write_text(json.dumps(answers))
        self.transcript("old-session").parent.mkdir(parents=True, exist_ok=True)
        self.transcript("old-session").touch()

    def update(self, after: str = BEFORE, config: bool = False) -> None:
        """Change the spec and run the update of the plan, then install a call that ends the execution stage."""
        self.change_spec()
        self.steps({"write": {**writes("plan", "result", result_file("plan", needs={"config": config})),
                              PLAN_REL: after}})
        done = self.start("plan", "--update")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.steps(self.ends("execution"))

    def ends(self, stage: str) -> dict:
        if stage == "execution":
            return {"write": writes(stage, "result", result_file(stage))}
        return {"write": {**writes(stage, "result", result_file(stage, artifacts=[MESSAGE])), MESSAGE: "Done.\n"}}

    def cycle_next(self) -> str:
        done = run_stage(["cycle", "next", "--spec", SPEC_REL], self.repo, self.home, self.env)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout

    def ran(self, done: subprocess.CompletedProcess) -> list[str]:
        """Return the arguments of the first call of claude after a command that ended with 0."""
        self.assertEqual(done.returncode, 0, done.stderr)
        return self.calls()[0]["argv"]


class ExecutionAfterUpdateTest(AfterUpdateCase):
    def test_execution_goes_on(self):
        rows = [
            ("interrupted", driver(3, "fix"), DEAD, "start", f"{SPEC_CHANGED}{CONTINUE_PROMPT}"),
            ("questions", driver(3, "fix"), {"status": "questions"}, "resume", f"{SPEC_CHANGED}Answers of the owner"),
            ("failed", driver(3), {"status": "failed"}, "start", f"{SPEC_CHANGED}You are the execution stage session"),
            ("done, with a new task", driver(5, "complete"), {}, "start",
             f"{SPEC_CHANGED}You are the execution stage session"),
        ]
        for name, position, fields, verb, message in rows:
            with self.subTest(name):
                self.before_update(position, {"execution": fields})
                self.update(SIX)
                if name != "failed":
                    line = {"start": f"run: {START}\n",
                            "resume": f"relay: {self.folder}/execution-questions.json\n"}[verb]
                    self.assertEqual(self.cycle_next(), line)
                argv = self.ran(getattr(self, verb)("execution"))
                self.assertTrue(argv[-1].startswith(message), argv[-1][:200])
                self.assertEqual(argv[1], "--resume" if fields.get("status") in ("running", "questions")
                                 else "--session-id")
                self.assertEqual(self.state("execution")["docs"], self.documents())
                self.interrupt("execution")
                self.steps(self.ends("execution"))
                self.assertNotIn(SPEC_CHANGED.strip(), self.ran(self.start("execution"))[-1])

class GrantAfterUpdateTest(AfterUpdateCase):
    def grant(self, session: str) -> bool:
        return (self.home / ".claude" / "state" / "stage-grants" / session).exists()

    def test_a_new_session_and_an_interrupted_one(self):
        rows = [("never started", None, None), ("done", driver(5, "complete"), {}),
                ("interrupted", driver(3, "fix"), DEAD)]
        for name, position, fields in rows:
            with self.subTest(name):
                self.before_update(position, {} if fields is None else {"execution": fields})
                self.update(SIX, config=True)
                self.assertEqual(self.cycle_next(), f"run: {START} {GRANT}\n")
                argv = self.ran(self.start("execution", GRANT))
                state = self.state("execution")
                self.assertTrue(state["grant_config"])
                self.assertTrue(self.grant(state["session_id"]))
                self.assertIn("--add-dir", argv)
                if name == "interrupted":
                    self.assertEqual(argv[-1], f"{SPEC_CHANGED}{GRANT_LINE}\n{CONTINUE_PROMPT}")

class FinalReviewAfterUpdateTest(AfterUpdateCase):
    def test_an_open_task_refuses_the_start(self):
        rows = [
            ("a new task", driver(5, "complete"), SIX, 6),
            ("a task in work", driver(5, "checks"), BEFORE, 5),
        ]
        for name, position, after, number in rows:
            with self.subTest(name):
                self.before_update(position, {"execution": {}})
                self.update(after)
                self.refused(self.start("final-review"), f"task {number} of the plan is not finished; run {START}\n")
                self.assertEqual(self.cycle_next(), f"run: {START}\n")

    def test_a_review_from_before_the_update_starts_again(self):
        for name, fields in (("done", {}), ("failed", {"status": "failed"}), ("questions", {"status": "questions"}),
                             ("interrupted", DEAD)):
            with self.subTest(name):
                self.before_update(driver(5, "complete"),
                                   {"execution": {}, "final-review": {**fields, "answers": [earlier_answer()]}})
                self.update()
                self.refused(self.resume("final-review"), "read an earlier version of its documents",
                             f"run {START_REVIEW}\n")
                self.assertEqual(self.cycle_next(), f"run: {START_REVIEW}\n")
                self.steps(self.ends("final-review"))
                argv = self.ran(self.start("final-review"))
                self.assertEqual(argv[1], "--session-id")
                self.assertNotEqual(argv[2], "old-session")
                self.assertTrue(argv[-1].startswith(f"{SPEC_CHANGED}You are the final-review stage session"))
                state = self.state("final-review")
                self.assertEqual((state["status"], state["answers"], state["docs"]), ("done", [], self.documents()))
                self.assertEqual(self.cycle_next().splitlines()[0], f"show: {self.repo / MESSAGE}")

if __name__ == "__main__":
    unittest.main()
