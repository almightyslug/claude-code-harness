#!/usr/bin/env python3
"""Tell whether the uncommitted change of a repository may skip the development cycle.

Each changed file gets one kind, and each kind has its own rule. The kinds and the limits
come from short-path.toml next to this script.

Exit 0: the short path is open. Exit 1: refused, one reason per stderr line.
Exit 2: the repository or the configuration file cannot be read.
Exit 3: a small change of guard files; the guarded entry is open. Stdout lists each guard file and
the count of the other files. The change needs the review of the full diff and then
`short-path.py approve`, which exits 0 while the change still goes through the guarded entry.

A change that is the plain revert of a commit (`git revert --no-commit`, REVERT_HEAD exists) needs no
code line limit and no test file; the guard limits stay. A change that adds more than the revert
refuses with the paths that it adds.

A change of an accepted limit in project-profile.yaml always refuses, also in a revert or a guarded entry.
"""
from __future__ import annotations

import argparse
import functools
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import tomllib
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO, TypeVar

from guard_paths import is_guard

T = TypeVar("T")

MATCH_ORDER = ("test", "generated", "instructions", "markup", "content")
OPEN_GUARDED = (
    "short path: open through the guarded entry; send the full diff to the reviewer sub-agent, "
    "then run short-path.py approve for the owner's approval"
)
KEEPS_TESTS = ("refactor", "perf", "style", "docs", "chore", "build", "ci")
NO_LONGER_GUARDED = (
    "short path refused: the change no longer goes through the guarded entry; run short-path.py again"
)
STRICTNESS = ("guard", "code", "instructions", "markup", "test", "generated", "content")
SUMMARY_ORDER = ("code", "instructions", "markup", "test", "generated", "content")
LINE_KINDS = ("code", "markup", "instructions")
COUNT_ONLY_KINDS = ("generated", "content")
LIMITS = ("code_lines", "guard_files", "guard_lines")
DIFF_OPTIONS = ("--no-ext-diff", "--no-textconv", "--no-color", "--binary", "--src-prefix=a/", "--dst-prefix=b/")
DIFF_HEADER = "diff --git "
MIN_GIT = (2, 40)
GIT_TIMEOUT = 120
PROGRESS_SECONDS = 3.0
CONFIG_PATH = Path(__file__).with_name("short-path.toml")
PROFILE_NAME = "project-profile.yaml"


class ConfigError(Exception):
    """The configuration file cannot be used; the text names the file and the problem."""


@dataclass(frozen=True)
class Config:
    """The patterns of each kind, the attribute that marks generated files, and the limits."""

    patterns: dict[str, tuple[str, ...]]
    attribute: str
    code_lines: int
    guard_files: int
    guard_lines: int


@dataclass(frozen=True)
class Entry:
    """One changed file, or the old and the new path of a move."""

    paths: tuple[str, ...]
    lines: int
    kind: str
    base: str

    @property
    def path(self) -> str:
        """The new path of a move, else the only path."""
        return self.paths[-1]


@dataclass(frozen=True)
class Result:
    """The exit code and the output lines of one run."""

    code: int
    stdout: list[str]
    stderr: list[str]


def _table(value: object, key: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ValueError(f"{key} must be a table")
    return value


def _require(table: dict[str, object], allowed: tuple[str, ...], prefix: str) -> None:
    for key in table:
        if key not in allowed:
            raise ValueError(f"unknown key {prefix}{key}")
    for key in allowed:
        if key not in table:
            raise ValueError(f"missing key {prefix}{key}")


def _limit(value: object, key: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise ValueError(f"{key} must be a whole number of 0 or more")
    return value


def _patterns(value: object, key: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not value or not all(isinstance(p, str) and p for p in value):
        raise ValueError(f"{key} must be a list of patterns")
    return tuple(value)


def _parse_config(text: str) -> Config:
    if not text.strip():
        raise ValueError("the file is empty")
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise ValueError(f"not valid TOML: {error}") from error
    _require(data, ("limits", "kinds"), "")
    limits = _table(data["limits"], "limits")
    kinds = _table(data["kinds"], "kinds")
    _require(limits, LIMITS, "limits.")
    for name in kinds:
        if name not in MATCH_ORDER:
            raise ValueError(f"unknown kind {name}")
    patterns: dict[str, tuple[str, ...]] = {}
    attribute = ""
    for name in MATCH_ORDER:
        if name not in kinds:
            raise ValueError(f"missing key kinds.{name}")
        kind = _table(kinds[name], f"kinds.{name}")
        keys = ("patterns", "attribute") if name == "generated" else ("patterns",)
        _require(kind, keys, f"kinds.{name}.")
        patterns[name] = _patterns(kind["patterns"], f"kinds.{name}.patterns")
        if name == "generated":
            value = kind["attribute"]
            if not isinstance(value, str) or not value:
                raise ValueError("kinds.generated.attribute must be a string")
            attribute = value
    return Config(
        patterns=patterns,
        attribute=attribute,
        **{key: _limit(limits[key], f"limits.{key}") for key in LIMITS},
    )


def load_config(path: Path) -> Config:
    """Read and check the configuration file; raise ConfigError on the first problem."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        problem = "the file does not exist"
    except (OSError, UnicodeDecodeError) as error:
        problem = f"the file cannot be read: {error}"
    else:
        try:
            return _parse_config(text)
        except ValueError as error:
            problem = str(error)
    raise ConfigError(f"{path}: {problem}. Fix the file, then run short-path.py again.")


def _part_regex(part: str) -> str:
    return "".join("[^/]*" if char == "*" else "[^/]" if char == "?" else re.escape(char) for char in part)


@functools.lru_cache(maxsize=None)
def _compile(pattern: str) -> re.Pattern[str]:
    parts = pattern.split("/")
    last = len(parts) - 1
    regex = ""
    for index, part in enumerate(parts):
        if part == "**":
            if index == 0:
                regex += ".*" if index == last else "(?:[^/]+/)*"
            else:
                regex += "(?:/.*)?" if index == last else "/(?:[^/]+/)*"
        else:
            after_double = index > 0 and parts[index - 1] == "**"
            regex += ("" if index == 0 or after_double else "/") + _part_regex(part)
    return re.compile(regex)


def glob_match(pattern: str, path: str) -> bool:
    """Match a pattern with no / against the last path part, else against the whole path."""
    subject = path if "/" in pattern else path.rsplit("/", 1)[-1]
    return _compile(pattern).fullmatch(subject) is not None


def base_kind(path: str, config: Config, generated: set[str]) -> str:
    """Return the first kind of MATCH_ORDER that matches the path, else code; the guard status is ignored."""
    for kind in MATCH_ORDER:
        if kind == "generated" and path in generated:
            return kind
        if any(glob_match(pattern, path) for pattern in config.patterns[kind]):
            return kind
    return "code"


def classify(paths: tuple[str, ...], lines: int, config: Config, generated: set[str]) -> Entry:
    """Give the entry the strictest base kind of its paths, and the kind guard when a path is a guard."""
    base = min((base_kind(path, config, generated) for path in paths), key=STRICTNESS.index)
    kind = "guard" if any(is_guard(path) for path in paths) else base
    return Entry(paths=paths, lines=lines, kind=kind, base=base)


@dataclass(frozen=True)
class Revert:
    """The commit that REVERT_HEAD names; plain tells whether the change is its revert and nothing more."""

    short: str
    plain: bool
    extra: list[str]


def _git(root: Path, *args: str, env: dict[str, str] | None = None, stdin: str | None = None) -> str:
    try:
        proc = subprocess.run(
            ["git", *args], cwd=root, env=env, input=stdin, capture_output=True,
            text=True, encoding="utf-8", errors="surrogateescape", timeout=GIT_TIMEOUT, check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise OSError(f"git {args[0]} took longer than {GIT_TIMEOUT} seconds") from error
    if proc.returncode != 0:
        raise OSError(proc.stderr.strip() or f"git {args[0]} failed")
    return proc.stdout


def _check_git_version(repo: Path) -> None:
    text = _git(repo, "--version")
    match = re.search(r"(\d+)\.(\d+)[.\d]*", text)
    if match is None:
        raise OSError(f"cannot read the Git version from {text.strip()!r}")
    if (int(match[1]), int(match[2])) < MIN_GIT:
        raise OSError(f"Git {MIN_GIT[0]}.{MIN_GIT[1]} or later is needed (found {match[0]})")


@contextmanager
def temp_index(root: Path) -> Iterator[dict[str, str]]:
    """Yield an environment whose index is a temporary copy with the untracked files as intent-to-add."""
    index = root / _git(root, "rev-parse", "--git-path", "index").strip()
    with tempfile.TemporaryDirectory() as folder:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(folder) / "index")}
        if index.exists():
            shutil.copyfile(index, env["GIT_INDEX_FILE"])
        untracked = _git(root, "ls-files", "--others", "--exclude-standard", "-z", env=env)
        if untracked:
            _git(root, "--literal-pathspecs", "add", "--intent-to-add", "--pathspec-from-file=-",
                 "--pathspec-file-nul", env=env, stdin=untracked)
        yield env


def numstat(root: Path, env: dict[str, str]) -> list[tuple[tuple[str, ...], int]]:
    """Return the paths and the changed lines of each entry of the diff of HEAD against the working tree."""
    fields = _git(root, "diff", "--no-ext-diff", "--no-textconv", "--numstat", "-z", "-M", "HEAD", env=env).split("\0")
    stats: list[tuple[tuple[str, ...], int]] = []
    index = 0
    while index < len(fields) and fields[index]:
        added, removed, path = fields[index].split("\t", 2)
        if path:
            paths: tuple[str, ...] = (path,)
            index += 1
        else:
            paths = (fields[index + 1], fields[index + 2])
            index += 3
        lines = 0 if added == "-" else int(added) + int(removed)
        stats.append((paths, lines))
    return stats


def _diff_parts(diff: str) -> dict[str, list[str]]:
    parts: dict[str, list[str]] = {}
    current: list[str] = []
    for line in diff.splitlines():
        if line.startswith(DIFF_HEADER):
            current = parts.setdefault(line[len(DIFF_HEADER):], [])
        elif not line.startswith("index "):
            current.append(line)
    return parts


def differing_paths(change_diff: str, reverse_diff: str) -> list[str]:
    """Return the sorted paths whose part differs between the two diffs or exists in one only."""
    change, reverse = _diff_parts(change_diff), _diff_parts(reverse_diff)
    headers = [h for h in change.keys() | reverse.keys() if change.get(h) != reverse.get(h)]
    return sorted(h.rsplit(" b/", 1)[-1] for h in headers)


def _patch_id(root: Path, diff: str) -> str:
    out = _git(root, "patch-id", "--verbatim", stdin=diff).split()
    return out[0] if out else ""


def revert_state(root: Path, env: dict[str, str]) -> Revert | None:
    """Describe the revert in progress, or return None when there is none or it names a foreign commit."""
    head_file = root / _git(root, "rev-parse", "--git-path", "REVERT_HEAD").strip()
    if not head_file.exists():
        return None
    commit = head_file.read_text(encoding="utf-8").strip()
    try:
        _git(root, "merge-base", "--is-ancestor", commit, "HEAD")
    except OSError:
        return None
    short = _git(root, "rev-parse", "--short", commit).strip()
    parents = _git(root, "rev-list", "--parents", "-n", "1", commit).split()[1:]
    if not parents:
        parents = [_git(root, "hash-object", "-t", "tree", "--stdin", stdin="").strip()]
    change = _git(root, "diff", *DIFF_OPTIONS, "HEAD", env=env)
    reverses = [_git(root, "diff", *DIFF_OPTIONS, commit, parent) for parent in parents]
    change_id = _patch_id(root, change)
    plain = bool(change_id) and any(change_id == _patch_id(root, reverse) for reverse in reverses)
    return Revert(short, plain, differing_paths(change, reverses[0]))


def _has_local_attributes(root: Path) -> bool:
    path = root / _git(root, "rev-parse", "--git-path", "info/attributes").strip()
    return path.is_file() and bool(path.read_text(encoding="utf-8", errors="replace").strip())


def generated_paths(root: Path, paths: list[str], attribute: str) -> set[str]:
    """Return the paths that the .gitattributes of HEAD marks with the attribute; none while info/attributes has text."""
    if not paths or _has_local_attributes(root):
        return set()
    stdin = "".join(f"{path}\0" for path in paths)
    # check-attr also reads info/attributes, core.attributesFile and the system file; only HEAD may count.
    fields = _git(
        root, "-c", "core.attributesFile=/dev/null", "check-attr", "--source=HEAD", "-z", "--stdin", attribute,
        env={**os.environ, "GIT_ATTR_NOSYSTEM": "1"}, stdin=stdin,
    ).split("\0")
    return {fields[i] for i in range(0, len(fields) - 2, 3) if fields[i + 2] in ("set", "true")}


def _status_count(root: Path) -> int:
    fields = _git(root, "--no-optional-locks", "status", "--porcelain", "-z", "--untracked-files=all").split("\0")
    count, index = 0, 0
    while index < len(fields) and fields[index]:
        count += 1
        index += 2 if {"R", "C"} & set(fields[index][:2]) else 1
    return count


def _plural(count: int, word: str) -> str:
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


def evaluate(entries: list[Entry], config: Config, revert: Revert | None, change_type: str = "fix",
             tracked: frozenset[str] = frozenset(), limits: Sequence[str] = ()) -> Result:
    """Turn the entries of a change and the reasons of limit_reasons into the answer of the short path."""
    if not entries:
        return Result(1, [], ["short path refused: there is no uncommitted change"])
    if change_type == "feat":
        return Result(1, [], ["short path refused: a feat change adds new behavior; it needs the full cycle"])
    reasons = list(limits)
    edited = sorted(e.path for e in entries if e.base == "test" and e.lines > 0 and not tracked.isdisjoint(e.paths))
    if edited and change_type in KEEPS_TESTS:
        reasons.append(f"a {change_type} change keeps the existing tests; it changes {', '.join(edited)}")
    guards = sorted((e for e in entries if e.kind == "guard"), key=lambda e: e.path)
    guard_lines = sum(e.lines for e in guards)
    if len(guards) > config.guard_files:
        reasons.append(f"{len(guards)} guard files; the limit of the guarded entry is {config.guard_files}")
    if guard_lines > config.guard_lines:
        reasons.append(
            f"{guard_lines} changed lines in guard files; the limit of the guarded entry is {config.guard_lines}"
        )
    lines = {kind: sum(e.lines for e in entries if e.kind == kind) for kind in LINE_KINDS}
    total = sum(lines.values())
    plain = revert is not None and revert.plain
    if total > config.code_lines and not plain:
        reasons.append(
            f"{total} changed lines in code, markup and instruction files (code {lines['code']}, "
            f"markup {lines['markup']}, instructions {lines['instructions']}); the limit is {config.code_lines}"
        )
    need_test = sorted(e.path for e in entries if e.base == "code" and e.lines > 0)
    if need_test and change_type == "fix" and not plain and not any(e.kind == "test" and e.lines > 0 for e in entries):
        reasons.append(f"no test file is in the change; these code files need one: {', '.join(need_test)}")
    if reasons:
        if revert is not None and not plain:
            reasons.insert(0, f"the change is not a plain revert of {revert.short}; "
                              f"it also changes {', '.join(revert.extra)}")
        return Result(1, [], [f"short path refused: {reason}" for reason in reasons])
    parts = []
    for kind in SUMMARY_ORDER:
        group = [e for e in entries if e.kind == kind]
        if not group:
            continue
        part = f"{kind} {_plural(len(group), 'file')}"
        if kind not in COUNT_ONLY_KINDS:
            part += f" {_plural(sum(e.lines for e in group), 'line')}"
        parts.append(part)
    if guards:
        others = [e for e in entries if e.kind != "guard"]
        counted = sum(e.lines for e in others if e.kind != "generated")
        stdout = [f"guard {e.path} {e.lines}" for e in guards] + [f"other {len(others)} {counted}"]
        return Result(3, stdout, [OPEN_GUARDED])
    if revert is not None and plain:
        return Result(0, [f"short path: ok, revert of {revert.short}: {', '.join(parts)}"], [])
    return Result(0, [f"short path: ok: {', '.join(parts)}; {total} of {config.code_lines} code lines"], [])


def with_progress(work: Callable[[], T], seconds: float, stream: TextIO, files: int) -> T:
    """Run work; print one progress line to stream when it runs longer than seconds."""
    timer = threading.Timer(seconds, lambda: print(f"short-path.py: counting the lines of {files} files",
                                                   file=stream, flush=True))
    timer.start()
    try:
        return work()
    finally:
        timer.cancel()


def limit_reasons(root: Path) -> list[str]:
    """Return why the project profile of the working tree refuses the short path: a changed limit or a defect."""
    # Only a change of the profile needs these modules and their packages.
    from _accepted_limits import changed_limits
    from _findings_log import one_line
    from profile_check import load_profile, missing_library, parse_profile

    library = missing_library()
    if library:
        return [library]
    path = root / PROFILE_NAME
    new, defects = load_profile(path) if path.exists() else ({}, [])
    if defects:
        return [one_line(line.removeprefix(f"{root}{os.sep}")) for line in defects]
    committed = _git(root, "ls-tree", "--name-only", "HEAD", "--", PROFILE_NAME)
    old, _ = parse_profile(_git(root, "show", f"HEAD:{PROFILE_NAME}"), PROFILE_NAME) if committed else ({}, [])
    return [one_line(f"the change adds or changes the accepted limit {limit.component}.{limit.name} in {PROFILE_NAME}; "
                     "it takes effect only after you merge it, so it needs the full cycle")
            for limit in changed_limits(old, new)]


def _change(root: Path, config: Config) -> tuple[list[Entry], Revert | None]:
    with temp_index(root) as env:
        stats = numstat(root, env)
        revert = revert_state(root, env)
    generated = generated_paths(root, [path for paths, _ in stats for path in paths], config.attribute)
    return [classify(paths, lines, config, generated) for paths, lines in stats], revert


def check(repo: Path, change_type: str = "fix") -> Result:
    """Run the full check for the repository that holds the folder repo."""
    try:
        _check_git_version(repo)
        config = load_config(CONFIG_PATH)
        root = Path(_git(repo, "rev-parse", "--show-toplevel").strip())
        try:
            _git(root, "rev-parse", "--verify", "--quiet", "HEAD^{commit}")
        except OSError:
            raise OSError("the repository has no commit; commit once, then run short-path.py again") from None
        files = _status_count(root)
        entries, revert = with_progress(lambda: _change(root, config), PROGRESS_SECONDS, sys.stderr, files)
        tracked = frozenset(_git(root, "ls-tree", "-r", "-z", "--name-only", "HEAD").split("\0"))
        limits = limit_reasons(root) if any(PROFILE_NAME in entry.paths for entry in entries) else []
    except (OSError, ConfigError) as error:
        return Result(2, [], [f"short-path.py: {error}"])
    return evaluate(entries, config, revert, change_type, tracked, limits)


def approval(result: Result) -> Result:
    """Turn the result of a check into the answer of approve: ok only while the guarded entry is open."""
    if result.code == 3:
        return Result(0, ["short path: ok: guarded entry; commit the change now"], [])
    if result.code == 2:
        return result
    return Result(1, result.stdout, [NO_LONGER_GUARDED, *result.stderr])


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", nargs="?", choices=["approve"])
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--type", default="fix", choices=("fix", "feat", "test", "revert", *KEEPS_TESTS))
    args = parser.parse_args(argv)
    result = check(args.repo, args.type)
    if args.action == "approve":
        result = approval(result)
    for line in result.stdout:
        print(line)
    for line in result.stderr:
        print(line, file=sys.stderr)
    return result.code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
