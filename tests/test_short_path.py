"""short-path.py tells whether the uncommitted change of a repository may skip the development cycle."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.helpers import GIT_ENV, TOOLS, git_repo

TOOL = TOOLS / "short-path.py"


class ShortPathTest(unittest.TestCase):
    def repo(self, files: list[str], deleted: list[str] | None = None) -> Path:
        repo = git_repo(Path(tempfile.mkdtemp()).resolve())
        self.addCleanup(shutil.rmtree, repo, ignore_errors=True)
        env = {**os.environ, **GIT_ENV}
        for name in deleted or []:
            target = repo / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("old\n")
        if deleted:
            subprocess.run(["git", "add", *deleted], cwd=repo, env=env, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "old"], cwd=repo, env=env, check=True)
            for name in deleted:
                (repo / name).unlink()
        for name in files:
            target = repo / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("new\n")
        return repo

    def run_tool(self, repo: Path) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(TOOL), "--repo", str(repo)],
            capture_output=True, text=True, env={**os.environ, **GIT_ENV},
        )

    def test_allowed_changes(self):
        rows = [
            ("code with a test", ["src/a.py", "tests/test_a.py"]),
            ("five code files and tests", [f"src/m{i}.py" for i in range(5)] + ["tests/test_m.py", "tests/x.json"]),
            ("text only", ["README.md", "docs/notes.txt"]),
            ("test named by suffix", ["lib/a.mjs", "lib/a.test.mjs"]),
            ("spec file as the test", ["web/a.ts", "web/a.spec.ts"]),
            ("go test", ["pkg/a.go", "pkg/a_test.go"]),
            ("a path with a space", ["src/my file.py", "tests/test_my.py"]),
        ]
        for name, files in rows:
            with self.subTest(name):
                cp = self.run_tool(self.repo(files))
                self.assertEqual((cp.returncode, cp.stderr), (0, ""), cp.stdout)
                self.assertTrue(cp.stdout.startswith("short path: ok"), cp.stdout)

    def test_refused_changes(self):
        rows = [
            ("no change", [], [], "there is no uncommitted change"),
            ("code without a test", ["src/a.py"], [], "no test file is in the change"),
            ("six code files", [f"src/m{i}.py" for i in range(6)] + ["tests/test_m.py"], [],
             "6 files outside the tests; the limit is 5"),
            ("a hook", ["claude/hooks/x.py", "tests/test_x.py"], [], "claude/hooks/x.py guards the owner's approval"),
            ("the settings", ["claude/settings.json", "tests/test_x.py"], [],
             "claude/settings.json guards the owner's approval"),
            ("the install script", ["install.sh", "tests/test_x.py"], [], "install.sh guards the owner's approval"),
            ("a workflow of the CI", [".github/workflows/t.yml", "tests/test_x.py"], [],
             ".github/workflows/t.yml guards the owner's approval"),
            ("the stage runner", ["claude/tools/stage.py", "tests/test_x.py"], [],
             "claude/tools/stage.py guards the owner's approval"),
            ("the deferred queue", ["claude/tools/deferred.py", "tests/test_x.py"], [],
             "claude/tools/deferred.py guards the owner's approval"),
            ("the guard path rule", ["claude/tools/guard_paths.py", "tests/test_x.py"], [],
             "claude/tools/guard_paths.py guards the owner's approval"),
            ("the task driver", ["claude/tools/task_driver.py", "tests/test_x.py"], [],
             "claude/tools/task_driver.py guards the owner's approval"),
            ("the short path", ["claude/tools/short-path.py", "tests/test_x.py"], [],
             "claude/tools/short-path.py guards the owner's approval"),
            ("the plan check", ["claude/tools/plan-check.mjs", "tests/test_x.py"], [],
             "claude/tools/plan-check.mjs guards the owner's approval"),
            ("a deleted hook", ["tests/test_x.py"], ["hooks/gone.py"], "hooks/gone.py guards the owner's approval"),
        ]
        for name, files, deleted, reason in rows:
            with self.subTest(name):
                cp = self.run_tool(self.repo(files, deleted))
                self.assertEqual((cp.returncode, cp.stdout), (1, ""), cp.stderr)
                self.assertIn(f"short path refused: {reason}", cp.stderr.splitlines())

    def test_rule_lives_in_guard_paths(self):
        text = TOOL.read_text()
        self.assertIn("from guard_paths import is_guard", text)
        self.assertNotIn("GUARD_NAMES", text)

    def test_outside_a_repository(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        cp = self.run_tool(folder)
        self.assertEqual(cp.returncode, 2)
        self.assertIn("short-path.py:", cp.stderr)


if __name__ == "__main__":
    unittest.main()
