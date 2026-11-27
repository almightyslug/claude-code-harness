from __future__ import annotations

import json
import os
import time
import unittest
from unittest import mock

from tests.golden_helpers import GoldenCase, load_golden

golden = load_golden()

MODEL = "claude-sonnet-5-5"
STATE_TEXT = "Golden set, reviewer on claude-sonnet-5-5: no real drop"


def run_lines(run, day, counts=(3, 1, 1, 0), status="complete", cli="2.1.0", calibration=False, tokens=0):
    """Return the log lines of one run on 2026-12-<day> at 03:00 UTC."""
    stamp = f"2026-12-{day:02d}T03:00:00Z"
    names = ("pass", "fail", "error", "contaminated")
    lines = [{"time": stamp, "kind": "run_start", "run": run, "scheduled": True, "calibration": calibration,
              "items": sum(counts)}]
    for name, count in zip(names, counts):
        lines += [{"time": stamp, "kind": "result", "run": run, "agent": "task-reviewer", "model": MODEL,
                   "cli": cli, "pinned": False, "harness": "h", "item": f"reviewer/r{n}", "result": name,
                   "reason": "", "tokens": tokens, "calibration": calibration} for n in range(count)]
    lines.append({"time": stamp, "kind": "run_end", "run": run, "status": status,
                  "counts": dict(zip(names, counts))})
    return lines


def state_line(run, state="no drop"):
    return {"time": "2026-12-14T03:01:00Z", "kind": "state", "run": run, "agent": "task-reviewer",
            "model": MODEL, "n": 10, "state": state}


class ReportTest(GoldenCase):
    def setUp(self):
        super().setUp()
        env = mock.patch.dict(os.environ, {"TZ": "UTC"})
        env.start()
        time.tzset()
        self.addCleanup(time.tzset)
        self.addCleanup(env.stop)

    def write_log(self, lines):
        path = self.config / "state" / "golden.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")

    def test_summary_lines(self):
        first = "Golden set: last complete run 2026-12-14: 3 pass, 1 fail, 1 error, 0 contaminated"
        complete = run_lines("r1", 14) + [state_line("r1")]
        calibration = {"time": "2026-12-15T03:00:00Z", "kind": "calibration_open", "calibration": "cal-x",
                       "items": ["reviewer/r1", "reviewer/r2"]}
        rounds = [{"time": "2026-12-15T04:00:00Z", "kind": "result", "calibration": "cal-x", "item": item,
                   "result": "pass"} for item in ("reviewer/r1", "reviewer/r2") for _ in range(2)]
        rows = [
            ("empty", [], ["Golden set: no runs"]),
            ("calibration only, killed",
             [calibration, {"time": "2026-12-15T03:00:01Z", "kind": "run_start", "run": "c1", "calibration": "cal-x"}],
             ["Golden set: no runs"]),
            ("complete", complete, [first, STATE_TEXT]),
            ("later failures",
             complete + run_lines("r2", 15, status="limit")
             + [{"time": "2026-12-16T03:00:00Z", "kind": "busy"},
                {"time": "2026-12-17T03:00:00Z", "kind": "budget", "used": 1, "budget": 1}],
             [first + "; 3 later runs did not complete (last: budget)", STATE_TEXT]),
            ("limit last", complete + run_lines("r2", 15, status="limit"),
             [first + "; 1 later runs did not complete (last: limit)", STATE_TEXT]),
            ("stopped", complete + [{"time": "2026-12-15T03:00:00Z", "kind": "run_start", "run": "r2"}],
             [first + "; 1 later runs did not complete (last: stopped)", STATE_TEXT]),
            ("calibration open", complete + [calibration] + rounds,
             [first, "Golden set: calibration cal-x open, round 2 of 5; no new drop is computed until it closes",
              STATE_TEXT]),
        ]
        for name, lines, expected in rows:
            with self.subTest(name):
                self.assertEqual(golden.summary_lines(lines), expected)

    def test_report_empty(self):
        self.write_settings()
        self.assertEqual(self.golden("report").stdout.strip(), "Golden set: no complete runs yet. Run golden.py "
                         "calibrate, then golden.py run, or install the schedule with golden.py schedule install.")

    def test_report_rows(self):
        self.write_settings(weekly_tokens=1_000_000)
        self.write_log(run_lines("r1", 9, cli="2.1.0", tokens=100_000 // 5)
                       + run_lines("r2", 16, counts=(3, 1, 1, 0), cli="2.1.1", tokens=200_000 // 5)
                       + [state_line("r2")])
        out = self.golden("report").stdout.splitlines()
        self.assertEqual(out[0], "Pass rate per week:")
        self.assertEqual(out[1], "  2026-W50  reviewer  claude-sonnet-5-5  CLI 2.1.0  3 of 4 pass (75%), 1 error, 0 contaminated")
        self.assertEqual(out[2], "  2026-W51  reviewer  claude-sonnet-5-5  CLI 2.1.1  3 of 4 pass (75%), 1 error, 0 contaminated")
        self.assertEqual(out[3:5], ["State:", STATE_TEXT])
        self.assertTrue(out[5].startswith("Tokens: last complete run "), out[5])
        self.assertTrue(out[5].endswith("weekly_tokens 1.0 M tokens"), out[5])


if __name__ == "__main__":
    unittest.main()
