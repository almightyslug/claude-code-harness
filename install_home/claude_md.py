"""Make the CLAUDE.md of the user import the harness rules with @HARNESS.md."""
from __future__ import annotations

import subprocess
from pathlib import Path

FILE_NAME = "CLAUDE.md"
IMPORT_LINE = b"@HARNESS.md"
HARNESS_COPY = "claude/HARNESS.md"
OLD_COPIES = ("claude/CLAUDE.md", HARNESS_COPY)


def _git(repo: Path, *args: str) -> bytes | None:
    try:
        return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=True, timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        return None


def _old_harness_copy(repo: Path, data: bytes) -> bool:
    current = repo / HARNESS_COPY
    if current.is_file() and current.read_bytes() == data:
        return True
    for name in OLD_COPIES:
        commits = (_git(repo, "log", "--format=%H", "--", name) or b"").decode().split()
        if any(_git(repo, "show", f"{commit}:{name}") == data for commit in commits):
            return True
    return False


def _write(path: Path, mode: str, data: bytes) -> None:
    # open() writes through a symbolic link, so the link of the user stays and its target changes.
    with open(path, mode) as file:
        file.write(data)


def ensure_import(dst: Path, repo: Path) -> str:
    """Make dst/CLAUDE.md import HARNESS.md; return the line that tells the user what changed."""
    path = dst / FILE_NAME
    if not path.exists():
        _write(path, "wb", IMPORT_LINE + b"\n")
        return "CLAUDE.md: created with @HARNESS.md."
    data = path.read_bytes()
    if any(line.strip() == IMPORT_LINE for line in data.splitlines()):
        return "CLAUDE.md: already imports HARNESS.md."
    if _old_harness_copy(repo, data):
        _write(path, "wb", IMPORT_LINE + b"\n")
        return "CLAUDE.md: replaced the old harness copy with @HARNESS.md; the backup keeps the old file."
    ending = b"" if data.endswith(b"\n") else b"\n"
    _write(path, "ab", ending + b"\n" + IMPORT_LINE + b"\n")
    return "CLAUDE.md: added @HARNESS.md at the end. If this file holds an old copy of the harness rules, delete that copy."
