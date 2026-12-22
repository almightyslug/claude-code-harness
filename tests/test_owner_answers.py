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
from _findings_log import entry_values, split_entries  # noqa: E402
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

    def assert_refused(self, run: Callable[[], tuple[int, str, str]], cause: str = "") -> None:
        """Check that the run prints one line with the cause and changes neither the profile nor the log."""
        paths = (self.repo / PROFILE, self.log)
        before = [path.read_bytes() for path in paths]
        code, out, err = run()
        self.assertEqual((code, out), (1, ""))
        self.assertRegex(err, r"\Areport\.py: [^\n]+; [^\n]+\n\Z")
        self.assertIn(cause, err)
        self.assertEqual([path.read_bytes() for path in paths], before)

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
