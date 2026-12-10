"""Removed items stay removed: their files and their names are gone from every tracked text file."""

import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REMOVED_FILES = (
    "claude/hooks/herdr-agent-state.sh",
    "claude/tools/herdr-rule.py",
    "export.sh",
    "claude/.agents",
    "claude/skills-lock.json",
)
REMOVED_WORDS = (
    "her" + "dr",
    "HER" + "DR",
    "claude-code-" + "warp",
    "export" + ".sh",
    "slack@claude-" + "plugins-official",
    "cave" + "man",
)
SKIPPED_PREFIX = "tests/fixtures/"


def tracked_texts() -> dict[str, str]:
    names = subprocess.run(
        ["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True, timeout=30
    ).stdout.decode().split("\0")
    texts: dict[str, str] = {}
    for name in filter(None, names):
        path = ROOT / name
        if name.startswith(SKIPPED_PREFIX) or path == Path(__file__).resolve() or not path.is_file():
            continue
        try:
            texts[name] = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
    return texts


class TestRemovedItems(unittest.TestCase):
    def test_removed_files(self):
        for name in REMOVED_FILES:
            with self.subTest(name):
                self.assertFalse((ROOT / name).exists())

    def test_gitattributes_names_existing_folders(self):
        lines = (ROOT / ".gitattributes").read_text(encoding="utf-8").splitlines()
        for line in filter(None, lines):
            folder = line.split()[0].removesuffix("/**")
            with self.subTest(folder):
                self.assertTrue((ROOT / folder).exists())

    def test_removed_words(self):
        texts = tracked_texts()
        for word in REMOVED_WORDS:
            with self.subTest(word):
                found = [name for name, text in texts.items() if word in text]
                self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
