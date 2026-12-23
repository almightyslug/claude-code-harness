from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

from tests.helpers import GIT_ENV, TOOLS, temp_home
from tests.stage_helpers import (
    CONTRACT_REL,
    PLAN_REL,
    SPEC_FILES,
    SPEC_REL,
    approve_spec,
    build_spec_cycle,
    clear_stage_files,
    fake_claude,
    run_stage,
    stage_env,
    stage_repo,
)

CYCLE = "2026-10-19-x"
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
STAGE_DIR = f".superpowers/stages/{CYCLE}"
STAGES = ("plan", "execution", "final-review")
ERROR_RESULT = {"type": "result", "is_error": True, "result": "boom"}


def tmp_dir(case: unittest.TestCase) -> Path:
    path = Path(tempfile.mkdtemp()).resolve()
    case.addCleanup(shutil.rmtree, path, ignore_errors=True)
    return path


def result_file(stage: str, **changes) -> dict:
    data = {"stage": stage, "status": "done", "summary": "All finished.", "artifacts": []}
    if stage == "plan":
        data["needs"] = {"config": False}
    data.update(changes)
    return data


def questions_file(stage: str) -> dict:
    option = {"label": "A", "description": "do a"}
    question = {"id": "date-format", "question": "Which one?", "why": "short", "cost": "one more change",
                "options": [option, {**option, "label": "B"}], "recommended": 0}
    return {"stage": stage, "questions": [question]}


def earlier_answer(**fields) -> dict:
    """Return the record of an answer of the stage from call 1 about the matter of questions_file."""
    return {"matter": "date-format", "task": None, "question": "Which one?", "option": 0, "label": "A", "text": None,
            "by": "stage", "call": 1, **fields}


def writes(stage: str, kind: str, data: object) -> dict:
    return {f"{STAGE_DIR}/{stage}-{kind}.json": data}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def pid_gone(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


def wait_until(check, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.05)
    return check()


def kill_group(pid: int) -> None:
    for kill in (lambda: os.killpg(pid, signal.SIGKILL), lambda: os.kill(pid, signal.SIGKILL)):
        try:
            kill()
        except (ProcessLookupError, PermissionError):
            pass


class StartCase(unittest.TestCase):
    def setUp(self):
        self.repo = stage_repo(tmp_dir(self))
        self.home = temp_home()
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        self.work = tmp_dir(self)
        self.folder = self.repo / STAGE_DIR
        self.env: dict = {}

    def install(self, *steps: dict) -> None:
        self.env = fake_claude(self.work, list(steps))

    def start(self, stage: str, *extra: str) -> subprocess.CompletedProcess:
        option, value = ("--spec", SPEC_REL) if stage == "plan" else ("--plan", PLAN_REL)
        return run_stage(["start", stage, option, value, *extra], self.repo, self.home, self.env)

    def calls(self) -> list[dict]:
        path = self.work / "calls.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def state(self, stage: str) -> dict:
        return json.loads((self.folder / f"{stage}.json").read_text())

    def put_state(self, stage: str, **fields) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        state = {"session_id": "old-session", "status": "done", "docs": [], "calls": 1}
        state.update(fields)
        (self.folder / f"{stage}.json").write_text(json.dumps(state))

    def snapshot(self) -> dict:
        if not self.folder.exists():
            return {}
        return {p.name: p.read_bytes() for p in self.folder.iterdir() if p.suffix != ".lock" and p.name not in SPEC_FILES}


class TestApproval(StartCase):
    """Every start and resume needs the approval of the present contract and spec."""

    def run_verb(self, verb: str, stage: str) -> subprocess.CompletedProcess:
        option, value = ("--spec", SPEC_REL) if stage == "plan" else ("--plan", PLAN_REL)
        return run_stage([verb, stage, option, value], self.repo, self.home, self.env)

    def refusal(self, document: str) -> str:
        return (f"stage.py: the owner has not approved the present version of {document}; "
                f"run stage.py spec next --spec {SPEC_REL}\n")

    def put_previous(self, stage: str) -> None:
        for previous in STAGES[:STAGES.index(stage)]:
            self.put_state(previous, status="done")

    def test_no_stage_goes_on_without_the_approval_of_the_present_spec(self):
        self.install({})
        for stage in STAGES:
            for closed in (7, 8):
                for verb, status in (("start", None), ("start", "running"), ("resume", "questions")):
                    with self.subTest(stage=stage, closed=closed, verb=verb, status=status):
                        clear_stage_files(self.folder)
                        build_spec_cycle(self.repo, closed)
                        if closed == 8:
                            spec = self.repo / SPEC_REL
                            spec.write_bytes(spec.read_bytes() + b"x")
                        self.put_previous(stage)
                        if status:
                            self.put_state(stage, status=status)
                            questions = json.dumps(questions_file(stage))
                            (self.folder / f"{stage}-questions.json").write_text(questions)
                            answers = json.dumps({"answers": {"date-format": {"option": 0}}})
                            (self.folder / f"{stage}-answers.json").write_text(answers)
                        before = self.snapshot()
                        refused = self.run_verb(verb, stage)
                        self.assertEqual((refused.returncode, refused.stdout, refused.stderr),
                                         (4, "", self.refusal(SPEC_REL)))
                        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.calls(), [])

    def test_execution_needs_only_the_two_approvals(self):
        message = f"{STAGE_DIR}/final-review-message.md"
        (self.repo / SPEC_REL).write_text("# Spec with a format defect\n")
        approve_spec(self.repo)
        self.install({})
        refused = self.start("plan")
        self.assertEqual(refused.returncode, 4)
        self.assertIn("step 4 (spec format) is open", refused.stderr)
        self.put_state("plan", status="done")
        self.install({"write": writes("execution", "result", result_file("execution"))})
        self.assertEqual(self.start("execution").returncode, 0)
        review = result_file("final-review", artifacts=[message])
        self.install({"write": {**writes("final-review", "result", review), message: "Done.\n"}})
        (self.work / "calls.jsonl").unlink()
        self.assertEqual(self.start("final-review").returncode, 0)

        contract = self.repo / CONTRACT_REL
        contract.write_text(contract.read_text().replace("the tool prints X", "the tool prints Z"))
        (self.work / "calls.jsonl").unlink()
        for stage in STAGES:
            with self.subTest(stage=stage):
                refused = self.start(stage, "--restart")
                self.assertEqual((refused.returncode, refused.stderr), (4, self.refusal(CONTRACT_REL)))
        self.assertEqual(self.calls(), [])


class TestStart(StartCase):
    def test_first_start_done(self):
        self.install({"write": writes("plan", "result", result_file("plan"))})
        done = self.start("plan")
        self.assertEqual(done.returncode, 0, done.stderr)
        state = self.state("plan")
        self.assertEqual(state["status"], "done")
        self.assertRegex(state["session_id"], UUID)
        self.assertEqual(state["calls"], 1)
        self.assertTrue(state["ended"])
        self.assertEqual(
            state["docs"],
            [
                {"path": SPEC_REL, "sha256": sha256(self.repo / SPEC_REL)},
                {"path": CONTRACT_REL, "sha256": sha256(self.repo / CONTRACT_REL)},
            ],
        )
        (call,) = self.calls()
        self.assertEqual(
            call["argv"][:-1],
            ["-p", "--session-id", state["session_id"], "--permission-mode", "auto",
             "--model", "opus", "--output-format", "json"],
        )
        self.assertEqual(call["cwd"], str(self.repo))
        self.assertTrue(call["stdin_devnull"])
        self.assertIn("state: done", done.stdout)
        self.assertIn("All finished.", done.stdout)
        exclude = (self.repo / ".git" / "info" / "exclude").read_text().splitlines()
        self.assertIn(".superpowers/", exclude)

    def test_questions_and_blocked(self):
        self.put_state("plan", status="failed", answers=[earlier_answer()])
        self.install({"write": writes("plan", "questions", questions_file("plan"))})
        asked = self.start("plan")
        self.assertEqual(asked.returncode, 0, asked.stderr)
        self.assertEqual(self.state("plan")["status"], "questions")
        clear_stage_files(self.folder)
        self.install({"write": writes("plan", "result", result_file("plan", status="blocked"))})
        blocked = self.start("plan")
        self.assertEqual(blocked.returncode, 3, blocked.stderr)
        self.assertEqual(self.state("plan")["status"], "blocked")

    def test_defect_fails(self):
        both = {**writes("plan", "result", result_file("plan")), **writes("plan", "questions", questions_file("plan"))}
        rows = [
            ("no file", {}, "no result file and no questions file"),
            ("both files", both, "both"),
            ("not json", writes("plan", "result", "{oops"), "not valid JSON"),
            ("long summary", writes("plan", "result", result_file("plan", summary="x" * 2001)), "summary"),
        ]
        for name, step_writes, needle in rows:
            with self.subTest(name):
                clear_stage_files(self.folder)
                (self.work / "calls.jsonl").unlink(missing_ok=True)
                self.install({"write": step_writes})
                failed = self.start("plan")
                self.assertEqual(failed.returncode, 1, failed.stderr)
                state = self.state("plan")
                self.assertEqual(state["status"], "failed")
                self.assertIn(needle, state["reason"])

    def test_changed_document_fails(self):
        self.install({"append": [SPEC_REL], "write": writes("plan", "result", result_file("plan"))})
        failed = self.start("plan")
        self.assertEqual(failed.returncode, 1, failed.stderr)
        state = self.state("plan")
        self.assertEqual(state["status"], "failed")
        self.assertIn(SPEC_REL, state["reason"])

    def test_claude_failure_is_logged(self):
        self.install({"stdout": "", "stderr": "boom", "exit": 3})
        failed = self.start("plan")
        self.assertEqual(failed.returncode, 1)
        self.assertEqual(self.state("plan")["status"], "failed")
        log = (self.folder / "plan.log").read_text().splitlines()
        self.assertEqual(json.loads(log[-1]), {"exit": 3, "stderr": "boom"})
        clear_stage_files(self.folder)
        self.install({"stdout": ERROR_RESULT})
        self.assertEqual(self.start("plan").returncode, 1)
        log = (self.folder / "plan.log").read_text().splitlines()
        self.assertEqual(json.loads(log[-1]), ERROR_RESULT)

    def test_refusals(self):
        self.install({"write": writes("plan", "result", result_file("plan"))})
        rows = [
            ("plan", "plan", {"status": "done"}, "the plan stage is done: use --restart to run it again"),
            ("plan", "plan", {"status": "questions"}, "the plan stage waits for answers: use resume"),
            ("execution", None, {}, "the plan stage is not done"),
            ("execution", "plan", {"status": "questions"}, "the plan stage is not done"),
            ("final-review", "execution", {"status": "blocked"}, "the execution stage is not done"),
        ]
        for stage, state_of, fields, message in rows:
            with self.subTest(stage=stage, message=message):
                clear_stage_files(self.folder)
                if state_of is not None:
                    self.put_state(state_of, **fields)
                    (self.folder / f"{state_of}-result.json").write_text("{}")
                before = self.snapshot()
                refused = self.start(stage)
                self.assertEqual(refused.returncode, 4, refused.stderr)
                self.assertIn(message, refused.stderr)
                self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.calls(), [])

    def test_refused_while_the_lock_is_held(self):
        shown = {
            "plan": f"python3 ~/.claude/tools/stage.py show plan --spec {SPEC_REL}",
            "execution": f"python3 ~/.claude/tools/stage.py show execution --plan {PLAN_REL}",
        }
        self.install({})
        for stage, command in shown.items():
            for verb in ("start", "resume"):
                with self.subTest(stage=stage, verb=verb):
                    self.folder.mkdir(parents=True, exist_ok=True)
                    fd = os.open(self.folder / f"{stage}.lock", os.O_CREAT | os.O_RDWR)
                    self.addCleanup(os.close, fd)
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    before = self.snapshot()
                    option, value = ("--spec", SPEC_REL) if stage == "plan" else ("--plan", PLAN_REL)
                    refused = run_stage([verb, stage, option, value], self.repo, self.home, self.env)
                    self.assertEqual(refused.returncode, 4)
                    self.assertEqual(
                        refused.stderr,
                        f"stage.py: the {stage} stage already runs; nothing changed. "
                        f"To see its progress, run: {command}\n",
                    )
                    self.assertEqual(self.snapshot(), before)
                    fcntl.flock(fd, fcntl.LOCK_UN)
        self.assertEqual(self.calls(), [])

    def test_stage_order(self):
        self.put_state("plan", status="done")
        self.install({"write": writes("execution", "result", result_file("execution"))})
        executed = self.start("execution")
        self.assertEqual(executed.returncode, 0, executed.stderr)
        paths = [entry["path"] for entry in self.state("execution")["docs"]]
        self.assertEqual(paths, [PLAN_REL, SPEC_REL])
        self.assertNotIn("step", self.state("execution"))
        message = f"{STAGE_DIR}/final-review-message.md"
        review = result_file("final-review", artifacts=[message])
        self.install({"write": {**writes("final-review", "result", review), message: "Done.\n"}})
        reviewed = self.start("final-review")
        self.assertEqual(reviewed.returncode, 0, reviewed.stderr)
        self.assertEqual(self.state("final-review")["status"], "done")

    def final_review_writes(self) -> dict:
        message = f"{STAGE_DIR}/final-review-message.md"
        review = result_file("final-review", artifacts=[message])
        return {**writes("final-review", "result", review), message: "Done.\n"}

    def test_final_review_starts_at_its_first_step(self):
        self.put_state("plan", status="done")
        self.put_state("execution", status="done")
        self.install({"write": self.final_review_writes()})
        for small in (False, True):
            if small:
                for command in (["checkout", "-q", "-b", "feature"], ["add", "src"], ["commit", "-q", "-m", "work"]):
                    if command[0] == "add":
                        (self.repo / "src").mkdir()
                        (self.repo / "src" / "a.py").write_text("x\n")
                    subprocess.run(["git", *command], cwd=self.repo, env={**os.environ, **GIT_ENV}, check=True,
                                   capture_output=True)
            with self.subTest(small=small):
                clear_stage_files(self.folder)
                self.put_state("plan", status="done")
                self.put_state("execution", status="done")
                self.put_state("final-review", status="failed", step="final-report")
                done = self.start("final-review")
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual(self.state("final-review")["step"], "fixes" if small else "branch-review")

    def test_step_of_the_final_review_stays_after_the_writes_of_the_runner(self):
        self.put_state("plan", status="done")
        self.put_state("execution", status="done")
        release = self.work / "release"
        self.install({"wait_for": str(release), "write": self.final_review_writes()})
        runner = subprocess.Popen(
            [sys.executable, str(TOOLS / "stage.py"), "start", "final-review", "--plan", PLAN_REL],
            cwd=self.repo, env=stage_env(self.home, self.env),
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        self.addCleanup(runner.wait)
        self.addCleanup(runner.kill)
        deadline = time.monotonic() + 30
        while not self.calls():
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.05)
        self.assertEqual(run_stage(["step", "fixes", "--plan", PLAN_REL], self.repo, self.home).returncode, 0)
        release.touch()
        self.assertEqual(runner.wait(30), 0)
        state = self.state("final-review")
        self.assertEqual((state["status"], state["step"]), ("done", "fixes"))

    def test_rotation(self):
        self.put_state("plan", status="failed", calls=3)
        (self.folder / "plan-result.json").write_text('{"old": "result"}')
        (self.folder / "plan-questions.json").write_text('{"old": "questions"}')
        before = (self.folder / "plan-result.json").as_posix()
        self.install({"expect_files": [before], "write": writes("plan", "result", result_file("plan"))})
        done = self.start("plan")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual((self.folder / "plan-result.3.json").read_text(), '{"old": "result"}')
        self.assertEqual((self.folder / "plan-questions.3.json").read_text(), '{"old": "questions"}')
        self.assertEqual(self.calls()[0]["files"], {before: False})
        state = self.state("plan")
        self.assertEqual(state["calls"], 4)
        self.assertNotEqual(state["session_id"], "old-session")

    def test_prompts(self):
        self.put_state("plan", status="done")
        self.put_state("execution", status="done")
        self.install({})
        for stage in ("plan", "execution", "final-review"):
            self.put_state("plan", status="done")
            self.put_state("execution", status="done")
            self.start(stage, "--restart")
        first_calls = [call for call in self.calls() if "--session-id" in call["argv"]]
        plan, execution, review = (call["argv"][-1] for call in first_calls)
        common = [
            str(self.folder), "end your turn", "the owner's language", "self-contained",
            "This stage may edit agent configuration: no.",
        ]
        needles = {
            "plan": (plan, ["plan-result.json", "plan-questions.json", "~/.claude/workflow/plan.md",
                            "common.md", SPEC_REL, CONTRACT_REL, "docs/superpowers/plans/2026-10-19-x.md", "needs"]),
            "execution": (execution, ["execution-result.json", "execution-questions.json",
                                      "~/.claude/workflow/execution.md", "common.md", PLAN_REL, SPEC_REL,
                                      "end of cycle step 1",
                                      "stage.py task next --plan docs/superpowers/plans/2026-10-19-x.md",
                                      "stage.py task accept"]),
            "final-review": (review, ["final-review-result.json", "final-review-questions.json",
                                      "~/.claude/workflow/execution.md", "final-review-message.md",
                                      "at most 4 questions"]),
        }
        self.assertNotIn("every plan task with its reviews", execution)
        common += [
            '"id": "date-format", "question": "<text>", "why": "<text>", "cost": "<text>"',
            "stage.py decides who answers",
            "id is the matter of the question: F<n> for an entry of the findings log, file:<path> for a request to "
            "change a protected file, else a short name with words, such as date-format. A second question about the "
            "same matter has the same id.",
        ]
        for stage, (prompt, own) in needles.items():
            for needle in common + own:
                with self.subTest(stage=stage, needle=needle):
                    self.assertIn(needle, prompt)

    def test_claude_runs_in_its_own_session(self):
        self.install({"write": writes("plan", "result", result_file("plan"))})
        self.assertEqual(self.start("plan").returncode, 0)
        (call,) = self.calls()
        self.assertNotEqual(call["pgid"], call["parent_pgid"])

    def test_transcript_is_created_for_the_session(self):
        self.install({"write": writes("plan", "result", result_file("plan"))})
        self.assertEqual(self.start("plan").returncode, 0)
        session = self.state("plan")["session_id"]
        key = re.sub(r"[^A-Za-z0-9]", "-", str(self.repo))
        self.assertTrue((self.work / "config" / "projects" / key / f"{session}.jsonl").is_file())


class TestStageSession(StartCase):
    def test_stage_session_variable(self):
        for name, outer in (("parent lacks the variable", None), ("parent has the variable", "outer")):
            with self.subTest(name):
                self.repo = stage_repo(tmp_dir(self))
                self.folder = self.repo / STAGE_DIR
                self.work = tmp_dir(self)
                self.install(
                    {"write": writes("plan", "questions", questions_file("plan"))},
                    {"write": writes("plan", "result", result_file("plan"))},
                )
                if outer:
                    self.env["HARNESS_STAGE_SESSION"] = outer
                self.put_state("plan", status="failed", answers=[earlier_answer()])
                self.start("plan")
                answers = json.dumps({"answers": {"date-format": {"option": 1}}})
                (self.folder / "plan-answers.json").write_text(answers)
                done = run_stage(["resume", "plan", "--spec", SPEC_REL], self.repo, self.home, self.env)
                self.assertEqual(done.returncode, 0, done.stderr)
                session = self.state("plan")["session_id"]
                self.assertEqual([call["stage_session"] for call in self.calls()], [session, session])

    def test_stage_env_drops_stage_variable(self):
        with unittest.mock.patch.dict(os.environ, {"HARNESS_STAGE_SESSION": "outer"}):
            self.assertIsNone(stage_env(self.home).get("HARNESS_STAGE_SESSION"))
            self.assertEqual(stage_env(self.home, {"HARNESS_STAGE_SESSION": "x"}).get("HARNESS_STAGE_SESSION"), "x")


class TestProcesses(StartCase):
    def test_lock_held_while_claude_lives(self):
        release = self.work / "release"
        self.install({"wait_for": str(release), "write": writes("plan", "result", result_file("plan"))})
        option = ["--spec", SPEC_REL]
        runner = subprocess.Popen(
            [sys.executable, str(TOOLS / "stage.py"), "start", "plan", *option],
            cwd=self.repo, env=stage_env(self.home, self.env),
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        self.addCleanup(runner.wait)
        self.addCleanup(runner.kill)
        claude_pid = []

        def claude_started() -> bool:
            path = self.folder / "plan.json"
            if not path.exists():
                return False
            pid = json.loads(path.read_text()).get("claude_pid")
            if pid and self.calls():
                claude_pid.append(pid)
            return bool(claude_pid)

        self.assertTrue(wait_until(claude_started, 20))
        self.addCleanup(lambda: kill_group(claude_pid[0]))
        self.addCleanup(release.touch)
        os.kill(runner.pid, signal.SIGKILL)
        runner.wait()
        refused = self.start("plan")
        self.assertEqual(refused.returncode, 4)
        self.assertIn("already runs", refused.stderr)
        release.touch()
        self.assertTrue(wait_until(lambda: pid_gone(claude_pid[0]), 10))

    def test_leftover_child_is_ended(self):
        self.install({"fork_sleep": 30, "write": writes("plan", "result", result_file("plan"))})
        began = time.monotonic()
        done = self.start("plan")
        self.assertLess(time.monotonic() - began, 10)
        self.assertEqual(done.returncode, 0, done.stderr)
        child = int((self.work / "child.pid").read_text())
        self.addCleanup(kill_group, child)
        self.assertTrue(wait_until(lambda: pid_gone(child), 2))
        again = self.start("plan", "--restart")
        self.assertEqual(again.returncode, 0, again.stderr)
        self.addCleanup(lambda: kill_group(int((self.work / "child.pid").read_text())))


if __name__ == "__main__":
    unittest.main()
