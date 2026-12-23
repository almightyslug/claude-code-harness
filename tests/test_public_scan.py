"""The personal text scan: the commit gate of bash_guard.py, public-scan.py tree and range, and install.sh."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.helpers import (
    GIT_ENV, HOOKS, REPO, TOOLS, git_repo, hook_json, install_repo, matching_root_prefix, run_hook, temp_home,
)

sys.path.insert(0, str(HOOKS))
import _secrets  # noqa: E402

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
        payload = {"hook_event_name": "PreToolUse", "session_id": "A", "cwd": str(self.repo),
                   "tool_name": "Bash", "tool_input": {"command": command}}
        return hook_json(run_hook("bash_guard.py", payload, self.home))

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
    def test_range_scans_each_commit(self):
        self.write("a.txt", "plain\n")
        self.git("add", "a.txt")
        self.git("commit", "-q", "-m", "base")
        base = self.git("rev-parse", "HEAD")
        self.write("a.txt", f"{WORD}\n")
        self.git("commit", "-q", "-am", "add")
        self.write("a.txt", "plain\n")
        self.git("commit", "-q", "-am", "remove")
        cp = self.scan("range", f"{base}..HEAD")
        self.assertEqual((cp.returncode, cp.stdout.splitlines()), (1, ["a.txt:1: personal text"]))

    def test_range_scans_the_added_lines_and_the_messages(self):
        self.write("a.txt", "plain\n")
        self.git("add", "a.txt")
        self.git("commit", "-q", "-m", "base")
        base = self.git("rev-parse", "HEAD")
        self.write("a.txt", f"plain\n{WORD}\n")
        self.git("add", "a.txt")
        self.git("commit", "-q", "-m", f"Mention {WORD}")
        cp = self.scan("range", f"{base}..HEAD")
        self.assertEqual(cp.returncode, 1)
        self.assertEqual(sorted(cp.stdout.splitlines()),
                         sorted(["a.txt:2: personal text", f"commit {self.git('rev-parse', '--short', 'HEAD')}: "
                                 "personal text"]))
        self.assertEqual(self.scan("range", f"{base}..{base}").returncode, 0)


class PersonalPathRuleTest(PublicScanCase):
    def commit_all(self, message: str) -> None:
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)

    def test_added_personal_file_is_refused(self):
        self.write("personal/claude/a.json.example", "{}\n")
        self.commit_all("tracked example")
        rows = [
            ("added", "personal/claude/settings.json", lambda: self.write("personal/claude/settings.json", "{}\n")),
            ("renamed", "personal/claude/a.json",
             lambda: self.git("mv", "personal/claude/a.json.example", "personal/claude/a.json")),
            ("root drop-in", "personal/root/managed-settings.d/40-a.json",
             lambda: self.write("personal/root/managed-settings.d/40-a.json", '{"k": "v"}\n')),
        ]
        for name, path, change in rows:
            with self.subTest(name):
                base = self.git("rev-parse", "HEAD")
                change()
                self.commit_all(name)
                cp = self.scan("range", f"{base}..HEAD")
                self.assertEqual((cp.returncode, cp.stdout.splitlines()), (1, [f"{path}: personal file"]))

    def test_skeleton_files_pass(self):
        base = self.git("rev-parse", "HEAD")
        self.write("personal/README.md", "text\n")
        self.write("personal/claude/x.json.example", "{}\n")
        self.commit_all("skeleton")
        cp = self.scan("range", f"{base}..HEAD")
        self.assertEqual((cp.returncode, cp.stdout), (0, ""))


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


class PatternFileTest(unittest.TestCase):
class InstallKeepsEnvironmentTest(unittest.TestCase):
class RepositoryTreeTest(unittest.TestCase):
if __name__ == "__main__":
    unittest.main()
