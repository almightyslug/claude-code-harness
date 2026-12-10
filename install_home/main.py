"""Install the harness and personal/ into the Claude Code config folder, or list the installed personal entries.

Usage: main.py install <repo> <main checkout> <config folder> <home> <stamp>
       main.py entries <config folder>
"""
from __future__ import annotations

import sys
from pathlib import Path

import claude_md
import files
import settings

PERSONAL_SETTINGS = "personal/claude/settings.json"
FIX_LINE = "Fix the file and run install.sh again; nothing was changed."
ACCESS_LINE = "Fix the access and run install.sh again; nothing was changed."
LINK_LINE = "Fix the file or its link and run install.sh again."
DROPIN_LINE = (
    "widens the sandbox. Put sandbox paths, hosts and programs into personal/root/managed-settings.d/"
    " and run install-root.sh."
)
NOT_WRITTEN = "not written. Remove the link and run install.sh again."
NOT_REMOVED = "not removed. Remove the file by hand when it is no longer needed."


def _behind_link(path: Path, dst: Path, action: str) -> str:
    return f"WARNING: {path} is behind a link to a folder outside {dst}; {action}"


def _print_warnings(lines: list[str]) -> None:
    for line in lines:
        print(line, file=sys.stderr)


def _fail(text: str) -> int:
    print(f"install.sh: {text}", file=sys.stderr)
    return 1


def _live_settings(path: Path, home: str) -> settings.JsonObject | None:
    try:
        return settings.load(path, home)
    except (OSError, ValueError, settings.SettingsError):
        return None


def install(repo: Path, main: Path, dst: Path, home: str, stamp: str) -> int:
    """Run the home install; return 1 with one error line before any write when a check fails."""
    personal_root = main / "personal"
    agents = Path(home) / "Library" / "LaunchAgents"
    old = files.read_state(dst)
    _print_warnings(old.warnings)
    try:
        harness = files.harness_files(repo)
        personal = files.read_personal(personal_root)
    except OSError as error:
        return _fail(f"cannot read {error.filename}: {error.strerror}. {ACCESS_LINE}")
    harness_settings = settings.load(repo / "claude" / "settings.json", home) or {}
    live = _live_settings(dst / "settings.json", home)
    _print_warnings([
        f"WARNING: personal/{name} is not read. Put it under personal/claude/, personal/root/ or personal/launchd/."
        for name in personal.unread
    ])

    widened = settings.widening(harness_settings)
    if widened:
        return _fail(
            f"claude/settings.json must not widen the sandbox ({widened});"
            " the sandbox lives in personal/root/managed-settings.json"
        )
    try:
        personal_settings = settings.load(main / PERSONAL_SETTINGS, home)
        result = settings.final(harness_settings, personal_settings, live)
    except settings.SettingsError as error:
        return _fail(f"{PERSONAL_SETTINGS}: {error}. {FIX_LINE}")
    widened = settings.widening(result)
    if widened:
        return _fail(f"{PERSONAL_SETTINGS}: {widened}: {DROPIN_LINE}")

    personal_paths = {source.path for source in personal.files}
    harness_paths = {source.path for source in harness}
    stale = [path for path in old.claude if path not in personal_paths and path not in harness_paths]
    stale_plists = [name for name in old.launchd if name not in personal.plists]
    archive = dst / "backups" / f"pre-restore-{stamp}.tar.gz"
    saved = files.backup(dst, harness_paths | personal_paths | set(stale) | {claude_md.FILE_NAME}, archive)
    if saved:
        print(f"Saved {saved} existing files to {archive}")
    removed, kept = files.remove_files(dst, stale)
    removed += files.remove_files(agents, stale_plists)[0]
    for path in removed:
        print(f"Removed {path}: it is no longer in personal/.")
    _print_warnings([_behind_link(path, dst, NOT_REMOVED) for path in kept])
    unwritten = files.copy(dst, [source for source in harness if source.path != "settings.json"], home)
    for folder in ("gates", "state"):
        (dst / folder).mkdir(parents=True, exist_ok=True)
    print(f"Copied harness files to {dst}")
    unwritten += files.copy(dst, personal.files, home)
    _print_warnings([_behind_link(path, dst, NOT_WRITTEN) for path in unwritten])
    settings.write(dst / "settings.json", result)
    files.install_plists(agents, personal.plists)
    files.write_state(dst, sorted(personal_paths), sorted(personal.plists))
    if not personal.empty:
        count = len(personal.files) + len(personal.plists)
        merged = ", settings.json merged" if personal_settings is not None else ""
        print(f"Applied personal/: {count} files{merged}.")
    try:
        print(claude_md.ensure_import(dst))
    except OSError as error:
        path = dst / claude_md.FILE_NAME
        _print_warnings([f"WARNING: {path}: @HARNESS.md not added ({error.strerror}). {LINK_LINE}"])
    return 0


def entries(dst: Path) -> int:
    """Print the printable top-level names of the installed personal files, one per line, sorted."""
    state = files.read_state(dst)
    _print_warnings(state.warnings)
    names = sorted({path.split("/")[0] for path in state.claude})
    _print_warnings([f"WARNING: entry {name!r} has a control character; not linked." for name in names
                     if not name.isprintable()])
    for name in names:
        if name.isprintable():
            print(name)
    return 0


def main(argv: list[str]) -> int:
    if len(argv) == 6 and argv[0] == "install":
        return install(Path(argv[1]), Path(argv[2]), Path(argv[3]), argv[4], argv[5])
    if len(argv) == 2 and argv[0] == "entries":
        return entries(Path(argv[1]))
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
