"""Tests for the update of a plan after a changed spec: the comparison and `stage.py start plan --update`."""
from __future__ import annotations

import fcntl
import json
import subprocess
import sys
import unittest

from tests.helpers import TOOLS
from tests.stage_helpers import CONTRACT_REL, PLAN_REL, SPEC_REL, approve_spec, run_stage
from tests.test_stage_resume import ResumeCase
from tests.test_stage_start import earlier_answer, questions_file, result_file, sha256, writes

sys.path.insert(0, str(TOOLS))
from _plan_update import Progress, update_defect  # noqa: E402

HEAD = f"# Plan\n\n**Spec:** `{SPEC_REL}`\n\n"
UPDATE = f"python3 ~/.claude/tools/stage.py start plan --update --spec {SPEC_REL}"
START_PLAN = f"python3 ~/.claude/tools/stage.py start plan --spec {SPEC_REL}"
OUTDATED = f"stage.py: the plan was written for an earlier version of {SPEC_REL}; run {UPDATE}\n"
LAST_TASK = "the plan needs a last task with `Model: orchestrator`, whose checks run `Full checks:` and push the branch"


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


class UpdateDefectTest(unittest.TestCase):
    def test_what_an_update_may_change(self):
        in_work, between = Progress((1, 2, 3), 3, False), Progress((1, 2, 3), None, False)
        pushed = Progress((1, 2, 3, 4, 5), None, True)
        rows = [
            ("a changed task 4", in_work, changed(t4=task(4, "Other work.")), None),
            ("tasks 4 and 5 and the separator removed", in_work, changed(t4=None, t5=None), None),
            ("pushed and no new task", pushed, BEFORE, None),
            ("a byte in task 3", in_work, changed(t3=task(3, "Do the Work 3.")),
             "task 3 is finished or in work, and its text changed"),
            ("a finished task is missing", in_work, changed(t2=None),
             "task 2 is finished or in work, and the plan does not have it"),
            ("not pushed and no last task", between, changed(t4=None, t5=None), LAST_TASK),
        ]
        for name, found, after, expected in rows:
            with self.subTest(name):
                self.assertEqual(update_defect(BEFORE, after, found), expected)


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
        execution = (self.folder / "execution.json").read_bytes()
        for stage, verb in (("execution", "start"), ("execution", "resume"), ("final-review", "start")):
            with self.subTest(stage=stage, verb=verb):
                (self.folder / "execution.json").write_bytes(execution)
                if verb == "resume":
                    self.put_state(stage, status="questions")
                before = self.snapshot()
                result = getattr(self, verb)(stage)
                self.assertEqual((result.returncode, result.stdout, result.stderr), (4, "", OUTDATED))
                self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.calls(), [])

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
            f"{self.folder}/spec-change.diff", "Finished tasks: 1, 2. Task in work: 3. The branch is not pushed yet.",
            f"git diff --no-index --output={self.folder}/plan-change.diff {self.folder}/plan-before.md {PLAN_REL}",
        ):
            with self.subTest(needle):
                self.assertIn(needle, prompt)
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

    def test_a_failed_update_starts_a_new_session_with_the_first_copy(self):
        self.open_update(self.done_step(changed(t4=task(4, "Half.")), status="blocked"))
        session = self.state("plan")["session_id"]
        self.steps(self.done_step(status="blocked"))
        self.assertEqual(self.update().returncode, 3)
        self.assertNotEqual(self.state("plan")["session_id"], session)
        self.assertEqual((self.folder / "plan-before.md").read_text(), BEFORE)

    def test_a_new_approval_before_the_end_of_an_update(self):
        self.open_update()
        self.set_plan_state(status="questions", answers=[earlier_answer()])
        self.put_questions()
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

    def test_a_running_stage_refuses_an_update(self):
        self.finished_plan()
        self.change_spec()
        with open(self.folder / "execution.lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            before = self.snapshot()
            self.refused(self.update(), f"python3 ~/.claude/tools/stage.py stop execution --plan {PLAN_REL}")
            self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.calls(), [])

    def test_a_first_plan_that_never_ended(self):
        self.finished_plan(status="questions", answers=[earlier_answer()])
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
        self.assertEqual(self.state("plan")["answers"], [])
        self.assertEqual(self.state("plan")["docs"][0]["sha256"], sha256(self.repo / SPEC_REL))


if __name__ == "__main__":
    unittest.main()
