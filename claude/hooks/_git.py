"""Read-only git calls and the parts of a git command for the Bash guard."""
from __future__ import annotations

import os
import subprocess

_OPTIONS_WITH_ARG = {"-c", "--git-dir", "--work-tree", "--namespace"}


def git_output(cwd: str, *args: str) -> str:
    """Return the stripped output of a git command in cwd, or an empty text when it fails."""
    try:
        cp = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, timeout=5)
    except Exception:
        return ""
    return cp.stdout.strip() if cp.returncode == 0 else ""


def default_branch(cwd: str) -> str | None:
    """Return the default branch of the remote origin, else the local main or master."""
    head = git_output(cwd, "symbolic-ref", "--short", "refs/remotes/origin/HEAD")
    if head:
        return head[len("origin/"):] if head.startswith("origin/") else head
    for name in ("main", "master"):
        if git_output(cwd, "rev-parse", "--verify", "--quiet", "refs/heads/" + name):
            return name
    return None


def git_call(argv: list[str], cwd: str) -> tuple[str, list[str], str] | None:
    """Return (subcommand, its arguments, working directory) of a git command, or None."""
    if not argv or os.path.basename(argv[0]) != "git":
        return None
    directory = cwd
    i = 1
    while i < len(argv) and argv[i].startswith("-"):
        if argv[i] == "-C" and i + 1 < len(argv):
            directory = os.path.join(directory, argv[i + 1])
            i += 2
        else:
            i += 2 if argv[i] in _OPTIONS_WITH_ARG else 1
    return (argv[i], argv[i + 1:], directory) if i < len(argv) else None
