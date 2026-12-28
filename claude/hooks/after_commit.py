#!/usr/bin/env python3
"""PostToolUse hook on Bash: after a git commit, say which check the commit still needs.

A second fix of one function in a branch blocks with the order to close the class. The first one asks for an
independent review with two questions. A commit with a migration names the rules for a database schema.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys

from bash_guard import _git_commits

GIT_TIMEOUT = 10
FIX = re.compile(r"fix(\([^)]*\))?!?: ")
FILE = re.compile(r"\+\+\+ b/(.*)")
HUNK = re.compile(r"@@ [^@]* @@ (.+)")
MIGRATION = re.compile(r"(^|/)migrations?/|\.sql$")
NOT_CODE = re.compile(r"(^|/)tests?/|(^|/)test_|[._]test\.|\.(md|json|ya?ml|toml|lock|txt|css)$")
IMPORT = re.compile(r"(import|from|use) ")
NAME_END = re.compile(r"[(={:<]")
MAIN_BRANCHES = ("origin/HEAD", "origin/main", "origin/master", "main", "master")

STOP = """The commit {commit} is the second fix of the same place in this branch:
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


def _git(folder: str, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", folder, *args], capture_output=True, text=True, errors="replace", timeout=GIT_TIMEOUT, check=False
    )
    return done.stdout if done.returncode == 0 else ""


def fixed_places(folder: str, commit: str) -> set[tuple[str, str]]:
    """Return the file and the function of each code hunk of the commit."""
    places = set()
    path = ""
    for line in _git(folder, "show", "--format=", "--unified=0", "--no-ext-diff", "--no-color", commit).splitlines():
        if found := FILE.fullmatch(line):
            path = found[1]
        elif (found := HUNK.fullmatch(line)) and not NOT_CODE.search(path) and not IMPORT.match(found[1]):
            # A fix can change the arguments of the function, so only the text before them counts.
            places.add((path, NAME_END.split(found[1], maxsplit=1)[0].strip()))
    return places


def _earlier_fixes(folder: str) -> list[str]:
    for branch in MAIN_BRANCHES:
        base = _git(folder, "merge-base", "HEAD", branch).strip()
        if base:
            log = _git(folder, "log", "--no-merges", "--format=%h %s", f"{base}..HEAD~1")
            return [line.split(" ", 1)[0] for line in log.splitlines() if FIX.match(line.split(" ", 1)[1])]
    return []


def needs_of(folder: str) -> tuple[bool, str]:
    """Return whether the last commit of the folder stops the work, and the text about what it needs."""
    commit, _, subject = _git(folder, "log", "-1", "--format=%h %s").strip().partition(" ")
    if not commit:
        return False, ""
    texts = []
    stops = False
    if FIX.match(subject) and (places := fixed_places(folder, commit)):
        again = sorted(
            f"- {path}: {function} (first fix: {earlier})"
            for earlier in _earlier_fixes(folder)
            for path, function in places & fixed_places(folder, earlier)
        )
        stops = bool(again)
        texts.append(STOP.format(commit=commit, places="\n".join(again)) if again else REVIEW.format(commit=commit))
    changed = _git(folder, "show", "--format=", "--name-only", commit).splitlines()
    if files := [path for path in changed if MIGRATION.search(path)]:
        texts.append(SCHEMA.format(commit=commit, files=", ".join(files)))
    return stops, "\n\n".join(texts)


def main() -> int:
    payload = json.load(sys.stdin)
    command = payload.get("tool_input", {}).get("command", "")
    # A stage has its own reviews and its own class stop.
    if "commit" not in command or os.environ.get("HARNESS_STAGE_SESSION"):
        return 0
    folders = dict.fromkeys(folder for folder, *_ in _git_commits(command, payload.get("cwd") or os.getcwd()))
    needs = [needs_of(folder) for folder in folders]
    text = "\n\n".join(text for _, text in needs if text)
    if any(stops for stops, _ in needs):
        print(json.dumps({"decision": "block", "reason": text}))
    elif text:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": text}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
