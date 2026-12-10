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

    def test_cases(self):
        cases = (
            ("no file", None, "@HARNESS.md\n", CREATED),
            ("own rules", "my rules\n", "my rules\n\n@HARNESS.md\n", ADDED),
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

    def test_harness_md_is_installed(self):
        self.ok(self.run_install())
        installed = self.target / "HARNESS.md"
        self.assertEqual(installed.read_bytes(), (self.repo / "claude" / "HARNESS.md").read_bytes())
        self.assertIn("@RULES.md", installed.read_text().splitlines())

    def test_link_folder_resolves_the_import(self):
        other = self.root / "other"
        self.ok(self.run_install("--link", str(other)))
        for name in ("CLAUDE.md", "HARNESS.md"):
            self.assertEqual(os.readlink(other / name), str(self.target / name), name)
        self.assertIn("@HARNESS.md", (other / "CLAUDE.md").read_text().splitlines())
        self.assertTrue((other / "HARNESS.md").resolve().is_file())

    def test_link_adds_personal_entries(self):
        self.personal("claude/LANGUAGES.md", "lang\n")
        for args in (("--link",), ("--link-only", "--link")):
            other = self.root / f"other{len(args)}"
            with self.subTest(args):
                self.ok(self.run_install(*args, str(other)))
                self.assertEqual(os.readlink(other / "LANGUAGES.md"), str(self.target / "LANGUAGES.md"))

    def test_link_skips_unsafe_state_names(self):
        for index, entry in enumerate(("a\n..", "a\n../victim/f", "a\n.", "a\n/b", "a\rb", "a\tb")):
            with self.subTest(entry):
                links = self.root / f"links{index}"
                victim = self.root / "victim"
                (links / "other").mkdir(parents=True)
                (links / "keep").write_text("keep\n")
                victim.mkdir(exist_ok=True)
                (victim / "f").write_text("victim\n")
                state = self.target / "state" / "personal-files.json"
                state.parent.mkdir(parents=True, exist_ok=True)
                state.write_text(json.dumps({"claude": [entry], "launchd": []}))
                self.ok(self.run_install("--link-only", "--link", str(links / "other")))
                self.assertEqual((links / "keep").read_text(), "keep\n")
                self.assertEqual((victim / "f").read_text(), "victim\n")
                self.assertFalse(os.path.lexists(links / "other" / "a"))
                self.assertEqual(sorted(os.listdir(links / "other")), sorted(LINKED))

    def test_link_only_keeps_claude_md(self):
        self.target.mkdir()
        (self.target / "CLAUDE.md").write_bytes(b"my rules")
        self.ok(self.run_install("--link-only", "--link", str(self.root / "other")))
        self.assertEqual((self.target / "CLAUDE.md").read_bytes(), b"my rules")


if __name__ == "__main__":
    unittest.main()
