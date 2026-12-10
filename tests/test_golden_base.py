from __future__ import annotations

import contextlib
import io
import json
import os
import plistlib
import subprocess
import sys
import unittest
from datetime import datetime

from tests.golden_helpers import GOLDEN, GoldenCase, load_golden

golden = load_golden()

WRITER = (
    "import sys; sys.path.insert(0, sys.argv[1]); import golden\n"
    "for n in range(300): golden.append_log({'kind': 'x', 'n': n, 'pad': 'p' * 2048})\n"
)


class GoldenBaseTest(GoldenCase):
    def test_missing_settings_text_for_each_command(self):
        for argv in (["baseline", "reset"], ["schedule", "remove"]):
            result = self.golden(*argv)
            self.assertEqual(result.returncode, 1)
            self.assertEqual(result.stdout.strip(), golden.SETTINGS_TEXT)
        self.write_settings(weekly_tokens=None)
        self.assertEqual(self.golden("baseline", "reset").stdout.strip(), golden.SETTINGS_TEXT)

    def test_settings_text_is_the_spec_text(self):
        self.assertEqual(golden.SETTINGS_TEXT, 'No settings in ~/.claude/local/golden.json. Create it with {"items": '
                         '"~/repos/personal/dev/harness/golden-sets", "weekly_tokens": <tokens per week>}. After the first run, '
                         'golden.py report shows the tokens of one run.')

    def test_weekly_tokens_must_be_a_positive_int(self):
        for value in (0, -5, "10", 1.5, True):
            self.write_settings(weekly_tokens=value)
            with self.assertRaises(golden.Refusal, msg=repr(value)):
                golden.load_settings()

    def test_load_settings(self):
        self.write_settings(pinned_cli="2.0.1")
        settings = golden.load_settings()
        self.assertEqual(settings["items"], self.items)
        self.assertEqual(settings["items_text"], "~/repos/personal/dev/harness/golden-sets")
        self.assertEqual(settings["weekly_tokens"], 10_000_000)
        self.assertEqual(settings["pinned_cli"], "2.0.1")

    def test_wrong_command_prints_usage(self):
        result = self.golden("frobnicate")
        self.assertEqual(result.returncode, 2)
        self.assertIn("usage:", result.stderr)

    def test_item_defects(self):
        def reviewer(name, change):
            path = self.make_reviewer_item(name)
            if change:
                change(path)
            return golden.Item("reviewer", name, path)

        def implementer(name, change):
            path = self.make_implementer_item(name)
            if change:
                change(path)
            return golden.Item("implementer", name, path)

        def drop_hidden(path):
            for child in sorted((path / "hidden").rglob("*"), reverse=True):
                child.unlink() if child.is_file() else child.rmdir()
            (path / "hidden").rmdir()

        def big_hidden(path):
            (path / "hidden" / "tests" / "a.py").write_bytes(b"x" * 1_000_001)

        def big_bundle(path):
            os.truncate(path / "repo.bundle", 50_000_001)

        rows = [
            (reviewer, "ok", None, None),
            (reviewer, "no truth", lambda p: (p / "truth.json").unlink(), "no truth.json"),
            (reviewer, "big package", lambda p: (p / "package.diff").write_bytes(b"x" * 1_000_001),
             "package.diff over 1 MB"),
            (reviewer, "bad truth", lambda p: (p / "truth.json").write_text('{"verdict": "maybe", "findings": []}'),
             "truth.json is not valid"),
            (reviewer, "bad lines", lambda p: (p / "truth.json").write_text(
                '{"verdict": "approve", "findings": [{"file": "a", "lines": [1]}]}'), "truth.json is not valid"),
            (reviewer, "bad source", lambda p: (p / "truth.json").write_text(
                '{"verdict": "approve", "findings": [], "source": 3}'), "truth.json is not valid"),
            (reviewer, "good source", lambda p: (p / "truth.json").write_text(
                '{"verdict": "approve", "findings": [], "source": "/x"}'), None),
            (implementer, "ok", None, None),
            (implementer, "no hidden", drop_hidden, "no hidden/"),
            (implementer, "big hidden", big_hidden, "hidden/tests/a.py over 1 MB"),
            (implementer, "big bundle", big_bundle, "repo.bundle over 50 MB"),
            (implementer, "no test", lambda p: (p / "item.json").write_text('{"base": "a"}'), "item.json is not valid"),
        ]
        for make, name, change, expected in rows:
            with self.subTest(make.__name__, name=name):
                self.assertEqual(golden.item_defect(make(name, change)), expected)

    def test_list_items_sorted_by_id(self):
        self.make_reviewer_item("r02")
        self.make_implementer_item("i01")
        self.make_reviewer_item("r01")
        self.assertEqual([item.id for item in golden.list_items(self.items)],
                         ["implementer/i01", "reviewer/r01", "reviewer/r02"])
        item = golden.list_items(self.items)[0]
        self.assertEqual(item.agent, "implementer")

    def test_active_ids(self):
        self.assertEqual(golden.active_ids(self.items), set())
        calibration = {"items": {"reviewer/r01": {"active": True, "reason": "passed 5 of 5", "date": "2026-11-27"},
                                 "reviewer/r02": {"active": False, "reason": "failed 5 of 5", "date": "2026-11-27"}}}
        (self.items / "calibration.json").write_text(json.dumps(calibration), encoding="utf-8")
        self.assertEqual(golden.active_ids(self.items), {"reviewer/r01"})
        (self.items / "calibration.json").write_text("{broken", encoding="utf-8")
        self.assertEqual(golden.active_ids(self.items), set())

    def test_read_log_skips_damaged_lines(self):
        path = golden.log_path()
        path.parent.mkdir(parents=True)
        path.write_text('{"kind": "a"}\n{"kind": "res\n[1]\n{"kind": "b"}\n', encoding="utf-8")
        self.assertEqual([line["kind"] for line in golden.read_log()], ["a", "b"])
        path.write_text('{"kind": "a"}\n{"kind": "res', encoding="utf-8")
        golden.append_log({"kind": "run_start"})
        self.assertEqual(golden.read_log()[-1]["kind"], "run_start")
        self.assertIn("time", golden.read_log()[-1])

    def test_scheduled_refusal_goes_to_stderr(self):
        for scheduled, out_expected, err_expected in ((True, "", "x\n"), (False, "x\n", "")):
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                golden.report_refusal(golden.Refusal("x"), scheduled=scheduled)
            self.assertEqual((out.getvalue(), err.getvalue()), (out_expected, err_expected))

    def test_log_writers_never_mix(self):
        tools = str(GOLDEN.parent)
        writers = [subprocess.Popen([sys.executable, "-c", WRITER, tools], env=dict(os.environ)) for _ in range(2)]
        for writer in writers:
            self.assertEqual(writer.wait(timeout=120), 0)
        lines = golden.log_path().read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 600)
        for line in lines:
            json.loads(line)

    def test_run_lock(self):
        first, second = golden.RunLock(), golden.RunLock()
        self.assertIsNone(first.acquire())
        since = second.acquire()
        self.assertRegex(since, r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        first.release()
        self.assertIsNone(second.acquire())
        second.release()

    def test_baseline_reset(self):
        self.write_settings()
        result = self.golden("baseline", "reset")
        self.assertEqual(result.stdout.strip(), "Baseline reset. No drop is computed until 4 complete runs make the new "
                         "baseline (about 4 weeks on the schedule).")
        self.assertEqual(self.log()[-1]["kind"], "baseline_reset")

    def test_schedule_install_and_remove(self):
        self.write_settings()
        record = self.tmp / "launchctl.jsonl"
        self.fake("launchctl", "import json, sys\n"
                  f"open({str(record)!r}, 'a').write(json.dumps(sys.argv[1:]) + '\\n')\n")
        plist = self.home / "Library" / "LaunchAgents" / "local.claude.golden.plist"
        uid = os.getuid()

        def calls():
            return [json.loads(line) for line in record.read_text().splitlines()] if record.exists() else []

        result = self.golden("schedule", "install")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertRegex(result.stdout.strip(), r"^Scheduled: golden.py run on Saturday at 03:00, next run "
                         r"\d{4}-\d\d-\d\d 03:00\. Remove with golden.py schedule remove\.$")
        data = plistlib.loads(plist.read_bytes())
        self.assertEqual(data["Label"], "local.claude.golden")
        self.assertEqual(data["ProgramArguments"][1:], [str(GOLDEN), "run", "--scheduled"])
        self.assertTrue(os.path.isabs(data["ProgramArguments"][0]))
        self.assertEqual(data["StartCalendarInterval"], [{"Weekday": 6, "Hour": 3, "Minute": 0}])
        self.assertEqual(data["EnvironmentVariables"]["PATH"], os.environ["PATH"])
        self.assertEqual(data["StandardErrorPath"], str(self.config / "state" / "golden" / "launchd.log"))
        self.assertEqual(calls(), [["bootstrap", f"gui/{uid}", str(plist)]])

        self.golden("schedule", "install")
        self.assertEqual(calls()[1:], [["bootout", f"gui/{uid}/local.claude.golden"],
                                       ["bootstrap", f"gui/{uid}", str(plist)]])

        result = self.golden("schedule", "remove")
        self.assertEqual(result.stdout.strip(), "Schedule removed.")
        self.assertFalse(plist.exists())
        self.assertEqual(calls()[-1], ["bootout", f"gui/{uid}/local.claude.golden"])

        result = self.golden("schedule", "remove")
        self.assertEqual(result.stdout.strip(), "No schedule was installed.")

    def test_next_run_time(self):
        for now, expected in (
            (datetime(2026, 11, 27, 12, 0), datetime(2026, 11, 28, 3, 0)),
            (datetime(2026, 11, 28, 2, 59), datetime(2026, 11, 28, 3, 0)),
            (datetime(2026, 11, 28, 3, 0), datetime(2026, 12, 5, 3, 0)),
        ):
            self.assertEqual(golden.next_run(now), expected)


if __name__ == "__main__":
    unittest.main()
