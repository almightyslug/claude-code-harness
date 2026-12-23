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

    def test_a_stage_that_never_started(self):
        self.before_update(None, {})
        self.update(changed(t1=task(1, "Other work.")))
        self.assertEqual(self.cycle_next(), f"run: {START}\n")
        self.assertTrue(self.ran(self.start("execution"))[-1].startswith("You are the execution stage session"))
        self.assertEqual(self.state("execution")["docs"], self.documents())

    def test_a_plan_that_begins_again_gets_only_its_prompt(self):
        self.before_update(None, {})
        self.put_state("plan", status="failed", docs=[{"path": SPEC_REL, "sha256": "older"}])
        self.steps({"write": writes("plan", "result", result_file("plan"))})
        self.assertTrue(self.ran(self.start("plan"))[-1].startswith("You are the plan stage session"))

    def test_done_with_no_new_task(self):
        self.before_update(driver(5, "complete"), {"execution": {}})
        self.update()
        self.assertEqual(self.cycle_next(), f"run: {START_REVIEW}\n")
        self.refused(self.start("execution"), "the execution stage is done: use --restart to run it again")
        self.steps(self.ends("final-review"))
        self.assertEqual(self.start("final-review").returncode, 0)

    def test_an_output_from_before_the_update_does_not_count(self):
        for kind, data in (("result", result_file("execution", status="blocked")),
                           ("questions", questions_file("execution"))):
            with self.subTest(kind):
                self.before_update(driver(3, "fix"), {"execution": DEAD})
                self.update(SIX)
                (self.folder / f"execution-{kind}.json").write_text(json.dumps(data))
                self.assertEqual(self.ran(self.start("execution"))[-1], f"{SPEC_CHANGED}{CONTINUE_PROMPT}")
                self.assertEqual(self.state("execution")["answers"], [])

    def test_a_session_that_ended_for_the_next_task(self):
        self.before_update({**driver(3), "session_end": True}, {"execution": DEAD})
        self.update(SIX)
        argv = self.ran(self.start("execution"))
        self.assertEqual(argv[1], "--session-id")
        self.assertTrue(argv[-1].startswith(f"{SPEC_CHANGED}You are the execution stage session"))

    def test_an_earlier_answer_is_no_repeat_after_an_update(self):
        for updated in (True, False):
            with self.subTest(updated=updated):
                self.before_update(driver(3, "fix"), {"execution": {**DEAD, "answers": [earlier_answer()]}})
                if updated:
                    self.update()
                self.steps({"write": writes("execution", "questions", questions_file("execution"))},
                           self.ends("execution"))
                self.ran(self.start("execution"))
                self.assertEqual(self.state("execution")["status"], "done" if updated else "questions")

    def test_the_answers_of_the_last_call_stay(self):
        last = earlier_answer(matter="log-format", call=2)
        self.before_update(driver(3, "fix"), {"execution": {**DEAD, "answers": [earlier_answer(), last]}})
        self.update()
        self.assertIn('"matter": "log-format"', self.ran(self.start("execution"))[-1])
        self.assertEqual(self.state("execution")["answers"], [last])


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

    def test_an_interrupted_stage_that_gets_no_grant(self):
        rows = [
            ("no update", False, True, {}),
            ("the plan needs no grant", True, False, {}),
            ("the stage has the grant", True, True, {"grant_config": True}),
        ]
        for name, updated, config, fields in rows:
            with self.subTest(name):
                self.before_update(driver(3, "fix"), {"execution": {**DEAD, **fields}})
                if updated:
                    self.update(SIX, config=config)
                else:
                    (self.folder / "plan-result.json").write_text(
                        json.dumps(result_file("plan", needs={"config": True})))
                self.assertEqual(self.cycle_next(), f"run: {START}\n")
                before = self.snapshot()
                self.refused(self.start("execution", GRANT),
                             f"the execution stage continues with its stored grant: run start without {GRANT}")
                self.assertEqual(self.snapshot(), before)

    def test_questions(self):
        self.before_update(driver(3, "fix"), {"execution": {"status": "questions"}})
        self.update(SIX, config=True)
        resume = f"{CMD} resume execution --plan {PLAN_REL} {GRANT}"
        self.assertEqual(self.cycle_next(), f"relay: {self.folder}/execution-questions.json\nrun: {resume}\n")
        done = run_stage(["resume", "execution", "--plan", PLAN_REL, GRANT], self.repo, self.home, self.env)
        self.assertTrue(self.ran(done)[-1].startswith(f"{SPEC_CHANGED}{GRANT_LINE}\nAnswers of the owner"))
        self.assertTrue(self.grant("old-session"))

    def test_a_failed_stage_names_the_command_with_the_grant(self):
        self.before_update(driver(3, "fix"), {"execution": {"status": "failed", "reason": "r"}})
        self.update(SIX, config=True)
        self.assertEqual(self.cycle_next(), "ask: execution failed: r\n")
        shown = run_stage(["show", "execution", "--plan", PLAN_REL], self.repo, self.home, self.env).stdout
        self.assertIn(f"To go on, run: {START} {GRANT}\n", shown)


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

    def test_the_grant_of_a_review_that_starts_again(self):
        self.before_update(driver(5, "complete"), {"execution": {}, "final-review": {"grant_config": True}})
        self.update(config=True)
        self.assertEqual(self.cycle_next(), f"run: {START_REVIEW} {GRANT}\n")
        self.refused(self.resume("final-review"), f"run {START_REVIEW} {GRANT}\n")


if __name__ == "__main__":
    unittest.main()
