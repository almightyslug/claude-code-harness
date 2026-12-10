from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.helpers import git_repo, hook_json, run_hook, temp_home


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

    def edit(self, session: str, rel: str):
        payload = {
            "session_id": session,
            "cwd": str(self.repo),
            "tool_name": "Edit",
            "tool_input": {"file_path": str(self.repo / rel)},
        }
        return run_hook("focus_guard.py", payload, self.home)

    def test_focus_of_other_session_does_not_apply(self):
        cp = self.edit("B", "src/other.py")
        self.assertEqual(hook_json(cp), {})

    def test_edit_outside_focus_denied_names_session_file(self):
        out = hook_json(self.edit("A", "src/other.py"))["hookSpecificOutput"]
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertIn(".claude/focus/A.json", out["permissionDecisionReason"])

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

    def test_focus_guard_harness_off_passes(self):
        (self.home / ".claude" / "harness.off").touch()
        self.assertEqual(hook_json(self.edit("A", "src/other.py")), {})


if __name__ == "__main__":
    unittest.main()
