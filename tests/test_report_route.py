"""Tests for report.py route."""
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

sys.path.insert(0, str(TOOLS))
from _findings_log import entry_values, log_entry  # noqa: E402

SLUG = "plan-x"
LOG_HEAD = """# Findings log: plan-x

## F3. Old entry

- Where: `a.py:1`.
- What is wrong: old.
- Risk: low.
- Cost: small.
- Source: Task 1 review (Minor).
"""


def finding(fid: str, **over: object) -> dict:
    item = {"id": fid, "title": "Title " + fid, "severity": "important", "kind": "quality",
            "where": "src/" + fid + ".py:1", "what": "what " + fid, "why": "why " + fid,
            "in_task": True, "state": "open", "fix_cost": "small",
            "class": "class-" + fid.lower()}
    item.update(over)
    return item


def security(severity: str = "important", damage: str = "high", **over: object) -> dict:
    """Return the security finding I1 of the result path on src/a.py."""
    assessment = {"result": "path", "component": "runner", "who": "a user", "entry": "src/a.py:1",
                  "reaches": "the data", "stride": "tampering", "damage": damage, "ease": "at-will", "controls": [],
                  "closes": "class", "class_point": "src/a.py:1", "changes_approved": False}
    item = {"severity": severity, "kind": "security", "where": "src/a.py:2", "assessment": assessment}
    return finding("I1", **{**item, **over})


def medium(**over: object) -> dict:
    return security("minor", "medium", **over)


def refused_entry(item: dict, status: str, tail: str = "", **extra: str) -> str:
    """Return the log entry 4 of a finding whose fix the reviewer refused three times."""
    lines = {**extra, "Refused proposals": "3", "Refused because": "the class stays open."}
    return log_entry(4, {**item, "fix_cost": "small"}, "final review", status, extra=lines) + tail


def assessed(item: dict) -> str:
    return json.dumps({**item["assessment"], "class": item["class"], "level": item["assessment"]["damage"]})


def head_commit(repo: Path) -> str:
    """Return the commit of HEAD of the repository."""
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True,
                          text=True).stdout.strip()


class ReportRouteTest(unittest.TestCase):
    def setUp(self) -> None:
        self.work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.work, ignore_errors=True)
        self.repo = self.work / "repo"
        self.repo.mkdir()
        git_repo(self.repo)
        self.tmp = self.work / "tmp"
        self.tmp.mkdir()
        self.workspace = self.repo / ".superpowers" / "sdd" / SLUG
        self.log = self.repo / "docs" / "superpowers" / "findings" / (SLUG + ".md")
        self.log.parent.mkdir(parents=True)
        self.log.write_text(LOG_HEAD)
        fake = self.work / "sdd-workspace"
        fake.write_text(f'#!/bin/bash\necho "{self.repo}/.superpowers/sdd/$(basename "$1" .md)"\n')
        fake.chmod(0o755)
        self.fake = fake
        self.plan = self.repo / "docs" / (SLUG + ".md")
        self.plan.write_text("plan\n")

    def report(self, findings: list[dict], scope: str = "task", **over: object) -> dict:
        blocking = any(f["in_task"] and f["severity"] != "minor" and f["state"] != "addressed"
                       for f in findings)
        verdict = "changes_requested" if blocking else "approve"
        report = {"role": "reviewer", "scope": scope, "verdict": verdict, "findings": findings,
                  "decisions_needed": [], "notes": ""}
        report.update(over)
        return report

    def commit(self) -> str:
        """Add an empty commit and return it."""
        git(self.repo, "commit", "-q", "--allow-empty", "-m", "more work")
        return head_commit(self.repo)

    def route(self, report: dict | str, *extra: str, agent_type: str = "task-reviewer", head: str | None = None):
        """Route the report of a package that ends at head, by default the current commit; a plan review has none."""
        end = () if agent_type == "plan-reviewer" else ("--head", head or head_commit(self.repo))
        if agent_type == "re-reviewer":
            end += ("--fix-base", head_commit(self.repo))
        return self.run_route(report, *end, *extra, agent_type=agent_type)

    def run_route(self, report: dict | str, *extra: str, agent_type: str):
        path = self.work / "report.json"
        path.write_text(report if isinstance(report, str) else json.dumps(report))
        env = {**os.environ, **GIT_ENV, "TMPDIR": str(self.tmp), "SDD_WORKSPACE_SCRIPT": str(self.fake)}
        return subprocess.run(
            [sys.executable, str(TOOLS / "report.py"), "route", str(path), "--agent", "a1",
             "--agent-type", agent_type, "--plan", str(self.plan), *extra],
            cwd=self.repo, env=env, capture_output=True, text=True, timeout=60)

    def task_route(self, report: dict | str, rnd: int = 0, task: int = 2, **kw: str | None):
        return self.route(report, "--task", str(task), "--round", str(rnd), **kw)

    def fix_file(self, name: str) -> Path:
        return self.workspace / name

    def test_same_title_and_where_not_logged_twice(self) -> None:
        report = self.report([finding("M1", severity="minor")])
        self.task_route(report)
        res = self.task_route(report)
        self.assertIn("logged: 0", res.stdout)
        self.assertEqual(self.log.read_text().count("Title M1"), 1)

    def test_task_review_writes_fix_round_file(self) -> None:
        res = self.task_route(self.report([finding("C1", severity="critical"), finding("I1"),
                                           finding("M1", severity="minor")]))
        path = self.fix_file("task-2-fix-round-1.md")
        self.assertIn("fix-round: " + str(path), res.stdout)
        text = path.read_text()
        self.assertIn("## C1. Title C1\n", text)
        self.assertIn("- Severity: critical\n", text)
        self.assertIn("- Where: src/I1.py:1\n", text)
        self.assertIn("- What: what I1\n", text)
        self.assertIn("- Why: why I1\n", text)
        self.assertNotIn("M1", text)

    def test_round_two_logs_open_after_cap(self) -> None:
        res = self.task_route(self.report([finding("I1")], scope="re-review"), rnd=2,
                              agent_type="re-reviewer")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("logged: 1", res.stdout)
        self.assertIn("fix-round: none", res.stdout)
        text = self.log.read_text()
        self.assertIn("- Status: open after cap\n", text)
        self.assertIn("- Source: Task 2 (important)\n", text)
        self.assertFalse(any(self.workspace.glob("*fix-round*")) if self.workspace.exists() else False)

    def test_re_review_must_keep_previous_ids(self) -> None:
        self.task_route(self.report([finding("I1")]))
        before = self.log.read_text()
        res = self.task_route(self.report([finding("I2")], scope="re-review"), rnd=1,
                              agent_type="re-reviewer")
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertIn("I1", res.stdout)
        self.assertEqual(self.log.read_text(), before)
        self.assertFalse(self.fix_file("task-2-fix-round-2.md").exists())

    def test_branch_and_plan_rows(self) -> None:
        res = self.route(self.report([finding("I1")], scope="branch"), agent_type="branch-reviewer")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertTrue(self.fix_file("final-fix-round.md").exists())
        res = self.route(self.report([finding("I1", where="Task 3"), finding("M1", severity="minor", where="Task 3")],
                                 scope="plan"),
                         agent_type="plan-reviewer")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertTrue(self.fix_file("plan-fix-round.md").exists())
        self.assertIn("- Source: plan review (minor)\n", self.log.read_text())

    def test_stale_head(self) -> None:
        end = head_commit(self.repo)
        now = self.commit()
        before = self.log.read_text()
        report = self.report([finding("I1"), finding("M1", severity="minor")])
        res = self.task_route(report, head=end)
        self.assertEqual((res.returncode, res.stdout, res.stderr),
                         (3, f"stale: the review package ends at {end}, HEAD is {now}\n", ""))
        self.assertEqual(self.log.read_text(), before)
        self.assertFalse(self.workspace.exists())

    def test_decisions_printed(self) -> None:
        before = self.log.read_text()
        decisions = [{"question": "Q?", "topic": "behaviour", "options": ["a", "b"], "where": "f.py:1"}]
        for scope in ("plan", "branch"):
            with self.subTest(scope):
                res = self.route(self.report([], scope=scope, decisions_needed=decisions), "--round", "0",
                                 agent_type=f"{scope}-reviewer")
                self.assertEqual((res.returncode, res.stdout), (
                    0, "logged: 0\nfix-round: none\nDecisions:\n- Q? [behaviour] (f.py:1): a | b\n"), res.stderr)
                self.assertEqual(self.log.read_text(), before)

    def test_question_of_a_task_reviewer_waits_in_the_log(self) -> None:
        question = "Must an empty name return 400 or 422?"
        decisions = [{"question": question, "topic": "behaviour", "options": ["400", "422"], "where": "src/a.py:3"}]
        res = self.task_route(self.report([], decisions_needed=decisions), task=1)
        self.assertEqual((res.returncode, res.stdout), (0, "logged: 1\nfix-round: none\nowner-questions: 1\n"),
                         res.stderr)
        self.assertEqual(self.log.read_text(), LOG_HEAD + (
            f"\n## F4. {question}\n\n- Where: src/a.py:3\n- What is wrong: {question}\n"
            "- Risk: the review needs the answer of the owner\n"
            "- Cost: one more fix and a review before the merge\n- Source: Task 1 (important)\n"
            "- Class: owner-question\n- Status: question for the owner\n- Options: 400 | 422\n"))

    def re_review(self, findings: list[dict], rnd: int = 1):
        return self.task_route(self.report(findings, scope="re-review"), rnd=rnd,
                               agent_type="re-reviewer")

    def seed_class(self, fid: str = "F1", label: str = "a-b") -> None:
        res = self.task_route(self.report([finding(fid, **{"class": label})]))
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    def test_carried_not_addressed_is_class_stop(self) -> None:
        self.seed_class()
        res = self.re_review([finding("F1", state="not_addressed", **{"class": "a-b"})])
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        path = self.fix_file("task-2-fix-round-2.md")
        self.assertIn("class-stop: " + str(path), res.stdout)
        text = path.read_text()
        self.assertTrue(text.startswith("# Class stop"))
        self.assertIn("a-b", text)
        self.assertIn("F1", text)
        self.assertNotRegex(text, r"(?m)^## F1\. ")
        log = self.log.read_text()
        self.assertIn("Title F1\n", log)
        self.assertIn("- Class: a-b\n", log)
        self.assertIn("- Status: class stop\n", log)

    def test_other_classes_keep_blocks_at_stop(self) -> None:
        self.seed_class()
        res = self.re_review([finding("F1", state="not_addressed", **{"class": "a-b"}),
                              finding("F9", **{"class": "c-d"})])
        self.assertIn("class-stop: ", res.stdout)
        text = self.fix_file("task-2-fix-round-2.md").read_text()
        self.assertTrue(text.startswith("# Class stop"))
        self.assertIn("## F9. ", text)

    def test_a_class_open_after_its_ruling_asks_the_owner(self) -> None:
        rows = [("the stopped finding", finding("F2", state="not_addressed", **{"class": "a-b"})),
                ("a third finding of the class", finding("F7", **{"class": "a-b"}))]
        for name, item in rows:
            with self.subTest(name):
                self.log.unlink(missing_ok=True)
                self.seed_class()
                self.re_review([finding("F1", state="addressed", **{"class": "a-b"}), finding("F2", **{"class": "a-b"})])
                res = self.rule("task-2-fix-round-2.md", "a-b", "close", "--task", "2")
                self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
                self.re_review([item], rnd=2)
                self.assertTrue(self.re_review([item], rnd=2).stdout.startswith("logged: 0\n"))
                last = self.log.read_text().split("\n## ")[-1]
                self.assertIn(f"Title {item['id']}\n", last)
                self.assertIn("- Status: open after cap\n", last)
                self.assertIn("- Options: Close the class | Accept the gap\n", last)

    def test_a_class_repeated_in_round_two_offers_no_fix_of_the_case_alone(self) -> None:
        rows = [
            ("the same finding", [finding("F2", state="not_addressed", **{"class": "c-d"})], True),
            ("a new class", [finding("F2", state="addressed", **{"class": "c-d"}), finding("F7", **{"class": "e-f"})], False),
        ]
        for name, findings, is_repeated in rows:
            with self.subTest(name):
                self.log.unlink(missing_ok=True)
                self.seed_class()
                self.re_review([finding("F1", state="addressed", **{"class": "a-b"}),
                                finding("F2", **{"class": "c-d"})])
                self.re_review(findings, rnd=2)
                log = self.log.read_text()
                self.assertIn("- Status: open after cap\n", log)
                self.assertEqual("- Options: Close the class | Accept the gap\n" in log, is_repeated, log)

    def rule(self, fix_name: str, label: str, option: str, *extra: str):
        env = {**os.environ, **GIT_ENV, "TMPDIR": str(self.tmp), "SDD_WORKSPACE_SCRIPT": str(self.fake)}
        return subprocess.run(
            [sys.executable, str(TOOLS / "report.py"), "rule", str(self.fix_file(fix_name)),
             "--class", label, "--option", option, "--ruling", "RULING TEXT", "--cost", "COST TEXT",
             "--plan", str(self.plan), *extra],
            cwd=self.repo, env=env, capture_output=True, text=True, timeout=60)

    def stop(self, label: str = "a-b", fid: str = "F1") -> None:
        self.seed_class(fid, label)
        self.re_review([finding(fid, state="not_addressed", **{"class": label})])

    def test_rule_close_adds_block(self) -> None:
        self.stop()
        res = self.rule("task-2-fix-round-2.md", "a-b", "close", "--task", "2")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        text = self.fix_file("task-2-fix-round-2.md").read_text()
        self.assertIn("# Ruling", text)
        self.assertRegex(text, r"(?m)^## a-b\. Class a-b")
        log = self.log.read_text()
        self.assertIn("- Ruling: close: RULING TEXT\n- Cost if wrong: COST TEXT\n", log)
        self.assertIn("Ruling: close: RULING TEXT - cost if wrong: COST TEXT", res.stdout)

    def test_rule_drop_without_owner_answer_refused(self) -> None:
        self.stop()
        fix = self.fix_file("task-2-fix-round-2.md")
        before_fix, before_log = fix.read_bytes(), self.log.read_bytes()
        for answer in ((), ("--owner-answer", "")):
            with self.subTest(answer):
                res = self.rule(fix.name, "a-b", "drop", "--task", "2", *answer)
                self.assertEqual(res.returncode, 2, res.stdout + res.stderr)
                self.assertIn("--owner-answer", res.stderr)
                self.assertEqual((fix.read_bytes(), self.log.read_bytes()), (before_fix, before_log))

    def test_rule_with_a_stage_answer(self) -> None:
        self.stop()
        res = self.rule("task-2-fix-round-2.md", "a-b", "drop", "--task", "2", "--stage-answer", "Label")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("- Ruling: drop: RULING TEXT\n- Stage answer: Label\n- Cost if wrong: COST TEXT\n",
                      self.log.read_text())

    def test_rule_accept_adds_no_block(self) -> None:
        self.stop()
        res = self.rule("task-2-fix-round-2.md", "a-b", "accept", "--task", "2")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        text = self.fix_file("task-2-fix-round-2.md").read_text()
        self.assertIn("# Ruling", text)
        self.assertNotRegex(text, r"(?m)^## a-b\. ")
        self.assertIn("- Ruling: accept: RULING TEXT\n- Cost if wrong: COST TEXT\n",
                      self.log.read_text())

    def test_rule_for_one_class_leaves_other(self) -> None:
        self.task_route(self.report([finding("F1", **{"class": "a-b"}),
                                     finding("F2", **{"class": "c-d"})]))
        self.re_review([finding("F1", state="not_addressed", **{"class": "a-b"}),
                        finding("F2", state="not_addressed", **{"class": "c-d"})])
        res = self.rule("task-2-fix-round-2.md", "a-b", "accept", "--task", "2")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        entries = self.log.read_text().split("\n## ")
        other = [e for e in entries if "- Class: c-d\n" in e and "class stop" in e]
        self.assertEqual(len(other), 1)
        self.assertNotIn("- Ruling:", other[0])
        mine = [e for e in entries if "- Class: a-b\n" in e and "class stop" in e]
        self.assertIn("- Ruling: accept:", mine[0])

    def test_rule_source_from_file_name(self) -> None:
        self.stop()
        self.route(self.report([finding("F5", where="src/z.py:1", **{"class": "a-b"})], scope="branch"),
                   "--round", "0", agent_type="branch-reviewer")
        self.route(self.report([finding("F5", where="src/z.py:1", state="not_addressed",
                                        **{"class": "a-b"})], scope="re-review"),
                   "--round", "1", agent_type="re-reviewer")
        res = self.rule("final-fix-round.md", "a-b", "accept")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        entries = [e for e in self.log.read_text().split("\n## ") if "class stop" in e]
        self.assertEqual(len(entries), 2)
        for entry in entries:
            self.assertEqual("- Ruling:" in entry, "final review" in entry, entry)

    def test_re_review_without_finding_of_ruled_class_refused(self) -> None:
        self.stop()
        self.rule("task-2-fix-round-2.md", "a-b", "close", "--task", "2")
        res = self.re_review([finding("F9", **{"class": "c-d"})], rnd=2)
        self.assertEqual(res.returncode, 1)
        self.assertIn("a-b", res.stdout)

    def branch_route(self, *findings: dict, rnd: int = 0):
        res = self.route(self.report(list(findings), scope="branch"), "--round", str(rnd),
                         agent_type="branch-reviewer")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        return res

    def seed(self, *entries: str) -> None:
        self.log.write_text("\n".join([LOG_HEAD, *entries]))

    def added(self) -> list[dict[str, str]]:
        """Return the values of each entry of the log after the old one."""
        return [entry_values("## " + text) for text in self.log.read_text().split("\n## ")[2:]]

    def test_a_refused_finding_waits_for_the_owner(self) -> None:
        item = finding("I1")
        rows = [
            # name, entry, whether the finding gets a fix round
            ("no answer", refused_entry(item, "open after cap"), False),
            ("a counted finding", refused_entry(finding("T1"), "open after cap",
                                                **{"Counts for": json.dumps([[item["title"], item["where"]]])}), False),
            ("answered", refused_entry(item, "open after cap", "- Owner answer: Accept the gap\n"), True),
        ]
        for name, entry, is_fixed in rows:
            with self.subTest(name):
                shutil.rmtree(self.workspace, ignore_errors=True)
                self.seed(entry)
                before = self.log.read_text()
                res = self.branch_route(item)
                self.assertEqual(self.fix_file("final-fix-round.md").exists(), is_fixed)
                if not is_fixed:
                    self.assertIn("logged: 0\nfix-round: none\n", res.stdout)
                    self.assertEqual(self.log.read_text(), before)

    def add_source(self) -> None:
        write(self.repo, "src/a.py", "one\ntwo\n")
        git(self.repo, "add", "src")
        git(self.repo, "commit", "-q", "-m", "source")

    def test_a_refused_security_finding_stays_one_entry(self) -> None:
        self.add_source()
        asks = {"Assessment": assessed(security()), "Asked by": "final review"}
        reason = ("the agents described a fix three times and the reviewer refused each one, the last time because "
                  "the class stays open. No code was written for it.")
        with self.subTest("medium, then high"):
            self.seed(refused_entry(security(), "technical debt", Assessment=assessed(medium())))
            self.branch_route(security())
            [values] = self.added()
            keys = ("Status", "Reason", "Asked by", "Options", "Refused proposals", "Refused because")
            self.assertEqual([values.get(key) for key in keys], [
                "open after cap", reason, "final review",
                "Close the class | Record it in the local list | Reject it", "3", "the class stays open."])
            self.assertFalse(self.fix_file("final-fix-round.md").exists())
        with self.subTest("high, then medium"):
            self.seed(refused_entry(security(), "open after cap", Reason=reason, **asks))
            self.branch_route(medium())
            [values] = self.added()
            self.assertEqual([values.get(key) for key in ("Status", "Reason", "Options", "Refused proposals")],
                             ["technical debt", None, None, "3"])
            self.assertFalse(self.fix_file("final-fix-round.md").exists())
        with self.subTest("gone"):
            self.seed(refused_entry(security(), "open after cap", **asks))
            gone = {"result": "gone", "component": "runner", "proof": "src/a.py:2"}
            self.branch_route(security("minor", assessment=gone))
            [values] = self.added()
            self.assertEqual(values["Status"], "closed: gone")

    def test_a_counted_security_finding(self) -> None:
        self.add_source()
        counted = {"Counts for": json.dumps([["Title I1", "src/a.py:2"]])}
        self.seed(refused_entry(finding("T1"), "technical debt", **counted))
        self.branch_route(security())
        _, values = self.added()
        self.assertEqual([values.get(key) for key in ("Title", "Status", "Refused proposals", "Counts for")],
                         ["Title I1", "open after cap", "3", None])
        self.assertFalse(self.fix_file("final-fix-round.md").exists())


if __name__ == "__main__":
    unittest.main()
