from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

from tests.helpers import HOOKS, HookCase, hook_json, run_hook

sys.path.insert(0, str(HOOKS))
from _paths import owner_path, request_rel  # noqa: E402

STAGE = {"HARNESS_STAGE_SESSION": "1"}


def link(repo: Path, rel: str, target: str) -> None:
    """Make rel in repo a symbolic link to target."""
    (repo / rel).parent.mkdir(parents=True, exist_ok=True)
    (repo / rel).symlink_to(target)


class FocusGuardTest(HookCase):
    def setUp(self):
        super().setUp()
        self.focus = self.repo / ".claude" / "focus" / "A.json"
        self.focus.parent.mkdir(parents=True)
        self.set_focus(["src/a.py"])

    def set_focus(self, files: list[str], **fields) -> None:
        self.focus.write_text(json.dumps({"symptom": "s", "task": "t", "files": files, **fields}))

    def edit(self, session: str, rel: str, env: dict | None = None) -> dict:
        payload = {
            "session_id": session,
            "cwd": str(self.repo),
            "tool_name": "Edit",
            "tool_input": {"file_path": str(self.repo / rel)},
        }
        return hook_json(run_hook("focus_guard.py", payload, self.home, env=env))

    def denial(self, out: dict) -> str:
        spec = out["hookSpecificOutput"]
        self.assertEqual(spec["permissionDecision"], "deny")
        prefix = "focus_guard: "
        self.assertTrue(spec["permissionDecisionReason"].startswith(prefix), spec)
        return spec["permissionDecisionReason"][len(prefix):]

    def test_focus_of_other_session_does_not_apply(self):
        self.assertEqual(self.edit("B", "src/other.py"), {})

    def test_edit_outside_focus_denied_names_session_file(self):
        self.assertIn(".claude/focus/A.json", self.denial(self.edit("A", "src/other.py")))

    def test_cycle_workspace_always_allowed(self):
        self.assertEqual(self.edit("A", ".superpowers/sdd/p/progress.md"), {})
        self.assertEqual(self.edit("A", "docs/superpowers/findings/x.md"), {})

    def test_folder_entry_permits_files_under_it(self):
        self.set_focus(["src/a.py", "tests/fixtures/dir/"])
        for rel, allowed in (("tests/fixtures/dir/sub/b.txt", True), ("tests/fixtures/dir_other.py", False),
                             ("src/a.py", True)):
            with self.subTest(rel=rel):
                self.assertEqual(self.edit("A", rel) == {}, allowed)

    def test_request_rel_and_owner_path(self):
        link(self.repo, "src/link.yml", "../.github/x.yml")
        rows = [
            ("src/a.py", "src/a.py", False),
            (".github/x.yml", ".github/x.yml", True),
            (".GITHUB/x.yml", ".GITHUB/x.yml", True),
            ("CLAUDE.md", "CLAUDE.md", True),
            (".mcp.json", ".mcp.json", True),
            ("src/link.yml", ".github/x.yml", True),
        ]
        for path, rel, owner in rows:
            with self.subTest(path=path):
                self.assertEqual(request_rel(str(self.repo), path), rel)
                self.assertIs(owner_path(str(self.repo), path), owner)
        link(self.repo, "src/out.py", "../../outside.py")
        with self.assertRaisesRegex(ValueError, "^the path is outside the repository$"):
            request_rel(str(self.repo), "src/out.py")

    def test_guard_files_are_protected_only_in_the_harness(self):
        root = str(self.repo)
        self.assertIs(owner_path(root, "claude/tools/report.py"), False)
        tools = self.repo / "claude" / "tools"
        tools.mkdir(parents=True)
        (tools / "guard_paths.py").touch()
        self.assertIs(owner_path(root, "claude/tools/report.py"), True)
        self.assertIs(owner_path(root, "claude/tools/other.py"), False)

    def test_widened_entry_permits_only_its_literal_path(self):
        self.set_focus(["src/a.py"], widened=[{"path": "*[/tests/]*", "reason": "r"},
                                              {"path": "tests/w.py", "reason": "r"}])
        for rel, allowed in (("tests/w.py", True), ("tests/other.py", False)):
            with self.subTest(rel=rel):
                self.assertEqual(self.edit("A", rel) == {}, allowed)

    def test_unreadable_focus_or_input_is_denied(self):
        self.focus.write_text("{")
        self.assertIn("the file list of this task cannot be read", self.denial(self.edit("A", "src/a.py", STAGE)))
        no_path = hook_json(run_hook("focus_guard.py", {}, self.home))
        self.assertIn("could not read the tool input", self.denial(no_path))


if __name__ == "__main__":
    unittest.main()
