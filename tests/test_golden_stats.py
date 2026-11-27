from __future__ import annotations

import json
import math
import unittest
from datetime import datetime, timedelta, timezone

from tests.golden_helpers import GoldenCase, load_golden
from tests.test_golden_grade import reviewer_report

golden = load_golden()

BASE = datetime(2026, 10, 1, 3, 0, tzinfo=timezone.utc)
AGENT = "task-reviewer"
MODEL = "claude-sonnet-5-5"
ITEMS = [f"reviewer/r{number:02d}" for number in range(1, 11)]
ACTIVE = set(ITEMS)
ALL_PASS = {item: "pass" for item in ITEMS}
ALL_ERROR = {item: "error" for item in ITEMS}
B = 4

FAKE_OSASCRIPT = '''
import json, sys
with open(CALLS_PATH, "a", encoding="utf-8") as handle:
    handle.write(json.dumps(sys.argv) + "\\n")
sys.exit(EXIT_CODE)
'''


def failing(count, items=ITEMS):
    return {item: "fail" if index < count else "pass" for index, item in enumerate(items)}


class StatsTest(GoldenCase):
    def setUp(self):
        super().setUp()
        self.count = 0

    def runs(self, spec, model=MODEL, harness="h1", pinned=None, calibration=False):
        """Return the log lines of complete runs of [(day, {item: result or [results]}), ...].

        `pinned` gives the results of the pinned CLI on claude-sonnet-5-4 in each run.
        """
        lines = []
        for day, results in spec:
            self.count += 1
            start = BASE + timedelta(days=day, minutes=self.count)
            time_text = start.strftime(golden.TIME_FORMAT)
            run = start.strftime("%Y%m%dT%H%M%SZ")
            lines.append({"time": time_text, "kind": "run_start", "run": run, "scheduled": True,
                          "calibration": calibration, "items": len(results)})
            entries = [(item, value, False, model) for item, values in results.items()
                       for value in ([values] if isinstance(values, str) else values)]
            entries += [(item, value, True, "claude-sonnet-5-4") for item, value in (pinned or {}).items()]
            for item, value, is_pinned, result_model in entries:
                lines.append({"time": time_text, "kind": "result", "run": run, "agent": AGENT,
                              "model": result_model, "cli": "2.0.9" if is_pinned else "2.1.0",
                              "pinned": is_pinned, "harness": harness, "item": item, "result": value,
                              "reason": "", "tokens": 0, "calibration": calibration})
            lines.append({"time": time_text, "kind": "run_end", "run": run, "status": "complete", "counts": {}})
        return lines

    def baseline_runs(self, results=ALL_PASS, **options):
        return self.runs([(day, results) for day in range(B)], **options)

    def real_drop(self, window_options=None, baseline_options=None, between=()):
        return (self.baseline_runs(**(baseline_options or {})) + list(between)
                + self.runs([(B, failing(4)), (B + 1, failing(4))], **(window_options or {})))

    @staticmethod
    def last_run(lines):
        return [line["run"] for line in lines if line["kind"] == "run_start" and not line["calibration"]][-1]

    @staticmethod
    def start_time(lines, position):
        return [line["time"] for line in lines if line["kind"] == "run_start"][position]

    def test_t975(self):
        for df, value in ((7, 2.365), (19, 2.093), (30, 2.042), (100, 1.984)):
            self.assertAlmostEqual(golden.t975(df), value, places=3)

    def test_interval_spec_example(self):
        x = 0.15 * math.sqrt(19 / 20)
        mean, low, high = golden.interval([-0.12 + x] * 10 + [-0.12 - x] * 10)
        self.assertAlmostEqual(mean, -0.12, places=6)
        self.assertAlmostEqual(low, -0.190, places=3)
        self.assertAlmostEqual(high, -0.050, places=3)

    def test_states(self):
        seven = ITEMS[:7]
        with_errors = {**ALL_PASS, **{item: ["pass", "error"] for item in ITEMS[:2]},
                       **{item: ["pass", "contaminated"] for item in ITEMS[2:4]}}
        one_fails = failing(1)
        old_window = self.runs([(3 * day, ALL_PASS) for day in range(B)] + [(24, failing(4))]
                               + [(38, ALL_PASS), (40, ALL_PASS)])
        inside_window = self.runs([(3 * day, ALL_PASS) for day in range(B)] + [(27, failing(4))]
                                  + [(38, ALL_PASS), (40, ALL_PASS)])
        real_drop = self.real_drop()
        rows = [
            ("baseline", self.runs([(day, ALL_PASS) for day in range(3)]), ACTIVE, {"state": "baseline", "n": 3}),
            ("baseline complete", self.baseline_runs(), ACTIVE, {"state": "baseline", "n": 4}),
            ("too few", self.runs([(day, {item: "pass" for item in seven}) for day in range(10)]), ACTIVE,
             {"state": "too few", "n": 7}),
            ("no drop", self.baseline_runs(one_fails) + self.runs([(B, one_fails), (B + 1, one_fails)]), ACTIVE,
             {"state": "no drop", "n": 10}),
            ("one run drop", self.baseline_runs() + self.runs([(B, failing(4))]), ACTIVE, {"state": "no drop"}),
            ("real drop", real_drop, ACTIVE,
             {"state": "drop", "n": 10, "drop": -0.4, "since": golden.local_date(self.start_time(real_drop, B)),
              "mark": []}),
            ("three of ten", self.baseline_runs() + self.runs([(B, failing(3)), (B + 1, failing(3))]), ACTIVE,
             {"state": "no drop"}),
            ("error ignored", self.baseline_runs() + self.runs([(B, with_errors), (B + 1, with_errors)]), ACTIVE,
             {"state": "no drop", "n": 10}),
            ("inactive item", self.real_drop(), set(ITEMS[4:]), {"state": "too few", "n": 6}),
            ("old window", old_window, ACTIVE, {"state": "no drop"}),
            ("inside window", inside_window, ACTIVE, {"state": "drop", "drop": -0.13}),
            ("harness", self.real_drop(window_options={"harness": "h2"}), ACTIVE,
             {"state": "drop", "mark": ["harness changed since the baseline"]}),
            ("cli change", self.real_drop(window_options={"pinned": ALL_PASS}, baseline_options={"pinned": ALL_PASS}),
             ACTIVE, {"state": "drop", "mark": ["CLI change"]}),
            ("no pinned baseline", self.real_drop(window_options={"pinned": ALL_PASS}), ACTIVE,
             {"state": "drop", "mark": []}),
            ("model change",
             self.baseline_runs() + self.runs([(B, ALL_PASS), (B + 1, ALL_PASS)], model="claude-sonnet-5-6"), ACTIVE, {"model": "claude-sonnet-5-6", "state": "baseline", "n": 2}),
            ("reset", self.real_drop(between=[{"time": "2026-10-05T00:00:00Z", "kind": "baseline_reset"}]), ACTIVE,
             {"state": "baseline", "n": 2}),
            ("calibration close", self.real_drop(between=[{"time": "2026-10-05T00:00:00Z", "kind": "calibration_close",
                                                           "calibration": "c1", "active": 10, "inactive": 0}]),
             ACTIVE, {"state": "baseline", "n": 2}),
            ("error runs take no baseline slot", self.runs([(day, ALL_ERROR) for day in range(B)], model="new")
             + self.runs([(B + day, ALL_PASS) for day in range(B)], model="new")
             + self.runs([(2 * B, failing(5)), (2 * B + 1, failing(5))], model="new"), ACTIVE,
             {"model": "new", "state": "drop", "n": 10, "drop": -0.5}),
            ("contaminated runs take no baseline slot",
             self.runs([(day, {item: "contaminated" for item in ITEMS}) for day in range(B)])
             + self.runs([(B + day, ALL_PASS) for day in range(B)])
             + self.runs([(2 * B, failing(5)), (2 * B + 1, failing(5))]), ACTIVE, {"state": "drop", "n": 10}),
            ("error runs after baseline", self.baseline_runs()
             + self.runs([(B, ALL_ERROR), (B + 1, failing(4)), (B + 2, failing(4))], model="new"), ACTIVE,
             {"model": "new", "state": "baseline", "n": 2}),
            ("calibration runs", self.runs([(day, ALL_PASS) for day in range(2)])
             + self.runs([(2 + day, ALL_PASS) for day in range(5)], calibration="c1")
             + self.runs([(7, ALL_PASS)]), ACTIVE, {"state": "baseline", "n": 3}),
        ]
        for name, log, active, expected in rows:
            with self.subTest(name):
                lines = golden.states_at(log, self.last_run(log), active)
                self.assertEqual(len(lines), 1)
                line = lines[0]
                self.assertEqual((line["kind"], line["run"], line["agent"]), ("state", self.last_run(log), AGENT))
                self.assertEqual(line["model"], expected.get("model", MODEL))
                for field, value in expected.items():
                    if field == "drop":
                        self.assertAlmostEqual(line["drop"], value, places=2)
                    else:
                        self.assertEqual(line[field], value, field)

    def test_since_stays_while_the_drop_lasts(self):
        log = self.real_drop()
        log += golden.states_at(log, self.last_run(log), ACTIVE)
        log += self.runs([(B + 2, failing(4))])
        line = golden.states_at(log, self.last_run(log), ACTIVE)[0]
        self.assertEqual(line["state"], "drop")
        self.assertEqual(line["since"], golden.local_date(self.start_time(log, B)))

    def test_state_texts(self):
        line = {"agent": "task-reviewer", "model": "claude-sonnet-5-5", "state": "drop", "n": 20,
                "drop": -0.12, "low": -0.19, "high": -0.05, "since": "2026-12-14", "mark": []}
        drop_text = ("Golden set, reviewer on claude-sonnet-5-5: pass rate -12 points against "
                     "the baseline (95% -19 to -5) since 2026-12-14")
        self.assertEqual(golden.state_text(line), drop_text)
        self.assertEqual(golden.state_text({**line, "mark": ["CLI change"]}), drop_text + " (CLI change)")
        self.assertEqual(golden.state_text({**line, "mark": ["harness changed since the baseline"]}),
                         drop_text + " (harness changed since the baseline)")
        self.assertEqual(golden.state_text({**line, "mark": ["harness changed since the baseline", "CLI change"]}),
                         drop_text + " (harness changed since the baseline) (CLI change)")
        self.assertEqual(golden.state_text({**line, "state": "no drop", "n": 20}),
                         "Golden set, reviewer on claude-sonnet-5-5: no real drop")
        self.assertEqual(golden.state_text({"agent": "task-reviewer", "model": MODEL, "state": "baseline", "n": 3}),
                         "Golden set, reviewer on claude-sonnet-5-5: baseline 3 of 4 runs")
        self.assertEqual(golden.state_text({"agent": "implementer", "model": MODEL, "state": "too few", "n": 5}),
                         "Golden set, implementer on claude-sonnet-5-5: too few active items (5 of 8 needed); "
                         "make items with golden.py make, then run golden.py calibrate")
        self.assertEqual(len(golden.state_text({**line, "model": "m" * 300})), 200)

    def fake_osascript(self, code):
        body = FAKE_OSASCRIPT.replace("CALLS_PATH", repr(str(self.tmp / "osascript.jsonl")))
        self.fake("osascript", body.replace("EXIT_CODE", str(code)))

    def osascript_calls(self):
        path = self.tmp / "osascript.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]

    def write_log(self, lines):
        for line in lines:
            golden.append_log(line)

    def test_finish_run_notifies_once(self):
        self.write_settings()
        (self.items / "calibration.json").write_text(
            json.dumps({"items": {item: {"active": True} for item in ITEMS}}), encoding="utf-8")
        settings = golden.load_settings()
        self.fake_osascript(0)
        log = self.real_drop()
        self.write_log(log)
        states = golden.finish_run(self.last_run(log), settings)
        self.assertEqual([line["state"] for line in states], ["drop"])
        self.assertEqual(self.log()[-1]["kind"], "state")
        self.assertEqual(self.log()[-1]["drop"], states[0]["drop"])
        calls = self.osascript_calls()
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][-1], golden.state_text(states[0]))
        self.assertIn('"Golden set"', " ".join(calls[0][1:-1]))

        more = self.runs([(B + 2, failing(4))])
        self.write_log(more)
        self.assertEqual([line["state"] for line in golden.finish_run(self.last_run(more), settings)], ["drop"])
        self.assertEqual(len(self.osascript_calls()), 1)

        (self.config / "state" / "golden.jsonl").unlink()
        self.fake_osascript(1)
        log = self.real_drop()
        self.write_log(log)
        self.assertEqual([line["state"] for line in golden.finish_run(self.last_run(log), settings)], ["drop"])
        self.assertEqual((self.log()[-1]["kind"], self.log()[-1]["state"]), ("state", "drop"))

    def test_manual_run_prints_states(self):
        self.write_settings()
        for item in ITEMS:
            self.make_reviewer_item(item.split("/")[1])
        (self.items / "calibration.json").write_text(
            json.dumps({"items": {item: {"active": True} for item in ITEMS}}), encoding="utf-8")
        self.fake_claude({"agent": "task-reviewer", "report": reviewer_report("changes_requested", ["a.py:1"])})
        for count, last_text in ((B, "Golden set, reviewer on claude-sonnet-5-5: no real drop"),
                                 (2, "Golden set, reviewer on claude-sonnet-5-5: baseline 3 of 4 runs")):
            with self.subTest(count):
                log_file = self.config / "state" / "golden.jsonl"
                if log_file.exists():
                    log_file.unlink()
                self.write_log(self.runs([(day, ALL_PASS) for day in range(count)]))
                result = self.golden("run")
                self.assertEqual(result.returncode, 0, result.stdout)
                self.assertEqual(result.stdout.splitlines()[-1], last_text)
                log = self.log()
                self.assertEqual([line["kind"] for line in log[-2:]], ["run_end", "state"])
                if count == 8:
                    self.assertEqual((log[-1]["state"], log[-1]["n"]), ("no drop", 10))


if __name__ == "__main__":
    unittest.main()
