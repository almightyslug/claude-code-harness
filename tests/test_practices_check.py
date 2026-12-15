"""practices-check.py: languages, configuration items and command text."""
from __future__ import annotations

import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from tests.helpers import GIT_ENV, REPO, TOOLS, git_repo

sys.path.insert(0, str(TOOLS))
import _languages  # noqa: E402

SCRIPT = TOOLS / "practices-check.py"
SPEC = importlib.util.spec_from_file_location("practices_check", SCRIPT)
practices_check = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(practices_check)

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

    def test_language_of_variants(self):
        base = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, base, ignore_errors=True)
        cases = [
            ("a.py", None, "python"), ("a.ts", None, "typescript"), ("a.tsx", None, "typescript"),
            ("a.js", None, "typescript"), ("a.jsx", None, "typescript"), ("a.mjs", None, "typescript"),
            ("a.cjs", None, "typescript"), ("a.rs", None, "rust"), ("a.sh", None, "shell"),
            ("a.bash", None, "shell"), ("bin/t", "#!/usr/bin/env bash\n", "shell"),
            ("bin/t", "#!/bin/sh\n", "shell"), ("bin/t", "#!/usr/bin/env -S bash -e\n", "shell"),
            ("bin/t", "#!/usr/bin/env python3\n", None), ("bin/t", "echo hi\n", None),
            ("bin/absent", None, None), ("bin/fifo", "fifo", None), ("bin/dir", "dir", None),
            ("README.md", "x\n", None), ("a.zsh", None, None),
        ]
        for name, text, expected in cases:
            with self.subTest(name=name, text=text):
                path = base / name
                path.parent.mkdir(parents=True, exist_ok=True)
                if text == "fifo":
                    os.mkfifo(base / "real.fifo") if not (base / "real.fifo").exists() else None
                    path.unlink(missing_ok=True)
                    path.symlink_to(base / "real.fifo")
                elif text == "dir":
                    path.mkdir(exist_ok=True)
                elif text is not None:
                    path.write_text(text)
                result: list[str | None] = []
                thread = threading.Thread(target=lambda p=path: result.append(_languages.language_of(p)), daemon=True)
                thread.start()
                thread.join(2)
                self.assertFalse(thread.is_alive(), "language_of blocked")
                self.assertEqual(result, [expected])

    def test_languages_order(self):
        self.assertEqual(_languages.LANGUAGES, ("python", "typescript", "rust", "shell"))

    def test_no_language_exits_0(self):
        cp = run(self.repo({"README.md": "x\n"}), "make test")
        self.assertEqual((cp.returncode, cp.stdout), (0, ""), cp.stderr)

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

    def test_ruff_rules_variants(self):
        rows = [
            ("all", {"ruff.toml": '[lint]\nselect = ["ALL"]\n'}, None),
            ("extend", {"ruff.toml": '[lint]\nselect = ["E", "W"]\nextend-select = ["B", "S", "ASYNC"]\n'}, None),
            ("top level", {".ruff.toml": 'select = ["E", "W", "B", "S", "ASYNC"]\n'}, None),
            ("prefix is not the rule", {"ruff.toml": '[lint]\nselect = ["E4", "W", "B", "S", "ASYNC"]\n'},
             "missing python-ruff-rules (configuration): python: select the ruff rules E in ruff.toml"),
            ("dot file wins", {".ruff.toml": '[lint]\nselect = ["E"]\n', **FULL_PYTHON},
             "missing python-ruff-rules (configuration): python: select the ruff rules W, B, S, ASYNC in .ruff.toml"),
            ("pyproject without a ruff table", {"pyproject.toml": "[tool.mypy]\nstrict = true\n"},
             "missing python-ruff-rules (configuration): python: select the ruff rules E, W, B, S, ASYNC in ruff.toml or pyproject.toml"),
        ]
        for name, files, expected in rows:
            with self.subTest(name):
                cp = run(self.repo({"a.py": "x = 1\n", **files}), FULL_PYTHON_CHECKS)
                lines = [line for line in cp.stdout.splitlines() if "python-ruff-rules" in line]
                self.assertEqual(lines, [expected] if expected else [], cp.stdout)

    def test_mypy_ini_variants(self):
        for text, expected in (("[mypy]\nstrict = True\n", []), ("[mypy]\nstrict = False\n", ["python-mypy-strict"])):
            with self.subTest(text):
                cp = run(self.repo({"a.py": "x\n", "mypy.ini": text, "ruff.toml": '[lint]\nselect = ["ALL"]\n'}),
                         FULL_PYTHON_CHECKS)
                self.assertEqual(self.missing_ids(cp), expected, cp.stdout)

    def test_tsconfig_variants(self):
        both = '{"compilerOptions": {"strict": true, "noUncheckedIndexedAccess": true}}'
        item = "typescript-tsconfig-strict"

        def run_ts(files, checks="tsc && eslint --check && prettier --check ."):
            cp = run(self.repo({"a.ts": "x\n", **files}), checks)
            return cp, [line for line in cp.stdout.splitlines() if item in line]

        cp, lines = run_ts({"tsconfig.json": '// c\n{\n  /* b */ "compilerOptions": {\n "strict": true, // x\n'
                                             ' "noUncheckedIndexedAccess": true,\n },\n}\n'})
        self.assertEqual(lines, [], cp.stdout)
        cp, lines = run_ts({"tsconfig.json": '{"extends": "./base.json"}', "base.json": both})
        self.assertEqual(lines, [], cp.stdout)
        cp, lines = run_ts({"tsconfig.json": '{"extends": "./tsconfig", "compilerOptions": '
                                             '{"strict": true, "noUncheckedIndexedAccess": true}}'})
        self.assertEqual(lines, [], cp.stdout)
        self.assertNotIn("unexpected error", cp.stdout)
        cp, lines = run_ts({"tsconfig.json": '{"extends": "./missing.json"}'})
        self.assertEqual(lines, [
            f"missing {item} (configuration): typescript: set strict, noUncheckedIndexedAccess to true in "
            "compilerOptions of tsconfig.json (extends ./missing.json: the file does not exist)"], cp.stdout)
        cp, lines = run_ts({})
        self.assertEqual(lines[0].endswith("(the file does not exist)"), True, cp.stdout)
        cp, lines = run_ts({"tsconfig.json": '{"extends": "@tsconfig/strictest"}'})
        self.assertEqual(lines, [], cp.stdout)
        self.assertIn("practices-check: tsconfig.json extends @tsconfig/strictest; run npm install to check it",
                      cp.stderr)
        cp, lines = run_ts({"tsconfig.json": '{"extends": "@tsconfig/strictest"}',
                            "node_modules/@tsconfig/strictest/tsconfig.json": both})
        self.assertEqual(lines, [], cp.stdout)
        cp, lines = run_ts({"tsconfig.json": '{"extends": "@tsconfig/strictest", "compilerOptions": {"strict": false}}'})
        self.assertEqual(len(lines), 1, cp.stdout)
        self.assertIn("set strict to true", lines[0])
        cp = run(self.repo({"a.js": "x\n", "tsconfig.json": both}), "tsc")
        line = [line for line in cp.stdout.splitlines() if item in line][0]
        self.assertIn("set allowJs, checkJs to true", line)

    def test_unterminated_json_text_is_read_in_linear_time(self):
        for name, text in (("block comment", "/* " * 60000), ("string", '"\\' * 60000)):
            with self.subTest(name):
                started = time.monotonic()
                with self.assertRaises(practices_check.ConfigError):
                    practices_check.parse_jsonc("tsconfig.json", text)
                self.assertLess(time.monotonic() - started, 2.0)

    def test_eslint_strict_variants(self):
        rows = [("tseslint.configs.strictTypeChecked", []), ("tseslint.configs.recommended", ["typescript-eslint-strict"])]
        for text, expected in rows:
            with self.subTest(text):
                cp = run(self.repo({"a.ts": "x\n", "eslint.config.mjs": f"export default [{text}];\n"}), "eslint")
                found = [i for i in self.missing_ids(cp) if i == "typescript-eslint-strict"]
                self.assertEqual(found, expected, cp.stdout)

    def test_audit_items_need_package_json(self):
        cp = run(self.repo({"a.ts": "x\n"}), "tsc")
        self.assertFalse([i for i in self.missing_ids(cp) if "audit-ci" in i], cp.stdout)
        cp = run(self.repo({"a.ts": "x\n", "package.json": "{}\n"}), "tsc")
        self.assertEqual([i for i in self.missing_ids(cp) if "audit-ci" in i],
                         ["typescript-audit-ci", "typescript-audit-ci-config"], cp.stdout)
        cp = run(self.repo({"a.ts": "x\n", "package.json": "{}\n", "audit-ci.jsonc": "// c\n{\"high\": true,}\n"}),
                 "tsc && audit-ci")
        self.assertFalse([i for i in self.missing_ids(cp) if "audit-ci" in i], cp.stdout)

    def test_rust_variants(self):
        checks = "cargo fmt --check && cargo clippy -- -D warnings && cargo deny check"
        base = {"a.rs": "fn main() {}\n", "deny.toml": "[advisories]\n"}
        cargo = '[lints.rust]\nunsafe_code = "forbid"\n\n[lints.clippy]\nunwrap_used = "deny"\n'
        cp = run(self.repo({**base, "Cargo.toml": cargo}), checks)
        self.assertEqual((cp.returncode, cp.stdout), (0, ""), cp.stderr)
        table = '[workspace.lints.rust]\nunsafe_code = "deny"\n\n[workspace.lints.clippy]\nunwrap_used = { level = "deny", priority = 1 }\n'
        cp = run(self.repo({**base, "Cargo.toml": table}), checks)
        self.assertEqual((cp.returncode, cp.stdout), (0, ""), cp.stderr)
        cp = run(self.repo({**base, "Cargo.toml": cargo.replace('"forbid"', '"warn"')}), checks)
        self.assertEqual(cp.stdout.splitlines(), [
            'missing rust-unsafe-code (configuration): rust: set unsafe_code = "forbid" in [lints.rust] or '
            '[workspace.lints.rust] of Cargo.toml'])
        cp = run(self.repo({"a.rs": "x\n", "Cargo.toml": cargo}), "cargo test")
        self.assertEqual(self.missing_ids(cp), ["rust-fmt", "rust-clippy", "rust-cargo-deny", "rust-deny-config"])

    def test_shell_missing_shellcheck(self):
        cp = run(self.repo({"a.sh": "echo\n"}), "bats tests")
        self.assertEqual(cp.stdout.splitlines(), [command_line("shell-shellcheck", "shell", "shellcheck")])
        self.assertEqual(cp.returncode, 1)

    def test_shebang_script_counts_as_shell(self):
        cp = run(self.repo({"bin/t": "#!/usr/bin/env bash\necho\n"}), "make")
        self.assertEqual(self.missing_ids(cp), ["shell-shellcheck"], cp.stdout)

    def test_bad_config_exit_2(self):
        rows = [
            ({"a.py": "x\n", "pyproject.toml": ""}, "practices-check: pyproject.toml: the file is empty"),
            ({"a.py": "x\n", "pyproject.toml": b"#" * 1000001}, "practices-check: pyproject.toml: the file is larger than 1 MB"),
            ({"a.py": "x\n", "pyproject.toml": "[tool.mypy\n"}, "practices-check: pyproject.toml: not valid TOML at line 1"),
            ({"a.ts": "x\n", "tsconfig.json": '{ "a": }'}, "practices-check: tsconfig.json: not valid JSON at line 1"),
            ({"a.py": "x\n", "mypy.ini": "[mypy\nstrict = true\n"}, "practices-check: mypy.ini: not valid INI at line 1"),
        ]
        for files, expected in rows:
            with self.subTest(expected):
                cp = run(self.repo(files), FULL_PYTHON_CHECKS)
                self.assertEqual((cp.returncode, cp.stdout.splitlines(), cp.stderr), (2, [expected], ""))

    def test_unsafe_paths_exit_2(self):
        repo = self.repo({"a.py": "x\n"})
        os.mkfifo(repo / "pipe")
        fifo = repo / "pipe"
        (repo / "pyproject.toml").symlink_to(fifo)
        cp = run(repo, FULL_PYTHON_CHECKS)
        self.assertEqual((cp.returncode, cp.stdout.splitlines()),
                         (2, ["practices-check: pyproject.toml: the file is not a regular file"]), cp.stderr)
        repo = self.repo({"a.ts": "x\n", "tsconfig.json": '{"extends": "../outside"}'})
        cp = run(repo, "tsc")
        self.assertEqual((cp.returncode, cp.stdout.splitlines()),
                         (2, ["practices-check: ../outside: the file is outside the repository"]), cp.stderr)

    def test_config_of_absent_language_not_read(self):
        cp = run(self.repo({"a.py": "x\n", **FULL_PYTHON, "Cargo.toml": "[lints"}), FULL_PYTHON_CHECKS)
        self.assertEqual((cp.returncode, cp.stdout), (0, ""), cp.stderr)

    def test_deleted_tracked_file(self):
        repo = self.repo({"bin/t": "#!/usr/bin/env bash\n"})
        (repo / "bin/t").unlink()
        cp = run(repo, "make")
        self.assertIn(cp.returncode, (0, 1))
        self.assertNotIn("Traceback", cp.stderr)
        self.assertNotIn("unexpected error", cp.stdout)

    def test_not_a_git_repository(self):
        plain = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, plain, ignore_errors=True)
        cp = run(plain, "make")
        self.assertEqual(cp.returncode, 2)
        self.assertTrue(cp.stdout.startswith("practices-check: git ls-files failed in "), cp.stdout)

    def test_repository_profile_has_the_entries(self):
        spec = importlib.util.spec_from_file_location("profile_check", TOOLS / "profile_check.py")
        profile_check = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(profile_check)
        profile, errors = profile_check.load_profile(REPO / "project-profile.yaml")
        self.assertEqual(errors, [])
        schema = json.loads((REPO / "project-profile.schema.json").read_text())
        self.assertEqual(profile_check.check_profile(profile, schema), [])
        self.assertIn("practices-check", profile["components"])
        self.assertIn("run-practices-check", profile["flows"])

    def test_progress_line(self):
        repo = Path("/some/repo")
        slow = io.StringIO()
        practices_check.with_progress(lambda: time.sleep(0.3), 0.05, slow, repo)
        self.assertEqual(slow.getvalue(), f"practices-check: still checking {repo}\n")
        fast = io.StringIO()
        practices_check.with_progress(lambda: None, 5.0, fast, repo)
        self.assertEqual(fast.getvalue(), "")

    def ruff_format_line(self, cp: subprocess.CompletedProcess) -> str:
        return next(line for line in cp.stdout.splitlines() if line.startswith("missing python-ruff-format "))

    def test_command_resolution_variants(self):
        lint = '{"scripts": {"lint": "mypy ."}}'
        script = {"scripts/check.sh": "mypy .\n"}
        rows = [
            (script, "./scripts/check.sh", "scripts/check.sh"),
            ({"package.json": lint}, "npm run lint", "package.json"),
            ({"package.json": '{"scripts": {"test": "mypy ."}}'}, "npm test", "package.json"),
            ({"package.json": lint}, "pnpm lint", "package.json"),
            ({"package.json": lint}, "pnpm run lint", "package.json"),
            ({"package.json": lint}, "yarn lint", "package.json"),
            ({"package.json": lint}, "yarn run lint", "package.json"),
            ({"Makefile": "check: types\ntypes:\n\tmypy .\n"}, "make check", "Makefile"),
            ({"Makefile": ".PHONY: all\nall:\n\tmypy .\n"}, "make", "Makefile"),
            ({"Makefile": "t:\n\tmypy .\n"}, "make -j4 t", "Makefile"),
            ({"justfile": "check: types\ntypes:\n    mypy .\n"}, "just check", "justfile"),
            ({"justfile": "check:\n    mypy .\n"}, "just", "justfile"),
            ({"Justfile": "check:\n    mypy .\n"}, "just check", "Justfile"),
            ({"package.json": lint, "Makefile": "t:\n\truff check .\n"},
             "CI=1 npm run lint && make t", "package.json, Makefile"),
            (script, "pytest -q\n./scripts/check.sh", "scripts/check.sh"),
            (script, "pytest || ./scripts/check.sh | cat", "scripts/check.sh"),
            (script, "pytest; ./scripts/check.sh", "scripts/check.sh"),
            (script, "./scripts/check.sh && ./scripts/check.sh", "scripts/check.sh"),
        ]
        for files, checks, called in rows:
            with self.subTest(checks=checks):
                cp = run(self.repo({"a.py": "x = 1\n", **files}), checks)
                self.assertNotIn("python-mypy", self.missing_ids(cp), cp.stdout)
                self.assertTrue(self.ruff_format_line(cp).endswith(f"the command calls {called}"), cp.stdout)

    def test_runner_command_without_script_calls_no_file(self):
        package = {"package.json": '{"scripts": {"lint": "mypy ."}}'}
        for checks in ("npm ci && pytest", "npm install && pytest", "npm audit --audit-level=high && pytest",
                       "yarn && pytest", "pnpm install && pytest", "yarn install && pytest",
                       "npm run build && pytest"):
            with self.subTest(checks=checks):
                cp = run(self.repo({"a.py": "x = 1\n", **package}), checks)
                self.assertIn("python-mypy", self.missing_ids(cp), cp.stdout)
                self.assertTrue(self.ruff_format_line(cp).endswith("the command calls no repository file"), cp.stdout)

    def test_one_level_only(self):
        files = {"a.py": "x = 1\n", "Makefile": "t:\n\tnpm run lint\n",
                 "package.json": '{"scripts": {"lint": "mypy ."}}'}
        cp = run(self.repo(files), "make t")
        self.assertIn("python-mypy", self.missing_ids(cp), cp.stdout)
        self.assertTrue(self.ruff_format_line(cp).endswith("the command calls Makefile"), cp.stdout)

    def test_script_after_first_word_not_called(self):
        files = {"a.py": "x = 1\n", "scripts/lint.sh": "mypy .\n", "scripts/check.sh": "ruff check .\n"}
        cp = run(self.repo(files), "bash scripts/lint.sh && ./scripts/check.sh")
        self.assertIn("python-mypy", self.missing_ids(cp), cp.stdout)
        self.assertTrue(self.ruff_format_line(cp).endswith("the command calls scripts/check.sh"), cp.stdout)

    def test_bad_called_file_exit_2(self):
        cp = run(self.repo({"a.py": "x = 1\n", "package.json": "{"}), "npm run lint")
        self.assertEqual((cp.returncode, cp.stdout.splitlines()),
                         (2, ["practices-check: package.json: not valid JSON at line 1"]), cp.stderr)

    def copy_lines(self, files: dict[str, str | bytes], checks: str) -> list[str]:
        cp = run(self.repo({"a.py": "x = 1\n", **FULL_PYTHON, **files}, copy_check=False), checks, copy_check=False)
        return [line for line in cp.stdout.splitlines() if line.startswith("missing copy-check")]

    def test_copy_check_command_missing(self):
        self.assertEqual(self.copy_lines({}, FULL_PYTHON_CHECKS), [COMMAND_MISSING, LIST_MISSING])

    def test_copy_check_command_variants(self):
        harness = {"scripts/copy_check.py": HARNESS_COPY, "known-copies.json": EMPTY_LIST}
        absolute = str(TOOLS / "copy_check.py")

        def differs(path: str) -> str:
            return (f"missing copy-check (configuration): all: {path} differs from the harness file; "
                    f"run cp ~/.claude/tools/copy_check.py {path}")

        cases: list[tuple[str, dict[str, str | bytes], list[str]]] = [
            ("python3 scripts/copy_check.py check", {}, []),
            ("./scripts/copy_check.py check", {}, []),
            (".venv/bin/python3 scripts/copy_check.py --repo . check", {}, []),
            ("python3 scripts/copy_check.py check --repo .", {}, []),
            ("scripts/check.sh", {"scripts/check.sh": "python3 scripts/copy_check.py check\n"}, []),
            ("python3 scripts/copy_check.py init", {}, [COMMAND_MISSING]),
            ("python3 scripts/other.py check", {}, [COMMAND_MISSING]),
            ("python3 ~/.claude/tools/copy_check.py check", {}, [differs("~/.claude/tools/copy_check.py")]),
            ("python3 ../copy_check.py check", {}, [differs("../copy_check.py")]),
            (f"python3 {absolute} check", {}, [differs(absolute)]),
        ]
        for variant, extra, expected in cases:
            with self.subTest(variant=variant):
                lines = self.copy_lines({**harness, **extra}, f"{FULL_PYTHON_CHECKS} && {variant}")
                self.assertEqual(lines, expected)

    def test_copy_check_copy_differs(self):
        line = ("missing copy-check (configuration): all: tools/copy_check.py differs from the harness file; "
                "run cp ~/.claude/tools/copy_check.py tools/copy_check.py")
        checks = f"{FULL_PYTHON_CHECKS} && python3 tools/copy_check.py check"
        files = {"known-copies.json": EMPTY_LIST}
        self.assertEqual(self.copy_lines({**files, "tools/copy_check.py": "x = 1\n"}, checks), [line])
        repo = self.repo({"a.py": "x = 1\n", **FULL_PYTHON, **files, "tools/copy_check.py": "x = 1\n"}, copy_check=False)
        (repo / "tools" / "copy_check.py").unlink()
        cp = run(repo, checks, copy_check=False)
        self.assertEqual([x for x in cp.stdout.splitlines() if x.startswith("missing copy-check")], [line])

    def test_copy_check_in_the_harness(self):
        files = {"claude/tools/practices-check.py": "x = 1\n", "claude/tools/copy_check.py": "x = 1\n",
                 "known-copies.json": EMPTY_LIST, **FULL_PYTHON}
        cp = run(self.repo(files, copy_check=False), f"{FULL_PYTHON_CHECKS} && python3 claude/tools/copy_check.py check",
                 copy_check=False)
        self.assertEqual((cp.returncode, cp.stdout), (0, ""), cp.stderr)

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

    def test_exception_removes_the_item_and_prints_its_reason(self):
        text = json.dumps({"example-org/app": {"copy-check": "CI runs it"}})
        for origin in ("https://github.com/example-org/app.git", "https://github.com/example-org/app",
                       "git@github.com:example-org/app.git", "ssh://git@github.com/example-org/app.git/"):
            with self.subTest(origin=origin):
                cp = self.run_with_exceptions(text, origin)
                self.assertEqual((cp.returncode, cp.stdout), (0, ""), cp.stderr)
                self.assertEqual(cp.stderr, "practices-check: exception for copy-check: CI runs it\n")

    def test_exception_of_another_repository_or_item_changes_nothing(self):
        rows = [
            ({"example-org/other": {"copy-check": "CI runs it"}}, "https://github.com/example-org/app.git"),
            ({"example-org/app": {"copy-check": "CI runs it"}}, "https://github.com/fork-org/app.git"),
            ({"example-org/app": {"copy-check": "CI runs it"}}, None),
            ({"example-org/app": {"python-mypy": "another type checker"}}, "https://github.com/example-org/app.git"),
        ]
        for data, origin in rows:
            with self.subTest(data=data, origin=origin):
                cp = self.run_with_exceptions(json.dumps(data), origin)
                self.assertEqual((cp.returncode, cp.stdout.splitlines()), (1, [COMMAND_MISSING, LIST_MISSING]))
                self.assertEqual(cp.stderr, "")

    def test_exception_keeps_the_other_missing_items(self):
        text = json.dumps({"example-org/app": {"copy-check": "CI runs it"}})
        cp = self.run_with_exceptions(text, files={"a.sh": "echo\n"})
        self.assertEqual((cp.returncode, cp.stdout.splitlines()),
                         (1, [command_line("shell-shellcheck", "shell", "shellcheck")]), cp.stderr)

    def test_bad_exceptions_file_exit_2(self):
        name = "practices-check: practices-exceptions.json: "
        shape = name + "the file must map each repository, as owner/name, to its items with a reason"
        rows = [
            ("{", name + "not valid JSON at line 1"),
            ("[]", shape),
            ('{"example-org/app": ["copy-check"]}', shape),
            ('{"example-org/app": {"copy-chek": "CI runs it"}}', name + "example-org/app: unknown item copy-chek"),
            ('{"example-org/app": {"copy-check": " "}}', name + "example-org/app: copy-check has no reason"),
            ('{"example-org/app": {"copy-check": true}}', name + "example-org/app: copy-check has no reason"),
            ('{"example-org/other": {"copy-check": ""}}', name + "example-org/other: copy-check has no reason"),
        ]
        for text, expected in rows:
            with self.subTest(text):
                cp = self.run_with_exceptions(text)
                self.assertEqual((cp.returncode, cp.stdout.splitlines(), cp.stderr), (2, [expected], ""))

    def test_exceptions_example_is_valid(self):
        cp = self.run_with_exceptions((REPO / "personal/claude/practices-exceptions.json.example").read_text())
        self.assertEqual(cp.returncode, 1, cp.stdout)


if __name__ == "__main__":
    unittest.main()
