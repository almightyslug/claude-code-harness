#!/usr/bin/env python3
"""PostToolUse hook on Bash: after a git commit, say which check the commit still needs.

A fix that changes the lines of an earlier fix of the branch, or lines next to them, blocks with the order to close
the class. Each other fix asks for an independent review with two questions. A commit with a migration names the
rules for a database schema.

What passes: a repair that is no `fix` commit, a repair of the same defect in another place, and an agent that
ignores the message.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time

from bash_guard import _default_branch, _git, _git_commits

FIX = re.compile(r"fix(\([^)]*\))?!?: ")
FILE = re.compile(r"--- (?:a/(.*)|/dev/null)")
HUNK = re.compile(r"@@ -(\d+)(?:,(\d+))? .*")
BLAMED = re.compile(r"^([0-9a-f]{40}) \d+ \d+", re.MULTILINE)
NEAR_LINES = 3
# A command that made no commit leaves an old one as the last commit.
NEW_COMMIT_SECONDS = 600
MIGRATION = re.compile(r"(^|/)migrations?/|\.sql$")
NO_REVIEW = re.compile(r"(^|/)tests?(/|\.)|(^|/)test_|[._]test\.|\.(md|txt|lock)$")

STOP = """The commit {commit} is a fix of lines that an earlier fix of this branch wrote, or of lines next to them:
{places}
Stop the repairs of single cases. Do these steps before the next edit of this place:
1. Decide whether the project must protect this at all. Name who does the harm and what they reach.
2. Name the class, and one rule at one point of control that closes it. Prefer a rule that names what is permitted.
3. Name what the rule costs a valid user, and what it leaves open.
Give these points to the owner with the question tool. A sub-agent puts them into its report and ends.
When both fixes are for different defects, say so in one line with the reason, and continue."""
REVIEW = """The commit {commit} is a fix. Before its push, an independent task-reviewer answers two questions about it:
1. Must the project protect this at all? Who does the harm, and what do they reach?
2. Which other input or path gives the same defect after this fix? When there is one, the fix goes back for its class.
A sub-agent names this open review in its report."""
SCHEMA = """The commit {commit} changes the database: {files}.
Before its push, compare it with "Database schema" in ~/.claude/practices/common.md, rule by rule, and give the
reviewer the same list. Name each rule that it breaks to the owner."""


def _touched(root: str, commit: str) -> dict[str, list[str]]:
    """Return the line ranges of the parent commit that the commit changes, with the lines near them, per file."""
    diff = _git(root, "-c", "core.quotePath=false", "show", "--format=", "--unified=0", "--no-ext-diff", "--no-color",
                "--src-prefix=a/", "--dst-prefix=b/", commit)
    ranges: dict[str, list[str]] = {}
    path = ""
    for line in diff.splitlines():
        if found := FILE.fullmatch(line):
            path = found[1] or ""
        elif path and not NO_REVIEW.search(path) and (found := HUNK.fullmatch(line)):
            first, count = int(found[1]), int(found[2] or 1)
            ranges.setdefault(path, []).append(f"-L{max(1, first - NEAR_LINES)},{first + count + NEAR_LINES}")
    return ranges


def _earlier_fixes(root: str) -> dict[str, str]:
    main = _default_branch(root)
    base = main and (_git(root, "merge-base", "HEAD", f"origin/{main}") or _git(root, "merge-base", "HEAD", main))
    if not base:
        return {}
    log = [line.partition(" ") for line in _git(root, "log", "--format=%H %s", f"{base}..HEAD~1").splitlines()]
    return {commit: subject for commit, _, subject in log if FIX.match(subject)}


def _repeated(root: str) -> list[str]:
    fixes = _earlier_fixes(root)
    if not fixes:
        return []
    return [
        f"- {path}: {commit[:7]} {fixes[commit]}"
        for path, ranges in _touched(root, "HEAD").items()
        for commit in sorted(set(BLAMED.findall(_git(root, "blame", "--porcelain", *ranges, "HEAD~1", "--", path))))
        if commit in fixes
    ]


def needs_of(folder: str) -> tuple[bool, str]:
    """Return whether the last commit of the folder stops the work, and the text about what it needs."""
    root = _git(folder, "rev-parse", "--show-toplevel")
    made, commit, subject = [*_git(folder, "log", "-1", "--format=%ct %h %s").split(" ", 2), "", "", ""][:3]
    if not commit or time.time() - int(made) > NEW_COMMIT_SECONDS:
        return False, ""
    changed = _git(root, "show", "--format=", "--name-only", "HEAD").splitlines()
    texts = []
    again = _repeated(root) if FIX.match(subject) else []
    if again:
        texts.append(STOP.format(commit=commit, places="\n".join(again)))
    elif FIX.match(subject) and not all(NO_REVIEW.search(path) for path in changed):
        texts.append(REVIEW.format(commit=commit))
    if files := [path for path in changed if MIGRATION.search(path)]:
        texts.append(SCHEMA.format(commit=commit, files=", ".join(files)))
    return bool(again), "\n\n".join(texts)


def main() -> int:
    payload = json.load(sys.stdin)
    command = payload.get("tool_input", {}).get("command", "")
    # A stage has its own reviews and its own class stop.
    if "commit" not in command or os.environ.get("HARNESS_STAGE_SESSION"):
        return 0
    folders = dict.fromkeys(folder for folder, *_ in _git_commits(command, payload.get("cwd") or os.getcwd()))
    needs = [needs_of(folder) for folder in folders]
    text = "\n\n".join(text for _, text in needs if text)
    event = payload.get("hook_event_name", "PostToolUse")
    if event == "PostToolUse" and any(stops for stops, _ in needs):
        print(json.dumps({"decision": "block", "reason": text}))
    elif text:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
