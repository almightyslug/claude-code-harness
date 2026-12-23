"""report.py route and rule with security findings: the checks against the code, the place and the log."""
from __future__ import annotations

import contextlib
import copy
import io
import json
import os
import re
import shutil
import subprocess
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
from _findings_log import log_entry, log_lock  # noqa: E402

SLUG = "plan-x"
PROFILE = "project-profile.yaml"
SCHEMA = "project-profile.schema.json"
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
    def test_same_defect_in_three_components(self):
        rows = [("S1", "minor", "runner", "test-request", "medium"),
                ("S2", "critical", "publisher", "release-request", "critical"),
                ("S3", "critical", "desk", "desk-command", "critical")]
        out = self.route(*(security(fid, severity, {"component": component, "entry": entry, "damage": damage},
                                    fix_cost="medium", **{"class": "code-execution"})
                           for fid, severity, component, entry, damage in rows))
        self.assertIn("logged: 1\n", out)
        self.assertEqual(self.entry()[0], "## F1. Title S1")
        self.assertIn("- Status: technical debt", self.entry())
        self.assertEqual(re.findall(r"(?m)^## (\S+)\. ", self.fix_text()), ["S2", "S3"])

    def test_focus_guard_case(self):
        out = self.route(closed(allowed_by="guards-catch-mistakes"))
        self.assertIn("fix-round: none\n", out)
        self.assertIn("- Status: closed: permitted by guards-catch-mistakes", self.entry())
        self.assertFalse([line for line in self.entry() if line.startswith(("- Options:", "- Asked by:"))])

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
        git(self.repo, "rm", "-q", "src/old.py")
        git(self.repo, "commit", "-q", "-m", "delete")
        proofs = ["src/none.py:1", "src/a.py:4", "src/a.py:2-4", "src/a.py:3-2", "src/a.py:0", "src/old.py:1", "../x:1",
                  "/etc/hosts:1", "src:1", "src/a.py:1 and src/none.py:1", "src/a\0.py:1", "src/\ud800.py:1"]
        rows = [(closed("no-path", proof=proof), "assessment.proof") for proof in proofs]
        rows += [
            (security(fields={"controls": [{"what": "x", "proof": "src/none.py:1"}]}), "assessment.controls[0].proof"),
            (security(fields={"component": "nobody"}), "assessment.component"),
            (closed("gone", component="nobody"), "assessment.component"),
            (security(fields={"entry": "no-flow"}), "assessment.entry"),
            (security(fields={"entry": "src/none.py:1"}), "assessment.entry"),
            (closed(allowed_by="no-limit"), "assessment.allowed_by"),
            (closed(allowed_by="runs-code"), "assessment.allowed_by"),
        ]
        for item, field in rows:
            with self.subTest(field=field, assessment=item["assessment"]):
                self.assert_defect(item, field)

    def test_proofs_that_exist(self):
        for proof in ("src/a.py:3", "src/a.py:1-3", "`src/a b.py:1`; run: make x -> src/none.py:9"):
            with self.subTest(proof):
                self.assertEqual(self.defects(closed("no-path", proof=proof)), [])

    def test_approved_text(self):
        refused = "findings[0] assessment.approved_text is not in the spec or the contract"
        rows = [("The export runs without a sign-in.", None), ('that "all" rows are sent.', None),
                ("The export\nneeds a sign-in.", refused)]

        def quoting(text: str, changes: bool = True) -> dict:
            return security(fields={"changes_approved": changes, "approved_text": text})

        for quote, defect in rows:
            with self.subTest(quote):
                self.assertEqual(self.defects(quoting(quote)), [defect] if defect else [])
        self.assertEqual(self.defects(quoting(rows[2][0], changes=False)), [])
        (self.repo / SPEC).unlink()
        self.assertEqual(self.defects(quoting(rows[0][0])), [refused])
        self.assertEqual(self.defects(quoting(rows[1][0])), [])
        self.write_plan("# Plan\n")
        for quote, _ in rows:
            with self.subTest(quote, plan="no spec line"):
                self.assertEqual(self.defects(quoting(quote)), [refused])

    def test_a_large_fix_asks_nothing(self):
        out = self.route(
            security("S1", fix_cost="large"),
            security("S2", fix_cost="large", fields={"stride": "tampering", "reaches": "a change of stored data"}),
            security("S3", fix_cost="large", fields={"reaches": "a change of a permission"}))
        self.assertIn("logged: 0\n", out)
        self.assertEqual(re.findall(r"(?m)^## (\S+)\. ", self.fix_text()), ["S1", "S2", "S3"])
        self.assertNotIn("- Options:", self.fix_text())
        self.assertEqual(self.entries(), [])

    def test_severity_must_fit(self):
        rows = [
            (security(severity="important", fields={"damage": "medium"}), "minor: the computed level is medium"),
            (security(severity="important", fields={"damage": "low"}), "minor: the computed level is low"),
            (security(severity="critical", fields={"ease": "rare"}), "important: the computed level is high"),
            (security(severity="minor"), "critical: the computed level is critical"),
            ({**closed(allowed_by="guards-catch-mistakes"), "severity": "important"}, "minor: the result is permitted"),
        ]
        for item, text in rows:
            with self.subTest(text):
                self.assertEqual(self.defects(item), [f"findings[0] severity must be {text}"])
        wrong_proof = {"controls": [{"what": "x", "proof": "src/none.py:1"}]}
        self.assert_defect(security(severity="minor", fields=wrong_proof), "assessment.controls[0].proof")

    def test_incomplete_facts(self):
        self.start(facts(no_input))
        rare = {"ease": "rare", "controls": [CONTROL]}
        with self.subTest("no step"):
            self.route(security(fields=rare))
            self.assertIn("- Level: critical\n", self.fix_text())
        with self.subTest("loss of data blocks"):
            self.route(security(fields={"stride": "tampering", "reaches": "stored data is lost for ever"}), task=2)
            self.assertIn("## S1. Title S1\n", self.fix_text(task=2))
            self.assertEqual(self.entries(), [])
        with self.subTest("permitted"):
            lines = self.defects(closed(component="publisher", allowed_by="release-request"))
            self.assertEqual(len(lines), 1)
            self.assertRegex(lines[0], r"^findings\[0\] assessment\.result .*goes into the notes")
        with self.subTest("question"):
            self.route(security(fields=rare, in_task=False))
            self.assertIn("- Missing facts: input_by of publisher", self.entry())

    def test_missing_facts_of_each_state(self):
        def remove() -> None:
            git(self.repo, "rm", "-q", PROFILE)
            git(self.repo, "commit", "-q", "-m", "no profile")

        def no_origin_branch() -> None:
            git(self.repo, "update-ref", "-d", "refs/remotes/origin/main")

        rows = [
            ("absent", remove, "this project has no project-profile.yaml"),
            ("broken", lambda: self.commit_profile("schema: 2\nzones: [\n"),
             "project-profile.yaml has a mistake: project-profile.yaml: cannot read: line "),
            ("no-base", no_origin_branch, "git finds no common commit with the default branch; run git fetch origin"),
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
        def new_flow(profile: dict) -> None:
            profile["flows"]["new-request"] = {"from": "authors", "to": "publisher"}

        by_line, by_name = security(fields={"entry": "src/a.py:1"}), security(fields={"component": "none"})
        for name, item in (("entry", by_line), ("component", by_name)):
            with self.subTest(name):
                self.assert_defect(item, f"assessment.{name}")
                self.assertRegex(self.defects(item)[0], "profile-gap")
                self.assertEqual(len(self.defects(item, gap(state="addressed"))), 1)
                self.assertEqual(self.defects(item, gap()), [])
        with self.subTest("a finding that an earlier review assessed"):
            self.assertEqual(self.defects({**by_line, "state": "not_addressed"}, rnd=2), [])
        with self.subTest("a flow that the branch adds"):
            self.commit_profile(facts(new_flow))
            self.assertEqual(self.defects(security(fields={"entry": "new-request"})), [])
        with self.subTest("no profile"):
            git(self.repo, "rm", "-q", PROFILE)
            self.assertEqual(self.defects(by_line), [])
            self.assertEqual(self.defects(security(fields={"component": "none", "entry": "the command line"})), [])

    def test_small_medium_finding_joins_a_round(self):
        small = security("S1", "minor", {"damage": "medium"})
        with self.subTest("another blocking finding"):
            self.assertIn("logged: 0\n", self.route(small, finding("Q1")))
            self.assertEqual(re.findall(r"(?m)^## (\S+)\. ", self.fix_text()), ["Q1", "S1"])
        with self.subTest("changes_approved"):
            quote = {"changes_approved": True, "approved_text": "The export runs without a sign-in."}
            self.route(security("S2", "minor", {"damage": "medium", **quote}), finding("Q1"), task=2)
            self.assertNotIn("## S2. ", self.fix_text(task=2))
            self.assertIn("- Status: technical debt", self.entry())
        with self.subTest("alone"):
            self.assertIn("logged: 1\nfix-round: none\n", self.route(small, task=3))
            self.assertIn("## F2. Title S1\n", self.entries()[1])

    def test_a_class_stop_alone_takes_no_small_finding(self):
        self.route(finding("Q1", **{"class": "a-b"}))
        out = self.route(finding("Q1", state="not_addressed", **{"class": "a-b"}),
                         security("S1", "minor", {"damage": "medium"}), rnd=1)
        self.assertIn("class-stop: ", out)
        self.assertNotIn("S1", self.fix_text(2))
        self.assertIn("- Status: technical debt\n", self.entries()[1])

    def test_question_entry(self):
        quote = {"changes_approved": True, "approved_text": "The export runs\nwithout a sign-in."}
        contradicts = '- Reason: the fix contradicts this text that you approved: "The export runs without a sign-in."'
        rows = [
            ("in the task", security(fields=quote), [contradicts, "- Asked by: final review", ALL_OPTIONS]),
            ("outside", security(in_task=False), [OUTSIDE, "- Asked by: main session", ALL_OPTIONS]),
            ("both", security(fields=quote, in_task=False),
             [contradicts + OUTSIDE.replace("- Reason: ", "; "), "- Asked by: main session", ALL_OPTIONS]),
            ("no component", security(fields={"component": "none"}, in_task=False), [THREE_OPTIONS]),
        ]
        for name, item, lines in rows:
            with self.subTest(name):
                self.log.unlink(missing_ok=True)
                self.route(item, finding("Q1"), gap(severity="important", in_task=True))
                for line in (*lines, "- Status: security question"):
                    self.assertIn(line, self.entry())
                self.assertEqual(re.findall(r"(?m)^## (\S+)\. ", self.fix_text()), ["Q1", "G1"])
        with self.subTest("the schema has no accepted"):
            schema = json.loads(profile_check.HARNESS_SCHEMA.read_text())
            del schema["$defs"]["component"]["properties"]["accepted"]
            write(self.repo, SCHEMA, json.dumps(schema))

            def no_limits(profile: dict) -> None:
                for component in profile["components"].values():
                    component.pop("accepted", None)

            self.commit_profile(facts(no_limits))
            self.log.unlink()
            self.route(security(in_task=False))
            self.assertIn(THREE_OPTIONS, self.entry())

    def test_open_after_cap_has_the_assessment(self):
        self.route(security(state="not_addressed"), rnd=2)
        entry = self.entry()
        for line in ("- Status: open after cap", "- Reason: two fix rounds did not close it",
                     "- Asked by: final review", ALL_OPTIONS):
            self.assertIn(line, entry)
        shown = next(line for line in entry if line.startswith("- Assessment: "))
        self.assertEqual(json.loads(shown.removeprefix("- Assessment: ")),
                         {**PATH, "class": "class-s1", "level": "critical"})

    def test_a_class_repeated_in_round_two_offers_to_close_the_class(self):
        self.route(security(), rnd=1)
        self.route(security(state="not_addressed"), rnd=2)
        self.assertIn(ALL_OPTIONS.replace("Fix it now", "Close the class"), self.entry())

    def test_open_after_a_class_stop(self):
        self.route(security())
        self.route(security(state="not_addressed"), rnd=1)
        self.assertIn("- Status: class stop", self.entry())
        self.assertIn("- Assessment: ", "\n".join(self.entry()))
        self.route(security(state="not_addressed"), rnd=2)
        first, second = self.entries()
        self.assertIn("- Status: class stop\n", first)
        self.assertIn("- Status: open after cap\n", second)

    def rule(self, option: str, *extra: str, task: int = 1) -> tuple[int, str, str]:
        path = self.repo / ".superpowers" / "sdd" / SLUG / f"task-{task}-fix-round-2.md"
        return self.run_tool("rule", str(path), "--class", "a-b", "--option", option, "--ruling", "r", "--cost", "c",
                             "--task", str(task), *extra)

    def stop(self, item: dict, task: int) -> None:
        self.route(item, task=task)
        self.route({**item, "state": "not_addressed"}, rnd=1, task=task)

    def test_ruling_of_a_dangerous_class(self):
        self.stop(security(severity="important", fields={"damage": "high"}, **{"class": "a-b"}), task=1)
        self.stop(finding("Q1", **{"class": "a-b"}), task=2)
        before = self.log.read_bytes(), self.fix_text(2)
        for option in (["accept"], ["accept", "--stage-answer", "x"], ["drop", "--owner-answer", "x"],
                       ["drop", "--stage-answer", "x"]):
            with self.subTest(option):
                self.assertEqual(self.rule(*option),
                                 (1, "defect: class a-b holds a finding that blocks: use --option close\n", ""))
                self.assertEqual((self.log.read_bytes(), self.fix_text(2)), before)
        with self.subTest("quality findings only"):
            self.assertEqual(self.rule("accept", task=2)[0], 0)
        with self.subTest("close"):
            self.assertEqual(self.rule("close")[0], 0)
            self.assertIn("- Ruling: close: r\n", self.entries()[0])

    def test_recorded_before(self):
        write(self.repo, "docs/superpowers/tech-debt.md", DEBT)
        recorded = "- Recorded before: 2026-12-01, cycle 2026-12-01-x"
        known = ALL_OPTIONS.replace("Fix it now | Record it in the local list", "Leave it recorded | Fix it now")
        quality = finding("Q1", severity="minor", where="src/a.py:1", **{"class": "class-s1"})
        rows = [
            ("question", security(in_task=False), [recorded, known]),
            ("technical debt", security(severity="minor", fields={"damage": "low"}), [recorded]),
            ("another file", security(in_task=False, where="src/a b.py:1"), [ALL_OPTIONS]),
            ("closed", closed("gone", component="publisher"), []),
            ("no assessment", quality, []),
        ]
        for name, item, lines in rows:
            with self.subTest(name):
                self.log.unlink(missing_ok=True)
                self.route(item)
                self.assertEqual([line for line in self.entry()
                                  if line.startswith(("- Recorded before:", "- Options:"))], lines)

    def test_a_worse_finding_was_not_recorded_before(self):
        recorded = "- Recorded before: 2026-12-01, cycle 2026-12-01-x"
        write(self.repo, "docs/superpowers/tech-debt.md", DEBT.replace('"critical"', '"medium"'))
        rows = [("worse", security(in_task=False), False),
                ("the same level", security(severity="minor", fields={"damage": "medium"}), True)]
        for name, item, is_recorded in rows:
            with self.subTest(name):
                self.log.unlink(missing_ok=True)
                self.route(item)
                self.assertEqual(recorded in self.entry(), is_recorded)
                self.assertEqual(ALL_OPTIONS in self.entry(), not is_recorded)

    def test_the_local_list_is_in_the_main_checkout(self):
        write(self.repo, "docs/superpowers/tech-debt.md", DEBT)
        git(self.repo, "worktree", "add", "-q", "--detach", str(self.work / "linked"))
        self.repo = self.work / "linked"
        self.route(security(in_task=False))
        self.assertIn("- Recorded before: 2026-12-01, cycle 2026-12-01-x", self.entry())

    def test_outside_places_get_their_own_row(self):
        with self.subTest("critical"):
            self.assertIn("logged: 1\n", self.route(security(outside=["src/a.py:3", "src/a b.py:1"])))
            for line in ("- Where: src/a.py:3; src/a b.py:1", "- Status: security question", OUTSIDE):
                self.assertIn(line, self.entry())
            self.assertIn("- Where: src/a.py:2\n", self.fix_text())
        with self.subTest("medium"):
            self.log.unlink()
            self.route(security("S2", "minor", {"damage": "medium"}, outside=["src/a.py:3"]), finding("Q1"), task=2)
            self.assertIn("- Status: technical debt", self.entry())
            self.assertIn("## S2. ", self.fix_text(task=2))
        with self.subTest("addressed"):
            self.log.unlink()
            addressed = security(state="addressed", outside=["src/a.py:3"], changed="The import checks the sender.")
            del addressed["assessment"]
            self.route(addressed, rnd=2)
            self.assertIn("- Where: src/a.py:3", self.entry())

    def test_runs_twice(self):
        def judged(fields: dict | None = None, **over: object) -> dict:
            return security(in_task=False, fields=fields, **over)

        words = {"who": "a stranger", "reaches": "the release key", "class_point": "src/a.py:3"}
        rows = [
            ("first", judged(), 1),
            ("same report", judged(), 1),
            ("other words", judged(words), 1),
            ("another level", judged({"ease": "rare", "controls": [CONTROL]}, severity="minor"), 1),
            ("the same level by another control", judged({"ease": "rare", "controls": [{"what": "x", "proof": "src/a.py:1"}]},
                                                         severity="minor"), 1),
            ("another result", closed("gone", component="publisher"), 1),
            ("a path after a closed entry", judged(), 2),
        ]
        for name, item, count in rows:
            with self.subTest(name):
                self.route(item)
                self.assertEqual(len(self.entries()), count)

    def test_line_break_in_who(self):
        forged = "x\n- Status: closed: gone\n\n## F9. y\u2028- Status: closed: gone"
        self.route(security(in_task=False, fields={"who": forged, "reaches": forged}))
        self.assertEqual([line for line in self.entry() if line.startswith("- Status:")],
                         ["- Status: security question"])

    def test_two_runs_at_the_same_time(self):
        args = self.route_args([security(in_task=False)], 0, 1)
        with log_lock(self.log):
            process = subprocess.Popen(
                [sys.executable, str(TOOLS / "report.py"), *args, "--plan", str(self.plan)], cwd=self.repo,
                env=self.env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            self.addCleanup(process.kill)
            with self.assertRaises(subprocess.TimeoutExpired):
                process.wait(timeout=1)
            self.log.write_text("# Findings log: plan-x\n\n" + log_entry(1, finding("Q1"), "Task 2"))
        out, err = process.communicate(timeout=60)
        self.assertEqual((process.returncode, err), (0, ""), out)
        self.assertEqual([entry.splitlines()[0] for entry in self.entries()], ["## F1. Title Q1", "## F2. Title S1"])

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

    def test_unreadable_text_gives_one_line(self):
        self.plan.write_bytes(b"\xff\n")
        code, out, err = self.try_route(security())
        self.assertEqual((code, out), (2, ""))
        self.assertRegex(err, r"\Areport\.py: [^\n]+; [^\n]+\n\Z")

    def test_fix_file_shows_the_assessment(self):
        def shown(level: str) -> list[str]:
            return ["- Who: the author of a change", "- Entry: release-request", "- Reaches: the key of the release",
                    f"- Level: {level}", "- Closes the class at: src/a.py:1"]

        self.route(security(severity="important", fields={"controls": [CONTROL]}))
        block = self.fix_text().rstrip("\n").splitlines()
        self.assertEqual(block[0], "## S1. Title S1")
        self.assertEqual(block[-6:-1], shown("high"))
        self.assertEqual(json.loads(block[-1].removeprefix("- Assessment: ")),
                         {**PATH, "controls": [CONTROL], "class": "class-s1", "level": "high"})
        self.route(security(state="not_addressed"), rnd=1)
        text = self.fix_text(2)
        self.assertTrue(text.startswith("# Class stop\n"))
        self.assertIn("\n".join(f"  {line}" for line in shown("critical")) + "\n", text)


if __name__ == "__main__":
    unittest.main()
