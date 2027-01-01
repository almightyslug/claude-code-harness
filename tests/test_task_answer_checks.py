"""Tests for `stage.py task answer`, `stage.py task checks` and the ruling exit of `task next`."""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from tests.driver_helpers import (
    issued_prompt,
    PLAN_REL, PLAN_STEM, PLAN_TEXT, SID, DriverRepo, driver_repo, git, implementer_report, lines, reviewer_report, run_driver,
    state, values,
)
from tests.helpers import HOOKS, TOOLS

sys.path.insert(0, str(HOOKS))
sys.path.insert(0, str(TOOLS))
import task_driver  # noqa: E402
from _findings_log import log_path  # noqa: E402

CMD = "python3 ~/.claude/tools/stage.py task"
IMPL = "agent-impl"
PRACTICES = " Practices: read ~/.claude/practices/common.md before you start."
REVIEWER = "agent-rev"
CONTINUE = "message: Continue task 1 with the answers that follow."
ACCEPT = lambda n: f"command: {CMD} answer --plan {PLAN_REL} --accept {n}"  # noqa: E731
ENTRY = ("## F1. Task stop accepted by the owner\n\n- Where: {where}\n"
         "- What is wrong: the task stopped ({cause}); the owner accepted the stop\n"
         "- Risk: the cause stays open\n- Cost: unknown\n- Source: Task {n} (important)\n"
         "- Class: accepted stop\n- Status: accepted by the owner\n")
REFUSED_FILE = {
    "kind": "file", "path": "src/x.py", "reason": "the helper is there", "outcome": "refuse",
    "choice": "the agent may not change the file", "why": "the task works without it", "cost": "one more fix",
    "owner_answer": None, "status": "decided by the stage", "reviewed": True,
}
OPENED_ENTRY = """## F1. File outside the plan: src/x.py

- File: src/x.py
- Choice: the agent may change the file
- Why: the task stopped on this file, and the {who} opened it. Reason of the agent: the helper is there
- Cost if wrong: the change in this file is taken out
{answer}- Source: Task 1
- Status: decided by the {who}
"""
OPENED_ITEM = {
    "file": "src/x.py", "outcome": "add", "choice": "the agent may change the file",
    "why": "the task stopped on this file, and the stage opened it", "agent_reason": "the helper is there",
    "status": "decided by the stage",
}
OPEN_RULES = "Open CLAUDE.md for this task"
KEEP_CLOSED = "Keep the file closed and go on"
OPEN = ("answer", "--plan", PLAN_REL, "--open")
FAKE_DONE = "\n".join([
    "#!/usr/bin/env bash",
    'printf "%s\\n" "$@" > "{tmp}/done-argv"',
    '[ -f "{tmp}/done-stderr" ] && cat "{tmp}/done-stderr" >&2',
    'echo "task-done output"',
    'exit "$(cat "{tmp}/done-code")"',
]) + "\n"
CLASS_STOP = "\n".join([
    "# Class stop",
    "",
    "Class class-a: earlier ids F1; current ids F3.",
    "",
    "- F3. Title F3 (important) at a.txt:1. What: what F3{forged} Why: why F3",
    "",
    "Options: 1. Close.",
    "",
    "Class class-b: earlier ids F2; current ids F4.",
    "",
    "- F4. Title F4 (important) at a.txt:2. What: what F4 Why: why F4",
    "",
    "Options: 1. Close.",
]) + "\n"


ONE_TASK_PLAN = PLAN_TEXT.split("### Task 2:")[0]
FULL_COMMAND = "echo full >> ../ran; exit $(cat ../full-code)"
FULL_PLAN = ONE_TASK_PLAN.replace(
    "### Task 1:", f"**Checks:** `echo short >> ../ran`\n**Full checks:** `{FULL_COMMAND}`\n\n### Task 1:")


def ruling(label: str, block: bool = False) -> str:
    text = f"\n# Ruling\n\nClass {label}. accept: keep it Cost if wrong: small\n"
    if block:
        text += f"\n## {label}. Class {label}\n\n- Ruling: close: fix it\n- Cost if wrong: small\n- Findings:\n"
    return text


def failed_block(rnd: int, where: str, code: int, log: Path) -> str:
    return (f"## K{rnd}. Failed check of the task\n\n- Severity: important\n- Class: failed check\n"
            f"- Where: {where}\n- What: the checks exited {code}; the output is in {log}\n"
            "- Why: the task leaves a failing check\n")


END_NOTE = ("note: End your turn now and write no output file. "
            "stage.py starts a new session for the next plan task.")


class AnswerChecksTest(unittest.TestCase):
    def make(self, plan_text: str | None = None) -> DriverRepo:
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        d = driver_repo(tmp)
        self.addCleanup(shutil.rmtree, d.home, ignore_errors=True)
        if plan_text is not None:
            (d.repo / PLAN_REL).write_text(plan_text)
        (d.home / ".claude" / "tools" / "task-done.sh").write_text(FAKE_DONE.replace("{tmp}", str(self.tmp(d))))
        return d

    def tmp(self, d: DriverRepo) -> Path:
        return d.repo.parent

    def run_ok(self, d: DriverRepo, *args: str):
        cp = run_driver(d, *args)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        return cp

    def at_phase(self, d: DriverRepo, phase: str, **fields: object) -> None:
        """Start task 1, commit a.txt and set the fields of task 1 with no issued action and no running mark."""
        self.run_ok(d, "next", "--plan", PLAN_REL)
        (d.repo / "a.txt").write_text("a\n")
        git(d, "add", "a.txt")
        git(d, "commit", "-q", "-m", "add a")
        data = state(d)
        data["tasks"]["1"].update({"phase": phase, "implementer": IMPL, **fields})
        data.update(issued=None, running=None, accepted=[IMPL])
        (d.folder / "driver.json").write_text(json.dumps(data))

    def ledger(self, d: DriverRepo) -> list[str]:
        return (d.workspace / "progress.md").read_text().splitlines()

    def refused(self, d: DriverRepo, args: tuple[str, ...], text: str) -> None:
        before = (d.folder / "driver.json").read_bytes()
        cp = run_driver(d, *args)
        self.assertEqual((cp.returncode, cp.stdout, cp.stderr), (4, "", f"stage.py: {text}\n"))
        self.assertEqual((d.folder / "driver.json").read_bytes(), before)

    def test_answer(self):
        answer = ("answer", "--plan", PLAN_REL)
        rows = [
            ("blocked review dispatch", {"phase": "blocked", "return_phase": "review", "reviewers": [REVIEWER]},
             ("--dispatch", "opus"), ["task 1 of 3: review", "action: dispatch", "agent: task-reviewer", "model: opus"],
             None),
            ("blocked fix resume", {"phase": "blocked", "return_phase": "fix", "round": 1, "fix_base": "BASE"},
             ("--resume",),
             ["task 1 of 3: fix", "action: resume", "agent: implementer", f"agent_id: {IMPL}", CONTINUE], None),
            ("cap in the phase review", {"phase": "review"}, ("--cap", "7"),
             None, "task answer --cap runs in the phase blocked; the phase is review"),
        ]
        for name, fields, args, expected, refusal in rows:
            with self.subTest(name):
                d = self.make()
                self.at_phase(d, fields["phase"], returned=1, **{k: v for k, v in fields.items() if k != "phase"})
                if refusal is not None:
                    self.refused(d, answer + args, refusal)
                    continue
                cp = self.run_ok(d, *answer, *args)
                self.assertEqual(lines(cp)[:len(expected)], expected)
                data = state(d)
                task = data["tasks"]["1"]
                self.assertEqual((task["phase"], task["returned"]), (fields["return_phase"], 0))
                if args == ("--resume",):
                    self.assertEqual((data["running"]["kind"], data["running"]["agent_id"]), ("resume", IMPL))
                else:
                    self.assertIsNone(data["running"])
                    self.assertEqual(data["issued"]["lines"], lines(cp))
                    self.assertIsNone(task_driver.claim(d.folder, "task-reviewer", "opus", issued_prompt(d)))

    def refused_file_state(self, d: DriverRepo, phase: str = "blocked", path: str = "src/x.py",
                           **fields: object) -> None:
        """Bring task 1 to the phase after a repeated request for the refused file path."""
        other = {**REFUSED_FILE, "path": "src/y.py"}
        self.at_phase(d, phase, **{"return_phase": "implement", "cause": "c", "returned": 2,
                                   "settled": [{**REFUSED_FILE, "path": path}, other], "offered_file": path, **fields})
        self.run_ok(d, "next", "--plan", PLAN_REL)

    def answered(self, d: DriverRepo, matter: str, label: str | None, text: str | None = None, task: int = 1,
                 by: str = "owner") -> None:
        """Put the answer to a question about the matter into the state of the execution stage."""
        path = d.folder / "execution.json"
        record = {"matter": matter, "task": task, "question": "Q?", "option": None if label is None else 0,
                  "label": label, "text": text, "by": by, "call": 1}
        path.write_text(json.dumps({**json.loads(path.read_text()), "answers": [record]}))

    def files(self, d: DriverRepo) -> list[bytes]:
        """Return the bytes of the driver state, the findings log and the focus."""
        paths = (d.folder / "driver.json", log_path(d.repo, PLAN_REL), d.repo / ".claude" / "focus" / f"{SID}.json")
        return [path.read_bytes() for path in paths]

    def focus(self, d: DriverRepo) -> dict:
        return json.loads((d.repo / ".claude" / "focus" / f"{SID}.json").read_text())

    def test_answer_open(self):
        d = self.make()
        self.refused_file_state(d)
        second = self.findings(d).split("## F2. ")[1]
        cp = self.run_ok(d, *OPEN, "src/x.py", "--by-stage")
        self.assertEqual(lines(cp)[:4],
                         ["task 1 of 3: implement", "action: resume", "agent: implementer", f"agent_id: {IMPL}"])
        message = values(cp, "message")[0]
        self.assertTrue(message.startswith("Continue task 1. These items of the task are settled. "), message)
        self.assertEqual(json.loads(message.split(" Items: ")[1]), [OPENED_ITEM])
        task = state(d)["tasks"]["1"]
        self.assertEqual((task["phase"], task["returned"], "offered_file" in task), ("implement", 0, False))
        self.assertEqual([(r["path"], r["outcome"], r["reviewed"]) for r in task["settled"]],
                         [("src/x.py", "add", False), ("src/y.py", "refuse", True)])
        self.assertIn(OPENED_ENTRY.format(who="stage", answer=""), self.findings(d))
        self.assertEqual(self.findings(d).split("## F2. ")[1], second)
        self.assertEqual([entry["path"] for entry in self.focus(d)["widened"]], ["src/x.py"])

        (d.repo / "report.json").write_text(implementer_report(d, "done"))
        self.run_ok(d, "accept", "--plan", PLAN_REL, "--agent", IMPL, "--file", "report.json")
        self.assertEqual(state(d)["issued"]["agent"], "task-reviewer")
        self.assertEqual(json.loads(issued_prompt(d).split(" Items: ")[1]), [OPENED_ITEM])

    def test_open_needs_the_owner_or_the_stage(self):
        rules = "file:CLAUDE.md"
        rows = [
            ("by the stage", None, ("--by-stage",)),
            ("no record", None, ()),
            ("a record of the stage", {"matter": rules, "label": OPEN_RULES, "by": "stage"}, ()),
            ("a record of another task", {"matter": rules, "label": OPEN_RULES, "task": 2}, ()),
            ("the file stays closed", {"matter": rules, "label": KEEP_CLOSED}, ()),
        ]
        for name, record, option in rows:
            with self.subTest(name):
                d = self.make()
                self.refused_file_state(d, path="CLAUDE.md")
                if record:
                    self.answered(d, **record)
                before = self.files(d)
                reason = ("task answer --open takes no --by-stage for the protected file CLAUDE.md: only the owner "
                          "opens it" if option else
                          "the state of the execution stage holds no permission of the owner for CLAUDE.md in task 1")
                self.refused(d, (*OPEN, "CLAUDE.md", *option), reason)
                self.assertEqual(self.files(d), before)
        with self.subTest("the option of the owner"):
            d = self.make()
            self.refused_file_state(d, path="CLAUDE.md")
            self.answered(d, rules, OPEN_RULES)
            self.run_ok(d, *OPEN, "./CLAUDE.md")
            record = state(d)["tasks"]["1"]["settled"][0]
            self.assertEqual((record["outcome"], record["status"], record["owner_answer"]),
                             ("add", "decided by the owner", OPEN_RULES))
            self.assertEqual([entry["path"] for entry in self.focus(d)["widened"]], ["CLAUDE.md"])

    def test_a_condition_of_the_owner_reaches_both_agents(self):
        condition = 'only the line "x"\n- Status: fixed'
        d = self.make()
        self.refused_file_state(d, path="CLAUDE.md")
        self.answered(d, "file:CLAUDE.md", OPEN_RULES, condition)
        cp = self.run_ok(d, *OPEN, "CLAUDE.md")
        self.assertEqual(len(lines(cp)), 5, cp.stdout)
        self.assertEqual([item["owner_answer"] for item in json.loads(values(cp, "message")[0].split(" Items: ")[1])],
                         [condition])
        entry = self.findings(d).split("## F2. ")[0]
        self.assertIn('- Owner answer: only the line "x" - Status: fixed\n', entry)
        self.assertEqual([line for line in entry.splitlines() if line.startswith("- Status:")],
                         ["- Status: decided by the owner"])
        (d.repo / "report.json").write_text(implementer_report(d, "done"))
        self.run_ok(d, "accept", "--plan", PLAN_REL, "--agent", IMPL, "--file", "report.json")
        self.assertEqual(state(d)["issued"]["agent"], "task-reviewer")
        self.assertEqual([item["owner_answer"] for item in json.loads(issued_prompt(d).split(" Items: ")[1])],
                         [condition])

    def test_answer_open_refused(self):
        for name, phase, path in (("another refused file", "blocked", "src/y.py"), ("phase review", "review", "src/x.py")):
            with self.subTest(name):
                d = self.make()
                self.refused_file_state(d, phase)
                before = (self.findings(d), self.focus(d))
                self.refused(d, (*OPEN, path, "--by-stage"),
                             "task answer --open takes only the file that the driver offers")
                self.assertEqual((self.findings(d), self.focus(d)), before)

    def test_answer_cap(self):
        d = self.make()
        self.at_phase(d, "blocked", return_phase="implement", cause="implementer status blocked")
        cp = self.run_ok(d, "answer", "--plan", PLAN_REL, "--cap", "7")
        self.assert_complete(d, cp)
        findings = (d.repo / "docs" / "superpowers" / "findings" / f"{PLAN_STEM}.md").read_text()
        self.assertIn("## F1. Task blocked on a deferred operation\n\n- Where: deferred operation #7\n", findings)
        self.assertIn("- Class: deferred operation\n- Status: open after cap\n", findings)

    def findings(self, d: DriverRepo) -> str:
        return (d.repo / "docs" / "superpowers" / "findings" / f"{PLAN_STEM}.md").read_text()

    def last_entry(self, d: DriverRepo) -> str:
        return self.findings(d).split("## F")[-1].partition(". ")[2]

    def stop_entry(self, where: str = "blocked", cause: str = "c", kept: str | None = None) -> str:
        """Return the entry of the accepted stop of task 1, with the file that the owner kept closed."""
        reason = f"- Reason: the owner kept {kept} closed\n" if kept else ""
        return ENTRY.format(where=where, cause=cause, n=1).partition(". ")[2] + reason

    def test_an_accepted_stop_names_the_file_that_the_owner_kept_closed(self):
        rules = "file:CLAUDE.md"
        kept = {"matter": rules, "label": KEEP_CLOSED}
        failed = {"where": "tests", "cause": "c"}
        rows = [
            ("the option", {}, kept, "CLAUDE.md"),
            ("a record of the stage", {}, {**kept, "by": "stage"}, None),
            ("a stop of a reviewer", {"return_phase": "review"}, kept, None),
            ("failed checks", {"phase": "checks", "checks_failed": failed}, kept, None),
        ]
        for name, fields, record, path in rows:
            with self.subTest(name):
                d = self.make()
                self.refused_file_state(d, **{"path": "CLAUDE.md", **fields})
                if record:
                    self.answered(d, **record)
                self.run_ok(d, "answer", "--plan", PLAN_REL, "--accept", "1")
                where = "tests" if "checks_failed" in fields else "blocked"
                self.assertEqual(self.last_entry(d), self.stop_entry(where, kept=path))

    def test_answer_accept_after_failed_orchestrator_checks(self):
        checks = ("checks", "--plan", PLAN_REL, "--")
        third = ["task 3 of 3: implement", "action: dispatch"]
        failed = "the checks failed (exit 1)"
        d = self.make()
        self.checks_at(d)
        self.run_ok(d, *checks, "bash", "-c", "exit 0")
        cp = self.run_ok(d, *checks, "bash", "-c", "exit 1")
        self.assertEqual(lines(cp), ["task 2 of 3: implement", "action: ask", f"cause: {failed}", ACCEPT(2)])
        self.assertEqual(state(d)["tasks"]["2"]["checks_failed"], {"where": "bash -c 'exit 1'", "cause": failed})
        asked = (d.folder / "driver.json").read_bytes()
        cp = self.run_ok(d, "answer", "--plan", PLAN_REL, "--accept", "2")
        self.assertEqual(state(d)["tasks"]["2"]["phase"], "complete")
        self.assertNotIn("checks_failed", state(d)["tasks"]["2"])
        self.assertEqual(lines(cp)[:2], third)
        self.assertIn(ENTRY.format(where="bash -c 'exit 1'", cause=failed, n=2), self.findings(d))
        with self.subTest("a second run that passes"):
            (d.folder / "driver.json").write_bytes(asked)
            self.assertEqual(lines(self.run_ok(d, *checks, "bash", "-c", "exit 0"))[:2], third)
            self.assertEqual(state(d)["tasks"]["2"]["phase"], "complete")

    def test_the_last_task_accepted_with_a_closed_file_is_pushed(self):
        run = ["task 1 of 1: checks", "action: run", f"command: {CMD} checks --plan {PLAN_REL}"]
        accept, checks = ("answer", "--plan", PLAN_REL, "--accept", "1"), ("checks", "--plan", PLAN_REL)
        rows = [
            ("a blocked task", 0),
            ("a push that fails", 2),
        ]
        for name, code in rows:
            with self.subTest(name):
                d = self.make(ONE_TASK_PLAN.replace("### Task 1:", "**Checks:** `echo ran >> ../ran; exit 1`\n\n### Task 1:"))
                ran, argv = self.tmp(d) / "ran", self.tmp(d) / "done-argv"
                (self.tmp(d) / "done-code").write_text(f"{code}\n")
                self.at_phase(d, "blocked", return_phase="implement", cause="c")
                self.assertEqual(lines(self.run_ok(d, *accept)), run)
                cp = self.run_ok(d, *checks)
                self.assertFalse(ran.exists())
                self.assertEqual(argv.read_text().splitlines()[-1], "--no-wait")
                if code:
                    self.assertEqual(values(cp, "action"), ["ask"])
                    argv.unlink()
                    cp = self.run_ok(d, *accept)
                    self.assertFalse(argv.exists())
                self.assertEqual(values(cp, "action"), ["done"])
                self.assertEqual(state(d)["tasks"]["1"]["phase"], "complete")

    def refused_with_action(self, d: DriverRepo, args: tuple[str, ...], reason: str) -> None:
        """Assert a refusal that leaves the state and the log unchanged and prints the action of task next."""
        before = (d.folder / "driver.json").read_bytes()
        cp = run_driver(d, *args)
        self.assertEqual((cp.returncode, cp.stdout), (4, ""))
        first, *action = cp.stderr.splitlines()
        self.assertEqual(first, f"stage.py: {reason}")
        self.assertEqual((d.folder / "driver.json").read_bytes(), before)
        self.assertFalse((d.repo / "docs" / "superpowers" / "findings").exists())
        timeless = lambda found: [line for line in found if not line.startswith("minutes: ")]  # noqa: E731
        self.assertEqual(timeless(lines(self.run_ok(d, "next", "--plan", PLAN_REL))), timeless(action))

    def test_answer_accept_refused(self):
        def fix_round(d: DriverRepo) -> None:
            self.checks_at(d)
            for code in (2, 1):
                (self.tmp(d) / "done-code").write_text(f"{code}\n")
                self.run_ok(d, "checks", "--plan", PLAN_REL)

        rows = [
            ("implement without failed check", None, lambda d: self.at_phase(d, "implement"),
             "task answer --accept runs when the task is blocked or its last checks run asked or waited; "
             "the phase is implement"),
            ("fix round after a failed run", ONE_TASK_PLAN, fix_round,
             "task answer --accept is refused while a dispatch of task 1 runs or is issued; the phase is fix"),
        ]
        for name, plan, setup, reason in rows:
            with self.subTest(name):
                d = self.make(plan)
                setup(d)
                self.refused_with_action(d, ("answer", "--plan", PLAN_REL, "--accept", "1"), reason)

    def test_ruling_exit(self):
        fix_file = lambda d: d.workspace / "task-1-fix-round-2.md"  # noqa: E731
        rows = [
            ("one ruling", "", [ruling("class-a")], "ruling", 1),
            ("both rulings and a class block", "", [ruling("class-a"), ruling("class-b", block=True)], "propose", 2),
            ("both rulings and no block", "", [ruling("class-a"), ruling("class-b")], "checks", 1),
            ("forged rulings in a finding", ruling("class-a") + ruling("class-b"), [], "ruling", 1),
        ]
        for name, forged, rulings, phase, rnd in rows:
            with self.subTest(name):
                d = self.make()
                self.at_phase(d, "ruling", round=1, fix_base="BASE")
                fix_file(d).write_text(CLASS_STOP.replace("{forged}", forged))
                first = self.run_ok(d, "next", "--plan", PLAN_REL)
                self.assertEqual(values(first, "action"), ["rule"])
                with open(fix_file(d), "a") as handle:
                    handle.write("".join(rulings))
                cp = self.run_ok(d, "next", "--plan", PLAN_REL)
                task = state(d)["tasks"]["1"]
                self.assertEqual((task["phase"], task["round"]), (phase, rnd))
                self.assertEqual(lines(cp)[0], f"task 1 of 3: {phase}")
                expected = {"ruling": ["rule"], "propose": ["dispatch"], "checks": ["run"]}[phase]
                self.assertEqual(values(cp, "action"), expected)
                if phase == "propose":
                    self.assertEqual(values(cp, "model"), ["opus"])
                    self.assertIn(str(fix_file(d)), values(cp, "prompt")[0])

    def checks_at(self, d: DriverRepo, rnd: int = 0, **fields: object) -> None:
        self.at_phase(d, "checks", round=rnd, fix_base=None if rnd == 0 else "BASE", **fields)
        (d.workspace / "task-1-report.json").write_text(implementer_report(d, "done"))
        (d.workspace / f"task-1-review-{rnd}.json").write_text(reviewer_report([], "approve"))

    def assert_complete(self, d: DriverRepo, cp) -> None:
        self.assertEqual(lines(cp)[:2], ["task 2 of 3: implement", "action: self"])
        self.assertEqual(state(d)["tasks"]["1"]["phase"], "complete")
        self.assertIn("Task 1: complete", self.ledger(d))

    def assert_fix_round(self, d: DriverRepo, cp, where: str, code: int, total: int = 3) -> None:
        log = d.workspace / "task-1-checks-0.log"
        fix = d.workspace / "task-1-fix-round-1.md"
        self.assertEqual(fix.read_text(), failed_block(1, where, code, log))
        task = state(d)["tasks"]["1"]
        self.assertEqual((task["phase"], task["round"]), ("fix", 1))
        self.assertEqual(lines(cp), [
            f"task 1 of {total}: fix", "action: resume", "agent: implementer", f"agent_id: {IMPL}",
            f"message: {fix}{PRACTICES}",
        ])

    def test_checks_codes(self):
        checks = ("checks", "--plan", PLAN_REL)
        for code in (3, 4, 2, 1):
            with self.subTest(code=code):
                d = self.make(ONE_TASK_PLAN)
                self.checks_at(d, checks_failed={"where": "old", "cause": "old"})
                (self.tmp(d) / "done-code").write_text(f"{code}\n")
                if code == 2:
                    (self.tmp(d) / "done-stderr").write_text("gh: not logged in\nsecond line\n")
                cp = self.run_ok(d, *checks)
                body = d.workspace / "task-1-body.md"
                argv = (self.tmp(d) / "done-argv").read_text().splitlines()
                self.assertEqual(argv, ["--body-file", str(body), "--title", "feat: write a and b"])
                task = state(d)["tasks"]["1"]
                if code == 3:
                    self.assertEqual(task["phase"], "complete")
                    self.assertIn("Task 1: complete", self.ledger(d))
                elif code == 4:
                    self.assertEqual(lines(cp), [
                        "task 1 of 1: checks", "action: wait", "cause: the checks are pending (exit 4)",
                        f"command: {CMD} checks --plan {PLAN_REL}", ACCEPT(1),
                    ])
                    self.assertEqual(task["phase"], "checks")
                    self.assertEqual(task["checks_failed"],
                                     {"where": "task-done.sh", "cause": "the checks are pending (exit 4)"})
                elif code == 2:
                    self.assertEqual(lines(cp), ["task 1 of 1: checks", "action: ask", "cause: gh: not logged in",
                                                 ACCEPT(1)])
                    self.assertEqual(task["phase"], "checks")
                    self.assertEqual(task["checks_failed"], {"where": "task-done.sh", "cause": "gh: not logged in"})
                else:
                    self.assert_fix_round(d, cp, "task-done.sh", 1, total=1)
                    self.assertIn("task-done output", (d.workspace / "task-1-checks-0.log").read_text())
                if code in (3, 1):
                    self.assertNotIn("checks_failed", state(d)["tasks"]["1"])

    def test_the_draft_names_the_goal_or_the_title(self):
        goal = "**Goal:** One command writes a and b.\n"
        rows = [(ONE_TASK_PLAN, "feat: write a and b"),
                (ONE_TASK_PLAN.replace("**Spec:**", goal + "**Spec:**", 1), "One command writes a and b.")]
        for text, sentence in rows:
            with self.subTest(sentence):
                d = self.make(text)
                self.checks_at(d)
                (self.tmp(d) / "done-code").write_text("3\n")
                self.run_ok(d, "checks", "--plan", PLAN_REL)
                self.assertEqual((d.workspace / "task-1-body.md").read_text(),
                                 f"{sentence}\n\nThis is a draft. The description follows after the final review.\n")

    def test_last_task_with_plan_checks_runs_them_and_pushes_without_wait(self):
        checks = ("checks", "--plan", PLAN_REL)
        rows = [
            ("passing command", "**Checks:** `echo local run && true`", "complete"),
            ("failing command", "**Checks:** `echo broken; exit 4`", "fix"),
        ]
        for name, line, phase in rows:
            with self.subTest(name):
                d = self.make(ONE_TASK_PLAN.replace("### Task 1:", f"{line}\n\n### Task 1:"))
                self.checks_at(d)
                (self.tmp(d) / "done-code").write_text("0\n")
                cp = self.run_ok(d, *checks)
                self.assertEqual(state(d)["tasks"]["1"]["phase"], phase)
                argv = self.tmp(d) / "done-argv"
                if phase == "fix":
                    self.assertFalse(argv.exists())
                    self.assert_fix_round(d, cp, "Checks: echo broken; exit 4", 4, total=1)
                    continue
                self.assertEqual(argv.read_text().splitlines()[-1], "--no-wait")
                self.assertIn("Task 1: complete", self.ledger(d))

    def test_task_before_the_last_runs_the_plan_checks_and_never_pushes(self):
        checks = ("checks", "--plan", PLAN_REL)
        rows = [
            ("no Checks: line", None, "complete", ""),
            ("passing command", "**Checks:** `echo local run && true`", "complete", "local run\n"),
            ("failing command", "**Checks:** `echo broken; exit 4`", "fix", "broken\n"),
        ]
        for name, line, phase, output in rows:
            with self.subTest(name):
                plan = PLAN_TEXT if line is None else PLAN_TEXT.replace("### Task 1:", f"{line}\n\n### Task 1:")
                d = self.make(plan)
                self.checks_at(d)
                (self.tmp(d) / "done-code").write_text("1\n")
                cp = self.run_ok(d, *checks)
                self.assertFalse((self.tmp(d) / "done-argv").exists())
                self.assertEqual((d.workspace / "task-1-checks-0.log").read_text(), output)
                if phase == "complete":
                    self.assert_complete(d, cp)
                else:
                    self.assert_fix_round(d, cp, "Checks: echo broken; exit 4", 4)

    def test_failed_checks_after_the_last_round_go_to_the_log(self):
        d = self.make()
        self.checks_at(d, rnd=2)
        cp = self.run_ok(d, "checks", "--plan", PLAN_REL, "--", "bash", "-c", "echo check output; exit 1")
        self.assert_complete(d, cp)
        self.assertEqual((d.workspace / "task-1-checks-2.log").read_text(), "check output\n")
        self.assertIn("## F1. Failed check of the task\n", self.findings(d))
        self.assertIn("- Source: Task 1 (important)\n- Class: failed check\n- Status: open after cap\n", self.findings(d))
        self.assertFalse((d.workspace / "task-1-fix-round-3.md").exists())

    def full_checks_at(self, code: int, **fields: object) -> DriverRepo:
        """Return a repository at the checks of the last task of a plan whose Full checks: command exits with code."""
        d = self.make(FULL_PLAN)
        self.checks_at(d, **fields)
        (self.tmp(d) / "full-code").write_text(f"{code}\n")
        (self.tmp(d) / "done-code").write_text("0\n")
        return d

    def assert_full_asked(self, d: DriverRepo, cp) -> None:
        """Assert a question about the failed full checks, with the task open and the branch not pushed."""
        self.assertEqual((values(cp, "action"), state(d)["tasks"]["1"]["phase"]), (["ask"], "checks"))
        self.assertIn(f"Full checks: {FULL_COMMAND} failed (exit 1)", values(cp, "cause")[0])
        self.assertEqual(lines(cp)[-2:], [f"command: {CMD} checks --plan {PLAN_REL}", ACCEPT(1)])
        self.assertFalse((self.tmp(d) / "done-argv").exists())

    def assert_pushed(self, d: DriverRepo, cp, ran: list[str]) -> None:
        self.assertEqual(values(cp, "action"), ["done"])
        self.assertEqual((self.tmp(d) / "ran").read_text().split(), ran)
        self.assertEqual((self.tmp(d) / "done-argv").read_text().splitlines()[-1], "--no-wait")

    def test_full_checks_that_fail_after_the_last_round_keep_the_task_open(self):
        checks = ("checks", "--plan", PLAN_REL)
        d = self.full_checks_at(1, rnd=2)
        self.assert_full_asked(d, self.run_ok(d, *checks))
        self.assertEqual(values(self.run_ok(d, "next", "--plan", PLAN_REL), "action"), ["run"])
        (self.tmp(d) / "full-code").write_text("0\n")
        self.assert_pushed(d, self.run_ok(d, *checks), ["full", "full"])
        self.assertFalse((d.repo / "docs" / "superpowers" / "findings").exists())

    def test_full_checks_that_wait_for_a_shared_resource_run_again(self):
        checks = ("checks", "--plan", PLAN_REL)
        d = self.full_checks_at(75)
        cp = self.run_ok(d, *checks)
        self.assertEqual((values(cp, "action"), lines(cp)[-1]),
                         (["wait"], f"command: {CMD} checks --plan {PLAN_REL}"))
        self.assertEqual((state(d)["tasks"]["1"]["phase"], state(d)["tasks"]["1"]["round"]), ("checks", 0))
        self.assertFalse((self.tmp(d) / "done-argv").exists())

    def test_a_stop_of_the_last_task_still_needs_the_full_checks(self):
        answer = ("answer", "--plan", PLAN_REL)
        for name, args in (("accepted stop", ("--accept", "1")), ("deferred operation", ("--cap", "7"))):
            with self.subTest(name):
                d = self.full_checks_at(1)
                data = state(d)
                data["tasks"]["1"].update(phase="blocked", return_phase="implement", cause="c")
                (d.folder / "driver.json").write_text(json.dumps(data))
                self.assertEqual(values(self.run_ok(d, *answer, *args), "action"), ["run"])
                self.assert_full_asked(d, self.run_ok(d, "checks", "--plan", PLAN_REL))
        with self.subTest("a command of the caller"):
            d = self.full_checks_at(1)
            self.refused(d, ("checks", "--plan", PLAN_REL, "--", "true"),
                         "the last task of a plan with a Full checks: line takes no other command")

    def test_only_the_owner_accepts_failed_full_checks(self):
        accept = ("answer", "--plan", PLAN_REL, "--accept", "1")
        label = "Accept the stop: the task counts as done"
        rows = [
            ("no answer", None, False),
            ("the stage", {"by": "stage", "call": 2}, False),
            ("an answer from before the failure", {"by": "owner", "call": 1}, False),
            ("another option", {"by": "owner", "call": 2, "label": "Run the full checks again"}, False),
            ("the owner", {"by": "owner", "call": 2}, True),
        ]
        for name, record, accepted in rows:
            with self.subTest(name):
                d = self.full_checks_at(1, rnd=2)
                path = d.folder / "execution.json"
                path.write_text(json.dumps({**json.loads(path.read_text()), "calls": 2}))
                self.run_ok(d, "checks", "--plan", PLAN_REL)
                if record:
                    answer = {"matter": "task-1-stopped", "task": 1, "question": "Q?", "option": 0, "label": label,
                              "text": None, **record}
                    path.write_text(json.dumps({**json.loads(path.read_text()), "answers": [answer]}))
                if not accepted:
                    self.refused(d, accept, "task answer --accept 1: the full checks failed, and the state of the "
                                            "execution stage holds no later answer of the owner that accepts this")
                    continue
                self.assertEqual(values(self.run_ok(d, *accept), "action"), ["run"])
                self.assert_pushed(d, self.run_ok(d, "checks", "--plan", PLAN_REL), ["full"])

    def test_the_plan_checks_know_the_task_except_the_last_one(self):
        checks = "**Checks:** `printf '%s|%s' \"${TASK_BASE-unset}\" \"${TASK_TESTS-unset}\" > ../vars`\n\n### Task 1:"
        files = "- Create: `a.txt`\n- Test: `tests/a.py:3`\n- Test: `tests/b.py`"
        for name, text, last in (("an earlier task", PLAN_TEXT, False), ("the last task", ONE_TASK_PLAN, True)):
            with self.subTest(name):
                d = self.make(text.replace("### Task 1:", checks).replace("- Create: `a.txt`", files))
                d.env["TASK_BASE"] = "outer"
                (self.tmp(d) / "done-code").write_text("0\n")
                self.checks_at(d)
                base = state(d)["tasks"]["1"]["base"]
                self.run_ok(d, "checks", "--plan", PLAN_REL)
                self.assertEqual((self.tmp(d) / "vars").read_text(),
                                 "unset|unset" if last else f"{base}|tests/a.py\ntests/b.py")

    def test_empty_fix_round_after_failed_checks(self):
        checks = ("checks", "--plan", PLAN_REL, "--")
        d = self.make()
        self.checks_at(d)
        self.run_ok(d, *checks, "bash", "-c", "exit 7")
        data = state(d)
        data["tasks"]["1"].update(phase="re-review", fix_base=git(d, "rev-parse", "HEAD"), fallback=True)
        data.update(issued=None, running=None)
        (d.folder / "driver.json").write_text(json.dumps(data))
        cp = self.run_ok(d, "next", "--plan", PLAN_REL)
        self.assertEqual(lines(cp)[:2], ["task 1 of 3: checks", "action: run"])
        self.assert_complete(d, self.run_ok(d, *checks, "bash", "-c", "exit 0"))

    def test_stage_session_ends_after_a_task(self):
        checks = ("checks", "--plan", PLAN_REL, "--")
        end = ["task 2 of 3: implement", "action: end-session", END_NOTE]
        d = self.make()
        d.env["HARNESS_STAGE_SESSION"] = "stage-session-1"
        self.checks_at(d)
        cp = self.run_ok(d, *checks, "bash", "-c", "exit 0")
        self.assertEqual(lines(cp), end)
        self.assertEqual((state(d)["task"], state(d)["session_end"]), (2, True))
        self.assertIn("Task 1: complete", self.ledger(d))
        self.assertFalse(Path(state(d)["tasks"]["1"]["files"]["focus"]).exists())
        self.assertEqual(lines(self.run_ok(d, "next", "--plan", PLAN_REL)), end)
        self.assertTrue(task_driver.take_session_end(d.folder))
        self.assertFalse(task_driver.take_session_end(d.folder))
        self.assertEqual(lines(self.run_ok(d, "next", "--plan", PLAN_REL))[:2], ["task 2 of 3: implement", "action: self"])

    def test_checks_wrong_phase(self):
        d = self.make()
        self.at_phase(d, "review")
        self.refused(d, ("checks", "--plan", PLAN_REL), "task checks runs in the phase checks; the phase is review")


if __name__ == "__main__":
    unittest.main()
