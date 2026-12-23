"""The record of refused reports: which reports it keeps, and which lost finding report.py route names."""
from __future__ import annotations

import json
import os
import shutil
import sys
import unittest
from unittest import mock

from tests.driver_helpers import PLAN_REL, driver_repo_for, run_driver, state, write_handback
from tests.helpers import HOOKS, TOOLS, run_hook, temp_home
from tests.test_report_security import SecurityCase, closed, facts, no_input, security

sys.path.insert(0, str(HOOKS))
sys.path.insert(0, str(TOOLS))
import _reports  # noqa: E402
import task_driver  # noqa: E402

LABEL = {"class": "code-execution"}
PLACE = "src/a.py:2"
OTHER = "src/a.py:1"


def refused_report(*findings: dict) -> str:
    """Return a task review report that lacks the key notes."""
    return json.dumps({"role": "reviewer", "scope": "task", "verdict": "changes_requested", "findings": list(findings),
                       "decisions_needed": []})


def lost_line(name: str) -> str:
    return (f"defect: {name} of a refused report is missing: keep its id, or list its place in a finding of the same "
            "class\n")


class RefusedReportsTest(SecurityCase):
    def setUp(self) -> None:
        super().setUp()
        self.home = temp_home()
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)

    def refuse_in_gate(self, agent_id: str, message: str) -> None:
        payload = {"agent_id": agent_id, "agent_type": "task-reviewer", "tool_input": {"message": message}}
        self.assertIn('"deny"', run_hook("report_gate.py", payload, self.home, env={"TMPDIR": str(self.work)}).stdout)

    def refuse_in_route(self, agent_id: str, message: str) -> None:
        args = self.route_args([], 0, 1, agent_id)
        (self.work / "report-1.json").write_text(message)
        self.assertEqual(self.run_tool(*args)[0], 1)

    def refuse_in_accept(self, agent_id: str, message: str) -> None:
        d = driver_repo_for(self)
        self.assertEqual(run_driver(d, "next", "--plan", PLAN_REL).returncode, 0)
        data = state(d)
        data["tasks"]["1"]["phase"] = "review"
        data.update(issued=None, running=task_driver.mark(1, "task-reviewer", "sonnet", "dispatch", None))
        (d.folder / "driver.json").write_text(json.dumps(data))
        write_handback(d, agent_id, "task-reviewer", message)
        d.env["TMPDIR"] = str(self.work)
        accepted = run_driver(d, "accept", "--plan", PLAN_REL, "--agent", agent_id)
        self.assertIn("message: Your report was returned: ", accepted.stdout, accepted.stderr)

    def keep(self, agent_id: str, message: str) -> None:
        with mock.patch.dict(os.environ, self.env()):
            _reports.keep_refused(agent_id, "gate", message)

    def kept(self, agent_id: str) -> list[dict]:
        with mock.patch.dict(os.environ, self.env()):
            return _reports.refused_findings(agent_id)

    def test_a_lost_finding_is_named(self):
        item = security("S1", where=PLACE, **LABEL)
        report = refused_report(item)
        permitted = refused_report({**closed(component="publisher", allowed_by="release-request"), **LABEL})
        rows = [
            ("same id", [report], [item], False),
            ("id gone", [report], [], True),
            ("its place in a finding of the class", [report],
             [security("S2", where=f"{OTHER}; {PLACE}", **LABEL)], False),
            ("its place in outside", [report], [security("S2", where=OTHER, outside=[PLACE], **LABEL)], False),
            ("another place in a finding of the class", [report], [security("S2", where=OTHER, **LABEL)], True),
            ("its place in a finding of another class", [report], [security("S2", where=PLACE)], True),
            ("in a Markdown fence", [f"The report:\n```json\n{report}\n```\n"], [], True),
            ("refused twice, the first one held the id", [report, refused_report()], [], True),
            ("permitted with complete facts", [permitted], [], True),
            ("permitted with incomplete facts", [permitted], [], False),
        ]
        writers = {"gate": self.refuse_in_gate, "route": self.refuse_in_route, "accept": self.refuse_in_accept}
        task = 1
        for name, messages, findings, is_lost in rows:
            if name == "permitted with incomplete facts":
                self.start(facts(no_input))
            for writer, refuse in writers.items():
                task += 1
                with self.subTest(name, writer=writer):
                    agent_id = f"agent-{writer}-{task}"
                    for message in messages:
                        refuse(agent_id, message)
                    records = [path.name for path in (self.work / "report-gate").glob(f"{agent_id}.*.jsonl")]
                    self.assertEqual(records, [f"{agent_id}.{writer}.refused.jsonl"])
                    code, out, err = self.run_tool(*self.route_args(findings, 0, task, agent_id))
                    self.assertEqual((code, err), (1 if is_lost else 0, ""), out)
                    if is_lost:
                        self.assertEqual(out, lost_line("a finding of the class code-execution"))

    def test_permitted_with_no_facts(self):
        def broken_profile() -> None:
            self.commit_profile("zones: [\n")

        limit = {"allowed_by": "guards-catch-mistakes"}
        rows = [("a component of a wrong form", closed(**limit, component=["desk"]), lambda: None),
                ("no model", closed(**limit), broken_profile)]
        for number, (name, item, change) in enumerate(rows):
            with self.subTest(name):
                change()
                self.keep(f"a{number}", refused_report(item))
                code, out, err = self.run_tool(*self.route_args([], 0, 1, f"a{number}"))
                self.assertEqual((code, err), (0, ""), out)

    def test_defect_shows_no_text_of_the_agent(self):
        for number, label in enumerate(("SECRET label", "secret-label\n", 5, None)):
            with self.subTest(label=label):
                agent_id = f"agent-{number}"
                self.keep(agent_id, refused_report(security("SECRET-ID", title="SECRET title", assessment="SECRET",
                                                       **{"class": label})))
                self.assertEqual(self.run_tool(*self.route_args([], 0, 1, agent_id)), (1, lost_line("a finding"), ""))

    def test_the_fourth_hand_back_is_kept_too(self):
        for number in range(3):
            self.refuse_in_gate("a1", refused_report(security(f"S{number}")))
        payload = {"agent_id": "a1", "agent_type": "task-reviewer",
                   "tool_input": {"message": refused_report(security("S3"))}}
        passed = run_hook("report_gate.py", payload, self.home, env={"TMPDIR": str(self.work)})
        self.assertEqual((passed.returncode, passed.stdout), (0, ""))
        self.assertEqual([item["id"] for item in self.kept("a1")], ["S0", "S1", "S2", "S3"])

    def test_agent_id_with_a_slash_writes_nothing(self):
        before = sorted(self.work.rglob("*"))
        for agent_id in ("../a1", "a/b", "/a1", "a1\n", "*", ""):
            with self.subTest(agent_id):
                self.keep(agent_id, refused_report(security()))
                self.assertEqual(sorted(self.work.rglob("*")), before)

    def test_an_agent_reads_only_its_own_record(self):
        self.keep("a1", refused_report(security()))
        for agent_id in ("*", "a", "a?", "a2"):
            with self.subTest(agent_id):
                self.assertEqual(self.kept(agent_id), [])

    def test_a_blocked_folder_raises_nothing(self):
        (self.work / "report-gate").write_text("")
        self.keep("a1", refused_report(security()))
        self.assertEqual(self.kept("a1"), [])

    def test_a_record_with_no_findings(self):
        messages = ["", "no object", "} {", "{", "[1]", '{"findings": 5}', '{"findings": ["x", 5]}', "{}",
                    '{"findings": [' + "[" * 200000 + "]" * 200000 + "]}"]
        for message in messages:
            self.keep("a1", message)
        self.keep("a1", refused_report(security("S9")))
        with open(self.work / "report-gate" / "a1.gate.refused.jsonl", "a") as record:
            record.write('"half a line')
        self.assertEqual([item["id"] for item in self.kept("a1")], ["S9"])

    def test_a_finding_with_no_usable_id(self):
        def item(**fields: object) -> dict:
            return {"id": "", "class": "class-a", "title": "One title", "where": "src/a.py:2", **fields}

        no_id = item()
        del no_id["id"]
        kept = {"id": "S1", "class": "class-a", "title": "Another title", "where": "src/a.py:1", "outside": []}
        rows = [
            ("nothing of it", no_id, kept, True),
            ("its title", no_id, {**kept, "title": "One title"}, False),
            ("its title on one line", item(title="One\n title"), {**kept, "title": "One title"}, False),
            ("its place", no_id, {**kept, "where": "src/a.py:2"}, False),
            ("an id that is no text", item(id=5), {**kept, "title": "One title"}, False),
            ("an id with a space", item(id="F 1"), {**kept, "title": "One title"}, False),
            ("nothing of it, and an id with a space", item(id="F 1"), kept, True),
            ("a place that is no text", item(where=5), {**kept, "title": "One title"}, False),
            ("a place with a semicolon at its end", item(where="src/a.py:2;"), {**kept, "where": "src/a.py:2"}, False),
            ("a longer line number", no_id, {**kept, "where": "src/a.py:20"}, True),
            ("a plan task", item(where="Task 3"), {**kept, "where": "Task 1; Task  3"}, False),
            ("another plan task", item(where="Task 3"), {**kept, "where": "Task 30"}, True),
            ("the title, but it has an id", item(id="S7"), {**kept, "title": "One title"}, True),
            ("no place, but it has an id", item(id="S7", where=""), kept, True),
            ("a title and a class of a wrong form", item(**{"class": "Class A"}), kept, True),
            ("no title and a class of a wrong form", item(title="", **{"class": "Class A"}), kept, False),
            ("no title, no class, no place", {"id": "", "what": "x"}, kept, False),
        ]
        for name, refused, accepted, is_lost in rows:
            with self.subTest(name):
                self.assertEqual(_reports.lost_findings([refused], [accepted]), [refused] if is_lost else [])

    def test_a_finding_that_shared_its_id(self):
        def item(fid: object, label: str, **fields: object) -> dict:
            return {"id": fid, "class": label, "title": f"Title {label}", "where": f"src/{label}.py:1", **fields}

        first, second = item("F1", "class-a"), item("F1", "class-b")
        moved = item("F1", "class-a", title="New title", where="src/c.py:1")
        named = item("class-b", "class-a")
        rows = [
            ("the second one is dropped", [first, second], [first], ["Title class-b"]),
            ("the first one is dropped", [first, second], [second], ["Title class-a"]),
            ("the second one has a new id", [first, second], [first, {**second, "id": "F2"}], []),
            ("the class of another finding", [named, item("F2", "class-b")],
             [{**named, "id": "F1", "where": "src/c.py:1"},
              item("F2", "class-b", title="New title", where="src/c.py:1")], []),
            ("one finding keeps its id", [first], [moved], []),
            ("a class that is a list", [{**first, "class": ["class-a"]}], [first], []),
            ("ids that are lists", [item(["F1"], "class-a"), item(["F1"], "class-b")], [first], ["Title class-b"]),
        ]
        for number, (name, refused, accepted, lost) in enumerate(rows):
            with self.subTest(name):
                self.keep(f"a{number}", refused_report(*refused))
                found = _reports.lost_findings(self.kept(f"a{number}"), accepted)
                self.assertEqual([entry["title"] for entry in found], lost)

    def test_an_id_that_two_refused_reports_hold(self):
        item = {"id": "F1", "class": "class-a", "title": "One title", "where": "src/a.py:2"}
        for _ in range(2):
            self.keep("a1", refused_report(item))
        accepted = {**item, "title": "New title", "where": "src/a.py:9"}
        self.assertEqual(_reports.lost_findings(self.kept("a1"), [accepted]), [])


if __name__ == "__main__":
    unittest.main()
