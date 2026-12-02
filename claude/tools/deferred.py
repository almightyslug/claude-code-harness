#!/usr/bin/env python3
"""List, release and drop deferred operations; remind the user of waiting ones.

Usage:
  deferred.py list [--all]                    waiting entries of this repository, or of every
                                              repository with the store key first on each line
  deferred.py release [--repo <key>] <id>...  allow the replay of deferred entries, each behind
                                              one native prompt
  deferred.py drop [--repo <key>] <id>...     discard waiting entries
  deferred.py remind                          Stop hook: report a change in the count of waiting entries

--repo names a store key that list --all prints; without it, the store of this repository.
"""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "hooks"))
import _sandbox_hint  # noqa: E402

_sandbox_hint.install("deferred.py")
import _deferred  # noqa: E402
from _paths import HOME  # noqa: E402

REMINDER = "Waiting for a decision: {n} deferred operations. List: python3 ~/.claude/tools/deferred.py list"
REMIND_DIR = os.path.join(_deferred.STORE_DIR, "remind")


def replay_line(entry: dict) -> str:
    quoted = "'" + entry["cwd"].replace("'", "'\\''") + "'"
    return f"cd {quoted} && {entry['command']}"


def cmd_list(all_repos: bool) -> int:
    keys = _deferred.store_keys() if all_repos else [_deferred.store_key(os.getcwd())]
    for key in keys:
        lead = f"{key} " if all_repos else ""
        for entry in _deferred.entries(key):
            if entry.get("status") in _deferred.WAITING:
                print(f"{lead}#{entry['id']} {entry['status']} {entry['rule']}: {replay_line(entry)}")
    return 0


def cmd_set(ids: list[str], status: str, allowed_from: tuple[str, ...], key: str | None) -> int:
    if key is None:
        key = _deferred.store_key(os.getcwd())
    elif key not in _deferred.store_keys():
        print(f"{key}: no store with this key; see deferred.py list --all", file=sys.stderr)
        return 1
    current = {entry.get("id"): entry.get("status") for entry in _deferred.entries(key)}
    code = 0
    for raw in ids:
        entry_id = int(raw.lstrip("#")) if raw.lstrip("#").isdigit() else None
        if entry_id not in current or current[entry_id] not in allowed_from:
            print(f"#{raw.lstrip('#')}: no entry with status {' or '.join(allowed_from)}", file=sys.stderr)
            code = 1
            continue
        _deferred.set_status(key, entry_id, status)
    return code


def cmd_remind() -> int:
    if os.path.exists(os.path.join(HOME, ".claude", "harness.off")):
        return 0
    try:
        payload = json.load(sys.stdin)
        cwd = payload.get("cwd") or os.getcwd()
        session = payload.get("session_id") or "no-session"
        count = sum(1 for e in _deferred.entries(_deferred.store_key(cwd)) if e.get("status") in _deferred.WAITING)
        marker = os.path.join(REMIND_DIR, os.path.basename(session))
        try:
            with open(marker) as fh:
                last = int(fh.read().strip() or 0)
        except (OSError, ValueError):
            last = 0
        if count == last:
            return 0
        os.makedirs(REMIND_DIR, exist_ok=True)
        with open(marker, "w") as fh:
            fh.write(str(count))
        if count:
            print(json.dumps({"systemMessage": REMINDER.format(n=count)}))
    except Exception:
        return 0
    return 0


def main(argv: list[str]) -> int:
    action, args = (argv[0], argv[1:]) if argv else ("", [])
    key = None
    if action in ("release", "drop") and args[:1] == ["--repo"]:
        key, args = (args[1], args[2:]) if len(args) > 1 else (None, [])
    if action == "list" and args in ([], ["--all"]):
        return cmd_list(args == ["--all"])
    if action == "release" and args:
        return cmd_set(args, "released", ("deferred",), key)
    if action == "drop" and args:
        return cmd_set(args, "dropped", _deferred.WAITING, key)
    if action == "remind" and not args:
        return cmd_remind()
    print(__doc__.strip(), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
