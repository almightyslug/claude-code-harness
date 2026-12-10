"""profile_check.py: the source schema, the file reader and the shape check."""
from __future__ import annotations

import copy
import datetime
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import jsonschema

from tests.helpers import REPO, TOOLS

SCHEMA = REPO / "claude/skills/edge-cases/project-profile.schema.json"
FIXTURES = REPO / "tests/fixtures/profiles"
NAME_PATTERN = "^[a-z0-9][a-z0-9-]*$"
TOP_KEYS = ["schema", "verified_at", "name", "description", "languages",
            "zones", "people", "data", "components", "flows"]

VALID = {
    "schema": 2,
    "verified_at": "abcdef0",
    "name": "demo",
    "description": "A demo project.",
    "languages": ["en"],
    "zones": {"office": {"access": "private"}},
    "people": {"staff": {"zone": "office"}},
    "data": {"notes": {"class": "internal"}},
    "components": {"bot": {"kind": "service", "zone": "office"}},
    "flows": {"ask": {"from": "staff", "to": "bot", "auth": "token", "carries": ["notes"]}},
}
OBJECT_OF = {"zones": "office", "people": "staff", "data": "notes",
             "components": "bot", "flows": "ask"}


def load_tool():
    spec = importlib.util.spec_from_file_location("profile_check", TOOLS / "profile_check.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def valid() -> dict:
    return copy.deepcopy(VALID)


def with_zone_key(key, references: str = "office") -> dict:
    p = valid()
    p["zones"] = {key: p["zones"]["office"]}
    p["people"]["staff"]["zone"] = references
    p["components"]["bot"]["zone"] = references
    return p


class ProfileCheckTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pc = load_tool()
        cls.schema = json.loads(SCHEMA.read_text(encoding="utf-8"))

    def lines(self, profile: dict) -> list[str]:
        return self.pc.check_profile(profile, self.schema)

    def test_schema_is_draft_2020_12(self):
        jsonschema.Draft202012Validator.check_schema(self.schema)
        self.assertEqual(self.schema["$schema"], "https://json-schema.org/draft/2020-12/schema")

    def test_every_field_and_value_has_a_description(self):
        def described(node, where):
            text = node.get("description")
            self.assertTrue(isinstance(text, str) and text.strip(), where)

        described(self.schema, "top level")
        for key, node in self.schema["properties"].items():
            described(node, key)
        for name, node in self.schema["$defs"].items():
            for key, field in node.get("properties", {}).items():
                described(field, f"{name}.{key}")
            for entry in node.get("oneOf", []):
                described(entry, f"{name}={entry.get('const')}")

    def test_schema_defect_lines(self):
        def change(path, value):
            def apply(p):
                target = p
                for key in path[:-1]:
                    target = target[key]
                target[path[-1]] = value
                return p
            return apply

        def delete(path):
            def apply(p):
                target = p
                for key in path[:-1]:
                    target = target[key]
                del target[path[-1]]
                return p
            return apply

        rows = [
            ("unknown top key", change(["owner"], "x"), "profile: unknown key owner"),
            ("missing top key", delete(["languages"]), "profile: missing key languages"),
        ]
        for block, name in OBJECT_OF.items():
            rows.append((f"unknown key in {block}", change([block, name, "trust"], "x"),
                         f"{block}[{name}]: unknown key trust"))
        for block, field in [("zones", "access"), ("people", "zone"), ("data", "class"),
                             ("components", "kind"), ("flows", "from")]:
            name = OBJECT_OF[block]
            rows.append((f"missing {field}", delete([block, name, field]),
                         f"{block}[{name}]: missing key {field}"))
        rows += [
            ("access outside", change(["zones", "office", "access"], "public"),
             "zones[office]: access public is not one of local, private, internet"),
            ("class outside", change(["data", "notes", "class"], "secretive"),
             "data[notes]: class secretive is not one of public, internal, restricted, personal, secret"),
            ("kind outside", change(["components", "bot", "kind"], "store"),
             "components[bot]: kind store is not one of service, job, datastore, external, llm"),
            ("auth outside", change(["flows", "ask", "auth"], "basic"),
             "flows[ask]: auth basic is not one of none, token, signature, session"),
            ("keeps type", change(["components", "bot", "keeps"], "x"),
             "components[bot]: keeps must be a list of names"),
            ("carries type", change(["flows", "ask", "carries"], "x"),
             "flows[ask]: carries must be a list of names"),
            ("writes type", change(["flows", "ask", "writes"], "x"),
             "flows[ask]: writes must be a list of names"),
            ("transactional type", change(["components", "bot", "transactional"], "yes"),
             "components[bot]: transactional must be true or false"),
            ("description type", change(["zones", "office", "description"], 5),
             "zones[office]: description must be a text"),
            ("host type", change(["components", "bot", "host"], 5),
             "components[bot]: host must be a text"),
            ("path type", change(["flows", "ask", "path"], 5),
             "flows[ask]: path must be a text"),
            ("schedule type", change(["components", "bot", "schedule"], 5),
             "components[bot]: schedule must be a text"),
            ("before_start type", change(["components", "bot", "before_start"], "yes"),
             "components[bot]: before_start must be true or false"),
            ("block not a mapping", change(["zones"], []), "profile: zones must be a mapping"),
            ("object not a mapping", change(["zones", "office"], 5), "zones: office must be a mapping"),
            ("empty list", change(["flows", "ask", "writes"], []),
             "flows[ask]: writes must hold one or more names"),
            ("upper-case name", lambda p: with_zone_key("Office", "Office"),
             f"zones: name Office does not match {NAME_PATTERN}"),
            ("number name", lambda p: with_zone_key(1),
             f"zones: name 1 does not match {NAME_PATTERN}"),
            ("boolean name", lambda p: with_zone_key(True),
             f"zones: name True does not match {NAME_PATTERN}"),
            ("schema 3", change(["schema"], 3), "schema: 3 is not supported, use 2"),
            ("integer verified_at", change(["verified_at"], 1234567),
             "verified_at: must be a quoted string of 7 to 40 hexadecimal characters"),
            ("date verified_at", change(["verified_at"], datetime.date(2024, 1, 1)),
             "verified_at: must be a quoted string of 7 to 40 hexadecimal characters"),
            ("bad language", change(["languages"], ["RU"]),
             "languages: RU is not two lower-case letters"),
        ]
        for label, apply, expected in rows:
            with self.subTest(label):
                self.assertEqual(self.lines(apply(valid())), [expected])

    def test_optional_host_and_path(self):
        p = valid()
        p["components"]["bot"]["host"] = "api.example.com"
        p["flows"]["ask"]["path"] = "/ask"
        self.assertEqual(self.lines(p), [])

    def test_optional_job_schedule_and_before_start(self):
        p = valid()
        p["components"]["bot"] = {"kind": "job", "zone": "office",
                                  "schedule": "0 3 * * *", "before_start": True}
        self.assertEqual(self.lines(p), [])

    def test_content_rule_lines(self):
        def edit(fn):
            def apply(p):
                fn(p)
                return p
            return apply

        def base(p):
            p["zones"]["web"] = {"access": "internet"}
            p["components"]["db"] = {"kind": "datastore", "zone": "office", "transactional": True}
            p["components"]["site"] = {"kind": "service", "zone": "web"}
            return p

        rows = [
            ("missing zone", edit(lambda p: p["components"]["bot"].update(zone="moon")),
             "components[bot]: zone moon is not defined"),
            ("missing zone of people", edit(lambda p: p["people"]["staff"].update(zone="moon")),
             "people[staff]: zone moon is not defined"),
            ("missing data in keeps",
             edit(lambda p: p["components"].update(db={"kind": "datastore", "zone": "office",
                                                        "transactional": True, "keeps": ["ghost"]})),
             "components[db]: keeps ghost is not defined"),
            ("missing data in carries", edit(lambda p: p["flows"]["ask"].update(carries=["ghost"])),
             "flows[ask]: carries ghost is not defined"),
            ("missing datastore", edit(lambda p: p["flows"]["ask"].update(writes=["ghost"])),
             "flows[ask]: writes ghost is not defined"),
            ("missing starter", edit(lambda p: p["flows"]["ask"].update({"from": "ghost"})),
             "flows[ask]: from ghost is not defined"),
            ("missing target", edit(lambda p: p["flows"]["ask"].update(to="ghost")),
             "flows[ask]: to ghost is not defined"),
            ("writes a service", edit(lambda p: p["flows"]["ask"].update(writes=["bot"])),
             "flows[ask]: writes bot is not a datastore"),
            ("target is a datastore", edit(lambda p: p["flows"]["ask"].update(to="db")),
             "flows[ask]: to db is a datastore"),
            ("starter is a datastore", edit(lambda p: p["flows"]["ask"].update({"from": "db"})),
             "flows[ask]: from db is a datastore"),
            ("one name in two blocks",
             edit(lambda p: p["people"].update(bot={"zone": "office"})),
             "people[bot]: the name is also a component"),
            ("datastore without transactional", edit(lambda p: p["components"]["db"].pop("transactional")),
             "components[db]: missing key transactional"),
            ("service with keeps", edit(lambda p: p["components"]["bot"].update(keeps=["notes"])),
             "components[bot]: keeps is permitted only for a datastore"),
            ("service with transactional",
             edit(lambda p: p["components"]["bot"].update(transactional=True)),
             "components[bot]: transactional is permitted only for a datastore"),
            ("people to people",
             edit(lambda p: (p["people"].update(guest={"zone": "office"}),
                             p["flows"]["ask"].update(to="guest"))),
             "flows[ask]: from and to are both groups of people"),
            ("internet starter, no auth",
             edit(lambda p: p["flows"].update(ask={"from": "site", "to": "bot"})),
             "flows[ask]: missing key auth (the flow is open to the internet)"),
            ("private starter, internet target, no auth",
             edit(lambda p: p["flows"].update(ask={"from": "bot", "to": "site"})),
             "flows[ask]: missing key auth (the flow is open to the internet)"),
            ("internet people starter, no auth",
             edit(lambda p: (p["people"].update(guest={"zone": "web"}),
                             p["flows"].update(ask={"from": "guest", "to": "bot"}))),
             "flows[ask]: missing key auth (the flow is open to the internet)"),
            ("undefined starter zone, rule 1 only",
             edit(lambda p: (p["components"]["bot"].update(zone="moon"),
                             p["flows"].update(ask={"from": "bot", "to": "staff"}))),
             "components[bot]: zone moon is not defined"),
            ("rule 1 and internet, rule 1 only",
             edit(lambda p: p["flows"].update(ask={"from": "site", "to": "ghost"})),
             "flows[ask]: to ghost is not defined"),
        ]
        for label, apply, expected in rows:
            with self.subTest(label):
                self.assertEqual(self.lines(apply(base(valid()))), [expected])

        no_line = [
            ("internet starter, auth none",
             lambda p: p["flows"].update(ask={"from": "site", "to": "bot", "auth": "none"})),
            ("private starter, internet target, token",
             lambda p: p["flows"].update(ask={"from": "bot", "to": "site", "auth": "token"})),
            ("private ends, no auth",
             lambda p: p["flows"].update(ask={"from": "staff", "to": "bot"})),
        ]
        for label, apply in no_line:
            with self.subTest(label):
                p = base(valid())
                apply(p)
                self.assertEqual(self.lines(p), [])

    def test_open_to_internet_and_access_of(self):
        p = valid()
        p["zones"]["web"] = {"access": "internet"}
        p["components"]["site"] = {"kind": "service", "zone": "web"}
        p["components"]["lost"] = {"kind": "service", "zone": "moon"}
        self.assertEqual(self.pc.access_of(p, "staff"), "private")
        self.assertEqual(self.pc.access_of(p, "site"), "internet")
        for name in ("lost", "ghost"):
            self.assertIsNone(self.pc.access_of(p, name))
        self.assertTrue(self.pc.open_to_internet(p, {"from": "bot", "to": "site"}))
        self.assertFalse(self.pc.open_to_internet(p, {"from": "bot", "to": "lost"}))

    def test_empty_mapping_gives_missing_keys(self):
        self.assertEqual(self.lines({}), [f"profile: missing key {k}" for k in TOP_KEYS])

    def test_old_format(self):
        for profile in ({"schema": 1}, {"inputs": []}):
            with self.subTest(profile):
                self.assertEqual(self.lines(profile), [self.pc.OLD_FORMAT_LINE])

    def test_load_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "project-profile.yaml"

            path.write_bytes(b"a" * (self.pc.MAX_BYTES + 1))
            self.assertEqual(self.pc.load_profile(path), ({}, [f"{path}: larger than 1 MB"]))

            path.write_text("a: [\n")
            profile, defects = self.pc.load_profile(path)
            self.assertEqual(profile, {})
            self.assertEqual(len(defects), 1)
            self.assertTrue(defects[0].startswith(f"{path}: cannot read: "), defects)

            for text, expected in [
                ("- a\n", f"{path}: must be a mapping"),
                ("a: 1\na: 2\n", f"{path}: key a occurs two times"),
                ("z:\n  b: 1\n  b: 2\n", f"{path}: key b occurs two times"),
            ]:
                with self.subTest(text):
                    path.write_text(text)
                    self.assertEqual(self.pc.load_profile(path), ({}, [expected]))

            path.write_text("")
            self.assertEqual(self.pc.load_profile(path), ({}, []))

    def test_fixtures_pass_the_schema(self):
        paths = sorted(FIXTURES.glob("*.yaml"))
        self.assertEqual([p.name for p in paths], ["full.yaml", "harness.yaml"])
        for path in paths:
            with self.subTest(path.name):
                profile, defects = self.pc.load_profile(path)
                self.assertEqual((defects, self.lines(profile)), ([], []))

    def test_missing_library_line(self):
        for fakes, package in [(["jsonschema"], "jsonschema"), (["yaml", "jsonschema"], "pyyaml")]:
            with self.subTest(package), tempfile.TemporaryDirectory() as tmp:
                for fake in fakes:
                    (Path(tmp) / f"{fake}.py").write_text('raise ImportError("no")\n')
                env = {**os.environ, "PYTHONPATH": tmp, "PYTHONDONTWRITEBYTECODE": "1"}
                r = subprocess.run(
                    [sys.executable, "-c",
                     "import profile_check, sys; print(profile_check.missing_library())"],
                    cwd=TOOLS, env=env, capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(
                    r.stdout.strip(),
                    f"profile check needs the Python package {package}; "
                    f"run: python3 -m pip install {package}")


if __name__ == "__main__":
    unittest.main()
