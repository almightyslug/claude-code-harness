"""report.py route: a later review of a finding replaces the judgement of its open entry in the log."""
from __future__ import annotations

import sys
import unittest

from tests.helpers import TOOLS
from tests.test_fixed_record import CHANGED, FixedCase, addressed
from tests.test_report_route import finding
from tests.test_report_security import ALL_OPTIONS, CONTROL, OUTSIDE, SecurityCase, closed, security

sys.path.insert(0, str(TOOLS))
from _findings_log import entry_values, has_answer, log_entry, review_counts  # noqa: E402

FINAL = None
MEDIUM = {"damage": "medium"}
ROUNDS = "- Reason: two fix rounds did not close it"
SAME = {"title": "Same", "class": "class-s1"}
OTHER_CLASS = {"title": "Same", "class": "class-s2"}
HIGH = {"severity": "important", "fields": {"damage": "high"}}
QUESTION, CAP, DEBT, STOP = "security question", "open after cap", "technical debt", "class stop"
NO_PATH, GONE, REPAIRED = "closed: no path", "closed: gone", "fixed"


def medium(**over: object) -> dict:
    return security(severity="minor", fields=MEDIUM, **over)


def no_path(**over: object) -> dict:
    """Return a closed finding with the title, the place, the component and the class of security(**SAME)."""
    return {**closed("no-path", "S2", component="publisher"), **SAME, **over}


class JudgedAgainTest(FixedCase):
    def log_question(self) -> None:
        """Let a task review log the finding as a question of the main session."""
        self.route(security(in_task=False))
        self.assertIn("- Asked by: main session", self.entry())

    def statuses(self) -> list[str]:
        return [entry_values(text)["Status"] for text in self.entries()]

    def assert_repeat_changes_nothing(self, *findings: dict, **kwargs: int | None) -> None:
        before = self.log.read_bytes()
        self.route(*findings, **kwargs)
        self.assertEqual(self.log.read_bytes(), before)

    def test_open_after_the_final_rounds(self):
        self.log_question()
        before = self.log.read_bytes()
        self.route(security(), task=FINAL)
        self.assertEqual(self.log.read_bytes(), before)
        again = security(state="not_addressed")
        self.route(again, rnd=1, task=FINAL)
        self.route(again, rnd=2, task=FINAL)
        entry, stop = (text.splitlines() for text in self.entries())
        self.assertEqual(entry[0], "## F1. Title S1")
        for line in ("- Status: open after cap", ROUNDS, "- Asked by: final review", ALL_OPTIONS,
                     "- Source: final review (critical)"):
            self.assertIn(line, entry)
        self.assertNotIn(OUTSIDE, entry)
        self.assertIn("- Status: class stop", stop)
        self.assert_repeat_changes_nothing(again, rnd=2, task=FINAL)

    def test_fixed_in_the_final_round(self):
        self.log_question()
        self.route(security(), task=FINAL)
        self.commit({"src/a.py": "zero\ntwo\nthree\n"})
        self.route(addressed(), rnd=1, task=FINAL)
        values = entry_values("\n".join(self.entry()))
        self.assertEqual({key: values.get(key) for key in ("Status", "Changed", "Fix round", "Asked by", "Options")},
                         {"Status": "fixed", "Changed": CHANGED, "Fix round": "1", "Asked by": None, "Options": None})
        self.assertGreater(int(values["Lines"]), 0)
        self.assertEqual(review_counts(self.log.read_text()), (1, 0, 0, 0))
        self.assert_repeat_changes_nothing(addressed(), rnd=1, task=FINAL)

    def test_another_place_in_the_table(self):
        weaker = {"ease": "rare", "controls": [CONTROL]}
        rows = [
            ("closed", closed("no-path", component="publisher"), "closed: no path"),
            ("technical debt", security(severity="minor", fields=weaker), "technical debt"),
        ]
        for name, item, status in rows:
            with self.subTest(name):
                self.log.unlink(missing_ok=True)
                self.log_question()
                self.route(item, task=FINAL)
                self.assertIn(f"- Status: {status}", self.entry())
                self.assertEqual([line for line in self.entry() if line.startswith(("- Options:", "- Asked by:"))], [])
        with self.subTest("a higher level"):
            self.log.unlink()
            self.route(medium())
            self.route(security(in_task=False), task=FINAL)
            self.assertIn("- Status: security question", self.entry())
            self.assertIn(ALL_OPTIONS, self.entry())

    def test_a_settled_entry_stays(self):
        old = "Status: security question"
        for new in (f"{old}\n- Owner answer: Reject it", "Status: open after cap\n- Ruling: close: r",
                    "Status: closed: gone"):
            with self.subTest(new):
                self.log.unlink(missing_ok=True)
                self.log_question()
                before = self.log.read_text().replace(old, new)
                self.log.write_text(before)
                self.route(closed("gone", component="publisher"), task=FINAL)
                self.assertTrue(self.log.read_text().startswith(before))
                self.assertEqual(len(self.entries()), 2)

    def test_a_quality_finding_replaces_nothing(self):
        quality = finding("Q1", title="Title S1", where="src/a.py:2", in_task=False)
        self.log_question()
        self.route(quality, task=FINAL)
        self.assertIn("- Status: security question", self.entry())
        with self.subTest("and is not replaced"):
            self.log.unlink()
            self.route({**quality, "in_task": True, "state": "not_addressed"}, rnd=2)
            self.route(closed("gone"), task=FINAL)
            self.assertEqual(self.statuses(), ["open after cap", "closed: gone"])


class SeveralInLogTest(FixedCase):
    """The log has several entries with one title and place; each row is a name, the reports and the Statuses."""

    def check(self, rows: list[tuple[str, list[tuple], list[str]]]) -> None:
        """Route the reports of each row and compare the Statuses; the last report again changes nothing."""
        for name, reports, wanted in rows:
            with self.subTest(name):
                self.log.unlink(missing_ok=True)
                for task, rnd, *findings in reports:
                    self.route(*findings, task=task, rnd=rnd)
                self.assertEqual([entry_values(text)["Status"] for text in self.entries()], wanted)
                before = self.log.read_bytes()
                self.route(*findings, task=task, rnd=rnd)
                self.assertEqual(self.log.read_bytes(), before)

    def test_f37_another_finding_leaves_the_question_open(self):
        question = security(in_task=False, **SAME)
        both = (1, 0, question, no_path())
        other = security("S2", in_task=False, **OTHER_CLASS)
        self.check([
            ("the log: the same judgement", [both, (FINAL, 0, no_path())], [QUESTION, NO_PATH]),
            ("the log: a dangerous path of another class", [both, (FINAL, 0, other)], [QUESTION, NO_PATH, QUESTION]),
            ("the log: a dangerous path of another level", [both, (FINAL, 0, security(in_task=False, **HIGH, **SAME))],
             [QUESTION, NO_PATH, QUESTION]),
            ("the report and the log", [both, (FINAL, 0, medium(**SAME), other)], [QUESTION, NO_PATH, QUESTION, DEBT]),
            ("a class stop: open", [(1, 0, question), (FINAL, 0, security("S2", **OTHER_CLASS)),
                                    (FINAL, 1, security("S2", state="not_addressed", **OTHER_CLASS)),
                                    (FINAL, 2, security("S2", state="not_addressed", **OTHER_CLASS))],
             [QUESTION, STOP, CAP]),
        ])

    def test_f38_each_class_has_its_own_entry(self):
        first, second = security(in_task=False, **SAME), security("S2", in_task=False, **OTHER_CLASS)
        self.check([
            ("an empty log", [(1, 0, first, second)], [QUESTION, QUESTION]),
            ("one finding that gets another class", [(1, 0, first), (FINAL, 0, second)], [QUESTION, QUESTION]),
        ])

    def test_f39_the_fix_of_another_class_leaves_the_question_open(self):
        question, repaired = security(in_task=False, **SAME), addressed("S2", **OTHER_CLASS)
        self.check([("fixed", [(FINAL, 0, question, security("S2", **OTHER_CLASS)), (FINAL, 1, repaired)],
                     [QUESTION, REPAIRED])])
        self.assertIn("- Class: class-s1\n", self.entries()[0])

    def test_f39_a_finding_of_another_class_leaves_a_waiting_entry_open(self):
        gone = closed("gone", "S2", component="publisher") | OTHER_CLASS
        self.check([
            ("a question, closed", [(1, 0, security(in_task=False, **SAME)), (FINAL, 0, gone)], [QUESTION, GONE]),
            ("open after the cap, technical debt",
             [(1, 0, security(**SAME)), (1, 2, security(state="not_addressed", **SAME)),
              (FINAL, 0, security("S2", severity="minor", fields=MEDIUM, **OTHER_CLASS))], [CAP, DEBT]),
        ])


class StageAnswerTest(FixedCase):
    """A review reports a finding again that the stage answered."""

    def add_answer(self, line: str) -> None:
        """Put the line at the end of the last entry."""
        self.log.write_text(self.log.read_text().rstrip("\n") + f"\n{line}\n")

    def values(self) -> list[dict[str, str]]:
        return [entry_values(text) for text in self.entries()]

    def follows(self) -> list[str | None]:
        return [values.get("Follows") for values in self.values()]

    def test_a_stage_answer_that_did_not_help_stops_counting(self):
        again = security(state="not_addressed")
        refused = "- Refused proposals: 3\n- Refused because: the class stays open."
        for name, line in (("open after cap", "- Stage answer: Fix it now"),
                           ("a refused finding", f"{refused}\n- Stage answer: Close the class")):
            with self.subTest(name):
                self.log.unlink(missing_ok=True)
                self.route(security())
                self.route(again, rnd=2)
                self.add_answer(line)
                self.route(again, rnd=2, task=FINAL)
                [entry] = self.entries()
                self.assertTrue(entry.startswith("## F1. "))
                self.assertIn("- Earlier stage answer: " + line.split("answer: ")[1] + "\n", entry)
                self.assertNotIn("- Stage answer:", entry)
                self.assertFalse(has_answer(entry_values(entry)))
                self.assertEqual(entry_values(entry)["Status"], CAP)

    def seed(self, status: str, lines: str) -> None:
        """Write a log whose only entry is the finding Q1 with the Status and the lines."""
        self.log.parent.mkdir(parents=True, exist_ok=True)
        self.log.write_text(f"# Findings log: plan-x\n\n{log_entry(1, finding('Q1'), 'Task 1', status)}{lines}")

    def test_each_settled_status_opens_again(self):
        again = finding("Q1", state="not_addressed")
        for status, ruling in (("fixed", ""), (STOP, "- Ruling: accept: x\n")):
            with self.subTest(status):
                self.seed(status, f"{ruling}- Stage answer: x\n")
                self.route(again, rnd=2, task=FINAL)
                self.assertEqual((self.statuses(), self.follows()), ([status, CAP], [None, "F1"]))
                before = self.log.read_bytes()
                self.route(again, rnd=2, task=FINAL)
                self.assertEqual(self.log.read_bytes(), before)

    def test_a_fix_that_the_owner_ordered_after_an_earlier_answer_opens_again(self):
        self.seed("fixed", "- Earlier stage answer: x\n- Owner answer: Fix it now\n")
        self.route(finding("Q1", state="not_addressed"), rnd=2, task=FINAL)
        self.assertEqual(self.statuses(), ["fixed", CAP])

    def test_a_new_finding_of_the_class_follows_the_answered_entry(self):
        self.route(finding("Q1", state="not_addressed"), rnd=2)
        self.add_answer("- Stage answer: Fix it now")
        self.route(finding("Q2", severity="minor", **{"class": "class-q1"}))
        self.assertEqual(self.follows(), [None, "F1"])

    def statuses(self) -> list[str]:
        return [values["Status"] for values in self.values()]


class LaterTaskTest(SecurityCase):
    def test_the_merge_still_waits_after_the_review_of_a_later_task(self):
        self.route(security(state="not_addressed"), rnd=2)
        before = self.log.read_bytes()
        self.route(security(in_task=False), task=2)
        self.assertEqual(self.log.read_bytes(), before)
        self.route(security(in_task=False), task=FINAL)
        self.assertIn("- Asked by: main session", self.entry())


if __name__ == "__main__":
    unittest.main()
