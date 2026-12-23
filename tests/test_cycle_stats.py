from __future__ import annotations

import contextlib
import fcntl
import importlib.util
import io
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
from unittest import mock

from tests.helpers import GIT_ENV, TOOLS, git_repo

spec = importlib.util.spec_from_file_location("cycle_stats", TOOLS / "cycle-stats.py")
cycle_stats = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cycle_stats)

BASE = datetime(2026, 10, 19, 10, 0, 0, tzinfo=timezone.utc)


def at(minutes: float) -> str:
    return (BASE + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def ts(minutes: float) -> float:
    return (BASE + timedelta(minutes=minutes)).timestamp()


def usage(i=0, w=0, r=0, o=0):
    return {
        "input_tokens": i,
        "cache_creation_input_tokens": w,
        "cache_read_input_tokens": r,
        "output_tokens": o,
    }


def assistant(minutes, msg_id=None, out=1, content=None, **counters):
    use = usage(o=out, **counters)
    return {
        "type": "assistant",
        "timestamp": at(minutes),
        "message": {"id": msg_id or f"m{minutes}", "usage": use, "content": content or []},
    }


def skill(minutes, name, msg_id=None):
    block = {"type": "tool_use", "name": "Skill", "input": {"skill": name}}
    return assistant(minutes, msg_id, content=[block])


def command(minutes, name):
    text = f"<command-name>{name}</command-name>"
    return {"type": "user", "timestamp": at(minutes), "message": {"role": "user", "content": text}}


def tool_use(minutes, name, block_id, msg_id=None, **inputs):
    block = {"type": "tool_use", "id": block_id, "name": name, "input": inputs}
    return assistant(minutes, msg_id or f"u-{block_id}-{minutes}", content=[block])


TASK_NEXT = "python3 ~/.claude/tools/stage.py task next --plan docs/superpowers/plans/p.md"
ISSUED = "Implement the task in /r/.superpowers/sdd/p/task-1-brief.md."


def tool_result(minutes, block_id, content):
    block = {"type": "tool_result", "tool_use_id": block_id, "content": content}
    return {"type": "user", "timestamp": at(minutes), "message": {"role": "user", "content": [block]}}


def refused(minutes, block_id):
    block = {"type": "tool_result", "tool_use_id": block_id, "is_error": True,
             "content": "PreToolUse:Agent hook error: agent_guard: the dispatch prompt differs from the issued prompt."}
    return {"type": "user", "timestamp": at(minutes), "message": {"role": "user", "content": [block]}}


def driver(minutes, block_id, output, command=TASK_NEXT):
    return [tool_use(minutes, "Bash", block_id, command=command), tool_result(minutes + 0.5, block_id, output)]


def issue_output(prompt=ISSUED):
    return f"task 1 of 2: implement\naction: dispatch\nagent: implementer\nmodel: sonnet\nprompt: {prompt}"


def write_lines(path: Path, lines: list[str]):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n")


def write_session(folder: Path, session_id: str, events: list[dict], subagents=None):
    """Write a main session file; subagents maps agent id to (agentType or None, events)."""
    write_lines(folder / f"{session_id}.jsonl", [json.dumps(e) for e in events])
    for agent_id, (agent_type, agent_events) in (subagents or {}).items():
        sub = folder / session_id / "subagents"
        write_lines(sub / f"agent-{agent_id}.jsonl", [json.dumps(e) for e in agent_events])
        if agent_type is not None:
            (sub / f"agent-{agent_id}.meta.json").write_text(json.dumps({"agentType": agent_type}))


class CycleStatsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.folder = self.tmp / "folder"
        self.folder.mkdir()

    def count(self, start=0, end=600):
        return cycle_stats.count([str(self.folder)], ts(start), ts(end))

    def test_duplicate_message_id_counts_once(self):
        write_session(self.folder, "s", [
            assistant(1, "m1", out=3, i=10, w=20, r=30),
            assistant(2, "m1", out=180, i=10, w=20, r=30),
        ])
        result = self.count()
        self.assertEqual(result["tokens"], {"input": 10, "cache_write": 20, "cache_read": 30, "output": 180})
        self.assertEqual(result["usage_total"], 240)

    def test_returned_report_counted_once_per_key(self):
        returned = ("task 2 of 5: review\naction: resume\nagent: task-reviewer\nagent_id: a1\n"
                    "message: Your report was returned: no verdict. Hand back one corrected report.")
        accept = "python3 ~/.claude/tools/stage.py task accept --plan p.md --agent-id a1 --message-file m.txt"
        write_session(self.folder, "s", [
            *driver(1, "b1", returned, command=accept),
            *driver(2, "b2", returned),
            *driver(3, "b3", returned.replace("no verdict", "no findings")),
        ])
        self.assertEqual(self.count()["returned_reports"], 2)

    def test_block_questions_counted_once_per_key(self):
        outputs = [
            "task 3 of 7: blocked\naction: ask\ncause: implementer BLOCKED\ncommand: x",
            "task 3 of 7: blocked\naction: ask\ncause: implementer BLOCKED\ncommand: x",
            "task 3 of 7: checks\naction: ask\ncause: the checks failed (exit 1)",
            "Exported.\ntask 3 of 7: checks\naction: ask\ncause: the checks failed (exit 1)",
            "task 3 of 7: blocked\naction: ask\ncause: task-done.sh exited 2",
            "task 3 of 7: decision\naction: ask\ndecision: d1 keep the name\ncommand: x",
        ]
        events = []
        for n, output in enumerate(outputs):
            events += driver(n + 1, f"b{n}", output)
        write_session(self.folder, "s", events)
        self.assertEqual(self.count()["block_questions"], 3)

    def test_prompt_comparison(self):
        rows = [
            ("equal after trim", {"s": [*driver(1, "b1", issue_output()),
                                        tool_use(2, "Agent", "d1", prompt=f"  {ISSUED}\n")]}, (1, 0, 0)),
            ("contains", {"s": [*driver(1, "b1", issue_output()),
                                tool_use(2, "Agent", "d1", prompt=f"Context.\n{ISSUED}\nMore.")]}, (0, 1, 0)),
            ("other", {"s": [*driver(1, "b1", issue_output()),
                             tool_use(2, "Task", "d1", prompt="Implement task 1.")]}, (0, 0, 1)),
            ("no pending", {"s": [tool_use(2, "Agent", "d1", prompt=ISSUED)]}, (0, 0, 0)),
            ("pending used once", {"s": [*driver(1, "b1", issue_output()),
                                         tool_use(2, "Agent", "d1", prompt=ISSUED),
                                         tool_use(3, "Agent", "d2", prompt=ISSUED)]}, (1, 0, 0)),
            ("output without prompt clears", {"s": [*driver(1, "b1", issue_output()),
                                                    *driver(2, "b2", "task 1 of 2: checks\naction: run\ncommand: x"),
                                                    tool_use(3, "Agent", "d1", prompt=ISSUED)]}, (0, 0, 0)),
            ("last prompt line", {"s": [*driver(1, "b1", "prompt: old text\n" + issue_output()),
                                        tool_use(2, "Agent", "d1", prompt=ISSUED)]}, (1, 0, 0)),
            ("list content", {"s": [tool_use(1, "Bash", "b1", command=TASK_NEXT),
                                    tool_result(1.5, "b1", [{"type": "text", "text": issue_output()}]),
                                    tool_use(2, "Agent", "d1", prompt=ISSUED)]}, (1, 0, 0)),
            ("missing prompt", {"s": [*driver(1, "b1", issue_output()),
                                      tool_use(2, "Agent", "d1", description="x")]}, (0, 0, 1)),
            ("pending per file", {"s": [*driver(1, "b1", issue_output())],
                                  "t": [tool_use(2, "Agent", "d1", prompt=ISSUED)]}, (0, 0, 0)),
            ("refused dispatch keeps the pending prompt", {"s": [*driver(1, "b1", issue_output()),
                                                                 tool_use(2, "Agent", "d1", prompt="Other text."),
                                                                 refused(2.5, "d1"),
                                                                 tool_use(3, "Agent", "d2", prompt=ISSUED)]}, (1, 0, 0)),
            ("failed sub-agent still counts", {"s": [*driver(1, "b1", issue_output()),
                                                     tool_use(2, "Agent", "d1", prompt=ISSUED),
                                                     {**tool_result(2.5, "d1", "x"), "message": {"role": "user", "content": [
                                                         {"type": "tool_result", "tool_use_id": "d1", "is_error": True,
                                                          "content": "Sub-agent failed: interrupted"}]}}]},
             (1, 0, 0)),
            ("block id in two files", {"s": [*driver(1, "b1", issue_output()),
                                             tool_use(2, "Agent", "d1", prompt=ISSUED)],
                                       "t": [*driver(3, "b2", issue_output()),
                                             tool_use(4, "Agent", "d1", prompt=ISSUED),
                                             tool_use(5, "Agent", "d2", prompt=ISSUED)]}, (1, 0, 0)),
        ]
        for name, sessions, (equal, contains, other) in rows:
            with self.subTest(name):
                folder = self.tmp / name.replace(" ", "-")
                for session_id, events in sessions.items():
                    write_session(folder, session_id, events)
                result = cycle_stats.count([str(folder)], ts(0), ts(600))
                self.assertEqual(result["prompts"], {"equal": equal, "contains": contains, "other": other})

    def test_window_cut(self):
        write_session(self.folder, "s", [
            assistant(-5, out=100),
            assistant(1, out=7),
            assistant(2, out=8),
            assistant(60, out=1000),
        ])
        result = self.count(start=0, end=60)
        self.assertEqual(result["tokens"]["output"], 15)
        self.assertEqual(result["events"], 2)

    def test_active_hours(self):
        write_session(self.folder, "s", [assistant(0), assistant(10), assistant(30)])
        self.assertAlmostEqual(self.count()["hours"], 10 / 60)

    def test_stages(self):
        write_session(self.folder, "s", [
            assistant(0, out=1),
            skill(10, "writing-plans", "p"),
            assistant(20, out=2),
            skill(30, "superpowers:subagent-driven-development", "x"),
            assistant(40, out=4),
            command(50, "/superpowers:executing-plans"),
        ], subagents={"a": ("branch-reviewer", [assistant(60, out=8)])})
        stages = self.count()["stages"]
        self.assertEqual(list(stages), ["spec", "plan", "execution", "final review"])
        self.assertEqual(stages["spec"]["tokens"], 1)
        self.assertEqual(stages["plan"]["tokens"], 1 + 2)
        self.assertEqual(stages["execution"]["tokens"], 1 + 4)
        self.assertEqual(stages["final review"]["tokens"], 8)

    def test_stage_start_from_command_tag(self):
        write_session(self.folder, "s", [
            assistant(0, out=1),
            command(10, "/superpowers:writing-plans"),
            assistant(20, out=2),
        ])
        stages = self.count()["stages"]
        self.assertEqual(stages["spec"]["tokens"], 1)
        self.assertEqual(stages["plan"]["tokens"], 2)

    def test_folder_key_with_underscore_and_dot(self):
        path = "/Users/someone/repos/work/_tools/_base"
        self.assertEqual(cycle_stats.folder_key(path), "-Users-someone-repos-work--tools--base")
        self.assertEqual(cycle_stats.folder_key("/a/b.c"), "-a-b-c")

    def test_worktree_folder_counted(self):
        repo = self.tmp / "repo"
        repo.mkdir()
        git_repo(repo)
        wt = self.tmp / "wt"
        env = {**os.environ, **GIT_ENV}
        subprocess.run(["git", "worktree", "add", "-q", "-b", "feat", str(wt)], cwd=repo, env=env, check=True)
        config = self.tmp / "config"
        keys = [cycle_stats.folder_key(str(repo)), cycle_stats.folder_key(str(wt))]
        for key in keys:
            (config / "projects" / key).mkdir(parents=True)
        (config / "projects" / "-unrelated").mkdir()
        found = cycle_stats.transcript_folders(str(repo), str(config))
        self.assertEqual(sorted(found), sorted(str(config / "projects" / k) for k in keys))

    def test_damaged_lines(self):
        write_lines(self.folder / "a.jsonl", [json.dumps(assistant(1)), "{bad", json.dumps(assistant(2))])
        write_lines(self.folder / "b.jsonl", ["{bad", json.dumps(assistant(-30))])
        path = self.folder / "c.jsonl"
        path.write_text(json.dumps(assistant(3)) + "\n" + json.dumps(assistant(4)))
        result = self.count(start=0, end=60)
        self.assertEqual(result["skipped_lines"], 1)
        self.assertEqual(result["events"], 3)

if __name__ == "__main__":
    unittest.main()


START = "2026-10-19T09:00:00Z"
END = "2026-10-19T11:00:00Z"
NO_START = (
    "The start of the cycle is not recorded. Give the time of the first brainstorming call of this cycle: "
    "--start <ISO 8601 time>."
)
NO_LOGS = (
    "No session logs of this repository in the time of the cycle (2026-10-19 11:00 - 2026-10-19 13:00). "
    "Check --start and --end."
)
LOG_REL = "docs/superpowers/findings/2026-10-19-x.md"
STAGE_LOG = """# Findings log: 2026-10-19-x

## F1. File outside the plan: a.py

- File: a.py
- Status: decided by the stage

## F2. File outside the plan: b.py

- File: b.py
- Status: decided by the stage

## F3. Question of the agent: Q?

- Question: Q?
- Status: decided by the stage
"""


def decisions(files: int = 0, questions: int = 0) -> str:
    return (f"The stage made {files + questions} decisions without you: {files} files and {questions} questions. The full "
            f"record is in {LOG_REL}.")


def finding(number: int, *lines: str, severity: str = "important") -> str:
    return "\n".join([f"## F{number}. Title {number}", "", "- Where: src/a.py:1", f"- Source: Task 1 ({severity})",
                      *lines]) + "\n\n"


def reviews(rounds: int = 0, fixed: int = 0, asked: int = 0, recorded: int = 0, closed: int = 0) -> str:
    return (f"Reviews: {rounds} fix rounds, {fixed} dangerous findings fixed, {asked} findings asked to you, "
            f"{recorded} recorded without a question, {closed} closed with proof.")


ANSWER = "- Owner answer: Fix it now"
SETTLED = "## F1. Question of the agent: Q?\n\n- Question: Q?\n- Owner answer: yes\n- Status: decided by the owner\n"
CLOSED_LINE = f"The closed findings and their proofs are in {LOG_REL}."
LOCKED = "Another run already counts the cycle summary. Run the command again after it ends."
HAND = "start given by hand"
LATE = "counted after the fact"
OLD = "start mark older than 14 days"


def iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class CloseTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.home = self.tmp / "home"
        self.config = self.home / ".claude"
        self.state = self.config / "state"
        self.repo = self.make_repo("repo")
        self.old_cwd = os.getcwd()
        self.addCleanup(os.chdir, self.old_cwd)

    def make_repo(self, name: str, events=None) -> Path:
        repo = self.tmp / name
        repo.mkdir()
        git_repo(repo)
        folder = self.config / "projects" / cycle_stats.folder_key(str(repo))
        write_session(folder, "s1", events or [assistant(0, out=100), assistant(5, out=100), assistant(10, out=100)])
        return repo

    @property
    def history_path(self) -> Path:
        return self.state / "cycles.jsonl"

    def env(self) -> dict:
        return {**os.environ, **GIT_ENV, "HOME": str(self.home), "CLAUDE_CONFIG_DIR": str(self.config), "TZ": "Europe/Berlin"}

    def command_line(self, plan: str, extra: list[str]) -> list[str]:
        script = str(TOOLS / "cycle-stats.py")
        return [sys.executable, script, "close", "--plan", f"docs/superpowers/plans/{plan}.md", *extra]

    def close(self, plan="2026-10-19-x", extra=(), repo=None):
        return subprocess.run(
            self.command_line(plan, list(extra)), cwd=repo or self.repo, env=self.env(),
            capture_output=True, text=True, timeout=60,
        )

    def history(self) -> list[dict]:
        if not self.history_path.exists():
            return []
        return [json.loads(line) for line in self.history_path.read_text().splitlines() if line.startswith("{")]

    def line(self, name="2026-10-19-x") -> dict:
        return next(h for h in self.history() if h["name"] == name)

    def mark_path(self, repo=None) -> Path:
        return self.state / "cycles" / "open" / f"{cycle_stats.repo_key(str(repo or self.repo))}.json"

    def write_mark(self, start: str):
        path = self.mark_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"repo": str(self.repo), "start": start, "session": "s"}))

    def run_main(self, plan="2026-10-19-x", extra=()):
        out, err = io.StringIO(), io.StringIO()
        env = {"HOME": str(self.home), "CLAUDE_CONFIG_DIR": str(self.config)}
        os.chdir(self.repo)
        with mock.patch.dict(os.environ, env), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cycle_stats.main(["close", "--plan", f"docs/superpowers/plans/{plan}.md", *extra])
        return code, out.getvalue(), err.getvalue()

    def test_close_reads_final_review_start(self):
        folder = self.repo / ".superpowers" / "stages" / "2026-10-19-x"
        folder.mkdir(parents=True)
        rows = [("started", iso(BASE + timedelta(minutes=8)), True), ("damaged started", "not a time", False)]
        for name, started, found in rows:
            with self.subTest(name):
                (folder / "final-review.json").write_text(json.dumps({"status": "done", "started": started}))
                cp = self.close(extra=["--start", START, "--end", END])
                self.assertEqual(cp.returncode, 0, cp.stdout)
                self.assertEqual("final review" in self.line()["stages"], found)

    def test_start_sources_in_order(self):
        self.write_mark("2026-10-19T09:30:00Z")
        self.assertEqual(self.close("2026-10-19-a", ["--start", START, "--end", END]).returncode, 0)
        self.assertEqual(self.line("2026-10-19-a")["start"], START)

        self.write_mark("2026-10-19T09:30:00Z")
        self.assertEqual(self.close("2026-10-19-a", ["--end", END]).returncode, 0)
        self.assertEqual(self.line("2026-10-19-a")["start"], START)

        self.assertEqual(self.close("2026-10-19-a", ["--start", "2026-10-19T09:10:00Z", "--end", END]).returncode, 0)
        self.assertEqual(self.line("2026-10-19-a")["start"], "2026-10-19T09:10:00Z")

        self.write_mark("2026-10-19T09:20:00Z")
        self.assertEqual(self.close("2026-10-19-b", ["--end", END]).returncode, 0)
        self.assertEqual(self.line("2026-10-19-b")["start"], "2026-10-19T09:20:00Z")

        self.assertEqual(self.close("2026-10-19-c", ["--start", "2026-10-19T08:44:36Z", "--end", END]).returncode, 0)
        self.assertEqual(self.line("2026-10-19-c")["start"], "2026-10-19T08:44:36Z")

    def test_rerun_keeps_window(self):
        self.close(extra=["--start", START, "--end", "2026-10-19T10:07:00Z"])
        first = self.line()
        self.write_mark("2026-10-19T10:45:00Z")
        self.assertEqual(self.close().returncode, 0)
        self.assertEqual(self.line(), first)
        self.assertTrue(self.mark_path().exists())

    def test_default_end_is_run_time(self):
        now = datetime.now(timezone.utc)
        events = [
            {**assistant(0, out=5), "timestamp": (now - timedelta(minutes=m)).strftime("%Y-%m-%dT%H:%M:%S.000Z")}
            for m in (20, 10)
        ]
        repo = self.make_repo("fresh", events)
        before = time.time()
        result = self.close(extra=["--start", iso(now - timedelta(hours=1))], repo=repo)
        self.assertEqual(result.returncode, 0, result.stdout)
        end = datetime.fromisoformat(self.line()["end"][:-1] + "+00:00").timestamp()
        self.assertAlmostEqual(end, before, delta=10)

    def test_no_folder_refused(self):
        shutil.rmtree(self.config / "projects")
        result = self.close(extra=["--start", START, "--end", END])
        self.assertEqual((result.returncode, result.stdout.splitlines()), (1, [NO_LOGS, decisions()]))
        self.assertEqual(self.history(), [])

    def test_no_logs_refused(self):
        result = self.close(extra=["--start", START, "--end", "2026-10-19T09:30:00Z"])
        self.assertEqual(result.returncode, 1)
        self.assertEqual(
            result.stdout.splitlines(),
            [NO_LOGS.replace("13:00", "11:30"), decisions()],
        )

    def test_hand_start_is_approximate(self):
        result = self.close(extra=["--start", START, "--end", END])
        self.assertEqual(self.line()["approx"], True)
        self.assertEqual(self.line()["approx_reason"], HAND)
        self.assertTrue(result.stdout.splitlines()[0].endswith(f"(approximate: {HAND})"))

    def test_mark_deleted_only_inside_window(self):
        self.write_mark("2026-10-19T10:45:00Z")
        self.close("2026-10-19-a", ["--start", START, "--end", "2026-10-19T10:30:00Z"])
        self.assertTrue(self.mark_path().exists())
        self.write_mark("2026-10-19T09:30:00Z")
        self.close("2026-10-19-b", ["--start", START, "--end", "2026-10-19T10:30:00Z"])
        self.assertFalse(self.mark_path().exists())

    def test_rerun_keeps_start_and_reason(self):
        self.close(extra=["--start", START, "--end", END])
        self.assertEqual(self.close().returncode, 0)
        self.assertEqual(len(self.history()), 1)
        self.assertEqual(
            (self.line()["start"], self.line()["approx"], self.line()["approx_reason"]), (START, True, HAND)
        )

    def test_no_start_refused(self):
        result = self.close()
        self.assertEqual((result.returncode, result.stdout.splitlines()), (1, [NO_START, decisions()]))

    def test_printed_summary(self):
        main = [assistant(0, r=6_000_000, out=0), assistant(5, r=2_000_000, out=0)]
        implementer = [assistant(19, r=1_500_000, out=0), assistant(24, r=500_000, out=0)]
        reviewer = [assistant(21, r=500_000, out=0), assistant(23, r=500_000, out=0)]
        folder = self.config / "projects" / cycle_stats.folder_key(str(self.repo))
        write_session(
            folder, "s1", main,
            {"i": ("implementer", implementer), "r": ("task-reviewer", reviewer)},
        )
        other_repo = self.make_repo("other")
        past = [
            ("2026-10-10-alpha", "2026-10-10T10:00:00Z", 4_500_000, 2.34, False),
            ("2026-10-12-beta", "2026-10-12T10:00:00Z", 49_000_000, 3.4, True),
            ("2026-10-14-gamma", "2026-10-14T10:00:00Z", 73_000_000, 1.0, False),
        ]
        lines = ["not json"]
        for name, end, tokens, hours, approx in past:
            lines.append(json.dumps({
                "repo": str(self.repo), "name": name, "end": end, "approx": approx,
                "hours": hours, "tokens": {"input": 0, "cache_write": 0, "cache_read": tokens, "output": 0},
            }))
        lines.append(json.dumps({"repo": str(other_repo), "name": "2026-10-15-foreign", "end": "2026-10-15T10:00:00Z"}))
        self.state.mkdir(parents=True)
        self.history_path.write_text("\n".join(lines) + "\n")
        self.write_mark(START)

        result = self.close(extra=["--end", END])
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(result.stdout.splitlines(), [
            "Cycle x: 2026-10-19 11:00 - 2026-10-19 13:00",
            "Total: 11 M tokens, 0.4 h of active work",
            "",
            "Stage         Tokens  Hours  Turns  Peak context  Dispatches",
            "spec             73%    0.1      2       6,000 k           0",
            "plan          start not found, counted in spec",
            "execution        27%    0.1      0             -           0",
            "final review  start not found, counted in execution",
            "",
            "Role          Tokens  Hours",
            "orchestrator     73%    0.1",
            "implementers     18%    0.1",
            "reviewers         9%    0.0",
            "Roles run in parallel, so their hours overlap.",
            "",
            "Returned reports: 0",
            "Owner questions on blocked tasks and failed checks: 0",
            "Sub-agent prompts after a driver prompt: none",
            "",
            "Sub-agent outcomes: none in the outcome log",
            "",
            reviews(),
            "",
            "Golden set: no runs",
            "",
            "Past cycles of this repository:",
            "Date        Cycle  Tokens  Hours  Exec peak  Dispatches/task  Returned  Questions  Equal prompts",
            "2026-10-14  gamma    73 M    1.0          -                -         -          -              -",
            "2026-10-12  beta     49 M    3.4          -                -         -          -              -  approximate",
            "2026-10-10  alpha   4.5 M    2.3          -                -         -          -              -",
            decisions(),
        ])
        self.assertEqual(self.history_path.read_text().splitlines()[0], "not json")

    def test_record_and_summary_hold_chain_metrics(self):
        main = [
            assistant(0, "o1", r=120_500), skill(10, "writing-plans", "o2"),
            *driver(11, "b1", issue_output()), tool_use(12, "Agent", "d1", prompt=ISSUED),
            assistant(25, "o3", r=50_000), tool_use(26, "Agent", "d2", prompt="Review."), assistant(40, "o4"),
        ]
        folder = self.config / "projects" / cycle_stats.folder_key(str(self.repo))
        write_session(folder, "s1", main, {"i": ("implementer", [assistant(20, "i1")]),
                                           "r": ("branch-reviewer", [assistant(30, "r1")])})
        self.write_plan(2)
        result = self.close(extra=["--start", START, "--end", END])
        self.assertEqual(result.returncode, 0, result.stdout)
        record = self.line()
        self.assertEqual(record["peak_context"], {"spec": 120_500, "plan": 0, "execution": 50_000, "final review": 0})
        self.assertEqual(record["dispatches"], {"plan": 1, "execution": 1})
        self.assertEqual((record["returned_reports"], record["block_questions"]), (0, 0))
        self.assertEqual(record["prompts"], {"equal": 1, "contains": 0, "other": 0})
        out = result.stdout.splitlines()
        self.assertEqual(out[3:8], [
            "Stage         Tokens  Hours  Turns  Peak context  Dispatches",
            "spec             71%    0.0      1         120 k           0",
            "plan              0%    0.0      3           0 k           1",
            "execution        29%    0.1      2          50 k           1",
            "final review      0%    0.2      1           0 k           0",
        ])
        chain = out.index("Returned reports: 0")
        self.assertEqual(out[chain - 1:chain + 3], [
            "Per plan task (2 tasks): 3.0 orchestrator turns after the spec, "
            f"{record['hours'] / 2:.2f} h, 0.5 sub-agent dispatches",
            "Returned reports: 0",
            "Owner questions on blocked tasks and failed checks: 0",
            "Sub-agent prompts after a driver prompt: 1 of 2 dispatches; equal 1, contain the issued text 0, other 0",
        ])

    def test_outcomes_from_the_log(self):
        def row(agent, model, outcome, repo=None, cycle="2026-10-19-x"):
            return json.dumps({"time": START, "repo": str(repo or self.repo), "cycle": cycle, "task": 1,
                               "agent": agent, "model": model, "phase": "implement", "round": 0,
                               "outcome": outcome})
        self.state.mkdir(parents=True)
        (self.state / "node-outcomes.jsonl").write_text("\n".join([
            row("implementer", "sonnet", "done"), row("implementer", "sonnet", "returned"),
            row("implementer", "sonnet", "blocked"), row("implementer", "opus", "done_with_concerns"),
            row("task-reviewer", "sonnet", "approve"), row("task-reviewer", "sonnet", "changes_requested"),
            row("task-reviewer", "sonnet", "approve"), row("implementer", "sonnet", "needs_context"),
            row("implementer", "sonnet", "done", repo=self.tmp / "other"),
            row("implementer", "sonnet", "done", cycle="2026-10-18-y"),
            "not json", json.dumps({"agent": "implementer"}), json.dumps([1]),
        ]) + "\n")
        result = self.close(extra=["--start", START, "--end", END])
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.line()["outcomes"], [
            {"agent": "implementer", "model": "opus", "reports": 1, "returned": 0, "blocked": 0, "approved": 0,
             "verdicts": 0},
            {"agent": "implementer", "model": "sonnet", "reports": 4, "returned": 1, "blocked": 2, "approved": 0,
             "verdicts": 0},
            {"agent": "task-reviewer", "model": "sonnet", "reports": 3, "returned": 0, "blocked": 0,
             "approved": 2, "verdicts": 3},
        ])
        out = result.stdout.splitlines()
        start = out.index("Sub-agent outcomes:")
        self.assertEqual(out[start:start + 5], [
            "Sub-agent outcomes:",
            "Agent          Model   Reports  Returned  Blocked  Approved",
            "implementer    opus          1        0%       0%         -",
            "implementer    sonnet        4       25%      50%         -",
            "task-reviewer  sonnet        3        0%       0%       67%",
        ])

    def test_past_chain_block(self):
        def entry(name, end, **chain):
            return {"repo": str(self.repo), "name": name, "end": end, "approx": False, "hours": 1.0,
                    "tokens": {"input": 0, "cache_write": 0, "cache_read": 1_000_000, "output": 0}, **chain}
        def chain(tasks, peak, dispatches, returned, questions, equal, contains, other):
            return {"tasks": tasks, "peak_context": peak, "dispatches": dispatches, "returned_reports": returned,
                    "block_questions": questions, "prompts": {"equal": equal, "contains": contains, "other": other}}
        past = [
            entry("2026-11-01-ancient", "2026-11-01T10:00:00Z", **chain(3, {"execution": 9000}, {"execution": 3}, 0, 0, 0, 0, 0)),
            entry("2026-11-05-broken", "2026-11-05T10:00:00Z", **{**chain(3, {}, {}, 0, 0, 0, 0, 0), "peak_context": "broken"}),
            entry("2026-11-10-old", "2026-11-10T10:00:00Z"),
            entry("2026-11-18-zero-tasks", "2026-11-18T10:00:00Z", **chain(0, {"execution": 1000}, {"execution": 5}, 0, 0, 0, 0, 0)),
            entry("2026-11-20-nodata", "2026-11-20T10:00:00Z", **chain(4, {"plan": 5000}, {"plan": 2}, 1, 2, 1, 0, 1)),
            entry("2026-11-24-system-profile", "2026-11-24T10:00:00Z",
                  **chain(13, {"execution": 189_999, "plan": 1}, {"execution": 25}, 0, 0, 0, 13, 0)),
        ]
        self.state.mkdir(parents=True)
        self.history_path.write_text("".join(json.dumps(e) + "\n" for e in past))
        result = self.close(extra=["--start", START, "--end", END])
        self.assertEqual(result.returncode, 0, result.stdout)
        out = result.stdout.splitlines()
        rows = out.index("Past cycles of this repository:")
        self.assertEqual(out[rows + 1:-1], [
            "Date        Cycle           Tokens  Hours  Exec peak  Dispatches/task  Returned  Questions  Equal prompts",
            "2026-11-24  system-profile   1.0 M    1.0      189 k              1.9         0          0        0 of 13",
            "2026-11-20  nodata           1.0 M    1.0          -                -         1          2         1 of 2",
            "2026-11-18  zero-tasks       1.0 M    1.0        1 k                -         0          0         0 of 0",
            "2026-11-10  old              1.0 M    1.0          -                -         -          -              -",
            "2026-11-05  broken           1.0 M    1.0          -                -         -          -              -",
        ])

    def write_plan(self, headings: int, plan="2026-10-19-x"):
        path = self.repo / "docs" / "superpowers" / "plans" / f"{plan}.md"
        path.parent.mkdir(parents=True)
        path.write_text("# Plan\n\n" + "".join(f"### Task {n}: Work {n}\n\nText\n\n" for n in range(1, headings + 1)))

    def turn_events(self):
        main = [assistant(0, "o1"), skill(10, "writing-plans", "o2"), assistant(25, "o3"), assistant(40, "o4")]
        implementer = [assistant(20, "i1")]
        reviewer = [assistant(30, "r1")]
        folder = self.config / "projects" / cycle_stats.folder_key(str(self.repo))
        write_session(folder, "s1", main, {"i": ("implementer", implementer), "r": ("branch-reviewer", reviewer)})

    def test_last_line_counts_the_decisions_of_the_stage(self):
        worktree = self.tmp / "worktree"
        subprocess.run(["git", "worktree", "add", "-q", str(worktree)], cwd=self.repo, env=self.env(), check=True)
        log = self.repo / LOG_REL
        log.parent.mkdir(parents=True)
        log.write_text(STAGE_LOG)
        folder = worktree / "src"
        folder.mkdir()
        rows = [("summary", ["--start", START, "--end", END], 0), ("refused", ["--start", END, "--end", START], 1)]
        for name, extra, code in rows:
            with self.subTest(name):
                result = self.close(extra=extra, repo=folder)
                self.assertEqual((result.returncode, result.stdout.splitlines()[-1]), (code, decisions(2, 1)))

    def test_review_counts_line(self):
        arguments = ["--start", START, "--end", END]
        with self.subTest("no log and no workspace"):
            result = self.close(extra=arguments)
            self.assertIn(reviews(), result.stdout.splitlines())
            self.assertNotIn("The closed findings", result.stdout)
            self.assertEqual(self.line()["reviews"], {"fix_rounds": 0, "fixed": 0, "asked": 0, "recorded": 0, "closed": 0})

        workspace = self.tmp / "workspace"
        workspace.mkdir()
        for name in ("task-1-fix-round-1.md", "task-1-fix-round-2.md", "final-fix-round.md", "task-1-brief.md"):
            (workspace / name).write_text("x\n")
        script = self.tmp / "sdd-workspace"
        script.write_text(f'#!/bin/bash\necho "{workspace}"\n')
        log = self.repo / LOG_REL
        log.parent.mkdir(parents=True)
        log.write_text("# Findings log: x\n\n" + "".join([
            finding(1, "- Status: security question", "- Asked by: main session"),
            finding(2, "- Status: fixed"),
            finding(3, "- Status: fixed", ANSWER),
            finding(4, severity="minor"),
            "## F5. File outside the plan: a.py\n\n- File: a.py\n- Status: decided by the stage\n\n",
            finding(6, "- Status: technical debt", severity="minor"),
            finding(7, "- Status: technical debt", ANSWER),
            finding(8, "- Status: closed: no path", severity="minor"),
            finding(9, "- Status: closed: accepted by the owner", ANSWER),
        ]))
        with self.subTest("each kind of entry"), mock.patch.dict(os.environ, {"SDD_WORKSPACE_SCRIPT": str(script)}):
            lines = self.close(extra=arguments).stdout.splitlines()
            at_reviews = lines.index(reviews(3, 2, 4, 1, 1))
            self.assertEqual(lines[at_reviews + 1], CLOSED_LINE)
            self.assertGreater(at_reviews, lines.index("Sub-agent outcomes: none in the outcome log"))
            self.assertEqual(lines[-1], decisions(1))
            self.assertEqual(self.line()["reviews"], {"fix_rounds": 3, "fixed": 2, "asked": 4, "recorded": 1, "closed": 1})

    def test_history_lock_makes_close_wait(self):
        self.state.mkdir(parents=True)
        with open(str(self.history_path) + ".lock", "w") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            proc = subprocess.Popen(
                self.command_line("2026-10-19-x", ["--start", START, "--end", END]),
                cwd=self.repo, env=self.env(), stdout=subprocess.PIPE, text=True,
            )
            self.addCleanup(proc.kill)
            time.sleep(1)
            self.assertIsNone(proc.poll())
        proc.communicate(timeout=60)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual([h["name"] for h in self.history()], ["2026-10-19-x"])

    def test_interrupted_write_keeps_file(self):
        self.state.mkdir(parents=True)
        before = json.dumps({"repo": "/elsewhere", "name": "2026-10-01-old", "end": END}) + "\n"
        self.history_path.write_text(before)
        self.write_mark("2026-10-19T09:30:00Z")
        with mock.patch("os.replace", side_effect=OSError("disk full")):
            code, out, _ = self.run_main(extra=["--start", START, "--end", END])
        self.assertEqual(code, 1)
        self.assertEqual(self.history_path.read_text(), before)
        self.assertTrue(self.mark_path().exists())
        self.assertEqual([p.name for p in self.state.glob("*.tmp")], [])

class DeadWeightCommandTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)
        self.config = Path(self.folder) / "config"
        self.work = Path(self.folder) / "work"
        self.work.mkdir()

    def run_tool(self, *args):
        env = {**os.environ, "CLAUDE_CONFIG_DIR": str(self.config), "COLUMNS": "200"}
        return subprocess.run(
            [sys.executable, str(TOOLS / "cycle-stats.py"), *args],
            cwd=self.work, env=env, capture_output=True, text=True, timeout=60,
        )

    def test_report_outside_a_repository(self):
        folder = self.config / "projects" / "p" / "s" / "subagents"
        folder.mkdir(parents=True)
        when = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        row = {"type": "assistant", "timestamp": when, "message": {"id": "m", "content": [
            {"type": "tool_use", "name": "SubagentHandback", "input": {"message": '{"verdict": "approve"}'}}]}}
        (folder / "agent-a.jsonl").write_text(json.dumps(row) + "\n")
        (folder / "agent-a.meta.json").write_text(json.dumps({"agentType": "task-reviewer"}))
        done = self.run_tool("dead-weight")
        self.assertEqual(done.returncode, 0)
        self.assertEqual(done.stderr, "Counting the session logs of all projects...\n")
        self.assertTrue(done.stdout.startswith("dead weight, last 30 days ("))
        self.assertIn("task-reviewer", done.stdout)
