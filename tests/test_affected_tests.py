"""affected-tests.py lists the test files that an uncommitted change can affect."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.helpers import GIT_ENV, TOOLS, git_repo, write

TOOL = TOOLS / "affected-tests.py"
ENV = {**os.environ, **GIT_ENV}
NONE = ["tests: none"]


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, env=ENV, check=True, capture_output=True)


def some(*paths: str) -> list[str]:
    return [f"tests: {len(paths)}", *paths]


class AffectedTestsTest(unittest.TestCase):
    def repo(self, base: dict[str, str], change: dict[str, str] | None = None, delete: tuple[str, ...] = ()) -> Path:
        folder = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        repo = git_repo(folder)
        for path, text in base.items():
            write(repo, path, text)
        if base:
            git(repo, "add", "--", *base)
            git(repo, "commit", "-q", "-m", "base")
        for path, text in (change or {}).items():
            write(repo, path, text)
        for path in delete:
            (repo / path).unlink()
        return repo

    def run_tool(self, repo: Path) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(TOOL), "--repo", str(repo)],
                              capture_output=True, text=True, env=ENV, timeout=60)

    def test_selection(self):
        loader = 'TOOL = TOOLS / "a.py"\n'
        rows = [
            ("todo that no file reads", {"TODO.md": "x\n", "tests/test_a.py": loader, "tools/a.py": "x = 1\n"},
             {"TODO.md": "y\n"}, (), NONE),
            ("a changed test runs itself", {"tests/test_a.py": "x\n"}, {"tests/test_a.py": "y\n"}, (),
             some("tests/test_a.py")),
            ("a test loads the tool by file name",
             {"tools/a.py": "x = 1\n", "tests/test_a.py": loader, "tests/test_b.py": 'TOOLS / "b.py"\n'},
             {"tools/a.py": "x = 2\n"}, (), some("tests/test_a.py")),
            ("an import chains to the tests of the importer",
             {"tools/_lib.py": "x = 1\n", "tools/a.py": "from _lib import x\n", "tests/test_a.py": loader,
              "tests/test_b.py": 'TOOLS / "b.py"\n'},
             {"tools/_lib.py": "x = 2\n"}, (), some("tests/test_a.py")),
            ("a message in code does not chain",
             {"tools/a.py": "x = 1\n", "tools/b.py": 'print("run a.py again")\n', "tests/test_b.py": 'TOOLS / "b.py"\n'},
             {"tools/a.py": "x = 2\n"}, (), NONE),
            ("a node import chains",
             {"tools/x.mjs": "export const x = 1;\n", "tools/y.mjs": 'import { x } from "./x.mjs";\n',
              "tools/y.test.mjs": 'import { y } from "./y.mjs";\n'},
             {"tools/x.mjs": "export const x = 2;\n"}, (), some("tools/y.test.mjs")),
            ("a shell source chains",
             {"lib/common.sh": "x=1\n", "bin/run.sh": '. "$(dirname "$0")/../lib/common.sh"\n',
              "tests/run.bats": "run bin/run.sh\n"},
             {"lib/common.sh": "x=2\n"}, (), some("tests/run.bats")),
            ("prose does not chain",
             {"tools/a.py": "x = 1\n", "README.md": "Run a.py.\n", "tests/test_docs.py": 'ROOT / "README.md"\n'},
             {"tools/a.py": "x = 2\n"}, (), NONE),
            ("a changed text file that a test reads",
             {"README.md": "x\n", "tests/test_docs.py": 'ROOT / "README.md"\n'}, {"README.md": "y\n"}, (),
             some("tests/test_docs.py")),
            ("a module name in prose does not count",
             {"tools/stage.py": "x = 1\n", "tests/test_other.py": "# the stage starts\n"},
             {"tools/stage.py": "x = 2\n"}, (), NONE),
            ("a shared test helper",
             {"tests/helpers.py": "x = 1\n", "tests/test_x.py": "from tests.helpers import x\n",
              "tests/test_y.py": "y = 1\n"},
             {"tests/helpers.py": "x = 2\n"}, (), some("tests/test_x.py")),
            ("a fixture is not a test",
             {"tests/fixtures/data.json": "{}\n", "tests/test_a.py": 'FIXTURES / "data.json"\n'},
             {"tests/fixtures/data.json": "[]\n"}, (), some("tests/test_a.py")),
            ("a node test imports the module",
             {"tools/x.mjs": "export const x = 1;\n", "tools/x.test.mjs": 'import { x } from "./x.mjs";\n'},
             {"tools/x.mjs": "export const x = 2;\n"}, (), some("tools/x.test.mjs")),
            ("a deleted tool", {"tools/a.py": "x = 1\n", "tests/test_a.py": loader}, None, ("tools/a.py",),
             some("tests/test_a.py")),
            ("an untracked tool and its untracked test", {"README.md": "x\n"},
             {"tools/a.py": "x = 1\n", "tests/test_a.py": loader}, (), some("tests/test_a.py")),
            ("a name inside a longer name does not count",
             {"tools/a.py": "x = 1\n", "tests/test_aa.py": 'TOOLS / "aa.py"\n'}, {"tools/a.py": "x = 2\n"}, (),
             NONE),
            ("a lock file runs all tests", {"package-lock.json": "{}\n"}, {"package-lock.json": "[]\n"}, (),
             ["tests: full, package-lock.json changes the environment"]),
            ("a dependency manifest runs all tests", {"pyproject.toml": "x\n", "tools/a.py": "x = 1\n"},
             {"pyproject.toml": "y\n", "tools/a.py": "x = 2\n"}, (),
             ["tests: full, pyproject.toml changes the environment"]),
            ("no change", {"README.md": "x\n"}, None, (), NONE),
        ]
        for name, base, change, delete, expected in rows:
            with self.subTest(name):
                cp = self.run_tool(self.repo(base, change, delete))
                self.assertEqual((cp.returncode, cp.stdout.splitlines(), cp.stderr), (0, expected, ""))

    def test_not_a_repository(self):
        folder = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        cp = self.run_tool(folder)
        self.assertEqual(cp.returncode, 2)
        self.assertTrue(cp.stderr.startswith("affected-tests.py: "), cp.stderr)


if __name__ == "__main__":
    unittest.main()
