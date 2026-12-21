"""report.py route: a later review of a finding replaces the judgement of its open entry in the log."""
from __future__ import annotations

import sys
import unittest

from tests.helpers import TOOLS
from tests.test_fixed_record import CHANGED, FixedCase, addressed
from tests.test_report_route import finding
from tests.test_report_security import ALL_OPTIONS, CONTROL, OUTSIDE, SecurityCase, closed, security

sys.path.insert(0, str(TOOLS))
from _findings_log import entry_values, review_counts  # noqa: E402

FINAL = None
MEDIUM = {"damage": "medium"}
RUNNER = {"component": "runner", "entry": "test-request"}
ROUNDS = "- Reason: two fix rounds did not close it"


def medium(**over: object) -> dict:
    return security(severity="minor", fields=MEDIUM, **over)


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
