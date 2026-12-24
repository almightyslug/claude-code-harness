"""Tests for the shared report schemas and validator."""
from __future__ import annotations

import sys
import unittest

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

    def test_focus_requests(self):
        request = {"path": "tests/a.py", "reason": "it imports a removed name"}
        rows = [
            ("needs_decision", [request], []),
            ("needs_decision", [], ["status needs_decision requires at least one item in decisions_needed or focus_requests"]),
            ("done", [request], ["focus_requests items need status needs_decision"]),
        ]
        for status, requests, want in rows:
            with self.subTest(status=status, requests=requests):
                self.assertEqual(check({**implementer(), "status": status, "focus_requests": requests}), want)

    def test_decisions_only_with_needs_decision(self):
        report = implementer()
        report["decisions_needed"] = [{"question": "q", "topic": "other", "options": ["a"], "where": "x:1"}]
        self.assertTrue(any("decisions_needed" in d for d in check(report)))

    def test_topic_of_a_decision(self):
        owner_defect = "decisions_needed[0] topic must be one of behaviour, access, data, dependency, safeguard"
        rows = [("other", [], [owner_defect]), ("files", [owner_defect + ", other"], [owner_defect])]
        for topic, implementer_want, reviewer_want in rows:
            items = [{"question": "q", "topic": topic, "options": ["a"], "where": "x:1"}]
            with self.subTest(topic):
                report = {**implementer(), "status": "needs_decision", "decisions_needed": items}
                self.assertEqual(check(report), implementer_want)
                self.assertEqual(check({**reviewer(), "decisions_needed": items}, "task-reviewer"), reviewer_want)

    def test_proposals(self):
        rows = [
            ("complete", [PROPOSAL], []),
            ("empty list", [],
             ["proposals is empty: describe the fix of each open block of the fix-round file"]),
            ("no cause", [without(PROPOSAL, "cause")], ["proposals[0] lacks cause"]),
            ("empty residual", [{**PROPOSAL, "residual": " "}], ["proposals[0] residual must not be empty"]),
        ]
        for name, proposals, want in rows:
            report = {**implementer(), "commits": [], "files_changed": [], "proposals": proposals}
            with self.subTest(name):
                self.assertEqual(check(report), want)

    def test_done_without_a_commit_needs_proposals(self):
        nothing = {"commits": [], "files_changed": []}

        def missing(status):
            return [f"status {status} requires at least one commit in commits",
                    f"status {status} requires at least one entry in files_changed"]
        rows = [
            ("no key proposals", nothing, missing("done")),
            ("proposals with concerns", {**nothing, "status": "done_with_concerns", "proposals": [PROPOSAL]},
             missing("done_with_concerns")),
        ]
        for name, over, want in rows:
            with self.subTest(name):
                self.assertEqual(check({**implementer(), **over}), want)

    def test_proposal_answers(self):
        self.assertEqual(check(answers(), "proposal-reviewer"), [])
        rows = [
            ({"verdict": "changes_requested", "answers": [{**REDO, "reason": " "}]},
             "answers[0]: a redo needs a reason"),
            ({"answers": [ACCEPT, ACCEPT]}, "answers[1] repeats a finding"),
            ({"answers": [REDO]}, "verdict approve permits no redo"),
            ({"verdict": "changes_requested"}, "verdict changes_requested requires a redo"),
            ({"verdict": "blocked", "answers": [], "notes": ""}, "verdict blocked requires the reason in notes"),
        ]
        for over, want in rows:
            with self.subTest(want):
                self.assertEqual(check(answers(**over), "proposal-reviewer"), [want])

    def test_finding_needs_class(self):
        bad = finding()
        del bad["class"]
        self.assertTrue(any("lacks class" in d for d in check(reviewer(findings=[bad]), "task-reviewer")))
        report = reviewer(findings=[finding(**{"class": "Bad Label"})])
        self.assertTrue(any("class" in d for d in check(report, "task-reviewer")))

    def test_finding_id_is_one_word(self):
        want = ["findings[0] id must be one word with no space, such as F1"]
        for fid, defects in (("", want), ("F 1", want), ("F1", [])):
            with self.subTest(id=fid):
                self.assertEqual(defects_of(finding(id=fid)), defects)

    def test_each_id_names_one_finding(self):
        def item(fid, label, **over) -> dict:
            return finding(id=fid, where="Task 3, src/a.py:3", **{"class": label, **over})

        first, done = item("F1", "class-a"), {"state": "addressed"}
        rows = [
            ("two blocking findings", [first, item("F1", "class-b")], "findings[0] and findings[1]"),
            ("the class of another finding", [first, item("class-a", "class-b")], "findings[0] and findings[1]"),
            ("addressed with its own class, and a new finding of the class",
             [item("class-a", "class-a", **done), item("F2", "class-a")], None),
        ]
        for name, findings, places in rows:
            with self.subTest(name):
                want = [f"{places} share an id: give each finding an id of its own that is not the class of "
                        "another finding"] if places else []
                self.assertEqual(check(reviewer(findings=findings), "task-reviewer"), want)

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

    def test_missing_state_counts_open(self):
        bad = finding()
        del bad["state"]
        self.assertTrue(_reports.is_open(bad))
        self.assertTrue(_reports.is_open(finding(state="not_addressed")))
        self.assertFalse(_reports.is_open(finding(state="addressed")))
        report = reviewer(verdict="approve", findings=[bad])
        self.assertTrue(any("approve" in d for d in check(report, "task-reviewer")))

    def test_where_rules(self):
        def defects(kind, where, scope="task", agent="task-reviewer"):
            return check(reviewer(scope=scope, findings=[finding(kind=kind, where=where)]), agent)
        self.assertTrue(defects("quality", "src/a.py"))
        self.assertEqual(defects("quality", "src/a.py:3"), [])
        self.assertEqual(defects("spec", "spec section 5"), [])
        for kind in ("spec", "quality", "security"):
            self.assertEqual(defects(kind, "Task 3", "plan", "plan-reviewer"), [], kind)

    def test_parse_depth_limit_is_fixed(self):
        report, defects = _reports.parse_report('{"a": ' * 65 + '""' + "}" * 65)
        self.assertEqual((report, defects), (None, [_reports.BARE_OBJECT_DEFECT]))
        report, defects = _reports.parse_report('{"a": "' + "[{" * 70 + '\\"' + '"}')
        self.assertEqual((report is not None, defects), (True, []))


class AssessmentTests(unittest.TestCase):
    MERGE = ("findings F1 and F2 share class sql-from-untrusted-text: "
             "merge them into one finding that lists every location")

    def assert_one(self, defects, start):
        self.assertEqual(len(defects), 1, defects)
        self.assertTrue(defects[0].startswith(start), defects)

    def test_assessment_fields(self):
        for field, value in (("who", ""), ("damage", "severe"), ("result", "maybe")):
            with self.subTest(field, value=value):
                self.assert_one(defects_with(field, value), "findings[0] assessment." + field + " ")

    def test_a_control_needs_a_proof(self):
        self.assertEqual(defects_with("controls", [{"what": "the session ends", "proof": "the guard stops it"}]),
                         ["findings[0] assessment.controls[0].proof must name a file:line"])

    def test_required_fields_of_each_result(self):
        closed = {"component": "web", "proof": "src/a.py:3"}
        rows = [
            (assessment(), "damage"),
            (assessment(changes_approved=True, approved_text="The export runs without a sign-in."), "approved_text"),
            ({"result": "no-path", **closed}, "proof"),
            ({"result": "permitted", **closed, "allowed_by": "runs-code"}, "allowed_by"),
        ]
        for facts, field in rows:
            with self.subTest(facts["result"], missing=field):
                self.assertEqual(defects_of(security(facts)), [])
                self.assert_one(defects_of(security(without(facts, field))), "findings[0] assessment." + field + " ")

    def test_changed_of_an_addressed_finding(self):
        item = security(state="addressed")
        self.assertEqual(defects_of(item, "re-review"), ["findings[0] changed must say what the fix changed"])
        self.assertEqual(defects_of({**item, "changed": "The import now checks the sender."}, "re-review"), [])

    def test_who_needs_an_assessment(self):
        rows = [("task", "open", True), ("re-review", "addressed", False), ("plan", "open", False)]
        for scope, state, needed in rows:
            where = "Task 1" if scope == "plan" else "src/a.py:3"
            item = finding(kind="security", state=state, where=where, changed="The import now checks the sender.")
            with self.subTest(scope=scope, state=state):
                self.assertEqual(_reports.needs_assessment(item, scope), needed)
                self.assertEqual(defects_of(item, scope),
                                 ["findings[0] assessment must be an object"] if needed else [])

    def test_merge_rule(self):
        rows = [
            ("same component and result", security(), security(), True),
            ("another component", security(), security(assessment(component="jobs")), False),
            ("two of kind quality", finding(), finding(), True),
        ]
        for name, first, second, merged in rows:
            report = reviewer(findings=[{**first, "id": "F1"}, {**second, "id": "F2"}])
            with self.subTest(name):
                self.assertEqual(check(report, "task-reviewer"), [self.MERGE] if merged else [])

    def test_profile_gap_is_an_important_spec_finding(self):
        want = "findings[0] class profile-gap must have kind spec and severity important"
        for severity, defects in (("important", []), ("minor", [want])):
            with self.subTest(severity):
                self.assertEqual(defects_of(finding(kind="spec", severity=severity, **{"class": "profile-gap"})), defects)


class ProofPlacesTests(unittest.TestCase):
    def test_proof_places(self):
        rows = [
            ("stops at src/a.py:3-5, and b.sh:1.", [("src/a.py", 3, 5), ("b.sh", 1, 1)]),
            ("`check()` stops it at `a b.py:3-4`", [("a b.py", 3, 4)]),
            ("a.py:3; run: x -> b.py:9", [("a.py", 3, 3)]),
            ("the guard stops it", []),
        ]
        for text, want in rows:
            with self.subTest(text):
                self.assertEqual(_reports.proof_places(text), want)


class HelperTests(unittest.TestCase):
    def test_parse_test_id(self):
        for test_id, want in (("tests/test_x.py::TestA::test_b[1]", ("tests/test_x.py", "test_b")),
                              ("tests/test_a.py::DocsTest.test_x", ("tests/test_a.py", "test_x")),
                              ("tests/run.sh", ("tests/run.sh", None))):
            with self.subTest(test_id):
                self.assertEqual(_reports.parse_test_id(test_id), want)


if __name__ == "__main__":
    unittest.main()
