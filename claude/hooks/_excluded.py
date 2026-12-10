"""Find a sandbox-excluded program inside a compound Bash command."""
from __future__ import annotations

import glob
import json
import os
import re
import shlex

from _shell import ParseError, command_word, parse

MANAGED_DIR = "/Library/Application Support/ClaudeCode"
_PREFIX = re.compile(r"^(?:[A-Za-z_][A-Za-z0-9_]*=\S*\s+)*(?:rtk\s+(?:proxy\s+)?)?")
DENIAL_TEXT = (
    "`{pattern}` runs outside the sandbox only when the whole command is one such call. "
    "Inside this command it runs in the sandbox and fails with a misleading error. "
    "Run it as its own Bash call: `{single}`. Put no |, &&, ;, cd or VAR= around it, "
    "and process its output in the next call."
)


def _patterns() -> list[str]:
    # HARNESS_ROOT_PREFIX is the folder that install-root.sh installs the managed settings under.
    managed = os.environ.get("HARNESS_ROOT_PREFIX", "") + MANAGED_DIR
    found: list[str] = []
    for path in [os.path.join(managed, "managed-settings.json"),
                 *sorted(glob.glob(os.path.join(managed, "managed-settings.d", "*.json")))]:
        try:
            with open(path, encoding="utf-8") as handle:
                data = json.load(handle)
            found += [p for p in data["sandbox"]["excludedCommands"] if isinstance(p, str)]
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return found


def _matches(words: list[str], pattern: str) -> bool:
    if pattern.endswith(" *"):
        head = pattern[:-2].split()
        return words[:len(head)] == head
    return words == pattern.split()


def excluded_denial(command: str) -> str | None:
    """Return the deny reason when an excluded program is part of a larger command, else None."""
    try:
        segments = parse(command)
    except ParseError:
        return None
    patterns = _patterns()
    for seg in segments:
        words = command_word(seg)
        pattern = next((p for p in patterns if _matches(words, p)), None)
        if pattern is None:
            continue
        # The rtk hook can add an rtk prefix to a single command before this check sees it.
        plain = words == seg.argv or seg.argv[:1] == ["rtk"]
        if len(segments) == 1 and not seg.assigns and plain:
            return None
        # The raw text keeps redirections such as 2>&1; env, sudo and xargs prefixes need the bare words.
        single = _PREFIX.sub("", seg.raw) if plain else shlex.join(words)
        return DENIAL_TEXT.format(pattern=pattern, single=single)
    return None
