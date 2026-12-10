#!/usr/bin/env python3
"""Report sub-agents of a session that are active but made no progress."""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import _sandbox_hint

_sandbox_hint.install("stall-watch.py")

from task_accept import is_delivered  # noqa: E402


def parse_time(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def read_entries(path: Path) -> list[dict]:
    entries = []
    for line in path.read_text(errors="replace").splitlines():
        try:
            entry = json.loads(line)
            parse_time(entry["timestamp"])
        except (ValueError, KeyError, TypeError):
            continue
        entries.append(entry)
    return entries


def blocks(entry: dict) -> list[dict]:
    content = (entry.get("message") or {}).get("content")
    if isinstance(content, list):
        return [b for b in content if isinstance(b, dict)]
    return []


def is_tool_result(entry: dict) -> bool:
    return entry.get("type") == "user" and any(
        b.get("type") == "tool_result" for b in blocks(entry)
    )


def agent_clock(entries: list[dict], baseline: datetime | None) -> datetime | None:
    """Return the clock of an active agent, or None when the agent is idle."""
    handback_ids = {
        b.get("id")
        for e in entries if e.get("type") == "assistant"
        for b in blocks(e)
        if b.get("type") == "tool_use" and b.get("name") == "SubagentHandback"
    }
    last_handback = -1
    for i, e in enumerate(entries):
        if e.get("type") != "user":
            continue
        for b in blocks(e):
            if b.get("type") == "tool_result" and b.get("tool_use_id") in handback_ids and is_delivered(b):
                last_handback = i

    after = entries[last_handback + 1:]
    if last_handback >= 0 and not any(e.get("type") == "user" for e in after):
        return None

    times = [parse_time(entries[0]["timestamp"])]
    for e in entries:
        if e.get("type") == "assistant" or is_tool_result(e):
            times.append(parse_time(e["timestamp"]))
    times += [parse_time(e["timestamp"]) for e in after if e.get("type") == "user"]
    if baseline:
        times.append(baseline)
    return max(times)


def find_session(projects: Path, session_id: str) -> Path | None:
    for folder in sorted(projects.glob(f"*/{session_id}")):
        if (folder / "subagents").is_dir():
            return folder
    return None


def load_state(path: Path) -> dict:
    try:
        state = json.loads(path.read_text())
    except (OSError, ValueError):
        state = {}
    if not isinstance(state, dict):
        state = {}
    return {
        "last_check": state.get("last_check"),
        "reported": state.get("reported") or {},
        "baseline": state.get("baseline") or {},
    }


def check(args: argparse.Namespace) -> int:
    """Run one check; return 0 (nothing stalled), 1 (stalled lines printed) or 2 (no session)."""
    now = parse_time(args.now) if args.now else datetime.now(timezone.utc)
    folder = find_session(Path(args.projects), args.session) if args.session else None
    if folder is None:
        print(f"session folder not found: {args.session!r}", file=sys.stderr, flush=True)
        return 2

    state_path = folder / "stall-watch.json"
    state = load_state(state_path)
    last_check = parse_time(state["last_check"]) if state["last_check"] else None
    asleep = last_check is not None and (now - last_check).total_seconds() > args.minutes * 60

    lines = []
    for transcript in sorted((folder / "subagents").glob("agent-*.jsonl")):
        agent_id = transcript.stem[len("agent-"):]
        entries = read_entries(transcript)
        if not entries:
            continue
        baseline = parse_time(state["baseline"][agent_id]) if agent_id in state["baseline"] else None
        clock = agent_clock(entries, baseline)
        if clock is None:
            continue
        if asleep:
            state["baseline"][agent_id] = now.isoformat()
            continue
        silent = (now - clock).total_seconds()
        if silent <= args.minutes * 60 or state["reported"].get(agent_id) == clock.isoformat():
            continue
        state["reported"][agent_id] = clock.isoformat()
        try:
            description = json.loads(
                (folder / "subagents" / f"agent-{agent_id}.meta.json").read_text()
            ).get("description", "")
        except (OSError, ValueError):
            description = ""
        lines.append(f"stalled: {agent_id} {int(silent // 60)} min {description}")

    state["last_check"] = now.isoformat()
    state_path.write_text(json.dumps(state, indent=2))
    if lines:
        print("\n".join(lines), flush=True)
    return 1 if lines else 0


def main() -> int:
    config_dir = os.environ.get("CLAUDE_CONFIG_DIR") or str(Path.home() / ".claude")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session", default=os.environ.get("CLAUDE_CODE_SESSION_ID", ""))
    parser.add_argument("--minutes", type=float, default=15)
    parser.add_argument("--projects", default=str(Path(config_dir) / "projects"))
    parser.add_argument("--now", help="ISO time; for tests only")
    parser.add_argument("--loop", type=float, metavar="SECONDS", help="repeat the check every SECONDS")
    args = parser.parse_args()
    if args.loop is not None and args.loop <= 0:
        parser.error("--loop must be above 0")
    if args.loop is None:
        return check(args)
    while True:
        check(args)
        time.sleep(args.loop)


if __name__ == "__main__":
    sys.exit(main())
