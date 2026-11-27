from __future__ import annotations

import contextlib
import io
import os
import shutil
import unittest
from unittest import mock

from tests.stage_helpers import SPEC_REL, load_stage_module
from tests.test_stage_start import StartCase, pid_gone, result_file, wait_until, writes
from tests.test_stage_retry import FIXTURE

UNAVAILABLE = "the stage session is unavailable: "
NO_TRANSCRIPT = {"transcript": False, "sleep": 5}


class StartCheckCase(StartCase):
    def run_start(self, path: str | None = None, wait=None) -> None:
        """Run start plan in-process with a start timeout of one second."""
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
            stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            stage.main(["start", "plan", "--spec", SPEC_REL])


class TestStartCheck(StartCheckCase):
    def test_claude_missing(self):
        self.install({})
        only_git = self.work / "only-git"
        only_git.mkdir()
        (only_git / "git").symlink_to(shutil.which("git"))
        self.run_start(path=str(only_git))
        state = self.state("plan")
        self.assertEqual(state["status"], "failed")
        self.assertTrue(state["reason"].startswith(UNAVAILABLE + "claude did not start: "), state["reason"])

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

    def test_second_try_starts(self):
        self.install(NO_TRANSCRIPT, {"write": writes("plan", "result", result_file("plan"))})
        self.run_start()
        self.assertEqual(self.state("plan")["status"], "done")
        first, second = self.calls()
        self.assertEqual(first["argv"][first["argv"].index("--session-id") + 1], self.state("plan")["session_id"])
        self.assertEqual(second["argv"][second["argv"].index("--session-id") + 1], self.state("plan")["session_id"])
        self.assertNotIn("--resume", second["argv"])

    def test_limit_inside_start_time(self):
        self.install({"transcript": False, "stdout": FIXTURE, "exit": 1})
        waits = []

        def wait(cycle, stage, state, text):
            waits.append(text)
            return "limit"

        self.run_start(wait=wait)
        state = self.state("plan")
        self.assertEqual(len(waits), 1)
        self.assertEqual((state["status"], state["reason"]), ("failed", "limit"))


if __name__ == "__main__":
    unittest.main()
