"""The reference page of the profile format, made from the source schema."""
from __future__ import annotations

import json
import re
import subprocess
import sys
import unittest

from tests.helpers import REPO, TOOLS

SCHEMA = REPO / "claude/skills/project-profile/project-profile.schema.json"
PAGE = REPO / "claude/skills/project-profile/profile-format.md"


def run_reference() -> str:
    cp = subprocess.run([sys.executable, str(TOOLS / "edge-questions.py"), "reference"],
                        capture_output=True, text=True)
    assert cp.returncode == 0, cp.stdout + cp.stderr
    return cp.stdout


def consts(node) -> list:
    found = []
    if isinstance(node, dict):
        if "const" in node:
            found.append(node["const"])
        for value in node.values():
            found += consts(value)
    elif isinstance(node, list):
        for value in node:
            found += consts(value)
    return found


class ProfileReferenceTest(unittest.TestCase):
    def test_page_equals_file(self):
        self.assertEqual(run_reference(), PAGE.read_text())

if __name__ == "__main__":
    unittest.main()
