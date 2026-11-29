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


if __name__ == "__main__":
    unittest.main()
