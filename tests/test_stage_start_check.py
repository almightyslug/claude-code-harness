from __future__ import annotations

import contextlib
import io
import os
import shutil
import unittest
from unittest import mock

from tests.stage_helpers import PLAN_REL, SPEC_REL, load_stage_module
from tests.test_stage_start import StartCase, pid_gone, result_file, wait_until, writes
from tests.test_stage_retry import FIXTURE

UNAVAILABLE = "the stage session is unavailable: "
NO_TRANSCRIPT = {"transcript": False, "sleep": 5}


class StartCheckCase(StartCase):
    def run_start(self, path: str | None = None, wait=None, args: tuple[str, ...] = ("plan", "--spec", SPEC_REL)) -> str:
        """Run start in-process with a start timeout of one second and return its output."""
        stage = load_stage_module()
        env = {**self.env, "HOME": str(self.home)}
        if path is not None:
            env["PATH"] = path
        before = os.getcwd()
        self.addCleanup(os.chdir, before)
        os.chdir(self.repo)
        patches = [mock.patch.dict(os.environ, env), mock.patch.object(stage, "START_TIMEOUT", 1)]
        if wait is not None:
            patches.append(mock.patch.object(stage, "wait_for_limit", wait))
        with contextlib.ExitStack() as stack:
            for patch in patches:
                stack.enter_context(patch)
            out = stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            stage.main(["start", *args])
        return out.getvalue()


class TestStartCheck(StartCheckCase):
    def test_no_transcript(self):
        self.install(NO_TRANSCRIPT, NO_TRANSCRIPT)
        self.run_start()
        state = self.state("plan")
        self.assertEqual(state["status"], "failed")
        self.assertEqual(state["reason"], UNAVAILABLE + "no transcript after 10 seconds")
        calls = self.calls()
        self.assertEqual(len(calls), 2)
        for call in calls:
            self.assertTrue(wait_until(lambda: pid_gone(call["pgid"]), 5))

if __name__ == "__main__":
    unittest.main()
