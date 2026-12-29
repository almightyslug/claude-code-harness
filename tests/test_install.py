"""install.sh: --link, global ignore lines and the check of the sandbox files."""
from __future__ import annotations

import os
import subprocess
import hashlib
import tarfile
import sys
import tempfile
import unittest
from pathlib import Path

from tests.helpers import MANAGED_REL, install_repo, matching_root_prefix

LINKED = [
    "CLAUDE.md", "HARNESS.md", "RULES.md", "STYLE.md", "WORKFLOW.md", "workflow",
    "settings.json", "hooks", "tools", "skills", "agents", "harness", "gates", "plugins",
    "practices",
]
STALE = "WARNING: the sandbox files are stale. The owner runs in a terminal: sudo "


class InstallTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = install_repo(Path(self.tmp.name) / "repo")
        root = Path(self.tmp.name)
        self.home = root / "home"
        self.target = root / "target"
        self.other = root / "other"
        for p in (self.home, self.other):
            p.mkdir(parents=True)
        self.prefix = matching_root_prefix(self.home, root / "prefix", self.repo)

    def tearDown(self):
        self.tmp.cleanup()

    def install(self, *args):
        env = {**os.environ, "HOME": str(self.home), "CLAUDE_DST": str(self.target),
               "HARNESS_ROOT_PREFIX": str(self.prefix), "HARNESS_SKIP_DEPS": "1"}
        return subprocess.run(["bash", str(self.repo / "install.sh"), *args],
                              capture_output=True, text=True, env=env)

    @unittest.skipUnless(sys.platform == "darwin", "install-root.sh checks on macOS only")
    def test_stale_sandbox_files_exit_3(self):
        (self.repo / "personal" / "root" / "managed-settings.json").write_text('{"sandbox": {"enabled": true}}\n')
        installed = self.prefix / MANAGED_REL
        installed.parent.mkdir(parents=True)
        installed.write_text("{}")
        r = self.install("--no-plugins")
        self.assertEqual(r.returncode, 3, r.stderr)
        err = r.stderr.splitlines()
        self.assertIn(f"WARNING: {installed}: differs from the repository.", err)
        self.assertTrue(err[-1].startswith(f"{STALE}{os.path.realpath(self.repo)}/install-root.sh"), err)

    def test_link_creates_symlinks_and_keeps_account_files(self):
        (self.other / ".claude.json").write_text("{}")
        (self.other / "sessions").symlink_to(self.target / "sessions")
        r = self.install("--link", str(self.other), "--no-plugins")
        self.assertEqual(r.returncode, 0, r.stderr)
        for name in LINKED:
            link = self.other / name
            self.assertTrue(link.is_symlink(), name)
            self.assertEqual(os.readlink(link), str(self.target / name))
        self.assertEqual((self.other / ".claude.json").read_text(), "{}")
        self.assertEqual(os.readlink(self.other / "sessions"), str(self.target / "sessions"))
        self.assertIn("sessions", r.stdout + r.stderr)

    def test_real_entry_is_archived_and_second_run_changes_nothing(self):
        (self.other / "RULES.md").write_text("mine")
        self.install("--link", str(self.other), "--no-plugins")
        archives = list((self.target / "backups").glob("pre-restore-*.tar.gz"))
        found = []
        for a in archives:
            with tarfile.open(a) as t:
                for m in t.getmembers():
                    if m.name == "RULES.md" and t.extractfile(m).read() == b"mine":
                        found.append(a)
        self.assertTrue(found)
        before = {n: os.readlink(self.other / n) for n in LINKED}
        r = self.install("--link", str(self.other), "--no-plugins")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(before, {n: os.readlink(self.other / n) for n in LINKED})
        self.assertEqual((self.target / "RULES.md").is_file(), True)

    def test_global_ignore_keeps_old_line_and_gets_each_harness_line_once(self):
        ignore = self.home / ".config/git/ignore"
        ignore.parent.mkdir(parents=True)
        ignore.write_text("foo")
        self.install("--no-plugins")
        self.install("--no-plugins")
        self.assertEqual(ignore.read_text().splitlines(), ["foo", "PARKED.md", ".claude/focus/", "docs/superpowers/"])

    def live_checksums(self):
        return {str(p.relative_to(self.target)): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in self.target.rglob("*")
                if p.is_file() and p.name != ".install.lock"
                and "backups" not in p.relative_to(self.target).parts}

    def test_link_only_creates_links_and_keeps_live_files(self):
        self.target.mkdir()
        (self.target / "settings.json").write_text('{"enabledPlugins": {"x@y": true}}')
        before = self.live_checksums()
        r = self.install("--link-only", "--link", str(self.other))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(before, self.live_checksums())
        self.assertFalse((self.home / ".config/git/ignore").exists())
        for name in LINKED:
            self.assertEqual(os.readlink(self.other / name), str(self.target / name), name)


if __name__ == "__main__":
    unittest.main()
