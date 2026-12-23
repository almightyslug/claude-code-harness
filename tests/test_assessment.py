"""_assessment.py: the level of a security finding and the table that decides its place."""
from __future__ import annotations

import json
import sys
import unittest

from tests.helpers import TOOLS

sys.path.insert(0, str(TOOLS))
from _assessment import assessment_line, level, options, place  # noqa: E402
from _debt_list import find_recorded  # noqa: E402
from _findings_log import assessed_entries, log_entry  # noqa: E402

CONTROL = {"what": "a check", "proof": "src/a.py:1"}
QUOTE = "The export runs without a sign-in."
CONTRADICTS = f'the fix contradicts this text that you approved: "{QUOTE}"'
OUTSIDE = "the defect is older than this work and outside its task"
TWO_ROUNDS = "two fix rounds did not close it"


def assessed(result: str = "path", **over: object) -> dict:
    """Return a security finding; a key of the finding goes to the finding, each other key to its assessment."""
    item = {"title": "Title", "where": "src/a.py:3", "what": "what", "why": "why", "severity": "critical",
            "class": "code-execution", "in_task": True, "state": "open", "fix_cost": "small"}
    assessment = {"result": result, "component": "runner", "changes_approved": False, "approved_text": QUOTE,
                  "allowed_by": "runs-code"}
    for key, value in over.items():
        (item if key in item else assessment)[key] = value
    return {**item, "assessment": assessment}


class AssessmentTest(unittest.TestCase):
    def test_level(self):
        # damage, ease, number of controls, complete -> level
        rows = [("critical", "at-will", 0, True, "critical"), ("critical", "rare", 0, True, "high"),
                ("critical", "at-will", 1, True, "high"), ("critical", "rare", 1, True, "medium"),
                ("critical", "rare", 3, True, "medium"), ("high", "rare", 1, True, "low"),
                ("low", "rare", 1, True, "low"), ("critical", "rare", 1, False, "critical"),
                ("medium", "rare", 0, False, "medium")]
        for damage, ease, controls, complete, expected in rows:
            with self.subTest(damage=damage, ease=ease, controls=controls, complete=complete):
                fields = {"damage": damage, "ease": ease, "controls": [CONTROL] * controls}
                self.assertEqual(level(fields, complete), expected)

    def test_place(self):
        # result, level, in_task, fix_cost, changes_approved, state, round -> kind, status
        rows = [
            ("path", "critical", True, "small", False, "open", 0, "fix", None),
            ("path", "high", True, "medium", False, "open", 1, "fix", None),
            ("path", "high", True, "large", False, "open", 0, "fix", None),
            ("path", "critical", True, "large", False, "open", 0, "fix", None),
            ("path", "critical", True, "large", False, "not_addressed", 1, "fix", None),
            ("path", "high", True, "small", True, "open", 0, "question", "security question"),
            ("path", "high", True, "large", True, "open", 2, "question", "security question"),
            ("path", "critical", False, "small", False, "open", 0, "question", "security question"),
            ("path", "critical", False, "large", True, "open", 2, "question", "security question"),
            ("path", "high", True, "small", False, "not_addressed", 2, "cap", "open after cap"),
            ("path", "medium", True, "small", False, "open", 0, "join", "technical debt"),
            ("path", "low", True, "small", False, "not_addressed", 1, "debt", "technical debt"),
            ("path", "medium", True, "small", True, "open", 0, "debt", "technical debt"),
            ("path", "medium", True, "medium", False, "open", 0, "debt", "technical debt"),
            ("path", "medium", False, "small", False, "open", 0, "debt", "technical debt"),
            ("path", "medium", True, "small", False, "open", 2, "debt", "technical debt"),
            ("no-path", None, True, "small", False, "open", 0, "closed", "closed: no path"),
            ("permitted", None, True, "small", False, "open", 0, "closed", "closed: permitted by runs-code"),
            ("gone", None, False, "small", False, "open", 0, "closed", "closed: gone"),
        ]
        for result, found, in_task, cost, approved, state, rnd, kind, status in rows:
            with self.subTest(result=result, found=found, in_task=in_task, cost=cost, approved=approved, state=state,
                              rnd=rnd):
                item = assessed(result, in_task=in_task, fix_cost=cost, changes_approved=approved, state=state)
                self.assertEqual(place(item, found or "", rnd)[:2], (kind, status))

    def test_reasons_of_a_question(self):
        # in_task, changes_approved, state, round -> reasons
        rows = [
            (True, True, "open", 0, [CONTRADICTS]),
            (True, True, "open", 2, [CONTRADICTS]),
            (True, True, "not_addressed", 1, [CONTRADICTS]),
            (True, True, "not_addressed", 2, [CONTRADICTS, TWO_ROUNDS]),
            (False, False, "open", 0, [OUTSIDE]),
            (False, True, "not_addressed", 2, [CONTRADICTS, OUTSIDE]),
            (True, False, "open", 2, [TWO_ROUNDS]),
            (True, False, "open", 1, []),
        ]
        for in_task, approved, state, rnd, expected in rows:
            with self.subTest(in_task=in_task, approved=approved, state=state, rnd=rnd):
                item = assessed(in_task=in_task, changes_approved=approved, state=state)
                self.assertEqual(place(item, "high", rnd).reasons, expected)

    def test_options_of_a_recorded_finding(self):
        for in_task, first in ((True, ["Fix it now", "Leave it recorded"]), (False, ["Leave it recorded", "Fix it now"])):
            with self.subTest(in_task=in_task):
                self.assertEqual(options(assessed(in_task=in_task), None, recorded=True), [*first, "Reject it"])
                self.assertEqual(options(assessed(in_task=in_task), None, recorded=False),
                                 ["Fix it now", "Record it in the local list", "Reject it"])

    def test_line_of_an_assessment(self):
        line = assessment_line(assessed(who="x\n- Status:  gone\u2028## F9. y", level="low"), "high")
        self.assertEqual(len(line.splitlines()), 1)
        data = json.loads(line)
        self.assertEqual(list(data), sorted(data))
        self.assertEqual((data["class"], data["level"], data["component"]), ("code-execution", "high", "runner"))

    def test_assessed_entries(self):
        def entry(status: str | None, found: str, result: str = "path") -> str:
            item = assessed(result)
            return log_entry(1, item, "Task 1", status, extra={"Assessment": assessment_line(item, found)})

        known = ("Title", "src/a.py:3", "runner", "code-execution", "path", "high")
        rows = [
            ("an open question", entry("security question", "high"), {(*known, "")}),
            ("a class stop", entry("class stop", "high"), {(*known, "class stop")}),
            ("a fixed finding", entry("fixed", "high"), {(*known, "fixed")}),
            ("a closed finding", entry("closed: gone", "", "gone"), {(*known[:4], "gone", "", "")}),
            ("no assessment", log_entry(1, assessed(), "Task 1", "class stop"), set()),
            ("an assessment that a person broke", entry("fixed", "high").replace('"class":', "class:"), set()),
            ("an assessment that is no object", log_entry(1, assessed(), "Task 1", extra={"Assessment": "[1]"}), set()),
            ("two entries", entry("fixed", "high") + "\n" + entry("fixed", "low"),
             {(*known, "fixed"), (*known[:5], "low", "fixed")}),
        ]
        for name, text, expected in rows:
            with self.subTest(name):
                self.assertEqual(assessed_entries("# Findings log: x\n\n" + text), expected)

    def test_find_recorded(self):
        line = assessment_line(assessed(), "high")
        entry = ("## Title\n\n- Recorded: 2026-12-01, cycle 2026-12-01-x\n- What is wrong: what\n"
                 f"- Where: src/a.py:3; `src/a b.py:4`\n- Assessment: {line}\n")
        text = "# Local technical debt\n\n## By hand\n\n- Recorded: some day\n- Where: src/a.py:3\n\n" + entry
        found = ("2026-12-01", "2026-12-01-x")
        rows = [
            ("one file", text, "runner", "code-execution", {"src/a.py"}, found),
            ("both files", text, "runner", "code-execution", {"src/a.py", "src/a b.py"}, found),
            ("one file is new", text, "runner", "code-execution", {"src/a.py", "src/c.py"}, None),
            ("no file", text, "runner", "code-execution", set(), None),
            ("another component", text, "desk", "code-execution", {"src/a.py"}, None),
            ("another class", text, "runner", "path-escape", {"src/a.py"}, None),
            ("no date", text.replace("2026-12-01, cycle", "then, cycle"), "runner", "code-execution", {"src/a.py"},
             None),
            ("an empty list", "", "runner", "code-execution", {"src/a.py"}, None),
        ]
        for name, listed, component, label, files, expected in rows:
            with self.subTest(name):
                self.assertEqual(find_recorded(listed, component, label, files, "high"), expected)
        unrated = text.replace('"level": "high", ', "")
        self.assertNotEqual(unrated, text)
        levels = [("critical", text, None), ("medium", text, found), ("", text, found),
                  ("low", unrated, None), ("", unrated, found)]
        for level_found, listed, expected in levels:
            with self.subTest(level=level_found, rated=listed is text):
                self.assertEqual(find_recorded(listed, "runner", "code-execution", {"src/a.py"}, level_found), expected)


if __name__ == "__main__":
    unittest.main()
