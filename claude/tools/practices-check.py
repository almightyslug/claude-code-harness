#!/usr/bin/env python3
"""Print the analyzers that a repository lacks, in its configuration or in its check command.

practices-exceptions.json in the folder above this script excepts items of a repository, each with a
reason: {"owner/name": {"copy-check": "the reason"}}. Each exception that applies is named on stderr.

Exit 0: no item is missing. Exit 1: one line per missing item on stdout. Exit 2: an error line on stdout.
"""
from __future__ import annotations

import argparse
import configparser
import json
import posixpath
import re
import shlex
import subprocess
import sys
import threading
import tomllib
from pathlib import Path
from typing import Callable, TextIO, TypeVar

from _languages import LANGUAGES, language_of

T = TypeVar("T")

MAX_BYTES = 1000000
PROGRESS_SECONDS = 3.0
RUFF_RULES = ("E", "W", "B", "S", "ASYNC")
TS_SOURCE_SUFFIXES = (".ts", ".tsx", ".mts", ".cts")
STRICT_OPTIONS = ("strict", "noUncheckedIndexedAccess")
JS_OPTIONS = ("allowJs", "checkJs")
ESLINT_FILES = tuple(f"eslint.config.{ext}" for ext in ("js", "mjs", "cjs", "ts", "mts", "cts")) + tuple(
    f".eslintrc.{ext}" for ext in ("json", "js", "cjs", "yml", "yaml"))
DENY_LEVELS = ("deny", "forbid")
_STRING_OR_COMMENT = re.compile(r'"(?:\\.?|[^"\\])*(?:"|\Z)|//[^\n]*|/\*.*?(?:\*/|\Z)', re.DOTALL)
_STRING_OR_TRAILING_COMMA = re.compile(r'"(?:\\.?|[^"\\])*(?:"|\Z)|,(?=\s*[}\]])')


class ConfigError(Exception):
    """An error whose text is the full message for stdout."""


_ASSIGNMENT = re.compile(r"[A-Za-z_]\w*=")
_MAKE_RULE = re.compile(r"([^\s:#=][^:=]*):(?!=)(.*)")
_JUST_RECIPE = re.compile(r"@?([A-Za-z_][\w-]*)[^:=\n]*:(?!=)(.*)")
_NODE_RUNNERS = ("npm", "pnpm", "yarn")


def _simple_commands(checks: str) -> list[list[str]]:
    commands: list[list[str]] = []
    for line in checks.split("\n"):
        lexer = shlex.shlex(line, posix=True, punctuation_chars=True)
        current: list[str] = []
        try:
            for token in lexer:
                if all(char in lexer.punctuation_chars for char in token):
                    commands.append(current)
                    current = []
                else:
                    current.append(token)
        except ValueError:
            current = []
        commands.append(current)
    result = []
    for words in commands:
        while words and _ASSIGNMENT.match(words[0]):
            words = words[1:]
        if words:
            result.append(words)
    return result


def _script_name(runner: str, args: list[str]) -> str | None:
    words = [word for word in args if not word.startswith("-")]
    if not words:
        return None
    if words[0] in ("run", "run-script"):
        return words[1] if len(words) > 1 else None
    if runner == "npm":
        return "test" if words[0] == "test" else None
    return words[0]


def _package_script(repo: Repo, name: str | None) -> tuple[str, str] | None:
    text = repo.read_text("package.json")
    if text is None:
        return None
    data = parse_jsonc("package.json", text)
    scripts = data.get("scripts") if isinstance(data, dict) else None
    script = scripts.get(name) if isinstance(scripts, dict) and name else None
    return ("package.json", script) if isinstance(script, str) else None


def _rule_text(lines: list[str], header: re.Pattern[str], is_body: Callable[[str], bool], wanted: list[str]) -> str:
    """Return the body lines of the wanted rules and of their prerequisites; the first rule when none is wanted."""
    order: list[str] = []
    needs: dict[str, list[str]] = {}
    bodies: dict[str, list[str]] = {}
    current: list[str] = []
    for line in lines:
        match = None if not line or line[0] in " \t" else header.fullmatch(line)
        if match:
            current = match[1].split() if header is _MAKE_RULE else [match[1]]
            prerequisites = match[2].split("|")[0].split("#")[0]
            for name in current:
                if name not in needs:
                    order.append(name)
                needs.setdefault(name, []).extend(re.findall(r"[A-Za-z_.][\w.-]*", prerequisites))
                bodies.setdefault(name, [])
        elif is_body(line):
            for name in current:
                bodies[name].append(line.strip())
        elif line.strip():
            current = []
    if not wanted:
        wanted = [next((name for name in order if not name.startswith(".")), "")]
    chosen: list[str] = []
    pending = [name for name in wanted if name in needs]
    while pending:
        name = pending.pop(0)
        if name not in chosen:
            chosen.append(name)
            pending.extend(needs[name])
    return "\n".join(line for name in chosen for line in bodies[name])


def _make_text(repo: Repo, args: list[str]) -> tuple[str, str] | None:
    text = repo.read_text("Makefile")
    if text is None:
        return None
    targets = [word for word in args if not word.startswith("-") and not _ASSIGNMENT.match(word)]
    return "Makefile", _rule_text(text.splitlines(), _MAKE_RULE, lambda line: line.startswith("\t"), targets)


def _is_indented(line: str) -> bool:
    return line[:1] in (" ", "\t") and bool(line.strip())


def _just_text(repo: Repo, args: list[str]) -> tuple[str, str] | None:
    for rel in ("justfile", "Justfile"):
        text = repo.read_text(rel) if rel in repo.tracked else None
        if text is not None:
            recipes = [word for word in args if not word.startswith("-")]
            return rel, _rule_text(text.splitlines(), _JUST_RECIPE, _is_indented, recipes)
    return None


def _called(repo: Repo, tracked: set[str], words: list[str]) -> tuple[str, str] | None:
    first, args = words[0], words[1:]
    rel = posixpath.normpath(first)
    if rel in tracked:
        text = repo.read_text(rel)
        return None if text is None else (rel, text)
    if first in _NODE_RUNNERS:
        return _package_script(repo, _script_name(first, args))
    if first == "make":
        return _make_text(repo, args)
    if first == "just":
        return _just_text(repo, args)
    return None


def called_texts(repo: Path, checks: str, tracked: set[str]) -> tuple[str, list[str]]:
    """Return the command joined with the text of each called file, and the called files in the order found."""
    reader = Repo(repo, tracked, sys.stderr)
    texts, files = [checks], []
    for words in _simple_commands(checks):
        called = _called(reader, tracked, words)
        if called:
            texts.append(called[1])
            if called[0] not in files:
                files.append(called[0])
    return "\n".join(texts), files


def with_progress(work: Callable[[], T], seconds: float, stream: TextIO, repo: Path) -> T:
    """Run work; when it takes longer than seconds, write one progress line to stream."""
    def notice() -> None:
        stream.write(f"practices-check: still checking {repo}\n")
        stream.flush()

    timer = threading.Timer(seconds, notice)
    timer.daemon = True
    timer.start()
    try:
        return work()
    finally:
        timer.cancel()


def _fail(rel: str, problem: str) -> ConfigError:
    return ConfigError(f"practices-check: {rel}: {problem}")


def _with_line(problem: str, line: int | None) -> str:
    return f"{problem} at line {line}" if line else problem


class Repo:
    """Read access to the configuration files of one repository root."""

    def __init__(self, root: Path, tracked: set[str], notes: TextIO) -> None:
        self.root = root.resolve()
        self.tracked = tracked
        self.notes = notes
        self._parsed: dict[tuple[str, str], object] = {}

    def read_text(self, rel: str, shown: str | None = None) -> str | None:
        """Return the text of a file under the root, None when it is absent; refuse an unsafe file."""
        shown = shown or rel
        path = self.root / rel
        if not path.exists():
            return None
        try:
            resolved = path.resolve()
        except (OSError, RuntimeError) as err:
            raise _fail(shown, f"cannot read: {err}; check the file permissions") from err
        return self.read_resolved(resolved, shown)

    def read_resolved(self, resolved: Path, shown: str) -> str:
        if not resolved.is_relative_to(self.root):
            raise _fail(shown, "the file is outside the repository")
        if not resolved.is_file():
            raise _fail(shown, "the file is not a regular file")
        try:
            with resolved.open("rb") as handle:
                data = handle.read(MAX_BYTES + 1)
        except OSError as err:
            raise _fail(shown, f"cannot read: {err.strerror or err}; check the file permissions") from err
        if len(data) > MAX_BYTES:
            raise _fail(shown, "the file is larger than 1 MB")
        if not data.strip():
            raise _fail(shown, "the file is empty")
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError as err:
            raise _fail(shown, "cannot read: the file is not UTF-8 text; check the file permissions") from err

    def toml(self, rel: str) -> dict | None:
        key = ("toml", rel)
        if key not in self._parsed:
            text = self.read_text(rel)
            self._parsed[key] = None if text is None else self._parse_toml(rel, text)
        return self._parsed[key]  # type: ignore[return-value]

    @staticmethod
    def _parse_toml(rel: str, text: str) -> dict:
        try:
            return tomllib.loads(text)
        except tomllib.TOMLDecodeError as err:
            match = re.search(r"at line (\d+)", str(err))
            raise _fail(rel, _with_line("not valid TOML", int(match[1]) if match else None)) from err

    def jsonc(self, rel: str) -> object | None:
        text = self.read_text(rel)
        return None if text is None else parse_jsonc(rel, text)

    def ini(self, rel: str) -> configparser.ConfigParser | None:
        text = self.read_text(rel)
        if text is None:
            return None
        parser = configparser.ConfigParser(interpolation=None)
        try:
            parser.read_string(text)
        except configparser.Error as err:
            line = getattr(err, "lineno", None) or (getattr(err, "errors", None) or [(None,)])[0][0]
            raise _fail(rel, _with_line("not valid INI", line)) from err
        return parser


def parse_jsonc(shown: str, text: str) -> object:
    """Parse JSON with comments and trailing commas; line numbers of errors stay right."""
    def drop_comment(match: re.Match[str]) -> str:
        token = match[0]
        return token if token.startswith('"') else "\n" * token.count("\n")

    def drop_comma(match: re.Match[str]) -> str:
        return match[0] if match[0].startswith('"') else ""

    cleaned = _STRING_OR_TRAILING_COMMA.sub(drop_comma, _STRING_OR_COMMENT.sub(drop_comment, text))
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError as err:
        raise _fail(shown, _with_line("not valid JSON", err.lineno)) from err


class Tsconfig:
    """The merged compilerOptions, the reasons that a file is absent, and whether a package is unread."""

    def __init__(self) -> None:
        self.options: dict = {}
        self.reasons: list[str] = []
        self.unresolved = False


def read_tsconfig(repo: Repo) -> Tsconfig:
    """Merge compilerOptions along the extends chain of tsconfig.json."""
    result = Tsconfig()
    if not (repo.root / "tsconfig.json").exists():
        result.reasons.append("the file does not exist")
        return result
    result.options = _chain_options(repo, repo.root / "tsconfig.json", "tsconfig.json", set(), result)
    return result


def _chain_options(repo: Repo, path: Path, shown: str, seen: set[Path], result: Tsconfig) -> dict:
    resolved = path.resolve()
    if resolved in seen:
        return {}
    seen.add(resolved)
    data = parse_jsonc(shown, repo.read_resolved(resolved, shown))
    data = data if isinstance(data, dict) else {}
    extends = data.get("extends", [])
    merged: dict = {}
    for value in [extends] if isinstance(extends, str) else extends:
        if isinstance(value, str):
            merged.update(_extended_options(repo, resolved.parent, shown, value, seen, result))
    own = data.get("compilerOptions")
    merged.update(own if isinstance(own, dict) else {})
    return merged


def _extended_options(repo: Repo, folder: Path, shown: str, value: str, seen: set[Path], result: Tsconfig) -> dict:
    if value.startswith((".", "/")):
        target = folder / value
        if not target.suffix:
            target = target.with_name(target.name + ".json")
        target = Path(target.resolve())
        if not target.is_relative_to(repo.root):
            raise _fail(value, "the file is outside the repository")
        label = target.relative_to(repo.root).as_posix()
    else:
        modules = repo.root / "node_modules"
        if not modules.exists():
            repo.notes.write(f"practices-check: {shown} extends {value}; run npm install to check it\n")
            result.unresolved = True
            return {}
        target = modules / (value if value.endswith(".json") else f"{value}/tsconfig.json")
        label = target.relative_to(repo.root).as_posix()
    if not target.exists():
        result.reasons.append(f"extends {value}: the file does not exist")
        return {}
    return _chain_options(repo, target, label, seen, result)


COMMAND_ITEMS = {
    "python-ruff-format": (r"\bruff\s+format\b[^;&|\n]*--check", "ruff format --check"),
    "python-ruff-check": (r"\bruff\s+check\b", "ruff check"),
    "python-mypy": (r"\bmypy\b", "mypy"),
    "typescript-tsc": (r"\btsc\b", "tsc"),
    "typescript-eslint": (r"\beslint\b", "eslint"),
    "typescript-prettier": (r"\bprettier\b[^;&|\n]*--check", "prettier --check"),
    "typescript-audit-ci": (r"\baudit-ci\b", "audit-ci"),
    "rust-fmt": (r"\bcargo\s+fmt\b[^;&|\n]*--check", "cargo fmt --check"),
    "rust-clippy": (r"\bcargo\s+clippy\b[^;&|\n]*-D\s*warnings", "cargo clippy -- -D warnings"),
    "rust-cargo-deny": (r"\bcargo\s+deny\b[^;&|\n]*\bcheck\b", "cargo deny check"),
    "shell-shellcheck": (r"\bshellcheck\b", "shellcheck"),
}


def _ruff_rules(repo: Repo) -> str | None:
    used, table = None, None
    for rel in (".ruff.toml", "ruff.toml"):
        data = repo.toml(rel)
        if data is not None:
            used, table = rel, data
            break
    else:
        data = repo.toml("pyproject.toml")
        ruff = ((data or {}).get("tool") or {}).get("ruff")
        if isinstance(ruff, dict):
            used, table = "pyproject.toml", ruff
    selected: set[str] = set()
    for scope in (table or {}, (table or {}).get("lint") or {}):
        for key in ("select", "extend-select"):
            values = scope.get(key) if isinstance(scope, dict) else None
            selected.update(v for v in values if isinstance(v, str)) if isinstance(values, list) else None
    missing = [] if "ALL" in selected else [rule for rule in RUFF_RULES if rule not in selected]
    if not missing:
        return None
    return f"select the ruff rules {', '.join(missing)} in {used or 'ruff.toml or pyproject.toml'}"


def _mypy_strict(repo: Repo) -> str | None:
    ini = repo.ini("mypy.ini")
    if ini is not None and ini.has_section("mypy"):
        try:
            strict = ini.getboolean("mypy", "strict", fallback=False)
        except ValueError:
            strict = False
    else:
        data = repo.toml("pyproject.toml")
        strict = (((data or {}).get("tool") or {}).get("mypy") or {}).get("strict") is True
    return None if strict else "set strict = true for mypy in pyproject.toml or mypy.ini"


def _tsconfig_strict(repo: Repo) -> str | None:
    config = read_tsconfig(repo)
    has_ts = any(name.endswith(TS_SOURCE_SUFFIXES) for name in repo.tracked)
    required = STRICT_OPTIONS if has_ts else STRICT_OPTIONS + JS_OPTIONS
    missing = [opt for opt in required if config.options.get(opt) is not True]
    if config.unresolved:
        missing = [opt for opt in missing if opt in config.options]
    if not missing:
        return None
    reason = f" ({'; '.join(config.reasons)})" if config.reasons else ""
    return f"set {', '.join(missing)} to true in compilerOptions of tsconfig.json{reason}"


def _eslint_strict(repo: Repo) -> str | None:
    for rel in ESLINT_FILES:
        text = repo.read_text(rel)
        if text is not None:
            if "strictTypeChecked" in text or "strict-type-checked" in text:
                return None
            break
    return "use the strictTypeChecked configuration of typescript-eslint in eslint.config.js"


def _audit_ci_config(repo: Repo) -> str | None:
    if isinstance(repo.jsonc("audit-ci.jsonc"), dict):
        return None
    return "create audit-ci.jsonc with the allow list of audit-ci"


def _cargo_level(repo: Repo, family: str, name: str, levels: tuple[str, ...], advice: str) -> str | None:
    data = repo.toml("Cargo.toml") or {}
    for lints in (data.get("lints"), (data.get("workspace") or {}).get("lints")):
        value = (lints.get(family) or {}).get(name) if isinstance(lints, dict) else None
        if isinstance(value, dict):
            value = value.get("level")
        if value in levels:
            return None
    return advice


def _clippy_unwrap(repo: Repo) -> str | None:
    return _cargo_level(repo, "clippy", "unwrap_used", DENY_LEVELS,
                        'set unwrap_used = "deny" in [lints.clippy] or [workspace.lints.clippy] of Cargo.toml')


def _unsafe_code(repo: Repo) -> str | None:
    return _cargo_level(repo, "rust", "unsafe_code", DENY_LEVELS,
                        'set unsafe_code = "forbid" in [lints.rust] or [workspace.lints.rust] of Cargo.toml')


def _deny_config(repo: Repo) -> str | None:
    return None if repo.toml("deny.toml") is not None else "create deny.toml for cargo deny"


CONFIG_ITEMS: dict[str, Callable[[Repo], str | None]] = {
    "python-ruff-rules": _ruff_rules,
    "python-mypy-strict": _mypy_strict,
    "typescript-tsconfig-strict": _tsconfig_strict,
    "typescript-eslint-strict": _eslint_strict,
    "typescript-audit-ci-config": _audit_ci_config,
    "rust-clippy-unwrap": _clippy_unwrap,
    "rust-unsafe-code": _unsafe_code,
    "rust-deny-config": _deny_config,
}

ITEM_ORDER = (
    "python-ruff-format", "python-ruff-check", "python-ruff-rules", "python-mypy", "python-mypy-strict",
    "typescript-tsc", "typescript-tsconfig-strict", "typescript-eslint", "typescript-eslint-strict",
    "typescript-prettier", "typescript-audit-ci", "typescript-audit-ci-config",
    "rust-fmt", "rust-clippy", "rust-clippy-unwrap", "rust-unsafe-code", "rust-cargo-deny", "rust-deny-config",
    "shell-shellcheck",
)
PACKAGE_JSON_ITEMS = ("typescript-audit-ci", "typescript-audit-ci-config")
COPY_CHECK_NAME = "copy_check.py"
LIST_NAME = "known-copies.json"
HARNESS_MARKER = "claude/tools/practices-check.py"
COPY_CHECK_ITEM = "copy-check"
EXCEPTIONS_PATH = Path(__file__).resolve().parents[1] / "practices-exceptions.json"


def tracked_files(repo: Path) -> set[str]:
    """Return the paths that git lists for the repository."""
    try:
        done = subprocess.run(["git", "-C", str(repo), "ls-files", "-z"], capture_output=True, check=False)
    except OSError as err:
        raise ConfigError(f"practices-check: git ls-files failed in {repo}: {err}; "
                          "pass the root of a git repository") from err
    if done.returncode != 0:
        reason = done.stderr.decode(errors="replace").strip().splitlines()
        raise ConfigError(f"practices-check: git ls-files failed in {repo}: {reason[0] if reason else 'exit ' + str(done.returncode)}; "
                          "pass the root of a git repository")
    return {name for name in done.stdout.decode("utf-8", errors="surrogateescape").split("\0") if name}


def _copy_check_path(text: str) -> str | None:
    """Return the normalized path of the first copy_check.py word that a later word `check` follows."""
    for words in _simple_commands(text):
        for index, word in enumerate(words):
            if posixpath.basename(word) == COPY_CHECK_NAME and "check" in words[index + 1:]:
                return posixpath.normpath(word)
    return None


def _same_bytes_as_harness(repo: Repo, called: str) -> bool:
    if posixpath.isabs(called):
        return False
    path = (repo.root / called).resolve()
    if not path.is_relative_to(repo.root) or not path.is_file():
        return False
    return path.read_bytes() == Path(__file__).with_name(COPY_CHECK_NAME).read_bytes()


def copy_check_lines(repo: Repo, text: str, called: str, has_code: bool) -> list[str]:
    """Return the lines for the copy check: its command, the bytes of its file and the list of known copies."""
    if not has_code:
        return []
    lines = []
    path = _copy_check_path(text)
    if path is None:
        lines.append(f"missing copy-check (command): all: add {COPY_CHECK_NAME} check "
                     f"(setup steps in python3 ~/.claude/tools/{COPY_CHECK_NAME} --help) to the check command; "
                     f"the command calls {called}")
    elif HARNESS_MARKER not in repo.tracked and not _same_bytes_as_harness(repo, path):
        lines.append(f"missing copy-check (configuration): all: {path} differs from the harness file; "
                     f"run cp ~/.claude/tools/{COPY_CHECK_NAME} {path}")
    if not (repo.root / LIST_NAME).exists():
        lines.append(f"missing copy-check (configuration): all: no {LIST_NAME}; run {COPY_CHECK_NAME} init")
    return lines


def load_exceptions(path: Path) -> dict[str, dict[str, str]]:
    """Return the reason of each excepted item by repository; refuse an unknown item and an empty reason."""
    if not path.exists():
        return {}
    data = parse_jsonc(path.name, path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not all(isinstance(items, dict) for items in data.values()):
        raise _fail(path.name, "the file must map each repository, as owner/name, to its items with a reason")
    for repository, items in data.items():
        for item, reason in items.items():
            if item not in (*ITEM_ORDER, COPY_CHECK_ITEM):
                raise _fail(path.name, f"{repository}: unknown item {item}")
            if not isinstance(reason, str) or not reason.strip():
                raise _fail(path.name, f"{repository}: {item} has no reason")
    return data


def repository_name(repo: Path) -> str | None:
    """Return owner/name from the address of the remote origin, or None when there is no origin."""
    done = subprocess.run(["git", "-C", str(repo), "remote", "get-url", "origin"],
                          capture_output=True, text=True, check=False)
    if done.returncode != 0:
        return None
    address = done.stdout.strip().rstrip("/").removesuffix(".git")
    return "/".join(re.split(r"[/:]", address)[-2:])


def without_exceptions(lines: list[str], exceptions: dict[str, str], notes: TextIO) -> list[str]:
    """Return the lines of the items with no exception; write each exception that applies to notes."""
    items = [line.split()[1] for line in lines]
    for item in dict.fromkeys(items):
        if item in exceptions:
            notes.write(f"practices-check: exception for {item}: {exceptions[item]}\n")
    return [line for line, item in zip(lines, items, strict=True) if item not in exceptions]


def missing_lines(repo_path: Path, checks: str, notes: TextIO) -> list[str]:
    """Return one line per missing item that has no exception."""
    exceptions = load_exceptions(EXCEPTIONS_PATH)
    tracked = tracked_files(repo_path)
    languages = {language_of(repo_path / name) for name in tracked if posixpath.basename(name) != COPY_CHECK_NAME}
    repo = Repo(repo_path, tracked, notes)
    text, files = called_texts(repo.root, checks, tracked)
    called = ", ".join(files) if files else "no repository file"
    has_package_json = (repo.root / "package.json").is_file()
    lines = []
    for item_id in ITEM_ORDER:
        language = item_id.split("-", 1)[0]
        if language not in LANGUAGES or language not in languages:
            continue
        if item_id in PACKAGE_JSON_ITEMS and not has_package_json:
            continue
        if item_id in COMMAND_ITEMS:
            pattern, analyzer = COMMAND_ITEMS[item_id]
            if not re.search(pattern, text):
                lines.append(f"missing {item_id} (command): {language}: add {analyzer} to the check command; "
                             f"the command calls {called}")
        else:
            advice = CONFIG_ITEMS[item_id](repo)
            if advice:
                lines.append(f"missing {item_id} (configuration): {language}: {advice}")
    lines += copy_check_lines(repo, text, called, any(language in languages for language in LANGUAGES))
    return without_exceptions(lines, exceptions.get(repository_name(repo_path) or "", {}), notes)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("--checks", required=True)
    args = parser.parse_args(argv)
    try:
        lines = with_progress(lambda: missing_lines(args.repo, args.checks, sys.stderr),
                              PROGRESS_SECONDS, sys.stderr, args.repo)
    except ConfigError as err:
        print(err)
        return 2
    except Exception as err:  # noqa: BLE001 - every failure becomes one exit-2 line
        print(f"practices-check: unexpected error: {type(err).__name__}: {err}; "
              "run it again and report the error if it repeats")
        return 2
    for line in lines:
        print(line)
    return 1 if lines else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
