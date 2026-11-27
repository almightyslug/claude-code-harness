from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.helpers import GIT_ENV, git_repo, hook_json, run_hook, temp_home


FLAG = "--grant-" + "config"
FLAG_SPLIT = "--grant-con" + "''fig"
FLAG_SPLIT_DOUBLE = "--grant-con" + '""fig'


def grant_reason(stage: str) -> str:
    return (
        f"bash_guard: this starts the {stage} stage with the right to edit agent configuration "
        "(~/.claude, .claude/, CLAUDE.md) until the stage ends, because the plan edits such files. "
        "Declining starts nothing."
    )


def resume_reason(stage: str) -> str:
    return (
        f"bash_guard: this continues the {stage} stage with the right to edit agent configuration "
        "(~/.claude, .claude/, CLAUDE.md) until the stage ends, because the plan edits such files. "
        "Declining starts nothing."
    )


NO_FORM_REASON = (
    f"bash_guard: this command holds {FLAG}, the flag that gives a stage session the right to edit "
    "agent configuration (~/.claude, .claude/, CLAUDE.md). Declining runs nothing."
)


class BashGuardGrantTest(unittest.TestCase):
    def setUp(self):
        self.home = temp_home()
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        self.repo = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)
        git_repo(self.repo)

    def call(self, command: str, event: str = "PreToolUse", cwd: Path | None = None) -> dict:
        payload = {
            "hook_event_name": event,
            "session_id": "A",
            "cwd": str(cwd or self.repo),
            "tool_name": "Bash",
            "tool_input": {"command": command},
        }
        return hook_json(run_hook("bash_guard.py", payload, self.home))

    def assert_ask(self, out: dict, reason: str) -> None:
        spec = out["hookSpecificOutput"]
        self.assertEqual(spec["permissionDecision"], "ask")
        self.assertEqual(spec["permissionDecisionReason"], reason)

    def test_grant_flag_asks(self):
        f = FLAG
        rows = [
            (f"python3 ~/.claude/tools/stage.py start execution --plan p.md {f}", grant_reason("execution")),
            (f"cd /tmp && python3 /h/.claude/tools/stage.py start final-review --plan p.md {f}", grant_reason("final-review")),
            (f"python3 ~/.claude/tools/stage.py resume final-review --plan p.md {f}", resume_reason("final-review")),
            (f'python3 "/h/.claude/tools/stage.py" resume execution --plan p.md {f}', resume_reason("execution")),
            (f'python3 ~/.claude/tools/stage.py resume execution --plan "$PLAN" {f}', resume_reason("execution")),
            (f'python3 "$TOOLS/stage.py" resume plan --spec s.md {f}', resume_reason("plan")),
            (f'python3 "$STAGE" resume execution --plan p.md {f}', NO_FORM_REASON),
            (f"python3 ~/.claude/tools/stag*.py resume execution --plan p.md {f}", NO_FORM_REASON),
            (f"python3 stage.py {f}", NO_FORM_REASON),
            (f"echo {f}", NO_FORM_REASON),
            (f"grep -rn -- {f} docs", NO_FORM_REASON),
            (f'bash -c "stage.py start plan --spec s.md {f}"', grant_reason("plan")),
            (f"python3 ~/.claude/tools/stage.py resume plan --spec s.md {FLAG_SPLIT}", resume_reason("plan")),
            (f'bash -c "python3 stage.py resume execution --plan p.md {FLAG_SPLIT}"', resume_reason("execution")),
            (f"python3 x.py {FLAG_SPLIT_DOUBLE}=1", NO_FORM_REASON),
            ("F=--grant-con; python3 stage.py resume plan --spec s.md ${F}" + "fig", resume_reason("plan")),
        ]
        for command, reason in rows:
            with self.subTest(command=command):
                self.assert_ask(self.call(command), reason)

    def test_grant_start_asks_with_session_marker(self):
        marker_dir = self.home / ".claude" / "state" / "config-gate"
        self.call(f"touch {self.home}/.claude/x", event="PostToolUse")
        self.assertTrue(any(marker_dir.iterdir()))
        self.assert_ask(
            self.call(f"python3 ~/.claude/tools/stage.py start execution --plan p.md {FLAG}"),
            grant_reason("execution"),
        )

    def test_commands_without_the_flag_pass(self):
        for command in (
            "python3 ~/.claude/tools/stage.py start execution --plan p.md",
            "python3 ~/.claude/tools/stage.py show",
            "echo --grant-conf",
            "echo grant-config",
        ):
            with self.subTest(command=command):
                self.assertEqual(self.call(command), {})

    def test_commit_gate_denial_wins_over_grant_ask(self):
        command = f'git commit -m "Add parser — fast" # stage.py {FLAG}'
        spec = self.call(command)["hookSpecificOutput"]
        self.assertEqual(spec["permissionDecision"], "deny")
        self.assertIn("commit-message:1: long-dash", spec["permissionDecisionReason"])

    def test_focus_denial_wins_over_grant_ask(self):
        focus_dir = self.repo / ".claude" / "focus"
        focus_dir.mkdir(parents=True)
        (focus_dir / "A.json").write_text(json.dumps({"symptom": "s", "task": "t", "files": ["src/a.py"]}))
        spec = self.call(f"touch src/other.py # stage.py {FLAG}")["hookSpecificOutput"]
        self.assertEqual(spec["permissionDecision"], "deny")
        self.assertIn("outside the focus contract", spec["permissionDecisionReason"])

    def test_marker_from_repo_covers_bash_write_from_worktree(self):
        folder = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        work = folder / "W"
        subprocess.run(
            ["git", "worktree", "add", "-q", str(work)],
            cwd=self.repo, env={**os.environ, **GIT_ENV}, check=True,
        )
        command = f"touch {self.home}/.claude/x"
        self.call(command, event="PostToolUse")
        self.assertEqual(self.call(command, cwd=work), {})


if __name__ == "__main__":
    unittest.main()
