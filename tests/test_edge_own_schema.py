"""edge-questions.py: each project checks its profile against its own schema."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.helpers import REPO, TOOLS, git_repo
from tests.profile_helpers import PROFILE_TEXT, commit_file, git

TOOL = TOOLS / "edge-questions.py"
SOURCE = REPO / "claude" / "skills" / "project-profile" / "project-profile.schema.json"
SCHEMA_NAME = "project-profile.schema.json"
MISSING_LINE = (f"{SCHEMA_NAME} is missing; to start from the harness schema, run: "
                "python3 ~/.claude/tools/edge-questions.py schema {repo}")
NOTE = "note: profile: no {0}; the threat model does not know it"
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


def run_tool(*args):
    return subprocess.run([sys.executable, str(TOOL), *args], capture_output=True, text=True)


def schema_with_schedule() -> dict:
    schema = json.loads(SOURCE.read_text())
    schema["$defs"]["component"]["properties"]["schedule"] = {
        "type": "string", "description": "For a job: a cron expression in UTC."}
    return schema


class OwnSchemaTest(unittest.TestCase):
    def setUp(self):
        self.repo = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)
        git_repo(self.repo)
        self.profile = self.repo / "project-profile.yaml"
        self.schema = self.repo / SCHEMA_NAME

    def committed(self, profile_text: str, schema_text: str) -> None:
        self.schema.write_text(schema_text)
        git(self.repo, "add", SCHEMA_NAME)
        commit_file(self.repo, "project-profile.yaml", profile_text)

    def assert_lines(self, expected_code: int, check) -> None:
        cp = run_tool("validate", str(self.profile))
        self.assertEqual(cp.returncode, expected_code, cp.stdout + cp.stderr)
        self.assertNotIn("Traceback", cp.stderr)
        check(cp.stdout.splitlines())

    def test_own_field_passes(self):
        self.committed(JOB_PROFILE, json.dumps(schema_with_schedule()))
        self.assert_lines(0, lambda lines: self.assertEqual(lines, []))

    def test_other_structure_names_the_missing_blocks(self):
        self.committed(OTHER_PROFILE, json.dumps(OTHER_SCHEMA))
        blocks = ("zones", "people", "data", "components", "flows")
        self.assert_lines(0, lambda lines: self.assertEqual(lines, [NOTE.format(b) for b in blocks]))

    def test_missing_optional_fields_inside_objects(self):
        schema = json.loads(SOURCE.read_text())
        for definition in schema["$defs"].values():
            definition.pop("required", None)
        profile = PROFILE_TEXT.replace("zones: {}\npeople: {}\ndata: {}\ncomponents: {}\nflows: {}\n", (
            "zones: {office: {}}\npeople: {staff: {}}\ndata: {notes: {}}\n"
            "components: {db: {kind: datastore}, bot: {}}\n"
            "flows: {ask: {from: staff}, read: {from: staff, to: bot, carries: [notes], writes: [db]}}\n"))
        self.committed(profile, json.dumps(schema))
        gaps = [
            "zones[office]: no access", "people[staff]: no zone", "data[notes]: no class",
            "components[db]: no zone",
            "components[bot]: no zone", "components[bot]: no kind", "flows[ask]: no to",
        ]

        def check(lines):
            self.assertEqual([line.split(";")[0] for line in lines], [f"note: {gap}" for gap in gaps])
        self.assert_lines(0, check)

    def test_profile_does_not_match_its_schema(self):
        self.committed(OTHER_PROFILE.replace("8080", '"x"') + "owner: me\n", json.dumps(OTHER_SCHEMA))
        self.assert_lines(1, lambda lines: self.assertEqual(
            lines, ["profile: unknown key owner", "services.api.port: 'x' is not of type 'integer'"]))

    def test_missing_schema(self):
        self.committed(PROFILE_TEXT, "{}")
        self.schema.unlink()
        self.assert_lines(1, lambda lines: self.assertEqual(lines, [MISSING_LINE.format(repo=self.repo)]))

    def test_broken_schema(self):
        cases = {
            "not a schema": json.dumps({"type": "objekt"}),
            "unresolvable reference": json.dumps({"properties": {"name": {"$ref": "#/$defs/nope"}}}),
        }
        for label, text in cases.items():
            with self.subTest(label):
                self.committed(PROFILE_TEXT, text)

                def check(lines):
                    self.assertTrue(lines)
                    self.assertTrue(all(line.startswith(f"{SCHEMA_NAME}: ") for line in lines), lines)
                self.assert_lines(1, check)

    def test_schema_command_writes_only_a_missing_schema(self):
        cp = run_tool("schema", str(self.repo))
        self.assertEqual((cp.returncode, cp.stdout, cp.stderr), (0, "", ""))
        self.assertEqual(self.schema.read_bytes(), SOURCE.read_bytes())
        own = json.dumps(OTHER_SCHEMA).encode()
        self.schema.write_bytes(own)
        cp = run_tool("schema", str(self.repo))
        self.assertEqual(cp.returncode, 0, cp.stdout + cp.stderr)
        self.assertEqual(self.schema.read_bytes(), own)

    def test_missing_library_gives_the_install_line(self):
        (self.repo / "yaml.py").write_text('raise ImportError("no yaml")\n')
        cp = subprocess.run([sys.executable, str(TOOL), "validate", str(self.profile)], capture_output=True, text=True,
                            env={**os.environ, "PYTHONPATH": str(self.repo)})
        self.assertEqual((cp.returncode, cp.stderr.strip()), (
            2, "profile check needs the Python package pyyaml; run: python3 -m pip install pyyaml"))


if __name__ == "__main__":
    unittest.main()
