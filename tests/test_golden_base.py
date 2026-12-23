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

if __name__ == "__main__":
    unittest.main()
