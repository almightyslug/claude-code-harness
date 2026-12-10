#!/usr/bin/env python3
"""Finds the living documents of a repository whose described folders changed after their check.

A living document is a tracked Markdown file whose first line is
<!-- describes: <folder>/ [<folder>/ ...] | verified_at: <commit> -->
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

HEADER = re.compile(r"^<!-- describes: (?P<folders>.*?) \| verified_at: (?P<commit>\S*) -->$")
HEADER_START = "<!-- describes:"
COMMIT = re.compile(r"[0-9a-f]{7,40}")
GIT_TIMEOUT = 30
USAGE = "usage: doc-fresh.py stale <repo> | stamp <repo> <document>"


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, timeout=GIT_TIMEOUT)


def living_documents(repo: Path) -> list[str]:
    """Return the tracked Markdown paths whose first line starts the header."""
    listed = _git(repo, "ls-files", "-z", "--", "*.md").stdout.split("\0")
    found = []
    for rel in filter(None, listed):
        try:
            with open(repo / rel, encoding="utf-8") as handle:
                first = handle.readline()
        except (OSError, UnicodeDecodeError):
            continue
        if first.startswith(HEADER_START):
            found.append(rel)
    return found


def document_report(repo: Path, rel: str, documents: list[str]) -> list[str]:
    """Return the lines for one document: none when fresh, else the cause and the changed code paths.

    A change of a living document is no change of the code that a document describes.
    """
    first = (repo / rel).read_text(encoding="utf-8").split("\n", 1)[0]
    header = HEADER.match(first)
    if not header:
        return [f"{rel}: the first line is not <!-- describes: <folder>/ ... | verified_at: <commit> -->"]
    folders = header["folders"].split()
    if not folders or not all(f.endswith("/") for f in folders):
        return [f"{rel}: describes: needs one or more folders, each ending with /"]
    commit = header["commit"]
    if not COMMIT.fullmatch(commit) or _git(repo, "cat-file", "-e", f"{commit}^{{commit}}").returncode:
        return [f"{rel}: verified_at: {commit or '<empty>'} is not a commit of this repository; run: "
                f"python3 ~/.claude/tools/doc-fresh.py stamp {repo} {rel}"]
    diff = _git(repo, "diff", "--name-only", f"{commit}..HEAD", "--", *folders)
    changed = [p for p in diff.stdout.splitlines() if p and p not in documents]
    if not changed:
        return []
    return [f"{rel} is stale; changed since verified_at {commit}:", *(f"  {p}" for p in changed)]


def stamp(repo: Path, rel: str) -> str:
    """Write the short HEAD hash into the header of the document and return it."""
    value = _git(repo, "rev-parse", "--short", "HEAD").stdout.strip()
    path = repo / rel
    first, sep, rest = path.read_text(encoding="utf-8").partition("\n")
    header = HEADER.match(first)
    if not header or not value:
        raise ValueError(f"{rel}: no header line <!-- describes: ... | verified_at: ... -->")
    path.write_text(f"<!-- describes: {header['folders']} | verified_at: {value} -->{sep}{rest}", encoding="utf-8")
    return value


def main(argv: list[str]) -> int:
    if len(argv) == 3 and argv[1] == "stale":
        repo = Path(argv[2])
        documents = living_documents(repo)
        lines = [line for rel in documents for line in document_report(repo, rel, documents)]
        for line in lines:
            print(line)
        return 1 if lines else 0
    if len(argv) == 4 and argv[1] == "stamp":
        try:
            print(stamp(Path(argv[2]), argv[3]))
        except (OSError, ValueError) as err:
            print(err)
            return 1
        return 0
    print(USAGE, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
