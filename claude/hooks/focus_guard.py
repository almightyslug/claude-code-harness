#!/usr/bin/env python3
"""PreToolUse guard for Edit/Write: enforce the focus contract of the session.

When <project>/.claude/focus/<session_id>.json exists, only paths matching its
"files" patterns may be edited, plus the paths in ALWAYS_ALLOWED. Patterns are
fnmatch globs relative to the project root; "*" also matches "/", so "src/*"
covers the whole tree under src. A session without a focus file has no
restriction, and the focus of another session does not apply. Paths outside the
project (agent memory, ~/.claude) are not governed by the contract. An edit whose
input or focus contract cannot be read is denied.

Kill switch: ~/.claude/harness.off.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
from _paths import (  # noqa: E402
    HOME, INPUT_DENIAL, focus_allows, focus_denial, focus_file, load_focus, project_root, unreadable_focus,
)


def deny(reason):
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": "focus_guard: " + reason,
        }
    }))
    sys.exit(0)


def edited_path(payload):
    """Return the file path of the tool input; raise ValueError with the cause when it holds none."""
    if not isinstance(payload, dict):
        raise ValueError("the input is not a JSON object")
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        raise ValueError("tool_input is not an object")
    path = tool_input.get("file_path") or tool_input.get("notebook_path")
    if not path or not isinstance(path, str):
        raise ValueError("tool_input holds no file path")
    return path


def main():
    if os.path.exists(os.path.join(HOME, ".claude", "harness.off")):
        return
    try:
        payload = json.load(sys.stdin)
        path = edited_path(payload)
    except Exception as exc:
        deny(INPUT_DENIAL.format(cause=exc))
    session_id = payload.get("session_id")
    if not session_id:
        return
    cwd = payload.get("cwd") or os.getcwd()
    root = project_root(cwd)
    focus_path = os.path.relpath(focus_file(root, session_id), root)
    try:
        focus = load_focus(root, session_id)
    except ValueError as exc:
        deny(unreadable_focus(focus_path, str(exc)))
    if focus is None:
        return

    target = os.path.realpath(path if os.path.isabs(path) else os.path.join(cwd, path))
    if not target.startswith(root + os.sep):
        return  # outside the project: not this contract's business (memory, ~/.claude)
    if focus_allows(root, focus, target):
        return
    deny(focus_denial(root, focus, target, focus_path))


main()
