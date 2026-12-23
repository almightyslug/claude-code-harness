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

class InterruptionTest(AnswersCase):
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

class UnreadableTest(AnswersCase):
if __name__ == "__main__":
    unittest.main()
