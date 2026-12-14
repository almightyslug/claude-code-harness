"""edge-questions.py: each project checks its profile against its own schema."""
from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

from tests.helpers import REPO, TOOLS
from tests.test_edge_copy import RepoCase
from tests.test_edge_freshness import PROFILE_TEXT, commit_file, git

TOOL = TOOLS / "edge-questions.py"
SOURCE = REPO / "claude" / "skills" / "edge-cases" / "project-profile.schema.json"
SCHEMA_NAME = "project-profile.schema.json"
MISSING_LINE = (f"{SCHEMA_NAME} is missing; to start from the harness schema, run: "
                "python3 ~/.claude/tools/edge-questions.py schema {repo}")
NOTE = "note: profile: no {0}; the edge-case questions that need {0} are not asked"
JOB_PROFILE = PROFILE_TEXT.replace(
    "zones: {}", "zones: {office: {access: local}}").replace(
    "components: {}", "components: {nightly: {kind: job, zone: office, schedule: '0 3 * * *'}}")
OTHER_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": ["schema", "verified_at", "services"],
    "properties": {
        "schema": {"const": 2},
        "verified_at": {"type": "string"},
        "services": {"type": "object", "additionalProperties": {
            "type": "object", "required": ["port"], "properties": {"port": {"type": "integer"}}}},
    },
}
OTHER_PROFILE = 'schema: 2\nverified_at: "abcdef0"\nservices: {api: {port: 8080}}\n'
NO_FLOWS_PROFILE = PROFILE_TEXT.replace("flows: {}\n", "")


def run_tool(*args):
    return subprocess.run([sys.executable, str(TOOL), *args], capture_output=True, text=True)


def schema_without_required_flows() -> dict:
    schema = json.loads(SOURCE.read_text())
    schema["required"].remove("flows")
    return schema


def schema_with_schedule() -> dict:
    schema = json.loads(SOURCE.read_text())
    schema["$defs"]["component"]["properties"]["schedule"] = {
        "type": "string", "description": "For a job: a cron expression in UTC."}
    return schema


class OwnSchemaTest(RepoCase):
    def setUp(self):
        super().setUp()
        self.schema = self.copy

    def stamped(self, profile_text: str, schema_text: str) -> None:
        self.schema.write_text(schema_text)
        git(self.repo, "add", SCHEMA_NAME)
        commit_file(self.repo, "project-profile.yaml", profile_text)
        self.assertEqual(run_tool("stamp", str(self.repo)).returncode, 0)
        git(self.repo, "commit", "-q", "-am", "stamp")

    def assert_lines(self, expected_code: int, check, names=("validate", "stale", "select")) -> None:
        for name in names:
            with self.subTest(name):
                cp = run_tool(*self.commands()[name])
                self.assertEqual(cp.returncode, expected_code, cp.stdout + cp.stderr)
                self.assertNotIn("Traceback", cp.stderr)
                check(cp.stdout.splitlines())

    def test_own_field_passes(self):
        self.stamped(JOB_PROFILE, json.dumps(schema_with_schedule()))
        self.assert_lines(0, lambda lines: self.assertEqual(lines, []))

    def test_missing_optional_field_passes(self):
        self.stamped(JOB_PROFILE.replace(", schedule: '0 3 * * *'", ""), json.dumps(schema_with_schedule()))
        self.assert_lines(0, lambda lines: self.assertEqual(lines, []))

    def test_own_field_with_a_wrong_value(self):
        self.stamped(JOB_PROFILE.replace("'0 3 * * *'", "5"), json.dumps(schema_with_schedule()))
        self.assert_lines(1, lambda lines: self.assertEqual(
            lines, ["components[nightly]: schedule must be a text"]))

    def test_missing_required_field_names_it(self):
        self.stamped(OTHER_PROFILE.replace("{port: 8080}", "{}"), json.dumps(OTHER_SCHEMA))
        self.assert_lines(1, lambda lines: self.assertEqual(lines, ["services.api: missing key port"]))

    def test_missing_optional_block_is_named_by_the_tools(self):
        self.stamped(NO_FLOWS_PROFILE, json.dumps(schema_without_required_flows()))
        self.assert_lines(0, lambda lines: self.assertEqual(lines, [NOTE.format("flows")]),
                          names=("validate", "select"))
        self.assert_lines(0, lambda lines: self.assertEqual(lines, []), names=("stale",))
        self.assertEqual(json.loads(self.out.read_text())["gaps"], [NOTE.format("flows")[len("note: "):]])

    def test_other_structure_names_the_missing_blocks(self):
        self.stamped(OTHER_PROFILE, json.dumps(OTHER_SCHEMA))
        blocks = ("zones", "people", "data", "components", "flows", "languages")
        self.assert_lines(0, lambda lines: self.assertEqual(lines, [NOTE.format(b) for b in blocks]),
                          names=("validate", "select"))
        self.assert_lines(0, lambda lines: self.assertEqual(lines, []), names=("stale",))

    def test_missing_optional_fields_inside_objects(self):
        schema = json.loads(SOURCE.read_text())
        for definition in schema["$defs"].values():
            definition.pop("required", None)
        profile = PROFILE_TEXT.replace("zones: {}\npeople: {}\ndata: {}\ncomponents: {}\nflows: {}\n", (
            "zones: {office: {}}\npeople: {staff: {}}\ndata: {notes: {}}\n"
            "components: {db: {kind: datastore}, bot: {}}\n"
            "flows: {ask: {from: staff}, read: {from: staff, to: bot, carries: [notes], writes: [db]}}\n"))
        self.stamped(profile, json.dumps(schema))
        self.inputs.write_text("flows:\n  ask: {from: staff}\n  read: {from: staff, to: bot, writes: [db]}\n")
        gaps = [
            "zones[office]: no access", "people[staff]: no zone", "data[notes]: no class",
            "components[db]: no zone", "components[db]: no transactional",
            "components[bot]: no zone", "components[bot]: no kind", "flows[ask]: no to",
        ]

        def check(lines):
            self.assertEqual([line.split(";")[0] for line in lines], [f"note: {gap}" for gap in gaps])
        self.assert_lines(0, check, names=("validate", "select"))
        questions = json.loads(self.out.read_text())["questions"]
        self.assertTrue(questions)
        self.assertFalse([q for q in questions if q.get("flow") == "ask"])

    def test_entry_of_another_shape_is_a_note(self):
        schema = json.loads(SOURCE.read_text())
        schema["properties"]["data"]["additionalProperties"] = {}
        profile = PROFILE_TEXT.replace("data: {}\ncomponents: {}", (
            "data: {notes: 5}\n"
            "components: {db: {kind: datastore, zone: office, transactional: true, keeps: [notes]}}"
        )).replace("zones: {}", "zones: {office: {access: local}}")
        self.stamped(profile, json.dumps(schema))
        self.assert_lines(0, lambda lines: self.assertEqual(lines, [
            "note: data[notes]: 5 is not of type 'object'; the edge-case questions leave data[notes] out"]),
            names=("validate", "select"))

    def test_missing_verified_at_is_named(self):
        schema = json.loads(SOURCE.read_text())
        schema["required"].remove("verified_at")
        self.stamped(PROFILE_TEXT, json.dumps(schema))
        self.profile.write_text(PROFILE_TEXT.replace('verified_at: "abcdef0"  # last checked commit\n', ""))
        self.assert_lines(0, lambda lines: self.assertEqual(lines, []), names=("validate",))
        self.assert_lines(1, lambda lines: self.assertEqual(lines, [
            "verified_at: missing; the freshness of the profile is not checked; "
            f"run: python3 ~/.claude/tools/edge-questions.py stamp {self.repo}"]), names=("stale", "select"))

    def test_profile_does_not_match_its_schema(self):
        self.stamped(OTHER_PROFILE.replace("8080", '"x"') + "owner: me\n", json.dumps(OTHER_SCHEMA))
        self.assert_lines(1, lambda lines: self.assertEqual(
            lines, ["profile: unknown key owner", "services.api.port: 'x' is not of type 'integer'"]))

    def test_missing_schema(self):
        self.stamped(PROFILE_TEXT, "{}")
        self.schema.unlink()
        self.assert_lines(1, lambda lines: self.assertEqual(lines, [MISSING_LINE.format(repo=self.repo)]))

    def test_broken_schema(self):
        cases = {
            "not JSON": "{",
            "not a schema": json.dumps({"type": "objekt"}),
            "unresolvable reference": json.dumps({"properties": {"name": {"$ref": "#/$defs/nope"}}}),
            "invalid pattern": json.dumps({"properties": {"name": {"pattern": "("}}}),
            "endless reference": json.dumps({"$ref": "#"}),
            "type is no name": json.dumps({"type": "bogus"}),
            "required is no list": json.dumps({"required": 5}),
            "properties is no mapping": json.dumps({"properties": 5}),
        }
        for label, text in cases.items():
            with self.subTest(label):
                self.stamped(PROFILE_TEXT, text)

                def check(lines):
                    self.assertTrue(lines)
                    self.assertTrue(all(line.startswith(f"{SCHEMA_NAME}: ") for line in lines), lines)
                self.assert_lines(1, check)

    def test_schema_command_keeps_an_existing_schema(self):
        own = json.dumps(OTHER_SCHEMA).encode()
        self.schema.write_bytes(own)
        for _ in range(2):
            cp = run_tool("schema", str(self.repo))
            self.assertEqual(cp.returncode, 0, cp.stdout + cp.stderr)
            self.assertEqual(self.schema.read_bytes(), own)
        self.assertEqual(cp.stdout.splitlines(),
                         [f"{self.schema} exists; it belongs to the project and stays unchanged"])


if __name__ == "__main__":
    unittest.main()
