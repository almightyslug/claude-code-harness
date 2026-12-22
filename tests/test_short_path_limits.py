"""short-path.py: a change of an accepted limit in project-profile.yaml needs the full cycle."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.helpers import GIT_ENV, TOOLS, git, git_repo, write

PROFILE = "project-profile.yaml"
REASON = ("short path refused: the change adds or changes the accepted limit {} in project-profile.yaml; "
          "it takes effect only after you merge it, so it needs the full cycle")


def profile_text(accepted: dict[str, str], component: str = "web", description: str = "A shop.") -> str:
    """Return a profile with one component; JSON is valid YAML."""
    return json.dumps({"schema": 2, "description": description, "components": {component: {"accepted": accepted}}})


class ShortPathLimitsTest(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.folder = Path(holder.name)

    def repo(self, committed: str | None) -> Path:
        """Return a repository whose HEAD has the profile text, or no profile for None."""
        repo = git_repo(Path(tempfile.mkdtemp(dir=self.folder)))
        if committed is not None:
            self.commit_profile(repo, committed)
        return repo

    def commit_profile(self, repo: Path, text: str) -> None:
        write(repo, PROFILE, text)
        git(repo, "add", "--", PROFILE)
        git(repo, "commit", "-q", "-m", "profile")

    def run_tool(self, repo: Path, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(TOOLS / "short-path.py"), "--repo", str(repo), *args],
                              capture_output=True, text=True, env={**os.environ, **GIT_ENV, **(env or {})}, timeout=60)

    def assert_refused(self, cp: subprocess.CompletedProcess, *reasons: str) -> None:
        self.assertEqual((cp.returncode, cp.stdout, cp.stderr.splitlines()), (1, "", list(reasons)))

    def without_yaml(self) -> dict[str, str]:
        """Return an environment in which the import of PyYAML fails."""
        write(self.folder, "yaml.py", "raise ImportError\n")
        return {"PYTHONPATH": str(self.folder)}

    def test_change_of_a_limit(self):
        rows = [
            ("added", {}, {"runs-code": "text"}, ["web.runs-code"]),
            ("changed", {"runs-code": "old"}, {"runs-code": "new"}, ["web.runs-code"]),
            ("removed", {"runs-code": "old"}, {}, ["web.runs-code"]),
            ("two", {}, {"a": "x", "b": "y"}, ["web.a", "web.b"]),
            ("other field of the profile", {"a": "x"}, {"a": "x"}, []),
        ]
        for name, before, after, named in rows:
            with self.subTest(name):
                repo = self.repo(profile_text(before))
                write(repo, PROFILE, profile_text(after, description="A new text."))
                cp = self.run_tool(repo, "--type", "chore")
                if named:
                    self.assert_refused(cp, *map(REASON.format, named))
                else:
                    self.assertEqual((cp.returncode, cp.stderr), (0, ""))

    def test_new_profile_with_a_limit(self):
        repo = self.repo(None)
        write(repo, PROFILE, profile_text({"a": "x"}))
        self.assert_refused(self.run_tool(repo, "--type", "chore"), REASON.format("web.a"))

    def test_profile_that_leaves_its_place(self):
        for name, args in (("deleted", ("rm", "-q", PROFILE)), ("moved", ("mv", PROFILE, "old-profile.yaml"))):
            with self.subTest(name):
                repo = self.repo(profile_text({"a": "x"}))
                git(repo, *args)
                self.assert_refused(self.run_tool(repo, "--type", "chore"), REASON.format("web.a"))

    def test_the_revert_and_the_guarded_entry_give_no_way_around(self):
        with self.subTest("staged revert"):
            repo = self.repo(profile_text({}))
            self.commit_profile(repo, profile_text({"a": "x"}))
            git(repo, "revert", "--no-commit", "HEAD")
            self.assert_refused(self.run_tool(repo, "--type", "revert"), REASON.format("web.a"))

        repo = self.repo(profile_text({}))
        write(repo, "claude/settings.json", "{}\n")
        self.assertEqual(self.run_tool(repo, "--type", "chore").returncode, 3)
        write(repo, PROFILE, profile_text({"a": "x"}))
        with self.subTest("guarded entry"):
            self.assert_refused(self.run_tool(repo, "--type", "chore"), REASON.format("web.a"))
        with self.subTest("approve"):
            cp = self.run_tool(repo, "--type", "chore", "approve")
            self.assertEqual(cp.returncode, 1)
            self.assertIn(REASON.format("web.a"), cp.stderr.splitlines())

    def test_unreadable_profile(self):
        repo = self.repo(profile_text({}))
        write(repo, PROFILE, "a: [")
        cp = self.run_tool(repo, "--type", "chore")
        self.assertEqual((cp.returncode, cp.stdout), (1, ""))
        self.assertIn("short path refused: project-profile.yaml: cannot read: line", cp.stderr)

    def test_reason_stays_on_one_line(self):
        repo = self.repo(profile_text({}))
        write(repo, PROFILE, profile_text({"a": "x"}, component="web\nshort path: ok"))
        self.assert_refused(self.run_tool(repo, "--type", "chore"), REASON.format("web short path: ok.a"))

    def test_missing_library(self):
        repo = self.repo(profile_text({}))
        env = self.without_yaml()
        write(repo, "README.md", "text\n")
        with self.subTest("no profile in the change"):
            cp = self.run_tool(repo, "--type", "chore", env=env)
            self.assertEqual((cp.returncode, cp.stderr), (0, ""))
        with self.subTest("profile in the change"):
            write(repo, PROFILE, profile_text({}, description="A new text."))
            self.assert_refused(self.run_tool(repo, "--type", "chore", env=env),
                                "short path refused: profile check needs the Python package pyyaml; "
                                "run: python3 -m pip install pyyaml")


if __name__ == "__main__":
    unittest.main()
