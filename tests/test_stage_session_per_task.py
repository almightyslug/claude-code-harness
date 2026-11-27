"""Tests for the new execution session that stage.py starts after each plan task."""
from __future__ import annotations

import json
import unittest

from tests.test_stage_resume import DEAD_PID, ResumeCase
from tests.test_stage_start import ERROR_RESULT, STAGE_DIR, result_file, writes

DRIVER = f"{STAGE_DIR}/driver.json"
FIRST_PROMPT = "You are the execution stage session"


class SessionPerTaskTest(ResumeCase):
    def setUp(self):
        super().setUp()
        self.put_state("plan", status="done")

    def grant(self, session: str):
        return self.home / ".claude" / "state" / "stage-grants" / session

    def driver(self) -> dict:
        return json.loads((self.folder / "driver.json").read_text())

    def test_session_end_starts_a_new_session(self):
        for grant in (False, True):
            with self.subTest(grant=grant):
                self.setUp()
                self.install({"write": {DRIVER: {"task": 2, "session_end": True}}},
                             {"write": writes("execution", "result", result_file("execution"))})
                done = self.start("execution", *(["--grant-config"] if grant else []))
                self.assertEqual(done.returncode, 0, done.stderr)
                first, second = self.calls()
                old, new = first["argv"][first["argv"].index("--session-id") + 1], self.state("execution")["session_id"]
                self.assertNotEqual(old, new)
                self.assertEqual(second["argv"][second["argv"].index("--session-id") + 1], new)
                self.assertIn(FIRST_PROMPT, second["argv"][-1])
                self.assertIn("When the action is end-session, end your turn at once", second["argv"][-1])
                self.assertEqual((second["stage_session"], self.state("execution")["calls"]), (new, 2))
                self.assertFalse(self.driver()["session_end"])
                self.assertEqual(self.grant(new).exists(), grant)
                self.assertEqual("--add-dir" in second["argv"], grant)

    def test_failed_call_with_session_end_starts_a_new_session(self):
        self.install({"write": {DRIVER: {"task": 2, "session_end": True}}, "stdout": ERROR_RESULT},
                     {"write": writes("execution", "result", result_file("execution"))})
        done = self.start("execution")
        self.assertEqual(done.returncode, 0, done.stderr)
        first, second = self.calls()
        self.assertEqual(second["argv"][1], "--session-id")
        self.assertNotEqual(second["argv"][2], first["argv"][2])
        self.assertIn(FIRST_PROMPT, second["argv"][-1])

    def test_malformed_driver_state_fails_the_stage(self):
        self.install({"write": {DRIVER: "{"}})
        failed = self.start("execution")
        self.assertNotEqual(failed.returncode, 0)
        self.assertEqual(self.state("execution")["status"], "failed", failed.stdout + failed.stderr)

    def test_no_output_and_no_session_end_fails_as_before(self):
        self.install({"write": {DRIVER: {"task": 2, "session_end": False}}})
        failed = self.start("execution")
        self.assertEqual(self.state("execution")["status"], "failed", failed.stdout)
        self.assertEqual(len(self.calls()), 2)

    def test_interrupted_hand_over_starts_the_new_session(self):
        self.put_state("execution", status="running", session_id="sess-old", runner_pid=DEAD_PID,
                       claude_pid=DEAD_PID)
        (self.folder / "driver.json").write_text(json.dumps({"task": 2, "session_end": True}))
        self.install({"write": writes("execution", "result", result_file("execution"))})
        done = self.start("execution")
        self.assertEqual(done.returncode, 0, done.stderr)
        (call,) = self.calls()
        self.assertEqual(call["argv"][1], "--session-id")
        self.assertNotEqual(call["argv"][2], "sess-old")
        self.assertIn(FIRST_PROMPT, call["argv"][-1])
        self.assertFalse(self.driver()["session_end"])


if __name__ == "__main__":
    unittest.main()
