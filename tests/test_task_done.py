"""Tests for task-done.sh with a fake gh, a fake sleep and a bare local remote."""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from tests.helpers import GIT_ENV, REPO, TOOLS, git_repo

SCRIPT = TOOLS / "task-done.sh"
ATTRIBUTION = "🤖 Generated with [Claude Code](https://claude.com/claude-code)"

FAKE_GH = r"""#!/bin/bash
echo "$*" >> "$FAKE_DIR/calls"
word="${1}_${2}"
[ -f "$FAKE_DIR/limit_$word" ] && kill -ALRM $$
case "$1 $2" in
  "repo view") echo main ;;
  "pr list") [ -f "$FAKE_DIR/pr_exists" ] && echo 1 || echo 0 ;;
  "pr create") for a in "$@"; do last="$a"; done
    while [ $# -gt 0 ]; do [ "$1" = "--body-file" ] && cp "$2" "$FAKE_DIR/created_body"; shift; done ;;
  "pr checks") case "$*" in *--json*) cat "$FAKE_DIR/checks" 2>/dev/null ;; esac ;;
  "run list") echo 42 ;;
  "run view") cat "$FAKE_DIR/runlog" ;;
esac
exit 0
"""


class TaskDoneTest(unittest.TestCase):
    def setUp(self) -> None:
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        self.fake = root / "fake"
        self.fake.mkdir()
        gh = self.fake / "gh"
        gh.write_text(FAKE_GH)
        sleep = self.fake / "sleep"
        sleep.write_text("#!/bin/bash\necho sleep \"$*\" >> \"$FAKE_DIR/calls\"\n")
        gh.chmod(0o755)
        sleep.chmod(0o755)
        self.remote = root / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", str(self.remote)], check=True)
        self.repo = root / "repo"
        self.repo.mkdir()
        git_repo(self.repo)
        self.env = {**os.environ, **GIT_ENV, "FAKE_DIR": str(self.fake),
                    "PATH": f"{self.fake}:{os.environ['PATH']}"}
        self.git("remote", "add", "origin", str(self.remote))
        self.git("checkout", "-q", "-b", "feature")
        self.body = root / "body.md"
        self.body.write_text("Task result\n")
        self.sent = root / "body-sent.md"

    def git(self, *args: str) -> None:
        subprocess.run(["git", *args], cwd=self.repo, env=self.env, check=True, capture_output=True)

    def run_script(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["bash", str(SCRIPT), "--body-file", str(self.body), *args],
            cwd=self.repo, env=self.env, capture_output=True, text=True, timeout=60,
        )

    def calls(self) -> str:
        path = self.fake / "calls"
        return path.read_text() if path.exists() else ""

    def set_pr(self) -> None:
        (self.fake / "pr_exists").write_text("")

    def test_main_branch_exit_2(self):
        self.git("checkout", "-q", "main")
        cp = self.run_script("--title", "My plan")
        self.assertEqual(cp.returncode, 2)
        self.assertNotIn("pr create", self.calls())

    def test_title_opens_draft_pr_with_attribution_and_keeps_the_sent_text(self):
        (self.fake / "checks").write_text("pass build\n")
        cp = self.run_script("--title", "My plan")
        self.assertEqual(cp.returncode, 0, cp.stdout + cp.stderr)
        self.assertIn("pr create --draft", self.calls())
        self.assertIn("--base main", self.calls())
        created = (self.fake / "created_body").read_text()
        self.assertIn("Task result", created)
        self.assertIn(ATTRIBUTION, created)
        self.assertNotIn("pr comment", self.calls())
        self.set_pr()
        self.body.write_text("Another goal\n")
        cp = self.run_script("--title", "My plan")
        self.assertEqual(cp.returncode, 0, cp.stdout + cp.stderr)
        self.assertEqual(self.sent.read_text(), created)

    def test_title_that_the_commit_hook_refuses_opens_no_pr(self):
        hook = self.repo / ".githooks" / "commit-msg"
        hook.parent.mkdir()
        shutil.copy(REPO / ".githooks" / "commit-msg", hook)
        cp = self.run_script("--title", "The limits Implementation Plan")
        self.assertEqual(cp.returncode, 2, cp.stdout + cp.stderr)
        self.assertIn(".githooks/commit-msg refuses the pull request title", cp.stderr)
        self.assertNotIn("pr create", self.calls())

    def test_no_wait_pushes_without_comment_and_checks_exit_0(self):
        self.set_pr()
        (self.fake / "checks").write_text("fail unit-tests\n")
        cp = self.run_script("--no-wait")
        self.assertEqual(cp.returncode, 0, cp.stdout + cp.stderr)
        self.assertEqual(cp.stdout.strip(), "checks: not awaited")
        self.assertNotIn("pr comment", self.calls())
        self.assertNotIn("pr create", self.calls())
        self.assertNotIn("pr checks", self.calls())
        self.assertNotIn("sleep", self.calls())

    def test_failed_check_names_and_capped_log_exit_1(self):
        self.set_pr()
        (self.fake / "checks").write_text("pass lint\nfail unit-tests\n")
        (self.fake / "runlog").write_text("head-marker\n" + "x" * 9000 + "\ntail-marker\n")
        cp = self.run_script()
        self.assertEqual(cp.returncode, 1)
        self.assertIn("unit-tests", cp.stdout)
        self.assertIn("tail-marker", cp.stdout)
        self.assertNotIn("head-marker", cp.stdout)
        self.assertLess(len(cp.stdout), 4500)

    def test_no_checks_after_grace_wait_exit_3(self):
        self.set_pr()
        cp = self.run_script()
        self.assertEqual(cp.returncode, 3)
        self.assertIn("checks: none", cp.stdout)
        self.assertIn("sleep 60", self.calls())

    def test_pending_after_timeout_exit_4(self):
        self.set_pr()
        (self.fake / "checks").write_text("pending build\n")
        cp = self.run_script("--timeout-min", "0")
        self.assertEqual(cp.returncode, 4)
        self.assertIn("checks: pending", cp.stdout)

    def test_rejected_push_exit_2_with_reason(self):
        hook = self.remote / "hooks" / "pre-receive"
        hook.write_text("#!/bin/sh\necho 'denied-by-test-hook' >&2\nexit 1\n")
        hook.chmod(0o755)
        cp = self.run_script("--title", "My plan")
        self.assertEqual(cp.returncode, 2)
        self.assertIn("denied-by-test-hook", cp.stdout + cp.stderr)
        self.assertNotIn("pr create", self.calls())

    def test_read_timeout_is_not_empty(self):
        self.set_pr()
        (self.fake / "limit_pr_list").write_text("")
        cp = self.run_script("--title", "My plan")
        self.assertEqual(cp.returncode, 2)
        self.assertIn("task-done: GitHub is unavailable (no answer in 10 seconds); "
                      "run task-done.sh again later", cp.stderr)
        self.assertNotIn("pr create", self.calls())

    def test_a_hanging_create_ends_and_is_not_sent_again(self):
        gh = self.fake / "gh"
        gh.write_text(gh.read_text().replace('case "$1 $2" in', 'case "$1 $2" in\n  "pr create") exec /bin/sleep 30 ;;', 1))
        start = time.monotonic()
        cp = self.run_script("--title", "My plan")
        self.assertEqual(cp.returncode, 2, cp.stdout + cp.stderr)
        self.assertLess(time.monotonic() - start, 25)
        self.assertIn("task-done: GitHub did not answer; check the pull request "
                      "before you run this again", cp.stderr)
        self.assertEqual(self.calls().count("pr create"), 1)
        self.assertIn("Task result", self.sent.read_text())


if __name__ == "__main__":
    unittest.main()
