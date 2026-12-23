"""The facts of the profile that rate a security finding."""
from __future__ import annotations

import json
import unittest

import jsonschema
import yaml

from tests.helpers import REPO

SCHEMA_PATH = REPO / "claude/skills/project-profile/project-profile.schema.json"
SCHEMA = json.loads(SCHEMA_PATH.read_text())
PAGE = REPO / "claude/skills/project-profile/profile-format.md"
PROFILE = yaml.safe_load((REPO / "project-profile.yaml").read_text())

GUARDS_TEXT = (
    "The guards of the hooks catch mistakes of an agent. They are no boundary "
    "against an agent that wants to pass them, because an agent can write the "
    "same file with a script."
)
RUNS_TEXT = (
    "A stage session runs commands and changes files of the repository by "
    "design, inside the sandbox."
)


def sample(data_fields: dict, component_fields: dict) -> dict:
    return {
        "schema": 2,
        "name": "demo",
        "description": "A demo project.",
        "languages": ["en"],
        "zones": {"office": {"access": "private"}},
        "people": {"staff": {"zone": "office"}},
        "data": {"d": {"class": "secret", **data_fields}},
        "components": {"c": {"kind": "job", "zone": "office", **component_fields}},
        "flows": {"f": {"from": "staff", "to": "c"}},
    }


def errors(profile: dict) -> list:
    return list(jsonschema.Draft202012Validator(SCHEMA).iter_errors(profile))


class ProfileFactsTest(unittest.TestCase):
    def test_fields_are_checked(self):
        rows = [
            ({}, {}, True),
            ({"gives": "Read all orders until the key is changed."}, {"input_by": []}, True),
            ({}, {"input_by": ["authors of web pages"],
                  "accepted": {"runs-code": "It runs code by design."}}, True),
            ({"gives": ""}, {}, False),
            ({}, {"input_by": "authors"}, False),
            ({}, {"input_by": [""]}, False),
            ({}, {"accepted": ["runs-code"]}, False),
            ({}, {"accepted": {"Runs Code": "text"}}, False),
            ({}, {"accepted": {"runs-code": ""}}, False),
        ]
        for data_fields, component_fields, valid in rows:
            with self.subTest(data=data_fields, component=component_fields):
                self.assertEqual(errors(sample(data_fields, component_fields)) == [], valid)

    def test_both_schema_files_are_equal(self):
        copy = REPO / "project-profile.schema.json"
        self.assertEqual(copy.read_bytes(), SCHEMA_PATH.read_bytes())

    def test_reference_page_names_the_fields(self):
        page = PAGE.read_text()
        for name in ("gives", "input_by", "accepted"):
            self.assertIn(f"`{name}`", page)

    def test_harness_profile_has_all_facts(self):
        self.assertEqual(errors(PROFILE), [])
        for name, item in PROFILE["data"].items():
            self.assertIn("gives", item, name)
        for name, component in PROFILE["components"].items():
            if component["kind"] not in ("external", "datastore"):
                self.assertIn("input_by", component, name)
        self.assertEqual(PROFILE["components"]["hooks"]["accepted"],
                         {"guards-catch-mistakes": GUARDS_TEXT})
        self.assertEqual(PROFILE["components"]["stage-session"]["accepted"],
                         {"runs-commands": RUNS_TEXT})
        self.assertEqual(PROFILE["components"]["repo-files"].get("keeps"), ["unfixed-findings"])
        self.assertEqual(PROFILE["data"]["unfixed-findings"]["class"], "restricted")
        self.assertEqual(PROFILE["components"]["threat-model"]["kind"], "job")
        self.assertEqual(PROFILE["flows"]["stage-threat-model"]["to"], "threat-model")
        self.assertEqual(PROFILE["flows"]["run-threat-model"]["from"], "developer")


if __name__ == "__main__":
    unittest.main()
