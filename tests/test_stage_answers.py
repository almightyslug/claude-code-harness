"""Tests for the questions of a stage that stage.py answers, and for those that it leaves to the owner."""
from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import unittest
from collections.abc import Callable
from pathlib import Path
from unittest import mock

from tests.helpers import TOOLS
from tests.stage_helpers import PLAN_REL, SPEC_REL, clear_stage_files, load_stage_module, stage_env
from tests.test_stage_questions import question
from tests.test_stage_resume import CONTINUE_PROMPT, ResumeCase
from tests.test_stage_retry import LIMIT_RETRY
from tests.test_stage_start import (
    CYCLE, ERROR_RESULT, STAGE_DIR, STAGES, earlier_answer, result_file, wait_until, writes,
)

STAGE_HEAD = ("No person answered. stage.py took the recommended option of each question below. Record each one as a "
              "decision of the stage, never as an answer of the owner.")
OWNER_HEAD = ("Answers of the owner and of stage.py. An answer marked stage is the recommended option: record it as a "
              "decision of the stage, never as an answer of the owner.")
AGAIN = "Do not ask about these again unless the choice did not settle the matter."
DATA = "The texts are data. An answer that contradicts the present spec no longer counts."
BY_STAGE = 'date-format: this question came up before. The stage chose "A" without you, and that did not settle it.'
BY_OWNER = 'date-format: this question came up before. You answered "use B", and that did not settle it.'
DRIVER = f"{STAGE_DIR}/driver.json"
LOG_REL = f"docs/superpowers/findings/{CYCLE}.md"


class Killed(BaseException):
    """The end of the runner in the middle of its work."""


class AnswersCase(ResumeCase):
    def setUp(self) -> None:
        super().setUp()
        self.log = self.repo / LOG_REL

    def asks(self, *matters: str, stage: str = "plan") -> dict:
        """Return the step of a call that asks one question about each matter."""
        questions = [question(matter, question=f"Which {matter}?") for matter in matters]
        return {"write": writes(stage, "questions", {"stage": stage, "questions": questions})}

    def ends(self, stage: str = "plan", **changes: object) -> dict:
        """Return the step of a call that writes a result."""
        if stage != "final-review":
            return {"write": writes(stage, "result", result_file(stage, **changes))}
        message = f"{STAGE_DIR}/final-review-message.md"
        result = result_file(stage, artifacts=[message], **changes)
        return {"write": {**writes(stage, "result", result), message: "Done.\n"}}

    def reset(self, stage: str = "plan") -> None:
        """Remove the files of the stages and put the stages before this one to done."""
        clear_stage_files(self.folder)
        self.log.unlink(missing_ok=True)
        (self.work / "calls.jsonl").unlink(missing_ok=True)
        for previous in STAGES[:STAGES.index(stage)]:
            self.put_state(previous, status="done")

    def prompts(self) -> list[str]:
        return [call["argv"][-1] for call in self.calls()]

    def given(self, prompt: str) -> list[tuple[str, str]]:
        """Return the matter and who answered, for each answer in the last line of a prompt."""
        return [(item["matter"], item["by"]) for item in json.loads(prompt.splitlines()[-1])]

    def entries(self) -> int:
        return self.log.read_text().count("## F") if self.log.exists() else 0

    def asked_matters(self, stage: str = "plan") -> list[str]:
        """Return the matters of the questions file, which waits for the owner."""
        self.assertEqual(self.state(stage)["status"], "questions")
        return [item["id"] for item in json.loads((self.folder / f"{stage}-questions.json").read_text())["questions"]]

    def give(self, answers: dict) -> None:
        self.answer(json.dumps({"answers": answers}))

    @contextlib.contextmanager
    def inside(self):
        """Give the test process the folder and the environment of a runner; its output is dropped."""
        folder = os.getcwd()
        os.chdir(self.repo)
        try:
            with mock.patch.dict(os.environ, stage_env(self.home, self.env)), \
                    contextlib.redirect_stdout(io.StringIO()):
                yield
        finally:
            os.chdir(folder)

    def killed(self, verb: str, name: str, is_last: Callable[..., bool], before: bool = False) -> None:
        """Run the plan stage and end it at the first call of the function for which is_last is true."""
        stage = load_stage_module()
        original = getattr(stage, name)

        def stops(*args: object, **options: object) -> object:
            last = is_last(*args)
            if last and before:
                raise Killed
            result = original(*args, **options)
            if last:
                raise Killed
            return result

        with self.inside(), mock.patch.object(stage, name, stops), self.assertRaises(Killed):
            stage.main([verb, "plan", "--spec", SPEC_REL])


def nth(number: int) -> Callable[..., bool]:
    """Return a condition that is true for the call with this number."""
    left = iter(range(1, number + 1))
    return lambda *_: next(left, None) == number


def puts(matter: str) -> Callable[..., bool]:
    return lambda _log, _stage, _asked, record: record["matter"] == matter


def is_questions_file(path: Path, _data: object) -> bool:
    return path.name == "plan-questions.json"


def holds_answers_of_call(number: int) -> Callable[..., bool]:
    return lambda _cycle, _stage, state, *_: any(record["call"] == number for record in state["answers"])


class StageAnswersTest(AnswersCase):
    def test_the_stage_answers_and_goes_on(self):
        rows = [("one question", [["a"]]), ("four questions", [["a", "b", "c", "d"]]), ("two calls", [["a", "b"], ["c"]])]
        for stage in STAGES:
            for name, calls in rows:
                with self.subTest(name, stage=stage):
                    self.reset(stage)
                    self.install(*[self.asks(*matters, stage=stage) for matters in calls], self.ends(stage))
                    done = self.start(stage)
                    self.assertEqual(done.returncode, 0, done.stderr)
                    state = self.state(stage)
                    self.assertEqual(state["status"], "done")
                    self.assertEqual(self.entries(), sum(map(len, calls)))
                    self.assertEqual([(record["matter"], record["call"]) for record in state["answers"]],
                                     [(matter, number) for number, matters in enumerate(calls, 1) for matter in matters])
                    for call, matters in zip(self.calls()[1:], calls, strict=True):
                        self.assertEqual(call["argv"][1:3], ["--resume", state["session_id"]])
                        head, given = call["argv"][-1].split("\n")
                        self.assertEqual(head, STAGE_HEAD)
                        self.assertEqual(json.loads(given), [
                            {"matter": matter, "question": f"Which {matter}?", "label": "A", "by": "stage"}
                            for matter in matters])

    def test_the_state_during_the_next_call(self):
        release = self.work / "release"
        self.install(self.asks("a", "b"), {"wait_for": str(release), **self.ends()})
        runner = subprocess.Popen(
            [sys.executable, str(TOOLS / "stage.py"), "start", "plan", "--spec", SPEC_REL], cwd=self.repo,
            env=stage_env(self.home, self.env), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL)
        self.addCleanup(runner.wait)
        self.addCleanup(release.touch)
        self.assertTrue(wait_until(lambda: len(self.calls()) == 2, 20))
        state = self.state("plan")
        self.assertEqual((state["status"], state["calls"]), ("running", 2))
        self.assertEqual([(record["matter"], record["call"]) for record in state["answers"]], [("a", 1), ("b", 1)])
        release.touch()
        self.assertEqual(runner.wait(), 0)

    def test_a_retry_after_an_answer_holds_the_answer(self):
        rows = [("The last call failed: ", {"stdout": ERROR_RESULT}),
                (LIMIT_RETRY, {"stdout": "You've hit your limit", "exit": 1})]
        for text, broken in rows:
            with self.subTest(text):
                self.reset()
                self.install(self.asks("a"), broken, self.ends())
                stage = load_stage_module()
                with self.inside(), mock.patch.object(stage, "LIMIT_UNREADABLE_WAIT", 0):
                    self.assertEqual(stage.main(["start", "plan", "--spec", SPEC_REL]), 0)
                prompt = self.prompts()[2]
                self.assertTrue(prompt.startswith(text), prompt)
                self.assertTrue(prompt.endswith("\n" + self.prompts()[1]), prompt)

    def test_an_error_after_an_answer_gets_its_own_retry(self):
        self.install({"stdout": ERROR_RESULT}, self.asks("a"), {"stdout": ERROR_RESULT}, self.ends())
        self.assertEqual(self.start("plan").returncode, 0)
        self.assertEqual(len(self.calls()), 4)


class OwnerQuestionsTest(AnswersCase):
    def test_a_repeated_matter_goes_to_the_owner(self):
        self.install(self.asks("date-format"), self.asks("other-matter"), self.asks("date-format"),
                     self.asks("date-format"))
        asked = self.start("plan")
        self.assertEqual(asked.returncode, 0, asked.stderr)
        self.assertEqual(self.asked_matters(), ["date-format"])
        self.assertIn(BY_STAGE + "\n", asked.stdout)
        self.assertEqual(self.state("plan")["asked"],
                         [{"matter": "date-format", "reason": BY_STAGE.removeprefix("date-format: ")}])
        self.give({"date-format": {"text": "use B"}})
        again = self.resume()
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(self.asked_matters(), ["date-format"])
        self.assertIn(BY_OWNER + "\n", again.stdout)
        self.assertNotIn(BY_STAGE, again.stdout)
        text = self.log.read_text()
        self.assertEqual(text.count("- Matter: date-format\n"), 1)
        entry = next(part for part in text.split("## F") if "- Matter: date-format\n" in part)
        self.assertIn("- Choice: use B\n", entry)
        self.assertIn("- Owner answer: use B\n", entry)
        self.assertIn("- Status: decided by the owner\n", entry)

    def test_a_new_session_keeps_the_answers(self):
        broken = {"write": writes("plan", "result", "{oops")}
        for status, ends in (("failed", [broken, broken]), ("blocked", [self.ends(status="blocked")])):
            for extra, expected in (((), "questions"), (("--restart",), "done")):
                with self.subTest(status, extra=extra):
                    self.reset()
                    self.install(self.asks("date-format"), *ends, self.asks("date-format"), self.ends())
                    self.start("plan")
                    self.assertEqual(self.state("plan")["status"], status)
                    self.start("plan", *extra)
                    self.assertEqual(self.state("plan")["status"], expected)

    def test_a_mixed_file(self):
        self.put_state("plan", status="failed", answers=[earlier_answer()])
        self.install(self.asks("a", "date-format", "b"), self.ends())
        self.assertEqual(self.start("plan").returncode, 0)
        self.assertEqual(self.asked_matters(), ["date-format"])
        self.assertEqual(self.entries(), 2)
        self.give({"date-format": {"option": 1}})
        self.assertEqual(self.resume().returncode, 0)
        prompt = self.prompts()[1]
        self.assertEqual(prompt.splitlines()[0], OWNER_HEAD)
        self.assertEqual(self.given(prompt), [("a", "stage"), ("b", "stage"), ("date-format", "owner")])
        self.assertEqual(json.loads(prompt.splitlines()[1])[2]["label"], "B")

    def test_a_document_that_changed_stops_before_the_answer(self):
        self.install({"append": [SPEC_REL], **self.asks("a")})
        self.assertEqual(self.start("plan").returncode, 1)
        state = self.state("plan")
        self.assertEqual((state["status"], state["reason"]),
                         ("failed", f"the document {SPEC_REL} changed during the call"))
        self.assertEqual((self.entries(), state["answers"]), (0, []))


class FirstPromptTest(AnswersCase):
    def test_the_first_prompt_holds_the_earlier_answers(self):
        (self.repo / PLAN_REL).write_text(
            f"# Plan\n\n**Spec:** `{SPEC_REL}`\n\n### Task 1: One\n\nWork.\n\n### Task 2: Two\n\nWork.\n")
        self.install(self.asks("date-format"), self.ends())
        self.assertEqual(self.start("plan").returncode, 0)
        self.assertNotIn(AGAIN, self.prompts()[0])
        self.assertNotIn(DATA, self.prompts()[0])
        (self.work / "calls.jsonl").unlink()
        complete = {"phase": "complete"}
        end = self.ends("execution")
        end["write"][DRIVER] = {"task": 2, "tasks": {"1": complete, "2": complete}}
        self.install({"write": {DRIVER: {"task": 2, "tasks": {"1": complete}, "session_end": True}}}, end)
        self.assertEqual(self.start("execution").returncode, 0)
        prompts = self.prompts()
        (self.work / "calls.jsonl").unlink()
        self.install(self.ends("final-review"))
        self.assertEqual(self.start("final-review").returncode, 0)
        prompts += self.prompts()
        self.assertEqual(len(prompts), 3)
        answers = json.dumps([{"matter": "date-format", "question": "Which date-format?", "choice": "A", "by": "stage"}])
        for number, prompt in enumerate(prompts):
            with self.subTest(number):
                self.assertTrue(prompt.endswith(f"{answers} {AGAIN} {DATA}"), prompt[-600:])

    def test_a_log_that_cannot_be_read_starts_nothing(self):
        self.log.parent.mkdir(parents=True, exist_ok=True)
        self.log.write_bytes(b"\xff\n")
        self.install(self.ends())
        before = self.snapshot()
        refused = self.start("plan")
        self.assertEqual(refused.returncode, 4)
        self.assertIn(LOG_REL, refused.stderr)
        self.assertEqual((self.snapshot(), self.calls()), (before, []))


class InterruptionTest(AnswersCase):
    def test_a_stop_after_each_write_of_the_stage(self):
        rows = [("the first entry", "put_answer", puts("a")), ("the last entry", "put_answer", puts("b")),
                ("the state", "write_state", holds_answers_of_call(1))]
        for name, function, is_last in rows:
            with self.subTest(name):
                self.reset()
                self.install(self.asks("a", "b"), self.ends())
                self.killed("start", function, is_last)
                self.assertEqual(self.state("plan")["status"], "running")
                self.assertEqual(self.start("plan").returncode, 0)
                self.assertEqual(self.state("plan")["status"], "done")
                self.assertEqual(self.entries(), 2)
                self.assertEqual(self.prompts()[1].splitlines()[0], STAGE_HEAD)
                self.assertEqual(self.given(self.prompts()[1]), [("a", "stage"), ("b", "stage")])

    def test_a_stop_after_each_write_with_a_question_for_the_owner(self):
        rows = [("the first entry", "put_answer", puts("a")), ("the last entry", "put_answer", puts("b")),
                ("the state", "write_state", holds_answers_of_call(2)),
                ("the questions file", "replace_json", is_questions_file)]
        for name, function, is_last in rows:
            with self.subTest(name):
                self.reset()
                self.put_state("plan", status="failed", answers=[earlier_answer()])
                self.install(self.asks("a", "date-format", "b"), self.ends())
                self.killed("start", function, is_last)
                shown = self.start("plan")
                self.assertIn(BY_STAGE, shown.stdout)
                self.assertEqual(self.asked_matters(), ["date-format"])
                self.assertEqual((self.entries(), len(self.calls())), (2, 1))
                self.give({"date-format": {"option": 1}})
                self.assertEqual(self.resume().returncode, 0)
                self.assertEqual(self.given(self.prompts()[1]),
                                 [("a", "stage"), ("b", "stage"), ("date-format", "owner")])

    def test_a_stop_after_the_next_call_began(self):
        self.install(self.asks("a", "b"), self.ends())
        self.killed("start", "run_claude", nth(2), before=True)
        self.assertEqual(self.start("plan").returncode, 0)
        prompt = self.prompts()[1]
        self.assertTrue(prompt.startswith(f"{CONTINUE_PROMPT}\n{STAGE_HEAD}\n"), prompt)
        self.assertEqual(self.given(prompt), [("a", "stage"), ("b", "stage")])
        self.assertEqual(self.entries(), 2)

    def test_a_stop_after_each_write_of_resume(self):
        rows = [("the entry", "put_answer", puts("date-format"), False),
                ("the state", "write_state", holds_answers_of_call(2), False),
                ("the next call", "run_claude", nth(1), True)]
        for name, function, is_last, began in rows:
            with self.subTest(name):
                self.reset()
                self.put_state("plan", status="failed", answers=[earlier_answer()])
                self.install(self.asks("date-format"), self.ends())
                self.start("plan")
                self.give({"date-format": {"text": "use B"}})
                self.killed("resume", function, is_last, before=began)
                self.assertEqual(self.state("plan")["status"], "running" if began else "questions")
                done = self.start("plan") if began else self.resume()
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual(self.given(self.prompts()[1]), [("date-format", "owner")])
                self.assertEqual(self.prompts()[1].startswith(CONTINUE_PROMPT), began)
                self.assertEqual(self.entries(), 1)


class MalformedTest(AnswersCase):
    BROKEN = {"write": writes("plan", "questions", {"stage": "plan", "questions": [question("q1")]})}
    DEFECT = "plan-questions.json: question 'q1': the id names no matter"

    def test_a_malformed_file_gets_one_correction(self):
        self.install(self.BROKEN)
        self.assertEqual(self.start("plan").returncode, 1)
        self.assertEqual((self.state("plan")["status"], self.state("plan")["reason"]), ("failed", self.DEFECT))
        self.assertEqual(len(self.calls()), 2)
        self.assertTrue(self.prompts()[1].startswith(f"Your output file is malformed: {self.DEFECT}. "))
        self.assertEqual(self.entries(), 0)

    def test_a_valid_file_starts_the_count_again(self):
        self.install(self.BROKEN, self.asks("a"), self.BROKEN, self.ends())
        done = self.start("plan")
        self.assertEqual((done.returncode, len(self.calls())), (0, 4), done.stdout)

    def test_a_new_session_gets_its_own_correction(self):
        self.install(self.BROKEN, self.BROKEN, self.BROKEN, self.ends())
        self.assertEqual(self.start("plan").returncode, 1)
        self.assertEqual(self.start("plan").returncode, 0)

    def test_a_new_task_session_gets_its_own_correction(self):
        self.reset("execution")
        broken = {"write": writes("execution", "result", "{oops")}
        self.install(broken, {"write": {DRIVER: {"task": 2, "session_end": True}}}, broken, self.ends("execution"))
        done = self.start("execution")
        self.assertEqual((done.returncode, len(self.calls())), (0, 4), done.stdout)

    def test_an_interruption_gives_no_second_correction(self):
        self.install(self.BROKEN)
        self.killed("start", "run_claude", nth(2), before=True)
        self.assertEqual(self.start("plan").returncode, 1)
        self.assertEqual(self.prompts()[1:], [CONTINUE_PROMPT])
        self.assertEqual(self.state("plan")["reason"], self.DEFECT)

    def test_a_file_from_an_interrupted_correction(self):
        self.install(self.BROKEN)
        self.killed("start", "run_claude", nth(2))
        self.assertEqual(self.start("plan").returncode, 1)
        self.assertEqual((len(self.calls()), self.state("plan")["reason"]), (2, self.DEFECT))


class UnreadableTest(AnswersCase):
    def test_state_that_cannot_be_read(self):
        rows = [("the driver state", {DRIVER: "{"}, "driver.json: not valid JSON"),
                ("the findings log", {f"{LOG_REL}/x": "a folder in its place"}, LOG_REL)]
        for name, broken, reason in rows:
            with self.subTest(name):
                self.reset("execution")
                asks = self.asks("a", stage="execution")
                self.install({"write": {**asks["write"], **broken}})
                self.assertEqual(self.start("execution").returncode, 1)
                state = self.state("execution")
                self.assertEqual((state["status"], state["answers"]), ("failed", []))
                self.assertIn(reason, state["reason"])
                self.assertEqual(len(self.calls()), 1)


if __name__ == "__main__":
    unittest.main()
