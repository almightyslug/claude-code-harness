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
class StateWrites(StepCase):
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
