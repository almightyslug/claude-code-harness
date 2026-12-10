"""Count reviewer runs, reviewer verdicts and guard refusals in Claude Code transcripts."""
from __future__ import annotations

import glob
import json
import os
import re
import shlex
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

CHANGES = "changes"
APPROVE = "approve"
UX_TYPE = "spec-ux-reviewer"
FINDINGS_HEADING = "## Findings"
SEPARATOR_LINE = re.compile(r"\|[\s:|-]*")
VERDICT_LINE = re.compile(r"Verdict: (.+)")
JSON_VERDICTS = {"approve": APPROVE, "changes_requested": CHANGES, "blocked": CHANGES}
LINE_VERDICTS = {"Approve": APPROVE, "Approve with fixes": CHANGES, "Revise": CHANGES}

SCRIPT_SUFFIXES = (".py", ".sh")

Event = dict[str, Any]
TimedEvent = tuple[float | None, Event]


@dataclass
class ReviewerCounts:
    runs: int = 0
    changes: int = 0
    unreadable: int = 0


@dataclass
class ScanResult:
    reviewers: dict[str, ReviewerCounts] = field(default_factory=dict)
    refusals: dict[str, int] = field(default_factory=dict)
    events_in_window: int = 0
    oldest: float | None = None
    skipped_lines: int = 0


@dataclass(frozen=True)
class Hooks:
    guards: list[str]
    stop: list[str]
    no_python: list[str]


def _words(command: str) -> list[str]:
    try:
        return shlex.split(command)
    except ValueError:
        return [word.replace("'", "").replace('"', "") for word in command.split()]


def _key_word(words: list[str]) -> str:
    return next((w for w in words if w.endswith(SCRIPT_SUFFIXES)), words[0] if words else "")


def hook_name(command: str) -> str:
    """Return the script name of a hook command without folder and extension."""
    return os.path.splitext(os.path.basename(_key_word(_words(command))))[0]


def _commands(entries: Any) -> list[str]:
    if not isinstance(entries, list):
        return []
    commands: list[str] = []
    for entry in entries:
        hooks = entry.get("hooks") if isinstance(entry, dict) else None
        for hook in hooks if isinstance(hooks, list) else []:
            if isinstance(hook, dict) and isinstance(hook.get("command"), str):
                commands.append(hook["command"])
    return commands


def read_hooks(settings_path: str) -> Hooks | None:
    """Return the PreToolUse guards, the Stop hooks and the other PreToolUse hooks; None when unreadable."""
    try:
        with open(settings_path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    events = data.get("hooks")
    events = events if isinstance(events, dict) else {}
    guards: set[str] = set()
    no_python: set[str] = set()
    for command in _commands(events.get("PreToolUse")):
        is_guard = _key_word(_words(command)).endswith(".py")
        (guards if is_guard else no_python).add(hook_name(command))
    stop = {hook_name(command) for command in _commands(events.get("Stop"))}
    return Hooks(sorted(guards), sorted(stop), sorted(no_python))


def _blocks(event: Event) -> list[Event]:
    message = event.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, list):
        return []
    return [block for block in content if isinstance(block, dict)]


def _message_id(event: Event) -> Any:
    message = event.get("message")
    return message.get("id") if isinstance(message, dict) else None


def _has_findings_heading(content: Any) -> bool:
    return isinstance(content, str) and any(line.rstrip() == FINDINGS_HEADING for line in content.splitlines())


def report_text(agent_type: str, events: list[TimedEvent]) -> str | None:
    """Return the report of a reviewer run: its findings file, its hand-back or its last message."""
    tool_uses = [b for _, e in events for b in _blocks(e) if b.get("type") == "tool_use"]
    inputs = [b.get("input") if isinstance(b.get("input"), dict) else {} for b in tool_uses]
    if agent_type == UX_TYPE:
        writes = [i["content"] for b, i in zip(tool_uses, inputs)
                  if b.get("name") == "Write" and _has_findings_heading(i.get("content"))]
        if writes:
            return str(writes[-1])
    handbacks = [i["message"] for b, i in zip(tool_uses, inputs)
                 if b.get("name") == "SubagentHandback" and isinstance(i.get("message"), str)]
    if handbacks:
        return str(handbacks[-1])
    assistants = [e for _, e in events if e.get("type") == "assistant"]
    if not assistants:
        return None
    last_id = _message_id(assistants[-1])
    parts = [b["text"] for e in assistants if _message_id(e) == last_id
             for b in _blocks(e) if b.get("type") == "text" and isinstance(b.get("text"), str)]
    return "\n".join(parts) or None


def _ux_verdict(text: str) -> str | None:
    lines = text.splitlines()
    heading = next((i for i, line in enumerate(lines) if line.rstrip() == FINDINGS_HEADING), None)
    if heading is None:
        return None
    rows: list[str] = []
    for line in lines[heading + 1:]:
        if line.startswith(("# ", "## ")):
            break
        if line.startswith("|") and not SEPARATOR_LINE.fullmatch(line.strip()):
            rows.append(line)
    return CHANGES if len(rows) > 1 else APPROVE


def verdict(agent_type: str, text: str | None) -> str | None:
    """Return CHANGES, APPROVE or None (unreadable) for the report of a reviewer."""
    if text is None:
        return None
    if agent_type == UX_TYPE:
        return _ux_verdict(text)
    try:
        data = json.loads(text.strip())
    except ValueError:
        data = None
    if isinstance(data, dict) and isinstance(data.get("verdict"), str):
        return JSON_VERDICTS.get(data["verdict"])
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    match = VERDICT_LINE.fullmatch(lines[-1]) if lines else None
    return LINE_VERDICTS.get(match.group(1)) if match else None


def _parse_time(value: Any) -> float | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value).timestamp()
    except ValueError:
        return None


def _read_events(path: str) -> tuple[list[TimedEvent], int]:
    """Return the events of a transcript and its count of damaged lines; a partial last line is not damaged."""
    try:
        with open(path, encoding="utf-8") as handle:
            lines = handle.read().split("\n")
    except OSError:
        return [], 0
    last = len(lines) - 1
    events: list[TimedEvent] = []
    damaged = 0
    for number, line in enumerate(lines):
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            damaged += number != last
            continue
        if isinstance(entry, dict):
            events.append((_parse_time(entry.get("timestamp")), entry))
    return events, damaged


def _agent_type(path: str) -> str | None:
    try:
        with open(path[: -len(".jsonl")] + ".meta.json", encoding="utf-8") as handle:
            value = json.load(handle).get("agentType")
    except (OSError, ValueError, AttributeError):
        return None
    return value if isinstance(value, str) else None


def _result_text(block: Event) -> str:
    content = block.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b["text"] for b in content
                         if isinstance(b, dict) and isinstance(b.get("text"), str))
    return ""


def scan(config_dir: str, reviewer_types: Iterable[str], guard_names: Iterable[str],
         start: float, end: float) -> ScanResult:
    """Count reviewer runs and verdicts, guard refusals and window facts in the transcripts of a config folder."""
    types = set(reviewer_types)
    names = list(guard_names)
    result = ScanResult({t: ReviewerCounts() for t in types}, {n: 0 for n in names})
    projects = os.path.join(config_dir, "projects")
    files = [(p, None) for p in sorted(glob.glob(os.path.join(projects, "*", "*.jsonl")))]
    files += [(p, _agent_type(p)) for p in sorted(glob.glob(os.path.join(projects, "*", "*", "subagents", "agent-*.jsonl")))]
    for path, agent_type in files:
        events, damaged = _read_events(path)
        times = [t for t, _ in events if t is not None]
        if times:
            result.oldest = min(times + ([result.oldest] if result.oldest is not None else []))
        in_window = [(t, e) for t, e in events if t is not None and start <= t < end]
        result.events_in_window += len(in_window)
        if in_window:
            result.skipped_lines += damaged
        for _, event in in_window:
            for block in _blocks(event):
                if block.get("type") != "tool_result" or block.get("is_error") is not True:
                    continue
                message = _result_text(block)
                if message.startswith("PreToolUse:"):
                    for name in names:
                        if f"hook error: {name}: " in message:
                            result.refusals[name] += 1
        if agent_type in types:
            assistant_times = [t for t, e in events if t is not None and e.get("type") == "assistant"]
            if assistant_times and start <= assistant_times[-1] < end:
                counts = result.reviewers[agent_type]
                counts.runs += 1
                found = verdict(agent_type, report_text(agent_type, events))
                if found is None:
                    counts.unreadable += 1
                elif found == CHANGES:
                    counts.changes += 1
    return result


LOW_YIELD_MIN_RUNS = 10
LEGEND = ("changes: runs that asked for changes; share: changes of the readable runs; "
          "unreadable: runs still in progress or with a report the tool cannot read")


def share_text(changes: int, readable: int) -> str:
    """Return the whole percent of changes in the readable runs, half up; "-" without readable runs."""
    if readable == 0:
        return "-"
    return f"{(200 * changes + readable) // (2 * readable)}%"


def _table(header: list[str], rows: list[list[str]], marks: list[str]) -> list[str]:
    widths = [max(len(row[i]) for row in [header, *rows]) for i in range(len(header))]
    lines = []
    for row, mark in zip([header, *rows], ["", *marks]):
        cells = [row[0].ljust(widths[0])] + [cell.rjust(widths[i]) for i, cell in enumerate(row) if i]
        lines.append(("  ".join(cells) + (f"  {mark}" if mark else "")).rstrip())
    return lines


def _reviewer_mark(changes: int, readable: int) -> str:
    if readable == 0:
        return ""
    if readable < LOW_YIELD_MIN_RUNS:
        return "few runs"
    return "low yield" if changes * 10 < readable else ""


def _reviewer_lines(result: ScanResult) -> list[str]:
    rows: list[list[str]] = []
    marks: list[str] = []
    for name in sorted(result.reviewers):
        counts = result.reviewers[name]
        readable = counts.runs - counts.unreadable
        rows.append([name, str(counts.runs), str(counts.changes), share_text(counts.changes, readable),
                     str(counts.unreadable)])
        marks.append(_reviewer_mark(counts.changes, readable))
    return _table(["reviewer", "runs", "changes", "share", "unreadable"], rows, marks)


def _guard_lines(result: ScanResult, hooks: Hooks) -> list[str]:
    names = sorted(result.refusals)
    rows = [[name, str(result.refusals[name])] for name in names]
    marks = ["" if result.refusals[name] else "no refusal (ask decisions not counted)" for name in names]
    lines = _table(["guard", "refusals"], rows, marks)
    lines.append("Counts refusals only. An ask decision is not counted.")
    if hooks.stop:
        lines.append("not counted (Stop hooks: no refusal of theirs is found in the logs): " + ", ".join(hooks.stop))
    if hooks.no_python:
        lines.append("not counted (runs no Python file, so not a guard): " + ", ".join(hooks.no_python))
    return lines


def _date(when: float) -> str:
    return datetime.fromtimestamp(when).strftime("%Y-%m-%d")


def report(config_dir: str, reviewer_types: Iterable[str], days: int, now: float) -> str:
    """Return the dead-weight report text of all projects of a config folder, without a final newline."""
    settings_path = f"{config_dir}/settings.json"
    hooks = read_hooks(settings_path)
    start = now - days * 86400
    result = scan(config_dir, reviewer_types, hooks.guards if hooks else [], start, now)
    head = f"dead weight, last {days} days ({_date(start)} .. {_date(now)}), all projects"
    if result.events_in_window == 0:
        return f"{head}\nNo session logs in the last {days} days under {config_dir}/projects."
    if result.oldest is not None and _date(result.oldest) > _date(start):
        head += f", logs kept from {_date(result.oldest)}"
    lines = [head, "", *_reviewer_lines(result), LEGEND, ""]
    if hooks is None:
        lines.append(f"settings not readable: {settings_path}. "
                     "The file is missing or is not valid JSON; the guard table needs it.")
    else:
        lines.extend(_guard_lines(result, hooks))
    if result.skipped_lines:
        lines.append(f"Skipped damaged log lines: {result.skipped_lines}")
    return "\n".join(lines)
