#!/usr/bin/env python3
"""Approvals for edits to agent configuration: one per guard file, one per session for the rest.

Protected paths: anything under ~/.claude/, anything under <project>/.claude/
(except .claude/focus/), any CLAUDE.md inside the project, <project>/.mcp.json.
Guard files: every file under ~/.claude/hooks/ and the settings files
~/.claude/settings.json, ~/.claude/settings.local.json, <project>/.claude/settings.json
and <project>/.claude/settings.local.json.

PreToolUse (Edit/Write/MultiEdit/NotebookEdit): an edit of the kill switch, of
the approval mark folders or of ~/.claude/disk-space.json is denied. A session with a stage grant passes a guard
file. The first edit of each guard file in a session and project returns
permissionDecision "ask" and writes a "prompt shown" mark; while that mark is
younger than 2 minutes, a parallel edit of the same file is denied. A guard
folder asks on every edit. The first edit of other protected paths in a session
and project returns "ask".
PostToolUse: an edit that went through means the user approved it, so the mark of
each guard file is written, or for other protected paths the session marker
<session_id>__<project-hash>; later edits pass silently. The session marker does
not open a guard file. PostToolUseFailure removes the "prompt shown" marks.
Markers older than 24 hours are removed on every run. An internal error in PreToolUse
asks the owner and names the error; the kill switch denial needs only _protect,
and an edit on which the protected path match fails is denied.
PostToolUse and PostToolUseFailure print nothing on an error.

Kill switch: ~/.claude/harness.off or CONFIG_GATE_OFF=1.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))

# A helper that fails to import must not stop the kill switch denials; main raises the kept errors.
_IMPORT_ERRORS = []
_PROTECT_READY = False
try:
    from _protect import check_failed_text, protected_denial  # noqa: E402
    _PROTECT_READY = True
except Exception as _exc:
    _IMPORT_ERRORS.append(_exc)
try:
    from _paths import (  # noqa: E402
        FOLDER_TEXT, GUARD_TEXT, HOME, REPEAT_TEXT, SEPARATE_TEXT, STATE_DIR, approve_guards, cleanup,
        guard_asks, guard_hits, has_grant, is_protected, marker_path, marker_root, project_root,
        release_prompt, ungranted_guards,
    )
except Exception as _exc:
    _IMPORT_ERRORS.append(_exc)


def _decision(kind, reason):
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": kind,
            "permissionDecisionReason": "config_gate: " + reason,
        }
    }


def _failure_ask(exc):
    return _decision("ask", (
        f"internal error, the check did not run: {type(exc).__name__}: {str(exc)[:300]}. "
        "Approving runs this one command without the check. Every command asks until config_gate is fixed; "
        "to stop the prompts, the owner runs: touch ~/.claude/harness.off"
    ))


def main():
    if os.path.exists(os.path.join(os.path.expanduser("~"), ".claude", "harness.off")):
        return
    if os.environ.get("CONFIG_GATE_OFF") == "1":
        return
    try:
        payload = json.load(sys.stdin)
        tool_input = payload.get("tool_input") or {}
        path = tool_input.get("file_path") or tool_input.get("notebook_path")
        if not path:
            return
        cwd = payload.get("cwd") or os.getcwd()
        event = payload.get("hook_event_name", "")
        real = os.path.realpath(path if os.path.isabs(path) else os.path.join(cwd, path))
    except Exception:
        return
    if _PROTECT_READY and event not in ("PostToolUse", "PostToolUseFailure"):
        try:
            denial = protected_denial(real)
        except Exception as exc:
            denial = check_failed_text(exc)
        if denial:
            print(json.dumps(_decision("deny", denial)))
            return
    try:
        if _IMPORT_ERRORS:
            raise _IMPORT_ERRORS[0]
        _check(payload, cwd, event, real, path)
    except Exception as exc:
        if event == "PreToolUse":
            print(json.dumps(_failure_ask(exc)))


def _check(payload, cwd, event, real, path):
    root = project_root(cwd)
    guards = guard_hits(real, root)
    if not guards and not is_protected(path, cwd, root):
        return
    session_id = payload.get("session_id") or "no-session"
    os.makedirs(STATE_DIR, exist_ok=True)
    cleanup()
    mark_root = marker_root(cwd)
    marker = marker_path(session_id, mark_root)

    if event == "PostToolUseFailure":
        for guard in guards:
            release_prompt(session_id, mark_root, guard)
        return
    if event == "PostToolUse":
        granted = has_grant(session_id)
        approve_guards(session_id, mark_root, root, ungranted_guards(session_id, root, guards))
        if granted:
            return
        if not guards:
            with open(marker, "w") as fh:
                fh.write(root + "\n")
        return

    if guards:
        asks, repeat = guard_asks(session_id, mark_root, root, guards)
        if repeat is not None:
            print(json.dumps(_decision("deny", REPEAT_TEXT.format(path=repeat))))
        elif asks:
            texts = [(FOLDER_TEXT if folder else GUARD_TEXT).format(path=shown) for shown, folder in asks]
            print(json.dumps(_decision("ask", "\n".join(texts))))
        return
    if os.path.exists(marker):
        return
    base = root if real.startswith(root + os.sep) else HOME
    print(json.dumps(_decision("ask", (
        "this edits agent configuration (" + os.path.relpath(real, base) + "). "
        "Approving once allows every such edit for the rest of this session in this project. "
        + SEPARATE_TEXT
    ))))

if __name__ == "__main__":
    main()
