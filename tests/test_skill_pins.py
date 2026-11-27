from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests import skill_pins

FOLDER = "claude/skills/vendor"


def git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


class SkillPinsTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        git(self.root, "init", "-q")
        git(self.root, "config", "user.email", "t@example.com")
        git(self.root, "config", "user.name", "t")
        folder = self.root / FOLDER
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text("one\n")
        git(self.root, "add", ".")
        git(self.root, "commit", "-q", "-m", "init")

    def write_record(self, entry: dict | None) -> None:
        record = {} if entry is None else {FOLDER: entry}
        (self.root / "third-party-skills.json").write_text(json.dumps(record))

    def pinned_entry(self) -> dict:
        return {
            "kind": "third-party",
            "source": "https://example.com/x",
            "commit": None,
            "sha256": skill_pins.folder_hash(FOLDER, self.root),
        }

    def test_every_folder_has_an_entry_and_matches(self):
        self.assertEqual(skill_pins.problems(), [])

    def test_changed_file_is_reported(self):
        self.write_record(self.pinned_entry())
        (self.root / FOLDER / "SKILL.md").write_text("two\n")
        self.assertEqual(
            skill_pins.problems(self.root),
            [
                f"{FOLDER}: the files differ from the record; review the change of the "
                f"third-party code, then run python3 tests/skill_pins.py update {FOLDER}"
            ],
        )

    def test_missing_entry_is_reported(self):
        self.write_record(None)
        self.assertEqual(
            skill_pins.problems(self.root),
            [f"{FOLDER} has no entry in third-party-skills.json; add it as own or third-party"],
        )

    def test_untracked_file_does_not_count(self):
        self.write_record(self.pinned_entry())
        (self.root / FOLDER / "extra.txt").write_text("x")
        self.assertEqual(skill_pins.problems(self.root), [])

    def test_update_command_rewrites_hash(self):
        real = skill_pins.RECORD.read_bytes()
        self.write_record(self.pinned_entry())
        (self.root / FOLDER / "SKILL.md").write_text("two\n")
        (self.root / "tests").mkdir()
        shutil.copy(skill_pins.__file__, self.root / "tests" / "skill_pins.py")
        subprocess.run(
            [sys.executable, "tests/skill_pins.py", "update", FOLDER],
            cwd=self.root,
            check=True,
            capture_output=True,
        )
        self.assertEqual(skill_pins.problems(self.root), [])
        self.assertEqual(skill_pins.RECORD.read_bytes(), real)

    def test_ci_actions_pinned(self):
        text = (skill_pins.REPO / ".github/workflows/test.yml").read_text()
        uses = [line for line in text.splitlines() if "uses:" in line]
        self.assertTrue(uses)
        for line in uses:
            self.assertRegex(line, r"@[0-9a-f]{40} # v\d+(\.\d+)*$")


if __name__ == "__main__":
    unittest.main()
