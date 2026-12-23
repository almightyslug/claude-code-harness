from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

from tests.helpers import HOOKS, TOOLS
from tests.stage_helpers import PLAN_REL, SPEC_REL, clear_stage_files, run_stage, stage_env
from tests.test_stage_start import (
    CYCLE,
    STAGE_DIR,
    StartCase,
    earlier_answer,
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
ANSWER_B = ("Answers of the owner and of stage.py. An answer marked stage is the recommended option: record it as a "
            "decision of the stage, never as an answer of the owner.\n"
            '[{"matter": "date-format", "question": "Which one?", "label": "B", "by": "owner"}]')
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

    def run_named_command(self, refusal: subprocess.CompletedProcess) -> subprocess.CompletedProcess:
        """Run the stage.py command that ends the text of a refusal."""
        command = refusal.stderr.strip().rpartition("run python3 ~/.claude/tools/stage.py ")[2]
        return run_stage(shlex.split(command), self.repo, self.home, self.env)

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


    def test_invalid_questions_name_a_command_that_goes_on(self):
        valid = questions_file("plan")["questions"][0]
        old = {key: value for key, value in valid.items() if key not in ("why", "cost")}
        rows = [
            ("the old format", json.dumps({"stage": "plan", "questions": [{**old, "id": "q1"}]})),
            ("a lost entry of the log", json.dumps({"stage": "plan", "questions": [{**valid, "id": "F3"}]})),
            ("not JSON", "{oops"),
            ("missing", None),
        ]
        self.install({"write": writes("plan", "result", result_file("plan"))})
        for name, text in rows:
            with self.subTest(name):
                (self.work / "calls.jsonl").unlink(missing_ok=True)
                self.waiting(answers=[earlier_answer()])
                self.answer("{}")
                path = self.folder / "plan-questions.json"
                path.unlink() if text is None else path.write_text(text)
                refused = self.resume()
                self.assertEqual((refused.returncode, refused.stderr), (
                    4, "stage.py: plan-questions.json is not valid; "
                       f"run python3 ~/.claude/tools/stage.py start plan --spec {SPEC_REL} --restart\n"))
                done = self.run_named_command(refused)
                self.assertEqual(done.returncode, 0, done.stderr)
                state = self.state("plan")
                self.assertEqual((state["status"], state["answers"]), ("done", []))
                (call,) = self.calls()
                self.assertEqual(call["argv"][1:3], ["--session-id", state["session_id"]])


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
        answers = json.dumps({"answers": {"date-format": {"option": 1}}})
        self.answer(answers)
        done = self.resume()
        self.assertEqual(done.returncode, 0, done.stderr)
        (call,) = self.calls()
        self.assertEqual(call["argv"][1:3], ["--resume", "sess-q"])
        self.assertEqual(call["argv"][-1], ANSWER_B)
        self.assertFalse((self.folder / "plan-questions.json").exists())
        self.assertEqual(json.loads((self.folder / "plan-questions.1.json").read_text()), questions_file("plan"))
        self.assertEqual(self.state("plan")["status"], "done")
        self.assertEqual(self.state("plan")["calls"], 2)

    def test_resume_needs_new_answers(self):
        self.install({"write": writes("plan", "questions", questions_file("plan"))})
        self.waiting()
        self.answer(json.dumps({"answers": {"date-format": {"option": 1}}}))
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
            {"id": "date-format", "question": "Which?", "why": "w", "cost": "c", "recommended": 0,
             "options": [three, three, three]}
        ]}
        rows = [
            ("no state", None, None, "never started"),
            ("running", "running", "ok", "is running"),
            ("done", "done", "ok", "is done"),
            ("blocked", "blocked", "ok", "is blocked"),
            ("failed", "failed", "ok", "is failed"),
            ("answers missing", "questions", None, "plan-answers.json: missing"),
            ("answers not json", "questions", "{oops", "plan-answers.json: not valid JSON"),
            ("option out of range", "questions", json.dumps({"answers": {"date-format": {"option": 3}}}),
             "plan-answers.json: option of date-format is not an option index"),
        ]
        for name, status, answers, message in rows:
            with self.subTest(name):
                clear_stage_files(self.folder)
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


class TestAnswerRecord(ResumeCase):
    DRIVER = f"{STAGE_DIR}/driver.json"

    def log(self) -> str:
        return (self.repo / "docs" / "superpowers" / "findings" / f"{CYCLE}.md").read_text()

    def test_an_answer_reaches_the_state_and_the_log(self):
        typed = 'use "B"\n- Status: fixed'
        rows = [
            ({"option": 1}, {"option": 1, "label": "B", "text": None}, "B"),
            ({"option": 1, "text": typed}, {"option": 1, "label": "B", "text": typed}, 'use "B" - Status: fixed'),
            ({"text": typed}, {"option": None, "label": None, "text": typed}, 'use "B" - Status: fixed'),
        ]
        self.install({"write": writes("plan", "result", result_file("plan"))})
        for given, expected, words in rows:
            with self.subTest(given):
                (self.work / "calls.jsonl").unlink(missing_ok=True)
                self.waiting()
                self.answer(json.dumps({"answers": {"date-format": given}}))
                done = self.resume()
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual(self.state("plan")["answers"], [earlier_answer(**expected, by="owner")])
                self.assertEqual(self.log().count("## F"), 1)
                self.assertIn(f"- Owner answer: {words}\n", self.log())
                self.assertIn("- Status: decided by the owner\n", self.log())
                self.assertNotIn("\n- Status: fixed", self.log())
                _, answers = self.calls()[0]["argv"][-1].split("\n")
                self.assertEqual(json.loads(answers)[0].get("text"), expected["text"])

    def stop_task_2(self, questions: dict, settled: list[dict]) -> None:
        """Install an execution call that asks while the implementer has stopped task 2, and a call that ends."""
        brief = str(self.repo / ".superpowers" / "sdd" / CYCLE / "task-2-brief.md")
        task = {"phase": "blocked", "return_phase": "implement", "cause": "no way", "round": 0,
                "files": {"brief": brief}, "settled": settled}
        driver = {"task": 2, "tasks": {"2": task}, "session_end": False, "running": None, "issued": None}
        self.put_state("plan", status="done")
        self.install({"write": {**writes("execution", "questions", questions), self.DRIVER: driver}},
                     {"write": writes("execution", "result", result_file("execution"))})

    def test_the_owner_answers_about_a_protected_file_of_a_stopped_task(self):
        labels = ("Open CLAUDE.md for this task", "Keep the file closed and go on", "Stop the work")
        questions = questions_file("execution")
        questions["questions"][0].update(id="q1", options=[{"label": label, "description": "d"} for label in labels])
        self.stop_task_2(questions, [{"kind": "file", "path": "CLAUDE.md", "outcome": "refuse"}])
        asked = self.start("execution")
        self.assertIn("file:CLAUDE.md: the work cannot be finished without the protected file CLAUDE.md.\n",
                      asked.stdout)
        self.assertEqual(self.state("execution")["answers"], [])
        given = {"file:CLAUDE.md": {"option": 0, "text": "only one line"}}
        (self.folder / "execution-answers.json").write_text(json.dumps({"answers": given}))
        done = self.resume("execution")
        self.assertEqual(done.returncode, 0, done.stderr)
        (record,) = self.state("execution")["answers"]
        self.assertEqual((record["matter"], record["task"], record["label"], record["text"], record["by"]),
                         ("file:CLAUDE.md", 2, labels[0], "only one line", "owner"))
        self.assertIn("- Matter: file:CLAUDE.md\n- Task: 2\n", self.log())

    def test_the_stage_answers_about_a_stopped_task(self):
        questions = questions_file("execution")
        questions["questions"][0]["id"] = "q1"
        self.stop_task_2(questions, [])
        self.assertEqual(self.start("execution").returncode, 0)
        (record,) = self.state("execution")["answers"]
        self.assertEqual((record["matter"], record["task"], record["by"]), ("task-2-stopped", 2, "stage"))
        self.assertIn("- Matter: task-2-stopped\n- Source: execution stage\n", self.log())


class TestGrant(ResumeCase):
    def resume_flag(self) -> subprocess.CompletedProcess:
        return run_stage(["resume", "plan", "--spec", SPEC_REL, "--grant-config"], self.repo, self.home, self.env)

    def grant(self, session: str) -> Path:
        return self.home / ".claude" / "state" / "stage-grants" / session

    def test_resume_grant_config(self):
        self.install({"write": writes("plan", "result", result_file("plan"))})
        self.waiting()
        answers = json.dumps({"answers": {"date-format": {"option": 1}}})
        self.answer(answers)
        done = self.resume_flag()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue(self.state("plan")["grant_config"])
        self.assertTrue(self.grant("sess-q").exists())
        (call,) = self.calls()
        self.assertIn("--add-dir", call["argv"])
        self.assertIn(f"{self.home}/.claude", call["argv"])
        self.assertEqual(call["argv"][-1], GRANT_LINE + "\n" + ANSWER_B)

    def test_resume_grant_refusals(self):
        self.install({})
        too_long = json.dumps({"answers": {"date-format": {"option": 3}}})
        rows = [
            ("running", "running", "ok", False),
            ("done", "done", "ok", False),
            ("answers empty", "questions", "", True),
            ("answers not json", "questions", "{oops", True),
            ("option out of range", "questions", too_long, True),
        ]
        for name, status, answers, names_file in rows:
            with self.subTest(name):
                clear_stage_files(self.folder)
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
        self.answer(json.dumps({"answers": {"date-format": {"option": 1}}}))
        before = self.state("plan")
        done = self.resume_flag()
        self.assertEqual(done.returncode, 0, done.stderr)
        (call,) = self.calls()
        self.assertTrue(call["argv"][-1].startswith(GRANT_LINE + "\n"))
        changing = {"answers", "status", "calls", "ended", "reason", "runner_pid", "claude_pid", "limit_waits",
                    "spec_sha256"}
        after = self.state("plan")
        self.assertEqual({k: v for k, v in after.items() if k not in changing},
                         {k: v for k, v in before.items() if k not in changing})

    def test_resume_grant_file_sets_record(self):
        self.install({"write": writes("plan", "result", result_file("plan"))})
        self.waiting(grant_config=False)
        self.grant("sess-q").parent.mkdir(parents=True, exist_ok=True)
        self.grant("sess-q").touch()
        answers = json.dumps({"answers": {"date-format": {"option": 1}}})
        self.answer(answers)
        done = self.resume()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue(self.state("plan")["grant_config"])
        (call,) = self.calls()
        self.assertEqual(call["argv"][-1], ANSWER_B)

    def test_state_record_cannot_grant_at_resume(self):
        self.install({"write": writes("plan", "result", result_file("plan"))})
        self.waiting(grant_config=True)
        answers = json.dumps({"answers": {"date-format": {"option": 1}}})
        self.answer(answers)
        done = self.resume()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertFalse(self.grant("sess-q").exists())
        (call,) = self.calls()
        self.assertNotIn("--add-dir", call["argv"])
        self.assertEqual(call["argv"][-1], ANSWER_B)

    def test_grant_config(self):
        self.put_state("plan", status="failed", answers=[earlier_answer()])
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
        (self.folder / "plan-answers.json").write_text(json.dumps({"answers": {"date-format": {"option": 0}}}))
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
        self.put_state("plan", status="failed", answers=[earlier_answer()])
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
