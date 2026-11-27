"""Tests for the gate_guard Stop hook: pass cache and fingerprint."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.helpers import GIT_ENV, git_repo, run_hook, temp_home


def git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args],
        cwd=repo,
        env={**os.environ, **GIT_ENV},
        check=True,
        capture_output=True,
    )


class GateGuardCacheTests(unittest.TestCase):
    def setUp(self) -> None:
        self.home = temp_home()
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        self.repo = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)
        git_repo(self.repo)
        self.counter = self.home / "counter.txt"

    def configure(self, command: str) -> None:
        key = re.sub(r"[^A-Za-z0-9]", "-", str(self.repo)).strip("-")
        gates = self.home / ".claude" / "gates"
        gates.mkdir(parents=True, exist_ok=True)
        (gates / f"{key}.conf").write_text(command + "\n")

    def configure_counting_gate(self, exit_code: int = 0) -> None:
        self.configure(f"echo run >> {self.counter}; exit {exit_code}")

    def stop(self, cwd: Path | None = None):
        return run_hook(
            "gate_guard.sh", {"cwd": str(cwd or self.repo)}, self.home
        )

    def runs(self) -> int:
        if not self.counter.exists():
            return 0
        return len(self.counter.read_text().splitlines())

    def test_pass_is_cached_while_fingerprint_unchanged(self) -> None:
        self.configure_counting_gate()
        self.assertEqual(self.stop().returncode, 0)
        self.assertEqual(self.stop().returncode, 0)
        self.assertEqual(self.runs(), 1)

    def test_new_commit_on_clean_tree_reruns_gate(self) -> None:
        self.configure_counting_gate()
        self.stop()
        git(self.repo, "commit", "-q", "--allow-empty", "-m", "next")
        self.stop()
        self.assertEqual(self.runs(), 2)

    def test_untracked_content_change_reruns_gate(self) -> None:
        self.configure_counting_gate()
        (self.repo / "a.txt").write_text("one")
        self.stop()
        (self.repo / "a.txt").write_text("two")
        self.stop()
        self.assertEqual(self.runs(), 2)

    def test_untracked_change_outside_cwd_reruns_gate(self) -> None:
        self.configure_counting_gate()
        sub = self.repo / "sub"
        sub.mkdir()
        (self.repo / "root.txt").write_text("one")
        self.stop(cwd=sub)
        (self.repo / "root.txt").write_text("two")
        self.stop(cwd=sub)
        self.assertEqual(self.runs(), 2)

    def test_failure_replay_unchanged(self) -> None:
        """pin: a failing gate is replayed, not re-run."""
        self.configure_counting_gate(exit_code=1)
        self.assertEqual(self.stop().returncode, 2)
        self.assertEqual(self.stop().returncode, 2)
        self.assertEqual(self.runs(), 1)


if __name__ == "__main__":
    unittest.main()
