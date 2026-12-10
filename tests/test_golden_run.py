from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from tests.golden_helpers import FAKE_CLAUDE, GOLDEN,GoldenCase, load_golden
from tests.test_golden_grade import implementer_report, reviewer_report

golden = load_golden()

WRAPPER = r'''
import json, os, sys
plan = json.load(open(PLAN_PATH, encoding="utf-8"))
prompt = sys.argv[2] if len(sys.argv) > 2 else ""
role = "implementer" if 'subagent_type "implementer"' in prompt else "reviewer"
os.environ["GOLDEN_FAKE"] = plan[role]
os.execv(REAL_PATH, [REAL_PATH] + sys.argv[1:])
'''


class RunTest(GoldenCase):
    def setUp(self):
        super().setUp()
        self.write_settings()
        self.make_reviewer_item("r01")
        self.make_reviewer_item("r02")
        self.make_bundle_item("i01")
        calibration = {"items": {name: {"active": True} for name in ("reviewer/r01", "reviewer/r02", "implementer/i01")}}
        (self.items / "calibration.json").write_text(json.dumps(calibration), encoding="utf-8")
        self.install_claude("claude")

    def git(self, cwd, *argv):
        command = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
        return subprocess.run([*command, *argv], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()

    def make_bundle_item(self, name):
        repo = self.tmp / f"src-{name}"
        repo.mkdir()
        self.git(repo, "init", "-q")
        (repo / "a.txt").write_text("one\n", encoding="utf-8")
        self.git(repo, "add", "a.txt")
        self.git(repo, "commit", "-q", "-m", "one")
        base = self.git(repo, "rev-parse", "HEAD")
        path = self.make_implementer_item(name, files={"check.py": "import sys\nsys.exit(0)\n"},
                                          test=f"{sys.executable} check.py")
        self.git(repo, "bundle", "create", "-q", str(path / "repo.bundle"), "--all")
        (path / "item.json").write_text(json.dumps({"base": base, "test": f"{sys.executable} check.py"}),
                                        encoding="utf-8")

    def scenario_file(self, name, scenario):
        path = self.tmp / f"scenario-{name}.json"
        path.write_text(json.dumps(scenario), encoding="utf-8")
        return str(path)

    def install_claude(self, name, version="2.1.0", reviewer=None, implementer=None):
        """Install a fake CLI that plays one scenario for reviewer items and one for implementer items."""
        reviewer = {"agent": "task-reviewer", "report": reviewer_report("changes_requested", ["a.py:1"]),
                    **(reviewer or {})}
        implementer = {"agent": "implementer", "report": implementer_report("done"), **(implementer or {})}
        plan = {"reviewer": self.scenario_file(f"{name}-r", {"version": version, **reviewer}),
                "implementer": self.scenario_file(f"{name}-i", {"version": version, **implementer})}
        body = FAKE_CLAUDE.replace("CALLS_PATH", repr(str(self.tmp / "calls.jsonl")))
        self.fake(f"{name}-real", body.replace("CHILD_PATH", repr(str(self.tmp / "child.pid"))))
        body = WRAPPER.replace("PLAN_PATH", repr(self.scenario_file(f"{name}-plan", plan)))
        self.fake(name, body.replace("REAL_PATH", repr(str(self.bin / f"{name}-real"))))

    def end_line(self, result):
        end = [line for line in result.stdout.splitlines() if line.startswith("Run ")]
        self.assertEqual(len(end), 1)
        return end[0]

    def test_manual_run_complete(self):
        result = self.golden("run")
        lines = result.stdout.splitlines()
        self.assertEqual(result.returncode, 0)
        self.assertEqual(lines[0], "item 1 of 3: implementer/i01 running")
        self.assertEqual(lines[1], "item 1 of 3: implementer/i01 pass")
        self.assertRegex(self.end_line(result), r"^Run \d{8}T\d{6}Z complete: 3 pass, 0 fail, 0 error, "
                                                r"0 contaminated, 0 skipped, \d+\.\d M tokens$")
        log = self.log()
        kinds = [line["kind"] for line in log]
        self.assertEqual(kinds[:kinds.index("run_end") + 1], ["run_start", "result", "result", "result", "run_end"])
        self.assertEqual(log[0]["items"], 3)
        first = log[1]
        self.assertEqual((first["agent"], first["model"], first["cli"], first["pinned"], first["item"]),
                         ("implementer", "claude-sonnet-5-5", "2.1.0", False, "implementer/i01"))
        self.assertEqual((first["result"], first["reason"], first["calibration"]), ("pass", "", False))
        self.assertRegex(first["harness"], r"^[0-9a-f]{12}$")
        self.assertGreater(first["tokens"], 0)
        text = "".join(json.dumps(line) for line in log if line["kind"] in ("result", "run_end"))
        for secret in ("brief\\n", "diff\\n", "changes_requested", "check.py"):
            self.assertNotIn(secret, text)
        self.assertNotIn(self.passing_report(), text)

    def passing_report(self):
        return json.dumps(reviewer_report("changes_requested", ["a.py:1"]))

    def test_inactive_and_malformed_items(self):
        (self.items / "reviewer" / "r02" / "truth.json").unlink()
        self.make_reviewer_item("r03")
        result = self.golden("run")
        self.assertIn({"kind": "skip", "item": "reviewer/r02", "reason": "no truth.json"},
                      [{k: v for k, v in line.items() if k not in ("time", "run")} for line in self.log()])
        self.assertIn("2 pass, 0 fail, 0 error, 0 contaminated, 1 skipped", self.end_line(result))
        self.assertNotIn("r03", result.stdout)

    def test_run_ids_are_unique(self):
        same = "2026-11-30T03:00:00Z"
        golden.append_log({"kind": "run_start", "run": "20261130T030000Z"})
        with mock.patch.object(golden, "utc_now", side_effect=[same, same, "2026-11-30T03:00:01Z"]), \
                mock.patch.object(golden.time, "sleep"):
            self.assertEqual(golden.new_run_id(), "20261130T030001Z")

    def test_scheduled_run_prints_nothing(self):
        result = self.golden("run", "--scheduled")
        self.assertEqual(result.stdout, "")
        self.assertIs(self.log()[0]["scheduled"], True)

    def test_busy(self):
        lock = golden.RunLock()
        self.assertIsNone(lock.acquire())
        self.addCleanup(lock.release)
        result = self.golden("run")
        self.assertEqual(result.returncode, 1)
        self.assertRegex(result.stdout.strip(), r"^A run is going since \d{4}-\d\d-\d\d \d\d:\d\d\. "
                                                r"Run again after it ends\.$")
        self.assertEqual((self.log()[-1]["kind"], self.log()[-1]["scheduled"]), ("busy", False))
        scheduled = self.golden("run", "--scheduled")
        self.assertEqual((scheduled.returncode, scheduled.stdout), (1, ""))
        self.assertEqual((self.log()[-1]["kind"], self.log()[-1]["scheduled"]), ("busy", True))

    def result_line(self, run, tokens, when):
        return {"kind": "result", "run": run, "tokens": tokens, "time": when.strftime(golden.TIME_FORMAT)}

    def test_budget(self):
        self.write_settings(weekly_tokens=1_000_000)
        now = datetime.now(timezone.utc)
        for line in (self.result_line("old", 900_000, now - timedelta(days=2)),
                     {"kind": "run_end", "run": "old", "status": "complete", "counts": {}}):
            golden.append_log(line)
        result = self.golden("run")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout.strip(), "Budget used: 0.9 M tokens of 1.0 M tokens in the last 7 days. "
                                                "The run did not start. Raise weekly_tokens in "
                                                "~/.claude/local/golden.json or wait.")
        last = self.log()[-1]
        self.assertEqual((last["kind"], last["used"], last["budget"]), ("budget", 900_000, 1_000_000))

    def test_used_tokens_rows(self):
        now = datetime.now(timezone.utc)
        complete = {"kind": "run_end", "run": "a", "status": "complete", "counts": {}}
        rows = [
            ("eight days old", [self.result_line("a", 5, now - timedelta(days=8)), complete], (0, 5)),
            ("inside the week", [self.result_line("a", 5, now - timedelta(days=6)), complete], (5, 5)),
            ("no complete end", [{"kind": "run_start", "run": "b"}, self.result_line("b", 7, now)], (7, 0)),
            ("last complete run only", [self.result_line("a", 5, now), complete,
                                        self.result_line("b", 7, now),
                                        {"kind": "run_end", "run": "b", "status": "limit", "counts": {}}], (12, 5)),
        ]
        for name, lines, expected in rows:
            with self.subTest(name):
                self.assertEqual(golden.used_tokens(lines, now), expected)

    def test_limit(self):
        self.install_claude("claude", reviewer={"limit": True})
        result = self.golden("run")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Usage limit reached at item 2 of 3. The run stopped and is incomplete.", result.stdout)
        kinds = [line["kind"] for line in self.log()]
        self.assertEqual(kinds, ["run_start", "result", "run_end"])
        self.assertEqual(self.log()[-1]["status"], "limit")

    def test_pinned_cli_runs_each_item_twice(self):
        self.install_claude("claude-old", version="2.0.9")
        self.write_settings(pinned_cli=str(self.bin / "claude-old"))
        result = self.golden("run")
        lines = result.stdout.splitlines()
        self.assertEqual(lines[0], "item 1 of 6: implementer/i01 on CLI 2.1.0 running")
        self.assertIn("item 2 of 6: implementer/i01 on CLI 2.0.9 running", lines)
        results = [line for line in self.log() if line["kind"] == "result"]
        self.assertEqual([(line["cli"], line["pinned"]) for line in results[:2]], [("2.1.0", False), ("2.0.9", True)])
        self.assertEqual(self.log()[0]["items"], 6)

    def test_pinned_same_version_runs_once(self):
        self.install_claude("claude-old", version="2.1.0")
        self.write_settings(pinned_cli=str(self.bin / "claude-old"))
        result = self.golden("run")
        self.assertEqual(result.stdout.splitlines()[0], "item 1 of 3: implementer/i01 running")

    def test_pinned_cli_that_does_not_run(self):
        self.write_settings(pinned_cli=str(self.bin / "missing"))
        result = self.golden("run")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout.strip(), "pinned_cli in ~/.claude/local/golden.json does not run.")

    def test_no_claude_executable(self):
        (self.bin / "claude").unlink()
        with mock.patch("shutil.which", return_value=None):
            with self.assertRaises(golden.Refusal) as caught:
                golden.clis(golden.load_settings())
        self.assertEqual(str(caught.exception), "No claude executable on PATH.")

    def test_old_work_folders_removed(self):
        old = golden.Path(os.environ["TMPDIR"]) / "golden" / "old" / "reviewer" / "r09"
        old.mkdir(parents=True)
        self.golden("run", "--scheduled")
        self.assertFalse(old.exists())

    def test_ctrl_c(self):
        passed = golden.Outcome("pass", "", "m", 5, "h" * 12, "pass")
        with mock.patch.object(golden, "run_item", side_effect=[passed, KeyboardInterrupt]), \
                mock.patch("sys.stdout") as out:
            code = golden.main(["run"])
        printed = "".join(call.args[0] for call in out.write.call_args_list)
        self.assertEqual(code, 130)
        self.assertIn("Stopped at item 2 of 3. The run is incomplete and takes no part in a drop.", printed)
        log = self.log()
        self.assertEqual(log[-1]["status"], "incomplete")
        self.assertEqual(len([line for line in log if line["kind"] == "result"]), 1)

    def start_sleeping_run(self):
        self.install_claude("claude", reviewer={"sleep": 60}, implementer={"sleep": 60})
        process = subprocess.Popen([sys.executable, str(GOLDEN), "run"], stdout=subprocess.PIPE, text=True,
                                   env=dict(os.environ), stderr=subprocess.DEVNULL)
        self.addCleanup(process.stdout.close)
        self.addCleanup(process.kill)
        pid_file = self.tmp / "child.pid"
        deadline = time.monotonic() + 30
        while not pid_file.exists() and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertTrue(pid_file.exists())
        time.sleep(0.2)
        child = int(pid_file.read_text(encoding="utf-8"))
        self.addCleanup(self.kill_quietly, child)
        return process, child

    def kill_quietly(self, pid):
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass

    def is_gone(self, pid):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return True
            time.sleep(0.1)
        return False

    def test_sigint_stops_the_session(self):
        process, child = self.start_sleeping_run()
        process.send_signal(signal.SIGINT)
        stdout, _ = process.communicate(timeout=30)
        self.assertEqual(process.returncode, 130)
        self.assertIn("Stopped at item 1 of 3. The run is incomplete and takes no part in a drop.", stdout)
        self.assertTrue(self.is_gone(child))

    def test_killed_run_leaves_no_run_end(self):
        process, _ = self.start_sleeping_run()
        old = golden.Path(os.environ["TMPDIR"]) / "golden" / "old" / "reviewer" / "r09"
        old.mkdir(parents=True)
        process.send_signal(signal.SIGKILL)
        process.wait()
        self.assertEqual([line["kind"] for line in self.log()], ["run_start"])
        self.install_claude("claude")
        result = self.golden("run", "--scheduled")
        self.assertEqual(result.returncode, 0)
        self.assertFalse(old.exists())


if __name__ == "__main__":
    unittest.main()
