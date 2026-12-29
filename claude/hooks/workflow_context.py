#!/usr/bin/env python3
"""Point the main session to the workflow rules file of the stage that starts.

Events: PostToolUse (Skill), UserPromptExpansion, SessionStart.
Kill switch: ~/.claude/harness.off. Any error: no output, exit 0.
"""
import json
import os
import shutil
import sys
import time
from datetime import datetime, timezone

STAGE_FILES = {
    "brainstorming": ("spec.md",),
    "project-profile": ("spec.md",),
    "contract": ("spec.md",),
    "ux-spec-review": ("spec.md",),
    "writing-plans": ("plan.md", "common.md"),
    "subagent-driven-development": ("execution.md", "common.md"),
    "executing-plans": ("execution.md", "common.md"),
    "finishing-a-development-branch": ("execution.md", "end-of-cycle.md", "common.md"),
}
FILE_ORDER = ("spec.md", "plan.md", "execution.md", "end-of-cycle.md", "common.md")
MAX_AGE_SECONDS = 7 * 86400

HOME = os.path.expanduser("~")
WORKFLOW_DIR = os.path.join(HOME, ".claude", "workflow")
MARKER_ROOT = os.path.join(HOME, ".claude", "state", "workflow-context")
CYCLE_OPEN_DIR = os.path.join(HOME, ".claude", "state", "cycles", "open")


def valid_session_id(session_id):
    return (
        isinstance(session_id, str)
        and session_id not in ("", ".", "..")
        and "/" not in session_id
        and "\\" not in session_id
        and "\0" not in session_id
    )


def newest_mtime(folder):
    newest = os.path.getmtime(folder)
    for name in os.listdir(folder):
        newest = max(newest, os.path.getmtime(os.path.join(folder, name)))
    return newest


def delete_old_folders(current):
    if not os.path.isdir(MARKER_ROOT):
        return
    limit = time.time() - MAX_AGE_SECONDS
    for name in os.listdir(MARKER_ROOT):
        folder = os.path.join(MARKER_ROOT, name)
        if name == current or not os.path.isdir(folder):
            continue
        try:
            if newest_mtime(folder) < limit:
                shutil.rmtree(folder)
        except OSError:
            pass


def emit(event, files):
    existing = [f for f in files if os.path.isfile(os.path.join(WORKFLOW_DIR, f))]
    if not existing:
        return None
    paths = ", ".join("~/.claude/workflow/" + f for f in existing)
    text = (
        f"Read {paths} in full now with the Read tool. "
        "They hold the development cycle rules for this stage."
    )
    return existing, {"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}


def refresh(folder, files):
    os.makedirs(folder, exist_ok=True)
    for f in files:
        marker = os.path.join(folder, f)
        with open(marker, "a"):
            pass
        os.utime(marker, None)


def skill_name(payload):
    raw = (payload.get("tool_input") or {}).get("skill") or payload.get("command_name") or ""
    return raw.rsplit(":", 1)[-1].lstrip("/")


def record_cycle_start(payload):
    """Write the start mark of the repository of the payload unless one exists."""
    from _paths import main_repo_root, repo_key

    root = main_repo_root(payload.get("cwd") or os.getcwd())
    if not root:
        return
    path = os.path.join(CYCLE_OPEN_DIR, repo_key(root) + ".json")
    if os.path.exists(path):
        return
    os.makedirs(CYCLE_OPEN_DIR, exist_ok=True)
    mark = {
        "repo": root,
        "start": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "session": payload["session_id"],
    }
    temp = path + ".tmp"
    with open(temp, "w") as fh:
        json.dump(mark, fh)
    os.replace(temp, path)


def handle(payload):
    event = payload.get("hook_event_name")
    session_id = payload.get("session_id")
    if payload.get("agent_id") or not valid_session_id(session_id):
        return None
    folder = os.path.join(MARKER_ROOT, session_id)

    if event == "SessionStart":
        delete_old_folders(session_id)
        source = payload.get("source")
        if source == "clear":
            shutil.rmtree(folder, ignore_errors=True)
            return None
        if source != "compact" or not os.path.isdir(folder):
            return None
        held = [f for f in FILE_ORDER if os.path.exists(os.path.join(folder, f))]
        wanted = emit(event, held)
    elif event in ("PostToolUse", "UserPromptExpansion"):
        name = skill_name(payload)
        files = STAGE_FILES.get(name)
        if not files:
            return None
        if name == "brainstorming":
            try:
                record_cycle_start(payload)
            except Exception:
                pass
        fresh = [f for f in FILE_ORDER if f in files
                 and not os.path.exists(os.path.join(folder, f))]
        wanted = emit(event, fresh)
    else:
        return None

    if not wanted:
        return None
    files, output = wanted
    refresh(folder, files)
    return output


def main():
    if os.path.exists(os.path.join(HOME, ".claude", "harness.off")):
        return
    try:
        payload = json.load(sys.stdin)
        output = handle(payload)
        if output:
            print(json.dumps(output))
    except Exception:
        return


main()
