"""install.sh options, --link and global ignore lines."""
from __future__ import annotations

import os
import subprocess
import sys
import hashlib
import tarfile
import tempfile
import unittest
from pathlib import Path

from tests.helpers import REPO

LINKED = [
    "CLAUDE.md", "RTK.md", "RULES.md", "STYLE.md", "WORKFLOW.md", "workflow",
    "settings.json", "statusline-command.sh", "skills-lock.json", "hooks",
    "tools", "skills", "agents", ".agents", "harness", "gates", "plugins",
    "practices",
]


class InstallTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.home = root / "home"
        self.target = root / "target"
        self.other = root / "other"
        for p in (self.home, self.other):
            p.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def install(self, *args, env_extra=None, skip_deps=True):
        env = {**os.environ, "HOME": str(self.home), "CLAUDE_DST": str(self.target)}
        if skip_deps:
            env["HARNESS_SKIP_DEPS"] = "1"
        env.update(env_extra or {})
        return subprocess.run(["bash", str(REPO / "install.sh"), *args],
                              capture_output=True, text=True, env=env)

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

    def test_options_in_any_order(self):
        r = self.install("--no-plugins", "--link", str(self.other))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.other / "hooks").is_symlink())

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

    def test_global_ignore_lines_once_after_two_runs(self):
        self.install("--no-plugins")
        self.install("--no-plugins")
        lines = (self.home / ".config/git/ignore").read_text().splitlines()
        for want in ("PARKED.md", ".claude/focus/", "docs/superpowers/"):
            self.assertEqual(lines.count(want), 1, want)
        self.assertNotIn(".claude/focus.json", lines)

    def test_global_ignore_without_trailing_newline_keeps_old_line(self):
        ignore = self.home / ".config/git/ignore"
        ignore.parent.mkdir(parents=True)
        ignore.write_text("foo")
        self.install("--no-plugins")
        lines = ignore.read_text().splitlines()
        self.assertIn("foo", lines)
        self.assertIn("PARKED.md", lines)

    def live_checksums(self):
        return {str(p.relative_to(self.target)): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in self.target.rglob("*")
                if p.is_file() and "backups" not in p.relative_to(self.target).parts}

    def link_only_setup(self):
        self.target.mkdir()
        (self.target / "settings.json").write_text('{"enabledPlugins": {"x@y": true}}')
        (self.other / "settings.json").write_text('{"mine": 1}')

    def test_link_only_keeps_live_files(self):
        self.link_only_setup()
        before = self.live_checksums()
        r = self.install("--link-only", "--link", str(self.other))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(before, self.live_checksums())
        self.assertFalse((self.home / ".config/git/ignore").exists())

    def test_link_only_creates_links(self):
        self.link_only_setup()
        r = self.install("--link-only", "--link", str(self.other))
        self.assertEqual(r.returncode, 0, r.stderr)
        for name in LINKED:
            self.assertEqual(os.readlink(self.other / name), str(self.target / name), name)
        archives = list((self.target / "backups").glob("pre-restore-*-link.tar.gz"))
        self.assertEqual(len(archives), 1)
        with tarfile.open(archives[0]) as t:
            self.assertEqual(t.extractfile("settings.json").read(), b'{"mine": 1}')

    def test_link_only_already_linked_changes_nothing(self):
        self.link_only_setup()
        self.install("--link-only", "--link", str(self.other))
        backups = sorted((self.target / "backups").iterdir())
        r = self.install("--link-only", "--link", str(self.other))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(backups, sorted((self.target / "backups").iterdir()))

    def test_link_only_without_link_fails(self):
        r = self.install("--link-only")
        self.assertEqual(r.returncode, 1)
        self.assertIn("install.sh: --link-only needs --link <dir>", r.stderr)

    def test_link_only_skips_dependencies(self):
        self.link_only_setup()
        r = self.install("--link-only", "--link", str(self.other), skip_deps=False,
                         env_extra={"PATH": "/usr/bin:/bin"})
        self.assertEqual(r.returncode, 0, r.stderr)

    def install_without_module(self, module: str) -> subprocess.CompletedProcess:
        bin_dir = Path(self.tmp.name) / "bin"
        bin_dir.mkdir()
        rtk = bin_dir / "rtk"
        rtk.write_text("#!/bin/sh\nexit 0\n")
        wrapper = bin_dir / "python3"
        wrapper.write_text(
            '#!/bin/sh\n'
            f'if [ "$1" = "-c" ] && [ "$2" = "import {module}" ]; then exit 1; fi\n'
            f'exec "{sys.executable}" "$@"\n')
        for f in (rtk, wrapper):
            f.chmod(0o755)
        return self.install("--no-plugins", skip_deps=False,
                            env_extra={"PATH": f"{bin_dir}:{os.environ['PATH']}"})

    def test_install_warns_without_pyyaml(self):
        r = self.install_without_module("yaml")
        self.assertIn("PyYAML is not installed", r.stderr)

    def test_install_warns_without_jsonschema(self):
        r = self.install_without_module("jsonschema")
        self.assertIn("jsonschema is not installed", r.stderr)


if __name__ == "__main__":
    unittest.main()
