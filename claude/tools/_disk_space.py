"""Remove folders that the owner listed while the disk is too full, and name what still takes the space."""
from __future__ import annotations

import glob
import json
import math
import os
import re
import shutil
import stat
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

AGE_LEVELS = 2
GB = 1_000_000_000
MIN_FREE_RANGE = (1, 50)
UNCHANGED_RANGE = (1, 720)
FOLDER_PATH = re.compile(r"~?(/[^/\0]+)+")
SYSTEM_LINKS = ("/tmp", "/var", "/etc")
RUNS_THERE = "a stage runs there"
NOT_REMOVED = "could not be removed"


@dataclass(frozen=True)
class Removable:
    path: str
    unchanged_hours: int


@dataclass(frozen=True)
class DiskRule:
    min_free_percent: int
    removable: list[Removable]


def read_rule(path: Path, root: Path) -> DiskRule | None:
    """Return the rule of the longest folder in the file that holds root, or None without one.

    Raises ValueError that names the field when any part of the file has a defect.
    """
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as error:
        raise ValueError(f"{path} cannot be read: {error}") from error
    if not isinstance(data, dict):
        raise ValueError(f"{path}: the file must map each folder to its rule")
    rules = {_real_folder(f"{path}: the key", key): _rule(f"{path}: {key}", value) for key, value in data.items()}
    real = Path(os.path.realpath(root))
    holding = [folder for folder in rules if real.is_relative_to(folder)]
    return rules[max(holding, key=lambda folder: len(folder.parts))] if holding else None


def make_room(rule: DiskRule, root: Path, runs_stage: Callable[[Path], bool],
              log: Callable[[dict], None]) -> str | None:
    """Remove listed folders, oldest first, until enough of the disk of root is free.

    runs_stage tells whether a stage runs in a working copy; log takes one record for each entry that was used.
    Return None when enough is free, else the text for the owner.
    """
    total, first = shutil.disk_usage(root).total, _free(root)
    limit = total * rule.min_free_percent / 100
    kept: dict[tuple[str, str], list[Path]] = {}
    skipped: dict[str, str] = {}
    for entry in rule.removable:
        before = _free(root)
        if before >= limit:
            return None
        removed, named = 0, []
        fixed, pattern = _split_path(entry.path)
        if _has_link(fixed):
            skipped[entry.path] = fixed
            folders = []
        else:
            folders = _found_folders(fixed, pattern, os.stat(root).st_dev)
        for folder in folders:
            if _free(root) >= limit:
                break
            if _has_link(str(folder)):
                skipped.setdefault(entry.path, str(folder))
                continue
            in_copy, gone = False, False
            try:
                in_copy = any((path / ".git").exists() for path in folder.parents)
                why = _hindrance(folder, entry, root, runs_stage)
                if why is None:
                    _remove(folder)
                    gone, why = not os.path.lexists(folder), NOT_REMOVED
            except OSError:
                why = NOT_REMOVED
            if gone:
                removed += 1
                named += [str(folder)] if in_copy else []
            elif os.path.lexists(folder):
                kept.setdefault((str(folder) if in_copy else entry.path, why), []).append(folder)
        log({"disk_space": entry.path, "removed": removed, "free_gb_before": _tenths(before / GB),
             "free_gb_after": _tenths(_free(root) / GB), "folders": named, "link": skipped.get(entry.path)})
    free = _free(root)
    return None if free >= limit else _shortage(rule, total, free, max(free - first, 0), kept, skipped)


def _rule(where: str, value: object) -> DiskRule:
    fields = _fields(where, value, ("min_free_percent", "removable"))
    if not isinstance(fields["removable"], list):
        raise ValueError(f"{where}: removable must be a list")
    entries = []
    for number, item in enumerate(fields["removable"], 1):
        name = f"{where}: removable {number}"
        entry = _fields(name, item, ("path", "unchanged_hours"))
        _real_folder(f"{name}: path", entry["path"])
        entries.append(Removable(entry["path"], _whole(f"{name}: unchanged_hours", entry["unchanged_hours"],
                                                       UNCHANGED_RANGE)))
    return DiskRule(_whole(f"{where}: min_free_percent", fields["min_free_percent"], MIN_FREE_RANGE), entries)


def _fields(where: str, value: object, names: tuple[str, ...]) -> dict:
    if not isinstance(value, dict):
        raise ValueError(f"{where} must be an object with the fields {', '.join(names)}")
    for name in names:
        if name not in value:
            raise ValueError(f"{where}: the field {name} is missing")
    for name in value:
        if name not in names:
            raise ValueError(f"{where}: the field {name} is unknown")
    return value


def _whole(where: str, value: object, limits: tuple[int, int]) -> int:
    if type(value) is not int or not limits[0] <= value <= limits[1]:
        raise ValueError(f"{where} must be a whole number from {limits[0]} to {limits[1]}")
    return value


def _real_folder(where: str, value: object) -> Path:
    if not isinstance(value, str) or not FOLDER_PATH.fullmatch(value):
        raise ValueError(f"{where} must be a path that starts with / or ~/ and names a folder")
    return Path(os.path.realpath(os.path.expanduser(value)))


def _free(root: Path) -> int:
    return shutil.disk_usage(root).free


def _split_path(path: str) -> tuple[str, str]:
    """Return a listed path up to its first name with a star, with the permitted links resolved, and the rest."""
    expanded = os.path.expanduser(path)
    for link in (os.path.expanduser("~"), *SYSTEM_LINKS):
        if expanded.startswith(link + "/"):
            expanded = os.path.realpath(link) + expanded[len(link):]
            break
    parts = expanded.split("/")
    stars = next((index for index, part in enumerate(parts) if "*" in part), len(parts))
    return "/".join(parts[:stars]) or "/", "/".join(parts[stars:])


def _has_link(path: str) -> bool:
    return os.path.realpath(path) != path


def _found_folders(fixed: str, pattern: str, device: int) -> list[Path]:
    """Return the folders on the device that a split path names, by the time of their own last change."""
    escaped = re.sub(r"[?\[]", r"[\g<0>]", pattern)
    names = glob.iglob(os.path.join(glob.escape(fixed), escaped), include_hidden=True) if pattern else [fixed]
    found = []
    for name in names:
        try:
            info = os.lstat(name)
        except OSError:
            continue
        if stat.S_ISDIR(info.st_mode) and info.st_dev == device:
            found.append((info.st_mtime, name))
    return [Path(name) for _, name in sorted(found)]


def _remove(folder: Path) -> None:
    # A link that replaces a part of the path after the check does not move the removal.
    parent = os.open(folder.parent, os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW_ANY", 0))
    try:
        shutil.rmtree(folder.name, ignore_errors=True, dir_fd=parent)
    finally:
        os.close(parent)


def _hindrance(folder: Path, entry: Removable, root: Path, runs_stage: Callable[[Path], bool]) -> str | None:
    """Return why a folder must stay, or None when it can go."""
    copies = [path for path in (folder, *folder.parents) if (path / ".git").exists()]
    if any(map(runs_stage, copies)) or root.is_relative_to(folder):
        return RUNS_THERE
    unchanged = _unchanged_since(folder, time.time() - entry.unchanged_hours * 3600, AGE_LEVELS)
    return None if unchanged else f"changed in the last {_count(entry.unchanged_hours, 'hour')}"


def _unchanged_since(folder: Path, moment: float, levels: int) -> bool:
    if os.lstat(folder).st_mtime > moment:
        return False
    if levels == 0:
        return True
    with os.scandir(folder) as entries:
        below = [Path(entry.path) for entry in entries if entry.is_dir(follow_symlinks=False)]
    return all(_unchanged_since(path, moment, levels - 1) for path in below)


def _shortage(rule: DiskRule, total: int, free: int, removed: int, kept: dict[tuple[str, str], list[Path]],
              skipped: dict[str, str]) -> str:
    limit = total * rule.min_free_percent / 100
    items = sorted(((sum(map(_size, folders)), path, len(folders), why) for (path, why), folders in kept.items()),
                   reverse=True)
    listed = "; ".join(f"{path}: {_count(count, 'folder')}, {size / GB:.1f} GB, {why}"
                       for size, path, count, why in items)
    links = "; ".join(f"{path} ({place})" for path, place in skipped.items())
    left = " ".join(filter(None, (listed and f"Still there from your list: {listed}.",
                                  links and f"Skipped, because a link is in the path: {links}.")))
    left = left or "Nothing from your list is left, so something else takes the space."
    return (f"Only {_tenths(free * 100 / total)} percent of the disk is free ({_tenths(free / GB)} GB), and this project "
            f"needs {rule.min_free_percent} percent ({limit / GB:.1f} GB). Removed now: {removed / GB:.1f} GB. {left} "
            f"Free {math.ceil((limit - free) / GB)} GB, then start the stage again.")


def _size(folder: Path) -> int:
    """Return the bytes that a folder takes on the disk; a file with several names counts once."""
    blocks = {}
    for base, _, names in os.walk(folder):
        for name in names:
            try:
                info = os.lstat(os.path.join(base, name))
            except OSError:
                continue
            blocks[info.st_ino] = info.st_blocks * 512
    return sum(blocks.values())


def _tenths(value: float) -> float:
    """Return the value cut to one decimal, so a disk just below the limit never shows the limit."""
    return math.floor(value * 10) / 10


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}" if number == 1 else f"{number} {noun}s"
