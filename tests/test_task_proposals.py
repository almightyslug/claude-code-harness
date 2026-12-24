"""Tests for the driver phases `propose` and `proposal-review`: a fix is described and accepted before its code."""
from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

from tests.driver_helpers import (
    PLAN_REL, DriverRepo, driver_repo_for, git, implementer_report, lines, reviewer_report, run_driver, state,
    write_handback,
)
from tests.helpers import HOOKS, TOOLS
from tests.test_report_proposal import finding, proposal, reply

sys.path.insert(0, str(HOOKS))
sys.path.insert(0, str(TOOLS))
import task_driver  # noqa: E402
from _findings_log import log_path  # noqa: E402

IMPL = "agent-impl"
IMPL_2 = "agent-impl-2"
PRACTICES = " Practices: read ~/.claude/practices/common.md before you start."
DESCRIBE = ('Describe the fix of each open block of {} as "Describe the fix first" of your agent file says. '
            "Change no file and make no commit.")
REFUSED = " The reviewer refused {} of the described fixes. The reasons are in {}. Describe these fixes again."
WITH_ANSWERS = " Continue with the answers that follow."
NO_PROPOSALS = "proposals is missing: describe the fix of each open block of the fix-round file"
NOT_NOW = "proposals belongs to the step before the code: hand back the report of the code"
NOT_USABLE = "The agent did not deliver a usable description of the fix: "
NOT_STARTED = ("The fix of 1 defects has not started, because no described fix is recorded as accepted. Nothing is "
               "lost: when you go on, the agents describe these fixes again.")
DESCRIBES = "Task 1: fix round {}/2, the agent describes the fix (try {} of 3)"
CHECKS = "Task 1: fix round {}/2, the reviewer checks the described fix (try {} of 3)"
CODE = "Task 1: fix round {}/2"
F1 = finding("F1")


class ProposalPhasesTest(unittest.TestCase):
    def driver(self, d: DriverRepo, command: str, *args: str) -> subprocess.CompletedProcess:
        cp = run_driver(d, command, "--plan", PLAN_REL, *args)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        return cp

    def edit_task(self, d: DriverRepo, **fields: object) -> None:
        """Set fields of task 1 in a driver state with no issued action and no running mark."""
        data = state(d)
        data["tasks"]["1"].update(fields)
        data.update(issued=None, running=None)
        (d.folder / "driver.json").write_text(json.dumps(data))

    def commit(self, d: DriverRepo, text: str) -> None:
        (d.repo / "a.txt").write_text(text)
        git(d, "add", "a.txt")
        git(d, "commit", "-q", "-m", "change a")

    def dispatch(self, d: DriverRepo) -> None:
        """Let the agent of the issued dispatch run; a resumed agent and a running one run already."""
        issued = state(d)["issued"]
        if issued["kind"] == "dispatch" and state(d)["running"] is None:
            self.assertIsNone(task_driver.claim(d.folder, issued["agent"], issued["model"], issued["prompt"]))

    def hand_back(self, d: DriverRepo, agent_id: str, message: str) -> subprocess.CompletedProcess:
        self.dispatch(d)
        write_handback(d, agent_id, state(d)["running"]["agent"], message)
        return self.driver(d, "accept", "--agent", agent_id)

    def at_code(self) -> DriverRepo:
        """Return a repository in which the implementer of task 1 has committed a.txt."""
        d = driver_repo_for(self)
        self.driver(d, "next")
        self.commit(d, "a\n")
        self.edit_task(d, implementer=IMPL, models={IMPL: "sonnet"})
        return d

    def at_propose(self, *items: dict) -> DriverRepo:
        """Return a repository in which the task review of task 1 found the items, F1 when none is given."""
        d = self.at_code()
        self.edit_task(d, phase="review")
        self.driver(d, "next")
        self.hand_back(d, "agent-rev", reviewer_report(list(items or (F1,)), "changes_requested"))
        return d

    def described(self, d: DriverRepo, *labels: str, status: str = "done") -> str:
        return implementer_report(d, status, commits=[], files_changed=[],
                                  proposals=[proposal(label) for label in labels])

    def describe(self, d: DriverRepo, *labels: str, agent_id: str = IMPL) -> subprocess.CompletedProcess:
        return self.hand_back(d, agent_id, self.described(d, *(labels or ("F1",))))

    def answers(self, d: DriverRepo, **given: str) -> str:
        """Return a report with the answers to the newest package."""
        rnd = state(d)["tasks"]["1"]["round"]
        newest = max(d.workspace.glob(f"task-1-proposal-{rnd}-[1-9].json"))
        verdict = "changes_requested" if "redo" in given.values() else "approve"
        return json.dumps({"role": "reviewer", "scope": "proposal", "package": json.loads(newest.read_text())["key"],
                           "verdict": verdict, "answers": [reply(label, answer) for label, answer in given.items()],
                           "notes": ""})

    def checker(self, d: DriverRepo) -> str:
        """Return the id of the reviewer of the newest package; each package has a reviewer of its own."""
        return f"agent-check-{len(list(d.workspace.glob('task-1-proposal-package-*')))}"

    def answer(self, d: DriverRepo, **given: str) -> subprocess.CompletedProcess:
        return self.hand_back(d, self.checker(d), self.answers(d, **given))

    def fix_report(self, d: DriverRepo, **over: object) -> str:
        fix = {"finding": "F1", "class": "class-f1", "level": "class", "residual": ""}
        return implementer_report(d, "done", fixes=[fix], **over)

    def fix_file(self, d: DriverRepo, rnd: int = 1) -> Path:
        return d.workspace / f"task-1-fix-round-{rnd}.md"

    def answers_file(self, d: DriverRepo, number: int) -> Path:
        return d.workspace / f"task-1-answers-1-{number}.json"

    def ledger(self, d: DriverRepo) -> list[str]:
        return (d.workspace / "progress.md").read_text().splitlines()

    def log(self, d: DriverRepo) -> str:
        path = log_path(d.repo, PLAN_REL)
        return path.read_text() if path.is_file() else ""

    def phase(self, d: DriverRepo) -> str:
        return state(d)["tasks"]["1"]["phase"]

    def resumed(self, phase: str, message: str, agent: str = "implementer", agent_id: str = IMPL) -> list[str]:
        return [f"task 1 of 3: {phase}", "action: resume", f"agent: {agent}", f"agent_id: {agent_id}",
                f"message: {message}"]

    def returned(self, phase: str, defect: str, **who: str) -> list[str]:
        return self.resumed(phase, f"Your report was returned: {defect}. Hand back one corrected report.", **who)

    def test_round_with_findings(self):
        d = self.at_propose()
        self.assertEqual(state(d)["issued"]["lines"], self.resumed("propose", DESCRIBE.format(self.fix_file(d))))
        self.assertEqual(state(d)["tasks"]["1"]["round"], 1)
        self.assertEqual(state(d)["running"]["agent_id"], IMPL)

        cp = self.describe(d)
        self.assertEqual(lines(cp), [
            "task 1 of 3: proposal-review", "action: dispatch", "agent: proposal-reviewer", "model: opus",
            "prompt: Check the described fixes of task 1 in the package "
            f"{d.workspace / 'task-1-proposal-package-1-1.md'}."])
        self.assertTrue((d.workspace / "task-1-propose-1-report.json").is_file())

        cp = self.answer(d, F1="accept")
        self.assertEqual(lines(cp), self.resumed("fix", f"{self.fix_file(d)}{PRACTICES}"))
        self.assertIn("- Accepted proposal: try 1\n", self.fix_file(d).read_text())
        self.assertTrue((d.workspace / "task-1-proposal-review-1.json").is_file())
        self.assertEqual(self.ledger(d), ["Task 1: start", DESCRIBES.format(1, 1), CHECKS.format(1, 1), CODE.format(1)])

        self.commit(d, "fixed\n")
        cp = self.hand_back(d, IMPL, self.fix_report(d))
        self.assertEqual(lines(cp)[:3], ["task 1 of 3: re-review", "action: dispatch", "agent: re-reviewer"])
        self.assertEqual((d.workspace / "task-1-check-1.txt").read_text(), "")
        self.assertFalse((d.workspace / "task-1-review-1.json").exists())

    def series(self, *tries: dict[str, str]) -> DriverRepo:
        """Return a repository after a description and its answers for each try."""
        d = self.at_propose(*(finding(label) for label in tries[0]))
        for given in tries:
            self.describe(d, *given)
            self.answer(d, **given)
        return d

    def test_next_phase(self):
        redo = {"F1": "redo"}
        mixed = [{"F1": "accept", "F2": "redo"}, {"F2": "redo"}, {"F2": "redo"}]
        rows = [
            ("a redo", lambda: self.series(redo), "propose", 1),
            ("three redo of the only finding", lambda: self.series(redo, redo, redo), "checks", 1),
            ("one accepted and one refused", lambda: self.series(*mixed), "fix", 1),
        ]
        for name, build, phase, rnd in rows:
            with self.subTest(name):
                d = build()
                self.assertEqual((self.phase(d), state(d)["tasks"]["1"]["round"]), (phase, rnd))
                if name == "a redo":
                    self.assertEqual(state(d)["issued"]["lines"], self.resumed("propose", DESCRIBE.format(
                        self.fix_file(d)) + REFUSED.format(1, self.answers_file(d, 1))))
                if name == "one accepted and one refused":
                    self.assertIn("Task 1: 1 defects without an accepted fix", self.ledger(d))
                if name == "three redo of the only finding":
                    self.assertEqual(self.log(d).count("\n## F"), 1)

    def test_returned_reports(self):
        def edit(d: DriverRepo) -> None:
            (d.repo / "a.txt").write_text("changed\n")

        def no_key(d: DriverRepo) -> str:
            report = json.loads(self.described(d))
            del report["proposals"]
            return json.dumps(report)

        undo = ("a.txt changed since the start. Take your change out: git restore a.txt, "
                "or git revert --no-edit <commit> for a commit")
        rows = [
            ("no proposals", None, no_key, NO_PROPOSALS),
            ("a changed file", edit, lambda d: self.described(d, "F1"), undo),
        ]
        for name, change, report, defect in rows:
            with self.subTest(name):
                d = self.at_propose()
                if change:
                    change(d)
                self.assertEqual(lines(self.hand_back(d, IMPL, report(d))), self.returned("propose", defect))
                self.assertEqual(state(d)["tasks"]["1"]["returned"], 1)
                cp = self.hand_back(d, IMPL, report(d))
                self.assertEqual(lines(cp)[:4], ["task 1 of 3: propose", "action: dispatch", "agent: implementer",
                                                 "model: opus"])
                self.hand_back(d, IMPL_2, report(d))
                cp = self.hand_back(d, IMPL_2, report(d))
                self.assertEqual(lines(cp)[:3], ["task 1 of 3: blocked", "action: ask", f"cause: {NOT_USABLE}{defect}"])
                self.assertEqual(state(d)["tasks"]["1"]["return_phase"], "propose")
        with self.subTest("proposals in fix"):
            d = self.series({"F1": "accept"})
            cp = self.hand_back(d, IMPL, self.fix_report(d, proposals=[proposal("F1")]))
            self.assertEqual(lines(cp), self.returned("fix", NOT_NOW))

    def test_blocked_reviewer(self):
        d = self.at_propose()
        self.describe(d)
        report = {**json.loads(self.answers(d)), "verdict": "blocked", "notes": "the package\nis missing"}
        self.assertEqual(lines(self.hand_back(d, self.checker(d), json.dumps(report)))[:3], [
            "task 1 of 3: blocked", "action: ask",
            "cause: The reviewer could not check the described fixes: the package is missing"])
        cp = self.driver(d, "answer", "--resume")
        self.assertEqual(lines(cp), self.resumed("proposal-review", "Continue task 1 with the answers that follow.",
                                                 agent="proposal-reviewer", agent_id=self.checker(d)))
        self.answer(d, F1="accept")
        self.assertEqual(self.phase(d), "fix")

    def test_missing_accepted_line(self):
        d = self.at_propose()
        self.edit_task(d, phase="fix")
        self.assertEqual(lines(self.driver(d, "next"))[:3],
                         ["task 1 of 3: blocked", "action: ask", f"cause: {NOT_STARTED}"])
        found = lines(self.driver(d, "answer", "--resume"))
        self.assertEqual(found, self.resumed("propose", DESCRIBE.format(self.fix_file(d)) + WITH_ANSWERS))


if __name__ == "__main__":
    unittest.main()
