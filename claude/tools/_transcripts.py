"""Readers of the Claude Code session transcripts that cycle-stats.py and _dead_weight.py share."""
from __future__ import annotations

import json
from datetime import datetime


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
