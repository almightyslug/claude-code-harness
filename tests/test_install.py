"""install.sh options, --link, global ignore lines and the sandbox checks."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import hashlib
import tarfile
import tempfile
import unittest
from pathlib import Path

from tests.helpers import MANAGED_REL, git, install_repo, matching_root_prefix

LINKED = [
    "CLAUDE.md", "HARNESS.md", "RTK.md", "RULES.md", "STYLE.md", "WORKFLOW.md", "workflow",
    "settings.json", "hooks", "tools", "skills", "agents", "harness", "gates", "plugins",
    "practices",
]
DONE = "Done. Start a new Claude Code session to load the harness."
STALE = "WARNING: the sandbox files are stale. The owner runs in a terminal: sudo "
MOUNTS = "mounts:\n  - location: __HOME__/repos\n    writable: true\n"


class InstallTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = install_repo(Path(self.tmp.name) / "repo")
        self.harness = os.path.realpath(self.repo)
        self.use_folder(Path(self.tmp.name))

    def tearDown(self):
        self.tmp.cleanup()

    def use_folder(self, root: Path) -> None:
        self.home = root / "home"
        self.target = root / "target"
        self.other = root / "other"
        for p in (self.home, self.other):
            p.mkdir(parents=True)
        self.prefix = matching_root_prefix(self.home, root / "prefix", self.repo)

    def personal_root(self, name: str, text: str) -> None:
        (self.repo / "personal" / "root" / name).write_text(text)

    def install(self, *args, env_extra=None, skip_deps=True):
        env = {**os.environ, "HOME": str(self.home), "CLAUDE_DST": str(self.target),
               "HARNESS_ROOT_PREFIX": str(self.prefix)}
        if skip_deps:
            env["HARNESS_SKIP_DEPS"] = "1"
        env.update(env_extra or {})
        return subprocess.run(["bash", str(self.repo / "install.sh"), *args],
                              capture_output=True, text=True, env=env)

    def test_stale_files_after_done_exit_3(self):
        self.personal_root("managed-settings.json", '{"sandbox": {"enabled": true}}\n')
        self.personal_root("colima-mounts.yaml", MOUNTS)
        cases = (
            ("no managed file", "managed", None, "is missing"),
            ("managed file {}", "managed", "{}", "differs from the repository"),
            ("colima without the mounts", "colima", "mounts: []\n", "differs from the repository"),
        )
        for name, kind, text, reason in cases:
            with self.subTest(name):
                self.use_folder(Path(self.tmp.name) / name)
                if kind == "managed":
                    stale = self.prefix / MANAGED_REL
                else:
                    stale = self.home / ".colima" / "default" / "colima.yaml"
                    stale.parent.mkdir(parents=True)
                if text is None:
                    stale.unlink()
                else:
                    stale.write_text(text)
                r = self.install("--no-plugins")
                self.assertEqual(r.returncode, 3, r.stderr)
                self.assertEqual(r.stdout.splitlines()[-1], DONE)
                err = r.stderr.splitlines()
                self.assertIn(f"WARNING: {stale}: {reason}.", err)
                self.assertTrue(err[-1].startswith(f"{STALE}{self.harness}/install-root.sh"), err)

    def test_settings_that_widen_the_sandbox_are_refused(self):
        settings = self.repo / "claude" / "settings.json"
        cases = (
            ({"sandbox": {}}, "sandbox"),
            ({"permissions": {"additionalDirectories": ["/x"]}}, "permissions.additionalDirectories"),
            ({"permissions": {"allow": ["Edit(/x/**)"]}}, "permissions.allow: Edit(/x/**)"),
            ({"permissions": {"allow": ["Write(/x)"]}}, "permissions.allow: Write(/x)"),
        )
        for number, (data, key) in enumerate(cases):
            with self.subTest(key):
                self.use_folder(Path(self.tmp.name) / f"case {number}")
                settings.write_text(json.dumps(data))
                r = self.install("--no-plugins")
                self.assertEqual(r.returncode, 1, r.stderr)
                self.assertIn(f"install.sh: claude/settings.json must not widen the sandbox ({key}); the sandbox"
                              " lives in personal/root/managed-settings.json", r.stderr.splitlines())
                self.assertFalse((self.target / "settings.json").exists())
        self.use_folder(Path(self.tmp.name) / "narrow")
        settings.write_text(json.dumps({"permissions": {"allow": ["Bash(ls:*)", "Read(/x)"]}}))
        r = self.install("--no-plugins")
        self.assertNotIn("must not widen", r.stderr)
        self.assertTrue((self.target / "settings.json").is_file())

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
                if p.is_file() and p.name != ".install.lock"
                and "backups" not in p.relative_to(self.target).parts}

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

if __name__ == "__main__":
    unittest.main()
