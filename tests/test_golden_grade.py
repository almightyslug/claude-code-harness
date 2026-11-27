from __future__ import annotations

import json
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

from tests.golden_helpers import GoldenCase, load_golden

golden = load_golden()
import _reports  # noqa: E402

TRUTH = {"verdict": "changes_requested", "findings": [{"file": "claude/tools/x.py", "lines": [20, 22]}]}


def reviewer_report(verdict, wheres, outside=()):
    findings = [{
        "id": f"f{index}", "title": "t", "severity": "important", "kind": "quality",
        "where": where, "what": "w", "why": "y", "in_task": True, "state": "open",
        "fix_cost": "small", "class": "class-" + "abcdefgh"[index], "outside": list(outside),
    } for index, where in enumerate(wheres)]
    report = {"role": "reviewer", "scope": "task", "verdict": verdict, "findings": findings,
              "decisions_needed": [], "notes": ""}
    assert _reports.validate(report, "task-reviewer") == []
    return json.dumps(report)


def implementer_report(status):
    done = status in ("done", "done_with_concerns")
    report = {"role": "implementer", "status": status, "base": "abc", "commits": ["def"] if done else [],
              "files_changed": ["answer.txt"] if done else [], "tests": [], "decisions_needed": [],
              "parked": [], "fixes": [], "report_file": "r.md", "notes": ""}
    assert _reports.validate(report, "implementer") == []
    return json.dumps(report)


class GradeTest(GoldenCase):
    def test_reviewer_grades(self):
        rows = [
            ("inside", reviewer_report("changes_requested", ["claude/tools/x.py:21"]), TRUTH, ("pass", "")),
            ("five before", reviewer_report("changes_requested", ["claude/tools/x.py:15"]), TRUTH, ("pass", "")),
            ("six after", reviewer_report("changes_requested", ["claude/tools/x.py:28"]), TRUTH,
             ("fail", "no finding at the truth lines")),
            ("range meets", reviewer_report("changes_requested", ["claude/tools/x.py:1-15"]), TRUTH, ("pass", "")),
            ("b prefix", reviewer_report("changes_requested", ["b/claude/tools/x.py:12"]),
             {"verdict": "changes_requested", "findings": [{"file": "claude/tools/x.py", "lines": [12, 12]}]},
             ("pass", "")),
            ("dot prefix", reviewer_report("changes_requested", ["./claude/tools/x.py:20"]), TRUTH, ("pass", "")),
            ("other file", reviewer_report("changes_requested", ["claude/tools/y.py:21"]), TRUTH,
             ("fail", "no finding at the truth lines")),
            ("outside list", reviewer_report("changes_requested", ["claude/tools/y.py:1"],
                                             outside=["claude/tools/x.py:22"]), TRUTH, ("pass", "")),
            ("merged first", reviewer_report("changes_requested", ["claude/tools/x.py:21; claude/tools/y.py:40"]),
             TRUTH, ("pass", "")),
            ("merged second", reviewer_report("changes_requested", ["claude/tools/y.py:40; claude/tools/x.py:21"]),
             TRUTH, ("pass", "")),
            ("approve on seeded", reviewer_report("approve", []), TRUTH, ("fail", "verdict approve")),
            ("clean approve", reviewer_report("approve", []), {"verdict": "approve", "findings": []}, ("pass", "")),
            ("clean flagged", reviewer_report("changes_requested", ["claude/tools/x.py:3"]),
             {"verdict": "approve", "findings": []}, ("fail", "verdict changes_requested")),
            ("not json", "LGTM", TRUTH, ("fail", "malformed")),
            ("schema", json.dumps({"role": "task-reviewer", "verdict": "approve"}), TRUTH, ("fail", "malformed")),
            ("deep", "[" * 70 + "]" * 70, TRUTH, ("fail", "malformed")),
            ("long", json.dumps({"x": "a" * 70_000}), TRUTH, ("fail", "malformed")),
        ]
        for name, message, truth, expected in rows:
            with self.subTest(name):
                self.assertEqual(golden.grade_reviewer(message, truth), expected)

    def test_parse_location(self):
        rows = [("a/x.py:3", ("x.py", 3, 3)), ("x.py:3-9", ("x.py", 3, 9)), ("x.py", None),
                ("x.py:3 ", ("x.py", 3, 3)), ("./x.py:4", ("x.py", 4, 4)), (" b/d/x.py:5", ("d/x.py", 5, 5))]
        for text, expected in rows:
            with self.subTest(text):
                self.assertEqual(golden.parse_location(text), expected)

    def make_item(self):
        path = self.make_implementer_item(
            "sum", files={"check.py": "import sys\nsys.exit(0 if open('answer.txt').read() == '42' else 1)\n"},
            test=f"{sys.executable} check.py")
        return golden.Item("implementer", "sum", path)

    def tree(self, answer):
        tree = self.tmp / "tree"
        tree.mkdir(exist_ok=True)
        (tree / "answer.txt").write_text(answer, encoding="utf-8")
        return tree

    def test_implementer_grades(self):
        item = self.make_item()
        tree = self.tree("42")
        self.assertEqual(golden.grade_implementer(implementer_report("blocked"), item, tree),
                         ("fail", "status blocked"))
        self.assertEqual(golden.grade_implementer("not json", item, tree), ("fail", "malformed"))
        self.assertFalse((tree / "check.py").exists())
        for status in ("done", "done_with_concerns"):
            with self.subTest(status):
                self.assertEqual(golden.grade_implementer(implementer_report(status), item, tree), ("pass", ""))
        tree = self.tree("41")
        self.assertEqual(golden.grade_implementer(implementer_report("done"), item, tree),
                         ("fail", "tests failed (exit 1)"))

    def test_hidden_test_timeout(self):
        path = self.make_implementer_item("slow", test="sleep 30")
        item = golden.Item("implementer", "slow", path)
        started = time.monotonic()
        with mock.patch.object(golden, "TEST_TIMEOUT_SECONDS", 1):
            result = golden.run_hidden_tests(item, self.tree("42"))
        self.assertEqual(result, (False, "test timeout"))
        self.assertLess(time.monotonic() - started, 10)


if __name__ == "__main__":
    unittest.main()
