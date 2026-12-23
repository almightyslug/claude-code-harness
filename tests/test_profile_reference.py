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

    def test_page_names_every_field_and_value(self):
        schema = json.loads(SCHEMA.read_text())
        page = PAGE.read_text()
        names = list(schema["properties"])
        for definition in schema["$defs"].values():
            names += list(definition.get("properties", {}))
        names += [str(value) for value in consts(schema)]
        for name in names:
            self.assertIn(f"`{name}`", page, name)

    def test_field_tables_have_the_columns(self):
        page = PAGE.read_text()
        lines = page.splitlines()
        tables = 0
        for number, line in enumerate(lines):
            if line.startswith("### Values of"):
                expected = "| Value | Meaning |"
            elif line.startswith("## "):
                expected = "| Field | Required | Meaning |"
            else:
                continue
            following = [text for text in lines[number + 1:] if text.startswith("|")][:1]
            self.assertEqual(following, [expected], line)
            tables += 1
        self.assertGreater(tables, 5)
        self.assertTrue(re.search(r"(?m)^# Project profile format$", page))


if __name__ == "__main__":
    unittest.main()
