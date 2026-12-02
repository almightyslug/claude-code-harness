"""install.sh options, --link, global ignore lines and the sandbox checks."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import hashlib
import tarfile
import tempfile
import unittest
from pathlib import Path

from tests.helpers import GIT_ENV, MANAGED_REL, REPO, main_checkout, matching_root_prefix

LINKED = [
    "CLAUDE.md", "RTK.md", "RULES.md", "STYLE.md", "WORKFLOW.md", "workflow",
    "settings.json", "statusline-command.sh", "skills-lock.json", "hooks",
    "tools", "skills", "agents", ".agents", "harness", "gates", "plugins",
    "practices",
]
DONE = "Done. Start a new Claude Code session to load the harness."
STALE = "WARNING: the sandbox files are stale. The owner runs in a terminal: sudo "


def git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, env={**os.environ, **GIT_ENV}, check=True,
                   capture_output=True, timeout=60)


def make_repo(path: Path) -> Path:
    """Create a git repository at path with copies of install.sh, install-root.sh, install_root/ and claude/, committed on main."""
    path.mkdir()
    for name in ("install.sh", "install-root.sh"):
        shutil.copy2(REPO / name, path / name)
    shutil.copytree(REPO / "claude", path / "claude", symlinks=True,
                    ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(REPO / "install_root", path / "install_root", ignore=shutil.ignore_patterns("__pycache__"))
    git(path, "init", "-q", "-b", "main")
    git(path, "add", "install.sh", "install-root.sh", "install_root", "claude")
    git(path, "commit", "-q", "-m", "init")
    return path


BREW_WARNING = "WARNING: brew services also starts colima, without --save-config=false: run brew services stop colima"


class InstallTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = REPO
        self.use_folder(Path(self.tmp.name))

    def tearDown(self):
        self.tmp.cleanup()

    def use_folder(self, root: Path) -> None:
        self.home = root / "home"
        self.target = root / "target"
        self.other = root / "other"
        for p in (self.home, self.other):
            p.mkdir(parents=True)
        self.prefix = matching_root_prefix(self.home, root / "prefix")

    def install(self, *args, env_extra=None, skip_deps=True):
        env = {**os.environ, "HOME": str(self.home), "CLAUDE_DST": str(self.target),
               "HARNESS_ROOT_PREFIX": str(self.prefix)}
        if skip_deps:
            env["HARNESS_SKIP_DEPS"] = "1"
        env.update(env_extra or {})
        return subprocess.run(["bash", str(self.repo / "install.sh"), *args],
                              capture_output=True, text=True, env=env)

    def test_up_to_date_line_before_done(self):
        r = self.install("--no-plugins")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines()[-2:], ["Sandbox files: up to date.", DONE])

    def test_colima_launch_agent(self):
        rows = (
            ("no colima profile", False, False),
            ("colima profile", True, False),
            ("colima profile and the brew agent", True, True),
        )
        for name, profile, brew in rows:
            with self.subTest(name):
                self.use_folder(Path(self.tmp.name) / name)
                agents = self.home / "Library" / "LaunchAgents"
                if profile:
                    colima = self.home / ".colima" / "default" / "colima.yaml"
                    colima.parent.mkdir(parents=True)
                    colima.write_text("cpu: 2\n")
                if brew:
                    agents.mkdir(parents=True)
                    (agents / "homebrew.mxcl.colima.plist").write_text("<plist/>")
                r = self.install("--no-plugins")
                agent = agents / "harness.colima.plist"
                self.assertEqual(agent.exists(), profile, r.stderr)
                if profile:
                    self.assertEqual(agent.read_bytes(), (self.repo / "launchd" / "harness.colima.plist").read_bytes())
                self.assertEqual(BREW_WARNING in r.stderr, brew, r.stderr)

    def test_stale_files_after_done_exit_3(self):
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
                self.assertTrue(err[-1].startswith(f"{STALE}{main_checkout()}/install-root.sh"), err)

    def test_matching_colima_mounts_are_up_to_date(self):
        mounts = (REPO / "claude" / "root" / "colima-mounts.yaml").read_text()
        profile = self.home / ".colima" / "default" / "colima.yaml"
        profile.parent.mkdir(parents=True)
        profile.write_text(mounts.replace("__HOME__", str(self.home)))
        r = self.install("--no-plugins")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines()[-2], "Sandbox files: up to date.")
        self.assertNotIn("WARNING", r.stderr)

    def test_branch_note_in_the_action_line(self):
        self.repo = make_repo(Path(self.tmp.name) / "repo")
        git(self.repo, "checkout", "-q", "-b", "feat/x")
        (self.repo / "claude" / "root" / "managed-settings.json").write_text('{"sandbox": {"enabled": true}}\n')
        (self.prefix / MANAGED_REL).unlink()
        r = self.install("--no-plugins")
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertTrue(r.stderr.splitlines()[-1].endswith(
            "(from branch feat/x, with uncommitted changes in claude/root/managed-settings.json)"), r.stderr)

    def test_root_sources_are_not_copied(self):
        self.install("--no-plugins")
        self.assertTrue((self.target / "settings.json").is_file())
        self.assertFalse((self.target / "root").exists())

    def test_cannot_write_the_config_folder(self):
        self.target.mkdir()
        self.target.chmod(0o500)
        r = self.install("--no-plugins")
        self.assertEqual(r.returncode, 1)
        self.assertEqual(r.stderr.splitlines(), [
            "install.sh: cannot write ~/.claude. Inside a Claude Code session, call it by its absolute path: "
            f"{main_checkout()}/install.sh"])

    def test_settings_that_widen_the_sandbox_are_refused(self):
        self.repo = make_repo(Path(self.tmp.name) / "repo")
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
                              " lives in claude/root/managed-settings.json", r.stderr.splitlines())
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
