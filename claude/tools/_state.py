"""The lock and the file helpers of the state files of a cycle folder."""
from __future__ import annotations

import fcntl
import json
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator


def load_json(path: Path) -> tuple[object, str | None]:
    """Return the data of a JSON file, or None and the defect text."""
    try:
        text = path.read_text()
    except FileNotFoundError:
        return None, "missing"
    try:
        return json.loads(text), None
    except ValueError as error:
        return None, f"not valid JSON: {error}"


@contextmanager
def state_lock(folder: Path) -> Iterator[None]:
    """Hold the exclusive lock of the state files of a cycle folder; wait while another writer holds it."""
    fd = os.open(folder / "state.lock", os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def append_lines(path: Path, lines: list[str]) -> None:
    """Append each line that differs from the line before it."""
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    filled = [line.strip() for line in text.splitlines() if line.strip()]
    last = filled[-1] if filled else ""
    added = ""
    for line in lines:
        if line != last:
            added += line + "\n"
            last = line
    if added:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(("\n" if text and not text.endswith("\n") else "") + added)


def replace_json(path: Path, data: object) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.stem}.", suffix=".tmp")
    with os.fdopen(fd, "w") as handle:
        json.dump(data, handle, indent=2)
    os.replace(tmp, path)
