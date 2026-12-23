"""Tests for the update of a plan after a changed spec: the comparison and `stage.py start plan --update`."""
from __future__ import annotations

import fcntl
import json
import os
import subprocess
import sys
import unittest

from tests.helpers import TOOLS
from tests.stage_helpers import CONTRACT_REL, PLAN_REL, SPEC_REL, approve_spec, run_stage
from tests.test_stage_resume import DEAD_PID, ResumeCase
from tests.test_stage_start import STAGES, earlier_answer, questions_file, result_file, sha256, writes

sys.path.insert(0, str(TOOLS))
from _plan_update import Progress, progress, update_defect  # noqa: E402

HEAD = f"# Plan\n\n**Spec:** `{SPEC_REL}`\n\n"
UPDATE = f"python3 ~/.claude/tools/stage.py start plan --update --spec {SPEC_REL}"
START_PLAN = f"python3 ~/.claude/tools/stage.py start plan --spec {SPEC_REL}"
OUTDATED = f"stage.py: the plan was written for an earlier version of {SPEC_REL}; run {UPDATE}\n"
LAST_TASK = "the plan needs a last task with `Model: orchestrator` that runs the tests that `Checks:` leaves out"


def task(number: int, text: str = "", model: str = "sonnet") -> str:
    return f"### Task {number}: T{number}\n\n**Model:** {model}\n\n{text or f'Do the work {number}.'}\n"


def plan(*tasks: str) -> str:
    return HEAD + "\n---\n\n".join(tasks)


FIVE = {number: task(number) for number in range(1, 6)}
BEFORE = plan(*FIVE.values())


def changed(**tasks: str | None) -> str:
    """Return the plan with other texts for the named tasks (t1 to t6); None removes a task."""
    merged = {**FIVE, **{int(name[1:]): text for name, text in tasks.items()}}
    return plan(*(text for text in merged.values() if text is not None))


def driver(current: int, phase: str | None = None) -> dict:
    """Return a driver state in which each task below current is complete; phase is the one of the current task."""
    tasks = {str(number): {"phase": "complete"} for number in range(1, current)}
    if phase:
        tasks[str(current)] = {"phase": phase}
    return {"task": current, "tasks": tasks}


class ProgressTest(unittest.TestCase):
    def test_the_tasks_that_are_finished_or_in_work(self):
        rows = [
            ("no driver state", None, Progress((), None, False)),
            ("a current task that did not start", driver(3), Progress((1, 2), None, False)),
            ("a current task in work", driver(3, "fix"), Progress((1, 2, 3), 3, False)),
            ("earlier tasks without a state", {"task": 3, "tasks": {}}, Progress((1, 2), None, False)),
            ("the last task in work", driver(5, "checks"), Progress((1, 2, 3, 4, 5), 5, False)),
            ("the last task complete", driver(5, "complete"), Progress((1, 2, 3, 4, 5), None, True)),
        ]
        for name, state, expected in rows:
            with self.subTest(name):
                self.assertEqual(progress(state, BEFORE), expected)


class UpdateDefectTest(unittest.TestCase):
    IN_WORK = Progress((1, 2, 3), 3, False)
    BETWEEN = Progress((1, 2, 3), None, False)
    PUSHED = Progress((1, 2, 3, 4, 5), None, True)

    def test_permitted_updates(self):
        orchestrator = task(4, "Run the slow tests.", "orchestrator")
        rows = [
            ("no change", self.IN_WORK, BEFORE),
            ("a changed task 4", self.IN_WORK, changed(t4=task(4, "Other work."))),
            ("tasks 4 and 5 and the separator removed", self.IN_WORK, changed(t4=None, t5=None)),
            ("the separator stays", self.IN_WORK, changed(t4=None, t5=None) + "\n---\n\n"),
            ("a new task 4, the old ones renumbered", self.IN_WORK,
             plan(FIVE[1], FIVE[2], FIVE[3], task(4, "New."), task(5, "Do the work 4."), task(6, "Do the work 5."))),
            ("a new last task of the orchestrator", self.BETWEEN, changed(t4=orchestrator, t5=None)),
            ("an old task as the last one", self.BETWEEN, changed(t5=None)),
            ("pushed and no new task", self.PUSHED, BEFORE),
            ("pushed and a new task", self.PUSHED, plan(*FIVE.values(), task(6))),
            ("nothing started", Progress((), None, False), plan(task(1, "All new."))),
        ]
        for name, found, after in rows:
            with self.subTest(name):
                self.assertIsNone(update_defect(BEFORE, after, found))

    def test_a_finished_task_keeps_its_number_and_its_text(self):
        other_text = "task {} is finished or in work, and its text changed"
        missing = "task 2 is finished or in work, and the plan does not have it"
        fenced = "```\n" + FIVE[2] + "```\n"
        rows = [
            ("a byte in task 1", changed(t1=task(1, "Do the work 1!")), other_text.format(1)),
            ("a byte in task 3", changed(t3=task(3, "Do the Work 3.")), other_text.format(3)),
            ("a space at the end of task 3", changed(t3=task(3, "Do the work 3. ")), other_text.format(3)),
            ("the last sentence", changed(t3=task(3, "Do another work.")), other_text.format(3)),
            ("a sentence at the end", changed(t3=FIVE[3] + "\nAnd more.\n"), other_text.format(3)),
            ("missing", changed(t2=None), missing),
            ("in a code fence", changed(t2=fenced), missing),
            ("another number", changed(t2=None, t6=task(6, "Do the work 2.")), missing),
            ("twice", plan(*FIVE.values(), FIVE[2]), "task 2 is finished or in work, and the plan has it 2 times"),
        ]
        for name, after, expected in rows:
            with self.subTest(name):
                self.assertEqual(update_defect(BEFORE, after, self.IN_WORK), expected)

    def test_a_branch_that_is_not_pushed_needs_a_last_task(self):
        self.assertEqual(update_defect(BEFORE, changed(t4=None, t5=None), self.BETWEEN), LAST_TASK)
        self.assertEqual(update_defect(BEFORE, HEAD, Progress((), None, False)), LAST_TASK)


class UpdateStageTest(ResumeCase):
    def setUp(self):
        super().setUp()
        self.plan = self.repo / PLAN_REL
        self.plan.write_text(BEFORE)
        self.first_spec = (self.repo / SPEC_REL).read_text()
        self.steps(self.done_step())

    def finished_plan(self, **fields) -> None:
        """Store a plan stage that ended with done for the present spec."""
        spec = self.repo / SPEC_REL
        self.put_state("plan", **{
            "docs": [{"path": rel, "sha256": sha256(self.repo / rel)} for rel in (SPEC_REL, CONTRACT_REL)],
            "spec_sha256": sha256(spec), **fields})
        (self.folder / "spec-of-plan.md").write_bytes(spec.read_bytes())

    def set_plan_state(self, **fields) -> None:
        self.put_state("plan", **{**self.state("plan"), **fields})

    def approve(self, text: str) -> None:
        """Write a spec, close each step of the spec stage for it and approve it."""
        spec = self.repo / SPEC_REL
        spec.write_text(text)
        record = json.loads((self.folder / "spec.json").read_text())
        record["jev"]["spec_sha256"] = sha256(spec)
        (self.folder / "spec.json").write_text(json.dumps(record))
        approve_spec(self.repo)

    def change_spec(self, line: str = "One more rule.") -> None:
        self.approve(f"{self.first_spec}\n{line}\n")

    def put_driver(self, state: dict) -> None:
        (self.folder / "driver.json").write_text(json.dumps(state))

    def update(self) -> subprocess.CompletedProcess:
        return self.start("plan", "--update")

    def steps(self, *steps: dict) -> None:
        """Install the calls of claude and forget the earlier ones."""
        (self.work / "calls.jsonl").unlink(missing_ok=True)
        self.install(*steps)

    def done_step(self, after: str | None = None, status: str = "done") -> dict:
        """Return a call that writes the plan, when it is given, and a valid result."""
        files = writes("plan", "result", result_file("plan", status=status))
        return {"write": files if after is None else {**files, PLAN_REL: after}}

    def open_update(self, *steps: dict) -> None:
        """Start an update of a finished plan for a changed spec; without calls its session ends with blocked."""
        self.plan.write_text(BEFORE)
        self.approve(self.first_spec)
        self.finished_plan()
        self.change_spec()
        self.steps(*(steps or [self.done_step(status="blocked")]))
        self.update()

    def ask_owner(self) -> None:
        """Bring an open update to the state questions, with the answers of the owner in place."""
        self.open_update()
        self.set_plan_state(status="questions", answers=[earlier_answer()])
        self.put_questions()

    def put_questions(self) -> None:
        (self.folder / "plan-questions.json").write_text(json.dumps(questions_file("plan")))
        self.answer(json.dumps({"answers": {"date-format": {"option": 1}}}))

    def refused(self, result: subprocess.CompletedProcess, *needles: str) -> None:
        self.assertEqual((result.returncode, result.stdout), (4, ""), result.stderr)
        for needle in needles:
            self.assertIn(needle, result.stderr)

    def test_an_outdated_plan_stops_each_stage(self):
        self.finished_plan()
        self.put_state("execution", status="done")
        self.change_spec()
        states = {name: (self.folder / f"{name}.json").read_bytes() for name in ("plan", "execution")}
        for stage in STAGES:
            for verb, status in (("start", None), ("start", "running"), ("resume", "questions")):
                with self.subTest(stage=stage, verb=verb, status=status):
                    for name, data in states.items():
                        (self.folder / f"{name}.json").write_bytes(data)
                    if status and stage == "plan":
                        self.set_plan_state(status=status)
                    elif status:
                        self.put_state(stage, status=status)
                    before = self.snapshot()
                    result = self.start(stage) if verb == "start" else self.resume(stage)
                    self.assertEqual((result.returncode, result.stdout, result.stderr), (4, "", OUTDATED))
                    self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.calls(), [])

    def test_the_first_done_plan_stores_its_version(self):
        self.assertEqual(self.start("plan").returncode, 0)
        self.assertEqual(self.state("plan")["spec_sha256"], sha256(self.repo / SPEC_REL))
        self.assertEqual((self.folder / "spec-of-plan.md").read_bytes(),
                         (self.folder / "spec-approved.md").read_bytes())

    def test_a_restart_keeps_the_version_of_the_plan(self):
        self.finished_plan()
        self.steps(self.done_step(status="blocked"))
        self.assertEqual(self.start("plan", "--restart").returncode, 3)
        self.assertEqual(self.state("plan")["spec_sha256"], sha256(self.repo / SPEC_REL))

    def test_an_update(self):
        self.finished_plan(answers=[earlier_answer()])
        self.put_driver(driver(3, "fix"))
        self.change_spec()
        self.steps(self.done_step(changed(t4=task(4, "Other work."))))
        done = self.update()
        self.assertEqual(done.returncode, 0, done.stderr)
        (call,) = self.calls()
        prompt = call["argv"][-1]
        for needle in (
            f"{self.folder}/spec-change.diff", PLAN_REL, f"{self.folder}/plan-before.md",
            "Finished tasks: 1, 2. Task in work: 3. The branch is not pushed yet.",
            "1. Name each task that the difference affects, and each task that uses a file, a function or a result of "
            "such a task.",
            "2. Write again only those of them that did not start. You can also add, remove and renumber tasks that "
            "did not start.",
            "3. A task that is finished or in work keeps its number and its text.",
            "before the first task that needs this result and after the task in work",
            "4. When the difference affects no task, the plan stays as it is.",
            "`Model: orchestrator`", "the tests that `Checks:` leaves out",
            f"git diff --no-index --output={self.folder}/plan-change.diff {self.folder}/plan-before.md {PLAN_REL}",
            "needs for the whole plan, also when no task changed",
        ):
            with self.subTest(needle):
                self.assertIn(needle, prompt)
        self.assertNotIn("write the plan to", prompt)
        difference = (self.folder / "spec-change.diff").read_text()
        self.assertIn("+One more rule.\n", difference)
        self.assertNotIn("\n-", difference.split("@@", 1)[1])
        state = self.state("plan")
        self.assertEqual(state["status"], "done")
        self.assertEqual(state["spec_sha256"], sha256(self.repo / SPEC_REL))
        self.assertEqual(state["answers"], [])
        self.assertNotIn("update", state)
        self.assertEqual((self.folder / "spec-of-plan.md").read_bytes(), (self.repo / SPEC_REL).read_bytes())
        self.assertFalse((self.folder / "plan-before.md").exists())

    def test_a_copy_that_an_ended_update_left_is_replaced(self):
        self.finished_plan()
        (self.folder / "plan-before.md").write_text("left by an update that ended")
        self.change_spec()
        self.steps(self.done_step(HEAD, status="blocked"))
        self.assertEqual(self.update().returncode, 3)
        self.assertTrue(self.state("plan")["update"])
        self.assertEqual((self.folder / "plan-before.md").read_text(), BEFORE)

    def test_a_defect_of_the_comparison(self):
        defect = "task 1 is finished or in work, and its text changed"
        defective = self.done_step(changed(t1=task(1, "Changed.")))
        self.put_driver(driver(3))
        for name, second, status in (("corrected", self.done_step(BEFORE), "done"), ("again", defective, "failed")):
            with self.subTest(name):
                self.open_update(defective, second)
                first, correction = self.calls()
                self.assertEqual(correction["argv"][1:3], ["--resume", first["argv"][2]])
                self.assertIn(defect, correction["argv"][-1])
                self.assertEqual(self.state("plan")["status"], status)
        self.assertIn(defect, self.state("plan")["reason"])
        self.assertEqual((self.folder / "plan-before.md").read_text(), BEFORE)
        self.assertNotEqual(self.state("plan")["spec_sha256"], sha256(self.repo / SPEC_REL))
        shown = run_stage(["show", "plan", "--spec", SPEC_REL], self.repo, self.home, self.env).stdout
        self.assertIn(f"To go on, run: {UPDATE}\n", shown)

    def test_a_defect_after_an_interruption(self):
        self.put_driver(driver(3))
        for corrected, status, calls in ((False, "done", 1), (True, "failed", 0)):
            with self.subTest(corrected=corrected):
                self.open_update()
                self.interrupt()
                self.set_plan_state(plan_corrected=corrected)
                (self.folder / "plan-result.json").write_text(json.dumps(result_file("plan")))
                self.plan.write_text(changed(t1=task(1, "Changed.")))
                self.steps(self.done_step(BEFORE))
                self.update()
                self.assertEqual(self.state("plan")["status"], status)
                self.assertEqual(len(self.calls()), calls)

    def test_a_file_of_the_comparison_that_cannot_be_read(self):
        for name, text in (("plan-before.md", None), ("driver.json", "{")):
            with self.subTest(name):
                self.open_update()
                self.interrupt()
                (self.folder / "plan-result.json").write_text(json.dumps(result_file("plan")))
                (self.folder / name).unlink(missing_ok=True)
                if text is not None:
                    (self.folder / name).write_text(text)
                self.assertEqual(self.update().returncode, 1)
                self.assertEqual(self.state("plan")["status"], "failed")
                self.assertIn(name, self.state("plan")["reason"])

    def test_an_interrupted_update_continues_its_session(self):
        for transcript in (True, False):
            with self.subTest(transcript=transcript):
                self.open_update()
                session = self.state("plan")["session_id"]
                self.interrupt()
                if not transcript:
                    self.transcript(session).unlink()
                self.steps(self.done_step())
                self.assertEqual(self.update().returncode, 0)
                (call,) = self.calls()
                self.assertEqual(call["argv"][1:3], ["--resume" if transcript else "--session-id", session])
                self.assertEqual("spec-change.diff" in call["argv"][-1], not transcript)
                self.assertEqual(self.state("plan")["status"], "done")

    def test_a_failed_update_starts_a_new_session_with_the_first_copy(self):
        self.open_update(self.done_step(changed(t4=task(4, "Half.")), status="blocked"))
        session = self.state("plan")["session_id"]
        self.steps(self.done_step(status="blocked"))
        self.assertEqual(self.update().returncode, 3)
        self.assertNotEqual(self.state("plan")["session_id"], session)
        self.assertEqual((self.folder / "plan-before.md").read_text(), BEFORE)

    def test_an_update_with_questions(self):
        self.ask_owner()
        self.steps(self.done_step())
        self.refused(self.update(), "the plan stage waits for answers: use resume")
        done = self.resume()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.state("plan")["spec_sha256"], sha256(self.repo / SPEC_REL))

    def test_invalid_questions_of_an_update_name_a_command_that_goes_on(self):
        self.ask_owner()
        (self.folder / "plan-questions.json").write_text("{oops")
        self.steps(self.done_step(status="blocked"))
        refused = self.resume()
        self.refused(refused, f"plan-questions.json is not valid; run {UPDATE} --restart\n")
        self.plan.write_text(changed(t5=task(5, "Half.")))
        ended = self.run_named_command(refused)
        self.assertEqual(ended.returncode, 3, ended.stderr)
        self.assertEqual(len(self.calls()), 1)
        self.assertIn("+One more rule.\n", (self.folder / "spec-change.diff").read_text())
        self.assertEqual((self.folder / "plan-before.md").read_text(), BEFORE)

    def test_a_new_approval_before_the_end_of_an_update(self):
        for status in ("running", "failed", "questions"):
            with self.subTest(status):
                self.ask_owner()
                self.set_plan_state(status=status)
                session = self.state("plan")["session_id"]
                self.change_spec("The newest rule.")
                self.steps(self.done_step())
                self.refused(self.resume(), UPDATE)
                self.assertEqual(self.update().returncode, 0)
                (call,) = self.calls()
                self.assertEqual(call["argv"][1], "--session-id")
                self.assertNotEqual(call["argv"][2], session)
                difference = (self.folder / "spec-change.diff").read_text()
                self.assertIn("+The newest rule.\n", difference)
                self.assertNotIn("One more rule.", difference)

    def test_the_first_spec_approved_again_while_the_update_is_open(self):
        self.open_update()
        self.approve(self.first_spec)
        self.refused(self.start("execution"), UPDATE)
        self.steps(self.done_step())
        self.assertEqual(self.update().returncode, 0)
        self.assertEqual((self.folder / "spec-change.diff").read_text(), "")
        self.assertNotIn("update", self.state("plan"))

    def test_an_interruption_between_the_writes_of_the_end(self):
        self.open_update()
        self.interrupt()
        (self.folder / "plan-result.json").write_text(json.dumps(result_file("plan")))
        (self.folder / "spec-of-plan.md").write_bytes((self.repo / SPEC_REL).read_bytes())
        self.refused(self.start("execution"), UPDATE)
        self.assertEqual(self.update().returncode, 0)
        self.assertEqual(self.state("plan")["status"], "done")
        self.assertFalse((self.folder / "plan-before.md").exists())

    def test_a_running_stage_refuses_an_update(self):
        self.finished_plan()
        self.change_spec()
        for stage in ("execution", "final-review"):
            with self.subTest(stage), open(self.folder / f"{stage}.lock", "w") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                before = self.snapshot()
                self.refused(self.update(), f"python3 ~/.claude/tools/stage.py stop {stage} --plan {PLAN_REL}")
                self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.calls(), [])

    def test_no_other_stage_starts_while_the_update_runs(self):
        self.finished_plan()
        self.put_state("execution", status="done")
        self.change_spec()
        self.set_plan_state(status="running", update=True, runner_pid=os.getpid())
        for stage in ("execution", "final-review"):
            with self.subTest(stage):
                self.refused(self.start(stage), OUTDATED)

    def test_what_refuses_an_update(self):
        self.refused(self.update(), "no plan was finished", START_PLAN)
        self.put_state("plan", status="failed")
        self.refused(self.update(), "no plan was finished", START_PLAN)
        self.finished_plan()
        self.refused(self.update(), f"the plan fits the approved version of {SPEC_REL}")
        self.change_spec()
        self.plan.unlink()
        self.refused(self.update(), f"{self.plan}: ")
        self.plan.write_text(BEFORE)
        wrong = self.start("execution", "--update")
        self.assertEqual((wrong.returncode, wrong.stderr),
                         (64, "stage.py: --update is valid only with the stage plan\n"))
        self.assertEqual(self.calls(), [])

    def test_a_first_plan_that_never_ended(self):
        for status in ("questions", "failed", "running"):
            with self.subTest(status):
                self.approve(self.first_spec)
                self.finished_plan(status=status, answers=[earlier_answer()], runner_pid=DEAD_PID)
                state = self.state("plan")
                del state["spec_sha256"]
                (self.folder / "plan.json").write_text(json.dumps(state))
                (self.folder / "spec-of-plan.md").unlink()
                self.put_questions()
                self.change_spec()
                self.steps(self.done_step())
                self.refused(self.resume(), START_PLAN)
                done = self.start("plan")
                self.assertEqual(done.returncode, 0, done.stderr)
                (call,) = self.calls()
                self.assertEqual(call["argv"][1], "--session-id")
                self.assertNotEqual(call["argv"][2], "old-session")
                self.assertNotIn("spec-change.diff", call["argv"][-1])
                self.assertEqual(self.state("plan")["answers"], [])
                self.assertEqual(self.state("plan")["docs"][0]["sha256"], sha256(self.repo / SPEC_REL))

    def test_changed_documents_begin_no_new_session_of_a_done_plan_or_of_another_stage(self):
        stale = [{"path": CONTRACT_REL, "sha256": "stale"}]
        self.finished_plan(docs=stale)
        self.refused(self.start("plan"), "the plan stage is done: use --restart to run it again")
        self.put_state("execution", status="running", session_id="sess-e", docs=stale, runner_pid=DEAD_PID)
        self.transcript("sess-e").parent.mkdir(parents=True)
        self.transcript("sess-e").touch()
        self.steps({"write": writes("execution", "result", result_file("execution"))})
        self.start("execution")
        self.assertEqual(self.calls()[0]["argv"][1:3], ["--resume", "sess-e"])

    def test_a_plan_from_before_the_change(self):
        self.put_state("plan", status="done")
        self.steps({"write": writes("execution", "result", result_file("execution"))})
        done = self.start("execution")
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_a_plan_without_a_version_belongs_to_the_first_approved_spec(self):
        self.put_state("plan", status="done")
        (self.folder / "spec-of-plan.md").write_text(self.first_spec)
        self.change_spec()
        self.refused(self.start("execution"), OUTDATED)
        self.assertEqual(self.update().returncode, 0)


if __name__ == "__main__":
    unittest.main()
