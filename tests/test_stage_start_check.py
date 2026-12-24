from __future__ import annotations

import contextlib
import io
import os
import unittest
from unittest import mock

from tests.stage_helpers import SPEC_REL, load_stage_module
from tests.test_stage_start import StartCase, pid_gone, wait_until

NO_TRANSCRIPT = {"transcript": False, "sleep": 5}


class TestStartCheck(StartCase):
    def test_no_transcript(self):
        self.install(NO_TRANSCRIPT)
        stage = load_stage_module()
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.repo)
        with mock.patch.dict(os.environ, {**self.env, "HOME": str(self.home)}), \
                mock.patch.object(stage, "START_TIMEOUT", 1), contextlib.redirect_stdout(io.StringIO()):
            stage.main(["start", "plan", "--spec", SPEC_REL])
        state = self.state("plan")
        self.assertEqual(state["status"], "failed")
        self.assertIn("the stage session is unavailable: no transcript", state["reason"])
        calls = self.calls()
        self.assertEqual(len(calls), 2)
        for call in calls:
            self.assertTrue(wait_until(lambda: pid_gone(call["pgid"]), 5))


if __name__ == "__main__":
    unittest.main()
