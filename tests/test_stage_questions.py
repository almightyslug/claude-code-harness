"""Tests for the questions of a stage and the permission of the owner for a file."""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from tests.helpers import HOOKS, TOOLS
from tests.test_report_security import security

sys.path.insert(0, str(HOOKS))
sys.path.insert(0, str(TOOLS))
from _assessment import ACCEPT, CLOSE_CLASS, FIX, RECORD, REJECT, assessment_line  # noqa: E402
from _findings_log import decision_counts, log_entry, log_path  # noqa: E402
from _stage_questions import (  # noqa: E402
    KEEP_CLOSED, MAX_OPTIONS, MAX_QUESTIONS, OPEN_AND_GO_ON, OPEN_FOR_FIX, OPEN_FOR_TASK, STOP_WORK, Asked, Scene,
    Stopped, answer_record, check_answers, check_questions, decide, earlier_answers, file_permission, find_answer,
    put_answer,
)

RULES = "CLAUDE.md"
OPEN_RULES = OPEN_FOR_TASK.format(path=RULES)
CONDITION = 'only the line "x"'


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
    def check(self, *questions: object, stage: str = "execution", **scene: object) -> str | None:
        return check_questions({"stage": stage, "questions": list(questions)}, self.scene(stage, **scene))

    def test_valid_files(self):
        rules = question(f"file:{RULES}", file_labels())
        spaced = "a  b/CLAUDE.md"
        rows = [
            ("a name, an entry and a file", [question(), question("F3"), rules], {"log": finding_entry(3)}),
            ("the most questions and options",
             [question(f"matter-{n}", tuple("ABCD"[:MAX_OPTIONS])) for n in range(MAX_QUESTIONS)], {}),
            ("a file that is not protected", [question("file:src/a.py")], {}),
            ("a path that white space would change",
             [question(f"file:{spaced}", file_labels(json.dumps(spaced)))], {}),
            ("the final review", [question(f"file:{RULES}", file_labels(first=OPEN_FOR_FIX))],
             {"stage": "final-review"}),
            ("the final review and a dangerous finding",
             [question(f"file:{RULES}", (OPEN_FOR_FIX.format(path=RULES), STOP_WORK))], {"stage": "final-review"}),
            ("a stopped task", [question("task-2-stopped")], {"stopped": STOPPED}),
            ("a stopped task and an id with no matter", [question("q1")], {"stopped": STOPPED}),
            ("a stopped task with a protected file", [question("q1", file_labels())], {"stopped": STOPPED_RULES}),
            ("a stopped task with a dangerous finding", [question("q1", (OPEN_RULES, STOP_WORK))],
             {"stopped": STOPPED_RULES._replace(dangerous=True)}),
        ]
        for name, questions, scene in rows:
            with self.subTest(name):
                self.assertIsNone(self.check(*questions, **scene))

    def test_defects(self):
        no_why = question()
        del no_why["why"]
        fields = "questions[0] needs id, question, why, cost, options and recommended"
        labels = f"question 'file:{RULES}' needs the labels: "
        three = " | ".join(file_labels())
        rows = [
            ("no why", [no_why], {}, fields),
            ("an unknown key", [question(note="x")], {}, fields),
            ("no object", [5], {}, fields),
            ("an empty cost", [question(), question("other", cost=" ")], {}, "questions[1] has no text in cost"),
            ("an id that is no text", [question(id=["x"])], {}, "questions[0] has no text in id"),
            ("one option", [question(labels=("A",))], {}, "questions[0] needs 2 to 4 options"),
            ("options that are no list", [question(options={"a": 1, "b": 2})], {}, "questions[0] needs 2 to 4 options"),
            ("five options", [question(labels=tuple("ABCDE"))], {}, "questions[0] needs 2 to 4 options"),
            ("an option with no description", [question(options=[{"label": "A"}, {"label": "B"}])], {},
             "questions[0] needs a label and a description in each option"),
            ("an option that is no object", [question(options=[1, 2])], {},
             "questions[0] needs a label and a description in each option"),
            ("recommended out of range", [question(recommended=2)], {},
             "questions[0] has a recommended that is no option index"),
            ("recommended is no index", [question(recommended=True)], {},
             "questions[0] has a recommended that is no option index"),
            ("q1", [question("q1")], {}, "question 'q1': the id names no matter"),
            ("Q12", [question("Q12")], {}, "question 'Q12': the id names no matter"),
            ("no entry", [question("F9")], {"log": finding_entry(3)},
             "question 'F9': the findings log has no entry F9"),
            ("no log", [question("F9")], {}, "question 'F9': the findings log has no entry F9"),
            ("an empty path", [question("file:")], {}, "question 'file:': the path is empty"),
            ("a folder", [question("file:src")], {}, "question 'file:src': the path is a folder: name the files"),
            ("outside", [question("file:../x")], {}, "question 'file:../x': the path is outside the repository"),
            ("the same file twice", [question(f"file:{RULES}", file_labels()), question(f"file:./{RULES}")], {},
             f"question 'file:./{RULES}' is repeated"),
            ("the same name twice", [question(), question("date-format ")], {}, "question 'date-format ' is repeated"),
            ("two questions and a stopped task", [question(), question("other")], {"stopped": STOPPED},
             "the file has one question while the task is stopped"),
            ("other labels", [question(f"file:{RULES}")], {}, labels + f"{three}, in this order"),
            ("another order", [question(f"file:{RULES}", file_labels()[::-1])], {}, labels + f"{three}, in this order"),
            ("the labels of the execution stage in the final review", [question(f"file:{RULES}", file_labels())],
             {"stage": "final-review"}, labels + " | ".join(file_labels(first=OPEN_FOR_FIX)) + ", in this order"),
            ("no way to keep the file closed", [question(f"file:{RULES}", (OPEN_RULES, STOP_WORK))], {},
             labels + f"{three}, in this order"),
            ("a dangerous finding that keeps the file closed", [question("q1", file_labels())],
             {"stopped": STOPPED_RULES._replace(dangerous=True)},
             f"question 'q1' needs the labels: {OPEN_RULES} | {STOP_WORK}, in this order"),
            ("an accepted stop", [question(labels=("A", " Accept the stop: x"), recommended=1)], {},
             "question 'date-format' recommends to accept the stop, which only the owner can choose"),
        ]
        for name, questions, scene, defect in rows:
            with self.subTest(name):
                self.assertEqual(self.check(*questions, **scene), defect)

    def test_defects_of_the_file(self):
        many = [question(f"matter-{number}") for number in range(MAX_QUESTIONS + 1)]
        rows = [
            ([], "the questions file must be an object with stage and questions"),
            ({"stage": "plan", "questions": [question()]}, "stage must be 'execution'"),
            ({"stage": "execution", "questions": []}, "questions must be a list of 1 to 4"),
            ({"stage": "execution", "questions": {"a": 1}}, "questions must be a list of 1 to 4"),
            ({"stage": "execution", "questions": many}, "questions must be a list of 1 to 4"),
        ]
        for data, defect in rows:
            with self.subTest(defect, data=data):
                self.assertEqual(check_questions(data, self.scene()), defect)

    def test_check_answers(self):
        questions = {"stage": "plan", "questions": [question()]}
        valid = [{"option": 0}, {"text": "x"}, {"option": 0, "text": "x"}]
        broken = [{}, {"text": " "}, {"option": 0, "text": ""}, {"option": 2}, {"option": -1}, {"option": True},
                  {"option": None}, {"option": 0, "note": "x"}, ["option"], 5]
        for given in valid:
            with self.subTest(given):
                self.assertIsNone(check_answers({"answers": {"date-format": given}}, questions))
        for given in broken:
            with self.subTest(given):
                self.assertIn("date-format", check_answers({"answers": {"date-format": given}}, questions) or "")
        for data in ({"answers": {}}, {"answers": {"date-format": {"option": 0}, "x": {"option": 0}}}):
            with self.subTest(data):
                self.assertEqual(check_answers(data, questions), "answers must cover exactly the questions date-format")
        for data in ([], {"answers": []}, {}):
            with self.subTest(data):
                self.assertEqual(check_answers(data, questions), "the answers file must be an object with answers")
        two = {"stage": "plan", "questions": [question("first", ("A", "B", "C")), question("second")]}
        for option, defect in ((1, None), (2, "option of second is not an option index")):
            with self.subTest("two questions", option=option):
                data = {"answers": {"first": {"option": 2}, "second": {"option": option}}}
                self.assertEqual(check_answers(data, two), defect)


class DecideTest(RepositoryCase):
    BY_STAGE = 'this question came up before. The stage chose "{}" without you, and that did not settle it.'
    BY_OWNER = 'this question came up before. You answered "{}", and that did not settle it.'
    PROTECTED = f"the work cannot be finished without the protected file {RULES}."
    CHANGES_SPEC = "the fix of a dangerous security finding changes the spec that you approved."
    NO_FIX = "the stage has no fix for a dangerous security finding."

    def test_who_answers(self):
        first = answer("date-format", None, "A", by="stage")
        other = answer("other", None, "X", by="stage")
        stop = answer("task-2-stopped", 2, "A", by="stage")
        rules = question(f"file:{RULES}", file_labels())
        fix_rules = question(f"file:{RULES}", file_labels(first=OPEN_FOR_FIX))
        offers_source = Stopped(2, "task-2-stopped", "src/a.py", False)
        final, main = {"Asked by": "final review"}, {"Asked by": "main session"}
        asks = "security question"
        earlier, follows = "- Earlier stage answer: Fix it now\n", "- Follows: F2\n"
        followed = finding_entry(2, by_hand="- Earlier stage answer: Close the class\n")
        by_owner = finding_entry(2, by_hand="- Earlier stage answer: Fix it now\n- Owner answer: Leave it\n")

        def f1(label: str = FIX) -> dict:
            return question("F1", (label, "Another way"))

        rows = [
            ("no record", question(), {}, None),
            ("answered by the stage", question(), {"answers": (first,)}, self.BY_STAGE.format("A")),
            ("answered by the owner", question(), {"answers": ({**first, "by": "owner"},)}, self.BY_OWNER.format("A")),
            ("answered by the owner in words", question(),
             {"answers": (answer("date-format", None, None, 'use\n"B"'),)}, self.BY_OWNER.format('use "B"')),
            ("a label with a line break", question(), {"answers": ({**first, "label": "A\nB"},)},
             self.BY_STAGE.format("A B")),
            ("another matter between the two", question(), {"answers": (first, {**other, "call": 1})},
             self.BY_STAGE.format("A")),
            ("the same call", question(), {"answers": ({**first, "call": 2},)}, None),
            ("another matter", question(), {"answers": (other,)}, None),
            ("the stop of another task", question("q1"),
             {"answers": (answer("task-1-stopped", 1, "A"),), "stopped": STOPPED}, None),
            ("the same stop", question("q1"), {"answers": (stop,), "stopped": STOPPED}, self.BY_STAGE.format("A")),
            ("a stop with a file that is not protected", question("q1"), {"stopped": offers_source}, None),
            ("a stop with a protected file", rules, {"stopped": STOPPED_RULES}, self.PROTECTED),
            ("the file of another task", rules, {"answers": (answer(task=1),), "stopped": STOPPED_RULES},
             self.PROTECTED),
            ("the file of the same task", rules, {"answers": (answer(),), "stopped": STOPPED_RULES},
             self.BY_OWNER.format(OPEN_RULES)),
            ("a protected file in the final review", fix_rules, {"stage": "final-review"}, self.PROTECTED),
            ("another spelling of a protected file", {**fix_rules, "id": f"file:src/../{RULES}"},
             {"stage": "final-review"}, self.PROTECTED),
            ("another file in the final review", question("file:src/a.py"), {"stage": "final-review"}, None),
            ("a fix that changes the spec", f1(), {"log": finding_entry(status=asks, **final)}, self.CHANGES_SPEC),
            ("a rejected fix that changes the spec", f1(REJECT), {"log": finding_entry(status=asks, **final)},
             self.CHANGES_SPEC),
            ("a question of the main session", f1(RECORD), {"log": finding_entry(1, "medium", asks, **main)}, None),
            ("fix it now", f1(), {"log": finding_entry()}, None),
            ("close the class", f1(CLOSE_CLASS), {"log": finding_entry()}, None),
            ("accept the gap", f1("Accept the gap"), {"log": finding_entry()}, self.NO_FIX),
            ("record it", f1(RECORD), {"log": finding_entry()}, self.NO_FIX),
            ("reject it", f1(REJECT), {"log": finding_entry()}, self.NO_FIX),
            ("accept a limit", f1(ACCEPT), {"log": finding_entry(1, "critical")}, self.NO_FIX),
            ("the level medium", f1("Accept the gap"), {"log": finding_entry(1, "medium")}, None),
            ("no assessment", f1("Accept the gap"), {"log": finding_entry(1, None)}, None),
            ("another entry is dangerous", f1("Accept the gap"),
             {"log": finding_entry(1, "medium") + "\n" + finding_entry(11)}, None),
            ("an earlier stage answer", f1(), {"log": finding_entry(by_hand=earlier)}, self.BY_STAGE.format(FIX)),
            ("an earlier stage answer and an owner answer", f1(),
             {"log": finding_entry(by_hand=earlier + "- Owner answer: Leave it\n")}, self.BY_OWNER.format("Leave it")),
            ("follows an answer of the stage", f1(), {"log": finding_entry(by_hand=follows) + "\n" + followed},
             self.BY_STAGE.format(CLOSE_CLASS)),
            ("follows an answer of the owner", f1(), {"log": finding_entry(by_hand=follows) + "\n" + by_owner},
             self.BY_OWNER.format("Leave it")),
            ("follows an entry that a person deleted", f1(), {"log": finding_entry(by_hand=follows)},
             self.BY_STAGE.format("")),
        ]
        for name, asked, scene, reason in rows:
            with self.subTest(name):
                self.assertEqual([item.reason for item in decide([asked], self.scene(**scene))], [reason])

    def test_the_question_gets_its_matter_as_id(self):
        rows = [
            (question(f"file:./{RULES}", file_labels()), {}, f"file:{RULES}", None),
            (question("date-format\n"), {}, "date-format", None),
            (question("q1"), {"stopped": STOPPED}, "task-2-stopped", 2),
            (question("q1", file_labels()), {"stopped": STOPPED_RULES}, f"file:{RULES}", 2),
        ]
        for asked, scene, matter, task in rows:
            with self.subTest(asked["id"], matter=matter):
                found = decide([asked], self.scene(**scene))[0]
                self.assertEqual((found.question, found.task), ({**asked, "id": matter}, task))

    def test_each_question_gets_its_own_decision(self):
        answers = (answer("date-format", None, "A", by="stage"),)
        found = decide([question("other"), question()], self.scene(answers=answers))
        self.assertEqual([item.reason for item in found], [None, self.BY_STAGE.format("A")])


class PutAnswerTest(RepositoryCase):
    HEAD = "# Findings log: x\n\n"

    def setUp(self) -> None:
        super().setUp()
        self.log = log_path(self.root, "docs/x.md")

    def put(self, option: int | None = 0, text: str | None = None, by: str = "stage", stage: str = "plan",
            task: int | None = None, **fields: object) -> dict:
        asked = Asked(question(**{"labels": ("A", "B", "C"), **fields}), task, None)
        record = answer_record(asked, by, 3, option, text)
        put_answer(self.log, stage, asked, record)
        return record

    def test_answer_record(self):
        expected = {"matter": "date-format", "task": 2, "question": "Q?", "option": 1, "label": "B", "text": "x",
                    "by": "owner", "call": 3}
        self.assertEqual(self.put(1, "x", "owner", task=2), expected)
        self.assertEqual(self.put(None, "x", "owner", task=2), {**expected, "option": None, "label": None})

    def test_an_answer_of_the_stage(self):
        for stage, source in (("plan", "plan stage"), ("execution", "execution stage"),
                              ("final-review", "final review stage")):
            with self.subTest(stage):
                self.log.unlink(missing_ok=True)
                self.put(1, stage=stage)
                self.assertEqual(self.log.read_text(), self.HEAD + (
                    "## F1. Question of the stage: Q?\n\n- Question: Q?\n- Choice: B\n"
                    "- Other options: A | C\n- Why: w\n"
                    f"- Cost if wrong: c\n- Matter: date-format\n- Source: {source}\n- Status: decided by the stage\n"))

    def test_an_answer_of_the_owner(self):
        rows = [
            (0, None, "A", "B | C", "A"),
            (0, "only\nx", "A", "B | C", "only x"),
            (None, 'say "x"\n- Status: fixed', 'say "x" - Status: fixed', "A | B | C", 'say "x" - Status: fixed'),
        ]
        for option, text, choice, others, words in rows:
            with self.subTest(text, option=option):
                self.log.unlink(missing_ok=True)
                self.put(option, text, "owner")
                self.assertEqual(self.log.read_text(), self.HEAD + (
                    f"## F1. Question of the stage: Q?\n\n- Question: Q?\n- Choice: {choice}\n"
                    f"- Other options: {others}\n"
                    f"- Why: the owner chose it\n- Owner answer: {words}\n- Matter: date-format\n- Source: plan stage\n"
                    "- Status: decided by the owner\n"))

    def test_the_last_answer_replaces_the_entry_of_its_matter(self):
        self.put()
        self.put(matter="other")
        self.log.write_text(self.log.read_text().replace("- Choice: A\n", "- Choice: A\n- My note.\n", 1))
        self.put(1, by="owner", question="Q again?")
        text = self.log.read_text()
        self.assertEqual(text.count("## F"), 2)
        self.assertIn("## F1. Question of the stage: Q again?\n", text)
        self.assertIn("- Status: decided by the owner\n- My note.\n\n## F2. ", text)
        self.put(1, by="owner", question="Q again?")
        self.assertEqual(self.log.read_text(), text)

    def test_what_gets_an_entry_of_its_own(self):
        rules = f"file:{RULES}"
        for stage, task, matter in (("plan", None, "date-format"), ("execution", None, "date-format"),
                                    ("execution", 1, rules), ("execution", 2, rules), ("execution", None, rules),
                                    ("execution", 2, "task-2-stopped"), ("execution", 2, "file:a  b/CLAUDE.md")):
            self.put(stage=stage, task=task, matter=matter)
        text = self.log.read_text()
        self.assertEqual(text.count("## F"), 7)
        self.assertIn(f"- Matter: {rules}\n- Task: 1\n- Source: execution stage\n", text)
        self.assertIn(f"- Matter: {rules}\n- Task: 2\n", text)
        self.assertIn("- Matter: task-2-stopped\n- Source:", text)
        self.assertIn('- Matter: file:"a  b/CLAUDE.md"\n- Task: 2\n', text)
        self.put(1, stage="execution", task=2, matter="file:a  b/CLAUDE.md")
        self.assertEqual(self.log.read_text().count("## F"), 7)

    def test_decision_counts(self):
        self.put()
        self.assertEqual(decision_counts(self.log.read_text()), (0, 1))
        self.put(by="owner")
        self.assertEqual(decision_counts(self.log.read_text()), (0, 0))

    def test_earlier_answers(self):
        self.assertEqual(earlier_answers(""), "")
        self.assertEqual(earlier_answers(self.HEAD + finding_entry()), "")
        self.put(matter="b")
        self.log.write_text(self.log.read_text() + "\n" + finding_entry(2))
        self.put(None, "caf\u00e9", "owner", matter="a")
        found = earlier_answers(self.log.read_text())
        self.assertIn("caf\u00e9", found)
        self.assertEqual(json.loads(found), [
            {"matter": "b", "question": "Q?", "choice": "A", "by": "stage"},
            {"matter": "a", "question": "Q?", "choice": "caf\u00e9", "by": "owner"}])


if __name__ == "__main__":
    unittest.main()
