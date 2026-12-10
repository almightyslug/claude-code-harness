from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.helpers import GIT_ENV, HOOKS, git_repo, hook_json, run_hook, temp_home

sys.path.insert(0, str(HOOKS))
import _secrets  # noqa: E402

KEYS = {
    "private key": lambda: "-----BEGIN " + "RSA PRIVATE KEY-----",
    "GitHub token ghp": lambda: "gh" + "p_" + "A" * 36,
    "GitHub token gho": lambda: "gh" + "o_" + "B" * 36,
    "GitHub token ghu": lambda: "gh" + "u_" + "C" * 36,
    "GitHub token ghs": lambda: "gh" + "s_" + "D" * 36,
    "GitHub token ghr": lambda: "gh" + "r_" + "E" * 36,
    "GitHub token pat": lambda: "github" + "_pat_" + "F" * 40,
    "AWS access key id": lambda: "AK" + "IA" + "G" * 16,
    "Anthropic key": lambda: "sk-" + "ant-" + "H" * 30,
    "Slack token b": lambda: "xo" + "xb-" + "1" * 20,
    "Slack token a": lambda: "xo" + "xa-" + "2" * 20,
    "Slack token p": lambda: "xo" + "xp-" + "3" * 20,
    "Slack token r": lambda: "xo" + "xr-" + "4" * 20,
    "Slack token s": lambda: "xo" + "xs-" + "5" * 20,
}
KEY_TYPE = {
    "private key": "private key",
    "AWS access key id": "AWS access key id",
    "Anthropic key": "Anthropic key",
}


def key(kind: str) -> str:
    return KEYS[kind]()


def key_type(kind: str) -> str:
    return KEY_TYPE.get(kind, kind.rsplit(" ", 1)[0])


class SecretScanTest(unittest.TestCase):
    """Hook tests of the commit secret scan.

    The session has no focus contract. Every commit runs on the branch `feature` in its own
    repository, and no command matches a class 2 or class 3 rule except `git add -A` and `git add .`,
    which no row uses.
    """

    def setUp(self):
        self.home = temp_home()
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        self.tmpdir = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmpdir, ignore_errors=True)
        self.repo = self.new_repo()

    def new_repo(self, commit: bool = True) -> Path:
        repo = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, repo, ignore_errors=True)
        if commit:
            git_repo(repo)
            self.git(repo, "checkout", "-q", "-b", "feature")
        else:
            self.git(repo, "init", "-q", "-b", "feature")
        return repo

    def git(self, repo: Path, *args: str) -> None:
        subprocess.run(["git", *args], cwd=repo, env={**os.environ, **GIT_ENV}, check=True, capture_output=True)

    def call(self, command: str, repo: Path | None = None) -> dict:
        payload = {
            "hook_event_name": "PreToolUse",
            "session_id": "A",
            "cwd": str(repo or self.repo),
            "tool_name": "Bash",
            "tool_input": {"command": command},
        }
        cp = run_hook("bash_guard.py", payload, self.home, env={"TMPDIR": str(self.tmpdir)})
        return hook_json(cp)

    def decision(self, out: dict, kind: str) -> str:
        spec = out["hookSpecificOutput"]
        self.assertEqual(spec["permissionDecision"], kind)
        return spec["permissionDecisionReason"]

    def write(self, repo: Path, name: str, text: str) -> None:
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def commit_tracked(self, repo: Path, name: str = "f.txt") -> None:
        self.write(repo, name, "base\n")
        self.git(repo, "add", name)
        self.git(repo, "commit", "-q", "-m", "base")

    def test_each_format_denied(self):
        for kind in KEYS:
            with self.subTest(kind=kind):
                repo = self.new_repo()
                self.write(repo, "f.txt", "line one\n" + key(kind) + "\n")
                self.git(repo, "add", "f.txt")
                reason = self.decision(self.call('git commit -m "Add f"', repo), "deny")
                expected = (
                    "bash_guard: " + _secrets.SECRET_TEXT_HEAD
                    + f"\nf.txt:2: {key_type(kind)}\n" + _secrets.SECRET_TEXT_TAIL
                )
                self.assertEqual(reason, expected)
                self.assertNotIn(key(kind), reason)

    def test_short_bodies_pass(self):
        for text in ("gh" + "p_" + "a" * 15, "AK" + "IA" + "B" * 15):
            with self.subTest(text=text):
                repo = self.new_repo()
                self.write(repo, "f.txt", "x\n" + text + "\n")
                self.git(repo, "add", "f.txt")
                self.assertEqual(self.call('git commit -m "Add f"', repo), {})

    def test_scan_sources(self):
        secret = "gh" + "p_" + "A" * 36 + "\n"

        def tracked_unstaged(repo: Path) -> None:
            self.commit_tracked(repo)
            self.write(repo, "f.txt", secret)

        def untracked_file(repo: Path) -> None:
            self.write(repo, "f.txt", secret)

        def untracked_in_folder(repo: Path) -> None:
            self.write(repo, "sub/g.txt", secret)

        def ignored_env(repo: Path) -> None:
            self.write(repo, ".gitignore", ".env\n")
            self.git(repo, "add", ".gitignore")
            self.git(repo, "commit", "-q", "-m", "ignore")
            self.write(repo, ".env", secret)

        rows = [
            ('git commit -am "x"', tracked_unstaged, "f.txt", True),
            ('git commit -a -m "x"', tracked_unstaged, "f.txt", True),
            ('git add f.txt && git commit -m "x"', untracked_file, "f.txt", True),
            ('git add sub && git commit -m "x"', untracked_in_folder, "sub/g.txt", True),
            ('git add -u && git commit -m "x"', tracked_unstaged, "f.txt", True),
            ('git add -f .env && git commit -m "x"', ignored_env, ".env", True),
            ('git add --force .env && git commit -m "x"', ignored_env, ".env", True),
            ('git commit -m "x" f.txt', tracked_unstaged, "f.txt", True),
            ('git add f.txt && git commit -m "x"', untracked_file, "f.txt", False),
        ]
        for command, setup, name, has_head in rows:
            with self.subTest(command=command, setup=setup.__name__, has_head=has_head):
                repo = self.new_repo(commit=has_head)
                setup(repo)
                reason = self.decision(self.call(command, repo), "deny")
                self.assertIn(f"{name}:1: GitHub token", reason)

    def test_restaged_line_is_not_dropped(self):
        secret = "gh" + "p_" + "A" * 36 + "\n"
        for command in ('git commit -am "x"', 'git add f.txt && git commit -m "x"'):
            with self.subTest(command=command):
                repo = self.new_repo()
                self.write(repo, "f.txt", "a\nb\n")
                self.git(repo, "add", "f.txt")
                self.write(repo, "f.txt", "a\n" + secret)
                reason = self.decision(self.call(command, repo), "deny")
                self.assertIn("f.txt:2: GitHub token", reason)

    def test_commit_pathspec_from_file_is_scanned(self):
        secret = "gh" + "p_" + "A" * 36 + "\n"
        for option in ("--pathspec-from-file=list.txt", "--pathspec-from-file list.txt"):
            with self.subTest(option=option):
                repo = self.new_repo()
                self.commit_tracked(repo)
                self.write(repo, "f.txt", secret)
                self.write(repo, "list.txt", "f.txt\n")
                reason = self.decision(self.call(f'git commit -m "x" {option}', repo), "deny")
                self.assertIn("f.txt:1: GitHub token", reason)

    def test_commit_the_scan_cannot_read_is_denied(self):
        commands = [
            'git -C sub add g.txt && git commit -m "x"',
            'GIT_INDEX_FILE=other-index git commit -m "x"',
            'GIT_DIR=.git git commit -m "x"',
            'GIT_WORK_TREE=. git commit -m "x"',
            'git --git-dir=.git commit -m "x"',
            'git --work-tree=. commit -m "x"',
        ]
        for command in commands:
            with self.subTest(command=command):
                repo = self.new_repo()
                self.commit_tracked(repo)
                self.write(repo, "sub/g.txt", "plain\n")
                reason = self.decision(self.call(command, repo), "deny")
                self.assertEqual(reason, "bash_guard: " + _secrets.UNREADABLE_TEXT)

    def test_other_steps_before_the_commit_pass(self):
        commands = [
            'true && git commit -m "x"',
            'ls && git add f.txt && git commit -m "x"',
            'git commit -m "x" && git commit --allow-empty -m "y"',
        ]
        for command in commands:
            with self.subTest(command=command):
                repo = self.new_repo()
                self.commit_tracked(repo)
                self.write(repo, "f.txt", "plain\n")
                self.assertEqual(self.call(command, repo), {})

    def test_staged_key_is_denied_after_other_steps(self):
        repo = self.new_repo()
        self.write(repo, "f.txt", key("GitHub token ghp") + "\n")
        self.git(repo, "add", "f.txt")
        reason = self.decision(self.call('true && git commit -m "x"', repo), "deny")
        self.assertIn("f.txt:1: GitHub token", reason)

    def test_cd_before_the_commit_scans_that_folder(self):
        secret = "gh" + "p_" + "A" * 36 + "\n"
        repo = self.new_repo()
        self.write(repo, "sub/g.txt", secret)
        reason = self.decision(self.call('cd sub && git add g.txt && git commit -m "x"', repo), "deny")
        self.assertIn("sub/g.txt:1: GitHub token", reason)
        self.assertNotIn(secret.strip(), reason)

    def test_adds_then_commit_pass(self):
        repo = self.new_repo()
        self.write(repo, "a", "one\n")
        self.write(repo, "b", "two\n")
        self.assertEqual(self.call('git add a b && git commit -m "x"', repo), {})
        self.assertEqual(self.call(f'cd {repo} && git add a && git commit -m "x"', repo), {})

    def test_allow_marker_skips_line(self):
        line = key("GitHub token ghp")
        repo = self.new_repo()
        self.write(repo, "f.txt", line + "\n")
        self.git(repo, "add", "f.txt")
        self.decision(self.call('git commit -m "Add f"', repo), "deny")
        self.write(repo, "f.txt", line + "  # " + _secrets.ALLOW_MARKER + "\n")
        self.git(repo, "add", "f.txt")
        self.assertEqual(self.call('git commit -m "Add f"', repo), {})

    def test_empty_and_binary_pass(self):
        self.assertEqual(self.call("git commit --allow-empty -m x"), {})
        (self.repo / "b.bin").write_bytes(b"\x00\x01" + key("GitHub token ghp").encode() + b"\n")
        self.git(self.repo, "add", "b.bin")
        self.assertEqual(self.call('git commit -m "Add b"'), {})

    def test_large_commit_asks(self):
        self.write(self.repo, "big.txt", ("x" * 99 + "\n") * 11000)
        self.git(self.repo, "add", "big.txt")
        reason = self.decision(self.call('git commit -m "Add big"'), "ask")
        self.assertEqual(reason, "bash_guard: " + _secrets.LARGE_TEXT)

    def test_scan_runs_before_message_check(self):
        self.write(self.repo, "f.txt", key("GitHub token ghp") + "\n")
        self.git(self.repo, "add", "f.txt")
        reason = self.decision(self.call('git commit -m "Add f — fast"'), "deny")
        self.assertIn(_secrets.SECRET_TEXT_HEAD, reason)


if __name__ == "__main__":
    unittest.main()
