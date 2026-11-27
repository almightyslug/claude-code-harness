"""An approval for a guard file of the harness holds for that one file."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path

from tests.helpers import git_repo, hook_json, run_hook, temp_home

GUARD_TEXT = (
    "this edits a guard of the harness ({path}). "
    "Approving allows edits of this one file for the rest of this session."
)
REPEAT_TEXT = (
    "the approval prompt for {path} was shown less than 2 minutes ago. "
    "If the prompt is still open, wait for the owner's answer; "
    "if the owner declined it, retry after 2 minutes."
)
SEPARATE_TEXT = "Guard files of the harness (~/.claude/hooks/, settings files) ask separately."
FOLDER_TEXT = "this edits the guard folder {path} of the harness. Approving allows this one command."


def write_grant(home: Path, session: str) -> None:
    folder = home / ".claude" / "state" / "stage-grants"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / session).touch()


class ConfigGateGuardTest(unittest.TestCase):
    """Temp home, git repo without a focus contract, session S, Write payloads to config_gate.py."""

    def setUp(self):
        self.home = temp_home()
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        self.repo = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)
        git_repo(self.repo)
        self.hooks = self.home / ".claude" / "hooks"

    def call(self, event: str, path: Path, session: str = "S") -> dict:
        payload = {
            "hook_event_name": event,
            "session_id": session,
            "cwd": str(self.repo),
            "tool_name": "Write",
            "tool_input": {"file_path": str(path)},
        }
        return hook_json(run_hook("config_gate.py", payload, self.home))

    def assert_decision(self, out: dict, kind: str, reason: str) -> None:
        spec = out["hookSpecificOutput"]
        self.assertEqual(spec["permissionDecision"], kind)
        self.assertEqual(spec["permissionDecisionReason"], "config_gate: " + reason)

    def test_guard_file_asks_per_file(self):
        target = self.hooks / "a.py"
        self.assert_decision(
            self.call("PreToolUse", target), "ask", GUARD_TEXT.format(path="~/.claude/hooks/a.py"))
        self.call("PostToolUse", target)
        self.assertEqual(self.call("PreToolUse", target), {})
        self.assert_decision(
            self.call("PreToolUse", self.hooks / "b.py"), "ask",
            GUARD_TEXT.format(path="~/.claude/hooks/b.py"))

    def test_each_settings_file_is_a_guard(self):
        ordinary = self.home / ".claude" / "skills" / "x.md"
        self.call("PreToolUse", ordinary)
        self.call("PostToolUse", ordinary)
        rows = [
            (self.home / ".claude" / "settings.json", "~/.claude/settings.json"),
            (self.home / ".claude" / "settings.local.json", "~/.claude/settings.local.json"),
            (self.repo / ".claude" / "settings.json", ".claude/settings.json"),
            (self.repo / ".claude" / "settings.local.json", ".claude/settings.local.json"),
        ]
        for target, shown in rows:
            with self.subTest(target=shown):
                self.assert_decision(self.call("PreToolUse", target), "ask", GUARD_TEXT.format(path=shown))

    def test_guard_approval_writes_no_session_mark(self):
        self.call("PostToolUse", self.hooks / "a.py")
        out = self.call("PreToolUse", self.home / ".claude" / "skills" / "x.md")
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "ask")

    def test_ordinary_prompt_names_guard_files(self):
        out = self.call("PreToolUse", self.home / ".claude" / "skills" / "x.md")
        self.assertTrue(out["hookSpecificOutput"]["permissionDecisionReason"].endswith(" " + SEPARATE_TEXT))

    def test_parallel_edit_denied(self):
        target = self.hooks / "a.py"
        self.assertEqual(self.call("PreToolUse", target)["hookSpecificOutput"]["permissionDecision"], "ask")
        self.assert_decision(
            self.call("PreToolUse", target), "deny", REPEAT_TEXT.format(path="~/.claude/hooks/a.py"))

    def test_stale_prompt_mark_replaced(self):
        target = self.hooks / "a.py"
        self.call("PreToolUse", target)
        [mark] = (self.home / ".claude" / "state" / "config-gate").glob("*.prompt")
        old = time.time() - 121
        os.utime(mark, (old, old))
        self.assertEqual(self.call("PreToolUse", target)["hookSpecificOutput"]["permissionDecision"], "ask")

    def test_failure_clears_prompt_mark(self):
        target = self.hooks / "a.py"
        self.call("PreToolUse", target)
        self.assertEqual(self.call("PostToolUseFailure", target), {})
        self.assertEqual(self.call("PreToolUse", target)["hookSpecificOutput"]["permissionDecision"], "ask")

    def test_mark_bound_to_real_path(self):
        (self.hooks / "a.py").write_text("a")
        (self.hooks / "b.py").write_text("b")
        link = self.hooks / "cur"
        link.symlink_to("a.py")
        self.call("PreToolUse", link)
        self.call("PostToolUse", link)
        link.unlink()
        link.symlink_to("b.py")
        self.assert_decision(
            self.call("PreToolUse", link), "ask", GUARD_TEXT.format(path="~/.claude/hooks/b.py"))

    def test_grant_passes_guard_file(self):
        write_grant(self.home, "S")
        self.assertEqual(self.call("PreToolUse", self.hooks / "a.py"), {})


class BashGuardGuardTest(unittest.TestCase):
    """Temp home, git repo, TMPDIR in a temp folder; session A has a focus contract for src/a.py,
    sessions B and C have none."""

    def setUp(self):
        self.home = temp_home()
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        self.repo = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)
        self.tmpdir = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmpdir, ignore_errors=True)
        git_repo(self.repo)
        focus_dir = self.repo / ".claude" / "focus"
        focus_dir.mkdir(parents=True)
        (focus_dir / "A.json").write_text(json.dumps(
            {"symptom": "s", "task": "t", "files": ["src/a.py"]}))

    def call(self, command: str, event: str = "PreToolUse", session: str = "A") -> dict:
        payload = {
            "hook_event_name": event,
            "session_id": session,
            "cwd": str(self.repo),
            "tool_name": "Bash",
            "tool_input": {"command": command},
        }
        # The repo lives under the default TMPDIR, which the guard treats as a safe location.
        cp = run_hook("bash_guard.py", payload, self.home, env={"TMPDIR": str(self.tmpdir)})
        return hook_json(cp)

    def assert_decision(self, out: dict, kind: str, reason: str) -> None:
        spec = out["hookSpecificOutput"]
        self.assertEqual(spec["permissionDecision"], kind)
        self.assertEqual(spec["permissionDecisionReason"], "bash_guard: " + reason)

    def test_bash_guard_file_asks_per_file(self):
        command = "echo x > ~/.claude/hooks/a.py"
        self.assert_decision(self.call(command), "ask", GUARD_TEXT.format(path="~/.claude/hooks/a.py"))
        self.call(command, event="PostToolUse")
        self.assertEqual(self.call(command), {})
        self.assert_decision(
            self.call("echo x > ~/.claude/hooks/b.py"), "ask", GUARD_TEXT.format(path="~/.claude/hooks/b.py"))

    def test_joined_prompt(self):
        command = "echo x > ~/.claude/hooks/a.py; echo y > ~/.claude/settings.json; echo z > ~/.claude/skills/n.md"
        self.assert_decision(self.call(command), "ask", (
            "this edits a guard of the harness (~/.claude/hooks/a.py).\n"
            "this edits a guard of the harness (~/.claude/settings.json).\n"
            "this command writes agent configuration (.claude/skills/n.md).\n"
            "Approving allows, for the rest of this session: edits of ~/.claude/hooks/a.py, "
            "~/.claude/settings.json; and every other edit of agent configuration in this project."
        ))
        self.call(command, event="PostToolUse")
        self.assertEqual(self.call("echo x > ~/.claude/hooks/a.py"), {})
        self.assertEqual(self.call("echo x > ~/.claude/skills/m.md"), {})
        self.assert_decision(
            self.call("echo x > ~/.claude/hooks/c.py"), "ask", GUARD_TEXT.format(path="~/.claude/hooks/c.py"))

    def test_bash_parallel_edit_denied(self):
        command = "echo x > ~/.claude/hooks/a.py"
        self.assertEqual(self.call(command)["hookSpecificOutput"]["permissionDecision"], "ask")
        self.assert_decision(self.call(command), "deny", REPEAT_TEXT.format(path="~/.claude/hooks/a.py"))

    def test_bash_grant_passes_guard_file(self):
        write_grant(self.home, "A")
        self.assertEqual(self.call("echo x > ~/.claude/hooks/a.py"), {})

    def test_bash_failure_clears_prompt_mark(self):
        command = "echo x > ~/.claude/hooks/a.py"
        self.assertEqual(self.call(command)["hookSpecificOutput"]["permissionDecision"], "ask")
        self.assert_decision(self.call(command), "deny", REPEAT_TEXT.format(path="~/.claude/hooks/a.py"))
        self.call(command, event="PostToolUseFailure")
        self.assertEqual(self.call(command)["hookSpecificOutput"]["permissionDecision"], "ask")

    def test_copy_into_project_root_passes(self):
        self.assertEqual(self.call("cp /tmp/x .", session="B"), {})
        self.assertEqual(self.call("mv /tmp/x .", session="B"), {})
        self.assert_decision(
            self.call("cp /tmp/settings.json .claude/", session="B"), "ask",
            GUARD_TEXT.format(path=".claude/settings.json"))
        command = "cp /tmp/x.py ~/.claude/hooks/"
        self.assert_decision(
            self.call(command, session="B"), "ask", GUARD_TEXT.format(path="~/.claude/hooks/x.py"))
        self.call(command, event="PostToolUse", session="B")
        self.assertEqual(self.call(command, session="B"), {})

    def test_folder_guard_asks_every_run(self):
        reason = FOLDER_TEXT.format(path="~/.claude/hooks")
        command = "mv ~/.claude/hooks /tmp/old-hooks"
        self.assert_decision(self.call(command, session="B"), "ask", reason)
        self.call(command, event="PostToolUse", session="B")
        for row in (command, "chmod -R 000 ~/.claude/hooks", "cp -R /tmp/src/ ~/.claude/hooks"):
            with self.subTest(command=row):
                self.assert_decision(self.call(row, session="B"), "ask", reason)

    def test_pattern_guard_targets(self):
        self.call("echo z > ~/.claude/skills/n.md", event="PostToolUse", session="C")
        for session in ("B", "C"):
            with self.subTest(session=session):
                self.assert_decision(
                    self.call("cp /tmp/kx/settings.jso? ~/.claude/", session=session), "ask",
                    GUARD_TEXT.format(path="~/.claude/settings.json"))
                self.assert_decision(
                    self.call("touch ~/.claude/hooks/*.py", session=session), "ask",
                    FOLDER_TEXT.format(path="~/.claude/hooks"))

    def test_unresolved_target_keeps_session_mark(self):
        ordinary = "echo x > ~/.claude/skills/n.md"
        self.call(ordinary)
        self.call(ordinary, event="PostToolUse")
        self.assertEqual(self.call("python3 -c \"open(p, 'w')\" ~/.claude/x"), {})


if __name__ == "__main__":
    unittest.main()
