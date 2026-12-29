from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.helpers import GIT_ENV, HOOKS, TOOLS, HookCase, hook_json, run_hook

REMINDER = (
    "Waiting for a decision: {n} deferred operations. "
    "List: python3 ~/.claude/tools/deferred.py list"
)
DESTRUCTIVE_HEAD = "bash_guard: destructive command (git-force-push). "
DESTRUCTIVE_TAIL = " Approve to run it now."


class DeferredTest(HookCase):
    def setUp(self):
        super().setUp()
        self.store_dir = self.home / ".claude" / "state" / "deferred"

    def env(self, stage: str | None = "stage-A") -> dict:
        # The repo lives under the default TMPDIR, which the guard treats as a safe location.
        env = {"TMPDIR": str(self.tmpdir)}
        if stage is not None:
            env["HARNESS_STAGE_SESSION"] = stage
        return env

    def hook(
        self, command: str, event: str = "PreToolUse", cwd: Path | None = None, session: str = "A",
        stage: str | None = "stage-A",
    ) -> dict:
        payload = {
            "hook_event_name": event,
            "session_id": session,
            "cwd": str(cwd or self.repo),
            "tool_name": "Bash",
            "tool_input": {"command": command},
        }
        return hook_json(run_hook("bash_guard.py", payload, self.home, env=self.env(stage)))

    def tool(self, *args: str, cwd: Path | None = None, stdin: str = "") -> subprocess.CompletedProcess:
        env = {**os.environ, **GIT_ENV, "HOME": str(self.home), **self.env()}
        return subprocess.run(
            [sys.executable, str(TOOLS / "deferred.py"), *args],
            input=stdin, capture_output=True, text=True, env=env, cwd=str(cwd or self.repo), timeout=60,
        )

    def remind(self, session: str = "A") -> dict:
        cp = self.tool("remind", stdin=json.dumps({"session_id": session, "cwd": str(self.repo)}))
        self.assertEqual(cp.returncode, 0, cp.stderr)
        return hook_json(cp)

    def decision(self, out: dict) -> tuple[str, str]:
        spec = out["hookSpecificOutput"]
        return spec["permissionDecision"], spec["permissionDecisionReason"]

    def stored(self) -> list[dict]:
        entries: list[dict] = []
        for path in sorted(self.store_dir.glob("*.jsonl")):
            entries += [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
        return entries

    def store_key(self) -> str:
        return re.sub(r"[^A-Za-z0-9]", "-", str(self.repo)).strip("-")

    def assert_destructive_ask(self, out: dict) -> None:
        decision, reason = self.decision(out)
        self.assertEqual(decision, "ask")
        self.assertTrue(reason.startswith(DESTRUCTIVE_HEAD), reason)
        self.assertTrue(reason.endswith(DESTRUCTIVE_TAIL), reason)
        self.assertNotIn("deferred operation", reason)

    def test_class3_is_recorded_and_denied(self):
        decision, reason = self.decision(self.hook("git push --force"))
        self.assertEqual(decision, "deny")
        self.assertIn("#1", reason)
        self.assertIn("do not retry", reason)
        [entry] = self.stored()
        self.assertEqual((entry["id"], entry["status"], entry["rule"]), (1, "deferred", "git-force-push"))
        self.assertEqual((entry["cwd"], entry["command"], entry["session_id"]),
                         (str(self.repo), "git push --force", "A"))

    def test_worktrees_share_one_store(self):
        worktree = Path(tempfile.mkdtemp()).resolve() / "wt"
        self.addCleanup(shutil.rmtree, worktree.parent, ignore_errors=True)
        subprocess.run(["git", "worktree", "add", "-q", "-b", "feature", str(worktree)],
                       cwd=self.repo, env={**os.environ, **GIT_ENV}, check=True, capture_output=True)
        self.hook("terraform destroy", cwd=worktree)
        out = self.tool("list").stdout
        self.assertIn(f"#1 deferred terraform-destroy: cd '{worktree}' && terraform destroy", out)

    def test_released_replay_from_other_folder_asks(self):
        pkg = self.repo / "pkg"
        pkg.mkdir()
        self.hook("terraform destroy", cwd=pkg)
        self.assertEqual(self.tool("release", "1").returncode, 0)
        line = self.tool("list").stdout.strip()
        self.assertEqual(line, f"#1 released terraform-destroy: cd '{pkg}' && terraform destroy")
        replay = line.split(": ", 1)[1]
        decision, reason = self.decision(self.hook(replay, cwd=self.repo))
        self.assertEqual(decision, "ask")
        self.assertIn("#1", reason)

    def test_release_and_drop_by_store_key_from_other_folder(self):
        self.hook("git push --force")
        self.hook("terraform destroy")
        elsewhere = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, elsewhere, ignore_errors=True)
        key = self.store_key()
        out = self.tool("list", "--all", cwd=elsewhere).stdout
        self.assertIn(f"{key} #1 deferred git-force-push: cd '{self.repo}' && git push --force", out)
        self.assertEqual(self.tool("release", "--repo", key, "1", cwd=elsewhere).returncode, 0)
        self.assertEqual(self.tool("drop", "--repo", key, "2", cwd=elsewhere).returncode, 0)
        self.assertEqual([e["status"] for e in self.stored()], ["released", "dropped"])
        cp = self.tool("drop", "--repo", "unknown-key", "1", cwd=elsewhere)
        self.assertEqual(cp.returncode, 1)
        self.assertIn("unknown-key", cp.stderr)

    def test_post_tool_use_marks_done_with_an_rtk_prefix(self):
        self.hook("git push --force")
        self.tool("release", "1")
        self.assertEqual(self.decision(self.hook("rtk git push --force"))[0], "ask")
        self.hook("rtk git push --force", event="PostToolUse")
        self.assertEqual([e["status"] for e in self.stored()], ["done"])

    def test_done_entry_does_not_block_new_cycle(self):
        self.hook("git push --force")
        self.tool("release", "1")
        self.hook("git push --force", event="PostToolUse")
        decision, reason = self.decision(self.hook("git push --force"))
        self.assertEqual(decision, "deny")
        self.assertIn("#2", reason)
        self.assertEqual([e["status"] for e in self.stored()], ["done", "deferred"])

    def test_remind_prints_once_per_count_change(self):
        self.assertEqual(self.remind(), {})
        self.hook("git push --force")
        self.assertEqual(self.remind(), {"systemMessage": REMINDER.format(n=1)})
        self.assertEqual(self.remind(), {})
        self.hook("terraform destroy")
        self.assertEqual(self.remind(), {"systemMessage": REMINDER.format(n=2)})
        self.assertEqual(self.remind(session="B"), {"systemMessage": REMINDER.format(n=2)})

    def test_parallel_adds_get_distinct_ids(self):
        code = (
            "import sys; sys.path.insert(0, sys.argv[1]); import _deferred; "
            "_deferred.add(sys.argv[2], sys.argv[3], 'rm-recursive', 'A')"
        )
        env = {**os.environ, **GIT_ENV, "HOME": str(self.home)}
        procs = [
            subprocess.Popen([sys.executable, "-c", code, str(HOOKS), str(self.repo), f"rm -rf dir{i}"], env=env)
            for i in range(2)
        ]
        for proc in procs:
            self.assertEqual(proc.wait(timeout=60), 0)
        self.assertEqual(sorted(e["id"] for e in self.stored()), [1, 2])

    def test_only_a_stage_records_and_it_records_once(self):
        self.assert_destructive_ask(self.hook("git push --force", stage=None))
        self.assertEqual(self.stored(), [])
        for _ in range(2):
            decision, reason = self.decision(self.hook("git push --force"))
            self.assertEqual(decision, "deny")
            self.assertIn("recorded as deferred operation #1", reason)
        self.assertEqual(len(self.stored()), 1)

    def test_deferred_entry_runs_without_stage_variable(self):
        for event, status in (("PostToolUse", "done"), ("PostToolUseFailure", "failed")):
            with self.subTest(event):
                shutil.rmtree(self.store_dir, ignore_errors=True)
                self.assertEqual(self.decision(self.hook("git push --force"))[0], "deny")
                self.assert_destructive_ask(self.hook("git push --force", stage=None))
                self.assertEqual([e["status"] for e in self.stored()], ["deferred"])
                self.hook("git push --force", event=event, stage=None)
                self.assertEqual([e["status"] for e in self.stored()], [status])

    def test_unreadable_store(self):
        self.store_dir.mkdir(parents=True)
        (self.store_dir / f"{self.store_key()}.jsonl").mkdir()
        self.assert_destructive_ask(self.hook("git push --force", stage=None))
        decision, reason = self.decision(self.hook("git push --force"))
        self.assertEqual(decision, "deny")
        self.assertIn("deferred store unavailable; the command was not run", reason)


if __name__ == "__main__":
    unittest.main()
