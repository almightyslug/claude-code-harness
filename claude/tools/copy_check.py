"""Find functions with one name and a similar body in two files of a repository."""

from __future__ import annotations

import difflib
import importlib
import itertools
import stat
import subprocess
import sys
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path, PurePosixPath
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
