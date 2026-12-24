"""practices-check.py: languages, configuration items and command text."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.helpers import GIT_ENV, TOOLS, git_repo

SCRIPT = TOOLS / "practices-check.py"

FULL_PYTHON = {
    "pyproject.toml": '[tool.ruff.lint]\nselect = ["E", "W", "B", "S", "ASYNC"]\n\n[tool.mypy]\nstrict = true\n',
}
FULL_PYTHON_CHECKS = "ruff format --check . && ruff check . && mypy ."
NO_FILE = "the command calls no repository file"
HARNESS_COPY = (TOOLS / "copy_check.py").read_bytes()
EMPTY_LIST = '{"version": 1, "entries": []}\n'
COPY_LINE = "python3 copy_check.py check"
COMMAND_MISSING = (
    "missing copy-check (command): all: add copy_check.py check "
    "(setup steps in python3 ~/.claude/tools/copy_check.py --help) to the check command; " + NO_FILE
)
LIST_MISSING = "missing copy-check (configuration): all: no known-copies.json; run copy_check.py init"


def repo_with(files: dict[str, str | bytes], copy_check: bool = True) -> Path:
    """Create a temporary git repository whose index holds the files."""
    repo = git_repo(Path(tempfile.mkdtemp()).resolve())
    if copy_check:
        files = {"copy_check.py": HARNESS_COPY, "known-copies.json": EMPTY_LIST, **files}
    for name, content in files.items():
        target = repo / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            target.write_bytes(content)
        else:
            target.write_text(content)
    if files:
        subprocess.run(["git", "add", "-f", "."], cwd=repo, env={**os.environ, **GIT_ENV}, check=True)
    return repo


def run(repo: Path, checks: str, copy_check: bool = True) -> subprocess.CompletedProcess:
    if copy_check:
        checks = f"{checks}\n{COPY_LINE}"
    return subprocess.run(
        [sys.executable, str(SCRIPT), str(repo), "--checks", checks],
        capture_output=True, text=True, env={**os.environ, **GIT_ENV}, timeout=60,
    )


def command_line(item: str, language: str, analyzer: str, files: str = NO_FILE) -> str:
    return f"missing {item} (command): {language}: add {analyzer} to the check command; {files}"


class PracticesCheckTest(unittest.TestCase):
    def repo(self, files: dict[str, str | bytes], copy_check: bool = True) -> Path:
        repo = repo_with(files, copy_check)
        self.addCleanup(shutil.rmtree, repo, ignore_errors=True)
        return repo

    def missing_ids(self, cp: subprocess.CompletedProcess) -> list[str]:
        return [line.split()[1] for line in cp.stdout.splitlines()]

    def test_python_missing_all(self):
        cp = run(self.repo({"a.py": "x = 1\n"}), "pytest")
        self.assertEqual(cp.returncode, 1, cp.stderr)
        self.assertEqual(cp.stdout.splitlines(), [
            command_line("python-ruff-format", "python", "ruff format --check"),
            command_line("python-ruff-check", "python", "ruff check"),
            "missing python-ruff-rules (configuration): python: select the ruff rules E, W, B, S, ASYNC in ruff.toml or pyproject.toml",
            command_line("python-mypy", "python", "mypy"),
            "missing python-mypy-strict (configuration): python: set strict = true for mypy in pyproject.toml or mypy.ini",
        ])
        self.assertEqual(cp.stderr, "")

    def test_python_complete(self):
        cp = run(self.repo({"a.py": "x = 1\n", **FULL_PYTHON}), FULL_PYTHON_CHECKS)
        self.assertEqual((cp.returncode, cp.stdout), (0, ""), cp.stderr)

    def test_tsconfig_variants(self):
        both = '"compilerOptions": {"strict": true, "noUncheckedIndexedAccess": true}'
        rows = [
            ("comments and trailing commas", {"tsconfig.json": '// c\n{\n  /* b */ "compilerOptions": {\n "strict": true, // x\n'
                                                               ' "noUncheckedIndexedAccess": true,\n },\n}\n'}, []),
            ("extends a base", {"tsconfig.json": '{"extends": "./base.json"}', "base.json": "{%s}" % both}, []),
            ("extends itself", {"tsconfig.json": '{"extends": "./tsconfig", %s}' % both}, []),
            ("strict false", {"tsconfig.json": '{"compilerOptions": {"strict": false, "noUncheckedIndexedAccess": true}}'},
             ["missing typescript-tsconfig-strict (configuration): typescript: set strict to true in compilerOptions of "
              "tsconfig.json"]),
        ]
        for name, files, expected in rows:
            with self.subTest(name):
                cp = run(self.repo({"a.ts": "x\n", **files}), "tsc && eslint . && prettier --check .")
                self.assertEqual([line for line in cp.stdout.splitlines() if "tsconfig" in line], expected, cp.stdout)

    def test_rust_variants(self):
        cargo = '[lints.rust]\nunsafe_code = "forbid"\n\n[lints.clippy]\nunwrap_used = "deny"\n'
        files = {"a.rs": "fn main() {}\n", "Cargo.toml": cargo}
        cp = run(self.repo({**files, "deny.toml": "[advisories]\n"}),
                 "cargo fmt --check && cargo clippy -- -D warnings && cargo deny check")
        self.assertEqual((cp.returncode, cp.stdout), (0, ""), cp.stderr)
        cp = run(self.repo(files), "cargo test")
        self.assertEqual(self.missing_ids(cp), ["rust-fmt", "rust-clippy", "rust-cargo-deny", "rust-deny-config"])

    def test_shebang_script_counts_as_shell(self):
        cp = run(self.repo({"bin/t": "#!/usr/bin/env bash\necho\n"}), "make")
        self.assertEqual(self.missing_ids(cp), ["shell-shellcheck"], cp.stdout)

    def test_bad_config_exit_2(self):
        cp = run(self.repo({"a.py": "x\n", "pyproject.toml": "[tool.mypy\n"}), FULL_PYTHON_CHECKS)
        self.assertEqual((cp.returncode, cp.stdout, cp.stderr),
                         (2, "practices-check: pyproject.toml: not valid TOML at line 1\n", ""))

    def ruff_format_line(self, cp: subprocess.CompletedProcess) -> str:
        return next(line for line in cp.stdout.splitlines() if line.startswith("missing python-ruff-format "))

    def test_command_resolution_variants(self):
        lint = '{"scripts": {"lint": "mypy ."}}'
        rows = [
            ({"scripts/check.sh": "mypy .\n"}, "./scripts/check.sh", "scripts/check.sh"),
            ({"package.json": lint}, "npm run lint", "package.json"),
            ({"Makefile": "check: types\ntypes:\n\tmypy .\n"}, "make check", "Makefile"),
            ({"justfile": "check: types\ntypes:\n    mypy .\n"}, "just check", "justfile"),
            ({"package.json": lint, "Makefile": "t:\n\truff check .\n"},
             "CI=1 npm run lint && make t", "package.json, Makefile"),
        ]
        for files, checks, called in rows:
            with self.subTest(checks=checks):
                cp = run(self.repo({"a.py": "x = 1\n", **files}), checks)
                self.assertNotIn("python-mypy", self.missing_ids(cp), cp.stdout)
                self.assertTrue(self.ruff_format_line(cp).endswith(f"the command calls {called}"), cp.stdout)

    def test_copy_check_command_variants(self):
        def differs(path: str) -> str:
            return (f"missing copy-check (configuration): all: {path} differs from the harness file; "
                    f"run cp ~/.claude/tools/copy_check.py {path}")

        cases: list[tuple[str, dict[str, str | bytes], list[str]]] = [
            ("python3 scripts/copy_check.py check", {}, []),
            ("scripts/check.sh", {"scripts/check.sh": "python3 scripts/copy_check.py check\n"}, []),
            ("python3 scripts/copy_check.py init", {}, [COMMAND_MISSING]),
            ("python3 ~/.claude/tools/copy_check.py check", {}, [differs("~/.claude/tools/copy_check.py")]),
            ("python3 tools/copy_check.py check", {"tools/copy_check.py": "x = 1\n"}, [differs("tools/copy_check.py")]),
            ("python3 claude/tools/copy_check.py check",
             {"claude/tools/copy_check.py": "x = 1\n", "claude/tools/practices-check.py": "x = 1\n"}, []),
        ]
        project = {"a.py": "x = 1\n", **FULL_PYTHON, "scripts/copy_check.py": HARNESS_COPY, "known-copies.json": EMPTY_LIST}
        for variant, extra, expected in cases:
            with self.subTest(variant=variant):
                cp = run(self.repo({**project, **extra}, copy_check=False), f"{FULL_PYTHON_CHECKS} && {variant}",
                         copy_check=False)
                self.assertEqual([line for line in cp.stdout.splitlines() if line.startswith("missing copy-check")],
                                 expected, cp.stderr)

    def test_copy_check_file_is_not_project_code(self):
        only = {"copy_check.py": HARNESS_COPY, "README.md": "x\n"}
        cp = run(self.repo(only, copy_check=False), "make test", copy_check=False)
        self.assertEqual((cp.returncode, cp.stdout), (0, ""), cp.stderr)
        cp = run(self.repo({**only, "main.rs": "fn main() {}\n"}, copy_check=False), "make test", copy_check=False)
        self.assertEqual([line for line in cp.stdout.splitlines() if line.startswith("missing python-")], [])
        self.assertIn(COMMAND_MISSING, cp.stdout.splitlines())

    def run_with_exceptions(self, text: str, origin: str | None = "https://github.com/example-org/app.git",
                            files: dict[str, str | bytes] | None = None) -> subprocess.CompletedProcess:
        """Run an installed copy of the tool whose folder holds the exceptions file."""
        home = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, home, ignore_errors=True)
        (home / "tools").mkdir()
        for name in ("practices-check.py", "_languages.py", "copy_check.py"):
            shutil.copy(TOOLS / name, home / "tools" / name)
        (home / "practices-exceptions.json").write_text(text)
        repo = self.repo({"a.py": "x = 1\n", **FULL_PYTHON, **(files or {})}, copy_check=False)
        if origin:
            subprocess.run(["git", "remote", "add", "origin", origin], cwd=repo, env={**os.environ, **GIT_ENV}, check=True)
        return subprocess.run(
            [sys.executable, str(home / "tools" / "practices-check.py"), str(repo), "--checks", FULL_PYTHON_CHECKS],
            capture_output=True, text=True, env={**os.environ, **GIT_ENV}, timeout=60,
        )

    def test_exception_removes_only_its_item_and_prints_its_reason(self):
        text = json.dumps({"example-org/app": {"copy-check": "CI runs it"}})
        for origin in ("https://github.com/example-org/app.git", "git@github.com:example-org/app.git"):
            with self.subTest(origin=origin):
                cp = self.run_with_exceptions(text, origin, files={"a.sh": "echo\n"})
                self.assertEqual((cp.returncode, cp.stdout.splitlines()),
                                 (1, [command_line("shell-shellcheck", "shell", "shellcheck")]), cp.stderr)
                self.assertEqual(cp.stderr, "practices-check: exception for copy-check: CI runs it\n")

    def test_exception_of_another_repository_or_item_changes_nothing(self):
        rows = [
            ({"example-org/app": {"copy-check": "CI runs it"}}, "https://github.com/fork-org/app.git"),
            ({"example-org/app": {"copy-check": "CI runs it"}}, None),
            ({"example-org/app": {"python-mypy": "another type checker"}}, "https://github.com/example-org/app.git"),
        ]
        for data, origin in rows:
            with self.subTest(data=data, origin=origin):
                cp = self.run_with_exceptions(json.dumps(data), origin)
                self.assertEqual((cp.returncode, cp.stdout.splitlines()), (1, [COMMAND_MISSING, LIST_MISSING]))
                self.assertEqual(cp.stderr, "")

    def test_bad_exceptions_file_exit_2(self):
        name = "practices-check: practices-exceptions.json: "
        rows = [
            ('{"example-org/app": {"copy-chek": "CI runs it"}}', name + "example-org/app: unknown item copy-chek"),
            ('{"example-org/app": {"copy-check": " "}}', name + "example-org/app: copy-check has no reason"),
        ]
        for text, expected in rows:
            with self.subTest(text):
                cp = self.run_with_exceptions(text)
                self.assertEqual((cp.returncode, cp.stdout.splitlines(), cp.stderr), (2, [expected], ""))


if __name__ == "__main__":
    unittest.main()
