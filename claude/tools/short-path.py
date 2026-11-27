#!/usr/bin/env python3
"""Tell whether the uncommitted change of a repository may skip the development cycle.

Exit 0: the short path is open. Exit 1: refused, one reason per stderr line. Exit 2: the repository cannot be read.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path, PurePosixPath

from guard_paths import is_guard

MAX_FILES = 5
TEXT_SUFFIXES = {".md", ".txt"}
TEST_DIRS = {"test", "tests", "__tests__", "spec", "fixtures"}
TEST_NAME = re.compile(r"^test_|_test\.|\.test\.|\.spec\.")


def changed_paths(repo: Path) -> list[str]:
    """Return the staged, unstaged and untracked paths of the repository; both sides of a rename."""
    proc = subprocess.run(
        ["git", "status", "--porcelain", "-z", "--untracked-files=all"],
        cwd=repo, capture_output=True, text=True, check=False,
    )
    if proc.returncode != 0:
        raise OSError(proc.stderr.strip() or "git status failed")
    fields = proc.stdout.split("\0")
    paths, index = [], 0
    while index < len(fields) and fields[index]:
        status, path = fields[index][:2], fields[index][3:]
        paths.append(path)
        if "R" in status or "C" in status:
            index += 1
            paths.append(fields[index])
        index += 1
    return sorted(set(paths))


def is_test(path: str) -> bool:
    parts = PurePosixPath(path).parts
    return bool(TEST_DIRS & set(parts[:-1])) or bool(TEST_NAME.search(parts[-1]))


def refusals(paths: list[str]) -> list[str]:
    """Return the reasons that close the short path for the changed paths."""
    if not paths:
        return ["there is no uncommitted change"]
    reasons = [f"{path} guards the owner's approval" for path in paths if is_guard(path)]
    tests = [path for path in paths if is_test(path)]
    others = [path for path in paths if not is_test(path)]
    if len(others) > MAX_FILES:
        reasons.append(f"{len(others)} files outside the tests; the limit is {MAX_FILES}")
    text_only = all(PurePosixPath(path).suffix in TEXT_SUFFIXES for path in paths)
    if not tests and not text_only:
        reasons.append("no test file is in the change")
    return reasons


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    args = parser.parse_args(argv)
    try:
        paths = changed_paths(args.repo)
    except OSError as error:
        print(f"short-path.py: {error}", file=sys.stderr)
        return 2
    reasons = refusals(paths)
    for reason in reasons:
        print(f"short path refused: {reason}", file=sys.stderr)
    if reasons:
        return 1
    print(f"short path: ok ({len(paths)} files)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
