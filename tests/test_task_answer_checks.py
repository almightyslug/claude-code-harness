"""Tests for `stage.py task answer`, `stage.py task checks` and the ruling exit of `task next`."""
from __future__ import annotations

import json
import shlex
import shutil
import subprocess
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
from _findings_log import log_lock, log_path  # noqa: E402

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
GO_ON = "Open src/x.py and go on with the task"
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
            *[(f"decision {args[0]}", {"phase": "decision", "return_phase": "implement"}, args, None,
               "task answer runs in the phase blocked; the phase is decision. "
               "Run stage.py task next and settle the items.") for args in (("--resume",), ("--dispatch", "opus"))],
            ("blocked review dispatch", {"phase": "blocked", "return_phase": "review", "reviewers": [REVIEWER]},
             ("--dispatch", "opus"), ["task 1 of 3: review", "action: dispatch", "agent: task-reviewer", "model: opus"],
             None),
            ("blocked review haiku", {"phase": "blocked", "return_phase": "review"}, ("--dispatch", "haiku"),
             None, "haiku is not an allowed model of task-reviewer; allowed: sonnet, opus"),
            ("blocked fix resume", {"phase": "blocked", "return_phase": "fix", "round": 1, "fix_base": "BASE"},
             ("--resume",),
             ["task 1 of 3: fix", "action: resume", "agent: implementer", f"agent_id: {IMPL}", CONTINUE], None),
            ("review", {"phase": "review"}, ("--resume",),
             None, "task answer runs in the phase blocked; the phase is review"),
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

    def test_the_owner_opens_a_file_that_is_not_protected(self):
        d = self.make()
        self.refused_file_state(d)
        self.answered(d, "task-1-stopped", GO_ON)
        self.run_ok(d, *OPEN, "src/x.py")
        self.assertIn(OPENED_ENTRY.format(who="owner", answer=f"- Owner answer: {GO_ON}\n"), self.findings(d))

    def test_open_needs_the_owner_or_the_stage(self):
        rules = "file:CLAUDE.md"
        rows = [
            ("by the stage", None, ("--by-stage",)),
            ("by the stage with the option of the owner", {"matter": rules, "label": OPEN_RULES}, ("--by-stage",)),
            ("no record", None, ()),
            ("a record of the stage", {"matter": rules, "label": OPEN_RULES, "by": "stage"}, ()),
            ("a record of another task", {"matter": rules, "label": OPEN_RULES, "task": 2}, ()),
            ("a text and no option", {"matter": rules, "label": None, "text": "yes, open it"}, ()),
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
        with self.subTest("a file that is not protected needs a record or --by-stage"):
            d = self.make()
            self.refused_file_state(d)
            before = self.files(d)
            self.refused(d, (*OPEN, "src/x.py"),
                         "the state of the execution stage holds no permission of the owner for src/x.py in task 1")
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

    def test_by_stage_belongs_to_open(self):
        d = self.make()
        self.refused_file_state(d)
        cp = run_driver(d, "answer", "--plan", PLAN_REL, "--resume", "--by-stage")
        self.assertEqual((cp.returncode, cp.stderr), (64, "stage.py: --by-stage is valid only with --open\n"))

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

    def test_paths_that_need_quoting(self):
        for path in ("a b/CLAUDE.md", "-x/CLAUDE.md"):
            with self.subTest(path):
                d = self.make()
                self.refused_file_state(d, path=path)
                self.answered(d, f"file:{path}", f"Open {path} for this task")
                [command] = [value for value in values(self.run_ok(d, "next", "--plan", PLAN_REL), "command")
                             if "--open" in value]
                self.run_ok(d, *shlex.split(command)[3:])
                self.assertEqual([entry["path"] for entry in self.focus(d)["widened"]], [path])

    def test_answer_open_refused(self):
        text = "task answer --open takes only the file that the driver offers"
        rows = [
            ("another refused file", "blocked", {}, "src/y.py"),
            ("a file that is not settled", "blocked", {}, "src/z.py"),
            ("a path outside the repository", "blocked", {}, "../x.py"),
            ("a task that blocks for another cause", "blocked", {"offered_file": None}, "src/x.py"),
            *[(f"phase {phase}", phase, {}, "src/x.py") for phase in ("implement", "review", "checks")],
        ]
        for name, phase, fields, path in rows:
            with self.subTest(name):
                d = self.make()
                self.refused_file_state(d, phase, **fields)
                before = (self.findings(d), self.focus(d))
                self.refused(d, (*OPEN, path, "--by-stage"), text)
                self.assertEqual((self.findings(d), self.focus(d)), before)
        with self.subTest("the plan changed"):
            d = self.make()
            self.refused_file_state(d)
            with open(d.repo / PLAN_REL, "a") as plan:
                plan.write("A new line.\n")
            before = (self.findings(d), self.focus(d))
            self.refused(d, (*OPEN, "src/x.py", "--by-stage"), "The plan changed since task next. Nothing was written. "
                                                 f"Run {CMD} next --plan {PLAN_REL}.")
            self.assertEqual((self.findings(d), self.focus(d)), before)

    def test_an_answer_clears_the_offered_file(self):
        d = self.make()
        self.refused_file_state(d)
        self.run_ok(d, "answer", "--plan", PLAN_REL, "--resume")
        self.assertNotIn("offered_file", state(d)["tasks"]["1"])

    def test_answer_cap(self):
        d = self.make()
        self.at_phase(d, "blocked", return_phase="implement", cause="implementer status blocked")
        cp = self.run_ok(d, "answer", "--plan", PLAN_REL, "--cap", "7")
        self.assert_complete(d, cp)
        findings = (d.repo / "docs" / "superpowers" / "findings" / f"{PLAN_STEM}.md").read_text()
        self.assertIn("## F1. Task blocked on a deferred operation\n\n- Where: deferred operation #7\n", findings)
        self.assertIn("- Class: deferred operation\n- Status: open after cap\n", findings)

    def test_answer_waits_for_the_lock_of_the_log(self):
        d = self.make()
        self.at_phase(d, "blocked", return_phase="implement", cause="implementer status blocked")
        log = log_path(d.repo, PLAN_REL)
        with log_lock(log):
            process = subprocess.Popen(
                [sys.executable, str(TOOLS / "stage.py"), "task", "answer", "--plan", PLAN_REL, "--cap", "7"],
                cwd=d.repo, env=d.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            self.addCleanup(process.kill)
            with self.assertRaises(subprocess.TimeoutExpired):
                process.wait(timeout=2)
            log.write_text("# Findings log: x\n\n## F1. Written in the lock\n")
        out, err = process.communicate(timeout=60)
        self.assertEqual(process.returncode, 0, out + err)
        self.assertIn("## F1. Written in the lock\n\n## F2. Task blocked on a deferred operation\n", self.findings(d))

    def test_answer_cap_outside_blocked(self):
        for phase in ("decision", "review", "checks"):
            with self.subTest(phase):
                d = self.make()
                self.at_phase(d, phase, return_phase="implement")
                self.refused(d, ("answer", "--plan", PLAN_REL, "--cap", "7"),
                             f"task answer --cap runs in the phase blocked; the phase is {phase}")
                self.assertFalse((d.repo / "docs" / "superpowers" / "findings").exists())

    def findings(self, d: DriverRepo) -> str:
        return (d.repo / "docs" / "superpowers" / "findings" / f"{PLAN_STEM}.md").read_text()

    def test_answer_accept_blocked(self):
        d = self.make()
        self.at_phase(d, "blocked", return_phase="implement", cause="empty commit range: X..HEAD")
        cp = self.run_ok(d, "answer", "--plan", PLAN_REL, "--accept", "1")
        self.assert_complete(d, cp)
        self.assertIn(ENTRY.format(where="blocked", cause="empty commit range: X..HEAD", n=1), self.findings(d))
        self.refused(d, ("answer", "--plan", PLAN_REL, "--accept", "1"),
                     "task answer --accept 1: task 1 is not the current task; the current task is 2")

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
            ("the option with words", {}, {**kept, "text": "not in this cycle"}, "CLAUDE.md"),
            ("no record", {}, None, None),
            ("a record of the stage", {}, {**kept, "by": "stage"}, None),
            ("a record of another task", {}, {**kept, "task": 2}, None),
            ("a record of another file", {}, {**kept, "matter": "file:AGENTS.md"}, None),
            ("the option to open the file", {}, {**kept, "label": OPEN_RULES}, None),
            ("words and no option", {}, {"matter": rules, "label": None, "text": KEEP_CLOSED}, None),
            ("a stop of a reviewer", {"return_phase": "review"}, kept, None),
            ("failed checks", {"phase": "checks", "checks_failed": failed}, kept, None),
            ("failed checks and a closed file with the name None", {"phase": "checks", "checks_failed": failed},
             {**kept, "matter": "file:None"}, None),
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

    def test_only_the_stop_on_the_closed_file_names_it(self):
        accept = ("answer", "--plan", PLAN_REL, "--accept", "1")
        d = self.make(ONE_TASK_PLAN)
        self.refused_file_state(d, path="CLAUDE.md")
        self.answered(d, "file:CLAUDE.md", KEEP_CLOSED)
        self.run_ok(d, *accept)
        self.assertEqual(self.last_entry(d), self.stop_entry(kept="CLAUDE.md"))
        (self.tmp(d) / "done-code").write_text("2\n")
        self.run_ok(d, "checks", "--plan", PLAN_REL)
        failed = state(d)["tasks"]["1"]["checks_failed"]
        self.run_ok(d, *accept)
        self.assertEqual(self.last_entry(d), self.stop_entry(**failed))

    def test_answer_accept_after_failed_orchestrator_checks(self):
        checks = ("checks", "--plan", PLAN_REL, "--")
        d = self.make()
        self.checks_at(d)
        self.run_ok(d, *checks, "bash", "-c", "exit 0")
        self.run_ok(d, *checks, "bash", "-c", "exit 1")
        self.assertEqual(state(d)["tasks"]["2"]["checks_failed"],
                         {"where": "bash -c 'exit 1'", "cause": "the checks failed (exit 1)"})
        cp = self.run_ok(d, "answer", "--plan", PLAN_REL, "--accept", "2")
        self.assertEqual(state(d)["tasks"]["2"]["phase"], "complete")
        self.assertNotIn("checks_failed", state(d)["tasks"]["2"])
        self.assertEqual(lines(cp)[:2], ["task 3 of 3: implement", "action: dispatch"])
        self.assertIn(ENTRY.format(where="bash -c 'exit 1'", cause="the checks failed (exit 1)", n=2),
                      self.findings(d))

    def test_the_last_task_accepted_with_a_closed_file_is_pushed(self):
        run = ["task 1 of 1: checks", "action: run", f"command: {CMD} checks --plan {PLAN_REL}"]
        accept, checks = ("answer", "--plan", PLAN_REL, "--accept", "1"), ("checks", "--plan", PLAN_REL)
        rows = [
            ("a blocked task", ONE_TASK_PLAN, "blocked", 0),
            ("failed Checks: of the orchestrator",
             ONE_TASK_PLAN.replace("**Model:** sonnet", "**Model:** orchestrator"), "implement", 0),
            ("a push that fails", ONE_TASK_PLAN, "blocked", 2),
        ]
        for name, plan, phase, code in rows:
            with self.subTest(name):
                d = self.make(plan.replace("### Task 1:", "**Checks:** `echo ran >> ../ran; exit 1`\n\n### Task 1:"))
                ran, argv = self.tmp(d) / "ran", self.tmp(d) / "done-argv"
                (self.tmp(d) / "done-code").write_text(f"{code}\n")
                self.at_phase(d, phase, return_phase="implement", cause="c")
                if phase == "implement":
                    self.assertEqual(values(self.run_ok(d, *checks), "action"), ["ask"])
                    ran.unlink()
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

    def test_the_last_task_that_stopped_after_its_push_is_complete_when_accepted(self):
        for code in (4, 2):
            with self.subTest(code=code):
                d = self.make(ONE_TASK_PLAN)
                self.checks_at(d)
                (self.tmp(d) / "done-code").write_text(f"{code}\n")
                self.run_ok(d, "checks", "--plan", PLAN_REL)
                cp = self.run_ok(d, "answer", "--plan", PLAN_REL, "--accept", "1")
                self.assertEqual(values(cp, "action"), ["done"])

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
        with self.subTest("not in the plan"):
            d = self.make()
            self.at_phase(d, "blocked", return_phase="implement", cause="c")
            self.refused(d, ("answer", "--plan", PLAN_REL, "--accept", "99"),
                         "task answer --accept 99: task 99 is not the current task; the current task is 1")

    def test_answer_kinds_exclude_each_other(self):
        d = self.make()
        cp = run_driver(d, "answer", "--plan", PLAN_REL, "--cap", "7", "--accept", "1")
        self.assertEqual((cp.returncode, cp.stderr),
                         (64, "stage.py: argument --accept: not allowed with argument --cap\n"))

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
        for code in (0, 3, 4, 2, 1):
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
                text = body.read_text()
                for part in ("Task 1: Write a", "done", "approve"):
                    self.assertIn(part, text)
                task = state(d)["tasks"]["1"]
                if code in (0, 3):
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
                if code in (0, 3, 1):
                    self.assertNotIn("checks_failed", state(d)["tasks"]["1"])

    def test_last_task_with_plan_checks_runs_them_and_pushes_without_wait(self):
        checks = ("checks", "--plan", PLAN_REL)
        rows = [
            ("passing command", "**Checks:** `echo local run && true`", 0, "complete"),
            ("failing command", "**Checks:** `echo broken; exit 4`", 0, "fix"),
            ("push setup error", "**Checks:** `true`", 2, "checks"),
        ]
        for name, line, done_code, phase in rows:
            with self.subTest(name):
                d = self.make(ONE_TASK_PLAN.replace("### Task 1:", f"{line}\n\n### Task 1:"))
                self.checks_at(d)
                (self.tmp(d) / "done-code").write_text(f"{done_code}\n")
                cp = self.run_ok(d, *checks)
                self.assertEqual(state(d)["tasks"]["1"]["phase"], phase)
                argv = self.tmp(d) / "done-argv"
                if phase == "fix":
                    self.assertFalse(argv.exists())
                    self.assert_fix_round(d, cp, "Checks: echo broken; exit 4", 4, total=1)
                    continue
                self.assertEqual(argv.read_text().splitlines()[-1], "--no-wait")
                if phase == "complete":
                    self.assertIn("Task 1: complete", self.ledger(d))
                else:
                    self.assertEqual(lines(cp)[1], "action: ask")

    def test_task_before_the_last_runs_the_plan_checks_and_never_pushes(self):
        checks = ("checks", "--plan", PLAN_REL)
        rows = [
            ("no Checks: line", None, "complete", ""),
            ("passing command", "**Checks:** `echo local run && true`", "complete", "local run\n"),
            ("plain line", "Checks: echo plain", "complete", "plain\n"),
            ("failing command", "**Checks:** `echo broken; exit 4`", "fix", "broken\n"),
            ("line inside a task", None, "complete", ""),
        ]
        for name, line, phase, output in rows:
            with self.subTest(name):
                plan = PLAN_TEXT if line is None else PLAN_TEXT.replace("### Task 1:", f"{line}\n\n### Task 1:")
                if name == "line inside a task":
                    plan = PLAN_TEXT.replace("- [ ] **Step 1: Write a**", "**Checks:** `exit 1`")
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

    def test_local_checks_reads_only_the_plan_head(self):
        rows = [
            ("# P\n\n**Checks:** `make test`\n\n### Task 1: A\n", "make test"),
            ("# P\n\nChecks: a && b\n", "a && b"),
            ("# P\n\n```\nChecks: fenced\n```\n\n### Task 1: A\n", None),
            ("# P\n\n### Task 1: A\n\nChecks: late\n", None),
            ("# P\n\n**Checks:**\n", None),
        ]
        for plan, expected in rows:
            with self.subTest(plan=plan):
                self.assertEqual(task_driver.local_checks(plan), expected)

    def test_pull_request_title_reads_only_the_plan_head(self):
        rows = [
            ("# P\n\n**Pull request title:** `fix(a): b`\n\n### Task 1: A\n", "fix(a): b"),
            ("# P\n\nPull request title: fix: b\n", "fix: b"),
            ("# P\n\n### Task 1: A\n\nPull request title: fix: late\n", None),
            ("# P\n\n```\nPull request title: fix: fenced\n```\n", None),
        ]
        for plan, expected in rows:
            with self.subTest(plan=plan):
                self.assertEqual(task_driver.pull_request_title(plan), expected)

    def test_last_task_without_a_title_line_names_the_missing_line(self):
        d = self.make(ONE_TASK_PLAN.replace("**Pull request title:** `feat: write a and b`\n", ""))
        self.checks_at(d)
        cp = run_driver(d, "checks", "--plan", PLAN_REL)
        self.assertNotEqual(cp.returncode, 0)
        self.assertIn("Pull request title:", cp.stderr)
        self.assertFalse((self.tmp(d) / "done-argv").exists())

    def test_checks_caller_command(self):
        checks = ("checks", "--plan", PLAN_REL, "--")
        d = self.make()
        self.checks_at(d)
        self.assert_complete(d, self.run_ok(d, *checks, "bash", "-c", "exit 0"))
        self.assertFalse((self.tmp(d) / "done-argv").exists())

        d = self.make()
        self.checks_at(d)
        cp = self.run_ok(d, *checks, "bash", "-c", "exit 7")
        self.assert_fix_round(d, cp, "bash -c 'exit 7'", 7)

        d = self.make()
        self.checks_at(d, rnd=2)
        cp = self.run_ok(d, *checks, "bash", "-c", "echo check output; exit 1")
        self.assert_complete(d, cp)
        log = d.workspace / "task-1-checks-2.log"
        self.assertEqual(log.read_text(), "check output\n")
        findings = (d.repo / "docs" / "superpowers" / "findings" / f"{PLAN_STEM}.md").read_text()
        self.assertIn("## F1. Failed check of the task\n", findings)
        self.assertIn("- Source: Task 1 (important)\n- Class: failed check\n- Status: open after cap\n", findings)
        self.assertFalse((d.workspace / "task-1-fix-round-3.md").exists())

    def test_empty_fix_round_after_failed_checks(self):
        checks = ("checks", "--plan", PLAN_REL, "--")
        rows = [("after failed checks", True, "checks"), ("after review findings", False, "blocked")]
        for name, from_checks, phase in rows:
            with self.subTest(name):
                d = self.make()
                if from_checks:
                    self.checks_at(d)
                    self.run_ok(d, *checks, "bash", "-c", "exit 7")
                else:
                    self.at_phase(d, "fix", round=1, fix_base=None, fallback=True)
                data = state(d)
                data["tasks"]["1"].update(phase="re-review", fix_base=git(d, "rev-parse", "HEAD"), fallback=True)
                data.update(issued=None, running=None)
                (d.folder / "driver.json").write_text(json.dumps(data))
                cp = self.run_ok(d, "next", "--plan", PLAN_REL)
                self.assertEqual(lines(cp)[0], f"task 1 of 3: {phase}")
                self.assertEqual(state(d)["tasks"]["1"]["phase"], phase)
                if from_checks:
                    self.assertEqual(values(cp, "action"), ["run"])
                    self.assert_complete(d, self.run_ok(d, *checks, "bash", "-c", "exit 0"))

    def test_fix_round_with_a_commit_clears_the_checks_mark(self):
        d = self.make()
        self.checks_at(d)
        self.run_ok(d, "checks", "--plan", PLAN_REL, "--", "bash", "-c", "exit 7")
        data = state(d)
        data["tasks"]["1"].update(phase="re-review", fix_base=git(d, "rev-parse", "HEAD~1"))
        data.update(issued=None, running=None)
        (d.folder / "driver.json").write_text(json.dumps(data))
        cp = self.run_ok(d, "next", "--plan", PLAN_REL)
        self.assertEqual(values(cp, "agent"), ["re-reviewer"])
        self.assertNotIn("fix_after_checks", state(d)["tasks"]["1"])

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

    def test_last_task_ends_the_stage_in_its_session(self):
        d = self.make(PLAN_TEXT[:PLAN_TEXT.index("### Task 2")])
        d.env["HARNESS_STAGE_SESSION"] = "stage-session-1"
        self.checks_at(d)
        cp = self.run_ok(d, "checks", "--plan", PLAN_REL, "--", "bash", "-c", "exit 0")
        self.assertEqual(values(cp, "action"), ["done"], cp.stdout)
        self.assertFalse(task_driver.take_session_end(d.folder))

    def test_checks_orchestrator_task(self):
        checks = ("checks", "--plan", PLAN_REL, "--")
        d = self.make()
        self.checks_at(d)
        self.run_ok(d, *checks, "bash", "-c", "exit 0")
        cp = self.run_ok(d, *checks, "bash", "-c", "exit 1")
        self.assertEqual(lines(cp), ["task 2 of 3: implement", "action: ask", "cause: the checks failed (exit 1)",
                                     ACCEPT(2)])
        self.assertEqual(state(d)["tasks"]["2"]["phase"], "implement")
        cp = self.run_ok(d, *checks, "bash", "-c", "exit 0")
        self.assertEqual(state(d)["tasks"]["2"]["phase"], "complete")
        self.assertIn("Task 2: complete", self.ledger(d))
        self.assertEqual(lines(cp)[:4], ["task 3 of 3: implement", "action: dispatch", "agent: implementer",
                                         "model: haiku"])

    def test_checks_wrong_phase(self):
        d = self.make()
        self.at_phase(d, "review")
        self.refused(d, ("checks", "--plan", PLAN_REL), "task checks runs in the phase checks; the phase is review")

    def test_checks_lock(self):
        rows = [
            ("checks", "checks", ("checks", "--plan", PLAN_REL, "--", "bash", "-c", "exit 0")),
            ("answer", "decision", ("answer", "--plan", PLAN_REL, "--resume")),
            ("answer --cap", "blocked", ("answer", "--plan", PLAN_REL, "--cap", "7")),
            ("answer --accept", "blocked", ("answer", "--plan", PLAN_REL, "--accept", "1")),
        ]
        for name, phase, args in rows:
            with self.subTest(name):
                d = self.make()
                self.at_phase(d, phase, return_phase="implement")
                with task_driver.accept_lock(d.folder):
                    self.refused(d, args, "the report is already being accepted")


if __name__ == "__main__":
    unittest.main()
