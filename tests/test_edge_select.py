"""edge-questions.py: question catalog and select."""
from __future__ import annotations

import copy
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.helpers import REPO, git_repo
from tests.test_edge_freshness import COPY_NAME, commit_file, git, write_schema_copy
from tests.test_edge_profile import OLD_FORMAT_LINE, load_tool

TOOL = REPO / "claude" / "tools" / "edge-questions.py"
CATALOG = REPO / "claude" / "skills" / "edge-cases" / "catalog.yaml"
SCHEMA = REPO / "claude" / "skills" / "edge-cases" / "project-profile.schema.json"


def base_profile():
    return {
        "schema": 2,
        "verified_at": "abcdef0",
        "name": "demo",
        "description": "A test project.",
        "languages": ["ru"],
        "zones": {
            "laptop": {"access": "local"},
            "office": {"access": "private"},
            "cloud": {"access": "internet"},
        },
        "people": {"clients": {"zone": "cloud"}},
        "data": {
            "identity": {"class": "personal"},
            "health": {"class": "restricted"},
            "tokens": {"class": "secret"},
        },
        "components": {
            "bot": {"kind": "service", "zone": "cloud"},
            "worker": {"kind": "service", "zone": "office"},
            "cli": {"kind": "job", "zone": "laptop"},
            "db": {"kind": "datastore", "zone": "cloud", "transactional": True},
            "files": {"kind": "datastore", "zone": "cloud", "transactional": False},
            "payments": {"kind": "external", "zone": "cloud"},
            "model": {"kind": "llm", "zone": "cloud"},
        },
        "flows": {},
    }


def flow(start, end, **keys):
    return {"from": start, "to": end, **keys}


def build(change, design):
    """Return the base profile with each object of change put in by name, and a copy of the design."""
    profile = base_profile()
    for key, value in copy.deepcopy(change).items():
        if isinstance(value, dict):
            profile[key].update(value)
        else:
            profile[key] = value
    return profile, copy.deepcopy(design)


LAPTOP_PRIVATE = {"zones": {"laptop": {"access": "private"}}}
STAFF = {"people": {"staff": {"zone": "office"}}}
OWNER = {"people": {"owner": {"zone": "laptop"}}}


def design_flow(start, end, **keys):
    return {"flows": {"booking": flow(start, end, **keys)}}


# label, entries, profile change, design, expected (id, weight) pairs
ENTRY_ROWS = [
    ("repeat", ["repeat"], {}, design_flow("clients", "bot", auth="session", writes=["db"]),
     [("repeat:booking", "critical")]),
    ("repeat read only", ["repeat"], {}, design_flow("clients", "bot", auth="session"), []),
    ("repeat private starter", ["repeat"], LAPTOP_PRIVATE, design_flow("cli", "worker", writes=["db"]),
     [("repeat:booking", "critical")]),
    ("repeat local starter", ["repeat"], {}, design_flow("cli", "worker", writes=["db"]),
     [("repeat:booking", "ordinary")]),
    ("race", ["race"], {"flows": {"admin": flow("clients", "bot", auth="session", writes=["db"])}},
     design_flow("clients", "bot", auth="session", writes=["db"]), [("race:booking", "critical")]),
    ("race alone", ["race"], {}, design_flow("clients", "bot", auth="session", writes=["db"]), []),
    ("order", ["order"], {}, design_flow("clients", "bot", auth="session", writes=["db"]),
     [("order:booking", "ordinary")]),
    ("order read only", ["order"], {}, design_flow("clients", "bot", auth="session"), []),
    ("external to a service", ["external"], {}, design_flow("cli", "worker"), []),
    ("interrupt read only", ["interrupt"], {}, design_flow("clients", "bot", auth="session"), []),
    ("pd process public data", ["pd-process"], {"data": {"schedule": {"class": "public"}}},
     design_flow("clients", "bot", auth="session", carries=["schedule"]), []),
    ("content local", ["content"], {}, design_flow("cli", "worker"), [("content:booking", "ordinary")]),
    ("content internet", ["content"], {}, design_flow("clients", "bot", auth="session"),
     [("content:booking", "critical")]),
    ("content private to internet", ["content"], {}, design_flow("worker", "payments", auth="token"),
     [("content:booking", "critical")]),
    ("external read", ["external"], LAPTOP_PRIVATE, design_flow("cli", "payments", auth="token"),
     [("external:booking", "ordinary")]),
    ("external write", ["external"], LAPTOP_PRIVATE,
     design_flow("cli", "payments", auth="token", writes=["db"]), [("external:booking", "critical")]),
    ("external feeder writes", ["external"],
     {**LAPTOP_PRIVATE, "flows": {"feed": flow("cli", "worker", writes=["db"])}},
     design_flow("worker", "payments", auth="token"), [("external:booking", "critical")]),
    ("llm answer", ["llm-answer"], {}, design_flow("bot", "model", auth="token"),
     [("llm-answer:booking", "critical")]),
    ("llm answer to external", ["llm-answer"], {}, design_flow("bot", "payments", auth="token"), []),
    ("interrupt", ["interrupt"], {}, design_flow("clients", "bot", auth="session", writes=["db"]),
     [("interrupt:booking", "ordinary")]),
    ("interrupt not transactional", ["interrupt"], {},
     design_flow("clients", "bot", auth="session", writes=["files"]), [("interrupt:booking", "critical")]),
    ("interrupt two datastores", ["interrupt"],
     {"components": {"files": {"kind": "datastore", "zone": "cloud", "transactional": True}}},
     design_flow("clients", "bot", auth="session", writes=["db", "files"]),
     [("interrupt:booking", "critical")]),
    ("interrupt write and external", ["interrupt"], {},
     design_flow("bot", "payments", auth="token", writes=["db"]), [("interrupt:booking", "critical")]),
    ("who", ["who"], STAFF, design_flow("clients", "bot", auth="session"), [("who:booking", "critical")]),
    ("who one group", ["who"], {}, design_flow("clients", "bot", auth="session"), []),
    ("who from a component", ["who"], STAFF, design_flow("bot", "payments", auth="token"), []),
    ("sees", ["sees"], {}, design_flow("clients", "bot", auth="session"), [("sees:booking", "ordinary")]),
    ("sees from a component", ["sees"], {}, design_flow("bot", "payments", auth="token"), []),
    ("pd process personal", ["pd-process"], {},
     design_flow("clients", "bot", auth="session", carries=["identity"]),
     [("pd-process:booking", "critical")]),
    ("pd process restricted", ["pd-process"], {},
     design_flow("clients", "bot", auth="session", carries=["health"]),
     [("pd-process:booking", "critical")]),
    ("local people to internet service", ["content", "repeat", "interrupt"], OWNER,
     design_flow("owner", "bot", auth="token", writes=["files"]),
     [("content:booking", "critical"), ("interrupt:booking", "critical"), ("repeat:booking", "critical")]),
    ("local job to external", ["external", "repeat", "interrupt"], {},
     design_flow("cli", "payments", auth="token", writes=["db"]),
     [("external:booking", "ordinary"), ("interrupt:booking", "ordinary"), ("repeat:booking", "ordinary")]),
]

DB_KEEPS = {"kind": "datastore", "zone": "cloud", "transactional": True, "keeps": ["identity"]}
WRITES_DB = design_flow("clients", "bot", auth="session", writes=["db"])
WRITES_FILES = design_flow("clients", "bot", auth="session", writes=["files"])


def keeps(name, *data):
    old = base_profile()["components"][name]
    return {"components": {name: {**old, "keeps": list(data)}}}


# label, entry, profile change, design, expected (id, weight) pairs
PROJECT_ROWS = [
    ("languages", "languages", {"languages": ["ru", "en"]}, design_flow("clients", "bot", auth="session"),
     [("languages", "ordinary")]),
    ("languages one", "languages", {"languages": ["ru"]}, design_flow("clients", "bot", auth="session"), []),
    ("languages not touched", "languages",
     {"languages": ["ru", "en"], "flows": {"admin": flow("clients", "bot", auth="session")}},
     design_flow("bot", "payments", auth="token"), []),
    ("pd keep", "pd-keep", keeps("db", "identity"), WRITES_DB, [("pd-keep:db", "critical")]),
    ("pd keep restricted", "pd-keep", keeps("db", "health"), WRITES_DB, []),
    ("pd keep component in design", "pd-keep", keeps("db", "identity"),
     {"components": {"db": DB_KEEPS}, **design_flow("clients", "bot", auth="session")},
     [("pd-keep:db", "critical")]),
    ("secrets", "secrets", keeps("files", "tokens"), WRITES_FILES, [("secrets:files", "critical")]),
    ("secrets no secret data", "secrets", keeps("files", "identity"), WRITES_FILES, []),
    ("pd send", "pd-send", {}, design_flow("bot", "payments", auth="token", carries=["health"]),
     [("pd-send:payments", "critical")]),
    ("pd send not touched", "pd-send",
     {"flows": {"pay": flow("bot", "payments", auth="token", carries=["identity"])}},
     design_flow("clients", "bot", auth="session"), []),
]

BANNED_WORDS = ["input", "inputs", "changes", "calls", "audience", "triggered_by", "reachable_from",
                "human_waits", "sends_text", "rollback", "keeps_personal_data", "keeps_secrets",
                "gets_personal_data", "processes_personal_data"]
BANNED_PATTERN = re.compile(r"\b(?:" + "|".join(BANNED_WORDS) + r")\b", re.IGNORECASE)
TEXT_KEYS = ["topic", "question", "default", "off_reason"]


class SelectTest(unittest.TestCase):
    def setUp(self):
        self.tool = load_tool()
        self.catalog = self.tool.load_catalog(CATALOG)
        self.schema = json.loads(SCHEMA.read_text(encoding="utf-8"))

    def select(self, profile, design, profile_new=False):
        merged = self.tool.merge_design(profile, design)
        self.assertEqual(self.tool.profile_check.check_profile(merged, self.schema), [])
        return self.tool.select_questions(profile, design, self.catalog, profile_new)

    def pairs(self, result, entries):
        return sorted((q["id"], q["weight"]) for q in result["questions"] if q["entry"] in entries)

    def test_entry_rows(self):
        for label, entries, change, design, expected in ENTRY_ROWS:
            with self.subTest(label):
                result = self.select(*build(change, design))
                self.assertEqual(self.pairs(result, entries), expected)

    def test_project_rows(self):
        for label, entry, change, design, expected in PROJECT_ROWS:
            with self.subTest(label):
                result = self.select(*build(change, design))
                self.assertEqual(self.pairs(result, [entry]), expected)

    def test_new_profile_asks_project_entries(self):
        profile, design = build(keeps("db", "identity"), design_flow("cli", "worker"))
        result = self.select(profile, design, profile_new=True)
        self.assertIn(("pd-keep:db", "critical"), self.pairs(result, ["pd-keep"]))

    def test_questions_have_the_flow_key(self):
        profile, design = build({"languages": ["ru", "en"]}, design_flow("clients", "bot", auth="session"))
        questions = {q["entry"]: q for q in self.select(profile, design)["questions"]}
        self.assertEqual(questions["content"]["flow"], "booking")
        self.assertNotIn("input", questions["content"])
        self.assertNotIn("flow", questions["languages"])

    def test_ids_stable_after_new_flow(self):
        profile, design = build(STAFF, design_flow("clients", "payments", auth="session", writes=["db"],
                                                    carries=["identity"]))
        first = self.select(profile, design)["questions"]
        design["flows"] = {"cancel": flow("clients", "model", auth="session", writes=["db"]),
                           **design["flows"]}
        second = {q["id"]: q for q in self.select(profile, design)["questions"]}
        self.assertTrue(first)
        for question in first:
            with self.subTest(question["id"]):
                self.assertIn(question["id"], second)
                self.assertEqual(second[question["id"]]["entry"], question["entry"])
                self.assertEqual(second[question["id"]].get("flow"), question.get("flow"))

    def test_question_texts_filled(self):
        change = {"languages": ["ru", "en"], **STAFF, **keeps("db", "identity")}
        profile, design = build(change,
                                design_flow("clients", "payments", auth="session", writes=["db"],
                                            carries=["identity"]))
        questions = self.select(profile, design)["questions"]
        self.assertTrue(questions)
        for question in questions:
            with self.subTest(question["id"]):
                for key in ("question", "default"):
                    self.assertTrue(question[key].strip(), key)
                    self.assertNotIn("{", question[key], key)
        external = [q for q in questions if q["id"] == "external:booking"][0]
        self.assertIn("payments", external["question"])

    def test_catalog_texts(self):
        self.assertEqual(len(self.catalog["entries"]), 14)
        self.assertNotIn("actions", self.catalog)
        for entry in self.catalog["entries"]:
            with self.subTest(entry=entry["id"]):
                for name in entry["when"] + entry["critical_when"]:
                    self.assertIn(name, self.tool.PREDICATES)
                if entry["scope"] != "flow":
                    self.assertIn(entry["touch"], ["people", "datastore", "external"])
                for key in TEXT_KEYS:
                    text = entry[key]
                    self.assertIsInstance(text, str)
                    self.assertTrue(text.strip(), key)
                    self.assertNotIn("{input}", text)
                    self.assertNotIn("{action}", text)
                    self.assertIsNone(BANNED_PATTERN.search(text), text)

    def test_unknown_predicate_is_load_error(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        text = CATALOG.read_text(encoding="utf-8").replace("when: [writes]", "when: [written]", 1)
        (folder / "catalog.yaml").write_text(text, encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "written"):
            self.tool.load_catalog(folder / "catalog.yaml")

    def test_skipped_topics(self):
        repeat = [e for e in self.catalog["entries"] if e["id"] == "repeat"][0]
        skipped = {s["topic"]: s for s in self.select(*build({}, design_flow("cli", "worker")))["skipped"]}
        self.assertEqual(skipped[repeat["topic"]]["reason"], repeat["off_reason"])


PROFILE_YAML = """\
schema: 2
verified_at: "abcdef0"
name: demo
description: A test project.
languages: [ru]
zones:
  laptop: {access: local}
  cloud: {access: internet}
people:
  clients: {zone: cloud}
data: {}
components:
  bot: {kind: service, zone: cloud}
  db: {kind: datastore, zone: cloud, transactional: true}
flows: {}
"""
DESIGN_YAML = """\
flows:
  booking:
    from: clients
    to: bot
    auth: session
    writes: [db]
"""
READ_DESIGN_YAML = "flows:\n  booking: {from: clients, to: bot, auth: session}\n"


class SelectCliTest(unittest.TestCase):
    def setUp(self):
        self.repo = Path(tempfile.mkdtemp())
        self.work = Path(tempfile.mkdtemp())
        for folder in (self.repo, self.work):
            self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        git_repo(self.repo)
        commit_file(self.repo, "project-profile.yaml", PROFILE_YAML)
        write_schema_copy(self.repo)
        git(self.repo, "add", COPY_NAME)
        git(self.repo, "commit", "-q", "-m", "copy")
        commit_file(self.repo, "src/a.py", "x = 1\n")
        self.design = self.work / "inputs.yaml"
        self.design.write_text(DESIGN_YAML)
        self.out = self.work / "questions.json"

    def run_tool(self, *args):
        return subprocess.run([sys.executable, str(TOOL), *args], capture_output=True, text=True)

    def select(self):
        return self.run_tool("select", str(self.repo), "--inputs", str(self.design), "--out", str(self.out))

    def test_cli_select_refuses_stale(self):
        cp = self.select()
        self.assertEqual(cp.returncode, 1, cp.stdout + cp.stderr)
        self.assertIn("src/a.py", cp.stdout)
        self.assertFalse(self.out.exists())

        self.assertEqual(self.run_tool("stamp", str(self.repo)).returncode, 0)
        cp = self.select()
        self.assertEqual(cp.returncode, 0, cp.stdout + cp.stderr)
        data = json.loads(self.out.read_text(encoding="utf-8"))
        self.assertIn("repeat:booking", [q["id"] for q in data["questions"]])
        self.assertIn("skipped", data)

    def test_cli_select_refuses_invalid_inputs(self):
        self.run_tool("stamp", str(self.repo))
        self.design.write_text(DESIGN_YAML + "    color: red\n")
        cp = self.select()
        self.assertEqual(cp.returncode, 1)
        self.assertEqual(cp.stdout.splitlines(), ["design: flows[booking]: unknown key color"])
        self.assertFalse(self.out.exists())

    def test_empty_design_file(self):
        self.run_tool("stamp", str(self.repo))
        self.design.write_text("")
        cp = self.select()
        self.assertEqual(cp.returncode, 0, cp.stdout + cp.stderr)
        data = json.loads(self.out.read_text(encoding="utf-8"))
        self.assertEqual(data["questions"], [])
        self.assertTrue(data["skipped"])
        for item in data["skipped"]:
            self.assertEqual(item["reason"], "the design has no flow")

    def test_design_file_lines(self):
        wrong_zone = ("db: {kind: datastore, zone: cloud", "db: {kind: datastore, zone: moon")
        list_flows = ("flows: {}", "flows: []")
        rows = [
            ("unknown top key", None, "inputs: {}\n", "design: unknown key inputs"),
            ("block is a list", None, "flows: []\n", "design: flows must be a mapping"),
            ("key two times", None, "flows:\n  a: {from: clients, to: bot}\n  a: {from: clients, to: bot}\n",
             f"{self.design}: key a occurs two times"),
            ("design object breaks a rule", None, "flows:\n  booking: {from: clients, to: ghost}\n",
             "design: flows[booking]: to ghost is not defined"),
            ("profile object breaks a rule", wrong_zone, READ_DESIGN_YAML,
             "components[db]: zone moon is not defined"),
            ("profile block is a list", list_flows, READ_DESIGN_YAML, "profile: flows must be a mapping"),
            ("design object not a mapping", None, "flows: {booking: 5}\n",
             "design: flows: booking must be a mapping"),
        ]
        self.run_tool("stamp", str(self.repo))
        profile = self.repo / "project-profile.yaml"
        stamped = profile.read_text()
        for label, profile_change, design_text, expected in rows:
            with self.subTest(label):
                profile.write_text(stamped.replace(*profile_change) if profile_change else stamped)
                self.design.write_text(design_text)
                cp = self.select()
                self.assertEqual(cp.returncode, 1, cp.stdout + cp.stderr)
                self.assertNotIn("Traceback", cp.stderr)
                self.assertEqual(cp.stdout.splitlines(), [expected])
                self.assertFalse(self.out.exists())

    def test_design_replaces_a_datastore_with_a_service(self):
        self.run_tool("stamp", str(self.repo))
        self.design.write_text("components:\n  db: {kind: service, zone: cloud}\n")
        cp = self.select()
        self.assertEqual(cp.returncode, 0, cp.stdout + cp.stderr)

    def test_old_format_select(self):
        for label, text in (("schema 1", PROFILE_YAML.replace("schema: 2", "schema: 1")),
                            ("inputs key", PROFILE_YAML + "inputs: []\n")):
            with self.subTest(label):
                commit_file(self.repo, "project-profile.yaml", text)
                cp = self.select()
                self.assertEqual(cp.returncode, 1, cp.stdout + cp.stderr)
                self.assertEqual(cp.stdout.splitlines(), [OLD_FORMAT_LINE])
                self.assertFalse(self.out.exists())


if __name__ == "__main__":
    unittest.main()
