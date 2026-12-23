"""Tests of the guard path rule."""
from __future__ import annotations

import sys
import unittest

from tests.helpers import TOOLS

sys.path.insert(0, str(TOOLS))
from guard_paths import is_guard  # noqa: E402


class GuardPathsTest(unittest.TestCase):
    def test_the_module_that_plan_check_imports_is_a_guard_path(self):
        self.assertTrue(is_guard("claude/tools/todo-check.mjs"))

    def test_the_accept_command_and_the_report_route_are_guard_paths(self):
        for path in ("claude/tools/task_accept.py", "claude/tools/report.py", "claude/tools/_findings_log.py",
                     "claude/tools/_settled.py", "claude/tools/_task_settle.py", "claude/tools/_assessment.py",
                     "claude/tools/_debt_list.py", "claude/tools/spec_steps.py",
                     "claude/tools/_stage_questions.py", "claude/tools/_plan_update.py"):
            self.assertTrue(is_guard(path), path)

    def test_the_sources_of_an_accepted_limit_are_guard_paths(self):
        for path in ("claude/tools/threat_model.py", "claude/tools/_accepted_limits.py",
                     "claude/tools/profile_check.py"):
            self.assertTrue(is_guard(path), path)

    def test_home_installer_is_a_guard_path(self):
        self.assertTrue(is_guard("install_home/main.py"))

    def test_root_sources_and_installer_are_guard_paths(self):
        for path in (
            "install-root.sh",
            "personal/root/managed-settings.json",
            "personal/root/colima-mounts.yaml",
            "install_root/main.py",
            "install_root/files.py",
        ):
            self.assertTrue(is_guard(path), path)


if __name__ == "__main__":
    unittest.main()
