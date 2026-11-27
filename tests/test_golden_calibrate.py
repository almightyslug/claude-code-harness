from __future__ import annotations

import io
import json
import unittest
from datetime import datetime
from unittest import mock

from tests.golden_helpers import FAKE_CLAUDE, GoldenCase, load_golden
from tests.test_golden_grade import reviewer_report

golden = load_golden()

WRAPPER = r'''
import json, os, re, sys
plan = json.load(open(PLAN_PATH, encoding="utf-8"))
prompt = sys.argv[2] if len(sys.argv) > 2 else ""
found = re.search(r"/reviewer/(r\d+)/", prompt)
kind = "pass"
if found:
    name = found.group(1)
    kind = plan["items"][name]
    if kind == "alternate":
        counter = COUNTER_PATH + name
        count = int(open(counter).read()) + 1 if os.path.exists(counter) else 1
        open(counter, "w").write(str(count))
        kind = "pass" if count % 2 == 1 else "fail"
os.environ["GOLDEN_FAKE"] = plan["scenarios"][kind]
os.execv(REAL_PATH, [REAL_PATH] + sys.argv[1:])
'''

CALIBRATION_ROUND = (r"^Calibration cal-\S+: round {k} of 5 done for 3 items\. "
                     r"Run golden.py calibrate again, or the scheduled runs do the other {rest} rounds\.$")


class CalibrateTest(GoldenCase):
    def setUp(self):
        super().setUp()
        self.write_settings()
        for name in ("r01", "r02", "r03"):
            self.make_reviewer_item(name)
        self.kinds = {"r01": "pass", "r02": "fail", "r03": "alternate"}
        reports = {"pass": reviewer_report("changes_requested", ["a.py:1"]),
                   "fail": reviewer_report("approve", []), "null": None}
        scenarios = {}
        for kind, report in reports.items():
            path = self.tmp / f"scenario-{kind}.json"
            path.write_text(json.dumps({"version": "2.1.0", "agent": "task-reviewer", "report": report}),
                            encoding="utf-8")
            scenarios[kind] = str(path)
        self.plan = self.tmp / "plan.json"
        self.scenarios = scenarios
        self.write_plan()
        body = FAKE_CLAUDE.replace("CALLS_PATH", repr(str(self.tmp / "calls.jsonl")))
        self.fake("claude-real", body.replace("CHILD_PATH", repr(str(self.tmp / "child.pid"))))
        wrapper = (WRAPPER.replace("PLAN_PATH", repr(str(self.plan)))
                   .replace("COUNTER_PATH", repr(str(self.tmp / "counter-")))
                   .replace("REAL_PATH", repr(str(self.bin / "claude-real"))))
        self.fake("claude", wrapper)

    def write_plan(self):
        self.plan.write_text(json.dumps({"items": self.kinds, "scenarios": self.scenarios}), encoding="utf-8")

    def last_line(self, result):
        return result.stdout.strip().splitlines()[-1]

    def rounds(self, count):
        for k in range(1, count + 1):
            result = self.golden("calibrate")
            self.assertEqual(result.returncode, 0, result.stdout)

    def calibration_file(self):
        return json.loads((self.items / "calibration.json").read_text(encoding="utf-8"))

    def kind_lines(self, kind):
        return [line for line in self.log() if line["kind"] == kind]

    def test_five_rounds_then_close(self):
        for k in range(1, 5):
            result = self.golden("calibrate")
            self.assertRegex(self.last_line(result), CALIBRATION_ROUND.format(k=k, rest=5 - k))
        last = self.last_line(self.golden("calibrate"))
        self.assertRegex(last, r"^Calibration cal-\S+ closed: 1 items active, 2 inactive \(reviewer/r01: passed 5 of 5, "
                               r"reviewer/r02: failed 5 of 5\)\. A new baseline starts with the next run\.$")
        data = self.calibration_file()
        today = datetime.now().strftime("%Y-%m-%d")
        self.assertEqual(data["items"]["reviewer/r03"], {"active": True, "reason": "passed 3 of 5", "date": today})
        self.assertEqual(data["items"]["reviewer/r01"]["active"], False)
        opened = self.kind_lines("calibration_open")
        self.assertEqual(len(opened), 1)
        self.assertEqual(opened[0]["items"], ["reviewer/r01", "reviewer/r02", "reviewer/r03"])
        calibration = opened[0]["calibration"]
        starts = self.kind_lines("run_start")
        self.assertEqual([line["calibration"] for line in starts], [calibration] * 5)
        self.assertEqual(len(self.kind_lines("calibration_close")), 1)
        results = self.kind_lines("result")
        self.assertEqual(len(results), 15)
        self.assertEqual({line["calibration"] for line in results}, {calibration})
        self.assertEqual(golden.complete_runs(self.log()), [])

    def test_new_calibration_takes_inactive_items(self):
        self.rounds(5)
        self.assertEqual(len(self.kind_lines("calibration_close")), 1)
        result = self.golden("calibrate")
        self.assertRegex(self.last_line(result), CALIBRATION_ROUND.format(k=1, rest=4))
        opened = self.kind_lines("calibration_open")
        self.assertEqual(len(opened), 2)
        self.assertNotEqual(opened[0]["calibration"], opened[1]["calibration"])
        self.assertIn("reviewer/r02", opened[1]["items"])

    def test_changed_calibration_file_refuses(self):
        self.rounds(4)
        original = golden.execute

        def rewrite(*args, **kwargs):
            (self.items / "calibration.json").write_text("rewritten", encoding="utf-8")
            return original(*args, **kwargs)

        with mock.patch.object(golden, "execute", rewrite), mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            code = golden.main(["calibrate"])
        self.assertEqual(code, 1)
        self.assertEqual(out.getvalue().strip().splitlines()[-1],"calibration.json changed since this calibrate started. "
                                                 "Run golden.py calibrate again.")
        self.assertEqual((self.items / "calibration.json").read_text(encoding="utf-8"), "rewritten")
        self.assertEqual(self.kind_lines("calibration_close"), [])
        again = self.golden("calibrate")
        self.assertRegex(self.last_line(again), r"^Calibration cal-\S+ closed: ")

    def test_scheduled_run_does_a_round(self):
        self.rounds(2)
        result = self.golden("run", "--scheduled")
        self.assertEqual((result.returncode, result.stdout), (0, ""))
        opened = self.kind_lines("calibration_open")[0]["calibration"]
        starts = self.kind_lines("run_start")
        self.assertEqual(len(starts), 3)
        self.assertEqual((starts[-1]["calibration"], starts[-1]["scheduled"]), (opened, True))
        self.assertEqual(self.kind_lines("state"), [])

    def test_budget_stops_a_round(self):
        self.write_settings(weekly_tokens=1_000_000)
        golden.append_log({"kind": "result", "run": "old", "tokens": 900_000})
        golden.append_log({"kind": "run_end", "run": "old", "status": "complete", "counts": {}})
        result = self.golden("calibrate")
        self.assertEqual(result.returncode, 1)
        self.assertTrue(self.last_line(result).startswith("Budget used: 0.9 M tokens of 1.0 M tokens"))
        self.assertEqual(self.kind_lines("run_start"), [])
        self.write_settings(weekly_tokens=10_000_000)
        again = self.golden("calibrate")
        self.assertRegex(self.last_line(again), CALIBRATION_ROUND.format(k=1, rest=4))

    def test_defect_item_does_not_hold_the_calibration_open(self):
        self.rounds(1)
        (self.items / "reviewer" / "r03" / "truth.json").unlink()
        for k in range(2, 5):
            result = self.golden("calibrate")
            self.assertRegex(self.last_line(result), r"round %d of 5 done for 2 items" % k)
        last = self.last_line(self.golden("calibrate"))
        self.assertRegex(last, r"^Calibration cal-\S+ closed: 0 items active, 2 inactive ")
        skips = [line for line in self.kind_lines("skip") if line["item"] == "reviewer/r03"]
        self.assertEqual(len(skips), 4)
        self.assertNotIn("reviewer/r03", self.calibration_file()["items"])

    def test_error_results_count(self):
        self.kinds["r03"] = "null"
        self.write_plan()
        self.rounds(5)
        today = datetime.now().strftime("%Y-%m-%d")
        self.assertEqual(self.calibration_file()["items"]["reviewer/r03"],
                         {"active": False, "reason": "no graded result", "date": today})


if __name__ == "__main__":
    unittest.main()
