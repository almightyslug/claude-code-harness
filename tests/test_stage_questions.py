"""Tests for the questions of a stage and the permission of the owner for a file."""
from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from tests.helpers import HOOKS, TOOLS
from tests.test_report_security import security

sys.path.insert(0, str(HOOKS))
sys.path.insert(0, str(TOOLS))
from _assessment import FIX, assessment_line  # noqa: E402
from _findings_log import log_entry, log_path  # noqa: E402
from _stage_questions import (  # noqa: E402
    KEEP_CLOSED, OPEN_AND_GO_ON, OPEN_FOR_FIX, OPEN_FOR_TASK, STOP_WORK, Asked, Scene, Stopped, answer_record,
    check_questions, decide, file_permission, put_answer,
)

RULES = "CLAUDE.md"
OPEN_RULES = OPEN_FOR_TASK.format(path=RULES)


def answer(matter: str = f"file:{RULES}", task: int | None = 2, label: str | None = OPEN_RULES, text: str | None = None,
           by: str = "owner") -> dict:
    """Return the record of an answer in the state of a stage."""
    return {"matter": matter, "task": task, "question": "Q?", "option": None if label is None else 0, "label": label,
            "text": text, "by": by, "call": 1}


def question(matter: str = "date-format", labels: tuple[str, ...] = ("A", "B"), recommended: object = 0,
             **fields: object) -> dict:
    """Return a question of the questions file."""
    return {"id": matter, "question": "Q?", "why": "w", "cost": "c", "recommended": recommended,
            "options": [{"label": label, "description": "d"} for label in labels], **fields}


def file_labels(path: str = RULES, first: str = OPEN_FOR_TASK) -> tuple[str, str, str]:
    return first.format(path=path), KEEP_CLOSED, STOP_WORK


def finding_entry(number: int = 1, level: str | None = "high", status: str = "open after cap", by_hand: str = "",
                  **extra: str) -> str:
    """Return the log entry of a finding; level None gives an entry with no assessment."""
    item = security()
    lines = {"Assessment": assessment_line(item, level)} if level else {}
    return log_entry(number, item, "Task 1", status, extra={**lines, **extra}) + by_hand


STOPPED = Stopped(2, "task-2-stopped", None, False)
STOPPED_RULES = Stopped(2, f"file:{RULES}", RULES, False)


class StageQuestionsTest(unittest.TestCase):
    def test_file_permission(self):
        go_on = OPEN_AND_GO_ON.format(path="src/x.py")
        rows = [
            ("the option of the owner", answer(), RULES, OPEN_RULES),
            ("the stage", answer(by="stage"), RULES, None),
            ("another task", answer(task=1), RULES, None),
            ("a text and no option", answer(label=None, text="yes, open it"), RULES, None),
            ("another file", answer(), ".github/x.yml", None),
            ("a stopped task", answer("task-2-stopped", label=go_on), "src/x.py", go_on),
        ]
        for name, record, path, expected in rows:
            with self.subTest(name):
                self.assertEqual(file_permission({"answers": [record]}, path, 2), expected)


class RepositoryCase(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        (self.root / "src").mkdir()

    def scene(self, stage: str = "execution", log: str = "", answers: tuple[dict, ...] = (),
              stopped: Stopped | None = None) -> Scene:
        """Return the scene of the second call of a stage."""
        return Scene(stage, self.root, f"# Findings log: x\n\n{log}" if log else "", list(answers), 2, stopped)


class CheckQuestionsTest(RepositoryCase):
    def test_defects(self):
        no_why = question()
        del no_why["why"]
        labels = f"question 'file:{RULES}' needs the labels: " + " | ".join(file_labels())
        rows = [
            ("no why", no_why, None, "questions[0] needs id, question, why, cost, options and recommended"),
            ("recommended out of range", question(recommended=2), None,
             "questions[0] has a recommended that is no option index"),
            ("q1", question("q1"), None, "question 'q1': the id names no matter"),
            ("other labels", question(f"file:{RULES}"), None, f"{labels}, in this order"),
            ("a dangerous finding that keeps the file closed", question("q1", file_labels()),
             STOPPED_RULES._replace(dangerous=True),
             f"question 'q1' needs the labels: {OPEN_RULES} | {STOP_WORK}, in this order"),
            ("an accepted stop", question(labels=("A", " Accept the stop: x"), recommended=1), None,
             "question 'date-format' recommends to accept the stop, which only the owner can choose"),
        ]
        for name, asked, stopped, defect in rows:
            with self.subTest(name):
                data = {"stage": "execution", "questions": [asked]}
                self.assertEqual(check_questions(data, self.scene(stopped=stopped)), defect)


class DecideTest(RepositoryCase):
    BY_STAGE = 'this question came up before. The stage chose "{}" without you, and that did not settle it.'
    BY_OWNER = 'this question came up before. You answered "{}", and that did not settle it.'
    PROTECTED = f"the work cannot be finished without the protected file {RULES}."
    CHANGES_SPEC = "the fix of a dangerous security finding changes the spec that you approved."
    NO_FIX = "the stage has no fix for a dangerous security finding."

    def test_who_answers(self):
        first = answer("date-format", None, "A", by="stage")
        rules = question(f"file:{RULES}", file_labels())
        fix_rules = question(f"file:{RULES}", file_labels(first=OPEN_FOR_FIX))
        earlier, follows = "- Earlier stage answer: Fix it now\n", "- Follows: F2\n"
        followed = finding_entry(2, by_hand="- Earlier stage answer: Close the class\n")
        changes_spec = finding_entry(status="security question", **{"Asked by": "final review"})

        def f1(label: str = FIX) -> dict:
            return question("F1", (label, "Another way"))

        rows = [
            ("no record", question(), {}, None),
            ("answered by the stage", question(), {"answers": (first,)}, self.BY_STAGE.format("A")),
            ("answered by the owner in words", question(),
             {"answers": (answer("date-format", None, None, 'use\n"B"'),)}, self.BY_OWNER.format('use "B"')),
            ("the stop of another task", question("q1"),
             {"answers": (answer("task-1-stopped", 1, "A"),), "stopped": STOPPED}, None),
            ("a stop with a protected file", rules, {"stopped": STOPPED_RULES}, self.PROTECTED),
            ("a protected file in the final review", fix_rules, {"stage": "final-review"}, self.PROTECTED),
            ("another file in the final review", question("file:src/a.py"), {"stage": "final-review"}, None),
            ("a fix that changes the spec", f1(), {"log": changes_spec}, self.CHANGES_SPEC),
            ("fix it now", f1(), {"log": finding_entry()}, None),
            ("accept the gap", f1("Accept the gap"), {"log": finding_entry()}, self.NO_FIX),
            ("the level medium", f1("Accept the gap"), {"log": finding_entry(1, "medium")}, None),
            ("an earlier stage answer", f1(), {"log": finding_entry(by_hand=earlier)}, self.BY_STAGE.format(FIX)),
            ("follows an answer of the stage", f1(), {"log": finding_entry(by_hand=follows) + "\n" + followed},
             self.BY_STAGE.format("Close the class")),
        ]
        for name, asked, scene, reason in rows:
            with self.subTest(name):
                self.assertEqual([item.reason for item in decide([asked], self.scene(**scene))], [reason])


class PutAnswerTest(RepositoryCase):
    def setUp(self) -> None:
        super().setUp()
        self.log = log_path(self.root, "docs/x.md")

    def put(self, option: int = 0, stage: str = "plan", task: int | None = None, matter: str = "date-format") -> None:
        asked = Asked(question(matter, ("A", "B", "C")), task, None)
        put_answer(self.log, stage, asked, answer_record(asked, "stage", 3, option, None))

    def test_an_answer_of_the_stage(self):
        self.put(1)
        self.assertEqual(self.log.read_text(), (
            "# Findings log: x\n\n## F1. Question of the stage: Q?\n\n- Question: Q?\n- Choice: B\n"
            "- Other options: A | C\n- Why: w\n"
            "- Cost if wrong: c\n- Matter: date-format\n- Source: plan stage\n- Status: decided by the stage\n"))

    def test_what_gets_an_entry_of_its_own(self):
        rules = f"file:{RULES}"
        for stage, task, matter in (("plan", None, "date-format"), ("execution", None, "date-format"),
                                    ("execution", 1, rules), ("execution", 2, rules)):
            self.put(stage=stage, task=task, matter=matter)
        text = self.log.read_text()
        self.assertEqual(text.count("## F"), 4)
        self.assertIn(f"- Matter: {rules}\n- Task: 1\n- Source: execution stage\n", text)
        self.assertIn(f"- Matter: {rules}\n- Task: 2\n", text)
        self.put(1, stage="execution", task=2, matter=rules)
        self.assertEqual(self.log.read_text().count("## F"), 4)


if __name__ == "__main__":
    unittest.main()
