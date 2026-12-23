"""Tests for the shared report schemas and validator."""
from __future__ import annotations

import copy
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

from tests.helpers import HOOKS

sys.path.insert(0, str(HOOKS))
import _reports  # noqa: E402


def implementer() -> dict:
    return {
        "role": "implementer", "status": "done", "base": "abc123",
        "commits": ["def456"], "files_changed": ["src/a.py"],
        "tests": [{"id": "tests/test_a.py::test_a", "red": "FAIL", "green": "ok"}],
        "decisions_needed": [], "parked": [], "fixes": [], "report_file": "r.md", "notes": "",
    }


DECISION_AGENTS = [agent for agent in _reports.SCHEMA_AGENTS if agent != "proposal-reviewer"]
PROPOSAL = {"finding": "F1", "class": "class-a", "cause": "a.py:1 reads twice", "place": "a.py:1",
            "closes": ["two readers"], "residual": "none: one reader is left", "changes": "none", "removes": []}
ACCEPT = {"finding": "F1", "answer": "accept", "reason": ""}
REDO = {"finding": "F1", "answer": "redo", "reason": "b.py:4 has the same cause"}


def answers(**over) -> dict:
    return {"role": "reviewer", "scope": "proposal", "package": "1-1-abc", "verdict": "approve",
            "answers": [ACCEPT], "notes": "", **over}


def finding(**over) -> dict:
    base = {
        "id": "F1", "title": "t", "severity": "critical", "kind": "quality",
        "where": "src/a.py:3", "what": "w", "why": "y", "in_task": True,
        "state": "open", "fix_cost": "small", "class": "sql-from-untrusted-text",
    }
    base.update(over)
    return base


def reviewer(scope="task", verdict="changes_requested", findings=None) -> dict:
    return {
        "role": "reviewer", "scope": scope, "verdict": verdict,
        "findings": [finding()] if findings is None else findings,
        "decisions_needed": [], "notes": "",
    }


def assessment(**over) -> dict:
    base = {
        "result": "path", "component": "web", "who": "a person without an account", "entry": "upload",
        "reaches": "the files of another customer", "stride": "information-disclosure", "damage": "high",
        "ease": "at-will", "controls": [{"what": "the session ends", "proof": "src/a.py:3"}],
        "closes": "class", "class_point": "the import", "changes_approved": False,
    }
    base.update(over)
    return base


def security(facts=None, **over) -> dict:
    return finding(**{"kind": "security", "assessment": assessment() if facts is None else facts, **over})


def without(values: dict, field: str) -> dict:
    return {key: value for key, value in values.items() if key != field}


def check(report: dict, agent="implementer") -> list:
    return _reports.validate(report, agent)


def defects_of(item: dict, scope="task") -> list:
    agent = {"task": "task-reviewer", "re-review": "re-reviewer", "branch": "branch-reviewer",
             "plan": "plan-reviewer"}[scope]
    blocks = item["severity"] != "minor" and item["state"] != "addressed"
    verdict = "changes_requested" if blocks else "approve"
    return check(reviewer(scope=scope, verdict=verdict, findings=[item]), agent)


def defects_with(field: str, value: object) -> list:
    return defects_of(security(assessment(**{field: value})))


class ValidatorTests(unittest.TestCase):
    def test_valid_implementer_passes(self):
        self.assertEqual(check(implementer()), [])

    def test_valid_reviewer_passes(self):
        self.assertEqual(check(reviewer(), "task-reviewer"), [])

    def test_fenced_json_is_not_bare(self):
        report, defects = _reports.parse_report("```json\n" + json.dumps(implementer()) + "\n```")
        self.assertIsNone(report)
        self.assertEqual(defects, [
            "report must be one bare JSON object, with no Markdown fence or text around it"])

    def test_bare_json_parses(self):
        report, defects = _reports.parse_report(json.dumps(implementer()))
        self.assertEqual((report, defects), (implementer(), []))

    def test_unknown_agent_has_no_schema(self):
        self.assertEqual(check({}, "general-purpose"), ["no schema for agent type general-purpose"])

    def test_missing_key_is_a_defect(self):
        report = implementer()
        del report["notes"]
        self.assertTrue(any("notes" in d for d in check(report)))

    def test_bad_enum_is_a_defect(self):
        report = implementer()
        report["status"] = "great"
        self.assertTrue(any("status" in d for d in check(report)))

    def test_needs_decision_needs_questions(self):
        report = implementer()
        report["status"] = "needs_decision"
        self.assertTrue(any("decisions_needed" in d for d in check(report)))

    def test_focus_requests(self):
        request = {"path": "tests/a.py", "reason": "it imports a removed name"}
        rows = [
            ("needs_decision", [request], []),
            ("needs_decision", [], ["status needs_decision requires at least one item in decisions_needed or focus_requests"]),
            ("done", [request], ["focus_requests items need status needs_decision"]),
            ("done", [], []),
            ("done", None, ["focus_requests must be a list"]),
            ("needs_decision", ["tests/a.py"], ["focus_requests[0] must be an object"]),
            ("needs_decision", [{"path": "tests/a.py"}], ["focus_requests[0] lacks reason"]),
            ("needs_decision", [{**request, "reason": 1}], ["focus_requests[0] reason must be a string"]),
            ("needs_decision", [{**request, "reason": ""}], ["focus_requests[0] reason must not be empty"]),
            ("needs_decision", [{**request, "reason": "  "}], ["focus_requests[0] reason must not be empty"]),
            ("needs_decision", [{**request, "path": "tests/\x00"}], ["focus_requests[0] path must not hold a NUL character"]),
        ]
        for status, requests, want in rows:
            with self.subTest(status=status, requests=requests):
                self.assertEqual(check({**implementer(), "status": status, "focus_requests": requests}), want)

    def test_decisions_only_with_needs_decision(self):
        report = implementer()
        report["decisions_needed"] = [{"question": "q", "topic": "other", "options": ["a"], "where": "x:1"}]
        self.assertTrue(any("decisions_needed" in d for d in check(report)))

    def decision_report(self, agent, items):
        if agent == "implementer":
            return {**implementer(), "status": "needs_decision", "decisions_needed": items}
        scope = _reports.SCHEMA_AGENTS[agent][1]
        findings = [finding(where="Task 1", kind="spec")] if scope == "plan" else None
        return {**reviewer(scope=scope, findings=findings), "decisions_needed": items}

    def test_topic_of_a_decision(self):
        owner_defect = "decisions_needed[0] topic must be one of behaviour, access, data, dependency, safeguard"
        all_defect = owner_defect + ", other"
        rows = [(topic, [], []) for topic in _reports.OWNER_TOPICS]
        rows += [
            ("other", [], [owner_defect]),
            ("Behaviour", [all_defect], [owner_defect]),
            ("", [all_defect], [owner_defect]),
            ("files", [all_defect], [owner_defect]),
            (None, ["decisions_needed[0] lacks topic"], ["decisions_needed[0] lacks topic"]),
            (1, ["decisions_needed[0] topic must be a string"], ["decisions_needed[0] topic must be a string"]),
        ]
        for topic, implementer_want, reviewer_want in rows:
            item = {"question": "q", "options": ["a"], "where": "x:1"}
            if topic is not None:
                item["topic"] = topic
            for agent in DECISION_AGENTS:
                want = implementer_want if agent == "implementer" else reviewer_want
                with self.subTest(topic=topic, agent=agent):
                    self.assertEqual(check(self.decision_report(agent, [item]), agent), want)

    def test_requests_and_questions_together(self):
        request = {"path": "src/b.py", "reason": "r"}
        owner = {"question": "q", "topic": "access", "options": ["a"], "where": "x:1"}
        other = {**owner, "topic": "other"}
        for items in ([], [owner, other]):
            report = {**implementer(), "status": "needs_decision", "decisions_needed": items,
                      "focus_requests": [request]}
            with self.subTest(items=len(items)):
                self.assertEqual(check(report), [])

    def test_empty_options_is_a_defect(self):
        for agent in DECISION_AGENTS:
            item = {"question": "q", "topic": "behaviour", "options": [], "where": "x:1"}
            with self.subTest(agent=agent):
                self.assertEqual(check(self.decision_report(agent, [item]), agent),
                                 ["decisions_needed[0] options must not be empty"])

    def test_done_needs_commit_and_files(self):
        for key in ("commits", "files_changed"):
            report = implementer()
            report[key] = []
            self.assertTrue(any(key in d for d in check(report)), key)

    def test_proposals(self):
        rows = [
            ("complete", [PROPOSAL], []),
            ("empty list", [],
             ["proposals is empty: describe the fix of each open block of the fix-round file"]),
            *((f"no {key}", [without(PROPOSAL, key)], [f"proposals[0] lacks {key}"]) for key in PROPOSAL),
            *((f"empty {key}", [{**PROPOSAL, key: " "}], [f"proposals[0] {key} must not be empty"])
              for key in ("finding", "class", "cause", "place", "residual", "changes")),
            ("no case", [{**PROPOSAL, "closes": []}], ["proposals[0] closes must not be empty"]),
            ("removes is text", [{**PROPOSAL, "removes": "x"}], ["proposals[0] removes must be a list"]),
            ("a case is a number", [{**PROPOSAL, "closes": [1]}], ["proposals[0] closes[0] must be a string"]),
            ("no list", {}, ["proposals must be a list"]),
            ("item is text", ["x"], ["proposals[0] must be an object"]),
        ]
        for name, proposals, want in rows:
            report = {**implementer(), "commits": [], "files_changed": [], "proposals": proposals}
            with self.subTest(name):
                self.assertEqual(check(report), want)

    def test_done_without_a_commit_needs_proposals(self):
        nothing = {"commits": [], "files_changed": []}
        question = {"question": "q", "topic": "behaviour", "options": ["a"], "where": "x:1"}

        def missing(status):
            return [f"status {status} requires at least one commit in commits",
                    f"status {status} requires at least one entry in files_changed"]
        rows = [
            ("no key proposals", nothing, missing("done")),
            ("empty proposals with a commit", {"proposals": []}, []),
            ("a question", {**nothing, "status": "needs_decision", "decisions_needed": [question]}, []),
            ("proposals with concerns", {**nothing, "status": "done_with_concerns", "proposals": [PROPOSAL]},
             missing("done_with_concerns")),
        ]
        for name, over, want in rows:
            with self.subTest(name):
                self.assertEqual(check({**implementer(), **over}), want)

    def test_proposal_answers(self):
        valid = [
            answers(),
            answers(verdict="changes_requested", answers=[ACCEPT, {**REDO, "finding": "F2"}]),
            answers(verdict="blocked", answers=[], notes="the package is empty"),
        ]
        for report in valid:
            with self.subTest(valid=report["verdict"]):
                self.assertEqual(check(report, "proposal-reviewer"), [])
        rows = [
            ({"role": "implementer"}, "role must be reviewer"),
            ({"scope": "task"}, "scope must be proposal for this agent"),
            ({"package": ""}, "package must not be empty"),
            ({"package": 1}, "package must be a string"),
            ({"notes": None}, "notes must be a string"),
            ({"answers": {}}, "answers must be a list"),
            ({"answers": []}, "answers must not be empty"),
            ({"answers": ["F1"]}, "answers[0] must be an object"),
            ({"answers": [without(ACCEPT, "reason")]}, "answers[0] lacks reason"),
            ({"answers": [{**ACCEPT, "answer": "maybe"}]}, "answers[0] answer must be one of accept, redo"),
            ({"verdict": "changes_requested", "answers": [{**REDO, "reason": " "}]},
             "answers[0]: a redo needs a reason"),
            ({"answers": [ACCEPT, ACCEPT]}, "answers[1] repeats a finding"),
            ({"answers": [REDO]}, "verdict approve permits no redo"),
            ({"verdict": "changes_requested"}, "verdict changes_requested requires a redo"),
            ({"verdict": "maybe"}, "verdict must be one of approve, changes_requested, blocked"),
            ({"verdict": "blocked", "notes": "n"}, "verdict blocked permits no answers"),
            ({"verdict": "blocked", "answers": [], "notes": ""}, "verdict blocked requires the reason in notes"),
        ]
        for over, want in rows:
            with self.subTest(want):
                self.assertEqual(check(answers(**over), "proposal-reviewer"), [want])
        self.assertEqual(check(without(answers(), "package"), "proposal-reviewer"), ["missing key package"])

    def test_finding_needs_class(self):
        bad = finding()
        del bad["class"]
        self.assertTrue(any("lacks class" in d for d in check(reviewer(findings=[bad]), "task-reviewer")))
        report = reviewer(findings=[finding(**{"class": "Bad Label"})])
        self.assertTrue(any("class" in d for d in check(report, "task-reviewer")))

    def test_finding_id_is_one_word(self):
        want = ["findings[0] id must be one word with no space, such as F1"]
        for scope in ("task", "re-review", "branch"):
            for fid in ("", " ", "\t\n", "\u00a0", "F 1", "F1 ", " F1", "F1\n", "F1\u2003b", "F1\x1fb"):
                with self.subTest(scope=scope, id=fid):
                    self.assertEqual(defects_of(finding(id=fid), scope), want)
            for fid in ("F1", "T6-1", "T2-R1-3", "K1", "P-1", "B1-plan-text", "literal-entry", "F1.", "#3"):
                with self.subTest(scope=scope, id=fid):
                    self.assertEqual(defects_of(finding(id=fid), scope), [])
        self.assertEqual(defects_of(finding(id="", where="Task 3"), "plan"), want)
        self.assertEqual(defects_of(finding(id="", severity="minor")), want)

    def test_each_id_names_one_finding(self):
        def item(fid, label, **over) -> dict:
            return finding(id=fid, where="Task 3, src/a.py:3", **{"class": label, **over})

        first, done = item("F1", "class-a"), {"state": "addressed"}
        rows = [
            ("two blocking findings", [first, item("F1", "class-b")], "findings[0] and findings[1]"),
            ("a blocking and a minor finding", [first, item("F1", "class-b", severity="minor")],
             "findings[0] and findings[1]"),
            ("a finding outside the task", [first, item("F1", "class-b", in_task=False)],
             "findings[0] and findings[1]"),
            ("an open and an addressed finding", [first, item("F1", "class-b", **done)],
             "findings[0] and findings[1]"),
            ("two addressed findings", [first, item("F2", "class-b", **done), item("F2", "class-c", **done)],
             "findings[1] and findings[2]"),
            ("three findings", [first, item("F1", "class-b"), item("F2", "class-c"), item("F1", "class-d")],
             "findings[0] and findings[1] and findings[3]"),
            ("the class of another finding", [first, item("class-a", "class-b")], "findings[0] and findings[1]"),
            ("the class of a later finding", [item("class-b", "class-a"), item("F2", "class-b")],
             "findings[0] and findings[1]"),
            ("ids of their own", [first, item("F2", "class-b")], None),
            ("its own class", [item("class-a", "class-a"), item("F2", "class-b")], None),
            ("addressed with its own class, and a new finding of the class",
             [item("class-a", "class-a", **done), item("F2", "class-a")], None),
            ("the class of an addressed finding", [item("class-b", "class-a"), item("F2", "class-b", **done)], None),
        ]
        for agent, (role, scope) in _reports.SCHEMA_AGENTS.items():
            for name, findings, places in rows if role == "reviewer" else ():
                with self.subTest(name, agent=agent):
                    want = [f"{places} share an id: give each finding an id of its own that is not the class of "
                            "another finding"] if places else []
                    self.assertEqual(check(reviewer(scope=scope, findings=findings), agent), want)

    def test_outside_is_file_line_list(self):
        def defects(outside, scope="task", agent="task-reviewer"):
            return check(reviewer(scope=scope, findings=[finding(outside=outside)]), agent)
        self.assertEqual(defects(["src/b.py:4"]), [])
        self.assertTrue(defects("src/b.py:4"))
        self.assertTrue(defects(["src/b.py"]))
        self.assertTrue(defects(["src/b.py:4"], "plan", "plan-reviewer"))

    def test_two_open_findings_of_one_class_merge(self):
        report = reviewer(findings=[finding(id="F1", **{"class": "x-y"}),
                                    finding(id="F2", **{"class": "x-y"})])
        self.assertEqual(check(report, "task-reviewer"), [
            "findings F1 and F2 share class x-y: merge them into one finding that lists every location"])

    def test_open_and_addressed_of_one_class_pass(self):
        report = reviewer(scope="re-review", findings=[
            finding(id="F1", **{"class": "x-y"}),
            finding(id="F2", state="addressed", **{"class": "x-y"})])
        self.assertEqual(check(report, "re-reviewer"), [])

    def test_implementer_needs_fixes(self):
        report = implementer()
        del report["fixes"]
        self.assertIn("missing key fixes", check(report))
        fix = {"finding": "F1", "class": "x", "level": "instance", "residual": ""}
        report = implementer()
        report["fixes"] = [{"finding": "F1", "class": "x", "residual": ""}]
        self.assertTrue(any("level" in d for d in check(report)))
        report["fixes"] = [fix]
        self.assertIn("fixes[0]: an instance fix needs a residual", check(report))
        report["fixes"] = [dict(fix, residual="other files")]
        self.assertEqual(check(report), [])
        report["fixes"] = [dict(fix, level="class")]
        self.assertEqual(check(report), [])

    def test_in_task_required(self):
        bad = finding()
        del bad["in_task"]
        self.assertTrue(any("in_task" in d for d in check(reviewer(findings=[bad]), "task-reviewer")))

    def test_title_has_no_newline(self):
        report = reviewer(findings=[finding(title="a\nb")])
        self.assertTrue(any("title" in d for d in check(report, "task-reviewer")))

    def test_missing_state_counts_open(self):
        bad = finding()
        del bad["state"]
        self.assertTrue(_reports.is_open(bad))
        self.assertTrue(_reports.is_open(finding(state="not_addressed")))
        self.assertFalse(_reports.is_open(finding(state="addressed")))
        report = reviewer(verdict="approve", findings=[bad])
        self.assertTrue(any("approve" in d for d in check(report, "task-reviewer")))

    def test_approve_with_open_in_task_critical_fails(self):
        report = reviewer(verdict="approve", findings=[finding()])
        self.assertTrue(any("approve" in d for d in check(report, "task-reviewer")))

    def test_approve_with_not_addressed_important_fails(self):
        report = reviewer(verdict="approve", findings=[finding(severity="important", state="not_addressed")])
        self.assertTrue(any("approve" in d for d in check(report, "task-reviewer")))

    def test_approve_with_out_of_task_critical_passes(self):
        report = reviewer(verdict="approve", findings=[finding(in_task=False)])
        self.assertEqual(check(report, "task-reviewer"), [])

    def test_approve_with_addressed_critical_passes(self):
        report = reviewer(verdict="approve", findings=[finding(state="addressed")])
        self.assertEqual(check(report, "task-reviewer"), [])

    def test_changes_requested_needs_open_in_task_finding(self):
        report = reviewer(findings=[finding(in_task=False)])
        self.assertTrue(any("changes_requested" in d for d in check(report, "task-reviewer")))

    def test_re_review_needs_state_on_every_finding(self):
        bad = finding()
        del bad["state"]
        report = reviewer(scope="re-review", findings=[bad])
        self.assertTrue(any("state" in d for d in check(report, "re-reviewer")))

    def test_where_rules(self):
        def defects(kind, where, scope="task", agent="task-reviewer"):
            return check(reviewer(scope=scope, findings=[finding(kind=kind, where=where)]), agent)
        self.assertTrue(defects("quality", "src/a.py"))
        self.assertEqual(defects("quality", "src/a.py:3"), [])
        self.assertEqual(defects("spec", "spec section 5"), [])
        for kind in ("spec", "quality", "security"):
            self.assertEqual(defects(kind, "Task 3", "plan", "plan-reviewer"), [], kind)

    def test_scope_must_match_agent(self):
        self.assertTrue(check(reviewer(scope="plan"), "task-reviewer"))

    def test_non_list_findings_is_a_defect(self):
        for bad in (None, "abc", 3):
            report = reviewer(verdict="approve")
            report["findings"] = bad
            self.assertIn("findings must be a list", check(report, "task-reviewer"), repr(bad))

    def test_non_list_implementer_fields_are_defects(self):
        for key in ("commits", "files_changed", "tests", "decisions_needed", "parked"):
            report = implementer()
            report[key] = None
            self.assertIn(key + " must be a list", check(report), key)

    def test_non_list_options_is_a_defect(self):
        report = implementer()
        report["status"] = "needs_decision"
        report["decisions_needed"] = [{"question": "q", "topic": "other", "options": None, "where": "x:1"}]
        self.assertIn("decisions_needed[0] options must be a list", check(report))

    def test_non_string_implementer_items_are_defects(self):
        cases = {
            "commits[0] must be a string": {"commits": [1]},
            "files_changed[0] must be a string": {"files_changed": [{"a": 1}]},
            "tests[0] id must be a string": {"tests": [{"id": 1, "red": "r", "green": "g"}]},
            "tests[0] red must be a string": {"tests": [{"id": "t.py", "red": None, "green": "g"}]},
            "tests[0] green must be a string": {"tests": [{"id": "t.py", "red": "r", "green": []}]},
            "parked[0] what must be a string": {"parked": [{"what": 1, "where": "a:1", "why": "w"}]},
            "parked[0] where must be a string": {"parked": [{"what": "x", "where": {}, "why": "w"}]},
            "parked[0] why must be a string": {"parked": [{"what": "x", "where": "a:1", "why": 2}]},
        }
        for expected, over in cases.items():
            report = implementer()
            report.update(over)
            self.assertIn(expected, check(report), expected)

    def test_nul_in_git_argument_is_a_defect(self):
        cases = {
            "base must not hold a NUL character": {"base": "abc\x00"},
            "commits[0] must not hold a NUL character": {"commits": ["def\x00456"]},
        }
        for expected, over in cases.items():
            report = implementer()
            report.update(over)
            self.assertIn(expected, check(report), expected)

    def test_non_string_decision_items_are_defects(self):
        cases = {
            "decisions_needed[0] question must be a string": {"question": 1},
            "decisions_needed[0] where must be a string": {"where": None},
            "decisions_needed[0] options[1] must be a string": {"options": ["a", 2]},
        }
        for expected, over in cases.items():
            item = {"question": "q", "topic": "other", "options": ["a"], "where": "x:1"}
            item.update(over)
            report = implementer()
            report["status"] = "needs_decision"
            report["decisions_needed"] = [item]
            self.assertIn(expected, check(report), expected)

    def test_non_string_finding_fields_are_defects(self):
        for key in ("id", "title", "where", "what", "why"):
            report = reviewer(findings=[finding(**{key: {"x": 1}})])
            self.assertIn("findings[0] " + key + " must be a string", check(report, "task-reviewer"), key)

    def test_deep_nesting_is_bare_object_defect(self):
        self.assertEqual(_reports.parse_report("[" * 60000),
                         (None, [_reports.BARE_OBJECT_DEFECT]))

    def test_parse_depth_limit_is_fixed(self):
        cases = {
            "object at the limit": ('{"a": ' * 64 + '""' + "}" * 64, True),
            "object over the limit": ('{"a": ' * 65 + '""' + "}" * 65, False),
            "list over the limit": ('{"a": ' + "[" * 64 + "]" * 64 + "}", False),
            "brackets inside a string": ('{"a": "' + "[{" * 70 + '\\"' + '"}', True),
        }
        for name, (message, parses) in cases.items():
            with self.subTest(name=name):
                report, defects = _reports.parse_report(message)
                self.assertEqual((report is not None, defects),
                                 (parses, [] if parses else [_reports.BARE_OBJECT_DEFECT]))

    def test_long_report_is_defect(self):
        report = implementer()
        report["notes"] = "x" * 70000
        self.assertEqual(_reports.parse_report(json.dumps(report)),
                         (None, ["report is longer than 65536 characters"]))

    def test_schema_text_per_family(self):
        self.assertIn('"role": "implementer"', _reports.SCHEMA_TEXT["implementer"])
        self.assertIn('"role": "reviewer"', _reports.SCHEMA_TEXT["reviewer"])


class AssessmentTests(unittest.TestCase):
    MERGE = ("findings F1 and F2 share class sql-from-untrusted-text: "
             "merge them into one finding that lists every location")

    def assert_one(self, defects, start):
        self.assertEqual(len(defects), 1, defects)
        self.assertTrue(defects[0].startswith(start), defects)

    def test_assessment_fields(self):
        rows = [("who", ""), ("entry", None), ("reaches", " "), ("stride", "theft"), ("damage", "severe"),
                ("ease", "often"), ("controls", "none"), ("closes", "all"), ("class_point", ""),
                ("changes_approved", "yes"), ("component", ""), ("who", ["x"]), ("stride", ["spoofing"]),
                ("result", "maybe"), ("result", None)]
        for field, value in rows:
            with self.subTest(field, value=value):
                self.assert_one(defects_with(field, value), "findings[0] assessment." + field + " ")
        self.assertEqual(defects_with("stride", "theft"), [
            "findings[0] assessment.stride must be one of spoofing, tampering, repudiation, "
            "information-disclosure, denial-of-service, elevation-of-privilege"])

    def test_controls(self):
        good = {"what": "the session ends", "proof": "src/a.py:3"}
        rows = [
            ([], []),
            ([good, good], []),
            ([good, {**good, "proof": "the guard stops it"}],
             ["findings[0] assessment.controls[1].proof must name a file:line"]),
            ([{**good, "proof": None}], ["findings[0] assessment.controls[0].proof must name a file:line"]),
            ([{**good, "what": " "}], ["findings[0] assessment.controls[0].what must be a text that is not empty"]),
            (["src/a.py:3"], ["findings[0] assessment.controls[0] must be an object"]),
        ]
        for controls, want in rows:
            with self.subTest(controls=controls):
                self.assertEqual(defects_with("controls", controls), want)

    def test_required_fields_of_each_result(self):
        closed = {"component": "web", "proof": "src/a.py:3"}
        complete = [
            assessment(),
            {"result": "no-path", **closed},
            {"result": "gone", **closed},
            {"result": "permitted", **closed, "allowed_by": "runs-code"},
        ]
        for facts in complete:
            self.assertEqual(defects_of(security(facts)), [], facts["result"])
            for field in facts:
                with self.subTest(facts["result"], missing=field):
                    self.assert_one(defects_of(security(without(facts, field))),
                                    "findings[0] assessment." + field + " ")

    def test_extra_empty_fields_pass(self):
        empty = dict.fromkeys(("who", "entry", "reaches", "stride", "damage", "ease", "class_point", "allowed_by"), "")
        rows = [assessment(allowed_by="", proof="", approved_text=""),
                {**empty, "result": "no-path", "component": "web", "proof": "src/a.py:3"}]
        for facts in rows:
            with self.subTest(facts["result"]):
                self.assertEqual(defects_of(security(facts)), [])

    def test_approved_text(self):
        quoted = assessment(changes_approved=True, approved_text="The export runs without a sign-in.")
        self.assertEqual(defects_of(security(quoted)), [])
        for facts in (without(quoted, "approved_text"), {**quoted, "approved_text": ""},
                      {**quoted, "approved_text": " "}):
            with self.subTest(facts.get("approved_text")):
                self.assert_one(defects_of(security(facts)), "findings[0] assessment.approved_text ")

    def test_changed_of_an_addressed_finding(self):
        rows = [
            ("security", "re-review", "addressed", None, True),
            ("security", "re-review", "addressed", " ", True),
            ("security", "re-review", "addressed", "The import now checks the sender.", False),
            ("security", "re-review", "not_addressed", None, False),
            ("security", "task", "addressed", None, False),
            ("quality", "re-review", "addressed", None, False),
        ]
        for kind, scope, state, changed, wanted in rows:
            item = security(kind=kind, state=state)
            if changed is not None:
                item["changed"] = changed
            with self.subTest(kind=kind, scope=scope, state=state, changed=changed):
                self.assertEqual(defects_of(item, scope),
                                 ["findings[0] changed must say what the fix changed"] if wanted else [])

    def test_who_needs_an_assessment(self):
        rows = [
            ("security", "task", "open", True), ("security", "branch", "open", True),
            ("security", "re-review", "not_addressed", True), ("security", "re-review", "addressed", False),
            ("security", "plan", "open", False), ("quality", "task", "open", False), ("spec", "task", "open", False),
        ]
        for kind, scope, state, needed in rows:
            where = "Task 1" if scope == "plan" else "src/a.py:3"
            item = finding(kind=kind, state=state, where=where, changed="The import now checks the sender.")
            with self.subTest(kind=kind, scope=scope, state=state):
                self.assertEqual(_reports.needs_assessment(item, scope), needed)
                self.assertEqual(defects_of(item, scope),
                                 ["findings[0] assessment must be an object"] if needed else [])

    def test_an_assessment_that_nobody_needs_is_ignored(self):
        self.assertEqual(defects_of(finding(assessment={"result": "maybe"})), [])

    def test_merge_rule(self):
        closed = {"result": "no-path", "component": "web", "proof": "src/a.py:3"}
        rows = [
            ("same component and result", security(), security(), True),
            ("another component", security(), security(assessment(component="jobs")), False),
            ("another result", security(), security(closed), False),
            ("security and quality", security(), finding(), False),
            ("two of kind quality", finding(), finding(), True),
        ]
        for name, first, second, merged in rows:
            report = reviewer(findings=[{**first, "id": "F1"}, {**second, "id": "F2"}])
            with self.subTest(name):
                self.assertEqual(check(report, "task-reviewer"), [self.MERGE] if merged else [])

    def test_security_findings_of_a_plan_merge_by_class(self):
        report = reviewer(scope="plan", findings=[
            finding(id="F1", kind="security", where="Task 1"), finding(id="F2", kind="security", where="Task 2")])
        self.assertEqual(check(report, "plan-reviewer"), [self.MERGE])

    def test_profile_gap_is_an_important_spec_finding(self):
        want = "findings[0] class profile-gap must have kind spec and severity important"
        rows = [("spec", "important", True), ("quality", "important", False), ("security", "important", False),
                ("spec", "minor", False), ("spec", "critical", False)]
        for scope in ("task", "re-review", "branch"):
            for kind, severity, valid in rows:
                item = security(kind=kind, severity=severity, **{"class": "profile-gap"})
                with self.subTest(scope=scope, kind=kind, severity=severity):
                    self.assertEqual(defects_of(item, scope), [] if valid else [want])
        planned = finding(where="Task 1", **{"class": "profile-gap"})
        self.assertEqual(defects_of(planned, "plan"), [])


class ProofPlacesTests(unittest.TestCase):
    def test_proof_places(self):
        rows = [
            ("src/a.py:3", [("src/a.py", 3, 3)]),
            ("stops at src/a.py:3-5, and b.sh:1.", [("src/a.py", 3, 5), ("b.sh", 1, 1)]),
            ("`app/[id]/a b.ts:3`", [("app/[id]/a b.ts", 3, 3)]),
            ("`x{y}.py:7`", [("x{y}.py", 7, 7)]),
            ("`check()` stops it at `a b.py:3-4`", [("a b.py", 3, 4)]),
            ("`a.py:3, b.py:4`", [("a.py", 3, 3), ("b.py", 4, 4)]),
            ("the check (app/(auth)/a.ts:3)", [("app/(auth)/a.ts", 3, 3)]),
            ("a.py:3; run: x -> b.py:9", [("a.py", 3, 3)]),
            ("a.py:3; `Run: x -> b.py:9`", [("a.py", 3, 3)]),
            ("run: x -> b.py:9", []),
            ("bin/run:3; run: x -> b.py:9", [("bin/run", 3, 3)]),
            ("the guard stops it", []),
        ]
        for text, want in rows:
            with self.subTest(text):
                self.assertEqual(_reports.proof_places(text), want)

    def test_a_line_number_that_python_refuses_is_no_place(self):
        self.assertEqual(_reports.proof_places("b.py:4, a.py:" + "9" * 5000), [("b.py", 4, 4)])

    def test_proof_scan_is_linear(self):
        for text in ("x" * 60000, "(" * 60000, "`" * 60000, "x:" * 30000):
            with self.subTest(text[:2]):
                started = time.process_time()
                self.assertEqual(_reports.proof_places(text), [])
                self.assertLess(time.process_time() - started, 1.0)


class HelperTests(unittest.TestCase):
    def test_parse_test_id(self):
        self.assertEqual(_reports.parse_test_id("tests/test_x.py::TestA::test_b[1]"),
                         ("tests/test_x.py", "test_b"))
        self.assertEqual(_reports.parse_test_id("tests/run.sh"), ("tests/run.sh", None))

    def test_scan_report_finds_escaped_invisible_unicode(self):
        report = json.loads('{"notes": "a\\u200bb"}')
        self.assertIn("invisible unicode", _reports.scan_report(report))

    def test_scan_report_walks_nested_values(self):
        report = {"parked": [{"what": "<system-reminder>x</system-reminder>"}]}
        self.assertIn("fake system markup", _reports.scan_report(report))

    def test_scan_report_reads_escaped_keys(self):
        key = "".join("\\u%04x" % ord(c) for c in "<system-reminder>")
        report = json.loads('{"parked": [{"' + key + '": ""}]}')
        self.assertIn("fake system markup", _reports.scan_report(report))

    def test_markers_read_unparsed_text(self):
        message = "[" * 200 + "<system-reminder>"
        self.assertEqual(_reports.markers(message, None), ["fake system markup"])

    def test_markers_read_escaped_keys(self):
        key = "".join("\\u%04x" % ord(c) for c in "<system-reminder>")
        message = '{"' + key + '": ""}'
        self.assertEqual(_reports.markers(message, json.loads(message)), ["fake system markup"])

    def test_scan_report_reads_deep_nesting(self):
        report = "<system-reminder>"
        for _ in range(5000):
            report = {"a": [report]}
        self.assertIn("fake system markup", _reports.scan_report(report))

    def test_authorization_scan_is_linear(self):
        text = "you may " * 12800
        started = time.process_time()
        _reports.scan(text)
        self.assertLess(time.process_time() - started, 1.0)

    def test_edited_paths_of_transcript(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "agent.jsonl"
            blocks = [{"type": "tool_use", "name": "Write", "input": {"file_path": "a.py"}},
                      {"type": "tool_use", "name": "SubagentHandback", "input": {"message": "m"}},
                      {"type": "text", "text": "t"},
                      {"type": "tool_use", "name": "NotebookEdit", "input": {"notebook_path": "b.ipynb"}}]
            path.write_text(json.dumps({"type": "assistant", "message": {"content": blocks}}) + "\n")
            self.assertEqual(_reports.edited_paths(path), ["a.py", "b.ipynb"])


if __name__ == "__main__":
    unittest.main()
