"""profile_check.py: the source schema, the file reader and the shape check."""
from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

from tests.helpers import REPO, TOOLS

sys.path.insert(0, str(TOOLS))
import profile_check  # noqa: E402

SCHEMA = REPO / "claude/skills/project-profile/project-profile.schema.json"

VALID = {
    "schema": 2,
    "name": "demo",
    "description": "A demo project.",
    "languages": ["en"],
    "zones": {"office": {"access": "private"}},
    "people": {"staff": {"zone": "office"}},
    "data": {"notes": {"class": "internal"}},
    "components": {"bot": {"kind": "service", "zone": "office"}},
    "flows": {"ask": {"from": "staff", "to": "bot", "auth": "token", "carries": ["notes"]}},
}


class ProfileCheckTest(unittest.TestCase):
    def lines(self, profile: dict) -> list[str]:
        return profile_check.check_profile(profile, json.loads(SCHEMA.read_text(encoding="utf-8")))

    def test_schema_defect_lines(self):
        def upper_case_zone(p):
            p["zones"] = {"Office": p["zones"]["office"]}
            p["people"]["staff"]["zone"] = p["components"]["bot"]["zone"] = "Office"

        rows = [
            ("unknown key", lambda p: p["zones"]["office"].update(trust="x"), "zones[office]: unknown key trust"),
            ("missing key", lambda p: p["people"]["staff"].pop("zone"), "people[staff]: missing key zone"),
            ("value outside", lambda p: p["zones"]["office"].update(access="public"),
             "zones[office]: access public is not one of local, private, internet"),
            ("keeps type", lambda p: p["components"]["bot"].update(keeps="x"),
             "components[bot]: keeps must be a list of names"),
            ("input_by type", lambda p: p["components"]["bot"].update(input_by="authors"),
             "components[bot]: input_by must be a list of names"),
            ("empty list", lambda p: p["flows"]["ask"].update(writes=[]),
             "flows[ask]: writes must hold one or more names"),
            ("upper-case name", upper_case_zone, "zones: name Office does not match ^[a-z0-9][a-z0-9-]*$"),
            ("schema 3", lambda p: p.update(schema=3), "schema: 3 is not supported, use 2"),
        ]
        for label, edit, expected in rows:
            with self.subTest(label):
                profile = copy.deepcopy(VALID)
                edit(profile)
                self.assertEqual(self.lines(profile), [expected])

    def test_content_rule_lines(self):
        rows = [
            ("missing zone", lambda p: p["components"]["bot"].update(zone="moon"),
             ["components[bot]: zone moon is not defined"]),
            ("missing data in carries", lambda p: p["flows"]["ask"].update(carries=["ghost"]),
             ["flows[ask]: carries ghost is not defined"]),
            ("writes a service", lambda p: p["flows"]["ask"].update(writes=["bot"]),
             ["flows[ask]: writes bot is not a datastore"]),
            ("target is a datastore", lambda p: p["flows"]["ask"].update(to="db"), ["flows[ask]: to db is a datastore"]),
            ("one name in two blocks", lambda p: p["people"].update(bot={"zone": "office"}),
             ["people[bot]: the name is also a component"]),
            ("service with keeps", lambda p: p["components"]["bot"].update(keeps=["notes"]),
             ["components[bot]: keeps is permitted only for a datastore"]),
            ("people to people",
             lambda p: (p["people"].update(guest={"zone": "office"}), p["flows"]["ask"].update(to="guest")),
             ["flows[ask]: from and to are both groups of people"]),
            ("datastore without transactional", lambda p: p["components"]["db"].pop("transactional"), []),
            ("internet starter, no auth", lambda p: p["flows"].update(ask={"from": "site", "to": "bot"}), []),
        ]
        for label, edit, expected in rows:
            with self.subTest(label):
                profile = copy.deepcopy(VALID)
                profile["zones"]["web"] = {"access": "internet"}
                profile["components"]["db"] = {"kind": "datastore", "zone": "office", "transactional": True}
                profile["components"]["site"] = {"kind": "service", "zone": "web"}
                edit(profile)
                self.assertEqual(self.lines(profile), expected)

    def test_load_profile_refuses_a_bad_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "project-profile.yaml"
            for text, start in [
                ("a: [\n", "cannot read: line 2: "),
                ("- a\n", "must be a mapping"),
                ("a: 1\na: 2\n", "key a occurs two times"),
            ]:
                with self.subTest(text):
                    path.write_text(text)
                    profile, defects = profile_check.load_profile(path)
                    self.assertEqual((profile, len(defects)), ({}, 1))
                    self.assertTrue(defects[0].startswith(f"{path}: {start}"), defects)


if __name__ == "__main__":
    unittest.main()
