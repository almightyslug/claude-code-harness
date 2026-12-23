"""report.py answer: the answer of the owner to a finding, and the accepted limit that it can add."""
from __future__ import annotations

import json
import os
import sys
import unittest
from collections.abc import Callable
from unittest import mock

import yaml

from tests.helpers import TOOLS, git
from tests.test_debt_list import CAP, DEBT_STATUS, QUESTION, DebtCase, logged
from tests.test_report_route import finding
from tests.test_report_security import FACTS, PROFILE, SCHEMA, facts, security

sys.path.insert(0, str(TOOLS))
import _findings_log  # noqa: E402
from _accepted_limits import LimitChange, add_limit  # noqa: E402
from _findings_log import OWNER_DECIDED, OWNER_QUESTION, STAGE_DECIDED, entry_values, split_entries  # noqa: E402
from profile_check import HARNESS_SCHEMA, check_profile, parse_profile  # noqa: E402
from threat_model import load_model  # noqa: E402

NAME, TEXT = "open-by-design", 'The "export" is open: it holds public data # only.'
ENTRY = f"{NAME}: {json.dumps(TEXT)}"
BLOCK = "  publisher:\n    kind: job\n    zone: ci\n    input_by: []\n    description: Makes a release.\n"
FLOW = "  publisher: { kind: job, zone: ci, input_by: [], description: Makes a release. }\n"
# Each row: the component in the profile, and the same text with the new entry.
STYLES = {
    "flow": (FLOW, FLOW.replace(" }", f", accepted: {{ {ENTRY} }} }}")),
    "flow with comments": (
        "  publisher: {  # first\n    kind: job, zone: ci, input_by: [],\n"
        "    description: Makes a release.,  # last\n  }\n",
        "  publisher: {  # first\n    kind: job, zone: ci, input_by: [],\n"
        f"    description: Makes a release., accepted: {{ {ENTRY} }},  # last\n  }}\n"),
    "flow with an accepted map": (
        FLOW.replace("zone", "accepted: { a: b }, zone"), FLOW.replace("zone", f"accepted: {{ a: b, {ENTRY} }}, zone")),
    "flow with an empty accepted map": (
        FLOW.replace("zone", "accepted: {}, zone"), FLOW.replace("zone", f"accepted: {{{ENTRY}}}, zone")),
    "block": (BLOCK, f"{BLOCK}    accepted: {{ {ENTRY} }}\n"),
    "block with comments": (
        f"  # above\n{BLOCK[:-1]}  # last\n  # below\n\n",
        f"  # above\n{BLOCK[:-1]}  # last\n    accepted: {{ {ENTRY} }}\n  # below\n\n"),
    "block that ends with a list": (
        "  publisher:\n    kind: job\n    zone: ci\n    description: Makes it.\n    input_by:\n    - authors\n",
        "  publisher:\n    kind: job\n    zone: ci\n    description: Makes it.\n    input_by:\n    - authors\n"
        f"    accepted: {{ {ENTRY} }}\n"),
    "block that ends with a text of many lines": (
        BLOCK.replace("Makes", "|\n      Makes"),
        BLOCK.replace("Makes", "|\n      Makes") + f"    accepted: {{ {ENTRY} }}\n"),
    "block with an accepted map in block style": (
        BLOCK.replace("    zone", "    accepted:\n      a: b  # why\n    zone"),
        BLOCK.replace("    zone", f"    accepted:\n      a: b  # why\n      {ENTRY}\n    zone")),
    "block with an accepted map in flow style": (
        BLOCK.replace("    zone", "    accepted: { a: b }\n    zone"),
        BLOCK.replace("    zone", f"    accepted: {{ a: b, {ENTRY} }}\n    zone")),
}


def profile_with(component: str) -> str:
    """Return the sample profile with comments, and with the text of the component publisher in the place of its own."""
    text = yaml.safe_dump(FACTS, sort_keys=False)
    assert BLOCK in text
    return "# The sample.\n" + text.replace(BLOCK, component)


class AnswerCase(DebtCase):
    def accept(self, name: str = NAME, text: str = TEXT, **kwargs: str) -> tuple[int, str, str]:
        return self.answer("accept", "--name", name, "--text", text, **kwargs)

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
    def test_answers_that_keep_the_status(self):
        for option in ("fix", "reject", "leave"):
            for status, item in ((QUESTION, None), (CAP, None), (CAP, finding("Q1"))):
                with self.subTest(option, status=status, item=item):
                    text = self.write_log(logged(1, status, item), logged(2, QUESTION), "A note by hand.\n")
                    self.assertEqual(self.answer(option, answer="Yes,\n- Status: fixed"), (0, "", ""))
                    line = f"- Status: {status}\n"
                    self.assertEqual(self.log.read_text(),
                                     text.replace(line, f"{line}- Owner answer: Yes, - Status: fixed\n", 1))
                    self.assertEqual(self.status(), "")
                    self.assertFalse(self.list.exists())

    def test_an_answered_finding_gets_no_second_entry(self):
        item = security(in_task=False, severity="important", fields={"damage": "high"})
        self.route(item)
        self.assertEqual(self.answer("reject"), (0, "", ""))
        before = self.log.read_text()
        self.route(item)
        self.assertEqual(self.log.read_text(), before)

    def test_record(self):
        self.route(security(in_task=False, severity="important", fields={"damage": "high"}))
        self.assertEqual(self.values()["Status"], QUESTION)
        self.assertEqual(self.answer("record"), (0, "", ""))
        self.assertEqual((self.values()["Status"], self.values()["Owner answer"]), (DEBT_STATUS, "My answer"))
        self.assertEqual(self.record("--unanswered"), 1)
        self.assertIn('"level": "high"', self.list.read_text())
        self.assertNotIn("Waits", self.list.read_text())
        self.assertEqual(self.status(), "")

    def test_accept(self):
        for name, (component, changed) in STYLES.items():
            with self.subTest(name):
                self.start(profile_with(component))
                path = self.repo / PROFILE
                path.chmod(0o644)
                self.write_log(logged(1, QUESTION))
                self.assertEqual(self.accept(), (0, "", ""))
                self.assertEqual(path.read_text(), profile_with(changed))
                self.assertEqual(path.stat().st_mode & 0o777, 0o644)
                schema = json.loads(HARNESS_SCHEMA.read_text())
                self.assertEqual(check_profile(parse_profile(path.read_text(), PROFILE)[0], schema), [])
                self.assertEqual((self.values()["Status"], self.values()["Owner answer"]),
                                 ("closed: accepted by the owner", "My answer"))
                with mock.patch.dict(os.environ, self.env()):
                    self.assertEqual(load_model(self.repo).proposed(), [LimitChange("publisher", NAME, None, TEXT)])

    def test_accept_is_refused(self):
        def no_accepted_field() -> None:
            schema = json.loads(HARNESS_SCHEMA.read_text())
            fields = schema["$defs"]["component"]
            del fields["properties"]["accepted"]
            fields["additionalProperties"] = True
            (self.repo / SCHEMA).write_text(json.dumps(schema))

        def write_profile(text: str) -> Callable[[], None]:
            return lambda: (self.repo / PROFILE).write_text(text)

        def no_origin_branch() -> None:
            git(self.repo, "update-ref", "-d", "refs/remotes/origin/main")

        other_text = facts(lambda p: p["components"]["publisher"].update(accepted={NAME: "Other."}))
        nobody = security(fields={"component": "nobody"})
        question = logged(1, QUESTION)
        rows = [
            ("schema without accepted", question, no_accepted_field, {}),
            ("component none", logged(1, QUESTION, security(fields={"component": "none"})), None, {}),
            ("component that is not in the profile", logged(1, QUESTION, nobody), None, {}),
            ("entry with no assessment", logged(1, CAP, finding("Q1")), None, {}),
            ("name that is in accepted with another text", question, write_profile(yaml.safe_dump(other_text)),
             {"cause": "with another text"}),
            ("name with capitals", question, None, {"name": "Open"}),
            ("text with a line break", question, None, {"text": "a\nb"}),
            ("empty text", question, None, {"text": " "}),
            ("entry that is no question", logged(1, DEBT_STATUS), None, {}),
            ("entry that does not exist", question, None, {"entry": "F2"}),
            ("entry that has an owner answer", logged(1, QUESTION, answer="Fix it now"), None, {}),
            ("empty owner answer", question, None, {"answer": " \n"}),
            ("profile that is broken", question, write_profile("components: ["), {}),
            ("no commit in common with the default branch", question, no_origin_branch, {}),
        ]
        for name, entry, prepare, options in rows:
            with self.subTest(name):
                self.start(FACTS)
                if prepare:
                    prepare()
                self.write_log(entry)
                cause = options.pop("cause", "")
                self.assert_refused(lambda: self.accept(**options), cause)
        missing = mock.patch("report.load_model", side_effect=RuntimeError("no package; install it"))
        with self.subTest("a missing Python package"), missing:
            self.start(FACTS)
            self.write_log(question)
            self.assert_refused(self.accept)
        for more in ((), ("--name", NAME), ("--text", TEXT)):
            with self.subTest("a missing option", more=more):
                self.start(FACTS)
                self.write_log(question)
                self.assert_refused(lambda: self.answer("accept", *more), "give --name and --text")

    def test_accept_after_a_stop_halfway(self):
        text = self.write_log(logged(1, QUESTION))
        real = _findings_log.write_log

        def stop_at_the_log(path, new):
            if path == self.log:
                raise OSError("no space left")
            real(path, new)

        with mock.patch("report.write_log", stop_at_the_log):
            code, _, err = self.accept()
        self.assertEqual((code, self.log.read_text()), (1, text))
        self.assertRegex(err, r"\Areport\.py: [^\n]+; [^\n]+\n\Z")
        profile = (self.repo / PROFILE).read_bytes()
        self.assertIn(NAME.encode(), profile)
        self.assertEqual(self.accept(), (0, "", ""))
        self.assertEqual((self.repo / PROFILE).read_bytes(), profile)
        self.assertEqual(self.values()["Status"], "closed: accepted by the owner")


class StageAnswerTest(AnswerCase):
    """Who answered: the stage or the owner."""

    STAGE_LINE = "- Stage answer: Fix it now\n"

    def test_a_finding_that_nobody_was_asked_about(self):
        decided = {"stage": STAGE_DECIDED, "owner": OWNER_DECIDED}
        for status in (None, OWNER_QUESTION):
            for by, wanted in decided.items():
                for option in ("fix", "leave", "reject"):
                    with self.subTest(status=status, by=by, option=option):
                        self.write_log(logged(1, status, finding("Q1")), logged(2, QUESTION), "A note by hand.\n")
                        after = self.log.read_text().split("\n## F2. ")[1]
                        self.assertEqual(self.give(by, option, "My\n- Status: fixed"), (0, "", ""))
                        first, second = self.log.read_text().split("\n## F2. ")
                        self.assertTrue(first.endswith(
                            f"- Class: class-q1\n- Status: {wanted}\n- {by.capitalize()} answer: My - Status: fixed\n"),
                            first)
                        self.assertEqual(second, after)
                for option in ("record", "accept"):
                    with self.subTest(status=status, by=by, option=option):
                        self.write_log(logged(1, status, finding("Q1")))
                        self.assert_refused(lambda: self.run_tool(
                            "answer", "--entry", "F1", "--option", option, f"--{by}-answer", "x", "--name", NAME,
                            "--text", TEXT))

    def test_an_entry_without_a_status_that_a_person_changed(self):
        entry = logged(1, None, finding("Q1"))
        rows = [("a line by hand below", entry + "- My note.\n\nMore.\n", "- My note.\n\nMore.\n"),
                ("no line break at the end", entry.rstrip("\n"), "")]
        for name, text, rest in rows:
            with self.subTest(name):
                self.write_log(text)
                self.assertEqual(self.give("stage", "leave", "Label"), (0, "", ""))
                self.assertTrue(self.log.read_text().rstrip("\n").endswith(
                    f"{entry}- Status: {STAGE_DECIDED}\n- Stage answer: Label\n{rest}".rstrip("\n")))

    def test_the_stage_answers_a_question_that_blocks_nothing(self):
        for status in (QUESTION, CAP):
            for item in (None, finding("Q1")):
                for option in ("fix", "record", "leave", "reject"):
                    with self.subTest(status=status, item=item, option=option):
                        text = self.write_log(logged(1, status, item))
                        self.assertEqual(self.give("stage", option), (0, "", ""))
                        wanted = DEBT_STATUS if option == "record" else status
                        self.assertEqual(self.log.read_text(), text.replace(
                            f"- Status: {status}\n", f"- Status: {wanted}\n- Stage answer: My label\n"))

    def test_the_stage_only_fixes_a_dangerous_path(self):
        for status in (QUESTION, CAP):
            for level in ("critical", "high"):
                for option in ("fix", "record", "leave", "reject"):
                    with self.subTest(status=status, level=level, option=option):
                        self.write_log(logged(1, status, level=level))
                        if option == "fix":
                            self.assertEqual(self.give("stage", option), (0, "", ""))
                            self.assertEqual((self.values()["Status"], self.values()["Stage answer"]),
                                             (status, "My label"))
                        else:
                            self.assert_refused(lambda: self.give("stage", option), "--option fix")
                        self.write_log(logged(1, status, level=level))
                        self.assertEqual(self.give("owner", option), (0, "", ""))

    def test_the_owner_replaces_an_answer_of_the_stage(self):
        for status in (QUESTION, CAP, "fixed", DEBT_STATUS, STAGE_DECIDED):
            entry = logged(1, status) + self.STAGE_LINE
            with self.subTest("the stage again", status=status):
                self.write_log(entry)
                self.assert_refused(lambda: self.give("stage", "fix"), "Fix it now")
            wanted = OWNER_DECIDED if status == STAGE_DECIDED else status
            for option, after in (("fix", CAP), ("leave", wanted), ("reject", wanted), ("record", DEBT_STATUS)):
                with self.subTest(status=status, option=option):
                    self.write_log(entry)
                    self.assertEqual(self.give("owner", option), (0, "", ""))
                    self.assertEqual((self.values()["Status"], self.values()["Owner answer"]), (after, "My label"))
                    self.assertEqual(self.log.read_text().count("answer: "), 1)
                    if option == "fix":
                        self.assertEqual(self.fix(), (0, "", ""))
                        self.assertEqual(self.values()["Status"], "fixed")

    def fix(self) -> tuple[int, str, str]:
        return self.run_tool("fixed", "--entry", "F1", "--base", self.fix_base, "--changed", "It checks.")

    def test_the_record_of_a_fix_that_the_owner_judges(self):
        for option, stays in (("fix", False), ("record", False), ("leave", True), ("reject", True)):
            with self.subTest(option):
                self.write_log(logged(1, CAP) + self.STAGE_LINE)
                self.assertEqual(self.fix(), (0, "", ""))
                self.assertEqual(self.give("owner", option), (0, "", ""))
                self.assertEqual(("Changed" in self.values(), "Lines" in self.values()), (stays, stays))

    def test_a_note_below_the_entry_stays(self):
        note = "\n- Changed: my own note\n- Lines: 3 to 9 matter\n- Fix round: a note\n"
        entries = [("no Status", "stage", logged(1, None, finding("Q1"))), ("open", "stage", logged(1, CAP)),
                   ("fixed", "owner", logged(1, "fixed") + "- Changed: x\n- Lines: 1\n" + self.STAGE_LINE)]
        for name, by, entry in entries:
            for more in ("", "- Stage answer: a note\n") if by == "owner" else ("",):
                with self.subTest(name, more=more):
                    self.write_log(entry + note + more)
                    self.assertEqual(self.give(by, "fix"), (0, "", ""))
                    written, notes = self.log.read_text().split("\n- Changed: my")
                    self.assertEqual("\n- Changed: my" + notes, note + more)
                    self.assertNotRegex(written, "(?m)^- (Changed|Lines): ")

    def test_a_line_by_hand_of_an_entry_that_was_not_fixed_stays(self):
        by_hand = "- Changed: my own note\n- Lines: 3 to 9 matter\n"
        self.write_log(logged(1, None, finding("Q1")) + by_hand)
        self.assertEqual(self.give("stage", "fix"), (0, "", ""))
        self.assertIn(by_hand, self.log.read_text())

    def test_an_empty_line_inside_an_entry_hides_no_dangerous_path(self):
        for line in ("- Status: ", "- Assessment: "):
            text = logged(1, CAP, level="critical").replace(line, f"\n{line}")
            for option in ("leave", "reject"):
                with self.subTest(line, option=option):
                    self.write_log(text)
                    self.assert_refused(lambda: self.give("stage", option), "--option fix")
            with self.subTest(line, option="fix"):
                self.assertEqual(self.give("stage", "fix"), (0, "", ""))
                self.assertEqual(self.values()["Status"], CAP)

    def test_the_owner_answers_an_entry_that_is_open_again(self):
        for status in (QUESTION, CAP, "fixed", DEBT_STATUS, STAGE_DECIDED):
            with self.subTest(status):
                self.write_log(logged(1, status) + "- Earlier stage answer: Fix it now\n")
                self.assertEqual(self.give("owner", "fix"), (0, "", ""))
                self.assertEqual(self.values()["Earlier stage answer"], "Fix it now")
                self.assertEqual(self.fix(), (0, "", ""))

    def test_an_answer_of_the_owner_stays(self):
        for status in (QUESTION, CAP, "fixed", DEBT_STATUS, OWNER_DECIDED):
            for by in ("stage", "owner"):
                with self.subTest(status=status, by=by):
                    self.write_log(logged(1, status, answer="Reject it"))
                    self.assert_refused(lambda: self.give(by, "fix"), "Reject it")

    def test_a_status_that_takes_no_answer(self):
        for status in (DEBT_STATUS, "fixed", "closed: gone", STAGE_DECIDED, "class stop"):
            for by in ("stage", "owner"):
                with self.subTest(status=status, by=by):
                    self.write_log(logged(1, status))
                    self.assert_refused(lambda: self.give(by, "fix"), status)

    def test_the_stage_accepts_no_limit(self):
        for entry in (logged(1, QUESTION), logged(1, CAP) + self.STAGE_LINE, logged(1, None, finding("Q1"))):
            with self.subTest(entry):
                self.write_log(entry)
                self.assert_refused(lambda: self.run_tool(
                    "answer", "--entry", "F1", "--option", "accept", "--stage-answer", "x", "--name", NAME, "--text",
                    TEXT))

    def test_exactly_one_answer(self):
        text = self.write_log(logged(1, QUESTION))
        rows = [("both", ["--owner-answer", "x", "--stage-answer", "x"], 2), ("none", [], 2),
                *((f"empty {by}", [f"--{by}-answer", value], 1) for by in ("owner", "stage") for value in ("", "\n"))]
        for name, answers, code in rows:
            with self.subTest(name, answers=answers):
                self.assertEqual(self.run_tool("answer", "--entry", "F1", "--option", "fix", *answers)[0], code)
                self.assertEqual(self.log.read_text(), text)


class AddLimitTest(unittest.TestCase):
    def test_line_breaks_and_the_end_of_the_file_stay(self):
        rows = [
            ("no line break at the end", "components:\n  c:\n    kind: job",
             f"components:\n  c:\n    kind: job\n    accepted: {{ {ENTRY} }}\n"),
            ("CRLF", "components:\r\n  c: { kind: job }\r\n",
             f"components:\r\n  c: {{ kind: job, accepted: {{ {ENTRY} }} }}\r\n"),
        ]
        for name, text, expected in rows:
            with self.subTest(name):
                self.assertEqual(add_limit(text, "c", NAME, TEXT), expected)

    def test_a_text_in_another_language(self):
        text = "Это открыто \U0001f600 \\ \t."
        changed = add_limit("components: {c: {}}\n", "c", NAME, text)
        self.assertEqual(parse_profile(changed, PROFILE), ({"components": {"c": {"accepted": {NAME: text}}}}, []))

    def test_a_place_that_cannot_take_the_entry(self):
        rows = [
            ("a component that shares its fields", "components:\n  a: &x\n    kind: job\n  c: *x\n", NAME),
            ("a component that comes from another mapping", "x: &x {c: {}}\ncomponents: {<<: *x}\n", NAME),
            ("accepted with no value", "components:\n  c:\n    accepted:\n", NAME),
            ("a name that YAML reads as another value", "components: {c: {}}\n", "true"),
            ("a name that holds more than a name", "components: {c: {}}\n", "a: b, c"),
            ("a component with no fields", "components: {c: }\n", NAME),
        ]
        for name, text, limit in rows:
            with self.subTest(name), self.assertRaises(ValueError):
                add_limit(text, "c", limit, TEXT)


if __name__ == "__main__":
    unittest.main()
