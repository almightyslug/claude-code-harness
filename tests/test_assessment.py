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

if __name__ == "__main__":
    unittest.main()
