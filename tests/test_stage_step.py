"""Tests for the step of a running stage in its state file."""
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
from pathlib import Path

from tests.helpers import TOOLS, temp_home
from tests.stage_helpers import (
    PLAN_REL,
    SPEC_REL,
    fake_claude,
    load_stage_module,
    run_stage,
    stage_env,
    stage_repo,
)

stage = load_stage_module()

CYCLE = "2026-10-19-x"


def tmp_dir(case: unittest.TestCase) -> Path:
    path = Path(tempfile.mkdtemp()).resolve()
    case.addCleanup(shutil.rmtree, path, ignore_errors=True)
    return path


class StepCase(unittest.TestCase):
    def setUp(self):
        self.repo = stage_repo(tmp_dir(self))
        self.home = temp_home()
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        self.folder = self.repo / ".superpowers" / "stages" / CYCLE
        self.plan_json = self.folder / "plan.json"

    def step(self, value: str, cwd: Path | None = None, plan: str = PLAN_REL) -> subprocess.CompletedProcess:
        return run_stage(["step", value, "--plan", plan], cwd or self.repo, self.home)

    def assert_silent(self, cp: subprocess.CompletedProcess) -> None:
        self.assertEqual((cp.returncode, cp.stdout, cp.stderr), (0, "", ""))

    def cycle(self):
        return stage.find_cycle("plan", SPEC_REL, None, self.repo)


class StepCommand(StepCase):
    def test_step_sets_running_plan_only(self):
        rows = [
            ('{"status": "running", "x": 1}', {"status": "running", "x": 1, "step": "check"}),
            ('{"status": "done"}', None),
            ("[]", None),
            ("", None),
            (None, None),
        ]
        for text, expected in rows:
            with self.subTest(text=text):
                self.plan_json.unlink(missing_ok=True)
                (self.folder / "state.lock").unlink(missing_ok=True)
                if text is not None:
                    self.plan_json.write_text(text)
                self.assert_silent(self.step("check"))
                if expected is not None:
                    self.assertEqual(json.loads(self.plan_json.read_text()), expected)
                elif text is None:
                    self.assertFalse(self.plan_json.exists())
                    self.assertFalse((self.folder / "state.lock").exists())
                else:
                    self.assertEqual(self.plan_json.read_text(), text)

    def test_step_changes_only_the_running_state_of_its_stage(self):
        states = {name: self.folder / f"{name}.json" for name in ("plan", "final-review")}
        rows = [("check", "plan"), ("fix", "plan"), ("branch-review", "final-review"), ("fixes", "final-review"),
                ("final-report", "final-review")]
        for value, owner in rows:
            for status in ("running", "done"):
                with self.subTest(value, status=status):
                    for path in states.values():
                        path.write_text(json.dumps({"status": "running"}))
                    states[owner].write_text(json.dumps({"status": status}))
                    before = {name: path.read_text() for name, path in states.items()}
                    self.assert_silent(self.step(value))
                    after = {name: path.read_text() for name, path in states.items()}
                    if status == "running":
                        self.assertEqual(json.loads(after.pop(owner)), {"status": "running", "step": value})
                        before.pop(owner)
                    self.assertEqual(after, before)

    def test_step_outside_git_writes_nothing(self):
        self.assert_silent(self.step("check", cwd=tmp_dir(self)))

    def test_step_without_cycle_folder_creates_none(self):
        self.assert_silent(self.step("check", plan="docs/superpowers/plans/other.md"))
        self.assertFalse((self.repo / ".superpowers" / "stages" / "other").exists())


class StateWrites(StepCase):
    def test_write_state_copies_step_from_disk(self):
        cycle = self.cycle()
        self.plan_json.write_text(json.dumps({"status": "running", "step": "review"}))
        stage.write_state(cycle, "plan", {"status": "running", "calls": 2})
        self.assertEqual(json.loads(self.plan_json.read_text()), {"status": "running", "calls": 2, "step": "review"})
        stage.write_state(cycle, "plan", {"status": "running", "step": "write"}, own_step=True)
        self.assertEqual(json.loads(self.plan_json.read_text()), {"status": "running", "step": "write"})

    def test_write_state_drops_step_absent_on_disk(self):
        cycle = self.cycle()
        self.plan_json.write_text(json.dumps({"status": "running"}))
        stage.write_state(cycle, "plan", {"status": "running", "step": "fix"})
        self.assertEqual(json.loads(self.plan_json.read_text()), {"status": "running"})

    def test_new_plan_session_starts_at_write(self):
        self.plan_json.write_text(json.dumps(
            {"session_id": "old-session", "status": "failed", "docs": [], "calls": 1, "step": "fix"}
        ))
        result = {"stage": "plan", "status": "done", "summary": "ok", "artifacts": [], "needs": {"config": False}}
        env = fake_claude(tmp_dir(self), [{"write": {f".superpowers/stages/{CYCLE}/plan-result.json": result}}])
        done = run_stage(["start", "plan", "--spec", SPEC_REL, "--restart"], self.repo, self.home, env)
        self.assertEqual(done.returncode, 0, done.stderr)
        state = json.loads(self.plan_json.read_text())
        self.assertEqual((state["status"], state["step"]), ("done", "write"))

    def test_concurrent_step_and_state_writes_keep_all_fields(self):
        cycle = self.cycle()
        self.plan_json.write_text(json.dumps({"status": "running"}))
        before = self.plan_json.read_bytes()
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
        self.assertEqual(self.plan_json.read_bytes(), before)
        fcntl.flock(lock, fcntl.LOCK_UN)
        writer.join(10)
        self.assertFalse(writer.is_alive())
        out, err = step.communicate(timeout=30)
        self.assertEqual((step.returncode, out, err), (0, "", ""))
        self.assertEqual(json.loads(self.plan_json.read_text()), {"status": "running", "calls": 5, "step": "fix"})


if __name__ == "__main__":
    unittest.main()
