"""Tests for the driver phases `propose` and `proposal-review`: a fix is described and accepted before its code."""
from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

from tests.driver_helpers import (
    PLAN_REL, DriverRepo, accept_fixes, decision_report, driver_repo_for, git, implementer_report,
    issued_prompt, lines, question, reviewer_report, run_driver, state, values, write_handback,
)
from tests.helpers import HOOKS, TOOLS
from tests.test_report_proposal import finding, proposal, reply

sys.path.insert(0, str(HOOKS))
sys.path.insert(0, str(TOOLS))
import task_driver  # noqa: E402
from _findings_log import OPEN_AFTER_CAP, log_entry, log_path  # noqa: E402
from report import fix_block  # noqa: E402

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
SHARE = question("Share the helper?", "other")
RULE = {"item": 1, "outcome": "rule", "text": "share, because one owner is enough", "cost": "one more fix"}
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

    def round_2(self) -> DriverRepo:
        """Return a repository in which the second fix round of task 1 has the finding F1."""
        d = self.at_code()
        self.fix_file(d, 2).write_text(fix_block(F1))
        self.edit_task(d, phase="propose", round=2)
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

    def ruled(self) -> DriverRepo:
        """Return a repository after a ruling that closes the class k in round 1."""
        d = self.at_code()
        stopped = "- F3. T (important) at a.txt:1. What: w Why: y\n"
        self.fix_file(d, 2).write_text(f"# Class stop\n\nClass k: earlier ids F1; current ids F3.\n\n{stopped}")
        self.edit_task(d, phase="ruling", round=1, fix_base="BASE")
        self.driver(d, "next")
        with open(self.fix_file(d, 2), "a") as handle:
            handle.write("\n# Ruling\n\nClass k. close: x\n\n## k. Class k\n\n- Ruling: close: x\n- Findings:\n"
                         f"  {stopped}")
        self.driver(d, "next")
        self.assertIsNone(state(d)["tasks"]["1"]["fix_base"])
        return d

    def failed_check(self) -> DriverRepo:
        d = self.at_code()
        self.edit_task(d, phase="checks")
        self.driver(d, "checks", "--", "bash", "-c", "exit 7")
        return d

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
            ("a ruling with a block", self.ruled, "propose", 2),
            ("a failed check", self.failed_check, "fix", 1),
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
                if name == "three redo of the only finding":
                    self.assertEqual(self.log(d).count("\n## F"), 1)

    def test_second_round(self):
        d = self.round_2()
        base = state(d)["tasks"]["1"]["base"]
        self.assertEqual(lines(self.driver(d, "next")), [
            "task 1 of 3: propose", "action: dispatch", "agent: implementer", "model: opus",
            f"prompt: {DESCRIBE.format(self.fix_file(d, 2))} The task is in {d.workspace / 'task-1-brief.md'}. The base "
            f"is {base}; the first report is {d.workspace / 'task-1-report.json'}."])
        self.describe(d, agent_id=IMPL_2)
        cp = self.answer(d, F1="redo")
        self.assertEqual(lines(cp)[:4], self.resumed("propose", "", agent_id=IMPL_2)[:4])

    def test_reset_in_a_proposal(self):
        d = self.at_propose()
        start = d.workspace / "task-1-proposal-1-start.json"
        before = (start.read_bytes(), start.stat().st_ino)
        self.driver(d, "reset")
        cp = self.driver(d, "next")
        self.assertEqual(lines(cp)[:4], ["task 1 of 3: propose", "action: dispatch", "agent: implementer",
                                         "model: sonnet"])
        self.assertTrue(issued_prompt(d).startswith(DESCRIBE.format(self.fix_file(d))), issued_prompt(d))
        self.assertIn(f" The task is in {d.workspace / 'task-1-brief.md'}. The base is ", issued_prompt(d))
        first = self.describe(d, agent_id=IMPL_2)
        self.dispatch(d)
        self.driver(d, "reset")
        self.assertEqual(self.driver(d, "next").stdout, first.stdout)
        self.assertIsNone(state(d)["running"])
        self.assertEqual((start.read_bytes(), start.stat().st_ino), before)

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
            ("a commit and no proposals", None, lambda d: implementer_report(d, "done"), NO_PROPOSALS),
            ("an open block without a proposal", None, lambda d: self.described(d, "F9"),
             "proposals[0] names no open block; proposals lacks the open block F1"),
            ("done with concerns", None, lambda d: self.described(d, "F1", status="done_with_concerns"),
             "hand back done with the proposals, or needs_decision"),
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
        with self.subTest("proposals and no commit in implement"):
            d = driver_repo_for(self)
            self.driver(d, "next")
            cp = self.describe(d)
            self.assertEqual(lines(cp), self.returned("implement", NOT_NOW))

    def test_a_blocked_implementer_falls_back_once(self):
        for status in ("blocked", "needs_context"):
            with self.subTest(status):
                d = self.at_propose()
                cp = self.hand_back(d, IMPL, implementer_report(d, status))
                self.assertEqual(lines(cp)[:4], ["task 1 of 3: propose", "action: dispatch", "agent: implementer",
                                                 "model: opus"])
                cp = self.hand_back(d, IMPL_2, implementer_report(d, status))
                self.assertEqual(values(cp, "cause"), [f"implementer status {status}"])

    def test_answer_for_an_older_package(self):
        d = self.at_propose()
        self.describe(d)
        older = self.answers(d, F1="redo")
        self.hand_back(d, self.checker(d), older)
        self.describe(d)
        key = json.loads((d.workspace / "task-1-proposal-1-2.json").read_text())["key"]
        self.assertEqual(lines(self.hand_back(d, self.checker(d), older)), self.returned(
            "proposal-review", f"package must be {key}, the key of the newest package", agent="proposal-reviewer",
            agent_id=self.checker(d)))
        self.assertEqual(self.phase(d), "proposal-review")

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

    def without_accepted_line(self, running: bool, answered: bool) -> tuple[DriverRepo, subprocess.CompletedProcess]:
        """Return a repository whose fix round has no accepted line, and the result of the command that sees it.

        With answered, the answers file still accepts the fix.
        """
        d = self.at_propose()
        text = self.fix_file(d).read_text()
        if answered:
            self.describe(d)
            self.answer(d, F1="accept")
        else:
            accept_fixes(d, 1, 1)
        self.edit_task(d, phase="fix")
        if running:
            self.driver(d, "next")
        self.fix_file(d).write_text(text)
        if not answered:
            self.answers_file(d, 1).unlink()
        return d, self.hand_back(d, IMPL, "no report") if running else self.driver(d, "next")

    def test_missing_accepted_line(self):
        on_opus = ["action: dispatch", "agent: implementer", "model: opus"]
        for running in (False, True):
            for way in (["--resume"], ["--dispatch", "opus"]):
                with self.subTest(running=running, way=way):
                    d, cp = self.without_accepted_line(running, answered=False)
                    self.assertEqual(lines(cp)[:3], ["task 1 of 3: blocked", "action: ask", f"cause: {NOT_STARTED}"])
                    task = state(d)["tasks"]["1"]
                    self.assertEqual((task["returned"], task["return_phase"], "fallback" in task), (0, "propose", False))
                    found = lines(self.driver(d, "answer", *way))
                    if way == ["--resume"]:
                        message = DESCRIBE.format(self.fix_file(d)) + WITH_ANSWERS
                        self.assertEqual(found, self.resumed("propose", message))
                    else:
                        self.assertEqual(found[:4], ["task 1 of 3: propose", *on_opus])
                with self.subTest("the answers accept the fix", running=running, way=way):
                    d, _ = self.without_accepted_line(running, answered=True)
                    found = lines(self.driver(d, "answer", *way))
                    if way == ["--resume"]:
                        self.assertEqual(found, self.resumed("fix", f"{self.fix_file(d)}{PRACTICES}"))
                    else:
                        self.assertEqual(found[:4], ["task 1 of 3: fix", *on_opus])
                    self.assertIn("- Accepted proposal: try 1\n", self.fix_file(d).read_text())

    def accept_twice(self, d: DriverRepo, agent_id: str, message: str) -> None:
        """Accept the report, restore the driver state from before it, and accept the same report again."""
        self.dispatch(d)
        driver = d.folder / "driver.json"
        before = driver.read_bytes()
        first = self.hand_back(d, agent_id, message)
        driver.write_bytes(before)
        self.assertEqual(self.driver(d, "accept", "--agent", agent_id).stdout, first.stdout)

    def test_stop_between_two_writes(self):
        with self.subTest("the report of the proposal"):
            d = self.at_propose()
            self.accept_twice(d, IMPL, self.described(d, "F1"))
            self.assertEqual(len(list(d.workspace.glob("task-1-proposal-package-*"))), 1)
        for earlier, given, entries in ((0, "accept", 0), (2, "redo", 1)):
            with self.subTest("the answers", given=given):
                d = self.series(*[{"F1": "redo"}] * earlier) if earlier else self.at_propose()
                self.describe(d)
                self.accept_twice(d, self.checker(d), self.answers(d, F1=given))
                self.assertEqual(len(list(d.workspace.glob("task-1-answers-*"))), earlier + 1)
                self.assertEqual(self.log(d).count("\n## F"), entries)

    def test_reset_after_saved_answers(self):
        rows = [("redo", 0, "propose", 0), ("accept", 0, "fix", 0), ("redo", 2, "checks", 1)]
        for given, earlier, phase, entries in rows:
            for way in (["next"], ["answer", "--resume"], ["answer", "--dispatch", "opus"]):
                with self.subTest(given=given, earlier=earlier, way=way):
                    d = self.series(*[{"F1": "redo"}] * earlier) if earlier else self.at_propose()
                    self.describe(d)
                    self.dispatch(d)
                    before = state(d)
                    if way != ["next"]:
                        before["tasks"]["1"].update(phase="blocked", return_phase="proposal-review", cause="c",
                                                    reviewers=[self.checker(d)])
                        before.update(issued=None, running=None)
                    self.answer(d, F1=given)
                    (d.folder / "driver.json").write_text(json.dumps(before))
                    if way == ["next"]:
                        self.driver(d, "reset")
                    cp = self.driver(d, *way)
                    self.assertEqual(lines(cp)[0], f"task 1 of 3: {phase}")
                    self.assertNotIn("proposal-reviewer", cp.stdout)
                    if phase == "propose":
                        self.assertEqual(self.ledger(d)[-1], DESCRIBES.format(1, 2))
                    self.assertEqual(self.log(d).count("\n## F"), entries)

    def test_second_start(self):
        d = self.round_2()
        for phase in ("propose", "proposal-review"):
            with self.subTest(phase):
                first = self.driver(d, "next")
                self.assertEqual(lines(first)[0], f"task 1 of 3: {phase}")
                ledger = self.ledger(d)
                self.assertEqual(self.driver(d, "next").stdout, first.stdout)
                self.assertEqual(self.ledger(d), ledger)
                if phase == "propose":
                    self.describe(d, agent_id=IMPL_2)

    def re_review_prompt(self, *entries: str) -> str:
        """Return the prompt of the re-review of an accepted fix, with the entries in the findings log."""
        d = self.series({"F1": "accept"})
        if entries:
            path = log_path(d.repo, PLAN_REL)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("# Findings log: d\n\n" + "\n".join(entries))
        self.commit(d, "fixed\n")
        self.hand_back(d, IMPL, self.fix_report(d))
        self.assertEqual(state(d)["issued"]["agent"], "re-reviewer")
        return issued_prompt(d)

    def test_re_review_prompt_names_the_refused_findings(self):
        def refused(number: int, title: str, source: str = "Task 1") -> str:
            return log_entry(number, finding(f"F{number}", title=title), source, OPEN_AFTER_CAP,
                             extra={"Refused proposals": "3", "Refused because": "x"})

        start = "With the owner, do not report again: "
        prompt = self.re_review_prompt(refused(2, "Two\nlines"), refused(3, "Of another task", "Task 2"))
        self.assertTrue(prompt.endswith(f'.diff. {start}"Two lines" at src/F2.py:1.'), prompt)
        self.assertNotIn(start, self.re_review_prompt())

    def test_ledger(self):
        d = self.series({"F1": "accept", "F2": "redo"}, {"F2": "redo"}, {"F2": "redo"})
        self.assertEqual(self.ledger(d), [
            "Task 1: start",
            *(line.format(1, number) for number in (1, 2, 3) for line in (DESCRIBES, CHECKS)),
            "Task 1: 1 defects without an accepted fix", CODE.format(1)])

    def test_settled_items(self):
        d = self.at_propose()
        self.assertEqual(lines(self.hand_back(d, IMPL, decision_report(d, SHARE)))[:2],
                         ["task 1 of 3: decision", "action: settle"])
        outcomes = d.workspace / "outcomes.json"
        outcomes.write_text(json.dumps([RULE]))
        cp = self.driver(d, "settle", "--outcomes", str(outcomes))
        self.assertEqual(lines(cp)[:4], self.resumed("propose", "")[:4])

        self.describe(d)
        self.assertIn(" These items of the task are settled. ", issued_prompt(d))
        [item] = json.loads(issued_prompt(d).split(" Items: ")[1])
        self.assertEqual((item["question"], item["choice"]), ("Share the helper?", "share"))
        self.answer(d, F1="accept")
        self.assertEqual([record["reviewed"] for record in state(d)["tasks"]["1"]["settled"]], [False])
        self.commit(d, "fixed\n")
        self.hand_back(d, IMPL, self.fix_report(d))
        self.assertIn(' Check these settled items as "Settled items" of your agent file says.', issued_prompt(d))


if __name__ == "__main__":
    unittest.main()
