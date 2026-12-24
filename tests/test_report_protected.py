"""Tests for report.py about a protected file in the final review: the lines of check, and keep-closed."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.helpers import GIT_ENV, TOOLS, git, git_repo, write
from tests.test_report_route import finding, head_commit, security

sys.path.insert(0, str(TOOLS))
from _findings_log import entry_values, log_entry, split_entries  # noqa: E402
from _stage_questions import KEEP_CLOSED  # noqa: E402

FIRST = "protected file: CLAUDE.md\n"
ASK = "protected file: ask with the id file:CLAUDE.md\n"
ACCEPTED = "accepted by the owner"
REASON = "the owner kept CLAUDE.md closed"
NOT_KEPT = "no answer of the owner keeps {} closed"


class ProtectedCase(unittest.TestCase):
    def setUp(self) -> None:
        self.prepare()

    def prepare(self) -> None:
        """Make a new repository, workspace and gate folder, so that each row of a table starts alone."""
        self.work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.work, ignore_errors=True)
        self.repo = self.work / "repo"
        self.repo.mkdir()
        git_repo(self.repo)
        write(self.repo, "docs/plan-x.md", "plan\n")
        write(self.repo, "src/a.py", "x = 1\ny = 2\n")
        git(self.repo, "add", "--", ".")
        git(self.repo, "commit", "-q", "-m", "files")
        self.workspace = self.repo / ".superpowers" / "sdd" / "plan-x"
        self.log = self.repo / "docs" / "superpowers" / "findings" / "plan-x.md"
        self.script = self.work / "sdd-workspace"
        self.script.write_text(f'#!/bin/bash\necho "{self.workspace}"\n')

    def run_tool(self, *args: str) -> subprocess.CompletedProcess:
        env = {**os.environ, **GIT_ENV, "TMPDIR": str(self.work), "SDD_WORKSPACE_SCRIPT": str(self.script)}
        return subprocess.run([sys.executable, str(TOOLS / "report.py"), *args], cwd=self.repo, env=env,
                              capture_output=True, text=True, timeout=60)

    def save(self, report: dict) -> str:
        path = self.work / "report.json"
        path.write_text(json.dumps(report))
        return str(path)


class CheckLinesTest(ProtectedCase):
    def check(self, status: str, *paths: str) -> subprocess.CompletedProcess:
        head = head_commit(self.repo)
        report = {"role": "implementer", "status": status, "base": head, "commits": [], "files_changed": [],
                  "tests": [], "decisions_needed": [], "parked": [], "fixes": [], "report_file": "", "notes": "",
                  "focus_requests": [{"path": path, "reason": "the rule is there"} for path in paths]}
        return self.run_tool("check", self.save(report), "--agent", "a1", "--agent-type", "implementer",
                             "--base", head)

    def test_the_lines_about_a_protected_file(self) -> None:
        request = ("needs_decision", "CLAUDE.md")
        rows = [
            # name, reports of one agent in their order, output of the last one
            ("first request", [request], FIRST),
            ("same request", [request, request], ASK),
            ("blocked after the request", [request, ("blocked",)], ASK),
            ("a file that is not protected", [("needs_decision", "src/a.py")], ""),
        ]
        for name, reports, output in rows:
            with self.subTest(name):
                self.prepare()
                for report in reports:
                    res = self.check(*report)
                self.assertEqual((res.returncode, res.stdout), (0, output), res.stderr)


class KeepClosedTest(ProtectedCase):
    def owner_state(self, **over: object) -> None:
        record = {"matter": "file:CLAUDE.md", "task": None, "question": "q", "option": 1, "label": KEEP_CLOSED,
                  "text": None, "by": "owner", "call": 1, **over}
        write(self.repo, ".superpowers/stages/plan-x/final-review.json", json.dumps({"answers": [record]}))

    def route(self, scope: str, rnd: int, *findings: dict) -> str:
        """Route a review with the findings and return the output."""
        agent_type = "branch-reviewer" if scope == "branch" else "re-reviewer"
        report = {"role": "reviewer", "scope": scope, "findings": findings, "decisions_needed": [], "notes": "",
                  "verdict": "changes_requested" if any(item["severity"] != "minor" for item in findings)
                  else "approve"}
        head = head_commit(self.repo)
        base = ("--fix-base", head) if scope == "re-review" else ()
        res = self.run_tool("route", self.save(report), "--agent", "r1", "--agent-type", agent_type, "--plan",
                            "docs/plan-x.md", "--head", head, *base, "--round", str(rnd))
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        return res.stdout

    def keep_closed(self, *target: str, path: str = "CLAUDE.md") -> subprocess.CompletedProcess:
        return self.run_tool("keep-closed", "--plan", "docs/plan-x.md", "--path", path, *target)

    def write_entry(self, item: dict, status: str | None, **extra: str) -> None:
        self.log.parent.mkdir(parents=True, exist_ok=True)
        self.log.write_text("# Findings log: plan-x\n\n" + log_entry(3, item, "final review", status, extra=extra))

    def entries(self) -> list[dict[str, str]]:
        return [entry_values(entry) for entry in split_entries(self.log.read_text())[1:]] if self.log.exists() else []

    def test_keep_closed_an_entry(self) -> None:
        self.owner_state()
        self.write_entry(finding("F3"), "open after cap", Reason="two fix rounds did not close it")
        [before] = self.entries()
        for _ in range(2):
            res = self.keep_closed("--entry", "F3")
            self.assertEqual((res.returncode, res.stderr), (0, ""))
            self.assertEqual(self.entries(), [{**before, "Status": ACCEPTED, "Reason": REASON}])

    def test_keep_closed_is_refused(self) -> None:
        plain, dangerous = finding("F2"), security(id="F2")
        rows = [
            # name, finding, values of the record, path, part of the cause
            ("an answer of the stage", plain, {"by": "stage"}, "CLAUDE.md", NOT_KEPT.format("CLAUDE.md")),
            ("another path", plain, {}, ".mcp.json", NOT_KEPT.format(".mcp.json")),
            ("a dangerous path", dangerous, {}, "CLAUDE.md", "critical or high"),
        ]
        for name, item, answer, path, cause in rows:
            for target in (("--finding", "F2"), ("--entry", "F3")):
                with self.subTest(name, target=target[0]):
                    self.prepare()
                    if target[0] == "--finding":
                        self.route("branch", 0, item)
                    else:
                        judged = {"Assessment": json.dumps({"result": "path", "level": "high"})}
                        self.write_entry(item, "open after cap", **(judged if item is dangerous else {}))
                    self.owner_state(**answer)
                    before = self.entries()
                    res = self.keep_closed(*target, path=path)
                    self.assertEqual((res.returncode, res.stdout), (1, ""), res.stderr)
                    self.assertIn(cause, res.stderr)
                    self.assertTrue(res.stderr.startswith("report.py: "), res.stderr)
                    self.assertEqual(self.entries(), before)

    def test_an_old_id_closes_no_other_finding(self) -> None:
        self.route("branch", 0, finding("F2"))
        self.owner_state()
        newer = {"findings": [finding("F2", title="Another defect")]}
        (self.workspace / "final-findings-1.json").write_text(json.dumps(newer))
        res = self.keep_closed("--finding", "F2")
        self.assertEqual(res.returncode, 1)
        self.assertIn("F2", res.stderr)
        self.assertEqual(self.entries(), [])

    def test_a_finding_that_stays_undone_is_not_routed_again(self) -> None:
        kept = finding("F2", state="not_addressed")
        self.route("branch", 0, finding("F2"))
        self.owner_state()
        self.keep_closed("--finding", "F2")
        before = self.log.read_text()
        for rnd in (1, 2):
            with self.subTest(rnd):
                self.assertIn("logged: 0\nfix-round: none\n", self.route("re-review", rnd, kept))
                self.assertEqual(self.log.read_text(), before)
        self.assertNotIn("fix-round: none", self.route("re-review", 1, kept, finding("F5")))
        blocks = (self.workspace / "final-fix-round.md").read_text()
        self.assertIn("## F5. ", blocks)
        self.assertNotIn("## F2. ", blocks)

    def test_a_security_finding_at_a_closed_place(self) -> None:
        for name, item, line in (("medium", security("minor", "medium"), "logged: 0\nfix-round: none"),
                                 ("high", security(), "final-fix-round.md")):
            with self.subTest(name):
                self.prepare()
                self.write_entry(item, ACCEPTED, Reason=REASON)
                self.assertIn(line, self.route("branch", 0, item))
                self.assertEqual(len(self.entries()), 1)

    def test_another_accepted_entry_closes_no_place(self) -> None:
        self.write_entry(finding("F2"), ACCEPTED, Reason="the owner accepted the stop")
        self.assertNotIn("fix-round: none", self.route("branch", 0, finding("F2")))


if __name__ == "__main__":
    unittest.main()
