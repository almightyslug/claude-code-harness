#!/usr/bin/env python3
"""PreToolUse guard for Edit/Write: enforce the focus contract of the session.

When <project>/.claude/focus/<session_id>.json exists, only paths matching its
"files" patterns may be edited, plus the paths in ALWAYS_ALLOWED. Patterns are
fnmatch globs relative to the project root; "*" also matches "/", so "src/*"
covers the whole tree under src. A session without a focus file has no
restriction, and the focus of another session does not apply. Paths outside the
project (agent memory, ~/.claude) are not governed by the contract.

Kill switch: ~/.claude/harness.off.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
from _paths import HOME, focus_allows, focus_file, load_focus, project_root  # noqa: E402


def deny(reason):
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": "focus_guard: " + reason,
        }
    }))
    sys.exit(0)


def main():
    if os.path.exists(os.path.join(HOME, ".claude", "harness.off")):
        return
    try:
        payload = json.load(sys.stdin)
    except Exception:
        return
    tool_input = payload.get("tool_input") or {}
    path = tool_input.get("file_path") or tool_input.get("notebook_path")
    session_id = payload.get("session_id")
    if not path or not session_id:
        return
    cwd = payload.get("cwd") or os.getcwd()
    root = project_root(cwd)
    focus_path = focus_file(root, session_id)
    try:
        focus = load_focus(root, session_id)
    except ValueError as exc:
        deny(f"{os.path.relpath(focus_path, root)} is unreadable ({exc}). Fix or delete it before editing.")
    if focus is None:
        return

    target = os.path.realpath(path if os.path.isabs(path) else os.path.join(cwd, path))
    if not target.startswith(root + os.sep):
        return  # outside the project: not this contract's business (memory, ~/.claude)
    if focus_allows(root, focus, target):
        return
    listed = ", ".join(focus.get("files") or []) or "(none)"
    deny(
        f"{os.path.relpath(target, root)} is outside the focus contract. Focus files: {listed}. "
        f"Symptom: {focus.get('symptom', '')}. "
        "Write the finding as one line in PARKED.md and continue inside the focus. "
        "Only the user can widen the focus: ask, and after an explicit yes add the path "
        f"to {os.path.relpath(focus_path, root)}."
    )


main()
