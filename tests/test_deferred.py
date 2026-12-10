from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from tests.helpers import GIT_ENV, HOOKS, TOOLS, git_repo, hook_json, run_hook, temp_home

REMINDER = (
    "Waiting for a decision: {n} deferred operations. "
    "List: python3 ~/.claude/tools/deferred.py list"
)
DESTRUCTIVE_HEAD = "bash_guard: destructive command (git-force-push). "
DESTRUCTIVE_TAIL = " Approve to run it now."


class DeferredTest(unittest.TestCase):
    def setUp(self):
        self.home = temp_home()
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        self.repo = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)
        self.tmpdir = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmpdir, ignore_errors=True)
        git_repo(self.repo)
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

    def store_key(self, repo: Path | None = None) -> str:
        return re.sub(r"[^A-Za-z0-9]", "-", str(repo or self.repo)).strip("-")

    def temp_folder(self) -> Path:
        folder = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        return folder

    def assert_destructive_ask(self, out: dict, head: str = DESTRUCTIVE_HEAD) -> None:
        decision, reason = self.decision(out)
        self.assertEqual(decision, "ask")
        self.assertTrue(reason.startswith(head), reason)
        self.assertTrue(reason.endswith(DESTRUCTIVE_TAIL), reason)
        self.assertNotIn("deferred operation", reason)

    def lock_dir(self) -> Path:
        self.store_dir.mkdir(parents=True, exist_ok=True)
        return self.store_dir / f"{self.store_key()}.jsonl.lock"

    def test_class3_is_recorded_and_denied(self):
        decision, reason = self.decision(self.hook("git push --force"))
        self.assertEqual(decision, "deny")
        self.assertIn("#1", reason)
        self.assertIn("do not retry", reason)
        [entry] = self.stored()
        self.assertEqual((entry["id"], entry["status"], entry["rule"]), (1, "deferred", "git-force-push"))
        self.assertEqual((entry["cwd"], entry["command"], entry["session_id"]),
                         (str(self.repo), "git push --force", "A"))

    def test_same_command_names_existing_id(self):
        self.hook("git push --force")
        decision, reason = self.decision(self.hook("rtk git push --force"))
        self.assertEqual(decision, "deny")
        self.assertIn("#1", reason)
        self.assertEqual(len(self.stored()), 1)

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

    def test_post_tool_use_marks_done_after_rtk_rewrite(self):
        self.hook("git push --force")
        self.tool("release", "1")
        self.assertEqual(self.decision(self.hook("rtk git push --force"))[0], "ask")
        self.hook("rtk git push --force", event="PostToolUse")
        self.assertEqual([e["status"] for e in self.stored()], ["done"])

    def test_post_tool_use_failure_marks_failed(self):
        self.hook("git push --force")
        self.tool("release", "1")
        self.hook("git push --force", event="PostToolUseFailure")
        self.assertEqual([e["status"] for e in self.stored()], ["failed"])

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

    def test_store_error_after_class3_denies(self):
        self.lock_dir().mkdir()
        decision, reason = self.decision(self.hook("git push --force"))
        self.assertEqual(decision, "deny")
        self.assertIn("deferred store unavailable; the command was not run", reason)
        self.assertEqual(self.stored(), [])

    def test_stale_lock_is_broken(self):
        lock = self.lock_dir()
        lock.mkdir()
        old = time.time() - 60
        os.utime(lock, (old, old))
        decision, reason = self.decision(self.hook("git push --force"))
        self.assertEqual(decision, "deny")
        self.assertIn("#1", reason)
        self.assertFalse(lock.exists())

    def test_prompt_condition(self):
        other_repo = self.temp_folder()
        git_repo(other_repo)
        no_repo = self.temp_folder()
        rows = [
            ("absent", None, {}, self.repo, None),
            ("absent, parent has the variable", None, {"HARNESS_STAGE_SESSION": "outer"}, self.repo, None),
            ("empty", "", {}, self.repo, None),
            ("set, inside the repo", "stage-A", {}, self.repo, self.store_key()),
            ("set, other repo", "stage-A", {}, other_repo, self.store_key(other_repo)),
            ("set, no repo", "stage-A", {}, no_repo, "no-repo"),
        ]
        for name, stage, parent, cwd, key in rows:
            with self.subTest(name), mock.patch.dict(os.environ, parent):
                shutil.rmtree(self.store_dir, ignore_errors=True)
                for _ in range(2):
                    out = self.hook("git push --force", cwd=cwd, stage=stage)
                    if key is None:
                        self.assert_destructive_ask(out)
                    else:
                        decision, reason = self.decision(out)
                        self.assertEqual(decision, "deny")
                        self.assertIn("recorded as deferred operation #1", reason)
                if key is None:
                    self.assertEqual(list(self.store_dir.glob("*.jsonl")), [])
                else:
                    self.assertEqual([p.name for p in self.store_dir.glob("*.jsonl")], [f"{key}.jsonl"])
                    self.assertEqual(len(self.stored()), 1)

    def test_deferred_entry_runs_without_stage_variable(self):
        pkg = self.repo / "pkg"
        pkg.mkdir()
        force = "git push --force"
        rm_head = DESTRUCTIVE_HEAD.replace("git-force-push", "terraform-destroy")
        rows = [
            ("success", force, self.repo, force, DESTRUCTIVE_HEAD, "PostToolUse", "done"),
            ("failure", force, self.repo, force, DESTRUCTIVE_HEAD, "PostToolUseFailure", "failed"),
            ("replay line from a subfolder", "terraform destroy", pkg, None, rm_head, "PostToolUse", "done"),
            ("rtk rewrite", force, self.repo, "rtk git push --force", DESTRUCTIVE_HEAD, "PostToolUse", "done"),
        ]
        for name, recorded, record_cwd, run, head, event, status in rows:
            with self.subTest(name):
                shutil.rmtree(self.store_dir, ignore_errors=True)
                self.assertEqual(self.decision(self.hook(recorded, cwd=record_cwd))[0], "deny")
                run = run or self.tool("list").stdout.strip().split(": ", 1)[1]
                self.assert_destructive_ask(self.hook(run, stage=None), head)
                self.assertEqual([e["status"] for e in self.stored()], ["deferred"])
                self.hook(run, event=event, stage=None)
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
