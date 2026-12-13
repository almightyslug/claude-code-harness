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
if [ -f "$FAKE_DIR/fail_$word" ]; then
  seen=$(cat "$FAKE_DIR/seen_$word" 2>/dev/null || echo 0)
  echo $((seen + 1)) > "$FAKE_DIR/seen_$word"
  limit=$(cat "$FAKE_DIR/fail_${word}_count" 2>/dev/null || echo 999)
  if [ "$seen" -lt "$limit" ]; then
    case "$(cat "$FAKE_DIR/fail_$word")" in
      alarm) kill -ALRM $$ ;;
      conn) echo "error connecting to api.github.com" >&2; exit 1 ;;
      auth) echo "HTTP 401: Bad credentials" >&2; exit 1 ;;
    esac
  fi
fi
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

    def set_pr(self, exists: bool = True) -> None:
        if exists:
            (self.fake / "pr_exists").write_text("")

    def test_task_done_is_executable(self):
        self.assertTrue(os.access(SCRIPT, os.X_OK))

    def test_option_without_value_prints_usage_exit_2(self):
        for args in (["--body-file", str(self.body), "--title"], ["--body-file"], ["--timeout-min"]):
            with self.subTest(args=args):
                cp = subprocess.run(["bash", str(SCRIPT), *args], cwd=self.repo, env=self.env,
                                    capture_output=True, text=True, timeout=10)
                self.assertEqual(cp.returncode, 2)
                self.assertIn(f"task-done: {args[-1]} needs a value", cp.stderr)
                self.assertIn("Usage: task-done.sh --body-file <file>", cp.stderr)
                self.assertEqual(self.calls(), "")

    def test_main_branch_exit_2(self):
        self.git("checkout", "-q", "main")
        self.set_pr()
        cp = self.run_script()
        self.assertEqual(cp.returncode, 2)
        self.assertNotIn("pr comment", self.calls())

    def test_no_pr_without_title_exit_2(self):
        cp = self.run_script()
        self.assertEqual(cp.returncode, 2)
        self.assertNotIn("pr create", self.calls())
        self.assertNotIn("pr comment", self.calls())

    def test_title_opens_draft_pr_with_attribution(self):
        (self.fake / "checks").write_text("pass build\n")
        cp = self.run_script("--title", "My plan")
        self.assertEqual(cp.returncode, 0, cp.stdout + cp.stderr)
        self.assertIn("pr create --draft", self.calls())
        self.assertIn("--base main", self.calls())
        created = (self.fake / "created_body").read_text()
        self.assertIn("Task result", created)
        self.assertIn(ATTRIBUTION, created)

    def test_title_that_the_commit_hook_refuses_opens_no_pr(self):
        hook = self.repo / ".githooks" / "commit-msg"
        hook.parent.mkdir()
        shutil.copy(REPO / ".githooks" / "commit-msg", hook)
        (self.fake / "checks").write_text("pass build\n")
        for title, code in (("The limits Implementation Plan", 2), ("feat: add the limits", 0)):
            with self.subTest(title=title):
                cp = self.run_script("--title", title)
                self.assertEqual(cp.returncode, code, cp.stdout + cp.stderr)
                self.assertEqual("pr create" in self.calls(), code == 0)
                if code:
                    self.assertIn(f'task-done: .githooks/commit-msg refuses the pull request title "{title}"', cp.stderr)

    def test_checks_pass_exit_0(self):
        self.set_pr()
        (self.fake / "checks").write_text("pass build\npass lint\n")
        cp = self.run_script()
        self.assertEqual(cp.returncode, 0, cp.stdout + cp.stderr)
        self.assertIn("checks: pass", cp.stdout)
        self.assertIn(f"pr comment --body-file {self.body}", self.calls())
        self.assertNotIn("pr create", self.calls())

    def test_no_wait_pushes_and_comments_without_checks_exit_0(self):
        self.set_pr()
        (self.fake / "checks").write_text("fail unit-tests\n")
        cp = self.run_script("--no-wait")
        self.assertEqual(cp.returncode, 0, cp.stdout + cp.stderr)
        self.assertEqual(cp.stdout.strip(), "checks: not awaited")
        self.assertIn(f"pr comment --body-file {self.body}", self.calls())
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
        self.set_pr()
        hook = self.remote / "hooks" / "pre-receive"
        hook.write_text("#!/bin/sh\necho 'denied-by-test-hook' >&2\nexit 1\n")
        hook.chmod(0o755)
        cp = self.run_script()
        self.assertEqual(cp.returncode, 2)
        self.assertIn("denied-by-test-hook", cp.stdout + cp.stderr)
        self.assertNotIn("pr comment", self.calls())

    def fail_call(self, words: str, mode: str, count: int | None = None) -> None:
        (self.fake / f"fail_{words}").write_text(mode)
        if count is not None:
            (self.fake / f"fail_{words}_count").write_text(str(count))

    def test_read_limit_signal_retried_once(self):
        self.set_pr()
        (self.fake / "checks").write_text("pass build\n")
        self.fail_call("pr_list", "alarm", 1)
        cp = self.run_script()
        self.assertEqual(cp.returncode, 0, cp.stdout + cp.stderr)
        self.assertEqual(self.calls().count("pr list"), 2)

    def test_read_timeout_is_not_empty(self):
        self.set_pr()
        self.fail_call("pr_list", "alarm")
        cp = self.run_script("--title", "My plan")
        self.assertEqual(cp.returncode, 2)
        self.assertIn("task-done: GitHub is unavailable (no answer in 10 seconds); "
                      "run task-done.sh again later", cp.stderr)
        self.assertNotIn("pr create", self.calls())

    def test_read_connection_error(self):
        self.fail_call("repo_view", "conn")
        cp = self.run_script()
        self.assertEqual(cp.returncode, 2)
        self.assertIn("task-done: GitHub is unavailable (error connecting to api.github.com); "
                      "run task-done.sh again later", cp.stderr)

    def test_read_auth_error(self):
        self.set_pr()
        self.fail_call("pr_checks", "auth")
        cp = self.run_script()
        self.assertEqual(cp.returncode, 2)
        self.assertIn("task-done: GitHub refused the login; run gh auth status, then gh auth login",
                      cp.stderr)

    def test_write_limit_not_retried(self):
        self.set_pr()
        self.fail_call("pr_comment", "alarm")
        cp = self.run_script()
        self.assertEqual(cp.returncode, 2)
        self.assertIn("task-done: GitHub did not answer; check the pull request "
                      "before you run this again", cp.stderr)
        self.assertEqual(self.calls().count("pr comment"), 1)

    def test_real_limit_is_10_seconds(self):
        self.set_pr()
        gh = self.fake / "gh"
        gh.write_text('#!/bin/bash\ncase "$1 $2" in\n  "repo view") echo main ;;\n'
                      '  "pr list") echo 1 ;;\n  "pr comment") exec /bin/sleep 30 ;;\nesac\n')
        start = time.monotonic()
        cp = self.run_script()
        elapsed = time.monotonic() - start
        self.assertEqual(cp.returncode, 2, cp.stdout + cp.stderr)
        self.assertGreaterEqual(elapsed, 9)
        self.assertLessEqual(elapsed, 14)

    def test_failed_log_read_keeps_exit_1(self):
        self.set_pr()
        (self.fake / "checks").write_text("fail unit-tests\n")
        self.fail_call("run_view", "conn")
        cp = self.run_script()
        self.assertEqual(cp.returncode, 1)
        self.assertIn("checks: failed", cp.stdout)


if __name__ == "__main__":
    unittest.main()
