"""Tests for the driver state, `stage.py task next`, `task reset` and the claim function."""
from __future__ import annotations

import hashlib
import json
import multiprocessing
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from tests.driver_helpers import (
    issued_prompt,
    PLAN_REL, PLAN_TEXT, SID, DriverRepo, accept_fixes, driver_repo_for, git, implementer_report, lines, run_driver, state, values,
)
from tests.helpers import HOOKS, TOOLS

sys.path.insert(0, str(HOOKS))
sys.path.insert(0, str(TOOLS))
import task_driver  # noqa: E402
from _findings_log import STAGE_DECIDED, log_path  # noqa: E402
from _stage_questions import Stopped  # noqa: E402

CMD = "python3 ~/.claude/tools/stage.py task"
PRACTICES = " Practices: read ~/.claude/practices/common.md before you start."
SYMPTOM = "Today the owner runs X by hand. After this change one command runs X."
RISKY_TEXT = (
    ' Before the review, read in ~/.claude/skills/security-audit/ the sections "Core discipline" and "Val'
    'idation rules" of the file that matches the diff: AI-AND-LLM.md for hooks, agent files, sub-agent pr'
    'ompts, tools that read model output and MCP; SUPPLY-CHAIN-AND-RELEASE.md for install.sh, '
    'CI, dependencies, plugins and skills from outside; DATA-ISOLATION-AND-LIFECYCLE.md for data of sev'
    'eral tenants or owners, object links, exports and deletion; MEMORY-SAFETY-AND-BINARY.md for unsafe '
    'code and calls into C; WEB-PROTOCOL-AND-AUTH.md for HTTP handlers, sessions and sign-in; RESOURCE-'
    'EXHAUSTION-AND-AVAILABILITY.md for limits, queues and timeouts; CLIENT-SIDE.md for code that runs '
    'in a browser; for any other risky diff, the one block of ATTACK'
    '-CLASSES.md whose title matches the changed code. A diff that matches two rows gets both.'
)
ALREADY_RUNS = (
    "the implementer of task 1 already runs. Accept its report with stage.py task accept, "
    "or clear the mark with stage.py task reset."
)
NO_DISPATCH = "no dispatch is issued for this plan task. Run stage.py task next."


def refused(path: str) -> dict:
    """Return what the driver reads of the record of a file that the stage refused."""
    return {"kind": "file", "path": path, "outcome": "refuse"}


def claim_worker(folder: str, barrier, queue) -> None:
    barrier.wait()
    queue.put(task_driver.claim(Path(folder), "implementer", "sonnet", ""))


class DriverTest(unittest.TestCase):
    def make(self) -> DriverRepo:
        return driver_repo_for(self)

    def next_ok(self, d: DriverRepo, *args: str, cwd: Path | None = None):
        cp = run_driver(d, "next", "--plan", PLAN_REL, *args, cwd=cwd)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        return cp

    def write_decisions(self, d: DriverRepo) -> None:
        log = log_path(d.repo, PLAN_REL)
        log.parent.mkdir(parents=True)
        items = ("File: a.py", "File: b.py", "Question: Q?")
        log.write_text("\n".join(f"## F{number}. T\n\n- {item}\n- Status: {STAGE_DECIDED}\n"
                                 for number, item in enumerate(items, 1)))

    def plan(self, d: DriverRepo) -> Path:
        return d.repo / PLAN_REL

    def brief(self, d: DriverRepo, n: int) -> str:
        return str(d.workspace / f"task-{n}-brief.md")

    def commit(self, d: DriverRepo, name: str) -> None:
        (d.repo / name).write_text(f"{name}\n")
        git(d, "add", name)
        git(d, "commit", "-q", "-m", f"add {name}")

    def set_task(self, d: DriverRepo, n: int, **fields) -> None:
        data = state(d)
        data["tasks"][str(n)].update(fields)
        data["issued"] = None
        data["running"] = None
        (d.folder / "driver.json").write_text(json.dumps(data))

    def save_report(self, d: DriverRepo, n: int) -> dict:
        """Save a needs_decision report of task n as task accept does, and return the files of the task."""
        saved = d.workspace / f"task-{n}-report.json"
        saved.write_text(implementer_report(d, "needs_decision"))
        return {**state(d)["tasks"][str(n)]["files"], "report": str(saved)}

    def ledger(self, d: DriverRepo) -> list[str]:
        return (d.workspace / "progress.md").read_text().splitlines()


class TaskNextTest(DriverTest):
    def test_first_call_starts_task_one(self):
        d = self.make()
        cp = self.next_ok(d)
        expected = [
            "task 1 of 3: implement", "action: dispatch", "agent: implementer", "model: sonnet",
            f"prompt: Implement the task in {self.brief(d, 1)}.{PRACTICES}",
        ]
        self.assertEqual(lines(cp), expected)
        self.assertEqual(Path(self.brief(d, 1)).read_text(), task_driver.task_block(self.plan(d).read_text(), 1))
        self.assertEqual(self.ledger(d)[-1], "Task 1: start")
        focus = json.loads((d.repo / ".claude" / "focus" / f"{SID}.json").read_text())
        self.assertEqual(focus["symptom"], SYMPTOM)
        self.assertEqual(focus["files"], ["a.txt"])
        data = state(d)
        task = data["tasks"]["1"]
        self.assertEqual(task["base"], git(d, "rev-parse", "HEAD"))
        self.assertEqual(task["phase"], "implement")
        self.assertEqual(data["issued"], {
            "kind": "dispatch", "agent": "implementer", "model": "sonnet", "agent_id": None,
            "prompt": f"Implement the task in {self.brief(d, 1)}.{PRACTICES}", "lines": expected,
        })
        self.assertIsNone(data["running"])

    def test_repeated_call_prints_same_action(self):
        d = self.make()
        first = self.next_ok(d)
        before = (d.folder / "driver.json").read_bytes()
        second = self.next_ok(d)
        self.assertEqual(first.stdout, second.stdout)
        self.assertEqual((d.folder / "driver.json").read_bytes(), before)
        self.assertEqual(self.ledger(d).count("Task 1: start"), 1)

    def test_each_phase_prints_its_action(self):
        def fix_file(d, r):
            return str(d.workspace / f"task-1-fix-round-{r}.md")

        def package(d, n, r):
            return str(d.workspace / f"task-{n}-package-{r}.diff")

        rows = [
            ("implement", 1, {}, lambda d, base: [
                "action: dispatch", "agent: implementer", "model: sonnet",
                f"prompt: Implement the task in {self.brief(d, 1)}.{PRACTICES}",
            ]),
            ("review", 1, {}, lambda d, base: [
                "action: dispatch", "agent: task-reviewer", "model: sonnet",
                f"prompt: Review task 1 with the brief {self.brief(d, 1)} and the review package {package(d, 1, 0)}.{PRACTICES}",
            ]),
            ("fix", 1, {"round": 1, "implementer": "agent-impl"}, lambda d, base: [
                "action: resume", "agent: implementer", "agent_id: agent-impl", f"message: {fix_file(d, 1)}{PRACTICES}",
            ]),
            ("fix", 1, {"round": 2, "implementer": "agent-impl"}, lambda d, base: [
                "action: dispatch", "agent: implementer", "model: opus",
                f"prompt: Fix the findings of {fix_file(d, 2)} for the task in {self.brief(d, 1)}. "
                f"The base is {base}; the first report is {d.workspace / 'task-1-report.json'}.{PRACTICES}",
            ]),
            ("re-review", 1, {"round": 1, "fix_base": "BASE"}, lambda d, base: [
                "action: dispatch", "agent: re-reviewer", "model: sonnet",
                f"prompt: Re-review fix round 1 of task 1 with the fix-round file {fix_file(d, 1)} "
                f"and the review package {package(d, 1, 1)}.",
            ]),
            ("decision", 1, {}, lambda d, base: [
                "action: settle", "item 1 (stage): question: Keep X? (a.txt:1): yes | no",
                'note: Settle each item, write one outcome per item, as "Decisions the stage settles" in '
                "~/.claude/workflow/execution.md says, and run the command.",
                f"outcomes: {d.workspace / 'task-1-outcomes-1.json'}",
                f"command: {CMD} settle --plan {PLAN_REL} --outcomes {d.workspace / 'task-1-outcomes-1.json'}",
            ]),
            ("blocked", 1, {"cause": "implementer status blocked", "return_phase": "implement"}, lambda d, base: [
                "action: ask", "cause: implementer status blocked",
                f"command: {CMD} answer --plan {PLAN_REL} --resume",
                f"command: {CMD} answer --plan {PLAN_REL} --dispatch <alias>",
                f"command: {CMD} answer --plan {PLAN_REL} --accept 1",
            ]),
            ("ruling", 1, {"round": 1}, lambda d, base: [
                "action: rule", f"file: {fix_file(d, 2)}",
                f'note: Rule each class as "Class stop" in ~/.claude/workflow/execution.md says, '
                f"then run {CMD} next --plan {PLAN_REL}.",
            ]),
            ("checks", 1, {}, lambda d, base: ["action: run", f"command: {CMD} checks --plan {PLAN_REL}"]),
            ("review", 3, {}, lambda d, base: [
                "action: dispatch", "agent: task-reviewer", "model: opus",
                f"prompt: Review task 3 with the brief {self.brief(d, 3)} and the review package "
                f"{package(d, 3, 0)}.{PRACTICES}{RISKY_TEXT}",
            ]),
        ]
        for phase, n, fields, expected in rows:
            with self.subTest(phase=phase, task=n, fields=fields):
                d = self.make()
                self.next_ok(d, *(("--from", str(n)) if n != 1 else ()))
                base = state(d)["tasks"][str(n)]["base"]
                self.commit(d, "a.txt" if n == 1 else "b.txt")
                (d.workspace / f"task-{n}-check-{fields.get('round', 0)}.txt").write_text(
                    "warning: w\nDecisions:\n- Keep X? [other] (a.txt:1): yes | no\n"
                )
                for r in (1, 2):
                    Path(fix_file(d, r)).write_text("# Class stop\n\n## C1. Class c\n")
                    accept_fixes(d, 1, r)
                (d.workspace / "task-1-fix-1-report.json").write_text('{"status": "done"}\n')
                update = {key: (base if value == "BASE" else value) for key, value in fields.items()}
                self.set_task(d, n, phase=phase, files=self.save_report(d, n), **update)
                cp = self.next_ok(d)
                self.assertEqual(lines(cp), [f"task {n} of 3: {phase}", *expected(d, base)])
                data = state(d)
                if phase in ("review", "re-review"):
                    text = Path(package(d, n, fields.get("round", 0))).read_text()
                    self.assertIn(f"# Review package: {base}..HEAD", text)
                    self.assertIn("\n## report.py check\n\nwarning: w\nDecisions:\n", text)
                if phase == "re-review":
                    self.assertIn('\n## Fix report\n\n{"status": "done"}\n', text)
                if phase == "fix" and fields["round"] == 1:
                    running = data["running"]
                    self.assertEqual((running["kind"], running["agent_id"], running["task"]), ("resume", "agent-impl", 1))
                    self.assertEqual(data["tasks"]["1"]["fix_base"], git(d, "rev-parse", "HEAD"))
                    self.assertIn("Task 1: fix round 1/2", self.ledger(d))
                elif phase in ("implement", "review", "fix", "re-review"):
                    self.assertIsNone(data["running"])
                    self.assertEqual(data["issued"]["lines"], lines(cp))

    def test_package_names_the_threat_model(self):
        rows = [
            ("absent", None, None, "This project has no project-profile.yaml. "),
            ("broken", "zones: [\n", None, "There is no threat model: project-profile.yaml: cannot read: "),
            ("missing package", None, "raise ImportError\n",
             "There is no threat model: threat_model.py failed: profile check needs the Python package jsonschema; "),
        ]
        for phase, rnd in (("review", 0), ("re-review", 1)):
            for name, profile, library, start in rows:
                with self.subTest(phase=phase, profile=name):
                    d = self.make()
                    self.next_ok(d)
                    base = state(d)["tasks"]["1"]["base"]
                    self.commit(d, "a.txt")
                    if profile:
                        (d.repo / "project-profile.yaml").write_text(profile)
                    if library:
                        (d.home / "jsonschema.py").write_text(library)
                        d.env["PYTHONPATH"] = str(d.home)
                    self.set_task(d, 1, phase=phase, round=rnd, fix_base=base)
                    self.assertEqual(lines(self.next_ok(d))[1], "action: dispatch")
                    model = d.workspace / "threat-model.md"
                    self.assertTrue(model.read_text().startswith(start), model.read_text())
                    package = (d.workspace / f"task-1-package-{rnd}.diff").read_text()
                    self.assertTrue(package.endswith(f"\n## Threat model\n\n{model}\n"), package)
                    self.assertEqual(state(d)["tasks"]["1"]["package_head"], git(d, "rev-parse", "HEAD"))

    def test_decision_with_a_lost_report_refuses(self):
        rows = [
            ("deleted", None, "missing"),
            ("cut", "{", "not valid JSON: Expecting property name enclosed in double quotes: line 1 column 2 (char 1)"),
            ("no object", "[]", "not a JSON object"),
        ]
        for name, text, cause in rows:
            with self.subTest(name):
                d = self.make()
                self.next_ok(d)
                self.set_task(d, 1, phase="decision", files=self.save_report(d, 1))
                saved = d.workspace / "task-1-report.json"
                if text is None:
                    saved.unlink()
                else:
                    saved.write_text(text)
                before = (d.folder / "driver.json").read_bytes()
                cp = run_driver(d, "next", "--plan", PLAN_REL)
                self.assertEqual((cp.returncode, cp.stdout, cp.stderr), (4, "", f"stage.py: {saved}: {cause}\n"))
                self.assertEqual((d.folder / "driver.json").read_bytes(), before)

    def test_unknown_phase_refuses(self):
        for phase in ("re_review", "complete "):
            with self.subTest(phase=phase):
                d = self.make()
                self.next_ok(d)
                self.set_task(d, 1, phase=phase)
                before = (d.folder / "driver.json").read_bytes()
                ledger = self.ledger(d)
                cp = run_driver(d, "next", "--plan", PLAN_REL)
                self.assertEqual((cp.returncode, cp.stderr), (4, f"stage.py: unknown phase {phase!r} in driver.json\n"))
                self.assertEqual((d.folder / "driver.json").read_bytes(), before)
                self.assertEqual(self.ledger(d), ledger)

    def test_orchestrator_task_prints_self(self):
        d = self.make()
        d.workspace.mkdir(parents=True)
        (d.workspace / "progress.md").write_text("Task 1: complete\n")
        cp = self.next_ok(d, "--from", "2")
        self.assertEqual(lines(cp), [
            "task 2 of 3: implement", "action: self", f"brief: {self.brief(d, 2)}",
            f"command: {CMD} checks --plan {PLAN_REL}",
        ])
        self.assertEqual(values(cp, "agent"), [])

    def test_running_mark_prints_wait(self):
        d = self.make()
        self.next_ok(d)
        self.assertIsNone(task_driver.claim(d.folder, "implementer", "sonnet", issued_prompt(d)))
        cp = self.next_ok(d)
        self.assertEqual(lines(cp)[:3], ["task 1 of 3: implement", "action: wait", "agent: implementer"])
        self.assertEqual(values(cp, "minutes"), ["0"])
        self.assertEqual(values(cp, "note"), [
            f"Run {CMD} accept --plan {PLAN_REL} --agent <agent id> after the hand-back, "
            f"or {CMD} reset --plan {PLAN_REL} when the agent is gone."
        ])
        self.assertEqual(values(cp, "prompt"), [])

    def test_reset_returns_dispatch(self):
        d = self.make()
        self.next_ok(d)
        base = state(d)["tasks"]["1"]["base"]
        self.assertIsNone(task_driver.claim(d.folder, "implementer", "sonnet", issued_prompt(d)))
        cp = run_driver(d, "reset", "--plan", PLAN_REL)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertIsNone(state(d)["running"])
        cp = self.next_ok(d)
        self.assertEqual(lines(cp)[1:4], ["action: dispatch", "agent: implementer", "model: sonnet"])
        self.assertEqual(values(cp, "prompt"), [
            f"Implement the task in {self.brief(d, 1)}.{PRACTICES} Start with git status and the commits in {base}..HEAD."
        ])

        d = self.make()
        self.next_ok(d)
        base = state(d)["tasks"]["1"]["base"]
        fix_file = d.workspace / "task-1-fix-round-1.md"
        fix_file.write_text("## F1. x\n")
        accept_fixes(d, 1, 1)
        self.set_task(d, 1, phase="fix", round=1, implementer="agent-impl")
        self.assertEqual(values(self.next_ok(d), "action"), ["resume"])
        self.assertEqual(run_driver(d, "reset", "--plan", PLAN_REL).returncode, 0)
        cp = self.next_ok(d)
        self.assertEqual(lines(cp)[:4], ["task 1 of 3: fix", "action: dispatch", "agent: implementer", "model: sonnet"])
        self.assertEqual(values(cp, "prompt"), [
            f"Implement the task in {self.brief(d, 1)}.{PRACTICES} Start with git status and the commits in {base}..HEAD. "
            f"The open fix-round file is {fix_file}."
        ])
        self.assertEqual(self.ledger(d).count("Task 1: fix round 1/2"), 1)

    def test_practices_sentence_variants(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        (root / "bin").mkdir()
        (root / "bin" / "run").write_text("#!/usr/bin/env bash\n")
        (root / "bin" / "py").write_text("#!/usr/bin/env python3\n")
        rows = [
            (["- Modify: `a.py`"], ["python"]),
            (["- Create: `web/app.tsx`", "- Test: `web/app.test.mjs`"], ["typescript"]),
            (["- Modify: `src/lib.rs:10-20`"], ["rust"]),
            (["- Modify: `x.bash`", "- Modify: `bin/run`"], ["shell"]),
            (["- Create: `bin/new`"], []),
            (["- Modify: `bin/py`"], []),
            (["- Delete: `old.py`"], []),
            (["- Modify: `t.sh`", "- Modify: `a.rs`", "- Modify: `b.py`", "- Modify: `c.py`"],
             ["python", "rust", "shell"]),
        ]
        for items, languages in rows:
            with self.subTest(items=items):
                block = "### Task 1: T\n\n**Files:**\n" + "\n".join(items) + "\n"
                paths = ["common.md"] + [f"{name}.md" for name in languages]
                listed = ", ".join(f"~/.claude/practices/{path}" for path in paths)
                self.assertEqual(task_driver.practices_sentence(block, root), f" Practices: read {listed} before you start.")

    def test_ledger_needs_from(self):
        d = self.make()
        d.workspace.mkdir(parents=True)
        (d.workspace / "progress.md").write_text("Task 3: start\nTask 4: complete\n")
        cp = run_driver(d, "next", "--plan", PLAN_REL)
        self.assertEqual(cp.returncode, 4)
        self.assertEqual(
            cp.stderr,
            "stage.py: the ledger already holds task lines (highest: task 4); run task next with --from <N>\n",
        )
        self.assertFalse((d.folder / "driver.json").exists())
        cp = self.next_ok(d, "--from", "3")
        self.assertEqual(lines(cp)[0], "task 3 of 3: implement")
        self.assertEqual(values(cp, "model"), ["haiku"])
        cp = run_driver(d, "next", "--plan", PLAN_REL, "--from", "3")
        self.assertEqual(cp.returncode, 64, cp.stderr)
        cp = run_driver(d, "next", "--plan", PLAN_REL, "--from", "9")
        self.assertEqual((cp.returncode, cp.stderr), (64, "stage.py: task 9 is not in the plan\n"))

    def test_plan_edit_outside_task_keeps_agent(self):
        d = self.make()
        self.next_ok(d)
        self.assertIsNone(task_driver.claim(d.folder, "implementer", "sonnet", issued_prompt(d)))
        plan = self.plan(d)
        plan.write_text(plan.read_text().replace(
            "- [ ] **Step 1: Read the logs**\n", "- [ ] **Step 1: Read the logs**\nA new line.\n"
        ))
        cp = self.next_ok(d)
        self.assertEqual(values(cp, "action"), ["wait"])
        self.assertEqual(values(cp, "agent"), ["implementer"])
        self.assertEqual(state(d)["plan_sha256"], hashlib.sha256(plan.read_bytes()).hexdigest())
        self.assertEqual(state(d)["running"]["agent"], "implementer")

    def test_changed_task_text_prints_wait(self):
        d = self.make()
        self.next_ok(d)
        old_sha = state(d)["plan_sha256"]
        self.assertIsNone(task_driver.claim(d.folder, "implementer", "sonnet", issued_prompt(d)))
        plan = self.plan(d)
        plan.write_text(plan.read_text().replace("**Step 1: Write a**", "**Step 1: Write the file a**"))
        cp = self.next_ok(d)
        self.assertEqual(lines(cp), [
            "task 1 of 3: implement", "action: wait",
            f"note: The text of task 1 changed in the plan. Run {CMD} reset --plan {PLAN_REL}.",
        ])
        self.assertEqual(state(d)["plan_sha256"], old_sha)
        self.assertEqual(run_driver(d, "reset", "--plan", PLAN_REL).returncode, 0)
        self.assertEqual(Path(self.brief(d, 1)).read_text(), task_driver.task_block(plan.read_text(), 1))
        self.assertEqual(state(d)["plan_sha256"], hashlib.sha256(plan.read_bytes()).hexdigest())
        cp = self.next_ok(d)
        self.assertEqual(lines(cp)[1:4], ["action: dispatch", "agent: implementer", "model: sonnet"])

    def test_plan_path_forms(self):
        d = self.make()
        first = self.next_ok(d)
        from_docs = run_driver(d, "next", "--plan", "superpowers/plans/2026-11-11-d.md", cwd=d.repo / "docs")
        absolute = run_driver(d, "next", "--plan", str(self.plan(d)), cwd=d.repo / "docs")
        for cp in (from_docs, absolute):
            self.assertEqual((cp.returncode, cp.stdout), (0, first.stdout), cp.stderr)
        stages = d.repo / ".superpowers" / "stages"
        self.assertEqual(sorted(p.parent.name for p in stages.glob("*/driver.json")), [d.folder.name])
        self.assertEqual(self.ledger(d).count("Task 1: start"), 1)

    def test_empty_range_blocks(self):
        d = self.make()
        self.next_ok(d)
        base = state(d)["tasks"]["1"]["base"]
        self.set_task(d, 1, phase="review")
        cp = self.next_ok(d)
        self.assertEqual(lines(cp)[:3], [
            "task 1 of 3: blocked", "action: ask", f"cause: empty commit range: {base}..HEAD",
        ])
        task = state(d)["tasks"]["1"]
        self.assertEqual((task["phase"], task["return_phase"]), ("blocked", "implement"))
        self.assertIsNone(state(d)["issued"])

    def test_complete_moves_on_and_done(self):
        d = self.make()
        self.next_ok(d, "--from", "3")
        focus = d.repo / ".claude" / "focus" / f"{SID}.json"
        self.assertTrue(focus.is_file())
        self.set_task(d, 3, phase="complete")
        cp = self.next_ok(d)
        self.assertEqual(lines(cp), ["task 3 of 3: complete", "action: done"])
        self.assertEqual(self.ledger(d)[-1], "Task 3: complete")
        self.assertFalse(focus.exists())
        self.assertEqual(lines(self.next_ok(d)), ["task 3 of 3: complete", "action: done"])
        self.assertEqual(self.ledger(d).count("Task 3: complete"), 1)

        self.write_decisions(d)
        self.assertEqual(lines(self.next_ok(d)), ["task 3 of 3: complete", "action: done"])

        d = self.make()
        self.next_ok(d)
        self.set_task(d, 1, phase="complete")
        cp = self.next_ok(d)
        self.assertEqual(lines(cp)[:2], ["task 2 of 3: implement", "action: self"])
        self.assertEqual(self.ledger(d)[-2:], ["Task 1: complete", "Task 2: start"])
        self.assertEqual(state(d)["task"], 2)

    def test_stopped_task(self):
        dangerous = json.dumps({"result": "path", "level": "critical"})
        failed = {"checks_failed": {"where": "w", "cause": "c"}}
        stopped = {"phase": "blocked", "return_phase": "fix", "cause": "c", "round": 1}
        rows = [
            ("a task in work", {}, "", None),
            ("a task that waits for outcomes", {"phase": "decision", "return_phase": "implement"}, "", None),
            ("a blocked task", stopped, "", Stopped(1, "task-1-stopped", None, False)),
            ("failed checks", {"phase": "checks", **failed}, "", Stopped(1, "task-1-stopped", None, False)),
            ("failed checks with a refused protected file",
             {"phase": "checks", **failed, "settled": [refused("CLAUDE.md")]}, "",
             Stopped(1, "task-1-stopped", None, False)),
            ("a protected file", {**stopped, "settled": [refused("CLAUDE.md")]}, "",
             Stopped(1, "file:CLAUDE.md", "CLAUDE.md", False)),
            ("a file that is not protected",
             {**stopped, "settled": [refused("src/x.py")], "offered_file": "src/x.py"}, "",
             Stopped(1, "task-1-stopped", "src/x.py", False)),
            ("a dangerous defect", stopped, f"## F1. T\n\n- Class: a\n- Assessment: {dangerous}\n",
             Stopped(1, "task-1-stopped", None, True)),
        ]
        for name, fields, fix_text, expected in rows:
            with self.subTest(name):
                d = self.make()
                self.next_ok(d)
                self.set_task(d, 1, **fields)
                (d.workspace / "task-1-fix-round-1.md").write_text(fix_text)
                self.assertEqual(task_driver.stopped_task(d.folder, d.repo), expected)

    def test_stopped_task_without_a_task(self):
        d = self.make()
        self.assertIsNone(task_driver.stopped_task(d.folder, d.repo))
        self.next_ok(d)
        data = state(d)
        data["task"] = 2
        (d.folder / "driver.json").write_text(json.dumps(data))
        self.assertIsNone(task_driver.stopped_task(d.folder, d.repo))

    def test_refusals(self):
        d = self.make()
        (d.folder / "execution.json").write_text(json.dumps({"status": "done", "session_id": SID}))
        cp = run_driver(d, "next", "--plan", PLAN_REL)
        self.assertEqual((cp.returncode, cp.stderr), (4, "stage.py: the execution stage is not running\n"))

        d = self.make()
        plan = self.plan(d)
        plan.write_text(plan.read_text().replace("**Model:** sonnet", "**Model:** gpt"))
        cp = run_driver(d, "next", "--plan", PLAN_REL)
        self.assertEqual((cp.returncode, cp.stderr), (4, (
            'stage.py: 2026-11-11-d.md: task 1: the Model: line starts with "gpt"; '
            "allowed: haiku, opus, sonnet, orchestrator\n"
        )))
        self.assertFalse((d.folder / "driver.json").exists())

        d = self.make()
        models = d.home / ".claude" / "workflow" / "models.json"
        models.write_text("")
        cp = run_driver(d, "next", "--plan", PLAN_REL)
        self.assertEqual((cp.returncode, cp.stderr), (4, f"stage.py: {models}: the file is empty\n"))
        self.assertFalse((d.folder / "driver.json").exists())

        d = self.make()
        plan = self.plan(d)
        plan.write_text(plan.read_text() + "x" * 1_000_001)
        cp = run_driver(d, "next", "--plan", PLAN_REL)
        self.assertEqual((cp.returncode, cp.stderr), (4, "stage.py: 2026-11-11-d.md: the file is larger than 1 MB\n"))

        d = self.make()
        cp = run_driver(d, "next", "--plan", "docs/none.md")
        self.assertEqual(cp.returncode, 64, cp.stderr)


class ChangedPlanTest(DriverTest):
    """The driver goes on from its place after an update of the plan."""

    HEAD = PLAN_TEXT.split("### Task 1:")[0]
    DONE_SCRIPT = '#!/usr/bin/env bash\ntouch "{}"\n'

    def task(self, number: int, text: str = "Do it.") -> str:
        return f"### Task {number}: T{number}\n\n**Model:** sonnet\n\n{text}\n"

    def write_plan(self, d: DriverRepo, *numbers: int, **texts: str) -> None:
        """Write a plan of the numbered tasks; t3 is another text for task 3."""
        tasks = [self.task(number, texts.get(f"t{number}", "Do it.")) for number in numbers]
        self.plan(d).write_text(self.HEAD + "\n---\n\n".join(tasks))

    def at(self, current: int, phase: str | None) -> DriverRepo:
        """Return a repository with a plan of 5 tasks: those below current are complete, current is in the phase."""
        d = self.make()
        self.write_plan(d, 1, 2, 3, 4, 5)
        self.next_ok(d, "--from", str(current))
        data = state(d)
        task = data["tasks"].pop(str(current))
        data["tasks"] = {str(number): {**task, "phase": "complete"} for number in range(1, current)}
        if phase:
            data["tasks"][str(current)] = {**task, "phase": phase, "round": 1, "implementer": "agent-impl"}
            (d.workspace / f"task-{current}-fix-round-1.md").write_text("# Fix round\n")
        data["issued"] = None
        (d.folder / "driver.json").write_text(json.dumps(data))
        return d

    def test_the_next_action(self):
        rows = [
            ("a changed task that did not start", 3, None, (1, 2, 3, 4, 5), {"t3": "Other."}, 3, "implement"),
            ("a new task in place of the next ones", 3, None, (1, 2, 4), {}, 4, "implement"),
            ("a later task changed", 3, "fix", (1, 2, 3, 4, 5), {"t4": "Other."}, 3, "fix"),
            ("a new task after the last one in work", 5, "fix", (1, 2, 3, 4, 5, 6), {}, 5, "fix"),
            ("the later tasks removed", 3, "fix", (1, 2, 3), {}, 3, "fix"),
            ("a new task after the end", 5, "complete", (1, 2, 3, 4, 5, 6), {}, 6, "implement"),
        ]
        for name, current, phase, numbers, texts, number, shown in rows:
            with self.subTest(name):
                d = self.at(current, phase)
                self.write_plan(d, *numbers, **texts)
                cp = self.next_ok(d)
                self.assertEqual(lines(cp)[0], f"task {number} of {len(numbers)}: {shown}")
                self.assertEqual(values(cp, "action"), ["resume" if shown == "fix" else "dispatch"])
                self.assertEqual(state(d)["task"], number)
                self.assertEqual(state(d)["plan_sha256"], hashlib.sha256(self.plan(d).read_bytes()).hexdigest())
                if shown == "implement":
                    self.assertEqual(Path(self.brief(d, number)).read_text(),
                                     task_driver.task_block(self.plan(d).read_text(), number))

    def test_a_changed_text_of_the_task_in_work_waits_for_a_reset(self):
        d = self.at(3, "fix")
        self.write_plan(d, 1, 2, 3, 4, 5, t3="Do it. And more.")
        self.assertEqual(lines(self.next_ok(d)), [
            "task 3 of 5: fix", "action: wait",
            f"note: The text of task 3 changed in the plan. Run {CMD} reset --plan {PLAN_REL}.",
        ])

    def test_no_new_task_after_the_end(self):
        d = self.at(5, "complete")
        ledger = d.workspace / "progress.md"
        ledger.write_text("Task 5: complete\nA line of a later stage\n")
        self.write_plan(d, 1, 2, 3, 4, 5)
        self.plan(d).write_text(self.plan(d).read_text().replace("**Spec:**", "A new line.\n\n**Spec:**"))
        for _ in range(2):
            self.assertEqual(lines(self.next_ok(d)), ["task 5 of 5: complete", "action: done"])
            self.assertEqual(self.ledger(d), ["Task 5: complete", "A line of a later stage"])

    def test_the_checks_of_the_first_command_after_the_update(self):
        for name, current, phase, numbers, pushes, after in (
            ("a new last task", 5, "complete", (1, 2, 3, 4, 5, 6), True, "Task 6: complete"),
            ("a task in work that is now the last one", 3, "checks", (1, 2, 3), True, "Task 3: complete"),
            ("a task in work with later tasks", 3, "checks", (1, 2, 3, 4), False, "Task 4: start"),
        ):
            with self.subTest(name):
                d = self.at(current, phase)
                self.write_plan(d, *numbers)
                pushed = d.repo.parent / "pushed"
                (d.home / ".claude" / "tools" / "task-done.sh").write_text(self.DONE_SCRIPT.format(pushed))
                if phase == "complete":
                    self.next_ok(d)
                    self.set_task(d, 6, phase="checks")
                done = run_driver(d, "checks", "--plan", PLAN_REL)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual(pushed.exists(), pushes)
                self.assertEqual(self.ledger(d)[-1], after)
                if not pushes:
                    self.assertEqual(self.ledger(d)[-2], "Task 3: complete")


class ClaimTest(DriverTest):
    def write(self, folder: Path, issued: dict | None, running: dict | None) -> bytes:
        data = {"plan_sha256": "x", "task": 1, "accepted": [], "issued": issued, "running": running, "tasks": {}}
        (folder / "driver.json").write_text(json.dumps(data))
        return (folder / "driver.json").read_bytes()

    def folder(self) -> Path:
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        return tmp

    def test_claim(self):
        dispatch = {"kind": "dispatch", "agent": "implementer", "model": "sonnet", "agent_id": None, "lines": []}
        resume = {"kind": "resume", "agent": "implementer", "model": None, "agent_id": "a1", "lines": []}
        mark = {"task": 1, "agent": "implementer", "model": "sonnet", "kind": "dispatch", "agent_id": None,
                "time": "2026-11-11T10:00:00.000000Z"}
        differs = "the dispatch ({}, {}) differs from the issued action (implementer, sonnet). Run stage.py task next again."
        rows = [
            ("no issued action", None, None, "implementer", "sonnet", NO_DISPATCH),
            ("issued resume", resume, None, "implementer", "sonnet", NO_DISPATCH),
            ("running mark", dispatch, mark, "implementer", "sonnet", ALREADY_RUNS),
            ("other agent", dispatch, None, "task-reviewer", "opus", differs.format("task-reviewer", "opus")),
            ("other model", dispatch, None, "implementer", "opus", differs.format("implementer", "opus")),
        ]
        for name, issued, running, agent, model, reason in rows:
            with self.subTest(name):
                folder = self.folder()
                before = self.write(folder, issued, running)
                self.assertEqual(task_driver.claim(folder, agent, model, ""), reason)
                self.assertEqual((folder / "driver.json").read_bytes(), before)
        folder = self.folder()
        self.write(folder, dispatch, None)
        self.assertIsNone(task_driver.claim(folder, "implementer", "sonnet", ""))
        running = json.loads((folder / "driver.json").read_text())["running"]
        self.assertEqual(
            {key: running[key] for key in ("task", "agent", "model", "kind", "agent_id")},
            {"task": 1, "agent": "implementer", "model": "sonnet", "kind": "dispatch", "agent_id": None},
        )
        self.assertRegex(running["time"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}Z$")

    def test_two_claims_at_once(self):
        folder = self.folder()
        dispatch = {"kind": "dispatch", "agent": "implementer", "model": "sonnet", "agent_id": None, "lines": []}
        self.write(folder, dispatch, None)
        barrier, queue = multiprocessing.Barrier(2), multiprocessing.Queue()
        workers = [multiprocessing.Process(target=claim_worker, args=(str(folder), barrier, queue)) for _ in range(2)]
        for worker in workers:
            worker.start()
        results = [queue.get(timeout=30) for _ in workers]
        for worker in workers:
            worker.join(timeout=30)
        self.assertEqual(sorted(results, key=lambda r: r or ""), [None, ALREADY_RUNS])

    def test_state_changed_during_command_refuses(self):
        folder = self.folder()
        dispatch = {"kind": "dispatch", "agent": "implementer", "model": "sonnet", "agent_id": None, "lines": []}
        read_before = json.loads(self.write(folder, dispatch, None))
        self.assertIsNone(task_driver.claim(folder, "implementer", "sonnet", ""))
        claimed = (folder / "driver.json").read_bytes()
        ctx = task_driver.Context(folder, folder, folder / "p.md", "p.md", folder, SID, folder, ["Task 1: start"])
        with self.assertRaises(task_driver.Refusal):
            task_driver.finish(ctx, read_before, {**read_before, "issued": None})
        self.assertEqual((folder / "driver.json").read_bytes(), claimed)
        self.assertFalse((folder / "progress.md").exists())

    def test_driver_folder(self):
        d = self.make()
        self.next_ok(d)
        self.assertEqual(task_driver.driver_folder(str(d.repo / "docs"), SID), d.folder)
        self.assertIsNone(task_driver.driver_folder(str(d.repo / "docs"), "other-session"))
        self.assertIsNone(task_driver.driver_folder("", SID))
        self.assertIsNone(task_driver.driver_folder(str(d.repo), ""))
        (d.folder / "execution.json").write_text(json.dumps({"status": "done", "session_id": SID}))
        self.assertIsNone(task_driver.driver_folder(str(d.repo), SID))
        (d.folder / "execution.json").write_text(json.dumps({"status": "running", "session_id": SID}))
        (d.folder / "driver.json").unlink()
        self.assertIsNone(task_driver.driver_folder(str(d.repo), SID))


class TaskTextTest(unittest.TestCase):
    def test_the_lines_between_two_tasks_belong_to_neither(self):
        text = "### Task 1: One\n\nBefore.\n\n---\n\nThe last sentence."
        for end in ("", "\n", "\n\n \n", "\n\n---\n\n", "\n---"):
            with self.subTest(end):
                self.assertEqual(task_driver.task_text(text + end), text)
        self.assertEqual(task_driver.task_text(""), "")


if __name__ == "__main__":
    unittest.main()
