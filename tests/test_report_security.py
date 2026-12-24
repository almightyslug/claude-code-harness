"""report.py route and rule with security findings: the checks against the code, the place and the log."""
from __future__ import annotations

import contextlib
import copy
import io
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

import yaml

from tests.helpers import GIT_ENV, TOOLS, git, git_repo, write
from tests.test_report_route import finding, head_commit

sys.path.insert(0, str(TOOLS))
import profile_check  # noqa: E402
import report as report_tool  # noqa: E402

SLUG = "plan-x"
PROFILE = "project-profile.yaml"
SPEC = "docs/superpowers/specs/x-design.md"
FACTS = {
    "schema": 2, "name": "sample", "description": "A sample project.", "languages": ["en"],
    "zones": {"ci": {"access": "private"}, "laptop": {"access": "local"}},
    "people": {"authors": {"zone": "ci"}, "developer": {"zone": "laptop"}},
    "data": {"release-key": {"class": "secret", "gives": "Publish a release, until the key is changed."},
             "sources": {"class": "internal", "gives": "Change the code of the developer."}},
    "components": {
        "runner": {"kind": "job", "zone": "ci", "input_by": ["authors of changes"], "description": "Runs the tests.",
                   "accepted": {"runs-code": "It runs the code of a change by design."}},
        "publisher": {"kind": "job", "zone": "ci", "input_by": [], "description": "Makes a release."},
        "desk": {"kind": "service", "zone": "laptop", "input_by": [], "description": "Helps the developer.",
                 "accepted": {"guards-catch-mistakes": "The guards catch mistakes and are no boundary."}},
    },
    "flows": {
        "test-request": {"from": "authors", "to": "runner"},
        "release-request": {"from": "authors", "to": "publisher", "carries": ["release-key"]},
        "desk-command": {"from": "developer", "to": "desk", "carries": ["sources"]},
    },
}
PATH = {"result": "path", "component": "publisher", "who": "the author of a change", "entry": "release-request",
        "reaches": "the key of the release", "stride": "elevation-of-privilege", "damage": "critical",
        "ease": "at-will", "controls": [], "closes": "class", "class_point": "src/a.py:1", "changes_approved": False}
CONTROL = {"what": "the check of the sender", "proof": "src/a.py:2"}
ALL_OPTIONS = "- Options: Fix it now | Record it in the local list | It is meant to be so | Reject it"
THREE_OPTIONS = "- Options: Fix it now | Record it in the local list | Reject it"
OUTSIDE = "- Reason: the defect is older than this work and outside its task"
DEBT = """# Local technical debt

## Old title

- Recorded: 2026-12-01, cycle 2026-12-01-x
- Where: src/a.py:1
- Assessment: {"class": "class-s1", "component": "publisher", "level": "critical"}
"""


def security(fid: str = "S1", severity: str = "critical", fields: dict | None = None, **over: object) -> dict:
    """Return a security finding of the result path; fields change its assessment."""
    item = {"kind": "security", "severity": severity, "where": "src/a.py:2", "assessment": {**PATH, **(fields or {})}}
    return finding(fid, **{**item, **over})


def closed(result: str = "permitted", fid: str = "S1", **fields: object) -> dict:
    assessment = {"result": result, "component": "desk", "proof": "src/a.py:2", **fields}
    return finding(fid, kind="security", severity="minor", where="src/a.py:2", assessment=assessment)


def gap(**over: object) -> dict:
    return finding("G1", **{"kind": "spec", "class": "profile-gap", "where": "src/a.py:3", **over})


def facts(edit) -> dict:
    """Return a copy of the sample profile that edit changed."""
    profile = copy.deepcopy(FACTS)
    edit(profile)
    return profile


def no_input(profile: dict) -> None:
    del profile["components"]["publisher"]["input_by"]


class SecurityCase(unittest.TestCase):
    """A repository with the sample profile and the calls of report.py in it."""

    def setUp(self) -> None:
        self.start(FACTS)

    def start(self, base: dict) -> None:
        """Make a repository on a feature branch whose merge base with origin/main has the profile base."""
        work = Path(os.path.realpath(tempfile.mkdtemp()))
        self.addCleanup(shutil.rmtree, work, ignore_errors=True)
        self.work, self.repo = work, work / "repo"
        self.repo.mkdir()
        git_repo(self.repo)
        write(self.repo, "src/a.py", "one\ntwo\nthree\n")
        write(self.repo, "src/a b.py", "one\n")
        write(self.repo, "src/old.py", "one\n")
        git(self.repo, "add", "src")
        self.commit_profile(base)
        git(self.repo, "init", "-q", "--bare", "-b", "main", str(work / "origin.git"))
        git(self.repo, "remote", "add", "origin", str(work / "origin.git"))
        git(self.repo, "push", "-q", "origin", "main")
        git(self.repo, "switch", "-q", "-c", "feature")
        self.fix_base = head_commit(self.repo)
        self.log = self.repo / "docs" / "superpowers" / "findings" / f"{SLUG}.md"
        self.plan = self.repo / "docs" / "superpowers" / "plans" / f"{SLUG}.md"
        write(self.repo, SPEC, "# Spec\n\nThe export runs\nwithout a sign-in.\n")
        check = 'The document specifies that "all" rows are sent.'
        write(self.repo, SPEC.replace("-design.md", "-contract.json"), json.dumps({"items": [{"id": "R1", "check": check}]}))
        self.write_plan(f"# Plan\n\n**Spec:** `{SPEC}`\n")
        self.script = work / "sdd-workspace"
        self.script.write_text(f'#!/bin/bash\necho "{self.repo}/.superpowers/sdd/$(basename "$1" .md)"\n')

    def write_plan(self, text: str) -> None:
        self.plan.parent.mkdir(parents=True, exist_ok=True)
        self.plan.write_text(text)

    def commit_profile(self, profile: dict | str) -> None:
        write(self.repo, PROFILE, profile if isinstance(profile, str) else yaml.safe_dump(profile, sort_keys=False))
        git(self.repo, "add", PROFILE)
        git(self.repo, "commit", "-q", "-m", "profile")

    def env(self) -> dict[str, str]:
        return {**os.environ, **GIT_ENV, "TMPDIR": str(self.work), "SDD_WORKSPACE_SCRIPT": str(self.script)}

    def run_tool(self, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with (mock.patch.dict(os.environ, self.env()), contextlib.chdir(self.repo),
              contextlib.redirect_stdout(out), contextlib.redirect_stderr(err)):
            code = report_tool.main([*args, "--plan", str(self.plan)])
        return code, out.getvalue(), err.getvalue()

    def route_args(self, findings: list[dict], rnd: int, task: int | None, agent_id: str | None = None) -> list[str]:
        """Return the arguments that route a report with the findings, by default as the report of a new agent.

        A report with no task is one of the final review.
        """
        blocks = any(item["in_task"] and item["severity"] != "minor" and item["state"] != "addressed"
                     for item in findings)
        first = ("task", "task-reviewer") if task else ("branch", "branch-reviewer")
        scope, agent = ("re-review", "re-reviewer") if rnd else first
        path = self.work / f"report-{task}.json"
        path.write_text(json.dumps({
            "role": "reviewer", "scope": scope, "verdict": "changes_requested" if blocks else "approve",
            "findings": findings, "decisions_needed": [], "notes": ""}))
        return ["route", str(path), "--agent", agent_id or uuid.uuid4().hex, "--agent-type", agent, "--head", head_commit(self.repo),
                *(["--task", str(task)] if task else []), "--round", str(rnd),
                *(["--fix-base", self.fix_base] if rnd else [])]

    def try_route(self, *findings: dict, rnd: int = 0, task: int | None = 1) -> tuple[int, str, str]:
        return self.run_tool(*self.route_args(list(findings), rnd, task))

    def route(self, *findings: dict, rnd: int = 0, task: int | None = 1) -> str:
        code, out, err = self.try_route(*findings, rnd=rnd, task=task)
        self.assertEqual((code, err), (0, ""), out)
        return out

    def defects(self, *findings: dict, rnd: int = 0) -> list[str]:
        """Return the defects of a refused report, or an empty list for an accepted one."""
        code, out, err = self.try_route(*findings, rnd=rnd)
        self.assertEqual(err, "")
        lines = [line.removeprefix("defect: ") for line in out.splitlines() if line.startswith("defect: ")]
        self.assertEqual(code, 1 if lines else 0)
        return lines

    def assert_defect(self, item: dict, start: str) -> None:
        lines = self.defects(item)
        self.assertEqual(len(lines), 1, lines)
        self.assertTrue(lines[0].startswith(f"findings[0] {start}"), lines)
        lines[0].encode("utf-8")
        self.assertFalse(self.log.exists())

    def fix_text(self, rnd: int = 1, task: int = 1) -> str:
        path = self.repo / ".superpowers" / "sdd" / SLUG / f"task-{task}-fix-round-{rnd}.md"
        return path.read_text() if path.exists() else ""

    def entries(self) -> list[str]:
        text = self.log.read_text() if self.log.exists() else ""
        return re.split(r"(?m)^(?=## F\d+\. )", text)[1:]

    def entry(self) -> list[str]:
        """Return the lines of the only entry of the log."""
        found = self.entries()
        self.assertEqual(len(found), 1, found)
        return found[0].splitlines()


class ReportSecurityTest(SecurityCase):

    def test_permitted_by_a_flow(self):
        self.route(closed(allowed_by="desk-command"))
        self.assertIn("- Status: closed: permitted by desk-command", self.entry())

    def test_limit_of_the_branch_closes_nothing(self):
        limit = facts(lambda p: p["components"]["publisher"].update(accepted={"open-by-design": "It is open."}))
        item = closed(component="publisher", allowed_by="open-by-design")
        self.commit_profile(limit)
        with self.subTest("only in the branch"):
            self.assert_defect(item, "assessment.allowed_by")
        git(self.repo, "switch", "-q", "main")
        git(self.repo, "merge", "-q", "--ff-only", "feature")
        with self.subTest("on the local main without a push"):
            self.assert_defect(item, "assessment.allowed_by")
        git(self.repo, "push", "-q", "origin", "main")
        git(self.repo, "fetch", "-q", "origin")
        with self.subTest("merged and fetched"):
            self.route(item)
            self.assertIn("- Status: closed: permitted by open-by-design", self.entry())

    def test_code_defects_name_the_field(self):
        rows = [(closed("no-path", proof=proof), "assessment.proof") for proof in ("src/none.py:1", "src/a.py:4", "../x:1")]
        rows += [
            (security(fields={"controls": [{"what": "x", "proof": "src/none.py:1"}]}), "assessment.controls[0].proof"),
            (security(fields={"component": "nobody"}), "assessment.component"),
            (security(fields={"entry": "no-flow"}), "assessment.entry"),
            (closed(allowed_by="no-limit"), "assessment.allowed_by"),
        ]
        for item, field in rows:
            with self.subTest(field=field, assessment=item["assessment"]):
                self.assert_defect(item, field)

    def test_approved_text(self):
        rows = [("The export runs without a sign-in.", []), ('that "all" rows are sent.', []),
                ("The export\nneeds a sign-in.",
                 ["findings[0] assessment.approved_text is not in the spec or the contract"])]
        for quote, defects in rows:
            with self.subTest(quote):
                quoting = security(fields={"changes_approved": True, "approved_text": quote})
                self.assertEqual(self.defects(quoting), defects)

    def test_severity_must_fit(self):
        rows = [
            (security(severity="important", fields={"damage": "medium"}), "minor: the computed level is medium"),
            (security(severity="minor"), "critical: the computed level is critical"),
        ]
        for item, text in rows:
            with self.subTest(text):
                self.assertEqual(self.defects(item), [f"findings[0] severity must be {text}"])

    def test_incomplete_facts(self):
        self.start(facts(no_input))
        with self.subTest("no step"):
            self.route(security(fields={"ease": "rare", "controls": [CONTROL]}))
            self.assertIn("- Level: critical\n", self.fix_text())
        with self.subTest("permitted"):
            lines = self.defects(closed(component="publisher", allowed_by="release-request"))
            self.assertEqual(len(lines), 1)
            self.assertRegex(lines[0], r"^findings\[0\] assessment\.result .*goes into the notes")

    def test_missing_facts_of_each_state(self):
        def remove() -> None:
            git(self.repo, "rm", "-q", PROFILE)
            git(self.repo, "commit", "-q", "-m", "no profile")

        rows = [
            ("absent", remove, "this project has no project-profile.yaml"),
            ("broken", lambda: self.commit_profile("schema: 2\nzones: [\n"),
             "project-profile.yaml has a mistake: project-profile.yaml: cannot read: line "),
        ]
        for name, change, text in rows:
            with self.subTest(name):
                self.start(FACTS)
                change()
                self.route(security(in_task=False, fields={"component": "none", "ease": "rare"}),
                           closed("no-path", "S2", component="none"))
                question, no_path = self.entries()
                self.assertIn(f"\n- Missing facts: {text}", question)
                self.assertIn(f"\n{THREE_OPTIONS}\n", question)
                self.assertNotIn("- Missing facts:", no_path)
                self.assertRegex(self.defects(closed(allowed_by="desk-command"))[0], "goes into the notes")

    def test_profile_gap(self):
        item = security(fields={"component": "none"})
        self.assert_defect(item, "assessment.component")
        self.assertRegex(self.defects(item)[0], "profile-gap")
        self.assertEqual(self.defects(item, gap()), [])

    def test_small_medium_finding_joins_a_round(self):
        small = security("S1", "minor", {"damage": "medium"})
        with self.subTest("another blocking finding"):
            self.assertIn("logged: 0\n", self.route(small, finding("Q1")))
            self.assertEqual(re.findall(r"(?m)^## (\S+)\. ", self.fix_text()), ["Q1", "S1"])
        with self.subTest("alone"):
            self.assertIn("logged: 1\nfix-round: none\n", self.route(small, task=3))
            self.assertIn("- Status: technical debt", self.entry())

    def test_question_entry(self):
        quote = {"changes_approved": True, "approved_text": "The export runs\nwithout a sign-in."}
        contradicts = '- Reason: the fix contradicts this text that you approved: "The export runs without a sign-in."'
        rows = [
            ("in the task", security(fields=quote), [contradicts, "- Asked by: final review", ALL_OPTIONS]),
            ("outside", security(in_task=False), [OUTSIDE, "- Asked by: main session", ALL_OPTIONS]),
        ]
        for name, item, lines in rows:
            with self.subTest(name):
                self.log.unlink(missing_ok=True)
                self.route(item, finding("Q1"))
                for line in (*lines, "- Status: security question"):
                    self.assertIn(line, self.entry())
                self.assertEqual(re.findall(r"(?m)^## (\S+)\. ", self.fix_text()), ["Q1"])

    def test_a_class_repeated_in_round_two_offers_to_close_the_class(self):
        self.route(security(), rnd=1)
        self.route(security(state="not_addressed"), rnd=2)
        self.assertIn(ALL_OPTIONS.replace("Fix it now", "Close the class"), self.entry())

    def rule(self, option: str, *extra: str) -> tuple[int, str, str]:
        path = self.repo / ".superpowers" / "sdd" / SLUG / "task-1-fix-round-2.md"
        return self.run_tool("rule", str(path), "--class", "a-b", "--option", option, "--ruling", "r", "--cost", "c",
                             "--task", "1", *extra)

    def test_ruling_of_a_dangerous_class(self):
        item = security(severity="important", fields={"damage": "high"}, **{"class": "a-b"})
        self.route(item)
        self.route({**item, "state": "not_addressed"}, rnd=1)
        before = self.log.read_bytes(), self.fix_text(2)
        for option in (["accept"], ["drop", "--owner-answer", "x"]):
            with self.subTest(option):
                self.assertEqual(self.rule(*option),
                                 (1, "defect: class a-b holds a finding that blocks: use --option close\n", ""))
                self.assertEqual((self.log.read_bytes(), self.fix_text(2)), before)
        with self.subTest("close"):
            self.assertEqual(self.rule("close")[0], 0)
            self.assertIn("- Ruling: close: r\n", self.entries()[0])

    def test_recorded_before(self):
        write(self.repo, "docs/superpowers/tech-debt.md", DEBT)
        known = ALL_OPTIONS.replace("Fix it now | Record it in the local list", "Leave it recorded | Fix it now")
        rows = [
            ("question", security(in_task=False), ["- Recorded before: 2026-12-01, cycle 2026-12-01-x", known]),
            ("another file", security(in_task=False, where="src/a b.py:1"), [ALL_OPTIONS]),
        ]
        for name, item, lines in rows:
            with self.subTest(name):
                self.log.unlink(missing_ok=True)
                self.route(item)
                self.assertEqual([line for line in self.entry()
                                  if line.startswith(("- Recorded before:", "- Options:"))], lines)

    def test_outside_places_get_their_own_row(self):
        self.assertIn("logged: 1\n", self.route(security(outside=["src/a.py:3", "src/a b.py:1"])))
        for line in ("- Where: src/a.py:3; src/a b.py:1", "- Status: security question", OUTSIDE):
            self.assertIn(line, self.entry())
        self.assertIn("- Where: src/a.py:2\n", self.fix_text())
        addressed = security(state="addressed", outside=["src/a.py:3"], changed="The import checks the sender.")
        del addressed["assessment"]
        for name, item in (("addressed", addressed), ("quality", finding("Q1", outside=["src/a.py:3"]))):
            with self.subTest(name):
                self.log.unlink()
                self.route(item, rnd=2)
                self.assertIn("- Where: src/a.py:3\n", self.log.read_text())

    def test_runs_twice(self):
        words = {"who": "a stranger", "reaches": "the release key", "class_point": "src/a.py:3"}
        rows = [
            ("first", security(in_task=False), 1),
            ("other words", security(in_task=False, fields=words), 1),
            ("closed", closed("gone", component="publisher"), 1),
            ("a path after a closed entry", security(in_task=False), 2),
        ]
        for name, item, count in rows:
            with self.subTest(name):
                self.route(item)
                self.assertEqual(len(self.entries()), count)

    def test_missing_library(self):
        with mock.patch.object(profile_check, "yaml", None):
            line = f"report.py: {profile_check.missing_library()}\n"
            self.assertEqual(self.try_route(security()), (2, "", line))
            self.assertEqual(self.entries(), [])
            self.route(finding("Q1", in_task=False))
        self.assertEqual(self.entry()[0], "## F1. Title Q1")

    def test_failed_write_keeps_the_log(self):
        self.route(finding("Q1", in_task=False))
        before = self.log.read_bytes()
        with mock.patch("os.replace", side_effect=OSError(28, "No space left on device")):
            code, out, err = self.try_route(security(in_task=False))
        self.assertEqual((code, out), (2, ""))
        self.assertRegex(err, r"\Areport\.py: .*No space left on device; [^\n]+\n\Z")
        self.assertEqual(self.log.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
