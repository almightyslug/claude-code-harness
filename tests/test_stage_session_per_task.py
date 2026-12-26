"""Tests for the new execution session that stage.py starts after each plan task."""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from tests.stage_helpers import PLAN_REL
from tests.test_stage_resume import DEAD_PID, ResumeCase
from tests.test_stage_start import STAGE_DIR, result_file, writes

DRIVER = f"{STAGE_DIR}/driver.json"
FIRST_PROMPT = "You are the execution stage session"
OPEN_DRIVER = {
    "task": 4, "session_end": False, "tasks": {"4": {"phase": "implement"}},
    "issued": {"kind": "resume", "agent": "implementer", "agent_id": "a1"},
    "running": {"task": 4, "agent": "implementer", "kind": "resume", "agent_id": "a1"},
}
# A session that ends the stage while a task of the plan is open.
BLOCKED = writes("execution", "result", result_file("execution", status="blocked"))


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
                self.install({"write": {DRIVER: {"task": 2, "session_end": True, "tasks": {}}}},
                             {"write": BLOCKED})
                done = self.start("execution", *(["--grant-config"] if grant else []))
                self.assertEqual(done.returncode, 3, done.stderr)
                first, second = self.calls()
                old, new = first["argv"][first["argv"].index("--session-id") + 1], self.state("execution")["session_id"]
                self.assertNotEqual(old, new)
                self.assertEqual(second["argv"][second["argv"].index("--session-id") + 1], new)
                self.assertIn(FIRST_PROMPT, second["argv"][-1])
                self.assertEqual((second["stage_session"], self.state("execution")["calls"]), (new, 2))
                self.assertEqual((second["temp"], second["claude_temp"], second["temp_files"]), (first["temp"],) * 2 + ([],))
                self.assertFalse(Path(second["temp"]).exists())
                self.assertFalse(self.driver()["session_end"])
                self.assertEqual(self.grant(new).exists(), grant)
                self.assertEqual("--add-dir" in second["argv"], grant)

    def restart_lines(self) -> list[dict]:
        lines = (self.folder / "execution.log").read_text().splitlines()
        return [record for record in map(json.loads, lines) if "restart" in record]

    def test_open_task_end_restarts_the_session_once(self):
        self.install({"write": {DRIVER: OPEN_DRIVER}},
                     {"write": BLOCKED})
        done = self.start("execution")
        self.assertEqual(done.returncode, 3, done.stderr)
        first, second = self.calls()
        self.assertEqual(second["argv"][1], "--session-id")
        self.assertNotEqual(second["argv"][2], first["argv"][2])
        self.assertIn(FIRST_PROMPT, second["argv"][-1])
        self.assertIn(f"stage.py task reset --plan {PLAN_REL}", second["argv"][-1])
        self.assertEqual(self.state("execution")["status"], "blocked")
        (line,) = self.restart_lines()
        self.assertEqual((line["restart"], line["task"], line["session_id"]), (1, 4, second["argv"][2]))

    def test_three_open_task_ends_block_the_stage(self):
        self.install({"write": {DRIVER: OPEN_DRIVER}})
        blocked = self.start("execution")
        self.assertEqual(blocked.returncode, 3, blocked.stdout + blocked.stderr)
        calls = self.calls()
        self.assertEqual([call["argv"][1] for call in calls], ["--session-id"] * 3)
        self.assertEqual(len({call["argv"][2] for call in calls}), 3)
        self.assertEqual(self.state("execution")["status"], "blocked")
        self.assertIn("task 4", self.state("execution")["reason"])
        self.assertIn("reason:", blocked.stdout)
        self.assertEqual([line["restart"] for line in self.restart_lines()], [1, 2])

    def test_interrupted_hand_over_starts_the_new_session(self):
        self.put_state("execution", status="running", session_id="sess-old", runner_pid=DEAD_PID,
                       claude_pid=DEAD_PID)
        (self.folder / "driver.json").write_text(json.dumps({"task": 2, "session_end": True, "tasks": {}}))
        self.install({"write": BLOCKED})
        done = self.start("execution")
        self.assertEqual(done.returncode, 3, done.stderr)
        (call,) = self.calls()
        self.assertEqual(call["argv"][1], "--session-id")
        self.assertNotEqual(call["argv"][2], "sess-old")
        self.assertIn(FIRST_PROMPT, call["argv"][-1])
        self.assertFalse(self.driver()["session_end"])


if __name__ == "__main__":
    unittest.main()
