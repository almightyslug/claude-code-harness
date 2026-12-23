"""Tests for the questions of a stage and the permission of the owner for a file."""
from __future__ import annotations

import sys
import unittest

from tests.helpers import HOOKS, TOOLS

sys.path.insert(0, str(HOOKS))
sys.path.insert(0, str(TOOLS))
from _stage_questions import (  # noqa: E402
    KEEP_CLOSED, OPEN_AND_GO_ON, OPEN_FOR_FIX, OPEN_FOR_TASK, STOP_WORK, file_permission, find_answer,
)

RULES = "CLAUDE.md"
OPEN_RULES = OPEN_FOR_TASK.format(path=RULES)
CONDITION = 'only the line "x"'


def answer(matter: str = f"file:{RULES}", task: int | None = 2, label: str | None = OPEN_RULES, text: str | None = None,
           by: str = "owner") -> dict:
    """Return the record of an answer in the state of a stage."""
    return {"matter": matter, "task": task, "question": "Q?", "option": None if label is None else 0, "label": label,
            "text": text, "by": by, "call": 1}


class StageQuestionsTest(unittest.TestCase):
    def test_file_permission(self):
        go_on = OPEN_AND_GO_ON.format(path="src/x.py")
        spaced = "a  b/CLAUDE.md"
        rows = [
            ("no answers in the state", None, RULES, None),
            ("no record", [], RULES, None),
            ("the option of the owner", [answer()], RULES, OPEN_RULES),
            ("the option with the words of the owner", [answer(text=CONDITION)], RULES, CONDITION),
            ("another spelling of the path", [answer()], f"./{RULES}", OPEN_RULES),
            ("a path that white space would change",
             [answer(f"file:{spaced}", label='Open "a  b/CLAUDE.md" for this task')], spaced,
             'Open "a  b/CLAUDE.md" for this task'),
            ("the stage", [answer(by="stage")], RULES, None),
            ("another task", [answer(task=1)], RULES, None),
            ("no task", [answer(task=None)], RULES, None),
            ("a text and no option", [answer(label=None, text="yes, open it")], RULES, None),
            ("the file stays closed", [answer(label=KEEP_CLOSED)], RULES, None),
            ("the work stops", [answer(label=STOP_WORK)], RULES, None),
            ("the option of the final review", [answer(label=OPEN_FOR_FIX.format(path=RULES))], RULES, None),
            ("another file", [answer()], ".github/x.yml", None),
            ("the label of another file", [answer(label=OPEN_FOR_TASK.format(path="a/CLAUDE.md"))], RULES, None),
            ("a stopped task", [answer("task-2-stopped", label=go_on)], "src/x.py", go_on),
            ("a stopped task and another file", [answer("task-2-stopped", label=go_on)], "src/y.py", None),
            ("the stop of another task", [answer("task-1-stopped", 1, go_on)], "src/x.py", None),
            ("another matter", [answer("date-format")], RULES, None),
        ]
        for name, answers, path, expected in rows:
            with self.subTest(name):
                state = {} if answers is None else {"answers": answers}
                self.assertEqual(file_permission(state, path, 2), expected)

    def test_find_answer_compares_the_matter_and_the_task(self):
        first, second, untasked = answer(task=1), answer(task=2), answer("date-format", None)
        answers = [first, second, untasked]
        self.assertIs(find_answer(answers, f"file:{RULES}", 2), second)
        self.assertIs(find_answer(answers, "date-format", None), untasked)
        self.assertIsNone(find_answer(answers, f"file:{RULES}", None))


if __name__ == "__main__":
    unittest.main()
