from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from tests.helpers import TOOLS

sys.path.insert(0, str(TOOLS))
import _dead_weight as dw  # noqa: E402

NOW = datetime(2026, 12, 1, 12, 0).timestamp()
DAY = 86400
TYPES = {"task-reviewer", "re-reviewer", "spec-ux-reviewer", "spec-logic-reviewer"}


def at(days_ago):
    when = datetime.fromtimestamp(NOW - days_ago * DAY, timezone.utc)
    return when.strftime("%Y-%m-%dT%H:%M:%SZ")


def assistant(days_ago, content, msg_id="m"):
    return {"type": "assistant", "timestamp": at(days_ago), "message": {"id": msg_id, "content": content}}


def handback(msg):
    return {"type": "tool_use", "name": "SubagentHandback", "input": {"message": msg}}


def text(t):
    return {"type": "text", "text": t}


def write(content):
    return {"type": "tool_use", "name": "Write", "input": {"file_path": "r.md", "content": content}}


def refusal(days_ago, content, is_error=True):
    block = {"type": "tool_result", "is_error": is_error, "content": content}
    return {"type": "user", "timestamp": at(days_ago), "message": {"content": [block]}}


def with_times(events):
    return [(NOW, event) for event in events]


def agent(config, agent_type, rows, agent_id):
    folder = Path(config) / "projects" / "p" / "s" / "subagents"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"agent-{agent_id}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    if agent_type is not None:
        (folder / f"agent-{agent_id}.meta.json").write_text(json.dumps({"agentType": agent_type}))


class HooksTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)

    def read(self, content):
        path = Path(self.folder) / "config.json"
        path.write_text(content if isinstance(content, str) else json.dumps(content))
        return dw.read_hooks(str(path))

    def test_hook_name_variants(self):
        cases = [
            ("python3 /h/.claude/hooks/bash_guard.py", "bash_guard"),
            ("bash '/h/.claude/hooks/gate_guard.sh'", "gate_guard"),
            ("python3 /h/.claude/tools/deferred.py remind", "deferred"),
            ("rtk hook claude", "rtk"),
            ("bash '/h/my hooks/keep.sh'", "keep"),
            ('python3 "/h/x/report_gate.py"', "report_gate"),
            ("/h/run.sh --x", "run"),
            ("node /h/x.mjs", "node"),
            ("python3 '/h/a_guard.py", "a_guard"),
        ]
        for command, expected in cases:
            with self.subTest(command=command):
                self.assertEqual(dw.hook_name(command), expected)

    def test_read_hooks_sorts_the_settings(self):
        def entry(matcher, *commands):
            return {"matcher": matcher, "hooks": [{"type": "command", "command": c} for c in commands]}

        settings = {"hooks": {
            "PreToolUse": [
                entry("Bash", "rtk hook claude"),
                entry("Edit", "python3 /h/focus_guard.py", "python3 /h/config_gate.py"),
                entry("Bash", "python3 /h/bash_guard.py"),
                entry("Agent", "python3 /h/agent_guard.py"),
                entry("SubagentHandback", "python3 /h/report_gate.py"),
                entry("Write", "python3 /h/config_gate.py"),
                entry("X", "bash '/h/pre.sh'"),
            ],
            "Stop": [entry("", "bash '/h/gate_guard.sh'", "python3 /h/deferred.py remind")],
            "PostToolUse": [entry("Bash", "python3 /h/bash_guard.py")],
            "SessionStart": [entry("", "python3 /h/workflow_context.py")],
        }}
        expected = dw.Hooks(
            guards=["agent_guard", "bash_guard", "config_gate", "focus_guard", "report_gate"],
            stop=["deferred", "gate_guard"],
            no_python=["pre", "rtk"],
        )
        self.assertEqual(self.read(settings), expected)

    def test_unreadable_settings(self):
        self.assertIsNone(dw.read_hooks(str(Path(self.folder) / "missing.json")))
        self.assertIsNone(self.read("{not json"))
        self.assertIsNone(self.read("[]"))

    def test_malformed_parts_are_skipped(self):
        malformed = {"hooks": {
            "PreToolUse": [
                {"hooks": [{"type": "prompt", "prompt": "x"}, "str", {"command": 5}]},
                "bad",
                {"matcher": "Bash"},
            ],
            "Stop": {"x": 1},
        }}
        for settings in (malformed, {"hooks": []}, {}):
            with self.subTest(settings=settings):
                self.assertEqual(self.read(settings), dw.Hooks([], [], []))


class VerdictTest(unittest.TestCase):
    def test_json_reports(self):
        cases = [
            ('{"verdict": "approve"}', dw.APPROVE),
            ('{"verdict": "changes_requested", "findings": []}', dw.CHANGES),
            ('{"verdict": "blocked"}', dw.CHANGES),
            ('{"verdict": "maybe"}', None),
            ('{"findings": []}', None),
            ("[1]", None),
            ("not json", None),
            (None, None),
        ]
        for report, expected in cases:
            with self.subTest(report=report):
                self.assertEqual(dw.verdict("task-reviewer", report), expected)

    def test_logic_review_lines(self):
        cases = [
            ("Findings\n\nVerdict: Approve", dw.APPROVE),
            ("x\nVerdict: Approve  \n\n", dw.APPROVE),
            ("Verdict: Approve with fixes", dw.CHANGES),
            ("a\nVerdict: Revise\n", dw.CHANGES),
            ("Verdict: Approve\nmore text", None),
            ("Verdict: Maybe", None),
        ]
        for report, expected in cases:
            with self.subTest(report=report):
                self.assertEqual(dw.verdict("spec-logic-reviewer", report), expected)

    def test_ux_findings(self):
        cases = [
            ("# R\n\n## Findings\n| # | Finding |\n|---|---|\n| 1 | x |\n\n## Notes\n", dw.CHANGES),
            ("## Findings\n| # | Finding |\n|---|---|\n\n## Notes\n| a | b |\n|---|---|\n| 1 | 2 |\n", dw.APPROVE),
            ("## Findings\nNo findings.\n", dw.APPROVE),
            ("Report: done", None),
            ('{"verdict": "approve"}', None),
        ]
        for report, expected in cases:
            with self.subTest(report=report):
                self.assertEqual(dw.verdict("spec-ux-reviewer", report), expected)


class ReportTextTest(unittest.TestCase):
    def test_last_handback_wins(self):
        events = with_times([
            assistant(3, [handback("first")]),
            assistant(2, [text("x")]),
            assistant(1, [handback("second")]),
            assistant(1, [text("closing")]),
        ])
        self.assertEqual(dw.report_text("task-reviewer", events), "second")

    def test_falls_back_to_last_assistant_message(self):
        events = with_times([
            assistant(3, [text("a")], "m1"),
            assistant(2, [text("b")], "m2"),
            assistant(1, [text("c")], "m2"),
        ])
        self.assertEqual(dw.report_text("task-reviewer", events), "b\nc")
        self.assertIsNone(dw.report_text("task-reviewer", with_times([refusal(1, "x")])))

    def test_ux_uses_the_findings_write(self):
        findings = "## Findings\n| # |\n|---|\n| 1 |\n"
        events = with_times([
            assistant(3, [write(findings)]),
            assistant(2, [write("draft")]),
            assistant(1, [handback("Report: x")]),
        ])
        self.assertEqual(dw.report_text("spec-ux-reviewer", events), findings)
        self.assertEqual(dw.report_text("spec-ux-reviewer", events[1:]), "Report: x")


class ScanTest(unittest.TestCase):
    def setUp(self):
        self.config = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.config, ignore_errors=True)

    def scan(self, types=TYPES, names=()):
        return dw.scan(self.config, types, names, NOW - 30 * DAY, NOW)

    def test_reviewer_runs_in_the_window(self):
        approve = '{"verdict": "approve"}'
        agent(self.config, "task-reviewer", [assistant(2, [handback('{"verdict": "changes_requested"}')])], "a1")
        agent(self.config, "task-reviewer", [assistant(3, [handback(approve)])], "a2")
        agent(self.config, "task-reviewer", [assistant(40, [handback(approve)])], "a3")
        agent(self.config, "task-reviewer", [assistant(31, [text("start")]), assistant(1, [text("working")])], "a4")
        agent(self.config, "re-reviewer", [refusal(1, "x")], "a5")
        agent(self.config, "implementer", [assistant(1, [handback(approve)])], "a6")
        agent(self.config, None, [assistant(1, [handback(approve)])], "a7")
        agent(self.config, "task-reviewer", [assistant(1, [handback(approve)])], "a8")
        meta = Path(self.config) / "projects" / "p" / "s" / "subagents" / "agent-a8.meta.json"
        meta.write_text("{not json")
        result = self.scan()
        self.assertEqual(result.reviewers["task-reviewer"], dw.ReviewerCounts(runs=3, changes=1, unreadable=1))
        self.assertEqual(result.reviewers["re-reviewer"], dw.ReviewerCounts())
        self.assertEqual(set(result.reviewers), TYPES)

    def test_refusals_in_main_and_agent_transcripts(self):
        rows = [
            refusal(1, "PreToolUse:Agent hook error: agent_guard: no"),
            refusal(2, "PreToolUse:Bash hook error: bash_guard: no"),
            refusal(40, "PreToolUse:Bash hook error: bash_guard: old"),
            refusal(1, "PreToolUse:Bash hook error: bash_guard: x", is_error=False),
            refusal(1, "PostToolUse:Bash hook error: bash_guard: x"),
            refusal(1, [text("PreToolUse:Agent hook error: agent_guard: y")]),
        ]
        main = Path(self.config) / "projects" / "p" / "s.jsonl"
        main.parent.mkdir(parents=True)
        main.write_text("".join(json.dumps(r) + "\n" for r in rows))
        agent(self.config, "implementer", [refusal(3, "PreToolUse:Bash hook error: bash_guard: z")], "b1")
        result = self.scan(names=["agent_guard", "bash_guard", "config_gate"])
        self.assertEqual(result.refusals, {"agent_guard": 2, "bash_guard": 2, "config_gate": 0})

    def test_window_facts_and_damaged_lines(self):
        folder = Path(self.config) / "projects" / "p"
        folder.mkdir(parents=True)
        event = lambda days: json.dumps({"type": "user", "timestamp": at(days)})  # noqa: E731
        (folder / "a.jsonl").write_text(
            "\n".join([event(50), "{not json", "[]", '"x"', event(5), '{"partial'])
        )
        (folder / "b.jsonl").write_text("\n".join([event(45), "{bad"]) + "\n")
        result = self.scan()
        self.assertEqual(result.oldest, NOW - 50 * DAY)
        self.assertEqual(result.events_in_window, 1)
        self.assertEqual(result.skipped_lines, 1)

    def test_no_projects_folder(self):
        result = self.scan()
        self.assertEqual((result.events_in_window, result.oldest, result.skipped_lines), (0, None, 0))

REPORT_TYPES = {"branch-reviewer", "re-reviewer", "spec-logic-reviewer", "spec-ux-reviewer", "task-reviewer"}
CHANGES_REPORT = '{"verdict": "changes_requested"}'
APPROVE_REPORT = '{"verdict": "approve"}'
LEGEND = ("changes: runs that asked for changes; share: changes of the readable runs; "
          "unreadable: runs still in progress or with a report the tool cannot read; "
          "tokens: input, cache and output tokens of all runs; per run: tokens divided by runs")


def settings(config, data):
    Path(config, "settings.json").write_text(json.dumps(data))


def hook_entry(*commands):
    return {"matcher": "", "hooks": [{"type": "command", "command": c} for c in commands]}


class ReportTest(unittest.TestCase):
    def setUp(self):
        self.config = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.config, ignore_errors=True)

    def runs(self, agent_type, total, changes, prefix):
        for number in range(total):
            verdict = CHANGES_REPORT if number < changes else APPROVE_REPORT
            agent(self.config, agent_type, [assistant(2, [handback(verdict)])], f"{prefix}{number}")

    def main_file(self, rows, raw_lines=()):
        path = Path(self.config) / "projects" / "p" / "s.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(r) + "\n" for r in rows) + "".join(f"{x}\n" for x in raw_lines))

    def report(self, types=REPORT_TYPES):
        return dw.report(self.config, types, 30, NOW)

    def test_share_text(self):
        for changes, readable, expected in [(1, 8, "13%"), (2, 3, "67%"), (1, 200, "1%"), (0, 5, "0%"), (0, 0, "-")]:
            with self.subTest(changes=changes, readable=readable):
                self.assertEqual(dw.share_text(changes, readable), expected)

    def test_full_report(self):
        self.runs("branch-reviewer", 10, 1, "b")
        self.runs("re-reviewer", 3, 2, "r")
        agent(self.config, "spec-ux-reviewer", [assistant(2, [handback("Report: x")])], "u0")
        self.runs("task-reviewer", 12, 1, "t")
        usage = {"input_tokens": 1000, "cache_creation_input_tokens": 0,
                 "cache_read_input_tokens": 2_399_000, "output_tokens": 600_000}
        agent(self.config, "branch-reviewer",
              [{"type": "assistant", "timestamp": at(2), "message": {"id": "u", "usage": usage, "content": []}},
               assistant(2, [handback(APPROVE_REPORT)])], "b-cost")
        self.main_file(
            [
                refusal(20, "x"),
                refusal(1, "PreToolUse:Agent hook error: agent_guard: no"),
                refusal(1, "PreToolUse:Agent hook error: agent_guard: no"),
                refusal(1, "PreToolUse:Bash hook error: bash_guard: no"),
            ],
            raw_lines=["{bad"],
        )
        settings(self.config, {"hooks": {
            "PreToolUse": [
                hook_entry("python3 /h/agent_guard.py", "python3 /h/bash_guard.py", "python3 /h/config_gate.py"),
                hook_entry("rtk hook claude"),
            ],
            "Stop": [hook_entry("bash '/h/gate_guard.sh'", "python3 /h/deferred.py remind")],
        }})
        expected = [
            "dead weight, last 30 days (2026-11-01 .. 2026-12-01), all projects, logs kept from 2026-11-11",
            "",
            "reviewer             runs  changes  share  unreadable  tokens  per run",
            "branch-reviewer        11        1     9%           0    3.0M     273k  low yield",
            "re-reviewer             3        2    67%           0    0.0M       0k  few runs",
            "spec-logic-reviewer     0        0      -           0    0.0M        -",
            "spec-ux-reviewer        1        0      -           1    0.0M       0k",
            "task-reviewer          12        1     8%           0    0.0M       0k  low yield",
            LEGEND,
            "",
            "guard        refusals",
            "agent_guard         2",
            "bash_guard          1",
            "config_gate         0  no refusal (ask decisions not counted)",
            "Counts refusals only. An ask decision is not counted.",
            "not counted (Stop hooks: no refusal of theirs is found in the logs): deferred, gate_guard",
            "not counted (runs no Python file, so not a guard): rtk",
            "Skipped damaged log lines: 1",
        ]
        self.assertEqual(self.report(), "\n".join(expected))

    def test_settings_not_readable(self):
        self.runs("task-reviewer", 1, 0, "t")
        lines = self.report({"task-reviewer"}).split("\n")
        index = lines.index(LEGEND)
        self.assertEqual(lines[index + 1:], [
            "",
            f"settings not readable: {self.config}/settings.json. "
            "The file is missing or is not valid JSON; the guard table needs it.",
        ])

    def test_empty_window(self):
        self.main_file([refusal(40, "x")])
        expected = ("dead weight, last 30 days (2026-11-01 .. 2026-12-01), all projects\n"
                    f"No session logs in the last 30 days under {self.config}/projects.")
        self.assertEqual(self.report(), expected)
        empty = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, empty, ignore_errors=True)
        self.assertEqual(dw.report(empty, REPORT_TYPES, 30, NOW), expected.replace(self.config, empty))

    def test_empty_not_counted_lines_are_omitted(self):
        self.main_file([refusal(1, "x")])
        settings(self.config, {"hooks": {"PreToolUse": [hook_entry("python3 /h/bash_guard.py")]}})
        lines = self.report().split("\n")
        self.assertFalse([line for line in lines if line.startswith("not counted")])
        self.assertIn("bash_guard         0  no refusal (ask decisions not counted)", lines)


if __name__ == "__main__":
    unittest.main()
