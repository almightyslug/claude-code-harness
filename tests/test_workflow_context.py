"""workflow_context points the main session to the rules file of its stage."""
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
from datetime import datetime
from pathlib import Path

from tests.helpers import GIT_ENV, HOOKS, REPO, git_repo, hook_json, run_hook, temp_home

STAGE_FILES = ("spec.md", "plan.md", "execution.md", "common.md")
W = "~/.claude/workflow/"
DAY = 86400
STAGE_MAP = {
    "brainstorming": ("spec.md",), "project-profile": ("spec.md",),
    "contract": ("spec.md",), "ux-spec-review": ("spec.md",),
    "writing-plans": ("plan.md", "common.md"),
    "subagent-driven-development": ("execution.md", "common.md"),
    "executing-plans": ("execution.md", "common.md"),
    "finishing-a-development-branch": ("execution.md", "common.md"),
}


def directive(*names):
    files = ", ".join(W + n for n in names)
    return (
        f"Read {files} in full now with the Read tool. "
        "They hold the development cycle rules for this stage."
    )


def skill(name, sid="s1", **extra):
    return {"hook_event_name": "PostToolUse", "tool_name": "Skill",
            "tool_input": {"skill": name}, "session_id": sid, **extra}


def typed(name, sid="s1"):
    return {"hook_event_name": "UserPromptExpansion", "command_name": name,
            "session_id": sid}


def start(source, sid="s1"):
    return {"hook_event_name": "SessionStart", "source": source, "session_id": sid}


def age(path, days):
    stamp = time.time() - days * DAY
    for root, dirs, files in os.walk(path):
        for name in dirs + files:
            os.utime(os.path.join(root, name), (stamp, stamp))
    os.utime(path, (stamp, stamp))


class WorkflowContextTest(unittest.TestCase):
    def setUp(self):
        self.home = temp_home()
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        folder = self.home / ".claude" / "workflow"
        folder.mkdir()
        for name in STAGE_FILES:
            (folder / name).write_text(name)
        self.root = self.home / ".claude" / "state" / "workflow-context"

    def context(self, payload):
        cp = run_hook("workflow_context.py", payload, self.home)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        out = hook_json(cp)
        if not out:
            return None
        spec = out["hookSpecificOutput"]
        self.assertEqual(spec["hookEventName"], payload["hook_event_name"])
        self.assertLess(len(spec["additionalContext"]), 10000)
        return spec["additionalContext"]

    def assert_sequence(self, events, expected):
        self.assertEqual([self.context(e) for e in events], expected)

    def test_skill_prefixed(self):
        self.assert_sequence([skill("superpowers:brainstorming")], [directive("spec.md")])

    def test_stage_map(self):
        for name, files in STAGE_MAP.items():
            with self.subTest(skill=name):
                self.assertEqual(
                    self.context(skill(name, sid="map-" + name)), directive(*files))

    def test_shipped_workflow_folder(self):
        folder = self.home / ".claude" / "workflow"
        shutil.rmtree(folder)
        shutil.copytree(REPO / "claude" / "workflow", folder)
        for name, files in STAGE_MAP.items():
            with self.subTest(skill=name):
                self.assertEqual(
                    self.context(skill(name, sid="shipped-" + name)), directive(*files))

    def test_same_stage_twice(self):
        self.assert_sequence(
            [skill("contract"), skill("project-profile")], [directive("spec.md"), None])

    def test_next_stage(self):
        self.assert_sequence(
            [skill("brainstorming"), skill("writing-plans"),
             skill("subagent-driven-development")],
            [directive("spec.md"), directive("plan.md", "common.md"),
             directive("execution.md")])

    def test_non_pipeline(self):
        self.assert_sequence([skill("refine")], [None])

    def test_typed(self):
        self.assert_sequence(
            [typed("/brainstorming"), typed("/refine")], [directive("spec.md"), None])

    def test_subagent_event(self):
        self.assert_sequence([skill("executing-plans", agent_id="a1")], [None])
        self.assertFalse(self.root.exists())
        self.assert_sequence(
            [skill("executing-plans")], [directive("execution.md", "common.md")])

    def test_compact_two_stages(self):
        self.assert_sequence(
            [skill("brainstorming"), skill("writing-plans"), start("compact")],
            [directive("spec.md"), directive("plan.md", "common.md"),
             directive("spec.md", "plan.md", "common.md")])

    def test_compact_without_markers(self):
        self.assert_sequence([start("compact")], [None])

    def test_clear(self):
        self.assert_sequence(
            [skill("brainstorming"), start("clear"), skill("brainstorming")],
            [directive("spec.md"), None, directive("spec.md")])

    def test_old_markers(self):
        self.context(skill("brainstorming", sid="other"))
        self.context(skill("brainstorming", sid="mine"))
        age(self.root / "other", 8)
        age(self.root / "mine", 8)
        self.assertIsNone(self.context(start("startup", sid="mine")))
        self.assertFalse((self.root / "other").exists())
        self.assertTrue((self.root / "mine").exists())
        self.assertEqual(self.context(start("compact", sid="mine")), directive("spec.md"))

    def test_refresh(self):
        self.context(skill("brainstorming", sid="a"))
        age(self.root / "a", 8)
        self.assertEqual(
            self.context(skill("writing-plans", sid="a")), directive("plan.md", "common.md"))
        self.context(start("startup", sid="b"))
        self.assertTrue((self.root / "a").exists())
        self.assertEqual(self.context(start("compact", sid="a")),
                         directive("spec.md", "plan.md", "common.md"))

    def test_bad_session_id(self):
        outside = self.home / ".claude" / "state" / "keep"
        outside.mkdir(parents=True)
        for sid in ("..", ".", "a/b", ""):
            for payload in (start("clear", sid), skill("brainstorming", sid),
                            start("compact", sid)):
                with self.subTest(sid=sid, event=payload["hook_event_name"]):
                    self.assertIsNone(self.context(payload))
        self.assertTrue(outside.exists())
        self.assertFalse(self.root.exists())

    def test_missing_file(self):
        (self.home / ".claude" / "workflow" / "spec.md").unlink()
        self.assert_sequence([skill("brainstorming")], [None])

    def test_bad_input(self):
        for raw in ("", "not json"):
            with self.subTest(raw=raw):
                cp = subprocess.run(
                    [sys.executable, str(HOOKS / "workflow_context.py")], input=raw,
                    capture_output=True, text=True,
                    env={**os.environ, "HOME": str(self.home)})
                self.assertEqual((cp.returncode, cp.stdout), (0, ""))

    def test_kill_switch(self):
        (self.home / ".claude" / "harness.off").write_text("")
        self.assert_sequence([skill("brainstorming")], [None])


def repo_key_of(root):
    return re.sub(r"[^A-Za-z0-9]", "-", root).strip("-")


class CycleStartMarkTest(unittest.TestCase):
    def setUp(self):
        self.home = temp_home()
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        workflow = self.home / ".claude" / "workflow"
        workflow.mkdir()
        (workflow / "spec.md").write_text("spec")
        self.open_dir = self.home / ".claude" / "state" / "cycles" / "open"
        plain = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, plain, ignore_errors=True)
        self.repo = git_repo(plain)
        self.root = os.path.realpath(self.repo)

    def fire(self, payload, cwd):
        return run_hook("workflow_context.py", {**payload, "cwd": str(cwd)}, self.home)

    def marks(self):
        return sorted(self.open_dir.glob("*.json")) if self.open_dir.exists() else []

    def test_first_start(self):
        cp = self.fire(skill("superpowers:brainstorming", "sess-1"), self.repo)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        [mark] = self.marks()
        data = json.loads(mark.read_text())
        self.assertEqual(mark.name, repo_key_of(self.root) + ".json")
        self.assertEqual(data["repo"], self.root)
        self.assertEqual(data["session"], "sess-1")
        self.assertRegex(data["start"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        datetime.strptime(data["start"], "%Y-%m-%dT%H:%M:%SZ")

    def test_typed_start(self):
        self.fire(typed("/brainstorming"), self.repo)
        self.assertEqual(len(self.marks()), 1)

    def test_second_start_keeps_mark(self):
        self.fire(skill("brainstorming", "first"), self.repo)
        [mark] = self.marks()
        before = mark.read_text()
        self.fire(skill("brainstorming", "second"), self.repo)
        self.assertEqual(mark.read_text(), before)

    def test_subagent(self):
        self.fire(skill("brainstorming", agent_id="a1"), self.repo)
        self.assertEqual(self.marks(), [])

    def test_outside_git(self):
        plain = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, plain, ignore_errors=True)
        cp = self.fire(skill("brainstorming"), plain)
        self.assertEqual(cp.returncode, 0)
        self.assertEqual(self.marks(), [])
        self.assertIn(directive("spec.md"), cp.stdout)

    def test_worktree(self):
        tree = Path(tempfile.mkdtemp()) / "wt"
        self.addCleanup(shutil.rmtree, tree.parent, ignore_errors=True)
        subprocess.run(["git", "worktree", "add", "-q", str(tree), "-b", "side"],
                       cwd=self.repo, env={**os.environ, **GIT_ENV},
                       check=True, capture_output=True)
        self.fire(skill("brainstorming"), tree)
        [mark] = self.marks()
        self.assertEqual(mark.name, repo_key_of(self.root) + ".json")
        self.assertEqual(json.loads(mark.read_text())["repo"], self.root)

    def test_other_skill(self):
        self.fire(skill("writing-plans"), self.repo)
        self.assertEqual(self.marks(), [])

    def test_repo_key(self):
        sys.path.insert(0, str(HOOKS))
        self.addCleanup(sys.path.remove, str(HOOKS))
        from _paths import repo_key
        self.assertEqual(repo_key("/Users/a/_x/.y"), "Users-a--x--y")

    def test_state_blocked(self):
        state = self.home / ".claude" / "state"
        state.mkdir()
        (state / "cycles").write_text("")
        cp = self.fire(skill("brainstorming"), self.repo)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(self.marks(), [])
        out = json.loads(cp.stdout)["hookSpecificOutput"]["additionalContext"]
        self.assertEqual(out, directive("spec.md"))


if __name__ == "__main__":
    unittest.main()
