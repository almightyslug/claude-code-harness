"""Store of deferred irreversible commands: one JSON Lines file per repository."""
from __future__ import annotations

import contextlib
import json
import os
import re
import subprocess
import time
from typing import Iterator

from _paths import HOME
from _shell import normalize, resolve_cwd

STORE_DIR = os.path.join(HOME, ".claude", "state", "deferred")
WAITING = ("deferred", "released")
LOCK_TIMEOUT_SECONDS = 5.0
STALE_LOCK_SECONDS = 30.0


class StoreError(Exception):
    """The store cannot be locked, read or written."""


def store_key(cwd: str) -> str:
    """Return the store key of the repository that contains cwd; worktrees share one key."""
    try:
        cp = subprocess.run(
            ["git", "-C", cwd, "rev-parse", "--git-common-dir"], capture_output=True, text=True, timeout=5,
        )
    except Exception:
        return "no-repo"
    common = cp.stdout.strip() if cp.returncode == 0 else ""
    if not common:
        return "no-repo"
    root = os.path.dirname(os.path.realpath(os.path.join(cwd, common)))
    return re.sub(r"[^A-Za-z0-9]", "-", root).strip("-")


def store_path(key: str) -> str:
    """Return the store file of a store key."""
    return os.path.join(STORE_DIR, key + ".jsonl")


def store_keys() -> list[str]:
    """Return the key of every store, sorted."""
    try:
        return sorted(name[:-len(".jsonl")] for name in os.listdir(STORE_DIR) if name.endswith(".jsonl"))
    except FileNotFoundError:
        return []


@contextlib.contextmanager
def lock(key: str) -> Iterator[None]:
    """Hold the exclusive lock of one store. Raises StoreError after the timeout."""
    path = store_path(key) + ".lock"
    os.makedirs(STORE_DIR, exist_ok=True)
    deadline = time.monotonic() + LOCK_TIMEOUT_SECONDS
    while True:
        try:
            os.mkdir(path)
            break
        except FileExistsError:
            pass
        try:
            if time.time() - os.stat(path).st_mtime > STALE_LOCK_SECONDS:
                os.rmdir(path)
                continue
        except FileNotFoundError:
            continue
        if time.monotonic() > deadline:
            raise StoreError(f"lock {path} is held")
        time.sleep(0.05)
    try:
        yield
    finally:
        with contextlib.suppress(OSError):
            os.rmdir(path)


def _read(path: str) -> list[dict]:
    try:
        with open(path) as fh:
            lines = fh.read().splitlines()
    except FileNotFoundError:
        return []
    found: list[dict] = []
    for line in lines:
        # A reader can meet the last line while an append is in progress.
        with contextlib.suppress(ValueError):
            found.append(json.loads(line))
    return found


def entries(key: str) -> list[dict]:
    """Return the entries of one store."""
    return _read(store_path(key))


def _match_key(cwd: str, command: str) -> tuple[str, str]:
    folded_cwd, rest = resolve_cwd(command, cwd)
    return os.path.realpath(folded_cwd), rest


def find(cwd: str, command: str) -> dict | None:
    """Return the newest entry whose normalized command and resolved cwd equal those of command."""
    entry_cwd, rest = _match_key(cwd, command)
    text = normalize(rest)
    matches = [
        e for e in entries(store_key(entry_cwd))
        if e.get("cwd") == entry_cwd and normalize(e.get("command", "")) == text
    ]
    return matches[-1] if matches else None


def add(cwd: str, command: str, rule: str, session_id: str | None) -> dict:
    """Record command as a new deferred entry and return it."""
    entry_cwd, rest = _match_key(cwd, command)
    key = store_key(entry_cwd)
    path = store_path(key)
    with lock(key):
        next_id = max((e.get("id", 0) for e in _read(path)), default=0) + 1
        entry = {
            "id": next_id,
            "time": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "session_id": session_id,
            "cwd": entry_cwd,
            "command": rest,
            "rule": rule,
            "status": "deferred",
        }
        with open(path, "a") as fh:
            fh.write(json.dumps(entry) + "\n")
    return entry


def set_status(key: str, entry_id: int, status: str) -> None:
    """Change the status of one entry of a store. Raises KeyError when the id is unknown."""
    path = store_path(key)
    with lock(key):
        found = _read(path)
        for entry in found:
            if entry.get("id") == entry_id:
                entry["status"] = status
                break
        else:
            raise KeyError(entry_id)
        tmp = f"{path}.{os.getpid()}.tmp"
        with open(tmp, "w") as fh:
            fh.write("".join(json.dumps(e) + "\n" for e in found))
        os.replace(tmp, path)
