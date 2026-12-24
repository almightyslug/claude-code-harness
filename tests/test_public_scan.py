"""The personal text scan: the commit gate of bash_guard.py, public-scan.py range, and the pre-push hook."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.helpers import GIT_ENV, REPO, TOOLS, bash_guard_output, git_repo, temp_home

WORD = "zorblatt"


class PublicScanCase(unittest.TestCase):
    def setUp(self):
        self.home = temp_home()
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        local = self.home / ".claude" / "local"
        local.mkdir()
        (local / "public-deny.txt").write_text("# words that never go public\n\nzorb\\w+\n")
        self.repo = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)
        git_repo(self.repo)
        self.git("checkout", "-q", "-b", "feature")

    def git(self, *args: str) -> str:
        cp = subprocess.run(["git", *args], cwd=self.repo, env={**os.environ, **GIT_ENV}, check=True,
                            capture_output=True, text=True)
        return cp.stdout.strip()

    def write(self, name: str, text: str) -> None:
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def scan(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(TOOLS / "public-scan.py"), *args], cwd=self.repo,
                              env={**os.environ, **GIT_ENV, "HOME": str(self.home)}, capture_output=True,
                              text=True, timeout=60)


class CommitGateTest(PublicScanCase):
    def setUp(self):
        super().setUp()
        (self.repo / ".public-scan").write_text("This repository is public.\n")

    def call(self, command: str) -> dict:
        return bash_guard_output(command, self.repo, self.home)

    def reason(self, out: dict) -> str | None:
        spec = out.get("hookSpecificOutput") or {}
        return spec.get("permissionDecisionReason") if spec.get("permissionDecision") == "deny" else None

    def test_personal_text_and_home_path_are_denied_without_the_text(self):
        rows = [
            ("listed word", f"a {WORD.capitalize()} line\n", "-m 'Add a'", "a.txt:1: personal text"),
            ("home path", f"see {self.home}/notes\n", "-m 'Add a'", "a.txt:1: home path"),
            ("word in the message", "plain\n", f"-m 'Add {WORD}'", "commit message:1: personal text"),
        ]
        for name, text, message, shown in rows:
            with self.subTest(name):
                self.write("a.txt", text)
                self.git("add", "a.txt")
                reason = self.reason(self.call(f"git commit {message}"))
                self.assertIsNotNone(reason)
                self.assertIn(shown, reason)
                self.assertNotIn(WORD, reason.lower())

    def test_repository_without_the_marker_skips_the_personal_scan(self):
        (self.repo / ".public-scan").unlink()
        self.write("a.txt", f"{WORD} in {self.home}/x\n")
        self.git("add", "a.txt")
        self.assertIsNone(self.reason(self.call(f"git commit -m 'Add {WORD}'")))


class PublicScanToolTest(PublicScanCase):
    def test_range_scans_the_lines_and_the_message_of_each_commit(self):
        self.write("a.txt", "plain\n")
        self.git("add", "a.txt")
        self.git("commit", "-q", "-m", "base")
        base = self.git("rev-parse", "HEAD")
        self.write("a.txt", f"{WORD}\n")
        self.git("commit", "-q", "-am", f"Mention {WORD}")
        mention = self.git("rev-parse", "--short", "HEAD")
        self.write("a.txt", "plain\n")
        self.git("commit", "-q", "-am", "remove")
        cp = self.scan("range", f"{base}..HEAD")
        self.assertEqual((cp.returncode, cp.stdout.splitlines()), (
            1, ["a.txt:1: personal text", f"commit {mention}: personal text"]))


class PersonalPathRuleTest(PublicScanCase):
    def test_personal_file_is_refused_and_a_skeleton_file_passes(self):
        base = self.git("rev-parse", "HEAD")
        self.write("personal/README.md", "text\n")
        self.write("personal/claude/x.json.example", "{}\n")
        self.write("personal/claude/settings.json", "{}\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "add")
        cp = self.scan("range", f"{base}..HEAD")
        self.assertEqual((cp.returncode, cp.stdout.splitlines()), (1, ["personal/claude/settings.json: personal file"]))


class PrePushHookTest(PublicScanCase):
    def test_push_with_personal_text_is_refused(self):
        remote = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, remote, ignore_errors=True)
        subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
        hooks = self.repo / ".githooks"
        hooks.mkdir()
        shutil.copy(REPO / ".githooks" / "pre-push", hooks / "pre-push")
        shutil.copytree(TOOLS, self.repo / "claude" / "tools")
        shutil.copytree(REPO / "claude" / "hooks", self.repo / "claude" / "hooks")
        self.git("config", "core.hooksPath", ".githooks")
        self.git("remote", "add", "origin", str(remote))
        env = {**os.environ, **GIT_ENV, "HOME": str(self.home), "PATH": "/usr/bin:/bin:" + os.path.dirname(sys.executable)}

        def push() -> subprocess.CompletedProcess:
            return subprocess.run(["git", "push", "-q", "origin", "feature"], cwd=self.repo, env=env,
                                  capture_output=True, text=True, timeout=120)

        self.write("a.txt", "plain\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "first")
        first = push()
        self.assertEqual(first.returncode, 0, first.stderr)
        self.write("b.txt", f"{WORD}\n")
        self.git("add", "b.txt")
        self.git("commit", "-q", "-m", "second")
        second = push()
        self.assertNotEqual(second.returncode, 0)
        self.assertIn("b.txt:1: personal text", second.stdout + second.stderr)

        public = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, public, ignore_errors=True)
        subprocess.run(["git", "init", "-q", "--bare", str(public)], check=True)
        subprocess.run(["git", "push", "-q", "--no-verify", "origin", "feature"], cwd=self.repo, env=env,
                       check=True, capture_output=True)
        self.git("remote", "add", "public", str(public))
        third = subprocess.run(["git", "push", "-q", "public", "feature"], cwd=self.repo, env=env,
                               capture_output=True, text=True, timeout=120)
        self.assertNotEqual(third.returncode, 0, "a commit on another remote is not a checked commit")
        self.assertIn("b.txt:1: personal text", third.stdout + third.stderr)


if __name__ == "__main__":
    unittest.main()
