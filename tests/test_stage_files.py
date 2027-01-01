from __future__ import annotations

import fcntl
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from tests.helpers import GIT_ENV, TOOLS, temp_home
from tests.stage_helpers import PLAN_REL, SPEC_REL, load_stage_module, run_stage, stage_env, stage_repo

stage = load_stage_module()

CYCLE = "2026-10-19-x"


def tmp_dir(case: unittest.TestCase) -> Path:
    path = Path(tempfile.mkdtemp()).resolve()
    case.addCleanup(shutil.rmtree, path, ignore_errors=True)
    return path


def put(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data))


def zulu(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def local(moment: datetime) -> str:
    return moment.astimezone().strftime("%Y-%m-%d %H:%M")


def dead_pid() -> int:
    proc = subprocess.Popen(["true"])
    proc.wait()
    return proc.pid


sys.path.insert(0, str(TOOLS))
from _findings_log import (  # noqa: E402
    OWNER_DECIDED, STAGE_DECIDED, log_path, question_entry, settled_entry,
)


class RepoCase(unittest.TestCase):
    def setUp(self):
        repo = tmp_dir(self) / "repo"
        repo.mkdir()
        self.repo = stage_repo(repo)
        self.home = temp_home()
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        self.folder = self.repo / ".superpowers" / "stages" / CYCLE


class UsageErrors(RepoCase):
    def test_the_grant_flag_has_no_short_form(self):
        """The hook that asks the owner about the grant knows only the full flag."""
        for verb in ("start", "resume"):
            with self.subTest(verb):
                cp = run_stage([verb, "plan", "--spec", SPEC_REL, "--grant"], self.repo, self.home)
                self.assertEqual(cp.returncode, 64, cp.stderr)
                self.assertIn("unrecognized arguments", cp.stderr)
                self.assertFalse((self.folder / "plan.json").exists())


class CycleFolder(RepoCase):
    def test_cycle_folder(self):
        expected = self.repo / ".superpowers" / "stages" / CYCLE
        by_spec = stage.find_cycle("plan", SPEC_REL, None, self.repo)
        by_plan = stage.find_cycle("execution", None, PLAN_REL, self.repo)
        self.assertEqual(by_spec.folder, expected)
        self.assertEqual(by_plan.folder, expected)
        self.assertEqual(by_plan.spec, self.repo / SPEC_REL)

        sub = self.repo / "docs"
        self.assertEqual(stage.find_cycle("plan", "superpowers/specs/2026-10-19-x-design.md", None, sub).root, self.repo)

        worktree = tmp_dir(self) / "wt"
        subprocess.run(
            ["git", "worktree", "add", "-q", str(worktree), "-b", "wt"],
            cwd=self.repo, env={**os.environ, **GIT_ENV}, check=True, capture_output=True,
        )
        inside = stage.find_cycle("execution", None, PLAN_REL, worktree)
        self.assertEqual(inside.root, self.repo)
        self.assertEqual(inside.folder, expected)


class OutputChecks(RepoCase):
    def test_result_checks(self):
        plan_ok = {"stage": "plan", "status": "done", "summary": "ok", "artifacts": [PLAN_REL], "needs": {"config": False}}
        exec_ok = {"stage": "execution", "status": "done", "summary": "ok", "artifacts": []}
        plan_cycle = stage.find_cycle("plan", SPEC_REL, None, self.repo)
        exec_cycle = stage.find_cycle("execution", None, PLAN_REL, self.repo)
        self.assertIsNone(stage.check_result(plan_ok, "plan", plan_cycle))
        self.assertIsNone(stage.check_result(exec_ok, "execution", exec_cycle))
        with open(self.repo / PLAN_REL, "a") as plan:
            plan.write("\n### Task 1: One\n")
        put(self.folder / "driver.json", {"task": 1, "tasks": {"1": {"phase": "checks"}}})
        self.assertIn("task 1 of the plan is not finished", stage.check_result(exec_ok, "execution", exec_cycle) or "")
        self.assertIsNone(stage.check_result({**exec_ok, "status": "blocked"}, "execution", exec_cycle))
        del plan_ok["needs"]
        self.assertTrue(stage.check_result(plan_ok, "plan", plan_cycle))

    def test_a_final_review_needs_its_texts_for_people(self):
        cycle = stage.find_cycle("final-review", None, PLAN_REL, self.repo)
        rel = f".superpowers/stages/{CYCLE}"
        both = [f"{rel}/final-review-message.md", f"{rel}/pull-request.md"]
        text = "Closes #1\n\n**Before:** a\n\n**After:** b\n\n**Risk:** low\n"
        message = "**Было:** а\n\n**Стало:** б\n\n**Риск:** низкий\n\n## Решено без вас\n"
        rows = [
            ("complete", both, message, text, None),
            ("text not named", both[:1], message, text, f"artifacts must name {both[1]}"),
            ("text missing", both, message, None, f"{both[1]} is missing"),
            ("message missing", both, None, text, f"{both[0]} is missing"),
            ("no risk", both, message, text.replace("**Risk:**", "Risk:"), "no line that starts with **Risk:**"),
            ("table first", both, f"Time: 2 h\n\n{message}", text, "must start with 3 paragraphs"),
            ("reason only on GitHub", both, message, f"{text}\n**Why this way:** c\n", "must start with 4 paragraphs"),
        ]
        for label, artifacts, message_text, pull_request, defect in rows:
            with self.subTest(label):
                for name, content in (("final-review-message.md", message_text), ("pull-request.md", pull_request)):
                    (self.folder / name).unlink(missing_ok=True)
                    if content is not None:
                        put(self.folder / name, content)
                result = {"stage": "final-review", "status": "done", "summary": "ok", "artifacts": artifacts}
                found = stage.check_result(result, "final-review", cycle)
                if defect is None:
                    self.assertIsNone(found)
                else:
                    self.assertIn(defect, found or "")


class Show(RepoCase):
    def show(self, *args):
        cp = run_stage(["show", *args], self.repo, self.home)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        return cp.stdout

    def show_plan(self):
        return self.show("plan", "--spec", SPEC_REL)

    def show_exec(self):
        return self.show("execution", "--plan", PLAN_REL)

    def test_show_states(self):
        self.assertIn("state: not started", self.show_plan())

        put(self.folder / "plan.json", {"status": "done"})
        put(self.folder / "plan-result.json", {"stage": "plan", "status": "done", "summary": "Plan written", "artifacts": []})
        out = self.show_plan()
        self.assertIn("state: done", out)
        self.assertIn("Plan written", out)

        asked = [{"matter": "date-format", "reason": "why one."}, {"matter": "F2", "reason": "why two."}]
        put(self.folder / "plan.json", {"status": "questions", "asked": asked})
        self.assertIn(f"questions: {self.folder / 'plan-questions.json'}\ndate-format: why one.\nF2: why two.\n",
                      self.show_plan())
        put(self.folder / "plan.json", {"status": "done", "asked": asked})
        self.assertNotIn("why two.", self.show_plan())

        put(self.folder / "final-review.json", {"status": "done"})
        out = self.show("final-review", "--plan", PLAN_REL)
        self.assertIn(f"message: {self.folder / 'final-review-message.md'}", out)

        put(self.folder / "execution.json", {"status": "failed", "reason": "document changed"})
        put(self.folder / "execution.log", "".join(f"line {n}\n" for n in range(30)))
        out = self.show_exec()
        self.assertIn("reason: document changed", out)
        self.assertIn("line 29\n", out)

    def test_running_state(self):
        started = datetime.now(timezone.utc) - timedelta(minutes=125)
        wait_until = datetime.now(timezone.utc) + timedelta(minutes=30)
        put(self.folder / "execution.json", {
            "status": "running", "runner_pid": os.getpid(), "claude_pid": dead_pid(),
            "started": zulu(started), "wait_until": zulu(wait_until),
        })
        old = self.repo / ".superpowers" / "sdd" / CYCLE / "progress.md"
        put(old, "Task 3: complete\n")
        os.utime(old, (1, 1))
        worktree = tmp_dir(self) / "wt"
        subprocess.run(
            ["git", "worktree", "add", "-q", str(worktree), "-b", "wt"],
            cwd=self.repo, env={**os.environ, **GIT_ENV}, check=True, capture_output=True,
        )
        put(worktree / ".superpowers" / "sdd" / CYCLE / "progress.md", "Task 1: complete\nTask 4: complete\n\n")
        out = self.show_exec()
        self.assertIn("state: running\n", out)
        self.assertIn(f"started: {local(started)} (125 min ago)", out)
        self.assertIn("ledger: Task 4: complete", out)
        self.assertIn(f"waiting for the usage limit until: {local(wait_until)}", out)

    def test_interrupted(self):
        put(self.folder / "plan.json", {"status": "running", "runner_pid": dead_pid(), "claude_pid": dead_pid()})
        self.assertIn("state: running (interrupted)", self.show_plan())

    def stopped_line(self, out: str) -> str:
        lines = out.splitlines()
        self.assertEqual(lines[1].split(":")[0], "state")
        self.assertTrue(lines[2].startswith("stopped: "), out)
        return lines[2][len("stopped: "):]

    def five_task_plan(self):
        put(self.repo / PLAN_REL, f"# Plan\n\n**Spec:** `{SPEC_REL}`\n\n"
            + "".join(f"### Task {n}: t\n\n" for n in range(1, 6)))

    def driver(self, task: int, complete: tuple[int, ...]):
        tasks = {str(n): {"phase": "complete" if n in complete else "implement"} for n in range(1, task + 1)}
        put(self.folder / "driver.json", {"task": task, "tasks": tasks})

    def test_stopped_execution_names_task_cause_and_command(self):
        go_on = f"To go on, run: python3 ~/.claude/tools/stage.py start execution --plan {PLAN_REL}"
        self.five_task_plan()
        self.driver(3, (1, 2))
        rows = [
            ({"status": "failed", "reason": "The API is not available. exit 1"}, None,
             f"The execution stage stopped at task 3 of 5. Cause: The API is not available. "
             f"Finished before it: tasks 1, 2. {go_on}"),
            ({"status": "blocked"}, "No network. Try later.",
             f"The execution stage stopped at task 3 of 5. Cause: No network. Finished before it: tasks 1, 2. {go_on}"),
            ({"status": "failed", "reason": "boom", "grant_config": True}, None,
             f"The execution stage stopped at task 3 of 5. Cause: boom. Finished before it: tasks 1, 2. "
             f"{go_on} --grant-config"),
        ]
        for state, summary, expected in rows:
            with self.subTest(state=state):
                put(self.folder / "execution.json", state)
                result = self.folder / "execution-result.json"
                result.unlink(missing_ok=True)
                if summary:
                    put(result, {"stage": "execution", "status": "blocked", "summary": summary, "artifacts": []})
                self.assertEqual(self.stopped_line(self.show_exec()), expected)

    def test_step_of_a_running_stage(self):
        running = {"status": "running", "runner_pid": os.getpid()}
        put(self.folder / "plan.json", {**running, "step": "review"})
        self.assertIn("step: review\n", self.show_plan())
        self.five_task_plan()
        self.driver(2, (1,))
        put(self.folder / "execution.json", running)
        self.assertIn("step: task 2 of 5\n", self.show_exec())

    def put_log(self, *rows: tuple[str, str, str]):
        """Write one entry per row (kind, source, choice); kind is question, file or owner."""
        entries = []
        for number, (kind, source, choice) in enumerate(rows, 1):
            status = OWNER_DECIDED if kind == "owner" else STAGE_DECIDED
            if source.startswith("Task "):
                record = {"kind": "file" if kind == "file" else "question", "path": "a.py", "question": "Q?",
                          "reason": "r", "choice": choice, "why": "w", "cost": "c", "owner_answer": None,
                          "status": status}
                entries.append(settled_entry(number, int(source.removeprefix("Task ")), record))
            else:
                values = [("Question", "Q?"), ("Choice", choice), ("Source", source), ("Status", status)]
                entries.append(question_entry(number, values, "Question of the stage: Q?"))
        put(log_path(self.repo, PLAN_REL), "# Findings log: x\n\n" + "\n".join(entries))

    def decided_lines(self, name: str) -> list[str]:
        put(self.folder / f"{name}.json", {"status": "done"})
        put(self.folder / f"{name}-result.json",
            {"stage": name, "status": "done", "summary": "ok", "artifacts": []})
        option = ("--spec", SPEC_REL) if name == "plan" else ("--plan", PLAN_REL)
        return [line for line in self.show(name, *option).splitlines() if line.startswith("The stage decided")]

    def decided(self, count: int, choices: str) -> list[str]:
        return [f"The stage decided {count} questions without you: {choices}. "
                "The final report lists them with numbers."]

    def test_done_stage_names_the_questions_that_it_decided(self):
        self.put_log(("question", "plan stage", "A"), ("question", "plan stage", "B"),
                     ("question", "execution stage", "C"), ("question", "Task 1", "D"),
                     ("question", "Task 2", "E"), ("file", "Task 2", "F"), ("owner", "plan stage", "G"),
                     ("question", "final review stage", "H"))
        self.assertEqual(self.decided_lines("plan"), self.decided(2, "A; B"))
        self.assertEqual(self.decided_lines("execution"), self.decided(3, "C; D; E"))
        self.assertEqual(self.decided_lines("final-review"), self.decided(1, "H"))

    def test_show_lists_cycles(self):
        put(self.folder / "plan.json", {"status": "done"})
        put(self.folder / "execution.json", {"status": "questions"})
        (self.repo / ".superpowers" / "stages" / "2026-10-20-y").mkdir(parents=True)
        lines = self.show().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0], "2026-10-19-x: plan done, execution questions, final-review not started")
        self.assertEqual(lines[1], "2026-10-20-y: plan not started, execution not started, final-review not started")


class StateWrites(RepoCase):
    def test_concurrent_step_and_state_writes_keep_all_fields(self):
        cycle = stage.find_cycle("plan", SPEC_REL, None, self.repo)
        plan_json = self.folder / "plan.json"
        put(plan_json, {"status": "running"})
        before = plan_json.read_bytes()
        lock = os.open(self.folder / "state.lock", os.O_CREAT | os.O_RDWR, 0o600)
        self.addCleanup(os.close, lock)
        fcntl.flock(lock, fcntl.LOCK_EX)
        step = subprocess.Popen(
            [sys.executable, str(TOOLS / "stage.py"), "step", "fix", "--plan", PLAN_REL],
            cwd=self.repo, env=stage_env(self.home), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        self.addCleanup(step.kill)
        writer = threading.Thread(
            target=stage.write_state, args=(cycle, "plan", {"status": "running", "calls": 5})
        )
        writer.start()
        time.sleep(0.3)
        self.assertIsNone(step.poll())
        self.assertTrue(writer.is_alive())
        self.assertEqual(plan_json.read_bytes(), before)
        fcntl.flock(lock, fcntl.LOCK_UN)
        writer.join(10)
        self.assertFalse(writer.is_alive())
        out, err = step.communicate(timeout=30)
        self.assertEqual((step.returncode, out, err), (0, "", ""))
        self.assertEqual(json.loads(plan_json.read_text()), {"status": "running", "calls": 5, "step": "fix"})


if __name__ == "__main__":
    unittest.main()
