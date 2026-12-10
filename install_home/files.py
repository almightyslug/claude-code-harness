"""Read the harness and personal files, back up, copy and remove them, and keep the state file of the home install."""
from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import tarfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

import settings

STATE_FILE = "state/personal-files.json"
READ_ENTRIES = ("README.md", "claude", "root", "launchd")
FINDER_FILE = ".DS_Store"
EXAMPLE_SUFFIX = ".example"


@dataclass(frozen=True)
class Source:
    """A file or link to copy: its path relative to its root, its link target or its bytes, its mode and times."""

    path: str
    link: str | None
    data: bytes
    mode: int
    times: tuple[int, int]


@dataclass(frozen=True)
class Personal:
    """The personal files under claude/, the plists of launchd/ and the top-level entries that are not read."""

    files: list[Source]
    plists: dict[str, bytes]
    unread: list[str]
    empty: bool


@dataclass(frozen=True)
class State:
    """The accepted entries of the state file and the warnings about the rest."""

    claude: list[str]
    launchd: list[str]
    warnings: list[str] = field(default_factory=list)


def _raise(error: OSError) -> None:
    raise error


def _walk(root: Path) -> list[str]:
    if not root.exists():
        return []
    found: list[Path] = []
    # A skipped folder would make the cleanup remove the installed copies of its files.
    for folder, dirs, names in os.walk(root, onerror=_raise):
        base = Path(folder)
        found += [base / name for name in names]
        found += [base / name for name in dirs if (base / name).is_symlink()]
    return sorted(path.relative_to(root).as_posix() for path in found)


def _read(root: Path, path: str) -> Source:
    full = root / path
    info = full.lstat()
    times = (info.st_atime_ns, info.st_mtime_ns)
    if stat.S_ISLNK(info.st_mode):
        return Source(path, os.readlink(full), b"", info.st_mode, times)
    return Source(path, None, full.read_bytes(), info.st_mode, times)


def _ignored(repo: Path) -> set[str]:
    command = ["git", "-C", str(repo), "ls-files", "--others", "--ignored", "--exclude-standard", "-z", "--", "claude"]
    try:
        listed = subprocess.run(command, capture_output=True, check=True, timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        return set()
    return {name.removeprefix("claude/") for name in os.fsdecode(listed).split("\0") if name}


def harness_files(repo: Path) -> list[Source]:
    """Return the files and links under repo/claude that git does not ignore; every one when git fails."""
    claude = repo / "claude"
    ignored = _ignored(repo)
    return [_read(claude, path) for path in _walk(claude) if path not in ignored]


def safe_relative_path(entry: str) -> bool:
    """Return True when entry is a relative path with no empty, '.' or '..' part."""
    return all(part not in ("", ".", "..") for part in entry.split("/"))


def safe_plist_name(name: str) -> bool:
    """Return True when name is a plain, visible file name that ends with .plist."""
    return name.endswith(".plist") and "/" not in name and not name.startswith(".")


def _skeleton_or_hidden(path: str) -> bool:
    parts = path.split("/")
    return (
        parts[0].startswith(".") or parts[-1] == FINDER_FILE or path == "README.md"
        or parts[-1].endswith(EXAMPLE_SUFFIX)
    )


def read_personal(personal: Path) -> Personal:
    """Read every personal file and plist into memory; a missing folder gives an empty result."""
    owned = [path for path in _walk(personal) if not _skeleton_or_hidden(path)]
    top = sorted(os.listdir(personal)) if personal.is_dir() else []
    files = [
        _read(personal / "claude", path.removeprefix("claude/"))
        for path in owned
        if path.startswith("claude/") and path != "claude/settings.json"
    ]
    plists = {
        path.removeprefix("launchd/"): (personal / path).read_bytes()
        for path in owned
        if path.startswith("launchd/") and safe_plist_name(path.removeprefix("launchd/"))
    }
    unread = [name for name in top if name not in READ_ENTRIES and not name.startswith(".")]
    return Personal(files, plists, unread, not owned)


def read_state(dst: Path) -> State:
    """Return the safe entries of the state file; a damaged file gives empty lists and one warning."""
    path = dst / STATE_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return State([], [])
    except (OSError, ValueError):
        data = None
    lists = [data.get(key, []) for key in ("claude", "launchd")] if isinstance(data, dict) else []
    if not lists or not all(isinstance(value, list) and all(isinstance(e, str) for e in value) for value in lists):
        return State([], [], [f"WARNING: {path} is damaged; the cleanup of this run removes nothing."])
    claude, launchd = lists
    warnings = [
        f"WARNING: {path}: entry {entry} is not a safe relative path; skipped."
        for values, safe in ((claude, safe_relative_path), (launchd, safe_plist_name))
        for entry in values
        if not safe(entry)
    ]
    return State(
        [entry for entry in claude if safe_relative_path(entry)],
        [entry for entry in launchd if safe_plist_name(entry)],
        warnings,
    )


def write_state(dst: Path, claude: list[str], launchd: list[str]) -> None:
    """Replace the state file atomically with the two lists."""
    settings.write(dst / STATE_FILE, {"claude": claude, "launchd": launchd})


def backup(dst: Path, paths: Iterable[str], archive: Path) -> int:
    """Save the paths that exist under dst to a gzip tar archive, links as links; return their count."""
    present = sorted(path for path in set(paths) if os.path.lexists(dst / path))
    if present:
        archive.parent.mkdir(parents=True, exist_ok=True)
        with tarfile.open(archive, "w:gz") as tar:
            for path in present:
                tar.add(dst / path, arcname=path, recursive=False)
    return len(present)


def _remove(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    elif os.path.lexists(path):
        path.unlink()


def _folder_inside(base: Path, path: Path) -> bool:
    return path.parent.resolve().is_relative_to(base.resolve())


def copy(dst: Path, sources: Iterable[Source], home: str) -> list[Path]:
    """Write each source under dst with its mode and times; a file with no NUL byte gets home for __HOME__.

    A link at a target is replaced. Returns the targets whose folder is a link to outside dst; they stay unwritten.
    """
    refused: list[Path] = []
    for source in sources:
        target = dst / source.path
        if not _folder_inside(dst, target):
            refused.append(target)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        if source.link is not None or target.is_symlink():
            _remove(target)
        if source.link is not None:
            os.symlink(source.link, target)
            continue
        data = source.data
        if b"\0" not in data:
            data = data.replace(b"__HOME__", os.fsencode(home))
        with open(target, "wb") as file:
            file.write(data)
        os.chmod(target, stat.S_IMODE(source.mode))
        os.utime(target, ns=source.times)
    return refused


def _bytes_or_none(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except OSError:
        return None


def install_plists(agents: Path, plists: dict[str, bytes]) -> None:
    """Write each plist to agents when the installed bytes differ or the file is missing."""
    for name, data in plists.items():
        target = agents / name
        if _bytes_or_none(target) != data:
            agents.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)


def remove_files(base: Path, names: Iterable[str]) -> tuple[list[Path], list[Path]]:
    """Remove each base/name that is a file or a link.

    Returns the removed paths and the paths whose folder is a link to outside base; those stay.
    """
    present = [base / name for name in names if (base / name).is_symlink() or (base / name).is_file()]
    refused = [path for path in present if not _folder_inside(base, path)]
    removed = [path for path in present if path not in refused]
    for path in removed:
        path.unlink()
    return removed, refused
