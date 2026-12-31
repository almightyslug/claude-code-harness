from __future__ import annotations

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
from pathlib import Path

from tests.helpers import TOOLS, temp_home
from tests.stage_helpers import (
    CONTRACT_REL,
    PLAN_REL,
    SPEC_FILES,
    SPEC_REL,
    approve_spec,
    build_spec_cycle,
    clear_stage_files,
    fake_claude,
    fake_node,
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
        self.addCleanup(self.remove_temp_folders)

    def remove_temp_folders(self) -> None:
        for call in self.calls():
            shutil.rmtree(call["temp"], ignore_errors=True)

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

    def refusal(self, document: str) -> str:
        return (f"stage.py: the owner has not approved the present version of {document}; "
                f"run stage.py spec next --spec {SPEC_REL}\n")

    def test_no_stage_goes_on_without_the_approval_of_the_present_spec(self):
        self.install({})
        rows = [("never approved, start", 6, "start", None), ("changed after the approval, start again", 7, "start", "running"),
                ("changed after the approval, resume", 7, "resume", "questions")]
        for name, closed, verb, status in rows:
            with self.subTest(name):
                clear_stage_files(self.folder)
                build_spec_cycle(self.repo, closed)
                document = SPEC_REL if closed == 7 else CONTRACT_REL
                if closed == 7:
                    spec = self.repo / SPEC_REL
                    spec.write_bytes(spec.read_bytes() + b"x")
                self.put_state("plan", status="done")
                if status:
                    self.put_state("execution", status=status)
                    (self.folder / "execution-questions.json").write_text(json.dumps(questions_file("execution")))
                    answers = {"answers": {"date-format": {"option": 0}}}
                    (self.folder / "execution-answers.json").write_text(json.dumps(answers))
                before = self.snapshot()
                refused = run_stage([verb, "execution", "--plan", PLAN_REL], self.repo, self.home, self.env)
                self.assertEqual((refused.returncode, refused.stdout, refused.stderr), (4, "", self.refusal(document)))
                self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.calls(), [])

    def test_an_approved_spec_keeps_the_format_rules_of_its_approval(self):
        spec, record_file = self.repo / SPEC_REL, self.folder / "spec.json"
        lines = spec.read_text().splitlines(keepends=True)
        spec.write_text("".join(line for line in lines if not line.startswith("- Unknown input:")))
        approve_spec(self.repo)
        record = json.loads(record_file.read_text())
        record["jev"]["spec_sha256"] = sha256(spec)
        record_file.write_text(json.dumps(record))
        self.install({"write": writes("plan", "result", result_file("plan"))})
        started = self.start("plan")
        self.assertEqual(started.returncode, 0, started.stderr)

        spec.write_bytes(spec.read_bytes() + b"x")
        env = fake_node(self.work, "covered 1, missing 0, added 0, errors 0\n")
        changed = run_stage(["spec", "next", "--spec", SPEC_REL], self.repo, self.home, env)
        self.assertIn("spec step 3 of 7: spec format", changed.stdout)

    def test_execution_needs_only_the_two_approvals(self):
        message = f"{STAGE_DIR}/final-review-message.md"
        (self.repo / SPEC_REL).write_text("# Spec with a format defect\n")
        approve_spec(self.repo)
        self.install({})
        refused = self.start("plan")
        self.assertEqual(refused.returncode, 4)
        self.assertIn("step 4 (coverage) is open", refused.stderr)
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

    def test_a_blocked_stage_exits_with_3(self):
        self.install({"write": writes("plan", "result", result_file("plan", status="blocked"))})
        blocked = self.start("plan")
        self.assertEqual(blocked.returncode, 3, blocked.stderr)
        self.assertEqual(self.state("plan")["status"], "blocked")

    def test_changed_document_fails(self):
        self.install({"append": [SPEC_REL], "write": writes("plan", "result", result_file("plan"))})
        failed = self.start("plan")
        self.assertEqual(failed.returncode, 1, failed.stderr)
        state = self.state("plan")
        self.assertEqual(state["status"], "failed")
        self.assertIn(SPEC_REL, state["reason"])

    def test_refusals(self):
        self.install({})
        rows = [
            ("plan", {"status": "done"}, "the plan stage is done: use --restart to run it again"),
            ("plan", {"status": "questions"}, "the plan stage waits for answers: use resume"),
            ("execution", None, "the plan stage is not done"),
        ]
        for stage, plan, message in rows:
            with self.subTest(stage=stage, plan=plan):
                clear_stage_files(self.folder)
                if plan:
                    self.put_state("plan", **plan)
                    (self.folder / "plan-result.json").write_text("{}")
                before = self.snapshot()
                refused = self.start(stage)
                self.assertEqual(refused.returncode, 4, refused.stderr)
                self.assertIn(message, refused.stderr)
                self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.calls(), [])

    def test_step_of_the_final_review_stays_after_the_writes_of_the_runner(self):
        self.put_state("plan", status="done")
        self.put_state("execution", status="done")
        release = self.work / "release"
        message = f"{STAGE_DIR}/final-review-message.md"
        review = result_file("final-review", artifacts=[message])
        self.install({"wait_for": str(release),
                      "write": {**writes("final-review", "result", review), message: "Done.\n"}})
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


class TestStageSession(StartCase):
    def test_stage_session_variable(self):
        self.put_state("plan", status="failed", answers=[earlier_answer()])
        self.install({"write": writes("plan", "questions", questions_file("plan"))},
                     {"write": writes("plan", "result", result_file("plan"))})
        self.env["HARNESS_STAGE_SESSION"] = "outer"
        self.start("plan")
        (self.folder / "plan-answers.json").write_text(json.dumps({"answers": {"date-format": {"option": 1}}}))
        done = run_stage(["resume", "plan", "--spec", SPEC_REL], self.repo, self.home, self.env)
        self.assertEqual(done.returncode, 0, done.stderr)
        session = self.state("plan")["session_id"]
        self.assertEqual([call["stage_session"] for call in self.calls()], [session, session])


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
