"""Shared path helpers for the focus and config-gate hooks."""
from __future__ import annotations

import fnmatch
import glob
import hashlib
import json
import os
import re
import subprocess
import time

from _protect import GRANT_DIR, STATE_DIR, hits, is_pattern, pattern_hits

ALWAYS_ALLOWED = ["PARKED.md", ".claude/focus/*", ".superpowers/*", "docs/superpowers/*"]
SAFE_BUILD_DIRS = {
    "node_modules", "dist", "build", ".venv", "venv", "__pycache__", ".pytest_cache",
    ".mypy_cache", ".ruff_cache", "coverage", "target", ".next", ".turbo", ".superpowers",
}
HOME = os.path.realpath(os.path.expanduser("~"))
MAX_AGE_SECONDS = 24 * 3600
STAGE_SESSION_VAR = "HARNESS_STAGE_SESSION"
PROMPT_STALE_SECONDS = 120

GUARD_TEXT = (
    "this edits a guard of the harness ({path}). "
    "Approving allows edits of this one file for the rest of this session."
)
FOLDER_TEXT = "this edits the guard folder {path} of the harness. Approving allows this one command."
REPEAT_TEXT = (
    "the approval prompt for {path} was shown less than 2 minutes ago. "
    "If the prompt is still open, wait for the owner's answer; "
    "if the owner declined it, retry after 2 minutes."
)
SEPARATE_TEXT = "Guard files of the harness (~/.claude/hooks/, settings files) ask separately."


def project_root(cwd: str) -> str:
    """Return the git top level of cwd, or cwd itself outside a repo."""
    try:
        out = subprocess.run(
            ["git", "-C", cwd, "rev-parse", "--show-toplevel"],
            capture_output=True, text=True, timeout=5,
        ).stdout.strip()
    except Exception:
        out = ""
    return os.path.realpath(out or cwd)


def main_repo_root(cwd: str) -> str | None:
    """Return the main repository root of cwd, or None outside git."""
    try:
        out = subprocess.run(
            ["git", "-C", cwd, "rev-parse", "--git-common-dir"],
            capture_output=True, text=True, timeout=5,
        ).stdout.strip()
    except Exception:
        return None
    if not out:
        return None
    common = os.path.realpath(os.path.join(cwd, out))
    return os.path.dirname(common)


def marker_root(cwd: str) -> str:
    """Return the main repository root of cwd, or its project root outside git."""
    return main_repo_root(cwd) or project_root(cwd)


def repo_key(root: str) -> str:
    """Return the file name stem that identifies a repository root."""
    return re.sub(r"[^A-Za-z0-9]", "-", root).strip("-")


def focus_file(root: str, session_id: str) -> str:
    """Return the path of the focus contract of one session."""
    return os.path.join(root, ".claude", "focus", f"{session_id}.json")


def load_focus(root: str, session_id: str) -> dict | None:
    """Return the focus contract of the session, or None when it has none.

    Raises ValueError when the file exists and cannot be read as JSON.
    """
    path = focus_file(root, session_id)
    if not os.path.exists(path):
        return None
    try:
        with open(path) as fh:
            return json.load(fh)
    except Exception as exc:
        raise ValueError(str(exc)) from exc


def entry_matches(rel: str, entry: str) -> bool:
    """Tell whether the repo-relative path rel is the file entry, or lies under a folder entry (ends with /)."""
    if entry.endswith("/"):
        return rel.startswith(entry)
    return rel == entry


def focus_allows(root: str, focus: dict, target: str, bash: bool = False) -> bool:
    """Tell whether the focus contract permits a write to target.

    With bash=True a path under a build or cache directory is also permitted.
    """
    rel = os.path.relpath(target, root)
    for pattern in list(focus.get("files") or []) + ALWAYS_ALLOWED:
        if entry_matches(rel, pattern) or fnmatch.fnmatch(rel, pattern):
            return True
    return bash and any(part in SAFE_BUILD_DIRS for part in rel.split(os.sep))


def is_protected(path: str, cwd: str, root: str) -> bool:
    """Tell whether path is agent configuration that needs one approval per session."""
    real = os.path.realpath(path if os.path.isabs(path) else os.path.join(cwd, path))
    claude_home = os.path.join(HOME, ".claude")
    if real == claude_home or real.startswith(claude_home + os.sep):
        return True
    if not real.startswith(root + os.sep):
        return False
    rel = os.path.relpath(real, root)
    if rel.startswith(os.path.join(".claude", "focus") + os.sep):
        return False
    if rel == ".claude" or rel.startswith(".claude" + os.sep):
        return True
    return os.path.basename(rel) == "CLAUDE.md" or rel == ".mcp.json"


def marker_path(session_id: str, root: str) -> str:
    """Return the approval marker path for a session and project."""
    digest = hashlib.sha1(root.encode()).hexdigest()[:12]
    return os.path.join(STATE_DIR, f"{session_id}__{digest}")


def spec_records(root: str) -> list[str]:
    """Return the real paths of the existing spec records of the main repository of root."""
    main = main_repo_root(root)
    if main is None:
        return []
    pattern = os.path.join(glob.escape(main), ".superpowers", "stages", "*", "spec.json")
    return [os.path.realpath(path) for path in sorted(glob.glob(pattern))]


def guard_roots(root: str) -> list[str]:
    """Return the real paths of the guard folder, the four settings files and the spec records for a project root."""
    claude_home = os.path.join(HOME, ".claude")
    paths = [os.path.join(claude_home, "hooks")]
    for folder in (claude_home, os.path.join(root, ".claude")):
        paths += [os.path.join(folder, "settings.json"), os.path.join(folder, "settings.local.json")]
    return [os.path.realpath(path) for path in paths] + spec_records(root)


def ungranted_guards(session_id: str, root: str, guards: list[str]) -> list[str]:
    """Return the guard paths that the stage grant of the session does not cover: all, or the spec records."""
    if not has_grant(session_id):
        return guards
    records = {record.lower() for record in spec_records(root)}
    return [guard for guard in guards if guard.lower() in records]


def guard_hits(real: str, root: str) -> list[str]:
    """Return the guard paths that a write to the real path or glob pattern reaches, in any letter case.

    A literal folder that holds a pattern under a guard root ends with a separator.
    """
    roots = guard_roots(root)
    if is_pattern(real):
        folder = _pattern_folder(real)
        found = [folder + os.sep if _inside(folder, guard) else guard for guard in roots if pattern_hits(real, guard)]
    elif any(_inside(real, guard) for guard in roots):
        return [real]
    else:
        found = [guard for guard in roots if hits(real, guard)]
    return list(dict.fromkeys(found))


def has_grant(session_id: str) -> bool:
    """Tell whether a stage grant lets the session edit agent configuration, guard files included."""
    return os.path.isfile(os.path.join(GRANT_DIR, session_id))


def guard_mark_path(session_id: str, mark_root: str, real: str) -> str:
    """Return the approval mark path of one guard file for a session and project."""
    return marker_path(session_id, mark_root) + "__" + hashlib.sha1(real.encode()).hexdigest()[:12]


def claim_prompt(session_id: str, mark_root: str, real: str) -> bool:
    """Create the "prompt shown" mark of a guard file; return False when a fresh one exists."""
    path = guard_mark_path(session_id, mark_root, real) + ".prompt"
    for _ in range(2):
        try:
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            return True
        except FileExistsError:
            if not _remove_stale(path):
                return False
    return False


def release_prompt(session_id: str, mark_root: str, real: str) -> None:
    """Remove the "prompt shown" mark of a guard file."""
    try:
        os.remove(guard_mark_path(session_id, mark_root, real) + ".prompt")
    except FileNotFoundError:
        pass


def guard_asks(
    session_id: str, mark_root: str, root: str, guards: list[str],
) -> tuple[list[tuple[str, bool]], str | None]:
    """Claim the prompts of the guard paths that ask.

    Returns the shown path and the folder flag of each ask, and the shown path of
    a guard file whose prompt is open, else None. With an open prompt no claim of
    this call stays.
    """
    guards = ungranted_guards(session_id, root, guards)
    asks: list[tuple[str, bool]] = []
    claimed: list[str] = []
    for guard in guards:
        shown = display_path(guard, root)
        if _is_guard_folder(guard, root):
            asks.append((shown, True))
        elif os.path.exists(guard_mark_path(session_id, mark_root, guard)):
            continue
        elif claim_prompt(session_id, mark_root, guard):
            claimed.append(guard)
            asks.append((shown, False))
        else:
            for path in claimed:
                release_prompt(session_id, mark_root, path)
            return [], shown
    return asks, None


def approve_guards(session_id: str, mark_root: str, root: str, guards: list[str]) -> None:
    """Write the approval mark of each guard file and release the prompt marks of the guard paths."""
    for guard in guards:
        if not _is_guard_folder(guard, root):
            with open(guard_mark_path(session_id, mark_root, guard), "w"):
                pass
        release_prompt(session_id, mark_root, guard)


def display_path(real: str, root: str) -> str:
    """Return real relative to the project root, as ~/ plus the path under the home folder, else absolute."""
    real = real.rstrip(os.sep) or os.sep
    if real.startswith(root + os.sep):
        return os.path.relpath(real, root)
    if real.startswith(HOME + os.sep):
        return "~/" + os.path.relpath(real, HOME)
    return real


def _inside(path: str, folder: str) -> bool:
    # hits also holds for an ancestor; of two normalized paths, the one inside has more separators.
    return hits(path, folder) and path.count(os.sep) >= folder.count(os.sep)


def _pattern_folder(pattern: str) -> str:
    parts = pattern.split(os.sep)
    literal = next(i for i, part in enumerate(parts) if is_pattern(part))
    return os.path.realpath(os.sep.join(parts[:literal]) or os.sep)


def _is_guard_folder(guard: str, root: str) -> bool:
    hooks = guard_roots(root)[0]
    return guard.endswith(os.sep) or os.path.isdir(guard) or guard.lower() == hooks.lower()


def _remove_stale(path: str) -> bool:
    try:
        if time.time() - os.path.getmtime(path) <= PROMPT_STALE_SECONDS:
            return False
        os.remove(path)
    except FileNotFoundError:
        pass
    return True


def cleanup() -> None:
    """Remove approval markers older than 24 hours."""
    now = time.time()
    try:
        for name in os.listdir(STATE_DIR):
            full = os.path.join(STATE_DIR, name)
            if now - os.path.getmtime(full) > MAX_AGE_SECONDS:
                os.remove(full)
    except Exception:
        pass
