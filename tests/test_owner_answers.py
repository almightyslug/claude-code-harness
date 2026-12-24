"""report.py answer: the answer of the owner to a finding, and the accepted limit that it can add."""
from __future__ import annotations

import json
import os
import sys
import unittest
from collections.abc import Callable
from unittest import mock

import yaml

from tests.helpers import TOOLS
from tests.test_debt_list import CAP, DEBT_STATUS, QUESTION, DebtCase, logged
from tests.test_report_route import finding
from tests.test_report_security import FACTS, PROFILE, security

sys.path.insert(0, str(TOOLS))
from _accepted_limits import LimitChange  # noqa: E402
from _findings_log import OWNER_DECIDED, STAGE_DECIDED, entry_values, split_entries  # noqa: E402
from profile_check import HARNESS_SCHEMA, check_profile, parse_profile  # noqa: E402
from threat_model import load_model  # noqa: E402

NAME, TEXT = "open-by-design", 'Выгрузка "открыта": данные публичны # и только \U0001f600 \\ \t.'
ENTRY = f"{NAME}: {json.dumps(TEXT, ensure_ascii=False)}"
BLOCK = "  publisher:\n    kind: job\n    zone: ci\n    input_by: []\n    description: Makes a release.\n"
# Each row: the component in the profile, and the same text with the new entry.
STYLES = {
    "flow with comments": (
        "  publisher: {  # first\n    kind: job, zone: ci, input_by: [],\n"
        "    description: Makes a release.,  # last\n  }\n",
        "  publisher: {  # first\n    kind: job, zone: ci, input_by: [],\n"
        f"    description: Makes a release., accepted: {{ {ENTRY} }},  # last\n  }}\n"),
    "block with comments": (
        f"  # above\n{BLOCK[:-1]}  # last\n  # below\n\n",
        f"  # above\n{BLOCK[:-1]}  # last\n    accepted: {{ {ENTRY} }}\n  # below\n\n"),
    "block with an accepted map in block style": (
        BLOCK.replace("    zone", "    accepted:\n      a: b  # why\n    zone"),
        BLOCK.replace("    zone", f"    accepted:\n      a: b  # why\n      {ENTRY}\n    zone")),
}


def profile_with(component: str) -> str:
    """Return the sample profile with comments, and with the text of the component publisher in the place of its own."""
    text = yaml.safe_dump(FACTS, sort_keys=False)
    assert BLOCK in text
    return "# The sample.\n" + text.replace(BLOCK, component)


class AnswerCase(DebtCase):
    def accept(self) -> tuple[int, str, str]:
        return self.answer("accept", "--name", NAME, "--text", TEXT)

    def values(self) -> dict[str, str]:
        return entry_values(split_entries(self.log.read_text())[1])

    def give(self, by: str, option: str, label: str = "My label") -> tuple[int, str, str]:
        return self.run_tool("answer", "--entry", "F1", "--option", option, f"--{by}-answer", label)

    def assert_refused(self, run: Callable[[], tuple[int, str, str]], cause: str = "") -> None:
        """Check that the run prints one line with the cause and changes neither the profile nor the log."""
        paths = (self.repo / PROFILE, self.log)
        before = [path.read_bytes() for path in paths]
        code, out, err = run()
        self.assertEqual((code, out), (1, ""))
        self.assertRegex(err, r"\Areport\.py: [^\n]+; [^\n]+\n\Z")
        self.assertIn(cause, err)
        self.assertEqual([path.read_bytes() for path in paths], before)


class OwnerAnswerTest(AnswerCase):
    def test_an_answered_finding_gets_no_second_entry(self):
        item = security(in_task=False, severity="important", fields={"damage": "high"})
        self.route(item)
        self.assertEqual(self.answer("reject"), (0, "", ""))
        before = self.log.read_text()
        self.route(item)
        self.assertEqual(self.log.read_text(), before)

    def test_accept(self):
        for name, (component, changed) in STYLES.items():
            with self.subTest(name):
                self.start(profile_with(component))
                path = self.repo / PROFILE
                path.chmod(0o644)
                self.write_log(logged(1, QUESTION))
                self.assertEqual(self.accept(), (0, "", ""))
                self.assertEqual(path.read_text(encoding="utf-8"), profile_with(changed))
                self.assertEqual(path.stat().st_mode & 0o777, 0o644)
                schema = json.loads(HARNESS_SCHEMA.read_text())
                self.assertEqual(check_profile(parse_profile(path.read_text(encoding="utf-8"), PROFILE)[0], schema), [])
                self.assertEqual((self.values()["Status"], self.values()["Owner answer"]),
                                 ("closed: accepted by the owner", "My answer"))
                with mock.patch.dict(os.environ, self.env()):
                    self.assertEqual(load_model(self.repo).proposed(), [LimitChange("publisher", NAME, None, TEXT)])

    def test_accept_is_refused(self):
        shared = BLOCK.replace("publisher:", "other: &other") + "  publisher: *other\n"
        rows = [
            ("name that is in accepted with another text", BLOCK + f"    accepted: {{ {NAME}: Other. }}\n", "with another text"),
            ("a component that shares its fields", shared, "does not fit into the text"),
        ]
        for name, component, cause in rows:
            with self.subTest(name):
                self.start(profile_with(component))
                self.write_log(logged(1, QUESTION))
                self.assert_refused(self.accept, cause)


class StageAnswerTest(AnswerCase):
    """Who answered: the stage or the owner."""

    STAGE_LINE = "- Stage answer: Fix it now\n"

    def test_a_finding_that_nobody_was_asked_about(self):
        for by, option, wanted in (("stage", "leave", STAGE_DECIDED), ("owner", "fix", OWNER_DECIDED)):
            with self.subTest(by):
                self.write_log(logged(1, None, finding("Q1")), logged(2, QUESTION), "A note by hand.\n")
                after = self.log.read_text().split("\n## F2. ")[1]
                self.assertEqual(self.give(by, option, "My\n- Status: fixed"), (0, "", ""))
                first, second = self.log.read_text().split("\n## F2. ")
                self.assertTrue(first.endswith(
                    f"- Class: class-q1\n- Status: {wanted}\n- {by.capitalize()} answer: My - Status: fixed\n"), first)
                self.assertEqual(second, after)

    def test_the_stage_only_fixes_a_dangerous_path(self):
        self.write_log(logged(1, CAP, level="high"))
        for option in ("record", "leave", "reject"):
            self.assert_refused(lambda: self.give("stage", option), "--option fix")
        self.assertEqual(self.give("owner", "leave"), (0, "", ""))
        self.write_log(logged(1, CAP, level="critical"))
        self.assertEqual(self.give("stage", "fix"), (0, "", ""))
        self.assertEqual((self.values()["Status"], self.values()["Stage answer"]), (CAP, "My label"))

    def test_the_owner_replaces_an_answer_of_the_stage(self):
        self.write_log(logged(1, CAP) + self.STAGE_LINE)
        self.assert_refused(lambda: self.give("stage", "fix"), "Fix it now")
        rows = [("fixed", "fix", CAP), (STAGE_DECIDED, "leave", OWNER_DECIDED), (CAP, "record", DEBT_STATUS)]
        for status, option, after in rows:
            with self.subTest(status=status, option=option):
                self.write_log(logged(1, status) + self.STAGE_LINE)
                self.assertEqual(self.give("owner", option), (0, "", ""))
                self.assertEqual((self.values()["Status"], self.values()["Owner answer"]), (after, "My label"))
                self.assertEqual(self.log.read_text().count("answer: "), 1)
                if option == "fix":
                    self.assertEqual(self.fix(), (0, "", ""))
                    self.assertEqual(self.values()["Status"], "fixed")

    def fix(self) -> tuple[int, str, str]:
        return self.run_tool("fixed", "--entry", "F1", "--base", self.fix_base, "--changed", "It checks.")

    def test_a_note_below_the_entry_stays(self):
        note = "\n- Changed: my own note\n- Lines: 3 to 9 matter\n- Fix round: a note\n"
        fixed = logged(1, "fixed") + "- Changed: x\n- Lines: 1\n" + self.STAGE_LINE
        rows = [("no Status", "stage", logged(1, None, finding("Q1")), note),
                ("fixed", "owner", fixed, note + "- Stage answer: a note\n")]
        for name, by, entry, note in rows:
            with self.subTest(name):
                self.write_log(entry + note)
                self.assertEqual(self.give(by, "fix"), (0, "", ""))
                written, notes = self.log.read_text().split("\n- Changed: my")
                self.assertEqual("\n- Changed: my" + notes, note)
                self.assertNotRegex(written, "(?m)^- (Changed|Lines): ")

    def test_an_answer_of_the_owner_stays(self):
        self.write_log(logged(1, CAP, answer="Reject it"))
        for by in ("stage", "owner"):
            with self.subTest(by):
                self.assert_refused(lambda: self.give(by, "fix"), "Reject it")

    def test_the_stage_accepts_no_limit(self):
        self.write_log(logged(1, QUESTION))
        self.assert_refused(lambda: self.run_tool(
            "answer", "--entry", "F1", "--option", "accept", "--stage-answer", "x", "--name", NAME, "--text", TEXT))


if __name__ == "__main__":
    unittest.main()
