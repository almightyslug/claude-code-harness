#!/usr/bin/env python3
"""Count the tokens and active hours of a development cycle from Claude Code transcripts."""
from __future__ import annotations

import argparse
import bisect
import fcntl
import importlib.util
import glob
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "hooks"))
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import _sandbox_hint  # noqa: E402

_sandbox_hint.install("cycle-stats.py")
from _paths import main_repo_root, project_root, repo_key  # noqa: E402

import _dead_weight  # noqa: E402
import _transcripts  # noqa: E402
from _findings_log import decision_counts, log_path, read_log, review_counts  # noqa: E402
from _progress import progress  # noqa: E402
from report import workspace_dir  # noqa: E402

GAP_LIMIT_SECONDS = 15 * 60
REVIEWER_TYPES = {
    "task-reviewer", "re-reviewer", "branch-reviewer",
    "plan-reviewer", "proposal-reviewer", "spec-logic-reviewer", "spec-ux-reviewer",
}
DISPATCH_TOOLS = ("Agent", "Task")
HOOK_REFUSAL = "PreToolUse:"
PLAN_SKILLS = {"writing-plans"}
EXECUTION_SKILLS = {"subagent-driven-development", "executing-plans"}
COMMAND_TAG = re.compile(r"<command-name>\s*([^<\s]+)\s*</command-name>")
ROLES = ("orchestrator", "implementers", "reviewers", "other")
STAGES = ("spec", "plan", "execution", "final review")
TASK_HEADING = re.compile(r"^### Task \d+:", re.MULTILINE)
TASK_HEAD = re.compile(r"^task \d+ of \d+: ")
MARK_MAX_AGE_SECONDS = 14 * 24 * 3600
PAST_CYCLES_SHOWN = 5
OUTCOME_LOG = "node-outcomes.jsonl"
BLOCKED_OUTCOMES = ("blocked", "needs_context")
VERDICTS = ("approve", "changes_requested", "blocked")
REASON_APPROX = "counted after the fact"
REASON_HAND_START = "start given by hand"
REASON_OLD_MARK = "start mark older than 14 days"
TIME_FORMAT = "%Y-%m-%d %H:%M"


def folder_key(path: str) -> str:
    """Return the Claude Code transcript folder name of an absolute path."""
    return re.sub(r"[^A-Za-z0-9]", "-", path)


def transcript_folders(root: str, config: str) -> list[str]:
    """Return the transcript folders of the root and its worktrees that exist."""
    paths = [root]
    try:
        out = subprocess.run(
            ["git", "-C", root, "worktree", "list", "--porcelain"],
            capture_output=True, text=True, timeout=10,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        out = ""
    paths += [line[len("worktree "):] for line in out.splitlines() if line.startswith("worktree ")]
    folders = []
    for path in paths:
        folder = os.path.join(config, "projects", folder_key(path))
        if os.path.isdir(folder) and folder not in folders:
            folders.append(folder)
    return folders


def _skill_name(name: str) -> str:
    return name.strip().lstrip("/").rsplit(":", 1)[-1]


def _skills_started(entry: dict) -> list[str]:
    content = (entry.get("message") or {}).get("content")
    if isinstance(content, str):
        content = [{"type": "text", "text": content}]
    names = []
    for block in content if isinstance(content, list) else []:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "tool_use" and block.get("name") == "Skill":
            skill = (block.get("input") or {}).get("skill")
            if isinstance(skill, str):
                names.append(_skill_name(skill))
        elif entry.get("type") == "user" and isinstance(block.get("text"), str):
            names += [_skill_name(m) for m in COMMAND_TAG.findall(block["text"])]
    return names


def _role(agent_type: str | None, is_main: bool) -> str:
    if is_main:
        return "orchestrator"
    if agent_type == "implementer":
        return "implementers"
    if agent_type in REVIEWER_TYPES:
        return "reviewers"
    return "other"


def _read_file(path: str, start: float, end: float) -> tuple[list[tuple[float, dict]], int]:
    """Return the events of a file inside [start, end) and its damaged line count."""
    with open(path, encoding="utf-8", errors="replace") as handle:
        lines = handle.read().split("\n")
    lines.pop()  # a last line without a newline is still being written
    events, damaged = [], 0
    for line in lines:
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            damaged += 1
            continue
        when = _transcripts.parse_time(entry.get("timestamp")) if isinstance(entry, dict) else None
        if when is not None and start <= when < end:
            events.append((when, entry))
    return events, (damaged if events else 0)


def _active_hours(times: list[float]) -> float:
    times = sorted(times)
    gaps = (b - a for a, b in zip(times, times[1:]))
    return sum(g for g in gaps if g < GAP_LIMIT_SECONDS) / 3600


def _summary(tokens: dict[str, int], times: dict[str, list[float]], turns: dict[str, int], names) -> dict:
    return {
        n: {"tokens": tokens.get(n, 0), "hours": _active_hours(times.get(n, [])), "turns": turns.get(n, 0)}
        for n in names
    }


class _Chain:
    """Facts that span the events of the orchestrator files."""

    def __init__(self) -> None:
        self.dispatch_times: dict[object, float] = {}
        self.returned: set[tuple[str, str]] = set()
        self.questions: set[tuple[str, str]] = set()
        self.prompts = {"equal": 0, "contains": 0, "other": 0}

    def scan(self, events: list[tuple[float, dict]]) -> None:
        """Record dispatches, driver outputs and prompt comparisons of the events of one file, in line order.

        A dispatch call that a PreToolUse hook refused started no sub-agent and is not counted.
        """
        task_calls: set[str] = set()
        refused = {block.get("tool_use_id") for _, event in events for block in _transcripts.message_blocks(event)
                   if block.get("type") == "tool_result" and block.get("is_error") is True
                   and _transcripts.result_text(block.get("content")).startswith(HOOK_REFUSAL)} - {None}
        pending: str | None = None
        for when, entry in events:
            message = entry.get("message")
            content = message.get("content") if isinstance(message, dict) else None
            for block in content if isinstance(content, list) else []:
                if not isinstance(block, dict):
                    continue
                kind = block.get("type")
                if kind == "tool_use" and block.get("name") == "Bash":
                    command = (block.get("input") or {}).get("command")
                    if isinstance(command, str) and "stage.py task" in command and block.get("id"):
                        task_calls.add(block["id"])
                elif kind == "tool_result" and block.get("tool_use_id") in task_calls:
                    pending = self._driver_output(_transcripts.result_text(block.get("content")))
                elif kind == "tool_use" and block.get("name") in DISPATCH_TOOLS and block.get("id") not in refused:
                    pending = self._dispatch(block, when, pending)

    def _driver_output(self, text: str) -> str | None:
        lines = text.split("\n")
        head = next((line for line in lines if TASK_HEAD.match(line)), "")
        for line in lines:
            if line.startswith("message: Your report was returned"):
                self.returned.add((head, line))
        causes = [line for line in lines if line.startswith("cause: ")]
        if "action: ask" in lines and causes:
            self.questions.add((head, causes[0]))
        prompts = [line for line in lines if line.startswith("prompt: ")]
        return prompts[-1][len("prompt: "):].strip() if prompts else None

    def _dispatch(self, block: dict, when: float, pending: str | None) -> str | None:
        key = block.get("id") or object()
        seen = key in self.dispatch_times
        self.dispatch_times[key] = min(when, self.dispatch_times.get(key, when))
        if seen or pending is None:
            return None
        sent = (block.get("input") or {}).get("prompt")
        sent = sent if isinstance(sent, str) else ""
        if sent.strip() == pending:
            self.prompts["equal"] += 1
        elif pending in sent:
            self.prompts["contains"] += 1
        else:
            self.prompts["other"] += 1
        return None


def count(folders: list[str], start: float, end: float, final_review_start: float | None = None) -> dict:
    """Count tokens and active hours of the transcripts inside the window [start, end).

    A given final_review_start is the start of the final review stage; else the first branch-reviewer event is.
    """
    files = []
    for folder in folders:
        files += [(p, None, True) for p in sorted(glob.glob(os.path.join(folder, "*.jsonl")))]
        for path in sorted(glob.glob(os.path.join(folder, "*", "subagents", "agent-*.jsonl"))):
            files.append((path, _transcripts.agent_type(path), False))

    times: list[float] = []
    role_times: dict[str, list[float]] = {}
    skill_starts: list[tuple[float, str]] = []
    first_implementer: list[float] = []
    first_final_review: list[float] = []
    best: dict[object, tuple[int, float, str, dict]] = {}
    skipped = 0
    chain = _Chain()

    for path, agent_type, is_main in files:
        events, damaged = _read_file(path, start, end)
        skipped += damaged
        role = _role(agent_type, is_main)
        if events and agent_type == "implementer":
            first_implementer.append(min(w for w, _ in events))
        if events and agent_type == "branch-reviewer":
            first_final_review.append(min(w for w, _ in events))
        if is_main:
            chain.scan(events)
        for when, entry in events:
            times.append(when)
            role_times.setdefault(role, []).append(when)
            if is_main:
                skill_starts += [(when, name) for name in _skills_started(entry)]
            message = entry.get("message")
            use = message.get("usage") if isinstance(message, dict) else None
            if not isinstance(use, dict):
                continue
            key = message.get("id") or object()
            output = use.get("output_tokens") or 0
            if key not in best or output > best[key][0]:
                best[key] = (output, when, role, use)

    if final_review_start is not None:
        first_final_review = [final_review_start]
    boundaries = _stage_starts(start, skill_starts, first_implementer, first_final_review)
    stage_times: dict[str, list[float]] = {}
    for when in times:
        stage_times.setdefault(_stage_of(boundaries, when), []).append(when)

    totals = {"input": 0, "cache_write": 0, "cache_read": 0, "output": 0}
    role_tokens: dict[str, int] = {}
    stage_tokens: dict[str, int] = {}
    role_turns: dict[str, int] = {}
    stage_turns: dict[str, int] = {}
    orchestrator_turns = dict.fromkeys(STAGES, 0)
    peak_context: dict[str, int] = {}
    dispatches: dict[str, int] = {}
    for when in chain.dispatch_times.values():
        stage = _stage_of(boundaries, when)
        dispatches[stage] = dispatches.get(stage, 0) + 1
    for key, (_, when, role, use) in best.items():
        parts = {
            "input": use.get("input_tokens") or 0,
            "cache_write": use.get("cache_creation_input_tokens") or 0,
            "cache_read": use.get("cache_read_input_tokens") or 0,
            "output": use.get("output_tokens") or 0,
        }
        for name, value in parts.items():
            totals[name] += value
        role_tokens[role] = role_tokens.get(role, 0) + sum(parts.values())
        stage = _stage_of(boundaries, when)
        stage_tokens[stage] = stage_tokens.get(stage, 0) + sum(parts.values())
        if isinstance(key, str):
            role_turns[role] = role_turns.get(role, 0) + 1
            stage_turns[stage] = stage_turns.get(stage, 0) + 1
            if role == "orchestrator":
                orchestrator_turns[stage] += 1
        if role == "orchestrator":
            context = parts["input"] + parts["cache_write"] + parts["cache_read"]
            peak_context[stage] = max(peak_context.get(stage, 0), context)

    return {
        "hours": _active_hours(times),
        "tokens": totals,
        "roles": _summary(role_tokens, role_times, role_turns, ROLES),
        "stages": _summary(stage_tokens, stage_times, stage_turns, [n for n, _ in boundaries]),
        "orchestrator_turns": orchestrator_turns,
        "peak_context": peak_context,
        "dispatches": dispatches,
        "returned_reports": len(chain.returned),
        "block_questions": len(chain.questions),
        "prompts": chain.prompts,
        "skipped_lines": skipped,
        "events": len(times),
        "usage_total": sum(totals.values()),
    }


def _final_review_start(root: str, name: str) -> float | None:
    path = os.path.join(root, ".superpowers", "stages", name, "final-review.json")
    try:
        with open(path, encoding="utf-8") as handle:
            started = json.load(handle).get("started")
    except (OSError, ValueError, AttributeError):
        return None
    return _transcripts.parse_time(started) if isinstance(started, str) else None


def _stage_starts(start, skill_starts, first_implementer, first_final_review) -> list[tuple[str, float]]:
    """Return the found stages with their start times, in stage order."""
    candidates = {
        "plan": [w for w, n in skill_starts if n in PLAN_SKILLS],
        "execution": [w for w, n in skill_starts if n in EXECUTION_SKILLS] + first_implementer,
        "final review": first_final_review,
    }
    found = [("spec", start)]
    for stage in STAGES[1:]:
        valid = [w for w in candidates[stage] if w >= found[-1][1]]
        if valid:
            found.append((stage, min(valid)))
    return found


def _stage_of(boundaries: list[tuple[str, float]], when: float) -> str:
    index = bisect.bisect_right([w for _, w in boundaries], when) - 1
    return boundaries[index][0]


def _state_dir() -> str:
    return os.path.join(os.path.expanduser("~"), ".claude", "state")


def _config_dir() -> str:
    return os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")


def _iso(when: float) -> str:
    return datetime.fromtimestamp(when, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _local(when: float) -> str:
    return datetime.fromtimestamp(when).strftime(TIME_FORMAT)


def _time_arg(text: str) -> float:
    when = _transcripts.parse_time(text)
    if when is None:
        raise argparse.ArgumentTypeError(f"not an ISO 8601 time: {text}")
    return when


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="cycle-stats.py")
    commands = parser.add_subparsers(dest="command", required=True)
    close = commands.add_parser("close", help="count a cycle and write it to the history")
    close.add_argument("--plan", required=True)
    close.add_argument("--start", type=_time_arg)
    close.add_argument("--end", type=_time_arg)
    close.add_argument("--approx", action="store_true")
    dead_weight = commands.add_parser("dead-weight", help="print reviewer yield and guard refusals of all projects")
    dead_weight.add_argument("--days", default="30", help="number of days back from now, default 30")
    return parser.parse_args(argv)


def _json_object(text: str) -> dict | None:
    try:
        value = json.loads(text)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def _read_history(path: str) -> list[str]:
    try:
        with open(path, encoding="utf-8") as handle:
            return [line for line in handle.read().split("\n") if line.strip()]
    except FileNotFoundError:
        return []


def _outcomes(path: str, root: str, name: str) -> list[dict]:
    """Return the report counts per agent and model of the outcome log rows of one cycle."""
    counts: dict[tuple[str, str], dict] = {}
    for row in map(_json_object, _read_history(path)):
        if not row or row.get("repo") != root or row.get("cycle") != name:
            continue
        agent, model, outcome = str(row.get("agent")), str(row.get("model")), row.get("outcome")
        item = counts.setdefault((agent, model), {"agent": agent, "model": model, "reports": 0, "returned": 0,
                                                   "blocked": 0, "approved": 0, "verdicts": 0})
        item["reports"] += 1
        item["returned"] += outcome == "returned"
        item["blocked"] += outcome in BLOCKED_OUTCOMES
        item["approved"] += outcome == "approve"
        item["verdicts"] += agent != "implementer" and outcome in VERDICTS
    return [counts[key] for key in sorted(counts)]


def _same_cycle(entry: dict | None, root: str, name: str) -> bool:
    return entry is not None and entry.get("repo") == root and entry.get("name") == name


def _read_mark(path: str) -> float | None:
    try:
        with open(path, encoding="utf-8") as handle:
            value = json.load(handle).get("start")
    except (OSError, ValueError, AttributeError):
        return None
    return _transcripts.parse_time(value)


def _write_history(path: str, root: str, record: dict) -> list[dict]:
    """Replace or append the cycle line under the history lock; return the other cycles of the repository."""
    state = os.path.dirname(path)
    with open(path + ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        lines, replaced = [], False
        for raw in _read_history(path):
            if _same_cycle(_json_object(raw), root, record["name"]):
                if not replaced:
                    lines.append(json.dumps(record, ensure_ascii=False))
                    replaced = True
                continue
            lines.append(raw)
        if not replaced:
            lines.append(json.dumps(record, ensure_ascii=False))
        fd, temp = tempfile.mkstemp(dir=state, prefix="cycles.jsonl.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write("\n".join(lines) + "\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp, path)
        except BaseException:
            if os.path.exists(temp):
                os.unlink(temp)
            raise
    entries = [_json_object(raw) for raw in lines]
    return [e for e in entries if e and e.get("repo") == root and e.get("name") != record["name"]]


def _millions(tokens: int) -> str:
    value = tokens / 1_000_000
    return f"{value:.1f}" if value < 10 else f"{value:.0f}"


def _share(part: int, total: int) -> str:
    return f"{part * 100 / total:.0f}%"


def _short_name(name: str) -> str:
    return re.sub(r"^\d{4}-\d{2}-\d{2}-", "", name)


def _table(rows: list, left: int = 1) -> list[str]:
    """Return aligned lines; a row is a list of cells or a (first cell, note) tuple that spans the other columns."""
    cells = [row for row in rows if isinstance(row, list)]
    widths = [max(len(row[i]) for row in cells) for i in range(len(cells[0]))]
    widths[0] = max(len(row[0]) for row in rows)
    lines = []
    for row in rows:
        if isinstance(row, tuple):
            lines.append(f"{row[0]:<{widths[0]}}  {row[1]}")
            continue
        parts = [cell.ljust(width) if i < left else cell.rjust(width)
                 for i, (cell, width) in enumerate(zip(row, widths))]
        lines.append("  ".join(parts).rstrip())
    return lines


def _thousands(tokens: object) -> str:
    return f"{tokens // 1000:,} k" if isinstance(tokens, int) and not isinstance(tokens, bool) else "-"


def _stage_table(record: dict, result: dict, total: int) -> list[str]:
    rows: list = [["Stage", "Tokens", "Hours", "Turns", "Peak context", "Dispatches"]]
    found = None
    for name in STAGES:
        item = result["stages"].get(name)
        if not item:
            rows.append((name, f"start not found, counted in {found}"))
            continue
        found = name
        rows.append([
            name, _share(item["tokens"], total), f"{item['hours']:.1f}", str(record["orchestrator_turns"][name]),
            _thousands(record["peak_context"].get(name)), str(record["dispatches"].get(name, 0)),
        ])
    return _table(rows)


def _role_table(result: dict, total: int) -> list[str]:
    rows: list = [["Role", "Tokens", "Hours"]]
    rows += [
        [name, _share(item["tokens"], total), f"{item['hours']:.1f}"]
        for name, item in result["roles"].items()
        if item["tokens"] or item["hours"]
    ]
    return _table(rows) + ["Roles run in parallel, so their hours overlap."]


def _per_task_line(record: dict) -> list[str]:
    tasks = record["tasks"]
    if not tasks:
        return []
    turns = sum(record["orchestrator_turns"][name] for name in STAGES[1:])
    parts = [f"{turns / tasks:.1f} orchestrator turns after the spec", f"{record['hours'] / tasks:.2f} h"]
    if "execution" in record["stages"]:
        parts.append(f"{record['dispatches'].get('execution', 0) / tasks:.1f} sub-agent dispatches")
    return [f"Per plan task ({tasks} tasks): " + ", ".join(parts)]


def _chain_lines(record: dict) -> list[str]:
    """Return the summary lines of the returned reports, the owner questions and the prompt comparison."""
    prompts = record["prompts"]
    compared = sum(prompts.values())
    if compared:
        issued = (
            f"Sub-agent prompts after a driver prompt: {compared} of {sum(record['dispatches'].values())} dispatches; "
            f"equal {prompts['equal']}, contain the issued text {prompts['contains']}, other {prompts['other']}"
        )
    else:
        issued = "Sub-agent prompts after a driver prompt: none"
    return [
        f"Returned reports: {record['returned_reports']}",
        f"Owner questions on blocked tasks and failed checks: {record['block_questions']}",
        issued,
    ]


def _outcome_table(record: dict) -> list[str]:
    outcomes = record["outcomes"]
    if not outcomes:
        return ["Sub-agent outcomes: none in the outcome log"]
    rows: list = [["Agent", "Model", "Reports", "Returned", "Blocked", "Approved"]]
    for item in outcomes:
        approved = _share(item["approved"], item["verdicts"]) if item["verdicts"] else "-"
        rows.append([item["agent"], item["model"], str(item["reports"]), _share(item["returned"], item["reports"]),
                     _share(item["blocked"], item["reports"]), approved])
    return ["Sub-agent outcomes:"] + _table(rows, left=2)


def _review_lines(reviews: dict[str, int], log: Path) -> list[str]:
    lines = [f"Reviews: {reviews['fix_rounds']} fix rounds, {reviews['fixed']} dangerous findings fixed, "
             f"{reviews['asked']} findings asked to you, {reviews['recorded']} recorded without a question, "
             f"{reviews['closed']} closed with proof."]
    if reviews["closed"]:
        lines.append(f"The closed findings and their proofs are in {log}, until the worktree of this cycle is deleted.")
    return lines


def _chain_cells(entry: dict) -> list[str]:
    """Return the chain cells of a past history line, or dashes when the line has no usable chain fields."""
    try:
        peaks, dispatches, prompts, tasks = entry["peak_context"], entry["dispatches"], entry["prompts"], entry["tasks"]
        per_task = f"{dispatches['execution'] / tasks:.1f}" if tasks and "execution" in dispatches else "-"
        return [
            _thousands(peaks.get("execution")), per_task, f"{entry['returned_reports']:d}",
            f"{entry['block_questions']:d}", f"{prompts['equal']:d} of {sum(prompts.values())}",
        ]
    except (KeyError, TypeError, ValueError, AttributeError, ZeroDivisionError):
        return ["-"] * 5


def _past_row(entry: dict) -> tuple[float, list[str]] | None:
    try:
        end = _transcripts.parse_time(entry["end"])
        tokens = sum(entry["tokens"].values())
        hours = float(entry["hours"])
        if end is None:
            return None
        row = [_local(end)[:10], _short_name(entry["name"]), f"{_millions(tokens)} M", f"{hours:.1f}"]
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
    return end, row + _chain_cells(entry) + ["approximate" if entry.get("approx") else ""]


def _past_table(others: list[dict]) -> list[str]:
    rows = sorted((r for r in map(_past_row, others) if r), key=lambda r: r[0], reverse=True)[:PAST_CYCLES_SHOWN]
    if not rows:
        return ["No past cycles of this repository."]
    header = ["Date", "Cycle", "Tokens", "Hours", "Exec peak", "Dispatches/task", "Returned", "Questions",
              "Equal prompts", ""]
    table = _table([header] + [row for _, row in rows], left=2)
    return ["Past cycles of this repository:"] + table


def _golden_lines() -> list[str]:
    path = os.path.join(os.path.dirname(os.path.realpath(__file__)), "golden.py")
    spec = importlib.util.spec_from_file_location("golden", path)
    golden = importlib.util.module_from_spec(spec)
    sys.modules["golden"] = golden
    spec.loader.exec_module(golden)
    return golden.summary_lines(golden.read_log())


def _summary_text(record: dict, result: dict, others: list[dict], start: float, end: float, log: Path) -> str:
    total = result["usage_total"]
    first = f"Cycle {_short_name(record['name'])}: {_local(start)} - {_local(end)}"
    if record["approx"]:
        first += f" (approximate: {record['approx_reason']})"
    lines = [
        first,
        f"Total: {_millions(total)} M tokens, {result['hours']:.1f} h of active work",
        "",
        *_stage_table(record, result, total),
        "",
        *_role_table(result, total),
        "",
        *_per_task_line(record),
        *_chain_lines(record),
        "",
        *_outcome_table(record),
        "",
        *_review_lines(record["reviews"], log),
        "",
        *_golden_lines(),
        "",
        *_past_table(others),
    ]
    if result["skipped_lines"]:
        lines.append(f"Skipped damaged log lines: {result['skipped_lines']}")
    return "\n".join(lines)


def _record_entry(item: dict) -> dict:
    return {"tokens": item["tokens"], "hours": round(item["hours"], 4), "turns": item["turns"]}


def _count_tasks(plan_path: str) -> int:
    try:
        with open(plan_path, encoding="utf-8") as handle:
            return len(TASK_HEADING.findall(handle.read()))
    except (OSError, ValueError):
        return 0


def _plan_log(plan: str) -> tuple[Path, str]:
    """Return the path of the findings log, relative to the repository, and its text."""
    top = project_root(os.getcwd())
    log = log_path(top, plan)
    return log.relative_to(top), read_log(str(log))[0]


def _reviews(plan: str, log_text: str) -> dict[str, int]:
    workspace = workspace_dir(plan)
    fixed, asked, recorded, closed = review_counts(log_text)
    return {"fix_rounds": len(list(Path(workspace).glob("*fix-round*.md"))) if workspace else 0,
            "fixed": fixed, "asked": asked, "recorded": recorded, "closed": closed}


def _close(args: argparse.Namespace, root: str) -> int:
    now = float(int(time.time()))
    state = _state_dir()
    name = os.path.basename(args.plan)
    if name.endswith(".md"):
        name = name[:-3]
    history = os.path.join(state, "cycles.jsonl")
    mark = os.path.join(state, "cycles", "open", repo_key(root) + ".json")

    existing = next(
        (e for e in map(_json_object, _read_history(history)) if _same_cycle(e, root, name)), None
    )
    existing_start = _transcripts.parse_time(existing.get("start")) if existing else None
    existing_end = _transcripts.parse_time(existing.get("end")) if existing else None
    if args.start is not None:
        start, source = args.start, "argument"
    elif existing_start is not None:
        start, source = existing_start, "history"
    elif (mark_start := _read_mark(mark)) is not None:
        start, source = mark_start, "mark"
    else:
        print("The start of the cycle is not recorded. Give the time of the first brainstorming call of this cycle: "
              "--start <ISO 8601 time>.")
        return 1

    if args.end is not None:
        end = args.end
    elif source == "history" and existing_end is not None:
        end = existing_end
    else:
        end = now
    if end <= start:
        print(f"The end of the cycle ({_local(end)}) is not later than its start ({_local(start)}). Check --start and --end.")
        return 1

    reason = ""
    if args.approx:
        reason = REASON_APPROX
    elif source == "argument":
        reason = REASON_HAND_START
    elif source == "mark" and end - start > MARK_MAX_AGE_SECONDS:
        reason = REASON_OLD_MARK
    approx = bool(reason)
    if source == "history" and existing.get("approx") is True:
        approx = True
        reason = reason or str(existing.get("approx_reason") or "")

    with progress("Counting the session logs..."):
        result = count(
            transcript_folders(root, _config_dir()), start, end, _final_review_start(root, name)
        )
    if not result["events"] or not result["usage_total"]:
        print(f"No session logs of this repository in the time of the cycle ({_local(start)} - {_local(end)}). "
              "Check --start and --end.")
        return 1

    log, log_text = _plan_log(args.plan)
    record = {
        "repo": root, "name": name, "start": _iso(start), "end": _iso(end),
        "approx": approx, "approx_reason": reason, "hours": round(result["hours"], 4),
        "tokens": result["tokens"],
        "roles": {k: _record_entry(v) for k, v in result["roles"].items()},
        "stages": {k: _record_entry(v) for k, v in result["stages"].items()},
        "orchestrator_turns": result["orchestrator_turns"],
        "tasks": _count_tasks(args.plan),
        "peak_context": result["peak_context"],
        "dispatches": result["dispatches"],
        "returned_reports": result["returned_reports"],
        "block_questions": result["block_questions"],
        "prompts": result["prompts"],
        "outcomes": _outcomes(os.path.join(state, OUTCOME_LOG), root, name),
        "skipped_lines": result["skipped_lines"],
        "reviews": _reviews(args.plan, log_text),
    }
    try:
        others = _write_history(history, root, record)
    except OSError as exc:
        print(f"Could not write the cycle history ({exc}). Run the command again.")
        return 1

    mark_start = _read_mark(mark)
    if mark_start is not None and start <= mark_start < end:
        try:
            os.unlink(mark)
        except FileNotFoundError:
            pass
    print(_summary_text(record, result, others, start, end, log))
    return 0


def _decisions_line(plan: str) -> str:
    log, text = _plan_log(plan)
    files, questions = decision_counts(text)
    return (f"The stage made {files + questions} decisions without you: {files} files and {questions} questions. "
            f"The full record is in {log}, until the worktree of this cycle is deleted.")


def _dead_weight_command(args: argparse.Namespace) -> int:
    if not re.fullmatch(r"[0-9]+", args.days) or int(args.days) == 0:
        print("--days needs a whole number above 0, for example --days 30.", file=sys.stderr)
        return 2
    print("Counting the session logs of all projects...", file=sys.stderr)
    print(_dead_weight.report(_config_dir(), REVIEWER_TYPES, int(args.days), time.time()))
    return 0


def main(argv: list[str]) -> int:
    """Run the command line; return the exit code."""
    try:
        args = _parse_args(argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2
    if args.command == "dead-weight":
        return _dead_weight_command(args)
    root = main_repo_root(os.getcwd())
    if root is None:
        print("The current folder is not in a git repository. Run the command inside a repository.")
        return 1
    lock_path = os.path.join(_state_dir(), "cycles", f"run-{repo_key(root)}.lock")
    os.makedirs(os.path.dirname(lock_path), exist_ok=True)
    with open(lock_path, "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            print("Another run already counts the cycle summary. Run the command again after it ends.")
            code = 1
        else:
            code = _close(args, root)
    print(_decisions_line(args.plan))
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
