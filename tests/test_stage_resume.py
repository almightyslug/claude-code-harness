from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

from tests.helpers import HOOKS, TOOLS
from tests.stage_helpers import PLAN_REL, SPEC_REL, run_stage, stage_env
from tests.test_stage_start import (
    StartCase,
    kill_group,
    pid_gone,
    questions_file,
    result_file,
    wait_until,
    writes,
)

sys.path.insert(0, str(HOOKS))
from _paths import marker_path, marker_root  # noqa: E402

DEAD_PID = 4194000
GRANT_LINE = "The owner granted the right to edit agent configuration (~/.claude, .claude/, CLAUDE.md) for the rest of this stage."
CONTINUE_PROMPT = (
    "The stage was interrupted. Compare the progress ledger with the git commits, "
    "do not repeat finished work, and continue the stage. "
    "When the stage ends, write the output file of your first prompt."
)


class ResumeCase(StartCase):
    def resume(self, stage: str = "plan") -> subprocess.CompletedProcess:
        option, value = ("--spec", SPEC_REL) if stage == "plan" else ("--plan", PLAN_REL)
        return run_stage(["resume", stage, option, value], self.repo, self.home, self.env)

    def stop(self, stage: str = "plan") -> subprocess.CompletedProcess:
        option, value = ("--spec", SPEC_REL) if stage == "plan" else ("--plan", PLAN_REL)
        return run_stage(["stop", stage, option, value], self.repo, self.home, self.env)

    def interrupt(self, stage: str = "plan") -> None:
        """Turn the stored state into an interrupted stage: running, both pids dead, no output files."""
        state = self.state(stage)
        state.update(status="running", runner_pid=DEAD_PID, claude_pid=DEAD_PID)
        (self.folder / f"{stage}.json").write_text(json.dumps(state))
        for kind in ("result", "questions"):
            (self.folder / f"{stage}-{kind}.json").unlink(missing_ok=True)

    def waiting(self, questions: dict | None = None, **fields) -> None:
        self.put_state("plan", **{"status": "questions", "session_id": "sess-q", **fields})
        (self.folder / "plan-questions.json").write_text(json.dumps(questions or questions_file("plan")))

    def answer(self, text: str) -> None:
        (self.folder / "plan-answers.json").write_text(text)

    def transcript(self, session: str) -> Path:
        key = re.sub(r"[^A-Za-z0-9]", "-", str(self.repo))
        return self.work / "config" / "projects" / key / f"{session}.jsonl"

    def marker(self, session: str) -> Path:
        name = os.path.basename(marker_path(session, marker_root(str(self.repo))))
        return Path(os.path.realpath(self.home)) / ".claude" / "state" / "config-gate" / name


class TestRestart(ResumeCase):
    def test_restart_done(self):
        stale = [{"path": SPEC_REL, "sha256": "stale"}]
        self.put_state("plan", status="done", docs=stale, grant_config=False)
        self.install({"write": writes("plan", "result", result_file("plan"))})
        done = self.start("plan", "--restart", "--grant-config")
        self.assertEqual(done.returncode, 0, done.stderr)
        state = self.state("plan")
        self.assertNotEqual(state["session_id"], "old-session")
        self.assertEqual({entry["path"] for entry in state["docs"]}, {SPEC_REL, "docs/superpowers/specs/2026-10-19-x-contract.json"})
        self.assertNotIn("stale", [entry["sha256"] for entry in state["docs"]])
        self.assertTrue(state["grant_config"])

    def test_blocked_and_failed_start_fresh(self):
        self.install({"write": writes("plan", "result", result_file("plan"))})
        for status in ("blocked", "failed"):
            with self.subTest(status):
                (self.work / "calls.jsonl").unlink(missing_ok=True)
                self.put_state("plan", status=status)
                done = self.start("plan")
                self.assertEqual(done.returncode, 0, done.stderr)
                session = self.state("plan")["session_id"]
                self.assertNotEqual(session, "old-session")
                (call,) = self.calls()
                self.assertEqual(call["argv"][1:3], ["--session-id", session])


class TestInterrupted(ResumeCase):
    def test_interrupted_accepts_output(self):
        self.install({})
        self.put_state("plan", status="running", runner_pid=DEAD_PID, claude_pid=DEAD_PID)
        (self.folder / "plan-result.json").write_text(json.dumps(result_file("plan")))
        done = self.start("plan")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.state("plan")["status"], "done")
        self.assertEqual(self.calls(), [])
        self.put_state("plan", status="running", runner_pid=DEAD_PID, claude_pid=DEAD_PID)
        for second, expected in (("valid", "done"), ("malformed", "failed")):
            with self.subTest(second):
                (self.work / "calls.jsonl").unlink(missing_ok=True)
                rewrite = result_file("plan") if second == "valid" else "{oops"
                self.install({"write": writes("plan", "result", rewrite), "transcript": False})
                self.put_state("plan", status="running", session_id="sess-m", runner_pid=DEAD_PID, claude_pid=DEAD_PID)
                (self.folder / "plan-result.json").write_text("{oops")
                self.transcript("sess-m").parent.mkdir(parents=True, exist_ok=True)
                self.transcript("sess-m").touch()
                done = self.start("plan")
                self.assertEqual(self.state("plan")["status"], expected, done.stderr)
                (call,) = self.calls()
                self.assertEqual(call["argv"][1:3], ["--resume", "sess-m"])
                self.assertTrue(call["argv"][-1].startswith("Your output file is malformed: plan-result.json: "))

    def test_interrupted_continues(self):
        self.install({"write": writes("plan", "result", result_file("plan")), "transcript": False})
        self.put_state("plan", status="running", session_id="sess-1", runner_pid=DEAD_PID, claude_pid=DEAD_PID)
        self.transcript("sess-1").parent.mkdir(parents=True)
        self.transcript("sess-1").touch()
        resumed = self.start("plan")
        self.assertEqual(resumed.returncode, 0, resumed.stderr)
        (call,) = self.calls()
        self.assertEqual(call["argv"][1:3], ["--resume", "sess-1"])
        self.assertEqual(call["argv"][-1], CONTINUE_PROMPT)
        self.assertEqual(self.state("plan")["session_id"], "sess-1")
        shutil.rmtree(self.work / "config")
        (self.work / "calls.jsonl").unlink()
        self.put_state("plan", status="running", session_id="sess-2", runner_pid=DEAD_PID, claude_pid=DEAD_PID)
        (self.folder / "plan-result.json").unlink()
        again = self.start("plan")
        self.assertEqual(again.returncode, 0, again.stderr)
        (call,) = self.calls()
        self.assertEqual(call["argv"][1:3], ["--session-id", "sess-2"])
        self.assertIn("You are the plan stage session", call["argv"][-1])


class TestResume(ResumeCase):
    def test_resume_sends_answers(self):
        self.install({"write": writes("plan", "result", result_file("plan"))})
        self.waiting()
        answers = json.dumps({"answers": {"q1": {"option": 1}}})
        self.answer(answers)
        done = self.resume()
        self.assertEqual(done.returncode, 0, done.stderr)
        (call,) = self.calls()
        self.assertEqual(call["argv"][1:3], ["--resume", "sess-q"])
        self.assertEqual(call["argv"][-1], answers)
        self.assertFalse((self.folder / "plan-questions.json").exists())
        self.assertEqual(json.loads((self.folder / "plan-questions.1.json").read_text()), questions_file("plan"))
        self.assertEqual(self.state("plan")["status"], "done")
        self.assertEqual(self.state("plan")["calls"], 2)

    def test_resume_needs_new_answers(self):
        self.install({"write": writes("plan", "questions", questions_file("plan"))})
        self.waiting()
        self.answer(json.dumps({"answers": {"q1": {"option": 1}}}))
        asked = self.resume()
        self.assertEqual(asked.returncode, 0, asked.stderr)
        self.assertFalse((self.folder / "plan-answers.json").exists())
        self.assertTrue((self.folder / "plan-answers.1.json").exists())
        before = self.snapshot()
        refused = self.resume()
        self.assertEqual(refused.returncode, 4, refused.stderr)
        self.assertIn("plan-answers.json: missing", refused.stderr)
        self.assertEqual(self.snapshot(), before)

    def test_resume_refusals(self):
        self.install({})
        three = {"label": "A", "description": "a"}
        long_questions = {"stage": "plan", "questions": [
            {"id": "q1", "question": "Which?", "options": [three, three, three], "recommended": 0}
        ]}
        rows = [
            ("no state", None, None, "never started"),
            ("running", "running", "ok", "is running"),
            ("done", "done", "ok", "is done"),
            ("blocked", "blocked", "ok", "is blocked"),
            ("failed", "failed", "ok", "is failed"),
            ("answers missing", "questions", None, "plan-answers.json: missing"),
            ("answers not json", "questions", "{oops", "plan-answers.json: not valid JSON"),
            ("option out of range", "questions", json.dumps({"answers": {"q1": {"option": 3}}}),
             "plan-answers.json: option of q1 is not an option index"),
        ]
        for name, status, answers, message in rows:
            with self.subTest(name):
                shutil.rmtree(self.folder, ignore_errors=True)
                if status is not None:
                    self.put_state("plan", status=status)
                    (self.folder / "plan-questions.json").write_text(json.dumps(long_questions))
                if answers is not None:
                    self.answer(answers)
                before = self.snapshot()
                refused = self.resume()
                self.assertEqual(refused.returncode, 4, refused.stderr)
                self.assertIn(message, refused.stderr)
                self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.calls(), [])


class TestGrant(ResumeCase):
    def resume_flag(self) -> subprocess.CompletedProcess:
        return run_stage(["resume", "plan", "--spec", SPEC_REL, "--grant-config"], self.repo, self.home, self.env)

    def grant(self, session: str) -> Path:
        return self.home / ".claude" / "state" / "stage-grants" / session

    def test_resume_grant_config(self):
        self.install({"write": writes("plan", "result", result_file("plan"))})
        self.waiting()
        answers = json.dumps({"answers": {"q1": {"option": 1}}})
        self.answer(answers)
        done = self.resume_flag()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue(self.state("plan")["grant_config"])
        self.assertTrue(self.grant("sess-q").exists())
        (call,) = self.calls()
        self.assertIn("--add-dir", call["argv"])
        self.assertIn(f"{self.home}/.claude", call["argv"])
        self.assertEqual(call["argv"][-1], GRANT_LINE + "\n" + answers)

    def test_resume_grant_refusals(self):
        self.install({})
        too_long = json.dumps({"answers": {"q1": {"option": 3}}})
        rows = [
            ("running", "running", "ok", False),
            ("done", "done", "ok", False),
            ("answers empty", "questions", "", True),
            ("answers not json", "questions", "{oops", True),
            ("option out of range", "questions", too_long, True),
        ]
        for name, status, answers, names_file in rows:
            with self.subTest(name):
                shutil.rmtree(self.folder, ignore_errors=True)
                self.waiting(status=status)
                self.answer(answers)
                before = self.snapshot()
                refused = self.resume_flag()
                self.assertEqual(refused.returncode, 4, refused.stderr)
                if names_file:
                    self.assertIn("plan-answers.json", refused.stderr)
                self.assertEqual(self.snapshot(), before)
                self.assertFalse(self.grant("sess-q").exists())
        self.assertEqual(self.calls(), [])

    def test_resume_grant_again(self):
        self.install({"write": writes("plan", "result", result_file("plan"))})
        self.waiting(grant_config=True)
        self.grant("sess-q").parent.mkdir(parents=True, exist_ok=True)
        self.grant("sess-q").touch()
        self.answer(json.dumps({"answers": {"q1": {"option": 1}}}))
        before = self.state("plan")
        done = self.resume_flag()
        self.assertEqual(done.returncode, 0, done.stderr)
        (call,) = self.calls()
        self.assertTrue(call["argv"][-1].startswith(GRANT_LINE + "\n"))
        changing = {"status", "calls", "ended", "reason", "runner_pid", "claude_pid", "limit_waits"}
        after = self.state("plan")
        self.assertEqual({k: v for k, v in after.items() if k not in changing},
                         {k: v for k, v in before.items() if k not in changing})

    def test_resume_grant_file_sets_record(self):
        self.install({"write": writes("plan", "result", result_file("plan"))})
        self.waiting(grant_config=False)
        self.grant("sess-q").parent.mkdir(parents=True, exist_ok=True)
        self.grant("sess-q").touch()
        answers = json.dumps({"answers": {"q1": {"option": 1}}})
        self.answer(answers)
        done = self.resume()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue(self.state("plan")["grant_config"])
        (call,) = self.calls()
        self.assertEqual(call["argv"][-1], answers)

    def test_state_record_cannot_grant_at_resume(self):
        self.install({"write": writes("plan", "result", result_file("plan"))})
        self.waiting(grant_config=True)
        answers = json.dumps({"answers": {"q1": {"option": 1}}})
        self.answer(answers)
        done = self.resume()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertFalse(self.grant("sess-q").exists())
        (call,) = self.calls()
        self.assertNotIn("--add-dir", call["argv"])
        self.assertEqual(call["argv"][-1], answers)

    def test_grant_config(self):
        self.install({"write": writes("plan", "questions", questions_file("plan"))})
        asked = self.start("plan", "--grant-config")
        self.assertEqual(asked.returncode, 0, asked.stderr)
        session = self.state("plan")["session_id"]
        marker = self.marker(session)
        self.assertEqual(marker.read_text(), f"{self.repo}\n")
        self.assertTrue(self.state("plan")["grant_config"])
        add_dir = f"{self.home}/.claude"
        (first,) = self.calls()
        self.assertEqual(first["argv"][:5], ["-p", "--add-dir", add_dir, "--session-id", session])

        self.install(
            {"expect_files": [str(marker)], "write": writes("plan", "result", result_file("plan"))},
            {"expect_files": [str(marker)]},
        )
        (self.work / "calls.jsonl").unlink()
        marker.unlink()
        (self.folder / "plan-answers.json").write_text(json.dumps({"answers": {"q1": {"option": 0}}}))
        done = self.resume()
        self.assertEqual(done.returncode, 0, done.stderr)
        resumed = self.calls()[0]
        self.assertEqual(resumed["argv"][:5], ["-p", "--add-dir", add_dir, "--resume", session])
        self.assertEqual(resumed["files"], {str(marker): True})

        self.interrupt()
        marker.unlink()
        kept = self.start("plan")
        self.assertEqual(kept.returncode, 1, kept.stderr)
        continued = self.calls()[1]
        self.assertEqual(continued["argv"][:5], ["-p", "--add-dir", add_dir, "--resume", session])
        self.assertEqual(continued["files"], {str(marker): True})

        self.interrupt()
        before = self.snapshot()
        refused = self.start("plan", "--grant-config")
        self.assertEqual(refused.returncode, 4, refused.stderr)
        self.assertIn(
            "the plan stage continues with its stored grant: run start without --grant-config", refused.stderr
        )
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(len(self.calls()), 3)

    def test_state_file_cannot_grant(self):
        self.install(
            {"write": writes("plan", "questions", questions_file("plan"))},
            {"write": writes("plan", "result", result_file("plan"))},
        )
        self.assertEqual(self.start("plan").returncode, 0)
        state = self.state("plan")
        state["grant_config"] = True
        (self.folder / "plan.json").write_text(json.dumps(state))
        self.interrupt()
        done = self.start("plan")
        self.assertEqual(done.returncode, 0, done.stderr)
        first, second = self.calls()
        self.assertNotIn("--add-dir", first["argv"])
        self.assertNotIn("--add-dir", second["argv"])
        self.assertFalse(self.marker(state["session_id"]).exists())


class TestStop(ResumeCase):
    def test_stop(self):
        release = self.work / "release"
        self.install({"wait_for": str(release), "write": writes("plan", "result", result_file("plan"))})
        self.addCleanup(release.touch)
        proc = subprocess.Popen(
            [sys.executable, str(TOOLS / "stage.py"), "start", "plan", "--spec", SPEC_REL],
            cwd=self.repo, env=stage_env(self.home, self.env),
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        self.addCleanup(proc.wait)
        self.addCleanup(proc.kill)
        claude_pid = []

        def claude_started() -> bool:
            path = self.folder / "plan.json"
            if not path.exists():
                return False
            pid = json.loads(path.read_text()).get("claude_pid")
            if pid and self.calls():
                claude_pid.append(pid)
            return bool(claude_pid)

        self.assertTrue(wait_until(claude_started, 20))
        self.addCleanup(lambda: kill_group(claude_pid[0]))
        commits = self.git_log()
        stopped = self.stop()
        self.assertEqual(stopped.returncode, 0, stopped.stderr)
        proc.wait()
        self.assertTrue(wait_until(lambda: pid_gone(claude_pid[0]), 10))
        state = self.state("plan")
        self.assertEqual(state["status"], "failed")
        self.assertEqual(state["reason"], "stopped by the owner")
        self.assertTrue(state["ended"])
        self.assertEqual(self.git_log(), commits)
        again = self.stop()
        self.assertEqual(again.returncode, 4, again.stderr)
        self.assertIn("the plan stage does not run", again.stderr)

    def test_stop_refuses_when_the_lock_is_free(self):
        self.install({})
        bystander = subprocess.Popen(["sleep", "30"], start_new_session=True)
        self.addCleanup(bystander.wait)
        self.addCleanup(bystander.kill)
        self.put_state("plan", status="running", runner_pid=os.getpid(), claude_pid=bystander.pid)
        before = self.snapshot()
        refused = self.stop()
        self.assertEqual(refused.returncode, 4, refused.stderr)
        self.assertIn("the plan stage does not run", refused.stderr)
        self.assertIsNone(bystander.poll())
        self.assertEqual(self.snapshot(), before)

    def git_log(self) -> str:
        return subprocess.run(
            ["git", "log", "--format=%H"], cwd=self.repo, capture_output=True, text=True, check=True
        ).stdout


if __name__ == "__main__":
    unittest.main()
