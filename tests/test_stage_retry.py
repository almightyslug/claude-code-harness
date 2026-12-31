from __future__ import annotations

import contextlib
import errno
import io
import json
import os
import time
import unittest
from datetime import datetime, timezone
from unittest import mock

from tests.helpers import REPO
from tests.stage_helpers import SPEC_REL, load_stage_module
from tests.test_stage_start import ERROR_RESULT, StartCase, result_file, writes

FIXTURE = (REPO / "tests" / "fixtures" / "stage" / "usage-limit.json").read_text()
NOW = datetime(2026, 10, 19, 20, 0, tzinfo=timezone.utc)
LIMIT_RETRY = "The usage limit has reset. Continue the stage where it stopped."
VALID = {"write": writes("plan", "result", result_file("plan"))}


def at(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


class RetryCase(StartCase):
    def run_main(self, sleeps: list | None = None, on_sleep=None) -> tuple[int, str]:
        """Run start plan in-process with the fake clock and a recording sleep."""
        stage = load_stage_module()

        def sleep(seconds):
            if sleeps is not None:
                sleeps.append(seconds)
            if on_sleep:
                on_sleep(stage)

        env = {**self.env, "HOME": str(self.home)}
        out = io.StringIO()
        before = os.getcwd()
        self.addCleanup(os.chdir, before)
        os.chdir(self.repo)
        with mock.patch.dict(os.environ, env), mock.patch.object(stage, "now_utc", return_value=NOW), \
                mock.patch.object(stage, "time", mock.Mock(wraps=time, sleep=sleep)), contextlib.redirect_stdout(out):
            code = stage.main(["start", "plan", "--spec", SPEC_REL])
        return code, out.getvalue()

    def prompts(self) -> list[str]:
        return [call["argv"][-1] for call in self.calls()]


class TestResetTime(unittest.TestCase):
    def test_reset_time(self):
        stage = load_stage_module()
        rows = [
            ("later today", "resets 11pm (Europe/Berlin)", "2026-10-19T21:00:00Z"),
            ("midnight", "resets 12am (Europe/Berlin)", "2026-10-19T22:00:00Z"),
            ("noon", "resets 12pm (Europe/Berlin)", "2026-10-20T10:00:00Z"),
            ("unknown zone", "resets 4am (Mars/Base)", None),
        ]
        for name, text, expected in rows:
            with self.subTest(name):
                self.assertEqual(stage.reset_time(text, NOW), at(expected) if expected else None)


class TestRetry(RetryCase):
    def test_limit_wait_then_resume(self):
        self.install({"stdout": FIXTURE, "exit": 1}, VALID)
        seen = {}

        def on_sleep(stage):
            state = self.state("plan")
            seen["wait_until"] = state.get("wait_until")
            cycle = stage.find_cycle("plan", SPEC_REL, None, self.repo)
            seen["report"] = stage.report(cycle, "plan")

        sleeps: list = []
        code, _ = self.run_main(sleeps, on_sleep)
        self.assertEqual(code, 0)
        self.assertEqual(sleeps, [14460])
        self.assertEqual(seen["wait_until"], "2026-10-20T00:01:00Z")
        self.assertIn("waiting for the usage limit until:", seen["report"])
        self.assertNotIn("wait_until", self.state("plan"))
        first, second = self.calls()
        session = self.state("plan")["session_id"]
        self.assertEqual(second["argv"][1:3], ["--resume", session])
        self.assertEqual(second["argv"][-1], LIMIT_RETRY)
        self.assertIn("--session-id", first["argv"])

    def test_limit_variants_wait(self):
        reported = {"type": "result", "is_error": True, "api_error": "usage_limit_reached",
                    "result": "Limit text in a new wording · resets 4am (Asia/Yerevan)"}
        five_hour = {**reported, "result": "You've hit your 5-hour limit · resets 4am (Asia/Yerevan)"}
        del five_hour["api_error"]
        rows = [("api_error field", reported), ("5-hour text", five_hour)]
        for name, output in rows:
            with self.subTest(name):
                self.setUp()
                self.install({"stdout": json.dumps(output), "exit": 1}, VALID)
                sleeps: list = []
                code, _ = self.run_main(sleeps)
                self.assertEqual(code, 0)
                self.assertEqual(sleeps, [14460])
                self.assertEqual(self.prompts()[-1], LIMIT_RETRY)

    def test_unreadable_limit_fails_after_10_waits(self):
        self.install({"stdout": "You've hit your limit", "exit": 1})
        sleeps: list = []
        code, out = self.run_main(sleeps)
        self.assertEqual(code, 1)
        self.assertEqual(sleeps, [1800] * 10)
        self.assertEqual(len(self.calls()), 11)
        state = self.state("plan")
        self.assertEqual(state["status"], "failed")
        self.assertIn("usage limit", state["reason"])
        self.assertEqual(state["limit_waits"], 10)
        self.assertIn("reason:", out)

    def test_other_error_one_retry(self):
        self.install({"stdout": "", "stderr": "boom", "exit": 1}, VALID)
        code, _ = self.run_main()
        self.assertEqual(code, 0)
        self.assertEqual(
            self.prompts()[1],
            "The last call failed: claude exited with 1: boom. Continue the stage where it stopped.",
        )
        self.assertEqual(self.calls()[1]["argv"][1], "--resume")

    def test_other_error_twice_fails(self):
        rows = [
            ("exit code", {"stdout": "", "stderr": "boom", "exit": 1}),
            ("is_error output", {"stdout": ERROR_RESULT}),
        ]
        for name, step in rows:
            with self.subTest(name):
                (self.work / "calls.jsonl").unlink(missing_ok=True)
                self.install(step)
                code, out = self.run_main()
                self.assertEqual(code, 1)
                self.assertEqual(len(self.calls()), 2)
                self.assertEqual(self.state("plan")["status"], "failed")
                self.assertIn("boom", out)

    def test_killpg_eperm_after_the_call_ended(self):
        self.install(VALID)
        with mock.patch.object(os, "killpg", side_effect=PermissionError(errno.EPERM, "Operation not permitted")):
            code, _ = self.run_main()
        self.assertEqual((code, self.state("plan")["status"]), (0, "done"))

    def test_malformed_output_one_retry(self):
        both = {**writes("plan", "result", result_file("plan")), **writes("plan", "questions", {"stage": "plan"})}
        no_file, two_files = "no result file and no questions file", "both the result file and the questions file exist"
        rows = [
            ("no file, then a valid one", {"write": {}}, VALID, no_file, "done"),
            ("no file twice", {"write": {}}, {"write": {}}, no_file, "failed"),
            ("both files twice", {"write": both}, {"write": both}, two_files, "failed"),
        ]
        for name, first, second, defect, status in rows:
            with self.subTest(name):
                self.setUp()
                self.install(first, second)
                code, out = self.run_main()
                self.assertIn(defect, self.prompts()[1])
                state = self.state("plan")
                self.assertEqual((state["status"], code), (status, 0 if status == "done" else 1))
                self.assertEqual(len(self.calls()), 2)
                if status == "failed":
                    self.assertIn(defect, state["reason"])
                    self.assertIn(defect, out)


if __name__ == "__main__":
    unittest.main()
