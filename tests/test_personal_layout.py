"""The personal/ folder: its ignore rules and the skeleton that the repository tracks."""
from __future__ import annotations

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
            ("personal/README.md", False),
            ("personal/claude/settings.json.example", False),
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


if __name__ == "__main__":
    unittest.main()
