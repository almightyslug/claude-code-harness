"""Find copied code, compare it with the list of known copies, check the maps, write the list."""

from __future__ import annotations

import argparse
import difflib
import hashlib
import importlib
import itertools
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from functools import cache
from pathlib import Path, PurePosixPath
from types import TracebackType
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from tree_sitter import Node, Parser

CODE_SUFFIXES = (
    ".py",
    ".rs",
    ".js",
    ".mjs",
    ".cjs",
    ".ts",
    ".tsx",
    ".mts",
    ".cts",
    ".sh",
    ".bash",
)
MAX_FILE_BYTES = 1_000_000
MIN_BODY_LINES = 4
SIMILARITY_THRESHOLD = 0.80
GIT_TIMEOUT_SECONDS = 30
JSCPD_MIN_LINES = 6
JSCPD_MIN_TOKENS = 50
JSCPD_TIMEOUT_SECONDS = 60
JSCPD_FORMATS = "python,rust,javascript,typescript,tsx,bash"
LIST_NAME = "known-copies.json"
LIST_VERSION = 1
MAP_NAME = "KNOWLEDGE.md"
LOCK_NAME = "known-copies.json.lock"
SETUP_HELP = """\
Setup of a new project:
1. Copy `~/.claude/tools/copy_check.py` into the project, and copy
   `requirements-copy-check.txt` of the harness repository into the project
   root.
2. Install the Python packages with the command above.
3. Add `package.json` with jscpd at the pinned version as the only
   development dependency, run `npm ci`, and add `node_modules/` to
   `.gitignore`.
4. Add `python3 <path>/copy_check.py check` to the check command.
5. Run `copy_check.py init` once, and commit `known-copies.json`.
"""
PROGRESS_SECONDS = 3.0
KINDS = ("jscpd", "same-name")
STATUSES = ("found", "kept")
ENTRY_FIELDS = frozenset({"id", "kind", "files", "name", "status", "reason"})
REQUIRED_FIELDS = ("id", "kind", "files", "status", "reason")
MAP_LINE = re.compile(r"- (?P<what>.*\S): `(?P<path>[^`]+)`\s*")

GRAMMARS = {
    ".py": ("tree_sitter_python", "language"),
    ".rs": ("tree_sitter_rust", "language"),
    ".js": ("tree_sitter_javascript", "language"),
    ".mjs": ("tree_sitter_javascript", "language"),
    ".cjs": ("tree_sitter_javascript", "language"),
    ".ts": ("tree_sitter_typescript", "language_typescript"),
    ".mts": ("tree_sitter_typescript", "language_typescript"),
    ".cts": ("tree_sitter_typescript", "language_typescript"),
    ".tsx": ("tree_sitter_typescript", "language_tsx"),
    ".sh": ("tree_sitter_bash", "language"),
    ".bash": ("tree_sitter_bash", "language"),
}
FUNCTION_TYPES = frozenset(
    {
        "function_definition",
        "function_item",
        "function_declaration",
        "generator_function_declaration",
        "method_definition",
    }
)
FUNCTION_VALUE_TYPES = frozenset({"arrow_function", "function_expression", "generator_function"})
COMMENT_TYPES = frozenset({"comment", "line_comment", "block_comment"})
LITERAL_TYPES = frozenset(
    {
        "string",
        "concatenated_string",
        "integer",
        "float",
        "string_literal",
        "raw_string_literal",
        "char_literal",
        "integer_literal",
        "float_literal",
        "number",
        "template_string",
        "regex",
        "raw_string",
        "ansi_c_string",
    }
)
NAME_TYPES = frozenset({"identifier", "word", "variable_name"})


class CopyCheckError(Exception):
    """An error whose text is the whole exit-2 line."""


@dataclass(frozen=True)
class FileList:
    """The code files to check, and every regular file that git lists."""

    code: tuple[str, ...]
    listed: frozenset[str]


@dataclass(frozen=True)
class Function:
    """A function with a body of enough lines, and the normalized tokens of that body."""

    name: str
    path: str
    line: int
    tokens: tuple[str, ...]


@dataclass(frozen=True)
class SameNameFinding:
    """Two files that hold a function of one name with similar bodies."""

    name: str
    files: tuple[str, str]
    lines: tuple[int, int]
    similarity: float


@dataclass(frozen=True)
class Place:
    """A block of lines in a file; first and last are 1-based and inclusive."""

    path: str
    first: int
    last: int


@dataclass(frozen=True)
class JscpdFinding:
    """Two files that share copied blocks; each block holds its place in files[0], then files[1]."""

    files: tuple[str, str]
    blocks: tuple[tuple[Place, Place], ...]


def _is_regular_file(path: Path) -> bool:
    try:
        return stat.S_ISREG(path.lstat().st_mode)
    except OSError:
        return False


def list_files(repo: Path) -> FileList:
    """Return the code files of the repository and every regular file that git lists."""
    command = ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"]
    suffix = "; run the command in a git repository or pass --repo"
    try:
        done = subprocess.run(  # noqa: S603  the arguments are a fixed list
            command,  # noqa: S607  git comes from the PATH of the user
            cwd=repo,
            capture_output=True,
            check=False,
            timeout=GIT_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired) as err:
        raise CopyCheckError(f"git ls-files failed in {repo}: {err}{suffix}") from err
    if done.returncode != 0:
        lines = done.stderr.decode("utf-8", errors="replace").strip().splitlines()
        reason = lines[0] if lines else f"exit {done.returncode}"
        raise CopyCheckError(f"git ls-files failed in {repo}: {reason}{suffix}")
    names = done.stdout.decode("utf-8", errors="surrogateescape").split("\0")
    listed = frozenset(n for n in names if n and _is_regular_file(repo / n))
    code = tuple(sorted(n for n in listed if n.endswith(CODE_SUFFIXES)))
    return FileList(code=code, listed=listed)


def read_source(repo: Path, rel: str) -> bytes:
    """Return the bytes of a file of the repository; refuse a file above MAX_FILE_BYTES."""
    path = repo / rel
    if path.stat().st_size > MAX_FILE_BYTES:
        raise CopyCheckError(
            f"{rel} is larger than 1 MB; add it to .gitignore when it is generated or "
            "third-party code, or split it"
        )
    return path.read_bytes()


def install_hint() -> str:
    """Return the command that installs the pinned parser packages."""
    return f"{sys.executable} -m pip install --require-hashes -r requirements-copy-check.txt"


@cache
def _parser(suffix: str) -> Parser:
    module_name, function_name = GRAMMARS[suffix]
    try:
        import tree_sitter

        grammar = importlib.import_module(module_name)
    except ImportError as err:
        raise CopyCheckError(f"tree-sitter is not installed; run: {install_hint()}") from err
    language = tree_sitter.Language(getattr(grammar, function_name)())
    return tree_sitter.Parser(language)


def _preorder(root: Node) -> Iterable[Node]:
    stack = [root]
    while stack:
        node = stack.pop()
        yield node
        stack.extend(reversed(node.children))


def _first_error_line(root: Node) -> int:
    for node in _preorder(root):
        if node.is_error or node.is_missing:
            return node.start_point.row + 1
    return root.start_point.row + 1


def _tokens(body: Node) -> tuple[str, ...]:
    tokens: list[str] = []
    stack = [body]
    while stack:
        node = stack.pop()
        if node.type in COMMENT_TYPES:
            continue
        if node.type in LITERAL_TYPES:
            tokens.append("LIT")
        elif node.child_count:
            stack.extend(reversed(node.children))
        elif node.type in NAME_TYPES or node.type.endswith("_identifier"):
            tokens.append("ID")
        else:
            tokens.append(node.type)
    return tuple(tokens)


def _name_and_body(node: Node) -> tuple[Node, Node] | None:
    if node.type in FUNCTION_TYPES:
        name, body = node.child_by_field_name("name"), node.child_by_field_name("body")
    elif (
        node.type == "variable_declarator"
        and node.parent is not None
        and node.parent.type == "lexical_declaration"
    ):
        name, value = node.child_by_field_name("name"), node.child_by_field_name("value")
        if name is None or name.type != "identifier":
            return None
        if value is None or value.type not in FUNCTION_VALUE_TYPES:
            return None
        body = value.child_by_field_name("body")
    else:
        return None
    if name is None or body is None:
        return None
    return name, body


def functions_of(rel: str, source: bytes) -> list[Function]:
    """Return the functions of a source file whose body has at least MIN_BODY_LINES lines."""
    root = _parser(PurePosixPath(rel).suffix).parse(source).root_node
    if root.has_error:
        line = _first_error_line(root)
        raise CopyCheckError(
            f"cannot parse {rel}: syntax error at line {line}; "
            "fix the syntax and run the check again"
        )
    functions = []
    for node in _preorder(root):
        found = _name_and_body(node)
        if found is None:
            continue
        name, body = found
        if body.end_point.row - body.start_point.row + 1 < MIN_BODY_LINES:
            continue
        text = name.text.decode("utf-8", errors="replace") if name.text else ""
        functions.append(Function(text, rel, node.start_point.row + 1, _tokens(body)))
    return functions


def similarity(a: Sequence[str], b: Sequence[str]) -> float:
    """Return the ratio of equal tokens between two token lists, from 0.0 to 1.0."""
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()


def same_name_findings(functions: Iterable[Function]) -> list[SameNameFinding]:
    """Return one finding per name and file pair: the most similar bodies at or above the limit."""
    by_name: dict[str, list[Function]] = defaultdict(list)
    for function in functions:
        by_name[function.name].append(function)
    findings: list[SameNameFinding] = []
    for name, group in by_name.items():
        best: dict[tuple[str, str], SameNameFinding] = {}
        for first, second in itertools.combinations(group, 2):
            if first.path == second.path:
                continue
            first, second = sorted((first, second), key=lambda f: (f.path, f.line))
            files = (first.path, second.path)
            ratio = similarity(first.tokens, second.tokens)
            if ratio < SIMILARITY_THRESHOLD:
                continue
            if files not in best or ratio > best[files].similarity:
                best[files] = SameNameFinding(name, files, (first.line, second.line), ratio)
        findings.extend(best.values())
    return sorted(findings, key=lambda f: (f.files, f.name))


def names_by_file(functions: Iterable[Function]) -> dict[str, frozenset[str]]:
    """Return the set of function names of each file."""
    names: dict[str, set[str]] = defaultdict(set)
    for function in functions:
        names[function.path].add(function.name)
    return {path: frozenset(found) for path, found in names.items()}


def find_jscpd(repo: Path) -> str:
    """Return the path of the jscpd of the repository, or of the PATH."""
    local = repo / "node_modules" / ".bin" / "jscpd"
    if local.is_file():
        return str(local)
    found = shutil.which("jscpd")
    if found is None:
        raise CopyCheckError("jscpd is not installed; run: npm ci")
    return found


def _report_error(problem: str) -> CopyCheckError:
    return CopyCheckError(
        f"jscpd report is empty or not valid JSON: {problem}; "
        "run the check again, and report the error if it repeats"
    )


def parse_report(repo: Path, text: str) -> list[JscpdFinding]:
    """Return the file pairs of a jscpd JSON report, with paths relative to the repository."""
    try:
        report = json.loads(text)
    except json.JSONDecodeError as err:
        raise _report_error(f"not valid JSON at line {err.lineno}") from err
    duplicates = report.get("duplicates") if isinstance(report, dict) else None
    if not isinstance(duplicates, list):
        raise _report_error("no duplicates list")
    root = os.path.realpath(repo)
    pairs: dict[tuple[str, str], list[tuple[Place, Place]]] = defaultdict(list)
    for duplicate in duplicates:
        places = [
            Place(
                os.path.relpath(os.path.realpath(side["name"]), root),
                side["start"],
                side["end"],
            )
            for side in (duplicate["firstFile"], duplicate["secondFile"])
        ]
        if places[0].path == places[1].path:
            continue
        places.sort(key=lambda place: place.path)
        pairs[(places[0].path, places[1].path)].append((places[0], places[1]))
    return [
        JscpdFinding(files, tuple(sorted(blocks, key=lambda block: block[0].first)))
        for files, blocks in sorted(pairs.items())
    ]


def _run_jscpd(repo: Path, code: Sequence[str], output: str) -> None:
    command = [
        find_jscpd(repo),
        "--min-lines",
        str(JSCPD_MIN_LINES),
        "--min-tokens",
        str(JSCPD_MIN_TOKENS),
        "--format",
        JSCPD_FORMATS,
        "--reporters",
        "json",
        "--output",
        output,
        "--absolute",
        "--no-gitignore",
        *code,
    ]
    try:
        proc = subprocess.Popen(  # noqa: S603  the arguments are a fixed list
            command,
            cwd=repo,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
    except OSError as err:
        raise CopyCheckError(f"cannot run jscpd: {err}") from err
    try:
        _, stderr = proc.communicate(timeout=JSCPD_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired as err:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.communicate()
        raise CopyCheckError(
            f"jscpd ran longer than {JSCPD_TIMEOUT_SECONDS} seconds; check that node_modules/ "
            "and other generated folders are in .gitignore, then run the check again"
        ) from err
    if proc.returncode != 0:
        lines = stderr.decode("utf-8", errors="replace").strip().splitlines()
        raise _report_error(f"jscpd exit {proc.returncode}: {lines[-1] if lines else ''}")


def jscpd_findings(repo: Path, code: Sequence[str]) -> list[JscpdFinding]:
    """Run jscpd on the code files and return the file pairs that share copied blocks."""
    if not code:
        return []
    for rel in code:
        read_source(repo, rel)
    with tempfile.TemporaryDirectory() as output:
        _run_jscpd(repo, code, output)
        report = Path(output) / "jscpd-report.json"
        if not report.is_file():
            raise _report_error("the report file does not exist")
        text = report.read_text(encoding="utf-8")
    if not text.strip():
        raise _report_error("the report file is empty")
    return parse_report(repo, text)


def key_of(kind: str, files: tuple[str, str], name: str | None) -> str:
    """Return the text that identifies a copy."""
    return "\n".join([kind, *([name] if name is not None else []), *files])


def id_of(key: str) -> str:
    """Return the short id of a copy key."""
    return hashlib.sha256(key.encode()).hexdigest()[:8]


@dataclass(frozen=True)
class Entry:
    """One known copy of the list."""

    id: str
    kind: str
    files: tuple[str, str]
    name: str | None
    status: str
    reason: str

    @property
    def key(self) -> str:
        """The key of the copy that the entry names."""
        return key_of(self.kind, self.files, self.name)


def _shape_error(number: int, problem: str) -> CopyCheckError:
    return CopyCheckError(
        f"{LIST_NAME}: entry {number} has no valid shape: {problem}; "
        "fix the entry or restore the file from git"
    )


def _list_error(problem: str) -> CopyCheckError:
    return CopyCheckError(
        f"{LIST_NAME} has no valid shape: {problem}; fix the file or restore it from git"
    )


def _entry_problem(raw: object) -> str | None:
    if not isinstance(raw, dict):
        return "not an object"
    for field in REQUIRED_FIELDS:
        if field not in raw:
            return f"missing field {field}"
    for field in sorted(set(raw) - ENTRY_FIELDS):
        return f"unknown field {field}"
    kind, files, name = raw["kind"], raw["files"], raw.get("name")
    if kind not in KINDS:
        return "kind must be jscpd or same-name"
    if not (
        isinstance(files, list)
        and len(files) == 2
        and all(isinstance(f, str) for f in files)
        and files[0] < files[1]
    ):
        return "files must be two different paths in sorted order"
    if kind == "same-name" and not (isinstance(name, str) and name):
        return "a same-name entry needs a name"
    if kind == "jscpd" and "name" in raw:
        return "a jscpd entry has no name"
    reason = raw["reason"]
    if raw["status"] not in STATUSES:
        return "status must be found or kept"
    if raw["status"] == "kept" and not (isinstance(reason, str) and reason.strip()):
        return "a kept entry needs a reason"
    if raw["status"] == "found" and reason != "":
        return "a found entry has an empty reason"
    return None


def load_list(repo: Path) -> list[Entry]:
    """Read and check the list of known copies."""
    path = repo / LIST_NAME
    if not path.is_file():
        raise CopyCheckError(
            f"{LIST_NAME} does not exist; run copy_check.py init once for this project"
        )
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as err:
        raise CopyCheckError(
            f"{LIST_NAME} is not valid JSON at line {err.lineno}; "
            "fix the file or restore it from git"
        ) from err
    except UnicodeDecodeError as err:
        raise _list_error("not UTF-8 text") from err
    if not isinstance(data, dict):
        raise _list_error("not an object")
    version = data.get("version")
    if isinstance(version, bool) or not isinstance(version, int):
        raise _list_error("version is not an integer")
    if not 1 <= version <= LIST_VERSION:
        raise CopyCheckError(
            f"{LIST_NAME} has version {version}; this copy_check.py reads versions 1 to "
            f"{LIST_VERSION}; copy the current copy_check.py from the harness"
        )
    raw_entries = data.get("entries")
    if not isinstance(raw_entries, list):
        raise _list_error("entries is not a list")
    entries: list[Entry] = []
    seen: dict[str, int] = {}
    for number, raw in enumerate(raw_entries, start=1):
        problem = _entry_problem(raw)
        if problem is not None:
            raise _shape_error(number, problem)
        entry = Entry(
            raw["id"],
            raw["kind"],
            (raw["files"][0], raw["files"][1]),
            raw.get("name"),
            raw["status"],
            raw["reason"],
        )
        expected = id_of(entry.key)
        if entry.id != expected:
            raise _shape_error(number, f"id does not match the key; expected {expected}")
        if entry.key in seen:
            raise _shape_error(number, f"the key is the key of entry {seen[entry.key]}")
        seen[entry.key] = number
        entries.append(entry)
    return entries


@dataclass(frozen=True)
class Copy:
    """A copy that the scan found."""

    kind: str
    files: tuple[str, str]
    name: str | None
    similarity: float
    blocks: tuple[tuple[Place, Place], ...]

    @property
    def key(self) -> str:
        """The key of the copy."""
        return key_of(self.kind, self.files, self.name)

    @property
    def id(self) -> str:
        """The short id of the copy."""
        return id_of(self.key)


@dataclass(frozen=True)
class Scan:
    """The result of one scan of a repository."""

    files: FileList
    copies: tuple[Copy, ...]
    names: dict[str, frozenset[str]]


class Progress:
    """Counts the files that were read; as a context manager it reports the count to stderr."""

    def __init__(self) -> None:
        self.done = 0
        self.total = 0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._report, daemon=True)

    def _report(self) -> None:
        while not self._stop.wait(PROGRESS_SECONDS):
            print(f"copy check: {self.done} of {self.total} files read", file=sys.stderr)

    def __enter__(self) -> Progress:
        self._thread.start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._stop.set()
        self._thread.join()


def scan(repo: Path, progress: Progress) -> Scan:
    """Find the same-name copies, then the jscpd copies, of the code files of the repository."""
    files = list_files(repo)
    progress.total = len(files.code)
    functions: list[Function] = []
    for rel in files.code:
        functions.extend(functions_of(rel, read_source(repo, rel)))
        progress.done += 1
    copies = [
        Copy(
            "same-name",
            found.files,
            found.name,
            found.similarity,
            (
                (
                    Place(found.files[0], found.lines[0], found.lines[0]),
                    Place(found.files[1], found.lines[1], found.lines[1]),
                ),
            ),
        )
        for found in same_name_findings(functions)
    ]
    copies.extend(
        Copy("jscpd", found.files, None, 1.0, found.blocks)
        for found in jscpd_findings(repo, files.code)
    )
    copies.sort(key=lambda copy: (copy.files, copy.kind, copy.name or ""))
    return Scan(files, tuple(copies), names_by_file(functions))


def new_copies(entries: Sequence[Entry], scan: Scan) -> list[Copy]:
    """Return the copies of the scan that no entry names."""
    known = {entry.key for entry in entries}
    return [copy for copy in scan.copies if copy.key not in known]


def stale_entries(entries: Sequence[Entry], scan: Scan) -> list[Entry]:
    """Return the entries whose copy no longer exists, in list order."""
    found = {copy.key for copy in scan.copies}
    stale = []
    for entry in entries:
        if entry.kind == "jscpd":
            gone = entry.key not in found
        else:
            gone = any(entry.name not in scan.names.get(file, frozenset()) for file in entry.files)
            gone = gone or (entry.status == "found" and entry.key not in found)
        if gone:
            stale.append(entry)
    return stale


def map_of(rel: str, maps: frozenset[str]) -> str | None:
    """Return the KNOWLEDGE.md of the folder of a file, or of its nearest parent folder."""
    folders = rel.split("/")[:-1]
    for depth in range(len(folders), -1, -1):
        candidate = "/".join([*folders[:depth], MAP_NAME])
        if candidate in maps:
            return candidate
    return None


def _map_finding(repo: Path, files: FileList, map_path: str, number: int, line: str) -> str | None:
    if not line.startswith("- "):
        return None
    matched = MAP_LINE.fullmatch(line)
    if matched is None:
        return f'map line has no valid shape: {map_path}:{number}; write "- <knowledge>: `<path>`"'
    path = matched["path"]
    root = repo.resolve()
    target = (repo / path).resolve()
    if PurePosixPath(path).is_absolute() or not target.is_relative_to(root) or not target.is_file():
        return (
            f"map line names a missing file: {map_path}:{number}: {path}; "
            "fix the path or remove the line"
        )
    if target.relative_to(root).as_posix() not in files.listed:
        return (
            f"map line names an ignored file: {map_path}:{number}: {path}; "
            "name a file that git does not ignore"
        )
    return None


def map_findings(repo: Path, files: FileList) -> list[str]:
    """Return one line per broken knowledge line of each KNOWLEDGE.md, by map and line."""
    findings = []
    for map_path in sorted(p for p in files.listed if PurePosixPath(p).name == MAP_NAME):
        text = read_source(repo, map_path).decode("utf-8", errors="replace")
        for number, line in enumerate(text.splitlines(), start=1):
            finding = _map_finding(repo, files, map_path, number, line)
            if finding is not None:
                findings.append(finding)
    return findings


def _place_line(place: Place, kind: str, maps: frozenset[str]) -> str:
    where = map_of(place.path, maps)
    note = f"(map: {where})" if where else f"(no {MAP_NAME} covers this file)"
    if kind == "jscpd":
        count = place.last - place.first + 1
        return f"  {place.path}:{place.first}-{place.last} ({count} lines) {note}"
    return f"  {place.path}:{place.first} {note}"


def _rename_hint(copy: Copy, stale: Sequence[Entry], code: frozenset[str]) -> list[str]:
    lines = []
    for entry in stale:
        if entry.kind != copy.kind or entry.name != copy.name:
            continue
        shared = set(entry.files) & set(copy.files)
        if len(shared) != 1:
            continue
        old = next(file for file in entry.files if file not in shared)
        if old in code:
            continue
        new = next(file for file in copy.files if file not in shared)
        lines += [
            f"  This looks like known copy {entry.id} after a rename of {old}:",
            f"  copy_check.py move {old} {new}",
        ]
    return lines


def _new_copy_block(
    copy: Copy, stale: Sequence[Entry], maps: frozenset[str], code: frozenset[str]
) -> list[str]:
    label = f": {copy.name}" if copy.name is not None else ""
    lines = [f"new copy {copy.id} ({copy.kind}, {round(copy.similarity * 100)}% similar){label}"]
    for block in copy.blocks:
        lines.extend(_place_line(place, copy.kind, maps) for place in block)
    lines += _rename_hint(copy, stale, code) or [
        "  Move the code to the owner module of this knowledge (see the map),",
        f"  or keep both copies: copy_check.py keep {copy.id} "
        '--reason "<why the copies stay apart>"',
    ]
    return lines


def _stale_block(entry: Entry, code: frozenset[str]) -> list[str]:
    label = f"same-name: {entry.name}" if entry.name is not None else "jscpd"
    lines = [f"stale entry {entry.id} ({label}): the copy no longer exists"]
    lines.extend(f"  {file}" + ("" if file in code else " (not found)") for file in entry.files)
    lines += [
        "  If a file was renamed: copy_check.py move <old-path> <new-path>",
        "  If the copy is gone: copy_check.py prune",
    ]
    return lines


def check_lines(repo: Path, entries: Sequence[Entry], scan: Scan) -> tuple[list[str], int]:
    """Return the output lines of the check command and its exit code."""
    code = frozenset(scan.files.code)
    maps = frozenset(p for p in scan.files.listed if PurePosixPath(p).name == MAP_NAME)
    fresh = new_copies(entries, scan)
    stale = stale_entries(entries, scan)
    findings = map_findings(repo, scan.files)
    lines: list[str] = []
    for copy in fresh:
        lines.extend(_new_copy_block(copy, stale, maps, code))
    for entry in stale:
        lines.extend(_stale_block(entry, code))
    lines.extend(findings)
    lines.append(
        f"copy check: {len(fresh)} new copies, {len(stale)} stale entries, "
        f"{len(findings)} map findings ({len(code)} files, {len(entries)} known copies)"
    )
    return lines, 1 if fresh or stale or findings else 0


def _scan(repo: Path) -> Scan:
    with Progress() as progress:
        return scan(repo, progress)


def _check(repo: Path) -> int:
    entries = load_list(repo)
    lines, status = check_lines(repo, entries, _scan(repo))
    print("\n".join(lines))
    return status


class Refusal(CopyCheckError):
    """A command that refuses to write; its text is the whole exit-1 line."""


class ListLock:
    """The lock file of the list; a second holder is refused."""

    def __init__(self, repo: Path) -> None:
        self._path = repo / LOCK_NAME

    def __enter__(self) -> ListLock:
        try:
            os.close(os.open(self._path, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
        except FileExistsError as err:
            raise Refusal(
                f"{LIST_NAME} is being written by another run (lock file {LOCK_NAME}); "
                "run the command again when it ends, or delete the lock file "
                "when no other run is active"
            ) from err
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._path.unlink(missing_ok=True)


def file_hashes(repo: Path) -> dict[str, str]:
    """Return the SHA-256 of each code file of the repository."""
    return {
        rel: hashlib.sha256(read_source(repo, rel)).hexdigest() for rel in list_files(repo).code
    }


def _entry_data(entry: Entry) -> dict[str, object]:
    data: dict[str, object] = {"id": entry.id, "kind": entry.kind, "files": list(entry.files)}
    if entry.name is not None:
        data["name"] = entry.name
    data.update(status=entry.status, reason=entry.reason)
    return data


def write_list(repo: Path, entries: Sequence[Entry]) -> None:
    """Replace the list of known copies in one atomic step."""
    ordered = sorted(entries, key=lambda e: (e.files, e.kind, e.name or ""))
    text = json.dumps(
        {"version": LIST_VERSION, "entries": [_entry_data(e) for e in ordered]}, indent=2
    )
    with tempfile.NamedTemporaryFile(
        "w", dir=repo, prefix="known-copies.", suffix=".tmp", delete=False, encoding="utf-8"
    ) as temporary:
        try:
            temporary.write(text + "\n")
            temporary.flush()
            os.fsync(temporary.fileno())
            os.replace(temporary.name, repo / LIST_NAME)
        except BaseException:
            Path(temporary.name).unlink(missing_ok=True)
            raise


def _save(repo: Path, hashes_at_start: dict[str, str], entries: Sequence[Entry]) -> None:
    _require_unchanged(repo, hashes_at_start)
    write_list(repo, entries)


def _require_unchanged(repo: Path, hashes_at_start: dict[str, str]) -> None:
    if file_hashes(repo) != hashes_at_start:
        raise Refusal("files changed during the run; run the command again")


def _as_entry(copy: Copy, status: str = "found", reason: str = "") -> Entry:
    return Entry(copy.id, copy.kind, copy.files, copy.name, status, reason)


def _init(repo: Path) -> str:
    with ListLock(repo):
        if (repo / LIST_NAME).exists():
            raise Refusal(
                f"{LIST_NAME} exists; init runs once per project; use keep, prune or move"
            )
        before = file_hashes(repo)
        entries = [_as_entry(copy) for copy in _scan(repo).copies]
        _save(repo, before, entries)
    jscpd = sum(1 for e in entries if e.kind == "jscpd")
    same_name = len(entries) - jscpd
    return f"{LIST_NAME} written: {len(entries)} copies ({jscpd} jscpd, {same_name} same-name)"


def _keep(repo: Path, copy_id: str, reason: str) -> str:
    if reason.strip() == "":
        raise Refusal("--reason is empty; write why the copies stay apart")
    with ListLock(repo):
        entries = load_list(repo)
        before = file_hashes(repo)
        result = _scan(repo)
        kept = [e for e in entries if e.id == copy_id and e.status == "found"]
        fresh = [c for c in new_copies(entries, result) if c.id == copy_id]
        if kept:
            entries = [
                replace(e, status="kept", reason=reason) if e in kept else e for e in entries
            ]
        elif fresh:
            entries = [*entries, _as_entry(fresh[0], "kept", reason)]
        else:
            raise Refusal(
                f"no new copy and no found entry has the id {copy_id}; "
                "run copy_check.py check for the ids"
            )
        _save(repo, before, entries)
    return f"copy {copy_id} kept: {reason}"


def _prune(repo: Path) -> str:
    with ListLock(repo):
        entries = load_list(repo)
        before = file_hashes(repo)
        stale = stale_entries(entries, _scan(repo))
        _require_unchanged(repo, before)
        if not stale:
            return "no stale entry"
        gone = {e.key for e in stale}
        write_list(repo, [e for e in entries if e.key not in gone])
    return f"removed {len(stale)} stale entries: {', '.join(e.id for e in stale)}"


def _moved(entry: Entry, old: str, new: str) -> Entry:
    first, second = sorted(new if file == old else file for file in entry.files)
    files = (first, second)
    return replace(entry, id=id_of(key_of(entry.kind, files, entry.name)), files=files)


def _move(repo: Path, old: str, new: str) -> str:
    with ListLock(repo):
        entries = load_list(repo)
        before = file_hashes(repo)
        if not any(old in e.files for e in entries):
            raise Refusal(f"no entry names {old}")
        if new not in list_files(repo).code:
            raise Refusal(f"{new} is not in the file list (missing, ignored or not a code file)")
        moved = [(e, _moved(e, old, new)) if old in e.files else (e, e) for e in entries]
        owners = {e.key: e for e in entries if old not in e.files}
        for before_move, after in moved:
            if before_move is after:
                continue
            owner = owners.setdefault(after.key, before_move)
            if owner is not before_move:
                raise Refusal(
                    f"moving {old} to {new} gives entry {before_move.id} "
                    f"the key of entry {owner.id}; "
                    "run copy_check.py prune or edit the two entries"
                )
        for before_move, after in moved:
            if after.files[0] == after.files[1]:
                raise Refusal(f"moving {old} to {new} gives entry {before_move.id} one file twice")
        _save(repo, before, [after for _, after in moved])
    count = sum(1 for e in entries if old in e.files)
    return f"moved {old} to {new} in {count} entries"


def main(argv: list[str]) -> int:
    """Run the command line; return the exit code."""

    def repo_option(default: str) -> argparse.ArgumentParser:
        option = argparse.ArgumentParser(add_help=False)
        option.add_argument("--repo", metavar="PATH", default=default)
        return option

    parser = argparse.ArgumentParser(
        prog="copy_check.py",
        parents=[repo_option(".")],
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=SETUP_HELP,
    )
    commands = parser.add_subparsers(dest="command", required=True)
    hidden = repo_option(argparse.SUPPRESS)
    commands.add_parser("check", parents=[hidden], help="compare the copies with the list")
    commands.add_parser("init", parents=[hidden], help="write the list with every copy found")
    keep = commands.add_parser("keep", parents=[hidden], help="keep a copy, with a reason")
    keep.add_argument("id")
    keep.add_argument("--reason", required=True)
    commands.add_parser("prune", parents=[hidden], help="remove the stale entries")
    move = commands.add_parser("move", parents=[hidden], help="follow a file rename in the list")
    move.add_argument("old_path")
    move.add_argument("new_path")
    args = parser.parse_args(argv)
    repo = Path(args.repo)
    try:
        if args.command == "check":
            return _check(repo)
        if args.command == "init":
            message = _init(repo)
        elif args.command == "keep":
            message = _keep(repo, args.id, args.reason)
        elif args.command == "prune":
            message = _prune(repo)
        else:
            message = _move(repo, args.old_path, args.new_path)
        print(message)
        return 0
    except Refusal as err:
        print(err)
        return 1
    except CopyCheckError as err:
        print(err)
    except Exception as err:  # noqa: BLE001  every failure ends in an exit-2 line
        print(
            f"copy check: unexpected error: {type(err).__name__}: {err}; "
            "run the command again, and report the error if it repeats"
        )
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
