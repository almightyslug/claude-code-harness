#!/usr/bin/env python3
"""Scan a git range for keys and personal text before it goes public.

Usage:
  public-scan.py range <base>..<head>   (base may be the empty tree 4b825dc642cb6eb9a060e54bf8d69288fbee4904)

Prints one "<file>:<line>: <kind>" or "commit <sha>: <kind>" line per hit, never the text.
The patterns are the key formats and the personal patterns of _secrets.py in the hooks folder
next to this tools folder. range checks each commit of the range on its own.
range also prints "<path>: personal file" for each path that a commit adds, copies or renames to under
personal/, except personal/README.md and the files that end with .example.
Exit 0: no hit. Exit 1: at least one hit. Exit 2: usage error.
"""
from __future__ import annotations

import os
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "hooks"))
import _secrets  # noqa: E402

def commit_lines(span: str) -> list[tuple[str, int, str]]:
    """Return the added lines of each commit of the span, each commit against its first parent."""
    base, _, head = span.partition("..")
    commits = head if base == _secrets.EMPTY_TREE else span
    listing = subprocess.run(["git", "rev-list", "--reverse", commits], capture_output=True, text=True, check=True)
    found: list[tuple[str, int, str]] = []
    for sha in listing.stdout.split():
        parent = subprocess.run(["git", "rev-parse", "-q", "--verify", f"{sha}^"], capture_output=True, text=True)
        found += _secrets._diff_lines(os.getcwd(), parent.stdout.strip() if parent.returncode == 0
                                      else _secrets.EMPTY_TREE, sha)
    return found


def personal_hits(span: str) -> list[str]:
    """Return one hit per path that a commit of the span adds under personal/ and that is not a skeleton file."""
    base, _, head = span.partition("..")
    commits = head if base == _secrets.EMPTY_TREE else span
    listing = subprocess.run(["git", "rev-list", "--reverse", commits], capture_output=True, text=True, check=True)
    paths: list[str] = []
    for sha in listing.stdout.split():
        parent = subprocess.run(["git", "rev-parse", "-q", "--verify", f"{sha}^"], capture_output=True, text=True)
        before = parent.stdout.strip() if parent.returncode == 0 else _secrets.EMPTY_TREE
        added = subprocess.run(["git", "diff-tree", "--no-commit-id", "--name-only", "-r", "--diff-filter=ACR",
                                before, sha, "--", "personal/"], capture_output=True, text=True, check=True)
        paths += [p for p in added.stdout.splitlines() if p != "personal/README.md" and not p.endswith(".example")]
    return [f"{path}: personal file" for path in dict.fromkeys(paths)]


def message_hits(span: str) -> list[str]:
    base, _, head = span.partition("..")
    commits = head if base == _secrets.EMPTY_TREE else span
    out = subprocess.run(["git", "log", "--format=%h%x00%B%x01", commits], capture_output=True, text=True, check=True)
    hits = []
    for entry in filter(str.strip, out.stdout.split("\x01")):
        sha, _, body = entry.strip("\n").partition("\0")
        lines = [("commit", number, text) for number, text in enumerate(body.splitlines(), 1)]
        hits += [f"commit {sha}: {kind}" for kind in dict.fromkeys(kind for _, _, kind in _secrets.scan(lines))]
    return hits


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[0] != "range":
        print(__doc__.split("\n\n")[1], file=sys.stderr)
        return 2
    span = argv[1]
    try:
        hits = [f"{name}:{number}: {kind}" for name, number, kind in _secrets.scan(commit_lines(span))]
        hits = list(dict.fromkeys(hits)) + message_hits(span) + personal_hits(span)
    except (RuntimeError, subprocess.CalledProcessError) as error:
        print(f"public-scan: git failed: {error}", file=sys.stderr)
        return 2
    if hits:
        print("\n".join(hits))
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
