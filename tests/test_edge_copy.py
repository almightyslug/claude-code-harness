"""edge-questions.py: the project schema next to the profile."""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.helpers import REPO, TOOLS, git_repo
from tests.profile_helpers import PROFILE_TEXT, commit_file, git, write_schema_copy
from tests.test_edge_profile import OLD_FORMAT_LINE

TOOL = TOOLS / "edge-questions.py"
SOURCE = REPO / "claude" / "skills" / "project-profile" / "project-profile.schema.json"
COPY_NAME = "project-profile.schema.json"
MISSING_LINE = (f"{COPY_NAME} is missing; to start from the harness schema, run: "
                "python3 ~/.claude/tools/edge-questions.py schema {repo}")


def run_tool(*args):
    return subprocess.run([sys.executable, str(TOOL), *args], capture_output=True, text=True)


class RepoCase(unittest.TestCase):
    """A git repository with a profile path and a schema path."""

    def setUp(self):
        self.repo = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)
        git_repo(self.repo)
        self.profile = self.repo / "project-profile.yaml"
        self.copy = self.repo / COPY_NAME

    def commands(self):
        return {
            "validate": ("validate", str(self.profile)),
        }


class CopyTest(RepoCase):
    def profile_repo(self):
        commit_file(self.repo, "project-profile.yaml", PROFILE_TEXT)
        write_schema_copy(self.repo)
        git(self.repo, "add", COPY_NAME)
        git(self.repo, "commit", "-q", "-m", "copy")

    def test_schema_command_writes_the_source_bytes(self):
        cp = run_tool("schema", str(self.repo))
        self.assertEqual((cp.returncode, cp.stdout, cp.stderr), (0, "", ""))
        self.assertEqual(self.copy.read_bytes(), SOURCE.read_bytes())

    def test_missing_and_differing_copy(self):
        self.profile_repo()
        for name, args in self.commands().items():
            with self.subTest(name, copy="missing"):
                self.copy.unlink(missing_ok=True)
                cp = run_tool(*args)
                self.assertEqual(cp.returncode, 1, cp.stdout + cp.stderr)
                self.assertEqual(cp.stdout.splitlines(), [MISSING_LINE.format(repo=self.repo)])
            with self.subTest(name, copy="differs"):
                self.copy.write_bytes(SOURCE.read_bytes() + b" ")
                cp = run_tool(*args)
                self.assertEqual((cp.returncode, cp.stdout), (0, ""), cp.stderr)

    def test_old_format_wins_over_the_copy(self):
        commit_file(self.repo, "project-profile.yaml", "schema: 1\nlanguages: [en]\n")
        for with_copy in (True, False):
            self.copy.unlink(missing_ok=True)
            if with_copy:
                write_schema_copy(self.repo)
            for name, args in self.commands().items():
                with self.subTest(name, with_copy=with_copy):
                    cp = run_tool(*args)
                    self.assertEqual(cp.returncode, 1, cp.stdout + cp.stderr)
                    self.assertEqual(cp.stdout.splitlines(), [OLD_FORMAT_LINE])
        commit_file(self.repo, "project-profile.yaml", "schema: 2\ninputs: []\n")
        for name, args in self.commands().items():
            with self.subTest(name, key="inputs"):
                self.assertEqual(run_tool(*args).stdout.splitlines(), [OLD_FORMAT_LINE])

    def test_defect_order(self):
        commit_file(self.repo, "project-profile.yaml", "schema: 1\nlanguages: [en]\n")
        steps = [
            ("old format", [OLD_FORMAT_LINE]),
            ("no copy", [MISSING_LINE.format(repo=self.repo)]),
            ("copy fixed", ["profile: unknown key owner"]),
            ("defect fixed", []),
        ]
        for label, expected in steps:
            if label == "no copy":
                commit_file(self.repo, "project-profile.yaml", PROFILE_TEXT + "owner: me\n")
            if label == "copy fixed":
                write_schema_copy(self.repo)
            if label == "defect fixed":
                commit_file(self.repo, "project-profile.yaml", PROFILE_TEXT)
            with self.subTest(label):
                cp = run_tool("validate", str(self.profile))
                self.assertEqual(cp.returncode, 1 if expected else 0, cp.stdout + cp.stderr)
                self.assertEqual(cp.stdout.splitlines(), expected)

if __name__ == "__main__":
    unittest.main()
