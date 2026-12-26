"""Remove the old folders, images and build cache that the owner listed, and name what takes the space of a full disk."""
from __future__ import annotations

import glob
import json
import math
import os
import re
import shutil
import stat
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

AGE_LEVELS = 2
GB = 1_000_000_000
MIN_FREE_RANGE = (1, 50)
UNCHANGED_RANGE = (1, 720)
FOLDER_PATH = re.compile(r"~?(/[^/\0]+)+")
IMAGE_NAME = re.compile(r"[a-z0-9]+([._/-]+[a-z0-9]+)*")
DOCKER_SECONDS = 120
SYSTEM_LINKS = ("/tmp", "/var", "/etc")
RUNS_THERE = "a stage runs there"
NOT_REMOVED = "could not be removed"


@dataclass(frozen=True)
class Removable:
    path: str
    unchanged_hours: int


@dataclass(frozen=True)
class DockerRule:
    images: list[tuple[str, int]]
    build_cache_hours: int


@dataclass(frozen=True)
class DiskRule:
    min_free_percent: int
    removable: list[Removable]
    docker: DockerRule | None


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


@dataclass(frozen=True)
class Leftovers:
    """What a clean-up removed in bytes, and the listed folders that stayed with the reason."""

    removed: int
    kept: dict[tuple[str, str], list[Path]]
    skipped: dict[str, str]


def clean_up(rule: DiskRule, root: Path, runs_stage: Callable[[Path], bool],
             log: Callable[[dict], None]) -> Leftovers:
    """Remove each listed folder, image and build cache that is old enough, also when much of the disk is free.

    runs_stage tells whether a stage runs in a working copy; log takes one record for each entry of the list.
    """
    first = _free(root)
    kept: dict[tuple[str, str], list[Path]] = {}
    skipped: dict[str, str] = {}
    for entry in rule.removable:
        before = _free(root)
        removed, named = 0, []
        fixed, pattern = _split_path(entry.path)
        if _has_link(fixed):
            skipped[entry.path] = fixed
            folders = []
        else:
            folders = _found_folders(fixed, pattern, os.stat(root).st_dev)
        for folder in folders:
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
    if rule.docker is not None:
        _clean_docker(rule.docker, log)
    return Leftovers(max(_free(root) - first, 0), kept, skipped)


def shortage(rule: DiskRule, root: Path, left: Leftovers) -> str | None:
    """Return the text for the owner when too little of the disk of root is free after a clean-up, else None."""
    total, free = shutil.disk_usage(root).total, _free(root)
    if free >= total * rule.min_free_percent / 100:
        return None
    return _shortage(rule, total, free, left.removed, left.kept, left.skipped)


def _clean_docker(rule: DockerRule, log: Callable[[dict], None]) -> None:
    """Remove the old images and the old build cache; Docker keeps an image that a container uses."""
    try:
        for name, hours in rule.images:
            old = _old_images(name, hours)
            refused = [image for image in old if _docker("image", "rm", image).returncode != 0]
            log({"docker_images": name, "removed": len(old) - len(refused), "refused": refused})
        pruned = _docker("builder", "prune", "--all", "--force", "--filter", f"until={rule.build_cache_hours}h")
        pruned.check_returncode()
        log({"docker_build_cache": (pruned.stdout.strip().splitlines() or [""])[-1]})
    except subprocess.CalledProcessError as error:
        log({"docker_error": error.stderr.strip()})
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        log({"docker_error": str(error)})


def _old_images(name: str, hours: int) -> list[str]:
    listed = _docker("image", "ls", "--filter", f"reference={name}", "--format", "{{.Repository}}:{{.Tag}}")
    listed.check_returncode()
    images = [image for image in listed.stdout.split() if not image.endswith(":<none>")]
    moment = datetime.now(timezone.utc) - timedelta(hours=hours)
    built = {image: _last_build(image) for image in images}
    return [image for image, last in built.items() if last is not None and last < moment]


def _last_build(image: str) -> datetime | None:
    # A build from the cache keeps the time of creation and renews only the time of the tag.
    shown = _docker("image", "inspect", "--format", "[{{json .Created}}, {{json .Metadata.LastTagTime}}]", image)
    if shown.returncode != 0:  # another stage removed the image after the list was made
        return None
    return max(map(datetime.fromisoformat, json.loads(shown.stdout)))


def _docker(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=DOCKER_SECONDS)


def _rule(where: str, value: object) -> DiskRule:
    fields = _fields(where, value, ("min_free_percent", "removable"), ("docker",))
    if not isinstance(fields["removable"], list):
        raise ValueError(f"{where}: removable must be a list")
    entries = []
    for number, item in enumerate(fields["removable"], 1):
        name = f"{where}: removable {number}"
        entry = _fields(name, item, ("path", "unchanged_hours"))
        _real_folder(f"{name}: path", entry["path"])
        entries.append(Removable(entry["path"], _whole(f"{name}: unchanged_hours", entry["unchanged_hours"],
                                                       UNCHANGED_RANGE)))
    return DiskRule(_whole(f"{where}: min_free_percent", fields["min_free_percent"], MIN_FREE_RANGE), entries,
                    _docker_rule(f"{where}: docker", fields["docker"]) if "docker" in fields else None)


def _docker_rule(where: str, value: object) -> DockerRule:
    fields = _fields(where, value, ("images", "build_cache_hours"))
    if not isinstance(fields["images"], list):
        raise ValueError(f"{where}: images must be a list")
    images = []
    for number, item in enumerate(fields["images"], 1):
        name = f"{where}: images {number}"
        entry = _fields(name, item, ("name", "unchanged_hours"))
        if not isinstance(entry["name"], str) or not IMAGE_NAME.fullmatch(entry["name"]):
            raise ValueError(f"{name}: name must be the name of an image with no tag")
        images.append((entry["name"], _whole(f"{name}: unchanged_hours", entry["unchanged_hours"], UNCHANGED_RANGE)))
    return DockerRule(images, _whole(f"{where}: build_cache_hours", fields["build_cache_hours"], UNCHANGED_RANGE))


def _fields(where: str, value: object, names: tuple[str, ...], optional: tuple[str, ...] = ()) -> dict:
    if not isinstance(value, dict):
        raise ValueError(f"{where} must be an object with the fields {', '.join(names)}")
    for name in names:
        if name not in value:
            raise ValueError(f"{where}: the field {name} is missing")
    for name in value:
        if name not in (*names, *optional):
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
