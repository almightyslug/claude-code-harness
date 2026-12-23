"""report.py route: a later review of a finding replaces the judgement of its open entry in the log."""
from __future__ import annotations

import sys
import unittest

from tests.helpers import TOOLS
from tests.test_fixed_record import CHANGED, FixedCase, addressed
from tests.test_report_route import finding
from tests.test_report_security import ALL_OPTIONS, CONTROL, OUTSIDE, SecurityCase, closed, security

sys.path.insert(0, str(TOOLS))
from _findings_log import STAGE_DECIDED, entry_values, has_answer, log_entry, review_counts  # noqa: E402
import report as report_tool  # noqa: E402
from report import question_row  # noqa: E402

FINAL = None
MEDIUM = {"damage": "medium"}
RUNNER = {"component": "runner", "entry": "test-request"}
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
        for name, first in (("a question", {"in_task": False}), ("open after the last round of a task", {})):
            with self.subTest(name):
                self.log.unlink(missing_ok=True)
                self.route(security(**first), rnd=0 if first else 2)
                self.route(security(), task=FINAL)
                self.commit({"src/a.py": f"{name}\ntwo\nthree\n"})
                self.route(addressed(), rnd=1, task=FINAL)
                values = entry_values("\n".join(self.entry()))
                self.assertEqual({key: values.get(key) for key in ("Status", "Changed", "Fix round", "Asked by", "Options")},
                                 {"Status": "fixed", "Changed": CHANGED, "Fix round": "1", "Asked by": None,
                                  "Options": None})
                self.assertGreater(int(values["Lines"]), 0)
                self.assertEqual(review_counts(self.log.read_text()), (1, 0, 0, 0))
                self.assert_repeat_changes_nothing(addressed(), rnd=1, task=FINAL)

    def test_a_medium_finding_that_the_final_round_fixed(self):
        blocking = finding("Q1")
        self.route(medium())
        self.assertIn("- Status: technical debt", self.entry())
        self.route(medium(), blocking, task=FINAL)
        self.assertIn("- Status: technical debt", self.entry())
        done = [addressed(severity="minor"), {**blocking, "state": "addressed"}]
        self.route(*done, rnd=1, task=FINAL)
        self.assertIn("- Status: closed: gone", self.entry())
        self.assertIn(f"- Changed: {CHANGED}", self.entry())
        self.assertIn('"result": "gone"', "\n".join(self.entry()))
        self.assertEqual(review_counts(self.log.read_text()), (0, 0, 0, 1))
        self.assert_repeat_changes_nothing(*done, rnd=1, task=FINAL)
        with self.subTest("the closed entry hides no later path"):
            self.route(medium(), task=FINAL)
            self.assertEqual(self.statuses(), ["closed: gone", "technical debt"])

    def test_another_place_in_the_table(self):
        weaker = {"ease": "rare", "controls": [CONTROL]}
        rows = [
            ("closed", closed("no-path", component="publisher"), "closed: no path"),
            ("another component", closed("gone"), "closed: gone"),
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
        settled = [("Status: security question", "Status: security question\n- Owner answer: Reject it"),
                   ("Status: security question", "Status: technical debt\n- Owner answer: Record it"),
                   ("Status: security question", "Status: open after cap\n- Ruling: close: r"),
                   ("Status: security question", "Status: closed: gone"), ("Status: security question", "Status: fixed")]
        for old, new in settled:
            with self.subTest(new):
                self.log.unlink(missing_ok=True)
                self.log_question()
                before = self.log.read_text().replace(old, new)
                self.log.write_text(before)
                self.route(closed("gone", component="publisher"), task=FINAL)
                self.assertTrue(self.log.read_text().startswith(before))
                self.assertEqual(len(self.entries()), 2)

    def test_a_line_by_hand_and_the_other_entries_stay(self):
        self.route(security(in_task=False), finding("Q1", in_task=False))
        text = self.log.read_text().replace("- Status: security question\n", "- Status: security question\n- My note.\n")
        first, second = text.split("\n## F2. ")
        self.log.write_text(f"{first}\nA note by hand.\n\n## F2. {second}")
        self.route(closed("gone", component="publisher"), task=FINAL)
        changed = self.log.read_text()
        self.assertIn("- Status: closed: gone\n", changed)
        self.assertTrue(changed.endswith(f"- My note.\n\nA note by hand.\n\n## F2. {second}"), changed)

    def test_two_findings_with_one_title_and_place(self):
        both = [security("S1", title="Same", in_task=False),
                security("S2", title="Same", in_task=False, severity="minor", fields={**RUNNER, **MEDIUM})]
        self.route(*both)
        self.assertEqual(len(self.entries()), 2)
        self.assert_repeat_changes_nothing(*both)
        with self.subTest("one of them is judged again"):
            self.route({**closed("gone", component="runner"), "title": "Same"}, task=FINAL)
            self.assertEqual(self.statuses(), ["security question", "closed: gone"])

    def test_a_finding_of_a_fix_round_keeps_its_entry(self):
        self.log_question()
        self.route(security(), security("S2", title="Title S1", severity="minor", fix_cost="medium",
                                        fields={**RUNNER, **MEDIUM}), task=FINAL)
        self.assertEqual(self.statuses(), ["security question", "technical debt"])

    def test_a_third_component_replaces_neither_entry(self):
        self.route(security("S1", title="Same", in_task=False),
                   security("S2", title="Same", in_task=False, fields=RUNNER))
        self.route({**closed("gone"), "title": "Same"}, task=FINAL)
        self.assertEqual(self.statuses(), ["security question", "security question", "closed: gone"])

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


class SharedPlaceTest(FixedCase):
    """One report has several findings with one title and place."""

    def assert_statuses(self, *wanted: str) -> None:
        self.assertEqual([entry_values(text)["Status"] for text in self.entries()], list(wanted))

    def assert_same_after_each_route(self, *wanted: str, findings: list[dict], **kwargs: int | None) -> None:
        self.route(*findings, **kwargs)
        self.assert_statuses(*wanted)
        before = self.log.read_bytes()
        self.route(*findings, **kwargs)
        self.assertEqual(self.log.read_bytes(), before)

    def test_n1_a_closed_finding_leaves_the_question_open(self):
        question, no = "security question", "closed: no path"
        outside = [no_path(where="src/a.py:3"), security(outside=["src/a.py:3"], **SAME)]
        for name, wanted, findings in (("two findings", (question, no), [security(in_task=False, **SAME), no_path()]),
                                       ("a place outside the task of the other finding", (no, question), outside)):
            with self.subTest(name):
                self.log.unlink(missing_ok=True)
                self.assert_same_after_each_route(*wanted, findings=findings)

    def test_n1_an_earlier_question_stays_open_in_both_orders(self):
        both = [security(in_task=False, **SAME), no_path()]
        for name, findings in (("the question first", both), ("the closed finding first", both[::-1])):
            with self.subTest(name):
                self.log.unlink(missing_ok=True)
                self.route(both[0])
                self.assert_same_after_each_route("security question", "closed: no path", findings=findings, task=FINAL)

    def test_a_fixed_medium_finding_closes_its_debt(self):
        blocking = finding("Q1")
        self.route(medium(**SAME))
        self.route(medium(**SAME), blocking, task=FINAL)
        self.assert_statuses("technical debt")
        done = [addressed(severity="minor", **SAME), no_path(), {**blocking, "state": "addressed"}]
        self.assert_same_after_each_route("closed: gone", "closed: no path", findings=done, rnd=1, task=FINAL)

    def test_the_fix_of_one_finding_leaves_the_question_of_another(self):
        question = security("S3", in_task=False, **SAME)
        self.route(question)
        self.route(security(**SAME), task=FINAL)
        self.assert_same_after_each_route("security question", "fixed", findings=[addressed(**SAME), question],
                                          rnd=1, task=FINAL)

    def test_a_replaced_judgement_hides_no_other_finding(self):
        lower = medium(in_task=False, **SAME)
        other = security("S2", in_task=False, **OTHER_CLASS)
        for name, findings in (("the replacement first", [lower, other]), ("the other finding first", [other, lower])):
            with self.subTest(name):
                self.log.unlink(missing_ok=True)
                self.route(security(in_task=False, **SAME))
                self.assert_same_after_each_route("technical debt", "security question", findings=findings, task=FINAL)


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
        question, blocking = security(in_task=False, **SAME), finding("Q1")
        both = (1, 0, question, no_path())
        gone = closed("gone", "S2", component="publisher") | SAME
        in_desk = closed("no-path", "S2") | OTHER_CLASS
        other = security("S2", in_task=False, **OTHER_CLASS)
        other_stop = [(1, 0, question), (FINAL, 0, security("S2", **OTHER_CLASS)),
                      (FINAL, 1, security("S2", state="not_addressed", **OTHER_CLASS))]
        self.check([
            ("the log: the same judgement", [both, (FINAL, 0, no_path())], [QUESTION, NO_PATH]),
            ("the log: another harmless result", [both, (FINAL, 0, gone)], [QUESTION, NO_PATH, GONE]),
            ("the log: another component and class", [both, (FINAL, 0, in_desk)], [QUESTION, NO_PATH, NO_PATH]),
            ("the log: a medium path", [both, (FINAL, 0, medium(**SAME))], [QUESTION, NO_PATH, DEBT]),
            ("the log: a dangerous path of another class", [both, (FINAL, 0, other)], [QUESTION, NO_PATH, QUESTION]),
            ("the log: a dangerous path of another level", [both, (FINAL, 0, security(in_task=False, **HIGH, **SAME))],
             [QUESTION, NO_PATH, QUESTION]),
            ("the log: technical debt", [(1, 0, medium(**SAME), in_desk), (FINAL, 0, in_desk)], [NO_PATH, DEBT]),
            ("the report and the log", [both, (FINAL, 0, medium(**SAME), other)], [QUESTION, NO_PATH, QUESTION, DEBT]),
            ("an earlier round: closed", [(FINAL, 0, question, no_path(), blocking),
                                          (FINAL, 1, gone, {**blocking, "state": "addressed"})],
             [QUESTION, NO_PATH, GONE]),
            ("an earlier round: fixed", [both, (FINAL, 0, security(**SAME)), (FINAL, 1, addressed(**SAME))],
             [QUESTION, NO_PATH, REPAIRED]),
            ("an earlier round: a fixed medium finding",
             [both, (FINAL, 0, medium(**SAME), blocking),
              (FINAL, 1, addressed(severity="minor", **SAME), {**blocking, "state": "addressed"})],
             [QUESTION, NO_PATH]),
            ("a class stop: closed", [*other_stop, (FINAL, 2, no_path(**OTHER_CLASS))], [QUESTION, STOP, NO_PATH]),
            ("a class stop: fixed", [*other_stop, (FINAL, 2, addressed("S2", **OTHER_CLASS))],
             [QUESTION, STOP, REPAIRED]),
            ("a class stop: open", [*other_stop, (FINAL, 2, security("S2", state="not_addressed", **OTHER_CLASS))],
             [QUESTION, STOP, CAP]),
            ("a class stop of another component", [(1, 0, question), (FINAL, 0, security("S2", fields=RUNNER, **SAME)),
             (FINAL, 1, security("S2", state="not_addressed", fields=RUNNER, **SAME)),
             (FINAL, 2, closed("gone", "S2", component="runner") | SAME)], [QUESTION, STOP, GONE]),
        ])

    def test_one_finding_with_a_class_stop_keeps_one_open_entry(self):
        again = security(state="not_addressed", **SAME)
        gone = closed("gone", component="publisher") | SAME
        stopped = [(1, 0, security(in_task=False, **SAME)), (FINAL, 0, security(**SAME)), (FINAL, 1, again)]
        capped = [(1, 0, security(**SAME)), (1, 1, again), (1, 2, again)]
        self.check([
            ("open", [*stopped, (FINAL, 2, again)], [CAP, STOP]),
            ("fixed", [*stopped, (FINAL, 2, addressed(**SAME))], [REPAIRED, STOP]),
            ("closed", [*stopped, (FINAL, 2, gone)], [GONE, STOP]),
            ("open after the cap, then closed", [*capped, (FINAL, 0, gone)], [STOP, GONE]),
            ("another class after the cap", [*capped, (FINAL, 0, gone | OTHER_CLASS)], [STOP, CAP, GONE]),
        ])

    def test_a_question_of_the_log_becomes_open_after_the_cap(self):
        question, again = security(in_task=False, **SAME), security(state="not_addressed", **SAME)
        rounds = [(FINAL, 0, security(**SAME)), (FINAL, 1, again), (FINAL, 2, again)]
        self.check([
            ("beside a closed finding", [(1, 0, question, no_path()), *rounds], [CAP, NO_PATH, STOP]),
            ("beside a medium path", [(1, 0, question, no_path()), (2, 0, medium(**SAME)), *rounds],
             [CAP, NO_PATH, DEBT, STOP]),
        ])

    def test_f38_each_class_has_its_own_entry(self):
        first, second = security(in_task=False, **SAME), security("S2", in_task=False, **OTHER_CLASS)
        self.check([
            ("an empty log", [(1, 0, first, second)], [QUESTION, QUESTION]),
            ("a log with the first finding", [(1, 0, first), (FINAL, 0, first, second)], [QUESTION, QUESTION]),
            ("the second finding first", [(1, 0, first), (FINAL, 0, second, first)], [QUESTION, QUESTION]),
            ("fixed in one round", [(1, 0, security(**SAME), security("S2", **OTHER_CLASS)),
                                    (1, 1, addressed(**SAME), addressed("S2", **OTHER_CLASS))], [REPAIRED, REPAIRED]),
            ("one finding that gets another class", [(1, 0, first), (FINAL, 0, second)], [QUESTION, QUESTION]),
        ])

    def test_f39_the_fix_of_another_class_leaves_the_question_open(self):
        question, repaired = security(in_task=False, **SAME), addressed("S2", **OTHER_CLASS)
        self.check([(name, [(FINAL, 0, question, security("S2", fields=fields, **OTHER_CLASS)), (FINAL, 1, repaired)],
                     [QUESTION, REPAIRED])
                    for name, fields in (("the same component", {}), ("another component", RUNNER))])
        self.assertIn("- Class: class-s1\n", self.entries()[0])

    def test_f39_a_finding_of_another_class_leaves_a_waiting_entry_open(self):
        again = security(state="not_addressed", **SAME)
        waiting = [("a question", [(1, 0, security(in_task=False, **SAME))], [QUESTION]),
                   ("open after the cap", [(1, 0, security(**SAME)), (1, 2, again)], [CAP])]
        for component in ({}, RUNNER):
            path = {"fields": component, **OTHER_CLASS}
            lower = {"severity": "minor", "fields": {**component, **MEDIUM}, **OTHER_CLASS}
            gone = closed("gone", "S2", component=component.get("component", "publisher")) | OTHER_CLASS
            blocking = finding("Q1")
            later = [
                ("closed", [(FINAL, 0, gone)], [GONE]),
                ("technical debt", [(FINAL, 0, security("S2", **lower))], [DEBT]),
                ("technical debt, then closed", [(FINAL, 0, security("S2", **lower)), (FINAL, 0, gone)], [GONE]),
                ("fixed", [(FINAL, 0, security("S2", **path)), (FINAL, 1, addressed("S2", **OTHER_CLASS))], [REPAIRED]),
                ("open after the last round", [(FINAL, 0, security("S2", **path)),
                                               (FINAL, 2, security("S2", state="not_addressed", **path))], [CAP]),
                ("a fixed medium finding", [(FINAL, 0, security("S2", **lower), blocking),
                                            (FINAL, 1, addressed("S2", severity="minor", **OTHER_CLASS),
                                             {**blocking, "state": "addressed"})], []),
            ]
            self.check([(f"{old}, {new}, {component.get('component', 'the same component')}", first + then, had + added)
                        for old, first, had in waiting for new, then, added in later])


class StageAnswerTest(FixedCase):
    """A review reports a finding again that the stage answered."""

    def add_answer(self, line: str, number: int = 1) -> None:
        """Put the line at the end of the entry with the number."""
        head, *entries = self.log.read_text().split("\n## F")
        entries[number - 1] = entries[number - 1].rstrip("\n") + f"\n{line}\n"
        self.log.write_text("\n## F".join([head, *entries]))

    def values(self) -> list[dict[str, str]]:
        return [entry_values(text) for text in self.entries()]

    def follows(self) -> list[str | None]:
        return [values.get("Follows") for values in self.values()]

    def test_a_stage_answer_that_did_not_help_stops_counting(self):
        again = security(state="not_addressed")
        refused = "- Refused proposals: 3\n- Refused because: the class stays open."
        rows = [
            ("open after cap", [(security(), 0), (again, 2)], "- Stage answer: Fix it now"),
            ("security question", [(security(in_task=False), 0)], "- Stage answer: Fix it now"),
            ("a refused finding", [(security(), 0), (again, 2)], f"{refused}\n- Stage answer: Close the class"),
            ("a finding with no assessment", [(finding("Q1", state="not_addressed"), 2)], "- Stage answer: Fix it now"),
        ]
        for name, reports, line in rows:
            with self.subTest(name):
                self.log.unlink(missing_ok=True)
                for item, rnd in reports:
                    self.route(item, rnd=rnd)
                self.add_answer(line)
                last = {**reports[-1][0], "in_task": True, "state": "not_addressed"}
                self.route(last, rnd=2, task=FINAL)
                [entry] = self.entries()
                self.assertTrue(entry.startswith("## F1. "))
                self.assertIn("- Earlier stage answer: " + line.split("answer: ")[1] + "\n", entry)
                self.assertNotIn("- Stage answer:", entry)
                self.assertFalse(has_answer(entry_values(entry)))
                self.assertEqual(entry_values(entry)["Status"], CAP)

    REFUSED = "- Refused proposals: 3\n- Refused because: the class stays open.\n"

    def seed(self, status: str, lines: str) -> None:
        """Write a log whose only entry is the finding Q1 with the Status and the lines."""
        self.log.parent.mkdir(parents=True, exist_ok=True)
        self.log.write_text(f"# Findings log: plan-x\n\n{log_entry(1, finding('Q1'), 'Task 1', status)}{lines}")

    def assert_same_after_the_same_route(self, *findings: dict) -> None:
        before = self.log.read_bytes()
        self.route(*findings, rnd=2, task=FINAL)
        self.assertEqual(self.log.read_bytes(), before)

    def test_each_settled_status_opens_again(self):
        again = finding("Q1", state="not_addressed")
        settled = [("fixed", ""), (DEBT, ""), (STAGE_DECIDED, ""), (STOP, "- Ruling: accept: x\n"),
                   (STOP, "- Ruling: drop: x\n")]
        for status, ruling in settled:
            for refused in ("", self.REFUSED):
                with self.subTest(status=status, ruling=ruling, refused=refused):
                    self.seed(status, f"{ruling}{refused}- Stage answer: x\n")
                    self.route(again, rnd=2, task=FINAL)
                    self.assertEqual((self.statuses(), self.follows()), ([status, CAP], [None, "F1"]))
                    self.assert_same_after_the_same_route(again)

    def test_an_open_status_keeps_its_entry(self):
        again = finding("Q1", state="not_addressed")
        for status in (CAP, QUESTION):
            for refused in ("", self.REFUSED):
                with self.subTest(status=status, refused=refused):
                    self.seed(status, f"{refused}- Stage answer: x\n")
                    self.route(again, rnd=2, task=FINAL)
                    self.assertEqual(self.statuses(), [status])
                    self.assert_same_after_the_same_route(again)

    def test_an_answer_of_the_owner_after_an_earlier_one_settles_the_entry(self):
        for status in (DEBT, "decided by the owner"):
            for refused in ("", self.REFUSED):
                with self.subTest(status=status, refused=refused):
                    self.seed(status, f"{refused}- Earlier stage answer: x\n- Owner answer: y\n")
                    self.assert_same_after_the_same_route(finding("Q1", state="not_addressed"))

    def test_a_fix_that_the_owner_ordered_after_an_earlier_answer_opens_again(self):
        self.seed("fixed", "- Earlier stage answer: x\n- Owner answer: Fix it now\n")
        self.route(finding("Q1", state="not_addressed"), rnd=2, task=FINAL)
        self.assertEqual(self.statuses(), ["fixed", CAP])

    def test_an_open_entry_before_a_settled_one_still_counts(self):
        self.seed(CAP, "")
        with open(self.log, "a") as handle:
            handle.write("\n" + log_entry(2, finding("Q1"), "Task 1", DEBT) + "- Earlier stage answer: x\n")
        self.assert_same_after_the_same_route(finding("Q1", state="not_addressed"))

    def test_which_refused_finding_the_fix_round_takes(self):
        fix = self.repo / ".superpowers" / "sdd" / "plan-x" / "final-fix-round.md"
        counted = '- Counts for: [["Title Q2", "src/Q2.py:1"]]\n'
        rows = [("fixed", "Q1", "- Stage answer: x\n", True), (CAP, "Q1", "- Stage answer: x\n", False),
                ("fixed", "Q2", f"{counted}- Earlier stage answer: x\n", True), (CAP, "Q2", counted, False)]
        for status, fid, lines, taken in rows:
            for rnd in (0, 1):
                with self.subTest(status=status, lines=lines, rnd=rnd):
                    fix.unlink(missing_ok=True)
                    self.seed(status, self.REFUSED + lines)
                    self.route(finding(fid, state="not_addressed" if rnd else "open"), rnd=rnd, task=FINAL)
                    self.assertEqual(fix.exists(), taken)
        with self.subTest("a medium security finding that nobody answered"):
            fix.unlink(missing_ok=True)
            self.log.unlink()
            self.route(medium())
            self.add_answer(self.REFUSED.rstrip("\n"))
            self.route(medium(), finding("Q9"), task=FINAL)
            self.assertIn("## Q9. ", fix.read_text())
            self.assertNotIn("## S1. ", fix.read_text())

    def test_a_note_that_looks_like_a_stage_answer(self):
        self.seed(CAP, "- Stage answer: x\n\n- Stage answer: a note\n")
        self.route(finding("Q1", state="not_addressed"), rnd=2, task=FINAL)
        [entry] = self.entries()
        self.assertFalse(has_answer(entry_values(entry)))
        self.assertIn(": a note\n", entry)

    def test_what_leaves_the_stage_answer(self):
        self.route(security(state="not_addressed"), rnd=2)
        self.add_answer("- Stage answer: Fix it now")
        before = self.log.read_text()
        with self.subTest("a refused report"):
            self.assertEqual(self.try_route(security(severity="minor"), task=FINAL)[0], 1)
            self.assertEqual(self.log.read_text(), before)
        with self.subTest("another finding"):
            self.route(finding("Q1"), task=FINAL)
            self.assertEqual(self.log.read_text(), before)
        with self.subTest("a fixed finding"):
            self.route(security(), task=FINAL)
            self.log.write_text(before)
            self.route(addressed(), rnd=1, task=FINAL)
            self.assertTrue(self.log.read_text().startswith(before.rstrip("\n")))

    def test_the_part_outside_the_task(self):
        item = finding("Q1", outside=["src/a.py:3"])
        self.route(item)
        self.add_answer("- Stage answer: Leave it")
        self.route({**item, "state": "addressed"}, rnd=1)
        self.assertEqual(self.values()[0]["Earlier stage answer"], "Leave it")

    def test_a_new_entry_follows_the_answered_one(self):
        answer = "- Stage answer: Fix it now"
        again = security(state="not_addressed")
        with self.subTest("the same title and place"):
            for item in (again, finding("Q1", state="not_addressed")):
                self.log.unlink(missing_ok=True)
                self.route(item, rnd=2)
                self.log.write_text(self.log.read_text().replace("Status: open after cap", "Status: fixed"))
                self.add_answer(answer)
                self.route(item, rnd=2, task=FINAL)
                self.assertEqual(self.statuses(), ["fixed", CAP])
                self.assertEqual(self.follows(), [None, "F1"])
                before = self.log.read_bytes()
                self.route(item, rnd=2, task=FINAL)
                self.assertEqual(self.log.read_bytes(), before)
        same_class = {"class": "class-q1", "severity": "minor"}
        rows = [
            ("another title, the same class and source", finding("Q2", **same_class), 1, answer, "F1"),
            ("an earlier answer", finding("Q2", **same_class), 1, "- Earlier stage answer: Fix it now", "F1"),
            ("another class", finding("Q2", severity="minor"), 1, answer, None),
            ("the same class of another source", finding("Q2", **same_class), 11, answer, None),
            ("no stage answer", finding("Q2", **same_class), 1, "- Owner answer: Fix it now", None),
        ]
        for name, item, task, line, wanted in rows:
            with self.subTest(name):
                self.log.unlink()
                self.route(finding("Q1", state="not_addressed"), rnd=2)
                self.add_answer(line)
                self.route(item, task=task)
                self.assertEqual(self.follows(), [None, wanted])

    def test_the_entry_that_a_new_one_follows(self):
        def entry(number: int, fid: str, **over: object) -> str:
            return log_entry(number, finding(fid, **over), "Task 1", CAP) + "- Stage answer: x\n"

        same_class = {"class": "class-q9"}
        for name, entries, wanted in (
                ("the newest one", [entry(1, "Q1", **same_class), entry(2, "Q2", **same_class)], "F2"),
                ("the title and place before the class",
                 [entry(1, "Q9").replace(CAP, "fixed"), entry(2, "Q2", **same_class)], "F1")):
            with self.subTest(name):
                self.log.parent.mkdir(parents=True, exist_ok=True)
                self.log.write_text("# Findings log: plan-x\n\n" + "\n".join(entries))
                self.route(finding("Q9", severity="minor"))
                self.assertEqual(self.follows(), [None, None, wanted])

    def test_a_question_of_a_reviewer_follows_nothing(self):
        decision = {"question": "Which form?", "where": "src/a.py:1", "options": ["a", "b"]}
        self.log.parent.mkdir(parents=True)
        earlier = question_row({**decision, "question": "Which date?"}).entry(1, "Task 1")
        self.log.write_text(f"# Findings log: plan-x\n\n{earlier}- Stage answer: a\n")
        report_tool.write_rows(self.log, "Task 1", [question_row(decision)], set())
        self.assertEqual(self.follows(), [None, None])
        self.assertEqual(len(self.entries()), 2)

    def test_the_two_lines_survive_a_replacement_by_route(self):
        lines = "- Earlier stage answer: Fix it now\n- Follows: F7"
        self.route(security(in_task=False))
        self.add_answer(lines)
        for item, rnd, status in ((security(state="not_addressed"), 2, CAP), (closed("gone", component="publisher"), 0, GONE)):
            self.route(item, rnd=rnd, task=FINAL)
            self.assertEqual(self.statuses(), [status])
            self.assertEqual(self.log.read_text().count(lines), 1)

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
