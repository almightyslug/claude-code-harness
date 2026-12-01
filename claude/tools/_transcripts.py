"""Readers of the Claude Code session transcripts that cycle-stats.py and _dead_weight.py share."""
from __future__ import annotations

import json
from collections.abc import Iterable
from datetime import datetime

TOKEN_FIELDS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")


def parse_time(value: object) -> float | None:
    """Return the epoch seconds of an ISO 8601 time text, or None when the value is not one."""
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value).timestamp()
    except ValueError:
        return None


def message_blocks(event: dict) -> list[dict]:
    """Return the content blocks of the message of one transcript event."""
    message = event.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, list):
        return []
    return [block for block in content if isinstance(block, dict)]


def result_text(content: object) -> str:
    """Return the text of a tool result content: a string, or the joined text blocks of a list."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b["text"] for b in content if isinstance(b, dict) and isinstance(b.get("text"), str))
    return ""


def agent_type(path: str) -> str | None:
    """Return the agentType of the .meta.json next to a sub-agent transcript, or None."""
    try:
        with open(path[: -len(".jsonl")] + ".meta.json", encoding="utf-8") as handle:
            value = json.load(handle).get("agentType")
    except (OSError, ValueError, AttributeError):
        return None
    return value if isinstance(value, str) else None


def message_tokens(events: Iterable[dict]) -> int:
    """Return the token total of the events; each message counts once, with the line of its largest output."""
    largest: dict[object, dict] = {}
    for event in events:
        message = event.get("message")
        use = message.get("usage") if isinstance(message, dict) else None
        if not isinstance(use, dict):
            continue
        key = message.get("id") or object()
        if key not in largest or (use.get("output_tokens") or 0) > (largest[key].get("output_tokens") or 0):
            largest[key] = use
    return sum(use.get(name) or 0 for use in largest.values() for name in TOKEN_FIELDS)
