"""The reference page of the profile format, made from the source schema."""
from __future__ import annotations

import subprocess
import sys
import unittest

from tests.helpers import REPO, TOOLS

PAGE = REPO / "claude/skills/project-profile/profile-format.md"


def run_reference() -> str:
    cp = subprocess.run([sys.executable, str(TOOLS / "edge-questions.py"), "reference"],
                        capture_output=True, text=True)
    assert cp.returncode == 0, cp.stdout + cp.stderr
    return cp.stdout


class ProfileReferenceTest(unittest.TestCase):
    def test_page_equals_file(self):
        self.assertEqual(run_reference(), PAGE.read_text())


if __name__ == "__main__":
    unittest.main()
