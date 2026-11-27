"""edge-questions.py: the schema copy next to the profile and the whole-file writes."""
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
from tests.test_edge_freshness import PROFILE_TEXT, commit_file, git, write_schema_copy
from tests.test_edge_profile import OLD_FORMAT_LINE, load_tool

TOOL = TOOLS / "edge-questions.py"
SOURCE = REPO / "claude" / "skills" / "edge-cases" / "project-profile.schema.json"
COPY_NAME = "project-profile.schema.json"
MISSING_LINE = (f"{COPY_NAME} is missing; run: "
                "python3 ~/.claude/tools/edge-questions.py schema {repo}")
DIFFERS_LINE = (f"{COPY_NAME} differs from the harness schema; run: "
                "python3 ~/.claude/tools/edge-questions.py schema {repo}")
DESIGN = "flows: {}\n"


def run_tool(*args):
    return subprocess.run([sys.executable, str(TOOL), *args], capture_output=True, text=True)


class CopyTest(unittest.TestCase):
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

    def stamped_repo(self):
        commit_file(self.repo, "project-profile.yaml", PROFILE_TEXT)
        write_schema_copy(self.repo)
        git(self.repo, "add", COPY_NAME)
        git(self.repo, "commit", "-q", "-m", "copy")
        self.assertEqual(run_tool("stamp", str(self.repo)).returncode, 0)
        git(self.repo, "commit", "-q", "-am", "stamp")

    def commands(self):
        return {
            "validate": ("validate", str(self.profile)),
            "stale": ("stale", str(self.repo)),
            "select": ("select", str(self.repo), "--inputs", str(self.inputs), "--out", str(self.out)),
        }

    def test_schema_command_writes_the_source_bytes(self):
        cp = run_tool("schema", str(self.repo))
        self.assertEqual((cp.returncode, cp.stdout, cp.stderr), (0, "", ""))
        self.assertEqual(self.copy.read_bytes(), SOURCE.read_bytes())

    def test_missing_and_differing_copy(self):
        self.stamped_repo()
        for name, args in self.commands().items():
            with self.subTest(name, copy="missing"):
                self.copy.unlink(missing_ok=True)
                cp = run_tool(*args)
                self.assertEqual(cp.returncode, 1, cp.stdout + cp.stderr)
                self.assertEqual(cp.stdout.splitlines(), [MISSING_LINE.format(repo=self.repo)])
            with self.subTest(name, copy="differs"):
                self.copy.write_bytes(SOURCE.read_bytes() + b" ")
                cp = run_tool(*args)
                self.assertEqual(cp.returncode, 1, cp.stdout + cp.stderr)
                self.assertEqual(cp.stdout.splitlines(), [DIFFERS_LINE.format(repo=self.repo)])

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

    def test_stale_order(self):
        commit_file(self.repo, "src/a.py", "x = 1\n")
        commit_file(self.repo, "project-profile.yaml", "schema: 1\nlanguages: [en]\n")
        steps = [
            ("old format", [OLD_FORMAT_LINE]),
            ("no copy", [MISSING_LINE.format(repo=self.repo)]),
            ("copy fixed", ["profile: unknown key owner"]),
            ("defect fixed", ["src/a.py"]),
        ]
        for label, expected in steps:
            if label == "no copy":
                commit_file(self.repo, "project-profile.yaml", PROFILE_TEXT + "owner: me\n")
            if label == "copy fixed":
                write_schema_copy(self.repo)
            if label == "defect fixed":
                commit_file(self.repo, "project-profile.yaml", PROFILE_TEXT)
            with self.subTest(label):
                cp = run_tool("stale", str(self.repo))
                self.assertEqual(cp.returncode, 1, cp.stdout + cp.stderr)
                self.assertEqual(cp.stdout.splitlines(), expected)

    def test_copy_is_not_a_changed_file(self):
        commit_file(self.repo, "project-profile.yaml", PROFILE_TEXT)
        self.assertEqual(run_tool("stamp", str(self.repo)).returncode, 0)
        git(self.repo, "commit", "-q", "-am", "stamp")
        write_schema_copy(self.repo)
        git(self.repo, "add", COPY_NAME)
        git(self.repo, "commit", "-q", "-m", "copy")
        cp = run_tool("stale", str(self.repo))
        self.assertEqual((cp.returncode, cp.stdout), (0, ""), cp.stderr)

    def test_whole_write_leaves_no_temp_file(self):
        self.stamped_repo()
        self.assertEqual(run_tool("schema", str(self.repo)).returncode, 0)
        self.assertEqual(run_tool("stamp", str(self.repo)).returncode, 0)
        cp = run_tool(*self.commands()["select"])
        self.assertEqual(cp.returncode, 0, cp.stdout + cp.stderr)
        for folder in (self.repo, self.work):
            leftovers = [p.name for p in folder.iterdir()
                         if p.name.startswith((".project-profile", ".questions"))]
            self.assertEqual(leftovers, [])

    def test_failed_write_keeps_the_earlier_file(self):
        self.stamped_repo()
        tool = load_tool()
        self.out.write_bytes(b"earlier")
        cases = {
            "stamp": (["x", "stamp", str(self.repo)], self.profile),
            "schema": (["x", "schema", str(self.repo)], self.copy),
            "select": (["x", *self.commands()["select"]], self.out),
        }
        for name, (argv, target) in cases.items():
            with self.subTest(name):
                self.copy.write_bytes(SOURCE.read_bytes())
                before = target.read_bytes()
                folders = {p: sorted(p.name for p in p.iterdir()) for p in (target.parent,)}
                with mock.patch.object(tool.os, "replace", side_effect=OSError("disk full")):
                    with self.assertRaises(OSError):
                        tool.main(argv)
                self.assertEqual(target.read_bytes(), before)
                for folder, names in folders.items():
                    self.assertEqual(sorted(p.name for p in folder.iterdir()), names)

    def test_whole_write_keeps_mode(self):
        self.stamped_repo()
        for mode in (0o644, 0o640):
            with self.subTest(mode=oct(mode)):
                self.profile.chmod(mode)
                self.assertEqual(run_tool("stamp", str(self.repo)).returncode, 0)
                self.assertEqual(stat.S_IMODE(self.profile.stat().st_mode), mode)
        self.copy.unlink()
        self.assertEqual(run_tool("schema", str(self.repo)).returncode, 0)
        self.assertEqual(stat.S_IMODE(self.copy.stat().st_mode), 0o644)


if __name__ == "__main__":
    unittest.main()
