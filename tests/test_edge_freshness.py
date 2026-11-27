"""edge-questions.py: profile freshness check and stamp."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.helpers import GIT_ENV, REPO, TOOLS, git_repo
from tests.test_edge_profile import load_tool

TOOL = TOOLS / "edge-questions.py"
COPY_NAME = "project-profile.schema.json"
SOURCE_SCHEMA = REPO / "claude" / "skills" / "edge-cases" / COPY_NAME
PROFILE_TEXT = (
    "# yaml-language-server: $schema=project-profile.schema.json\n"
    "schema: 2\n"
    'verified_at: "abcdef0"  # last checked commit\n'
    "name: demo\n"
    "description: A test project.\n"
    "languages: [en]\n"
    "zones: {}\npeople: {}\ndata: {}\ncomponents: {}\nflows: {}\n"
)


def write_schema_copy(folder):
    shutil.copyfile(SOURCE_SCHEMA, Path(folder) / COPY_NAME)


def git(repo, *args):
    env = {**os.environ, **GIT_ENV}
    return subprocess.run(["git", *args], cwd=repo, env=env, check=True,
                          capture_output=True, text=True).stdout.strip()


def commit_file(repo, name, text):
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    git(repo, "add", name)
    git(repo, "commit", "-q", "-m", f"change {name}")


def run_tool(*args):
    return subprocess.run([sys.executable, str(TOOL), *args], capture_output=True, text=True)


class FreshnessTest(unittest.TestCase):
    def setUp(self):
        self.tool = load_tool()
        self.repo = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)
        git_repo(self.repo)
        self.profile = self.repo / "project-profile.yaml"

    def committed_profile(self, text=PROFILE_TEXT):
        write_schema_copy(self.repo)
        git(self.repo, "add", COPY_NAME)
        commit_file(self.repo, "project-profile.yaml", text)

    def stamped(self):
        self.committed_profile()
        value = self.tool.stamp(self.repo)
        git(self.repo, "commit", "-q", "-am", "stamp")
        return value

    def test_fresh_after_stamp(self):
        self.stamped()
        verified_at = self.tool.profile_check.load_profile(self.profile)[0]["verified_at"]
        self.assertEqual(self.tool.changed_since(self.repo, verified_at), [])
        cp = run_tool("stale", str(self.repo))
        self.assertEqual(cp.returncode, 0, cp.stdout + cp.stderr)

    def test_changed_file_is_stale(self):
        value = self.stamped()
        commit_file(self.repo, "src/a.py", "x = 1\n")
        self.assertEqual(self.tool.changed_since(self.repo, value), ["src/a.py"])
        cp = run_tool("stale", str(self.repo))
        self.assertEqual(cp.returncode, 1)
        self.assertIn("src/a.py", cp.stdout)

    def test_profile_change_alone_is_fresh(self):
        value = self.stamped()
        commit_file(self.repo, "project-profile.yaml", PROFILE_TEXT + "# edited\n")
        self.assertEqual(self.tool.changed_since(self.repo, value), [])

    def test_unknown_commit_is_stale(self):
        commit_file(self.repo, "src/a.py", "x = 1\n")
        commit_file(self.repo, "src/b.py", "y = 1\n")
        self.committed_profile(PROFILE_TEXT.replace("abcdef0", "deadbee"))
        self.assertEqual(self.tool.changed_since(self.repo, "deadbee"), ["src/a.py", "src/b.py"])

    def test_stamp_changes_one_line(self):
        self.committed_profile()
        before = self.profile.read_text().splitlines()
        value = self.tool.stamp(self.repo)
        after = self.profile.read_text().splitlines()
        self.assertEqual(value, git(self.repo, "rev-parse", "--short", "HEAD"))
        changed = [i for i, (a, b) in enumerate(zip(before, after)) if a != b]
        self.assertEqual(len(before), len(after))
        self.assertEqual(changed, [2])
        self.assertEqual(after[2], f'verified_at: "{value}"  # last checked commit')

    def test_stamp_without_verified_at_line(self):
        text = "schema: 2\nname: demo\ndescription: A test project.\nlanguages: [en]\n"
        self.committed_profile(text)
        cp = run_tool("stamp", str(self.repo))
        self.assertEqual(cp.returncode, 1)
        self.assertIn("verified_at", cp.stdout)
        self.assertEqual(self.profile.read_text(), text)

    def test_numeric_hash_stays_string(self):
        self.committed_profile()
        self.tool.write_verified_at(self.profile, "0123456")
        value = self.tool.profile_check.load_profile(self.profile)[0]["verified_at"]
        self.assertIsInstance(value, str)
        self.assertEqual(value, "0123456")

    def test_profile_is_new(self):
        self.assertTrue(self.tool.profile_is_new(self.repo))
        self.committed_profile()
        self.assertFalse(self.tool.profile_is_new(self.repo))

    def test_option_like_verified_at_is_refused(self):
        target = self.repo.parent / (self.repo.name + "-pwned")
        self.committed_profile(PROFILE_TEXT.replace("abcdef0", f"--output={target}/pwned"))
        cp = run_tool("stale", str(self.repo))
        self.assertEqual(cp.returncode, 1)
        self.assertFalse((target / "pwned..HEAD").exists())
        self.assertFalse(target.exists())

    def folder_without_git(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        (folder / "project-profile.yaml").write_text(PROFILE_TEXT)
        write_schema_copy(folder)
        return folder

    def test_stale_without_git_repo_fails(self):
        cp = run_tool("stale", str(self.folder_without_git()))
        self.assertEqual(cp.returncode, 1)
        self.assertIn("git ls-files failed", cp.stdout)

    def test_stamp_without_git_repo_fails_and_keeps_file(self):
        folder = self.folder_without_git()
        cp = run_tool("stamp", str(folder))
        self.assertEqual(cp.returncode, 1)
        self.assertIn("git rev-parse failed", cp.stdout)
        self.assertEqual((folder / "project-profile.yaml").read_text(), PROFILE_TEXT)


if __name__ == "__main__":
    unittest.main()
