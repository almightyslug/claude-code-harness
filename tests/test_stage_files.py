from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from tests.helpers import GIT_ENV, temp_home
from tests.stage_helpers import CONTRACT_REL, PLAN_REL, SPEC_FILES, SPEC_REL, load_stage_module, run_stage, stage_repo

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


class RepoCase(unittest.TestCase):
    def setUp(self):
        repo = tmp_dir(self) / "repo"
        repo.mkdir()
        self.repo = stage_repo(repo)
        self.home = temp_home()
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        self.folder = self.repo / ".superpowers" / "stages" / CYCLE


class UsageErrors(RepoCase):
    def test_usage_errors(self):
        put(self.repo / "nospec.md", "# Plan without a spec line\n")
        rows = [
            (["start", "review", "--spec", SPEC_REL], "review"),
            (["start", "plan", "--spec", ""], "--spec"),
            (["start", "plan", "--spec", "missing.md"], "does not exist"),
            (["start", "execution", "--spec", SPEC_REL], "takes --plan"),
            (["start", "plan", "--plan", PLAN_REL], "takes --spec"),
            (["start", "plan", "--spec", SPEC_REL, "--plan", PLAN_REL], "exclude each other"),
            (["start", "execution", "--plan", "nospec.md"], "no **Spec:** line"),
            (["start", "plan", "--spec", SPEC_REL, "--grant"], "unrecognized arguments"),
            (["start", "plan", "--spec", SPEC_REL, "--grant-c"], "unrecognized arguments"),
            (["resume", "plan", "--spec", SPEC_REL, "--grant"], "unrecognized arguments"),
            (["resume", "plan", "--spec", SPEC_REL, "--grant-c"], "unrecognized arguments"),
            (["show", "plan"], "takes --spec"),
            (["show", "--spec", SPEC_REL], "stage"),
        ]
        for args, problem in rows:
            with self.subTest(args=args):
                cp = run_stage(args, self.repo, self.home)
                self.assertEqual(cp.returncode, 64, cp.stderr)
                self.assertIn(problem, cp.stderr)
                for name in ("plan", "execution", "final-review"):
                    self.assertFalse((self.folder / f"{name}.json").exists())

    def test_usage_error_outside_git(self):
        outside = tmp_dir(self)
        put(outside / "x-design.md", "# Spec\n")
        cp = run_stage(["start", "plan", "--spec", "x-design.md"], outside, self.home)
        self.assertEqual(cp.returncode, 64, cp.stderr)
        self.assertIn("not inside a git repository", cp.stderr)

    def test_spec_name_without_design_suffix(self):
        put(self.repo / "notes.md", "# Spec\n")
        cp = run_stage(["start", "plan", "--spec", "notes.md"], self.repo, self.home)
        self.assertEqual(cp.returncode, 64, cp.stderr)
        self.assertIn("-design.md", cp.stderr)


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

    def test_docs_of_each_stage(self):
        plan_stage = stage.find_cycle("plan", SPEC_REL, None, self.repo)
        self.assertEqual(plan_stage.docs, [self.repo / SPEC_REL, self.repo / CONTRACT_REL])
        (self.repo / CONTRACT_REL).unlink()
        self.assertEqual(stage.find_cycle("plan", SPEC_REL, None, self.repo).docs, [self.repo / SPEC_REL])
        execution = stage.find_cycle("execution", None, PLAN_REL, self.repo)
        self.assertEqual(execution.docs, [self.repo / PLAN_REL, self.repo / SPEC_REL])


class OutputChecks(RepoCase):
    def cycle(self):
        return stage.find_cycle("plan", SPEC_REL, None, self.repo)

    def test_result_checks(self):
        message = f".superpowers/stages/{CYCLE}/final-review-message.md"
        plan_ok = {"stage": "plan", "status": "done", "summary": "ok", "artifacts": [PLAN_REL], "needs": {"config": False}}
        exec_ok = {"stage": "execution", "status": "done", "summary": "ok", "artifacts": []}
        final_ok = {"stage": "final-review", "status": "done", "summary": "ok", "artifacts": [message]}
        plan_cycle = self.cycle()
        exec_cycle = stage.find_cycle("execution", None, PLAN_REL, self.repo)
        self.assertIsNone(stage.check_result(plan_ok, "plan", plan_cycle))
        self.assertIsNone(stage.check_result(exec_ok, "execution", exec_cycle))
        put(self.folder / "final-review-message.md", "message")
        self.assertIsNone(stage.check_result(final_ok, "final-review", exec_cycle))

        (self.folder / "final-review-message.md").unlink()
        defects = [
            ("long summary", {**plan_ok, "summary": "x" * 2001}, "plan"),
            ("empty summary", {**plan_ok, "summary": ""}, "plan"),
            ("running", {**plan_ok, "status": "running"}, "plan"),
            ("other stage", {**plan_ok, "stage": "execution"}, "plan"),
            ("absolute artifact", {**plan_ok, "artifacts": ["/etc/x"]}, "plan"),
            ("parent artifact", {**plan_ok, "artifacts": ["../x"]}, "plan"),
            ("no needs", {k: v for k, v in plan_ok.items() if k != "needs"}, "plan"),
            ("config yes", {**plan_ok, "needs": {"config": "yes"}}, "plan"),
            ("needs in execution", {**exec_ok, "needs": {"config": False}}, "execution"),
            ("message not named", {**final_ok, "artifacts": []}, "final-review"),
            ("message file missing", final_ok, "final-review"),
            ("unknown key", {**plan_ok, "extra": 1}, "plan"),
            ("list", [plan_ok], "plan"),
        ]
        for label, data, stage_name in defects:
            with self.subTest(label):
                cycle = plan_cycle if stage_name == "plan" else exec_cycle
                defect = stage.check_result(data, stage_name, cycle)
                self.assertTrue(defect)

    def test_question_checks(self):
        def option(n):
            return {"label": f"o{n}", "description": f"d{n}"}

        def question(n, options=2, **extra):
            return {"id": f"q{n}", "question": "Why?", "options": [option(i) for i in range(options)], "recommended": 0, **extra}

        ok = {"stage": "plan", "questions": [question(1)]}
        self.assertIsNone(stage.check_questions(ok, "plan"))
        self.assertIsNone(stage.check_questions({"stage": "plan", "questions": [question(n, 4) for n in range(1, 5)]}, "plan"))
        defects = [
            ("no questions", {"stage": "plan", "questions": []}),
            ("five questions", {"stage": "plan", "questions": [question(n) for n in range(1, 6)]}),
            ("one option", {"stage": "plan", "questions": [question(1, 1)]}),
            ("five options", {"stage": "plan", "questions": [question(1, 5)]}),
            ("recommended out of range", {"stage": "plan", "questions": [question(1, recommended=2)]}),
            ("recommended true", {"stage": "plan", "questions": [question(1, recommended=True)]}),
            ("recommended string", {"stage": "plan", "questions": [question(1, recommended="0")]}),
            ("same id", {"stage": "plan", "questions": [question(1), question(1)]}),
            ("empty label", {"stage": "plan", "questions": [{**question(1), "options": [{"label": "", "description": "d"}, option(1)]}]}),
            ("no description", {"stage": "plan", "questions": [{**question(1), "options": [{"label": "a"}, option(1)]}]}),
            ("other stage", {"stage": "execution", "questions": [question(1)]}),
        ]
        for label, data in defects:
            with self.subTest(label):
                self.assertTrue(stage.check_questions(data, "plan"))

    def test_answer_checks(self):
        questions = {
            "stage": "plan",
            "questions": [
                {"id": "q1", "question": "A?", "options": [{"label": "a", "description": "d"}] * 3, "recommended": 0},
                {"id": "q2", "question": "B?", "options": [{"label": "a", "description": "d"}] * 2, "recommended": 0},
            ],
        }
        ok = {"answers": {"q1": {"option": 2}, "q2": {"text": "x"}}}
        both = {"answers": {"q1": {"option": 0, "text": "x"}, "q2": {"text": "x"}}}
        for data in (ok, both):
            with self.subTest(data):
                self.assertIsNone(stage.check_answers(data, questions))
        defects = [
            ("option 3", {"answers": {"q1": {"option": 3}, "q2": {"text": "x"}}}),
            ("option -1", {"answers": {"q1": {"option": -1}, "q2": {"text": "x"}}}),
            ("option true", {"answers": {"q1": {"option": True}, "q2": {"text": "x"}}}),
            ("extra q3", {"answers": {**ok["answers"], "q3": {"text": "x"}}}),
            ("q2 missing", {"answers": {"q1": {"option": 0}}}),
            ("empty text", {"answers": {"q1": {"option": 0}, "q2": {"text": ""}}}),
            ("no answers key", {"q1": {"option": 0}}),
        ]
        for label, data in defects:
            with self.subTest(label):
                self.assertTrue(stage.check_answers(data, questions))

    def test_load_json(self):
        path = self.folder / "a.json"
        self.assertEqual(stage.load_json(path), (None, "missing"))
        put(path, "{bad")
        data, defect = stage.load_json(path)
        self.assertIsNone(data)
        self.assertTrue(defect.startswith("not valid JSON: "))
        put(path, {"a": 1})
        self.assertEqual(stage.load_json(path), ({"a": 1}, None))

    def test_state_round_trip(self):
        cycle = self.cycle()
        self.assertIsNone(stage.read_state(cycle, "plan"))
        stage.write_state(cycle, "plan", {"status": "running", "calls": 1})
        self.assertEqual(stage.read_state(cycle, "plan"), {"status": "running", "calls": 1})
        names = [p.name for p in self.folder.iterdir() if p.name not in SPEC_FILES and not p.name.endswith(".lock")]
        self.assertEqual(names, ["plan.json"])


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

        put(self.folder / "plan.json", {"status": "questions"})
        self.assertIn(f"questions: {self.folder / 'plan-questions.json'}", self.show_plan())

        put(self.folder / "final-review.json", {"status": "done"})
        out = self.show("final-review", "--plan", PLAN_REL)
        self.assertIn(f"message: {self.folder / 'final-review-message.md'}", out)

        put(self.folder / "execution.json", {"status": "failed", "reason": "document changed"})
        log = "\n".join(f"line {n} " + "y" * 400 for n in range(30))
        put(self.folder / "execution.log", log + "\n")
        out = self.show_exec()
        self.assertIn("reason: document changed", out)
        self.assertIn("line 29 ", out)
        self.assertIn("line 10 ", out)
        self.assertNotIn("line 9 ", out)
        self.assertTrue(all(len(line) <= 300 for line in out.splitlines() if line.startswith("line ")))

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

    def test_plan_stage_prints_no_ledger(self):
        put(self.repo / ".superpowers" / "sdd" / CYCLE / "progress.md", "Task 3: complete\n")
        put(self.folder / "plan.json", {"status": "running", "runner_pid": os.getpid()})
        self.assertNotIn("ledger:", self.show_plan())

    def test_interrupted(self):
        put(self.folder / "plan.json", {"status": "running", "runner_pid": dead_pid(), "claude_pid": dead_pid()})
        self.assertIn("state: running (interrupted)", self.show_plan())

    def test_show_output_has_at_most_40_lines(self):
        summary = "\n".join(f"s{n}" for n in range(60))
        put(self.folder / "plan.json", {"status": "done"})
        put(self.folder / "plan-result.json", {"stage": "plan", "status": "done", "summary": summary, "artifacts": []})
        self.assertEqual(len(self.show_plan().splitlines()), 40)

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
            ({"status": "failed", "reason": "The API\nis not available\n"}, None,
             f"The execution stage stopped at task 3 of 5. Cause: The API is not available. "
             f"Finished before it: tasks 1, 2. {go_on}"),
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

    def test_stopped_execution_at_the_first_task_finished_none(self):
        self.five_task_plan()
        self.driver(1, ())
        put(self.folder / "execution.json", {"status": "failed", "reason": "boom"})
        self.assertIn("stopped at task 1 of 5. Cause: boom. Finished before it: none. To go on",
                      self.stopped_line(self.show_exec()))

    def test_stopped_execution_without_a_readable_driver_state(self):
        put(self.folder / "execution.json", {"status": "failed", "reason": "boom"})
        expected = ("The execution stage stopped. Cause: boom. "
                    f"To go on, run: python3 ~/.claude/tools/stage.py start execution --plan {PLAN_REL}")
        self.assertEqual(self.stopped_line(self.show_exec()), expected)
        put(self.folder / "driver.json", "{")
        self.assertEqual(self.stopped_line(self.show_exec()), expected)

    def test_stopped_plan_names_the_spec_command(self):
        put(self.folder / "plan.json", {"status": "failed", "reason": "boom"})
        self.assertEqual(
            self.stopped_line(self.show_plan()),
            "The plan stage stopped. Cause: boom. "
            f"To go on, run: python3 ~/.claude/tools/stage.py start plan --spec {SPEC_REL}")

    def test_no_stopped_line_for_other_states(self):
        for status in ("done", "questions", "running"):
            with self.subTest(status=status):
                put(self.folder / "execution.json", {"status": status, "runner_pid": os.getpid()})
                self.assertNotIn("stopped:", self.show_exec())
        put(self.folder / "final-review.json", {"status": "done"})
        self.assertIn("message:", self.show("final-review", "--plan", PLAN_REL))

    def test_show_lists_cycles(self):
        put(self.folder / "plan.json", {"status": "done"})
        put(self.folder / "execution.json", {"status": "questions"})
        (self.repo / ".superpowers" / "stages" / "2026-10-20-y").mkdir(parents=True)
        lines = self.show().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0], "2026-10-19-x: plan done, execution questions, final-review not started")
        self.assertEqual(lines[1], "2026-10-20-y: plan not started, execution not started, final-review not started")


if __name__ == "__main__":
    unittest.main()
