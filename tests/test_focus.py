from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Callable
from unittest import mock

from tests.helpers import HOOKS, git_repo, hook_json, run_hook, temp_home
from tests.test_guard_errors import run_home_hook

sys.path.insert(0, str(HOOKS))
import _paths  # noqa: E402
from _paths import owner_path, request_rel  # noqa: E402

STAGE = {"HARNESS_STAGE_SESSION": "1"}
STAGE_DENIAL = (
    "{path} is not in the file list of this task. When the task needs this file, hand back needs_decision with one "
    "focus_requests item: path {path}, and why the task needs it as reason. {who} When the task does not need it, "
    "write one line in PARKED.md and go on."
)
STAGE_DECIDES = "The stage decides and resumes you."
PROTECTED = (
    "This is a protected file: the stage refuses it, and you finish without it. When the work cannot be finished "
    "without it, hand back blocked and name the file."
)
STAGE_DENIAL_ROWS = (
    ("src/other.py", "src/other.py", STAGE_DECIDES),
    ("tests/x.py", "tests/x.py", STAGE_DECIDES),
    (".github/x.yml", ".github/x.yml", PROTECTED),
    ("src/link.yml", ".github/x.yml", PROTECTED),
)
INPUT_DENIAL = (
    "The edit is refused: the guard could not read the tool input ({cause}). Try the edit once more. "
    "When it is refused again, hand back blocked with this text."
)
FOCUS_DENIAL = (
    "The edit is refused: the file list of this task cannot be read ({cause}). Hand back blocked with this text."
)
NOT_FILES = "files is not a list of strings"
NOT_WIDENED = "widened is not a list of objects with a string path"
UNREADABLE_FOCUS_ROWS = (
    ("{", "Expecting property name enclosed in double quotes: line 1 column 2 (char 1)"),
    ("[]", "the file is not a JSON object"),
    ('{"files": "src/a.py"}', NOT_FILES),
    ('{"files": [1]}', NOT_FILES),
    ('{"widened": ["x"]}', NOT_WIDENED),
    ('{"widened": [{"path": 1}]}', NOT_WIDENED),
)


def link(repo: Path, rel: str, target: str) -> None:
    """Make rel in repo a symbolic link to target."""
    (repo / rel).parent.mkdir(parents=True, exist_ok=True)
    (repo / rel).symlink_to(target)


def check_stage_denials(case: unittest.TestCase, repo: Path, denial: Callable[[str, dict | None], str]) -> None:
    """Assert who decides in each denial; denial returns the text for a write to a path, without the hook name."""
    link(repo, "src/link.yml", "../.github/x.yml")
    for rel, shown, who in STAGE_DENIAL_ROWS:
        with case.subTest(rel=rel):
            case.assertEqual(denial(rel, STAGE), STAGE_DENIAL.format(path=shown, who=who))
            text = denial(rel, None)
            case.assertIn(f"{shown} is outside the focus contract", text)
            case.assertIn("Only the user can widen the focus", text)


def check_unreadable_focus(case: unittest.TestCase, repo: Path, denial: Callable[[str, dict | None], str]) -> None:
    """Assert the denial of a write while the focus file of session A cannot be read."""
    for text, cause in UNREADABLE_FOCUS_ROWS:
        with case.subTest(text=text):
            (repo / ".claude" / "focus" / "A.json").write_text(text)
            case.assertEqual(denial("src/a.py", STAGE), FOCUS_DENIAL.format(cause=cause))
            case.assertEqual(denial("src/a.py", None),
                             f".claude/focus/A.json is unreadable ({cause}). Fix or delete it before editing.")


class FocusGuardTest(unittest.TestCase):
    def setUp(self):
        self.home = temp_home()
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        self.repo = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)
        git_repo(self.repo)
        focus_dir = self.repo / ".claude" / "focus"
        focus_dir.mkdir(parents=True)
        (focus_dir / "A.json").write_text(json.dumps(
            {"symptom": "s", "task": "t", "files": ["src/a.py"]}))

    def edit(self, session: str, rel: str, env: dict | None = None):
        payload = {
            "session_id": session,
            "cwd": str(self.repo),
            "tool_name": "Edit",
            "tool_input": {"file_path": str(self.repo / rel)},
        }
        return run_hook("focus_guard.py", payload, self.home, env=env)

    def denial(self, cp: subprocess.CompletedProcess) -> str:
        spec = hook_json(cp)["hookSpecificOutput"]
        self.assertEqual(spec["permissionDecision"], "deny")
        prefix = "focus_guard: "
        self.assertTrue(spec["permissionDecisionReason"].startswith(prefix), spec)
        return spec["permissionDecisionReason"][len(prefix):]

    def make_harness(self) -> None:
        (self.repo / "claude" / "tools").mkdir(parents=True)
        (self.repo / "claude" / "tools" / "guard_paths.py").touch()

    def test_focus_of_other_session_does_not_apply(self):
        cp = self.edit("B", "src/other.py")
        self.assertEqual(hook_json(cp), {})

    def test_edit_outside_focus_denied_names_session_file(self):
        self.assertIn(".claude/focus/A.json", self.denial(self.edit("A", "src/other.py")))

    def test_edit_inside_focus_passes(self):
        self.assertEqual(hook_json(self.edit("A", "src/a.py")), {})

    def test_cycle_workspace_always_allowed(self):
        self.assertEqual(hook_json(self.edit("A", ".superpowers/sdd/p/progress.md")), {})
        self.assertEqual(hook_json(self.edit("A", "docs/superpowers/findings/x.md")), {})

    def test_folder_entry_permits_files_under_it(self):
        focus = self.repo / ".claude" / "focus" / "A.json"
        focus.write_text(json.dumps({"symptom": "s", "task": "t", "files": ["src/a.py", "tests/fixtures/dir/", "tests/fixtures/copy_check/"]}))
        table = [
            ("tests/fixtures/dir/a.txt", True),
            ("tests/fixtures/dir/sub/b.txt", True),
            ("tests/fixtures/dir_other.py", False),
            ("src/a.py", True),
            ("tests/fixtures/copy_check/python/same_a.py.txt", True),
        ]
        for rel, allowed in table:
            with self.subTest(rel=rel):
                self.assertEqual(hook_json(self.edit("A", rel)) == {}, allowed)

    def test_request_rel_and_owner_path(self):
        link(self.repo, "src/link.yml", "../.github/x.yml")
        same = [
            ("src/a.py", False), ("tests/x.py", False), ("docs/limits.md", False), ("new/not_there.py", False),
            ("app/[id]/page.tsx", False), ("tests/a b.py", False), ("*.py", False),
            (".git/config", True), (".githooks/pre-commit", True), (".husky/x", True), (".hu\u017fky/x", True),
            (".github/x.yml", True), (".GITHUB/x.yml", True), (".claude/settings.json", True),
            (".Claude/agents/x.md", True), ("CLAUDE.md", True), ("sub/claude.md", True), (".mcp.json", True),
            (".MCP.json", True),
        ]
        rows = [(path, path, owner) for path, owner in same] + [
            ("./src/../src/a.py", "src/a.py", False),
            (str(self.repo / "src" / "a.py"), "src/a.py", False),
            ("src/link.yml", ".github/x.yml", True),
        ]
        for path, rel, owner in rows:
            with self.subTest(path=path):
                self.assertEqual(request_rel(str(self.repo), path), rel)
                self.assertIs(owner_path(str(self.repo), path), owner)

    def test_settings_behind_a_link_and_the_config_folder_are_protected(self):
        link(self.repo, ".claude/settings.json", "../config/s.json")
        for path, owner in (("config/s.json", True), ("Config/S.json", True), ("config/[s].json", False)):
            with self.subTest(path=path):
                self.assertIs(owner_path(str(self.repo), path), owner)
        home = self.home.resolve()
        with mock.patch.object(_paths, "HOME", str(home)):
            self.assertIs(owner_path(str(home / ".claude"), "agents/x.md"), True)

    def test_guard_files_are_protected_only_in_the_harness(self):
        rows = [("src/hooks/x.ts", True), ("claude/tools/report.py", True), ("claude/tools/task_accept.py", True),
                ("Claude/Tools/Stage.py", True), ("claude/tools/other.py", False)]
        for harness in (False, True):
            if harness:
                self.make_harness()
            for path, guard in rows:
                with self.subTest(path=path, harness=harness):
                    self.assertEqual(request_rel(str(self.repo), path), path)
                    self.assertIs(owner_path(str(self.repo), path), harness and guard)

    def test_request_rel_refuses_a_path_that_names_no_file_of_the_repository(self):
        link(self.repo, "src/out.py", "../../outside.py")
        rows = {
            "the path is empty": ("", "  "),
            "the path holds a control character": ("a\nb", "a\x00b"),
            "the path is outside the repository": ("../x.py", "/etc/hosts", "src/out.py"),
            "the path is a folder: name the files": ("src", "src/", "missing/", "."),
        }
        for cause, paths in rows.items():
            for path in paths:
                with self.subTest(path=path):
                    with self.assertRaises(ValueError) as caught:
                        request_rel(str(self.repo), path)
                    self.assertEqual(str(caught.exception), cause)

    def test_widened_entry_permits_only_its_literal_path(self):
        focus = self.repo / ".claude" / "focus" / "A.json"
        focus.write_text(json.dumps({"symptom": "s", "task": "t", "files": ["src/a.py"],
                                     "widened": [{"path": "*[/tests/]*", "reason": "r"},
                                                 {"path": "app/[id]/page.tsx", "reason": "r"},
                                                 {"path": "src/{b,c}?.py", "reason": "r"},
                                                 {"path": "tests/w.py", "reason": "r"}]}))
        for rel, allowed in (("tests/w.py", True), ("src/other.py", False), ("tests/other.py", False),
                             ("*[/tests/]*", True), ("app/[id]/page.tsx", True), ("app/i/page.tsx", False),
                             ("src/{b,c}?.py", True), ("src/b1.py", False)):
            with self.subTest(rel=rel):
                self.assertEqual(hook_json(self.edit("A", rel)) == {}, allowed)

    def test_stage_denial_says_who_decides(self):
        check_stage_denials(self, self.repo, lambda rel, env: self.denial(self.edit("A", rel, env)))

    def test_missing_tools_folder_makes_each_file_of_the_harness_protected(self):
        self.make_harness()
        shutil.rmtree(self.home / ".claude" / "tools")
        payload = {"session_id": "A", "cwd": str(self.repo), "tool_input": {"file_path": "src/other.py"}}
        self.assertEqual(self.denial(run_home_hook("focus_guard.py", payload, self.home, STAGE)),
                         STAGE_DENIAL.format(path="src/other.py", who=PROTECTED))

    def test_unreadable_focus_is_denied(self):
        check_unreadable_focus(self, self.repo, lambda rel, env: self.denial(self.edit("A", rel, env)))

    def test_unreadable_input_is_denied(self):
        rows = [
            ("not json", "Expecting value: line 1 column 1 (char 0)"),
            ("[]", "the input is not a JSON object"),
            ("{}", "tool_input is not an object"),
            ('{"tool_input": "x", "session_id": "A"}', "tool_input is not an object"),
            ('{"tool_input": {}, "session_id": "A"}', "tool_input holds no file path"),
            ('{"tool_input": {"file_path": 1}, "session_id": "A"}', "tool_input holds no file path"),
        ]
        for stdin, cause in rows:
            with self.subTest(stdin=stdin):
                self.assertEqual(self.denial(run_home_hook("focus_guard.py", stdin, self.home)),
                                 INPUT_DENIAL.format(cause=cause))
        no_session = {"cwd": str(self.repo), "tool_input": {"file_path": "src/other.py"}}
        self.assertEqual(hook_json(run_home_hook("focus_guard.py", no_session, self.home)), {})
        (self.home / ".claude" / "harness.off").touch()
        for stdin, _ in rows:
            with self.subTest(stdin=stdin, guards="off"):
                self.assertEqual(hook_json(run_home_hook("focus_guard.py", stdin, self.home)), {})

    def test_focus_guard_harness_off_passes(self):
        (self.home / ".claude" / "harness.off").touch()
        self.assertEqual(hook_json(self.edit("A", "src/other.py")), {})


if __name__ == "__main__":
    unittest.main()
