"""Tests for the questions of a stage that stage.py answers, and for those that it leaves to the owner."""
from __future__ import annotations

import contextlib
import io
import json
import os
import unittest
from unittest import mock

from tests.stage_helpers import PLAN_REL, SPEC_REL, load_stage_module, stage_env
from tests.test_stage_questions import question
from tests.test_stage_resume import CONTINUE_PROMPT, ResumeCase
from tests.test_stage_retry import LIMIT_RETRY
from tests.test_stage_start import CYCLE, STAGE_DIR, earlier_answer, result_file, writes

DRIVER = f"{STAGE_DIR}/driver.json"
LOG_REL = f"docs/superpowers/findings/{CYCLE}.md"


class Killed(BaseException):
    """The end of the runner in the middle of its work."""


class AnswersCase(ResumeCase):
    def setUp(self) -> None:
        super().setUp()
        self.log = self.repo / LOG_REL

    def asks(self, *matters: str) -> dict:
        """Return the step of a call of the plan stage that asks one question about each matter."""
        questions = [question(matter, question=f"Which {matter}?") for matter in matters]
        return {"write": writes("plan", "questions", {"stage": "plan", "questions": questions})}

    def ends(self, stage: str = "plan") -> dict:
        """Return the step of a call that writes a result."""
        if stage != "final-review":
            return {"write": writes(stage, "result", result_file(stage))}
        message = f"{STAGE_DIR}/final-review-message.md"
        return {"write": {**writes(stage, "result", result_file(stage, artifacts=[message])), message: "Done.\n"}}

    def prompts(self) -> list[str]:
        return [call["argv"][-1] for call in self.calls()]

    def given(self, prompt: str) -> list[tuple[str, str]]:
        """Return the matter and who answered, for each answer in the last line of a prompt."""
        return [(item["matter"], item["by"]) for item in json.loads(prompt.splitlines()[-1])]

    def entries(self) -> int:
        return self.log.read_text().count("## F") if self.log.exists() else 0

    def asked_matters(self) -> list[str]:
        """Return the matters of the questions file, which waits for the owner."""
        self.assertEqual(self.state("plan")["status"], "questions")
        return [item["id"] for item in json.loads((self.folder / "plan-questions.json").read_text())["questions"]]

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


class StageAnswersTest(AnswersCase):
    def test_the_stage_answers_and_goes_on(self):
        asked = [["a", "b"], ["c"]]
        self.install(*[self.asks(*matters) for matters in asked], self.ends())
        done = self.start("plan")
        self.assertEqual(done.returncode, 0, done.stderr)
        state = self.state("plan")
        self.assertEqual(state["status"], "done")
        self.assertEqual(self.entries(), 3)
        self.assertEqual([(record["matter"], record["call"]) for record in state["answers"]], [("a", 1), ("b", 1), ("c", 2)])
        for call, matters in zip(self.calls()[1:], asked, strict=True):
            self.assertEqual(call["argv"][1:3], ["--resume", state["session_id"]])
            self.assertEqual(json.loads(call["argv"][-1].splitlines()[-1]), [
                {"matter": matter, "question": f"Which {matter}?", "label": "A", "by": "stage"} for matter in matters])

    def test_a_retry_after_an_answer_holds_the_answer(self):
        self.install(self.asks("a"), {"stdout": "You've hit your limit", "exit": 1}, self.ends())
        stage = load_stage_module()
        with self.inside(), mock.patch.object(stage, "LIMIT_UNREADABLE_WAIT", 0):
            self.assertEqual(stage.main(["start", "plan", "--spec", SPEC_REL]), 0)
        _, answers, retry = self.prompts()
        self.assertEqual(retry, f"{LIMIT_RETRY}\n{answers}")


class OwnerQuestionsTest(AnswersCase):
    def test_a_repeated_matter_goes_to_the_owner(self):
        self.install(self.asks("date-format"), self.asks("other-matter"), self.asks("date-format"),
                     self.asks("date-format"))
        asked = self.start("plan")
        self.assertEqual(asked.returncode, 0, asked.stderr)
        self.assertEqual(self.asked_matters(), ["date-format"])
        self.assertIn('date-format: this question came up before. The stage chose "A" ', asked.stdout)
        self.give({"date-format": {"text": "use B"}})
        again = self.resume()
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(self.asked_matters(), ["date-format"])
        self.assertIn('date-format: this question came up before. You answered "use B"', again.stdout)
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
        self.assertEqual(self.given(prompt), [("a", "stage"), ("b", "stage"), ("date-format", "owner")])
        self.assertEqual(json.loads(prompt.splitlines()[-1])[2]["label"], "B")


class FirstPromptTest(AnswersCase):
    def test_the_first_prompt_holds_the_earlier_answers(self):
        (self.repo / PLAN_REL).write_text(
            f"# Plan\n\n**Spec:** `{SPEC_REL}`\n\n### Task 1: One\n\nWork.\n\n### Task 2: Two\n\nWork.\n")
        self.install(self.asks("date-format"), self.ends())
        self.assertEqual(self.start("plan").returncode, 0)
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
                self.assertIn(answers, prompt)


class InterruptionTest(AnswersCase):
    def test_a_stop_during_the_next_call_keeps_the_answer_of_the_owner(self):
        self.put_state("plan", status="failed", answers=[earlier_answer()])
        self.install(self.asks("date-format"), self.ends())
        self.start("plan")
        self.give({"date-format": {"text": "use B"}})
        stage = load_stage_module()
        with self.inside(), mock.patch.object(stage, "run_claude", side_effect=Killed), self.assertRaises(Killed):
            stage.main(["resume", "plan", "--spec", SPEC_REL])
        self.assertEqual(self.state("plan")["status"], "running")
        done = self.start("plan")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.given(self.prompts()[1]), [("date-format", "owner")])
        self.assertTrue(self.prompts()[1].startswith(CONTINUE_PROMPT))
        self.assertEqual(self.entries(), 1)


if __name__ == "__main__":
    unittest.main()
