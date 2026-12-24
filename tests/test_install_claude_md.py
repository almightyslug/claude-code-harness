"""install.sh keeps the CLAUDE.md of the user and makes it import the harness rules with @HARNESS.md."""
from __future__ import annotations

import json
import os
import unittest

from tests import test_install_personal
from tests.test_install import LINKED

CREATED = "CLAUDE.md: created with @HARNESS.md."
ALREADY = "CLAUDE.md: already imports HARNESS.md."
ADDED = "CLAUDE.md: added @HARNESS.md at the end."


class InstallClaudeMdTest(unittest.TestCase):
    Fixture = test_install_personal.InstallPersonalTest
    setUp = Fixture.setUp
    tearDown = Fixture.tearDown
    use_repo = Fixture.use_repo
    use_folder = Fixture.use_folder
    personal = Fixture.personal
    env = Fixture.env
    run_install = Fixture.run_install
    ok = Fixture.ok

    def test_claude_md_keeps_its_text_and_gets_the_import_once(self):
        cases = (
            ("no file", None, "@HARNESS.md\n", CREATED),
            ("no final newline", "my rules", "my rules\n\n@HARNESS.md\n", ADDED),
            ("already imports", "x\n@HARNESS.md   \n", "x\n@HARNESS.md   \n", ALREADY),
        )
        for name, before, expected, line in cases:
            with self.subTest(name):
                self.use_folder(self.root / name)
                if before is not None:
                    self.target.mkdir()
                    (self.target / "CLAUDE.md").write_text(before)
                r = self.run_install()
                self.ok(r)
                self.assertEqual([out for out in r.stdout.splitlines() if out.startswith("CLAUDE.md:")], [line])
                self.assertEqual((self.target / "CLAUDE.md").read_text(), expected)

    def test_symbolic_link_stays_a_link(self):
        dotfile = self.root / "dotfiles" / "CLAUDE.md"
        dotfile.parent.mkdir()
        dotfile.write_text("mine\n")
        self.target.mkdir()
        (self.target / "CLAUDE.md").symlink_to(dotfile)
        self.ok(self.run_install())
        self.assertTrue((self.target / "CLAUDE.md").is_symlink())
        self.assertEqual(dotfile.read_text(), "mine\n\n@HARNESS.md\n")

    def test_link_to_a_missing_folder_gives_a_warning(self):
        self.target.mkdir()
        (self.target / "CLAUDE.md").symlink_to(self.root / "missing" / "CLAUDE.md")
        r = self.run_install()
        self.ok(r)
        end = ("CLAUDE.md: @HARNESS.md not added (No such file or directory)."
               " Fix the file or its link and run install.sh again.")
        lines = r.stderr.splitlines()
        self.assertTrue(any(each.startswith("WARNING: ") and each.endswith(end) for each in lines), lines)
        self.assertNotIn("Traceback", r.stderr)

    def test_link_adds_personal_entries(self):
        self.personal("claude/LANGUAGES.md", "lang\n")
        other = self.root / "other"
        self.ok(self.run_install("--link", str(other)))
        self.assertEqual(os.readlink(other / "LANGUAGES.md"), str(self.target / "LANGUAGES.md"))

    def test_link_skips_a_name_that_leaves_the_folder(self):
        other = self.root / "links" / "other"
        other.mkdir(parents=True)
        victim = self.root / "links" / "victim"
        victim.mkdir()
        (victim / "f").write_text("victim\n")
        state = self.target / "state" / "personal-files.json"
        state.parent.mkdir(parents=True)
        state.write_text(json.dumps({"claude": ["a\n../victim/f"], "launchd": []}))
        self.ok(self.run_install("--link-only", "--link", str(other)))
        self.assertEqual((victim / "f").read_text(), "victim\n")
        self.assertEqual(sorted(os.listdir(other)), sorted(LINKED))


if __name__ == "__main__":
    unittest.main()
