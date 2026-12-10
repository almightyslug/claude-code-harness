"""Make the CLAUDE.md of the user import the harness rules with @HARNESS.md."""
from __future__ import annotations

from pathlib import Path

FILE_NAME = "CLAUDE.md"
IMPORT_LINE = b"@HARNESS.md"


def _write(path: Path, mode: str, data: bytes) -> None:
    # open() writes through a symbolic link, so the link of the user stays and its target changes.
    with open(path, mode) as file:
        file.write(data)


def ensure_import(dst: Path) -> str:
    """Make dst/CLAUDE.md import HARNESS.md; return the line that tells the user what changed."""
    path = dst / FILE_NAME
    if not path.exists():
        _write(path, "wb", IMPORT_LINE + b"\n")
        return "CLAUDE.md: created with @HARNESS.md."
    data = path.read_bytes()
    if any(line.strip() == IMPORT_LINE for line in data.splitlines()):
        return "CLAUDE.md: already imports HARNESS.md."
    ending = b"" if data.endswith(b"\n") else b"\n"
    _write(path, "ab", ending + b"\n" + IMPORT_LINE + b"\n")
    return "CLAUDE.md: added @HARNESS.md at the end."
