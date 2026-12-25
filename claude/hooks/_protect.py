"""Harness paths that only the owner or the hooks write, and the denial texts for agent writes to them."""
from __future__ import annotations

import fnmatch
import functools
import os
import re

HOME = os.path.realpath(os.path.expanduser("~"))
KILL_SWITCH = os.path.join(HOME, ".claude", "harness.off")
STATE_DIR = os.path.join(HOME, ".claude", "state", "config-gate")
GRANT_DIR = os.path.join(HOME, ".claude", "state", "stage-grants")
DISK_LIST = os.path.join(HOME, ".claude", "disk-space.json")
RAW_PROTECTED = ("harness.off", "state/config-gate", "state/stage-grants")

KILL_TEXT = "the kill switch is for the owner. To switch the guards off, the owner runs: touch ~/.claude/harness.off"
MARKS_TEXT = "approval marks are written by the hooks only"
DISK_LIST_TEXT = (
    "only the owner changes the list of folders that the harness may remove: "
    "the owner edits personal/claude/disk-space.json of the harness and runs ./install.sh"
)
_GLOB_CHARACTERS = "*?[{"
MAX_PATTERN_LENGTH = 8192
MAX_BRACE_EXPANSIONS = 4096
MAX_EXPANSION_CHARACTERS = 1 << 21
_words_left = MAX_BRACE_EXPANSIONS
_characters_left = MAX_EXPANSION_CHARACTERS


def named_text(matched: str) -> str:
    """Return the denial text for a Bash command whose text holds the protected string matched."""
    return (
        "this command names a protected path of the harness (" + matched + "). "
        "Every Bash command that names it is denied, also a search, a listing or a commit message. "
        "Search with the Grep tool, and write the commit message without the path."
    )


def check_failed_text(exc: Exception) -> str:
    """Return the denial text for a command on which the protected path match raised exc."""
    return (
        f"the check for protected paths of the harness failed on this command "
        f"({type(exc).__name__}: {str(exc)[:300]}). The command is denied; write it in a simpler form."
    )


def hits(target: str, protected: str) -> bool:
    """Tell whether target is protected, under it, or an ancestor of it, in any letter case; both are real paths."""
    target, protected = target.lower(), protected.lower()
    return _within(target, protected) or _within(protected, target)


def is_pattern(target: str) -> bool:
    """Tell whether target holds a glob or brace character."""
    return any(char in target for char in _GLOB_CHARACTERS)


@functools.lru_cache(maxsize=None)
def pattern_hits(pattern: str, protected: str) -> bool:
    """Tell whether the glob pattern matches protected, a path under it, or its ancestor of the same depth.

    Letter case is ignored. Raises ValueError when the pattern is longer than MAX_PATTERN_LENGTH, or when
    the brace expansions of the process exceed MAX_BRACE_EXPANSIONS words or MAX_EXPANSION_CHARACTERS characters.
    """
    wanted = _components(protected)
    return any(
        all(_component_matches(part, name) for part, name in zip(parts, wanted))
        for parts in _resolved_expansions(pattern)
    )


def name_denial(path: str) -> str | None:
    """Return the denial text when a component of path is a protected name in any letter case, else None."""
    parts = {part.lower() for part in path.split(os.sep)}
    if os.path.basename(KILL_SWITCH) in parts:
        return KILL_TEXT
    if parts & {os.path.basename(STATE_DIR), os.path.basename(GRANT_DIR)}:
        return MARKS_TEXT
    return None


def protected_denial(real: str) -> str | None:
    """Return the denial text for a write to the real path, or None when it reaches no protected path."""
    match = pattern_hits if is_pattern(real) else hits
    named = name_denial(real)
    if named == KILL_TEXT or match(real, os.path.realpath(KILL_SWITCH)):
        return KILL_TEXT
    if named or any(match(real, os.path.realpath(folder)) for folder in (STATE_DIR, GRANT_DIR)):
        return MARKS_TEXT
    if match(real, os.path.realpath(DISK_LIST)):
        return DISK_LIST_TEXT
    return None


def raw_protected(command: str) -> str | None:
    """Return the command text that matches the first string of RAW_PROTECTED in any letter case, or None."""
    for name in RAW_PROTECTED:
        match = re.search(re.escape(name), command, re.IGNORECASE)
        if match:
            return match.group(0)
    return None


def _within(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder.rstrip(os.sep) + os.sep)


def _components(path: str) -> list[str]:
    return [part for part in path.split(os.sep) if part]


def _component_matches(part: str, name: str) -> bool:
    # The shell matches a leading dot only with a pattern that starts with a dot.
    if name.startswith(".") and not part.startswith("."):
        return False
    if not is_pattern(part):
        return name.lower() == part.lower()
    return _glob_regex(part.lower()).match(name.lower()) is not None


# fnmatch keeps only a small cache of compiled patterns, and each expansion is matched against several paths.
@functools.lru_cache(maxsize=None)
def _glob_regex(pattern: str) -> re.Pattern[str]:
    return re.compile(fnmatch.translate(pattern))


@functools.lru_cache(maxsize=None)
def _resolved_expansions(pattern: str) -> tuple[list[str], ...]:
    resolved = []
    for expanded in _expand_braces(pattern):
        parts = _components(expanded)
        literal = next((i for i, part in enumerate(parts) if is_pattern(part)), len(parts))
        resolved.append(_components(os.path.realpath(os.sep + os.sep.join(parts[:literal]))) + parts[literal:])
    return tuple(resolved)


def _expand_braces(pattern: str) -> list[str]:
    global _words_left
    if len(pattern) > MAX_PATTERN_LENGTH:
        # os.path.realpath of each expansion takes time that grows with the square of its length.
        raise ValueError(f"the pattern exceeds {MAX_PATTERN_LENGTH} characters")
    _charge(pattern, 1)
    expanded: list[str] = []
    pending = [pattern]
    while pending:
        current = pending.pop()
        bounds = _brace_group(current)
        if bounds is None:
            expanded.append(current)
            continue
        head, tail = current[:bounds[0]], current[bounds[-1] + 1:]
        for left, right in reversed(list(zip(bounds, bounds[1:]))):
            word = head + current[left + 1:right] + tail
            # Each pending word yields at least one word, so this count never exceeds the final count.
            _charge(word, len(expanded) + len(pending) + 1)
            pending.append(word)
    _words_left -= len(expanded)
    return expanded


def _charge(word: str, words: int) -> None:
    global _words_left, _characters_left
    if words > _words_left:
        _exhaust(f"the brace expansion exceeds {MAX_BRACE_EXPANSIONS} words")
    if len(word) + 1 > _characters_left:
        _exhaust(f"the brace expansion exceeds {MAX_EXPANSION_CHARACTERS} characters")
    _characters_left -= len(word) + 1


def _exhaust(message: str) -> None:
    global _words_left, _characters_left
    # Later matches of the same process fail at once, so a command with many words stays within the bound.
    _words_left = _characters_left = 0
    raise ValueError(message)


def _brace_group(pattern: str) -> list[int] | None:
    """Return the positions of the opening brace, the top-level commas and the closing brace of the first group."""
    groups: list[list[int]] = []
    open_groups: list[list[int]] = []
    for index, char in enumerate(pattern):
        if char == "{":
            open_groups.append([index])
        elif char == "," and open_groups:
            open_groups[-1].append(index)
        elif char == "}" and open_groups:
            group = open_groups.pop()
            if len(group) > 1:
                groups.append([*group, index])
    return min(groups) if groups else None
