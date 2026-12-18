"""edge-questions.py: the project schema next to the profile and the whole-file writes."""
from __future__ import annotations

import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.helpers import REPO, TOOLS, git_repo
from tests.profile_helpers import PROFILE_TEXT, commit_file, git, write_schema_copy
from tests.test_edge_profile import OLD_FORMAT_LINE, load_tool

TOOL = TOOLS / "edge-questions.py"
SOURCE = REPO / "claude" / "skills" / "edge-cases" / "project-profile.schema.json"
COPY_NAME = "project-profile.schema.json"
MISSING_LINE = (f"{COPY_NAME} is missing; to start from the harness schema, run: "
                "python3 ~/.claude/tools/edge-questions.py schema {repo}")
DESIGN = "flows: {}\n"


def run_tool(*args):
    return subprocess.run([sys.executable, str(TOOL), *args], capture_output=True, text=True)


class RepoCase(unittest.TestCase):
    """A git repository with a profile path, a schema path and a design file."""

    def setUp(self):
        self.repo = Path(tempfile.mkdtemp())
        self.work = Path(tempfile.mkdtemp())
        for folder in (self.repo, self.work):
            self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        git_repo(self.repo)
        self.profile = self.repo / "project-profile.yaml"
        self.copy = self.repo / COPY_NAME
        self.inputs = self.work / "inputs.yaml"
        self.inputs.write_text(DESIGN)
        self.out = self.work / "questions.json"

    def commands(self):
        return {
            "validate": ("validate", str(self.profile)),
            "select": ("select", str(self.repo), "--inputs", str(self.inputs), "--out", str(self.out)),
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

    def test_whole_write_leaves_no_temp_file(self):
        self.profile_repo()
        self.assertEqual(run_tool("schema", str(self.repo)).returncode, 0)
        cp = run_tool(*self.commands()["select"])
        self.assertEqual(cp.returncode, 0, cp.stdout + cp.stderr)
        for folder in (self.repo, self.work):
            leftovers = [p.name for p in folder.iterdir()
                         if p.name.startswith((".project-profile", ".questions"))]
            self.assertEqual(leftovers, [])

    def test_failed_write_keeps_the_earlier_file(self):
        self.profile_repo()
        tool = load_tool()
        self.out.write_bytes(b"earlier")
        names = sorted(p.name for p in self.work.iterdir())
        with mock.patch.object(tool.os, "replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                tool.main(["x", *self.commands()["select"]])
        self.assertEqual(self.out.read_bytes(), b"earlier")
        self.assertEqual(sorted(p.name for p in self.work.iterdir()), names)

    def test_whole_write_keeps_mode(self):
        self.profile_repo()
        for mode in (0o644, 0o640):
            with self.subTest(mode=oct(mode)):
                self.out.write_bytes(b"earlier")
                self.out.chmod(mode)
                self.assertEqual(run_tool(*self.commands()["select"]).returncode, 0)
                self.assertEqual(stat.S_IMODE(self.out.stat().st_mode), mode)
        self.copy.unlink()
        self.assertEqual(run_tool("schema", str(self.repo)).returncode, 0)
        self.assertEqual(stat.S_IMODE(self.copy.stat().st_mode), 0o644)


if __name__ == "__main__":
    unittest.main()
