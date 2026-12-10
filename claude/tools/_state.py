"""The lock and the JSON file helpers of the state files of a cycle folder."""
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


def replace_json(path: Path, data: object) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.stem}.", suffix=".tmp")
    with os.fdopen(fd, "w") as handle:
        json.dump(data, handle, indent=2)
    os.replace(tmp, path)
