"""Secret and personal text scan of the lines that a git commit takes in."""
from __future__ import annotations

import os
import re
import subprocess

KEY_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("private key", re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----")),
    ("GitHub token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{16,}")),
    ("GitHub token", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{16,}")),
    ("AWS access key id", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("Anthropic key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{16,}")),
    ("Slack token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{16,}")),
]
ALLOW_MARKER = "secret-scan: allow"
LOCAL_PATTERNS = os.path.join("~", ".claude", "local", "public-deny.txt")
PUBLIC_MARKER = ".public-scan"
SCAN_LIMIT_BYTES = 1024 * 1024
SECRET_TEXT_HEAD = "the commit contains a key of a known format or personal text:"
SECRET_TEXT_TAIL = (
    "Remove each key or personal text from the file or the message, stage the file again and run the commit "
    "again. Tell the owner: a real key must be rotated."
)
UNREADABLE_TEXT = (
    "the secret scan cannot read what this commit takes in, because the command sets a git index, "
    "repository or work-tree override, or runs git add in another folder. "
    "Run a plain git commit in the folder of the repository."
)
LARGE_TEXT = (
    "the commit adds more than 1 MB of lines, too much for the secret scan. "
    "Approving runs this commit without the scan."
)

EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
_BINARY_PROBE_BYTES = 8000
_GIT = ["git", "-c", "core.quotePath=false"]
_HUNK = re.compile(r"^@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_COMMIT_VALUE_LONG = {
    "--message", "--file", "--author", "--date", "--template", "--fixup", "--squash",
    "--reuse-message", "--reedit-message", "--cleanup", "--trailer",
}
_COMMIT_VALUE_SHORT = "mFCct"
_COMMIT_ATTACHED_SHORT = "uS"


def _git(directory: str, *args: str) -> bytes:
    cp = subprocess.run([*_GIT, *args], cwd=directory, capture_output=True, timeout=60)
    if cp.returncode != 0:
        lines = cp.stderr.decode("utf-8", "replace").strip().splitlines()
        raise RuntimeError(f"git {' '.join(args)} failed: {lines[0] if lines else ''}")
    return cp.stdout


def _base(directory: str) -> str:
    cp = subprocess.run([*_GIT, "rev-parse", "--verify", "HEAD"], cwd=directory, capture_output=True, timeout=60)
    return "HEAD" if cp.returncode == 0 else EMPTY_TREE


def _diff_lines(directory: str, *args: str) -> list[tuple[str, int, str]]:
    out = _git(
        directory, "diff", "--no-color", "--no-ext-diff", "-U0", "--src-prefix=a/", "--dst-prefix=b/", *args
    ).decode("utf-8", "replace")
    found: list[tuple[str, int, str]] = []
    name = ""
    old_left = new_left = number = 0
    for line in out.split("\n"):
        if old_left > 0 or new_left > 0:
            if line.startswith("+"):
                found.append((name, number, line[1:]))
                number += 1
                new_left -= 1
            elif line.startswith("-"):
                old_left -= 1
            continue
        if line.startswith("+++ "):
            name = line[4:].split("\t")[0]
            name = name[2:] if name.startswith("b/") else name
        elif (match := _HUNK.match(line)) is not None:
            old_left = int(match.group(1) if match.group(1) is not None else 1)
            number = int(match.group(2))
            new_left = int(match.group(3) if match.group(3) is not None else 1)
    return found


def _untracked_lines(directory: str, pathspec: list[str], ignored_too: bool) -> list[tuple[str, int, str]]:
    root = _git(directory, "rev-parse", "--show-toplevel").decode("utf-8", "replace").strip()
    args = ["ls-files", "-z", "--others", "--full-name"] + ([] if ignored_too else ["--exclude-standard"])
    listing = _git(directory, *args, *(["--", *pathspec] if pathspec else []))
    found: list[tuple[str, int, str]] = []
    for name in listing.decode("utf-8", "replace").split("\0"):
        path = os.path.join(root, name)
        if not name or os.path.islink(path) or not os.path.isfile(path):
            continue
        with open(path, "rb") as fh:
            data = fh.read(SCAN_LIMIT_BYTES + 1)
        if b"\0" in data[:_BINARY_PROBE_BYTES]:
            continue
        lines = data.decode("utf-8", "replace").split("\n")
        if lines and lines[-1] == "":
            lines.pop()
        found += [(name, i, text) for i, text in enumerate(lines, 1)]
    return found


def _split_add(args: list[str]) -> tuple[list[str], bool, bool, bool]:
    """Return (pathspec, whole tree, tracked only, force) of the arguments of a git add."""
    paths: list[str] = []
    whole = update = force = False
    rest = False
    for arg in args:
        if rest or not arg.startswith("-") or arg == "-":
            paths.append(arg)
        elif arg == "--":
            rest = True
        elif arg.startswith("--"):
            whole |= arg in ("--all", "--update") or arg.startswith("--pathspec-from-file")
            update |= arg == "--update"
            force |= arg == "--force"
        else:
            whole |= "A" in arg or "u" in arg
            update |= "u" in arg
            force |= "f" in arg
    return paths, whole or not paths, update, force


def _split_commit(args: list[str]) -> tuple[list[str], bool, bool]:
    """Return (pathspec, all flag, pathspec from a file) of the arguments of a git commit."""
    paths: list[str] = []
    every = rest = from_file = False
    i = 0
    while i < len(args):
        arg = args[i]
        i += 1
        if rest or not arg.startswith("-") or arg == "-":
            paths.append(arg)
        elif arg == "--":
            rest = True
        elif arg.startswith("--"):
            every |= arg == "--all"
            from_file |= arg.startswith("--pathspec-from-file")
            if arg in _COMMIT_VALUE_LONG or arg == "--pathspec-from-file":
                i += 1
        else:
            for pos, char in enumerate(arg[1:], 1):
                if char == "a":
                    every = True
                elif char in _COMMIT_ATTACHED_SHORT:
                    break
                elif char in _COMMIT_VALUE_SHORT:
                    i += 1 if pos == len(arg) - 1 else 0
                    break
    return paths, every, from_file


def added_lines(directory: str, commit_args: list[str], adds: list[list[str]]) -> list[tuple[str, int, str]]:
    """Return (file, line number, text) of every line that the commit takes in; raise RuntimeError when git fails."""
    base = _base(directory)
    commit_paths, every, from_file = _split_commit(commit_args)
    found = _diff_lines(directory, "--cached")
    if every:
        found += _diff_lines(directory, "--")
    sources: list[tuple[list[str], bool, bool]] = []
    for add in adds:
        paths, whole, update, force = _split_add(add)
        sources.append(([":/"] if whole else paths, update, force))
    if commit_paths:
        sources.append((commit_paths, False, False))
    if from_file:
        sources.append(([":/"], True, False))
    for paths, update, force in sources:
        found += _diff_lines(directory, base, "--", *paths)
        if not update:
            found += _untracked_lines(directory, paths, force)
    return list(dict.fromkeys(found))


def personal_patterns() -> list[tuple[str, re.Pattern]]:
    """Return the home path and the patterns of the local file, which lives outside every repository.

    Each line of the file that is not empty and does not start with # is a case-insensitive regular
    expression; a line that is not a valid expression matches as plain text, and an expression that
    matches the empty text is skipped.
    """
    home = os.path.expanduser("~")
    found = [("home path", re.compile(re.escape(home) + r"(?![\w.-])"))] if home.strip("/") else []
    try:
        with open(os.path.expanduser(LOCAL_PATTERNS), encoding="utf-8", errors="replace") as handle:
            text = handle.read()
    except OSError:
        return found
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        try:
            pattern = re.compile(line, re.IGNORECASE)
        except re.error:
            pattern = re.compile(re.escape(line), re.IGNORECASE)
        if pattern.search("") is None:
            found.append(("personal text", pattern))
    return found


def is_public(directory: str) -> bool:
    """Tell whether the repository of the directory carries the marker file of a public repository."""
    cp = subprocess.run([*_GIT, "rev-parse", "--show-toplevel"], cwd=directory, capture_output=True, timeout=60)
    root = cp.stdout.decode("utf-8", "replace").strip()
    return cp.returncode == 0 and os.path.isfile(os.path.join(root, PUBLIC_MARKER))


def scan(lines: list[tuple[str, int, str]], personal: bool = True) -> list[tuple[str, int, str]]:
    """Return (file, line, kind) per hit of a key, or of personal text when personal is set.

    A line with the allow marker is skipped.
    """
    patterns = KEY_PATTERNS + (personal_patterns() if personal else [])
    hits: list[tuple[str, int, str]] = []
    for name, number, text in lines:
        if ALLOW_MARKER in text:
            continue
        types = [kind for kind, pattern in patterns if pattern.search(text)]
        hits += [(name, number, kind) for kind in dict.fromkeys(types)]
    return hits
