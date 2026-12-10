"""The personal/ folder: its ignore rules and the skeleton that the repository tracks."""
from __future__ import annotations

import json
import plistlib
import subprocess
import unittest

from tests.helpers import REPO

EXAMPLE_FOLDERS = ("personal/claude/", "personal/root/managed-settings.d/", "personal/launchd/")


class PersonalLayoutTest(unittest.TestCase):
    def test_ignore_rules(self):
        rows = [
            ("personal/claude/settings.json", True),
            ("personal/notes.txt", True),
            ("personal/root/managed-settings.d/40-a.json", True),
            ("personal/launchd/a.plist", True),
            ("personal/claude/hooks/x y.sh", True),
            ("personal/README.md", False),
            ("personal/claude/settings.json.example", False),
            ("personal/root/managed-settings.d/50-example.json.example", False),
        ]
        for path, ignored in rows:
            with self.subTest(path):
                cp = subprocess.run(["git", "-C", str(REPO), "check-ignore", "--no-index", "-q", path])
                self.assertEqual(cp.returncode, 0 if ignored else 1)

    def test_tracked_personal_files_are_skeleton(self):
        listing = subprocess.run(["git", "-C", str(REPO), "ls-files", "personal"], capture_output=True,
                                 text=True, check=True).stdout.splitlines()
        for path in listing:
            self.assertTrue(path == "personal/README.md" or path.endswith(".example"), path)
        self.assertIn("personal/README.md", listing)
        for folder in EXAMPLE_FOLDERS:
            self.assertTrue(any(p.startswith(folder) and p.endswith(".example") for p in listing), folder)

    def test_examples_are_valid(self):
        for name in ("claude/settings.json.example", "root/managed-settings.d/50-example.json.example"):
            self.assertIsInstance(json.loads((REPO / "personal" / name).read_text()), dict)
        plist = plistlib.loads((REPO / "personal/launchd/example.plist.example").read_bytes())
        self.assertEqual(plist["Label"], "example.agent")


if __name__ == "__main__":
    unittest.main()
