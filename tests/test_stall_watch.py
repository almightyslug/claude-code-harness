"""stall-watch.py reports active sub-agents that made no progress."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from tests.helpers import TOOLS

T0 = datetime(2026, 10, 18, 8, 0, 0, tzinfo=timezone.utc)
SESSION = "sess-1"
OK = '{"success":true,"message":"Report delivered to your caller."}'
DENIED = '{"success":false,"message":"Report denied."}'


def iso(minutes: float) -> str:
    return (T0 + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def user(minutes, content="Do the task."):
    return {"type": "user", "timestamp": iso(minutes), "message": {"content": content}}


def assistant(minutes, blocks=None):
    blocks = blocks or [{"type": "text", "text": "working"}]
    return {"type": "assistant", "timestamp": iso(minutes), "message": {"content": blocks}}


def api_request(minutes):
    return {"type": "api-request", "timestamp": iso(minutes)}


def handback_call(minutes, tool_id="toolu_h"):
    return assistant(minutes, [{
        "type": "tool_use", "name": "SubagentHandback", "id": tool_id,
        "input": {"message": "done"},
    }])


def tool_call(minutes, name, tool_id):
    return assistant(minutes, [{
        "type": "tool_use", "name": name, "id": tool_id, "input": {},
    }])


def tool_result(minutes, tool_id, text):
    return {"type": "user", "timestamp": iso(minutes), "message": {"content": [{
        "type": "tool_result", "tool_use_id": tool_id,
        "content": [{"type": "text", "text": text}],
    }]}}


RESUME = "The coordinator sent a message while you were working: please continue."


class StallWatchTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.projects = self.root / "projects"
        self.session = self.projects / "-proj" / SESSION
        (self.session / "subagents").mkdir(parents=True)
        (self.projects / "-proj" / f"{SESSION}.jsonl").write_text("")

    def agent(self, agent_id, entries, description="Task one"):
        base = self.session / "subagents"
        (base / f"agent-{agent_id}.jsonl").write_text(
            "".join(json.dumps(e) + "\n" for e in entries)
        )
        (base / f"agent-{agent_id}.meta.json").write_text(json.dumps({
            "agentType": "general-purpose", "description": description, "model": "sonnet",
        }))

    def run_at(self, minutes, extra=None, env=None, session=SESSION):
        cmd = [
            sys.executable, str(TOOLS / "stall-watch.py"),
            "--projects", str(self.projects), "--now", iso(minutes),
        ]
        if session:
            cmd += ["--session", session]
        return subprocess.run(
            cmd + (extra or []), capture_output=True, text=True,
            env={**os.environ, **(env or {})}, timeout=60,
        )

    def test_fresh_agent_not_stalled_before_threshold(self):
        self.agent("a1", [user(0)])
        cp = self.run_at(5)
        self.assertEqual((cp.returncode, cp.stdout), (0, ""))

    def test_fresh_agent_stalled_after_threshold(self):
        self.agent("a1", [user(0)])
        cp = self.run_at(20)
        self.assertEqual(cp.returncode, 1)
        self.assertEqual(cp.stdout, "stalled: a1 20 min Task one\n")

    def test_idle_after_successful_handback(self):
        self.agent("a1", [user(0), handback_call(1), tool_result(1, "toolu_h", OK)])
        cp = self.run_at(120)
        self.assertEqual((cp.returncode, cp.stdout), (0, ""))

    def test_denied_handback_still_active(self):
        rows = [
            ("denial object", DENIED, False),
            ("denial text that quotes the delivery object", f"report_gate: F1 {OK} is not a finding id", False),
            ("delivery object marked as error", OK, True),
        ]
        for name, text, is_error in rows:
            with self.subTest(name):
                result = tool_result(1, "toolu_h", text)
                result["message"]["content"][0]["is_error"] = is_error
                self.agent("a1", [user(0), handback_call(1), result])
                cp = self.run_at(21)
                self.assertEqual(cp.returncode, 1)
                self.assertIn("stalled: a1 20 min", cp.stdout)
                (self.session / "stall-watch.json").unlink()

    def test_other_tool_success_text_is_no_handback(self):
        self.agent("a1", [user(0), tool_call(1, "Bash", "toolu_b"), tool_result(1, "toolu_b", OK)])
        cp = self.run_at(21)
        self.assertEqual(cp.returncode, 1)
        self.assertIn("stalled: a1", cp.stdout)

    def test_resumed_agent_slow_first_reply(self):
        self.agent("a1", [
            user(0), handback_call(1), tool_result(1, "toolu_h", OK), user(119, RESUME),
        ])
        cp = self.run_at(120)
        self.assertEqual((cp.returncode, cp.stdout), (0, ""))

    def test_retry_lines_are_no_progress(self):
        self.agent("a1", [
            user(0), assistant(5), api_request(10), api_request(15), api_request(20),
        ])
        cp = self.run_at(25)
        self.assertEqual(cp.returncode, 1)
        self.assertIn("stalled: a1 20 min", cp.stdout)

    def test_reports_once(self):
        self.agent("a1", [user(0)])
        self.assertEqual(self.run_at(20).returncode, 1)
        cp = self.run_at(21)
        self.assertEqual((cp.returncode, cp.stdout), (0, ""))

    def test_same_agent_stalling_after_new_progress_is_reported_again(self):
        self.agent("a1", [user(0)])
        self.assertEqual(self.run_at(20).returncode, 1)
        self.agent("a1", [user(0), assistant(25)])
        self.assertEqual(self.run_at(30).returncode, 0)
        self.assertEqual(self.run_at(41).returncode, 1)

    def test_wake_guard(self):
        self.agent("a1", [user(0)])
        self.run_at(1)
        cp = self.run_at(40)
        self.assertEqual((cp.returncode, cp.stdout), (0, ""))
        cp = self.run_at(54)
        self.assertEqual((cp.returncode, cp.stdout), (0, ""))
        cp = self.run_at(56)
        self.assertEqual(cp.returncode, 1)
        self.assertIn("stalled: a1", cp.stdout)

    def test_first_run_has_no_wake_guard_gap(self):
        self.agent("a1", [user(0)])
        self.assertFalse((self.session / "stall-watch.json").exists())
        cp = self.run_at(20)
        self.assertEqual(cp.returncode, 1)
        state = json.loads((self.session / "stall-watch.json").read_text())
        self.assertEqual(set(state), {"last_check", "reported", "baseline"})

    def test_missing_session_exits_2(self):
        cp = self.run_at(20, session="no-such-session")
        self.assertEqual(cp.returncode, 2)

    def test_projects_default_follows_config_dir(self):
        self.agent("a1", [user(0)])
        cmd = [
            sys.executable, str(TOOLS / "stall-watch.py"),
            "--session", SESSION, "--now", iso(20),
        ]
        cp = subprocess.run(
            cmd, capture_output=True, text=True, timeout=60,
            env={**os.environ, "CLAUDE_CONFIG_DIR": str(self.root)},
        )
        self.assertEqual(cp.returncode, 1)
        self.assertIn("stalled: a1", cp.stdout)

    def loop_process(self, session=SESSION):
        cmd = [
            sys.executable, str(TOOLS / "stall-watch.py"),
            "--projects", str(self.projects), "--session", session,
            "--minutes", "15", "--loop", "0.2",
        ]
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(proc.communicate)
        self.addCleanup(proc.kill)
        return proc

    def real_agent(self, agent_id):
        stamp = (datetime.now(timezone.utc) - timedelta(minutes=30)).isoformat()
        entry = {"type": "user", "timestamp": stamp, "message": {"content": "go"}}
        path = self.session / "subagents" / f"agent-{agent_id}.jsonl"
        path.write_text(json.dumps(entry) + "\n")

    def test_loop_reports_each_stall_once(self):
        self.real_agent("a1")
        proc = self.loop_process()
        time.sleep(1.5)
        self.real_agent("a2")
        time.sleep(1.5)
        self.assertIsNone(proc.poll())
        proc.kill()
        out, err = proc.communicate()
        stalled = [line.split()[1] for line in out.splitlines() if line.startswith("stalled:")]
        self.assertEqual(sorted(stalled), ["a1", "a2"], err)

    def test_loop_keeps_running_without_session_folder(self):
        proc = self.loop_process(session="missing")
        time.sleep(1)
        self.assertIsNone(proc.poll())
        proc.kill()
        _, err = proc.communicate()
        self.assertGreaterEqual(err.count("session folder not found: 'missing'"), 2, err)


if __name__ == "__main__":
    unittest.main()
