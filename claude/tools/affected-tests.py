#!/usr/bin/env python3
"""List the test files that the uncommitted change of a repository can affect.

A test is affected when it is changed, or when it names a changed file, directly or through a chain of
code files that name each other. Prose files do not extend a chain.

Stdout: `tests: none`, `tests: full, <path> changes the environment`, or `tests: <count>` and one test
path per line. Exit 0 after an answer, 2 when git cannot read the repository.
"""
from __future__ import annotations

import argparse
import fnmatch
import re
import subprocess
import sys
from pathlib import Path, PurePosixPath

CODE_SUFFIXES = {".py", ".mjs", ".js", ".cjs", ".ts", ".mts", ".tsx", ".sh", ".bash", ".bats", ".rs", ".go"}
TEST_NAMES = ("test_*.py", "*_test.py", "*.test.*", "*.spec.*", "*_test.go", "*.bats")
ENVIRONMENT_NAMES = (
    "package.json", "package-lock.json", "npm-shrinkwrap.json", "pnpm-lock.yaml", "yarn.lock", "bun.lock",
    "pyproject.toml", "uv.lock", "poetry.lock", "Pipfile", "Pipfile.lock", "requirements*.txt", "Cargo.toml",
    "Cargo.lock", "go.mod", "go.sum", ".python-version", ".nvmrc", ".node-version", ".tool-versions",
)
MAX_BYTES = 1_000_000


def _git(repo: Path, *args: str) -> list[str]:
    out = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, timeout=60)
    if out.returncode:
        raise OSError(out.stderr.strip() or f"git {args[0]} failed")
    return [line for line in out.stdout.split("\0") if line]


def changed_paths(repo: Path) -> set[str]:
    """Return the tracked paths that differ from HEAD and the untracked paths that git does not ignore."""
    tracked = _git(repo, "diff", "--name-only", "-z", "--no-renames", "HEAD")
    return set(tracked) | set(_git(repo, "ls-files", "-z", "--others", "--exclude-standard"))


def is_code(path: str) -> bool:
    return PurePosixPath(path).suffix in CODE_SUFFIXES


def is_test(path: str) -> bool:
    parts = PurePosixPath(path)
    return "fixtures" not in parts.parts[:-1] and any(fnmatch.fnmatch(parts.name, n) for n in TEST_NAMES)


def import_forms(path: str) -> list[str]:
    """Return the regexes of a Python import, a JS import or require, and a shell source of path."""
    name = PurePosixPath(path)
    file, stem = re.escape(name.name), re.escape(name.stem)
    forms = [
        rf"""(?:\bfrom\s+|\bimport\s*\(\s*|\brequire\s*\(\s*)["'](?:[^"'\n]*/)?(?:{file}|{stem})["']""",
        rf"^\s*(?:source|\.)\s+[^\n]*(?<![\w.-]){file}\b",
    ]
    if name.suffix == ".py":
        forms.append(rf"^\s*(?:from|import)\s+(?:[\w.]+\.)?{stem}\b")
    return forms


def import_pattern(path: str) -> re.Pattern[str]:
    return re.compile("|".join(import_forms(path)), re.MULTILINE)


def mention_pattern(path: str) -> re.Pattern[str]:
    """Match an import of path, or its file name as a whole word."""
    name = rf"(?<![\w.-]){re.escape(PurePosixPath(path).name)}(?![\w-])"
    return re.compile("|".join([name, *import_forms(path)]), re.MULTILINE)


def read_text(path: Path) -> str:
    try:
        data = path.read_bytes()[:MAX_BYTES]
    except OSError:
        return ""
    return "" if b"\0" in data[:8192] else data.decode("utf-8", errors="replace")


def affected(repo: Path, changed: set[str]) -> list[str]:
    """Return the sorted test paths that import or name a changed path or a code file that imports one."""
    code = [p for p in _git(repo, "ls-files", "-z", "--cached", "--others", "--exclude-standard") if is_code(p)]
    texts = {p: read_text(repo / p) for p in code}
    reached, frontier = set(changed), set(changed)
    while frontier:
        patterns = [import_pattern(p) for p in frontier]
        frontier = {p for p in code if p not in reached and any(r.search(texts[p]) for r in patterns)}
        reached |= frontier
    named = [mention_pattern(p) for p in reached]
    tests = {p for p in code if is_test(p) and any(r.search(texts[p]) for r in named)}
    return sorted(p for p in (reached | tests) if is_test(p) and (repo / p).exists())


def answer(repo: Path) -> list[str]:
    changed = changed_paths(repo)
    environment = sorted(p for p in changed if any(fnmatch.fnmatch(PurePosixPath(p).name, n) for n in ENVIRONMENT_NAMES))
    if environment:
        return [f"tests: full, {environment[0]} changes the environment"]
    tests = affected(repo, changed)
    return [f"tests: {len(tests)}", *tests] if tests else ["tests: none"]


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    args = parser.parse_args(argv)
    try:
        root = Path(_git(args.repo, "rev-parse", "--show-toplevel")[0].strip())
        lines = answer(root)
    except (OSError, subprocess.SubprocessError) as error:
        print(f"affected-tests.py: {error}", file=sys.stderr)
        return 2
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
