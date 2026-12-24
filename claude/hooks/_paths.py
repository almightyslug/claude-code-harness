"""Shared path helpers for the focus and config-gate hooks."""
from __future__ import annotations

import fnmatch
import glob
import hashlib
import json
import os
import re
import subprocess
import sys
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
OWNER_FOLDERS = {".git", ".githooks", ".husky", ".github", ".claude"}
TOOLS_DIR = os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "tools")
_CONTROL_CHARACTER = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_PLAIN_NAME = re.compile(r"[\w./@+ -]+")
_PLAIN_WORD = re.compile(r"""(?:[\w./@+-]|'[\w./@+ -]*'|"[\w./@+ -]*")+""")
# Plain characters, quotes, escapes, ~ and variables: the guard resolves such a word to its one path.
_RESOLVED_WORD = re.compile(r"""(?:[\w./@+ '"\\~$-]|\$\{\w+\})+""")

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
INPUT_DENIAL = (
    "The edit is refused: the guard could not read the tool input ({cause}). Try the edit once more. "
    "When it is refused again, hand back blocked with this text."
)
PLAIN_NAME_TEXT = (
    "{word} is not one plain name for the shell, so this command can change other files. "
    "Write the command again with the plain name of each file: letters, digits and . _ / - + @, in quotes for a "
    "space. Change a file whose real name holds another character with the Edit or Write tool."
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

    Raises ValueError when the file exists and holds no focus contract that can be read.
    """
    path = focus_file(root, session_id)
    if not os.path.exists(path):
        return None
    try:
        with open(path) as fh:
            focus = json.load(fh)
    except Exception as exc:
        raise ValueError(str(exc)) from exc
    if not isinstance(focus, dict):
        raise ValueError("the file is not a JSON object")
    files, widened = focus.get("files", []), focus.get("widened", [])
    if not isinstance(files, list) or not all(isinstance(entry, str) for entry in files):
        raise ValueError("files is not a list of strings")
    if not isinstance(widened, list) or not all(
        isinstance(entry, dict) and isinstance(entry.get("path"), str) for entry in widened
    ):
        raise ValueError("widened is not a list of objects with a string path")
    return focus


def entry_matches(rel: str, entry: str) -> bool:
    """Tell whether the repo-relative path rel is the file entry, or lies under a folder entry (ends with /)."""
    if entry.endswith("/"):
        return rel.startswith(entry)
    return rel == entry


def request_rel(root: str, path: str) -> str:
    """Return the repo-relative path of the file that path names; root is a resolved repository root.

    Raises ValueError with the cause when path names no file inside the repository. The file may be missing.
    """
    if not path.strip():
        raise ValueError("the path is empty")
    if _CONTROL_CHARACTER.search(path):
        raise ValueError("the path holds a control character")
    real = os.path.realpath(os.path.join(root, path))
    if real != root and not real.startswith(root + os.sep):
        raise ValueError("the path is outside the repository")
    if path.endswith(os.sep) or os.path.isdir(real):
        raise ValueError("the path is a folder: name the files")
    return os.path.relpath(real, root)


def owner_path(root: str, path: str) -> bool:
    """Tell whether path, resolved inside the resolved repository root, is a protected file that only the owner opens."""
    real = os.path.realpath(os.path.join(root, path))
    # macOS matches file names by Unicode case folding, which lower() does not cover: ".hu\u017fky" opens ".husky".
    rel = os.path.relpath(real, root).casefold()
    if rel.split(os.sep)[0] in OWNER_FOLDERS or os.path.basename(rel) == "claude.md" or rel == ".mcp.json":
        return True
    if is_protected(real, root, root):
        return True
    if any(hits(real.casefold(), guard.casefold()) for guard in guard_roots(root)):
        return True
    return os.path.isfile(os.path.join(root, "claude", "tools", "guard_paths.py")) and is_harness_guard(rel)


def plain_word(word: str) -> bool:
    """Tell whether a raw shell word, quotes included, is one plain name that no shell expands."""
    return _PLAIN_WORD.fullmatch(word) is not None


def focus_denial(root: str, focus: dict, target: str, focus_path: str, word: str | None = None) -> str:
    """Return the denial text for a write to the real path target that the focus contract at focus_path refuses.

    word is the raw shell word that names the target.
    """
    rel = os.path.relpath(target, root)
    if os.environ.get(STAGE_SESSION_VAR):
        if word is not None and not plain_word(word) and (_is_added(focus, rel) or not _can_request(word, rel)):
            return PLAIN_NAME_TEXT.format(word=word)
        who = (
            "This is a protected file: the stage refuses it, and you finish without it. When the work cannot be "
            "finished without it, hand back blocked and name the file."
            if owner_path(root, target) else "The stage decides and resumes you."
        )
        return (
            f"{rel} is not in the file list of this task. When the task needs this file, hand back needs_decision "
            f"with one focus_requests item: path {rel}, and why the task needs it as reason. {who} "
            "When the task does not need it, write one line in PARKED.md and go on."
        )
    listed = ", ".join(focus.get("files", [])) or "(none)"
    return (
        f"{rel} is outside the focus contract. Focus files: {listed}. "
        f"Symptom: {focus.get('symptom', '')}. "
        "Write the finding as one line in PARKED.md and continue inside the focus. "
        f"Only the user can widen the focus: ask, and after an explicit yes add the path to {focus_path}."
    )


def unreadable_focus(focus_path: str, cause: str) -> str:
    """Return the denial text for a write while the focus contract at focus_path cannot be read."""
    if os.environ.get(STAGE_SESSION_VAR):
        return (
            f"The edit is refused: the file list of this task cannot be read ({cause}). "
            "Hand back blocked with this text."
        )
    return f"{focus_path} is unreadable ({cause}). Fix or delete it before editing."


def focus_allows(root: str, focus: dict, target: str, word: str | None = None) -> bool:
    """Tell whether the focus contract permits a write to target.

    word is the raw shell word that names the target. With a word, a path under a build or cache directory is
    also permitted, and an added file is permitted only when the word is its plain name.
    """
    rel = os.path.relpath(target, root)
    if (word is None or plain_word(word)) and _is_added(focus, rel):
        return True
    for pattern in focus.get("files", []) + ALWAYS_ALLOWED:
        if entry_matches(rel, pattern) or fnmatch.fnmatch(rel, pattern):
            return True
    return word is not None and any(part in SAFE_BUILD_DIRS for part in rel.split(os.sep))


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


def is_harness_guard(rel: str) -> bool:
    """Tell whether the path relative to a harness checkout guards the approval of the owner."""
    sys.path.insert(0, TOOLS_DIR)
    try:
        from guard_paths import is_guard
    except ImportError:
        return True
    return is_guard(rel)


def _is_added(focus: dict, rel: str) -> bool:
    return rel in [entry["path"] for entry in focus.get("widened", [])]


def _can_request(word: str, rel: str) -> bool:
    return _RESOLVED_WORD.fullmatch(word) is not None and _PLAIN_NAME.fullmatch(rel) is not None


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
