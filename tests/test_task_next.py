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
    PLAN_REL, PLAN_TEXT, SID, DriverRepo, accept_fixes, driver_repo_for, git, lines, run_driver, state, values,
)
from tests.helpers import HOOKS, TOOLS

sys.path.insert(0, str(HOOKS))
sys.path.insert(0, str(TOOLS))
import task_driver  # noqa: E402
from _stage_questions import Stopped  # noqa: E402

CMD = "python3 ~/.claude/tools/stage.py task"
PRACTICES = " Practices: read ~/.claude/practices/common.md before you start."
SYMPTOM = "Today the owner runs X by hand. After this change one command runs X."
ALREADY_RUNS = (
    "the implementer of task 1 already runs. Accept its report with stage.py task accept, "
    "or clear the mark with stage.py task reset."
)
PROMPT = "Do the task."


def claim_worker(folder: str, barrier, queue) -> None:
    barrier.wait()
    queue.put(task_driver.claim(Path(folder), "implementer", "sonnet", PROMPT))


class DriverTest(unittest.TestCase):
    def make(self) -> DriverRepo:
        return driver_repo_for(self)

    def next_ok(self, d: DriverRepo, *args: str, cwd: Path | None = None):
        cp = run_driver(d, "next", "--plan", PLAN_REL, *args, cwd=cwd)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        return cp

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

    def test_each_phase_prints_its_action(self):
        def fix_file(d, r):
            return str(d.workspace / f"task-1-fix-round-{r}.md")

        def package(d, n, r):
            return str(d.workspace / f"task-{n}-package-{r}.diff")

        rows = [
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
            ("blocked", 1, {"cause": "implementer status blocked", "return_phase": "implement"}, lambda d, base: [
                "action: ask", "cause: implementer status blocked",
                f"command: {CMD} answer --plan {PLAN_REL} --resume",
                f"command: {CMD} answer --plan {PLAN_REL} --dispatch <alias>",
                f"command: {CMD} answer --plan {PLAN_REL} --accept 1",
            ]),
            ("review", 3, {}, lambda d, base: [
                "action: dispatch", "agent: task-reviewer", "model: opus",
                f"prompt: Review task 3 with the brief {self.brief(d, 3)} and the review package "
                f"{package(d, 3, 0)}.{PRACTICES}{task_driver.RISKY_NOTE}",
            ]),
        ]
        for phase, n, fields, expected in rows:
            with self.subTest(phase=phase, task=n, fields=fields):
                d = self.make()
                self.next_ok(d, *(("--from", str(n)) if n != 1 else ()))
                base = state(d)["tasks"][str(n)]["base"]
                self.commit(d, "a.txt" if n == 1 else "b.txt")
                (d.workspace / f"task-{n}-check-{fields.get('round', 0)}.txt").write_text("warning: w\n")
                for r in (1, 2):
                    Path(fix_file(d, r)).write_text("# Class stop\n\n## C1. Class c\n")
                    accept_fixes(d, 1, r)
                (d.workspace / "task-1-fix-1-report.json").write_text('{"status": "done"}\n')
                update = {key: (base if value == "BASE" else value) for key, value in fields.items()}
                self.set_task(d, n, phase=phase, **update)
                cp = self.next_ok(d)
                self.assertEqual(lines(cp), [f"task {n} of 3: {phase}", *expected(d, base)])
                data = state(d)
                if phase in ("review", "re-review"):
                    text = Path(package(d, n, fields.get("round", 0))).read_text()
                    self.assertIn(f"# Review package: {base}..HEAD", text)
                    self.assertIn("\n## report.py check\n\nwarning: w\n", text)
                    self.assertTrue(text.endswith(f"\n## Threat model\n\n{d.workspace / 'threat-model.md'}\n"), text)
                if phase == "re-review":
                    self.assertIn('\n## Fix report\n\n{"status": "done"}\n', text)
                if phase == "fix" and fields["round"] == 1:
                    running = data["running"]
                    self.assertEqual((running["kind"], running["agent_id"], running["task"]), ("resume", "agent-impl", 1))
                    self.assertEqual(data["tasks"]["1"]["fix_base"], git(d, "rev-parse", "HEAD"))
                    self.assertIn("Task 1: fix round 1/2", self.ledger(d))
                elif phase != "blocked":
                    self.assertIsNone(data["running"])
                    self.assertEqual(data["issued"]["lines"], lines(cp))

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

    def test_plan_edit_outside_task_keeps_agent(self):
        d = self.make()
        self.next_ok(d)
        self.assertIsNone(task_driver.claim(d.folder, "implementer", "sonnet", issued_prompt(d)))
        plan = self.plan(d)
        plan.write_text(plan.read_text().replace(
            "- [ ] **Step 1: Read the logs**\n", "- [ ] **Step 1: Read the logs**\nA new line.\n"
        ))
        cp = self.next_ok(d)
        self.assertEqual(lines(cp)[:3], ["task 1 of 3: implement", "action: wait", "agent: implementer"])
        self.assertEqual(values(cp, "note"), [
            f"Run {CMD} accept --plan {PLAN_REL} --agent <agent id> after the hand-back, "
            f"or {CMD} reset --plan {PLAN_REL} when the agent is gone."
        ])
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

        d = self.make()
        self.next_ok(d)
        self.set_task(d, 1, phase="complete")
        cp = self.next_ok(d)
        self.assertEqual(lines(cp), [
            "task 2 of 3: implement", "action: self", f"brief: {self.brief(d, 2)}",
            f"command: {CMD} checks --plan {PLAN_REL}",
        ])
        self.assertEqual(self.ledger(d)[-2:], ["Task 1: complete", "Task 2: start"])
        self.assertEqual(state(d)["task"], 2)

    def test_stopped_task(self):
        dangerous = json.dumps({"result": "path", "level": "critical"})
        stopped = {"phase": "blocked", "return_phase": "fix", "cause": "c", "round": 1}
        rows = [
            ("a task in work", {}, "", None),
            ("failed checks", {"phase": "checks", "checks_failed": {"where": "w", "cause": "c"}}, "",
             Stopped(1, "task-1-stopped", None, False)),
            ("a dangerous defect", stopped, f"## F1. T\n\n- Class: a\n- Assessment: {dangerous}\n",
             Stopped(1, "task-1-stopped", None, True)),
        ]
        for name, fields, fix_text, expected in rows:
            with self.subTest(name):
                d = self.make()
                self.assertIsNone(task_driver.stopped_task(d.folder, d.repo))
                self.next_ok(d)
                self.set_task(d, 1, **fields)
                (d.workspace / "task-1-fix-round-1.md").write_text(fix_text)
                self.assertEqual(task_driver.stopped_task(d.folder, d.repo), expected)


class ChangedPlanTest(DriverTest):
    """The driver goes on from its place after an update of the plan."""

    HEAD = PLAN_TEXT.split("### Task 1:")[0]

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
            ("a new task in place of the next ones", 3, None, (1, 2, 4), {}, 4, "implement"),
            ("a later task changed", 3, "fix", (1, 2, 3, 4, 5), {"t4": "Other."}, 3, "fix"),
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


class ClaimTest(DriverTest):
    def write(self, folder: Path, running: dict | None = None) -> bytes:
        """Write a driver state with an issued dispatch of the implementer on sonnet and return its bytes."""
        issued = {"kind": "dispatch", "agent": "implementer", "model": "sonnet", "agent_id": None, "prompt": PROMPT,
                  "lines": []}
        data = {"plan_sha256": "x", "task": 1, "accepted": [], "issued": issued, "running": running, "tasks": {}}
        (folder / "driver.json").write_text(json.dumps(data))
        return (folder / "driver.json").read_bytes()

    def folder(self) -> Path:
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        return tmp

    def test_a_second_agent_and_another_model_are_refused(self):
        mark = {"task": 1, "agent": "implementer", "model": "sonnet", "kind": "dispatch", "agent_id": None,
                "time": "2026-11-11T10:00:00.000000Z"}
        rows = [
            ("running mark", mark, "sonnet", ALREADY_RUNS),
            ("other model", None, "opus", "the dispatch (implementer, opus) differs from the issued action "
                                          "(implementer, sonnet). Run stage.py task next again."),
        ]
        for name, running, model, reason in rows:
            with self.subTest(name):
                folder = self.folder()
                before = self.write(folder, running)
                self.assertEqual(task_driver.claim(folder, "implementer", model, PROMPT), reason)
                self.assertEqual((folder / "driver.json").read_bytes(), before)

    def test_two_claims_at_once(self):
        folder = self.folder()
        self.write(folder)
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
        read_before = json.loads(self.write(folder))
        self.assertIsNone(task_driver.claim(folder, "implementer", "sonnet", PROMPT))
        claimed = (folder / "driver.json").read_bytes()
        ctx = task_driver.Context(folder, folder, folder / "p.md", "p.md", folder, SID, folder, ["Task 1: start"])
        with self.assertRaises(task_driver.Refusal):
            task_driver.finish(ctx, read_before, {**read_before, "issued": None})
        self.assertEqual((folder / "driver.json").read_bytes(), claimed)
        self.assertFalse((folder / "progress.md").exists())


if __name__ == "__main__":
    unittest.main()
