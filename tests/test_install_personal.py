"""install.sh applies personal/ of the main checkout: copies, merge, launch agents, cleanup, state file and lock."""
from __future__ import annotations

import fcntl
import json
import os
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path

from tests.helpers import git, install_repo, matching_root_prefix

LOCKED = "install.sh: another install runs now. Wait until it ends, then run install.sh again."
FIX = ". Fix the file and run install.sh again; nothing was changed."
WIDENS = (": widens the sandbox. Put sandbox paths, hosts and programs into personal/root/managed-settings.d/"
          " and run install-root.sh.")
NOT_WRITTEN = "not written. Remove the link and run install.sh again."
NOT_REMOVED = "not removed. Remove the file by hand when it is no longer needed."
FOO = "skills/foo/SKILL.md"


class InstallPersonalTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.use_repo(self.root / "repo")
        self.use_folder(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def use_repo(self, path: Path) -> None:
        self.repo = install_repo(path)

    def use_folder(self, root: Path) -> None:
        self.folder = root
        self.home = root / "home"
        self.target = root / "target"
        self.agents = self.home / "Library" / "LaunchAgents"
        self.bin = root / "bin"
        self.home.mkdir(parents=True)
        self.prefix = matching_root_prefix(self.home, root / "prefix", self.repo)

    def personal(self, path: str, text: str) -> None:
        target = self.repo / "personal" / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)

    def unpersonal(self, path: str) -> None:
        (self.repo / "personal" / path).unlink()

    def env(self, skip_deps: bool = True, path: str | None = None) -> dict:
        env = {**os.environ, "HOME": str(self.home), "CLAUDE_DST": str(self.target),
               "HARNESS_ROOT_PREFIX": str(self.prefix)}
        env.pop("HARNESS_SKIP_DEPS", None)
        if skip_deps:
            env["HARNESS_SKIP_DEPS"] = "1"
        if path:
            env["PATH"] = f"{path}:{os.environ['PATH']}"
        return env

    def run_install(self, *args: str, script: Path | None = None, plugins: bool = False, skip_deps: bool = True,
                    path: str | None = None, cwd: Path | None = None) -> subprocess.CompletedProcess:
        options = [] if plugins else ["--no-plugins"]
        return subprocess.run(["bash", str(script or self.repo / "install.sh"), *options, *args],
                              capture_output=True, text=True, env=self.env(skip_deps, path), cwd=cwd, timeout=120)

    def ok(self, r: subprocess.CompletedProcess) -> None:
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def state(self) -> dict:
        return json.loads((self.target / "state" / "personal-files.json").read_text())

    def write_state(self, text: str) -> None:
        (self.target / "state").mkdir(parents=True, exist_ok=True)
        (self.target / "state" / "personal-files.json").write_text(text)

    def harness_settings(self) -> dict:
        return json.loads((self.repo / "claude" / "settings.json").read_text().replace("__HOME__", str(self.home)))

    def target_settings(self) -> dict:
        return json.loads((self.target / "settings.json").read_text())

    def last_archive(self) -> dict:
        archives = sorted((self.target / "backups").glob("pre-restore-*.tar.gz"))
        with tarfile.open(archives[-1]) as archive:
            return {m.name: archive.extractfile(m).read() for m in archive.getmembers() if m.isfile()}

    def fake(self, program: Path, text: str) -> None:
        program.parent.mkdir(exist_ok=True)
        program.write_text(text)
        program.chmod(0o755)

    def test_personal_files_are_copied_and_rendered(self):
        harness_groups = self.harness_settings()["hooks"]["SessionStart"]
        own_group = {"matcher": "", "hooks": [{"type": "command", "command": "mine"}]}
        self.personal("claude/LANGUAGES.md", "lang\n")
        self.personal("claude/hooks/my hook.sh", "echo __HOME__\n")
        self.personal("claude/settings.json",
                      json.dumps({"theme": "dark", "hooks": {"SessionStart": [own_group, harness_groups[0]]}}))
        r = self.run_install()
        self.ok(r)
        self.assertEqual((self.target / "LANGUAGES.md").read_text(), "lang\n")
        self.assertEqual((self.target / "hooks" / "my hook.sh").read_text(), f"echo {self.home}\n")
        merged = self.target_settings()
        self.assertEqual(merged["theme"], "dark")
        self.assertEqual(merged["hooks"], {**self.harness_settings()["hooks"], "SessionStart": [*harness_groups, own_group]})
        self.assertEqual(self.state()["claude"], ["LANGUAGES.md", "hooks/my hook.sh"])

    def test_personal_file_overrides_harness_file(self):
        self.ok(self.run_install())
        self.personal("claude/RTK.md", "mine\n")
        self.ok(self.run_install())
        self.assertEqual((self.target / "RTK.md").read_text(), "mine\n")
        self.assertEqual(self.last_archive()["RTK.md"], (self.repo / "claude" / "RTK.md").read_bytes())
        self.assertIn("settings.json", self.last_archive())

    def test_every_example_installs(self):
        for folder in ("claude", "launchd"):
            for example in (self.repo / "personal" / folder).rglob("*.example"):
                shutil.copy(example, example.with_name(example.name.removesuffix(".example")))
        r = self.run_install()
        self.ok(r)
        merged = self.target_settings()
        self.assertEqual((merged["theme"], merged["effortLevel"]), ("dark", "high"))
        self.assertTrue((self.target / "LANGUAGES.md").is_file())
        self.assertEqual((self.agents / "example.plist").read_bytes(),
                         (self.repo / "personal" / "launchd" / "example.plist.example").read_bytes())

    def test_skeleton_installs_the_plain_harness(self):
        self.personal(".git/config", "[core]\n")
        self.personal(".DS_Store", "x")
        r = self.run_install()
        self.ok(r)
        self.assertEqual(self.target_settings(), self.harness_settings())
        names = {p.name for p in self.target.rglob("*")}
        self.assertNotIn(".git", names)
        self.assertNotIn(".DS_Store", names)

    def test_bad_personal_settings_stop_before_any_write(self):
        prefix = "install.sh: personal/claude/settings.json: "
        rows = (
            ("{", f"{prefix}line 1: not valid JSON (", False),
            ('{"hooks": []}', f"{prefix}hooks: the harness value is an object, the personal value is an array{FIX}",
             True),
            ('{"sandbox": {}}', f"{prefix}sandbox{WIDENS}", True),
            ('{"permissions": {"additionalDirectories": ["/x"]}}',
             f"{prefix}permissions.additionalDirectories{WIDENS}", True),
            ('{"permissions": {"allow": ["Write(/x)"]}}', f"{prefix}permissions.allow: Write(/x){WIDENS}", True),
        )
        for number, (text, line, exact) in enumerate(rows):
            with self.subTest(text):
                self.use_folder(self.root / f"case {number}")
                self.personal("claude/settings.json", text)
                r = self.run_install()
                self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                lines = r.stderr.splitlines()
                if exact:
                    self.assertIn(line, lines)
                else:
                    self.assertTrue(any(each.startswith(line) and each.endswith(FIX) for each in lines), lines)
                self.assertEqual(list(self.target.rglob("*")), [self.target / ".install.lock"])

    def test_personal_settings_that_are_not_utf8_stop_before_any_write(self):
        (self.repo / "personal" / "claude" / "settings.json").write_bytes(b"\xff{}")
        r = self.run_install()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn(f"install.sh: personal/claude/settings.json: top level: the file is not UTF-8 text{FIX}",
                      r.stderr.splitlines())
        self.assertEqual(list(self.target.rglob("*")), [self.target / ".install.lock"])

    def test_unreadable_personal_folder_keeps_the_installed_copies(self):
        self.personal(f"claude/{FOO}", "x\n")
        self.ok(self.run_install())
        folder = self.repo / "personal" / "claude" / "skills"
        folder.chmod(0)
        try:
            r = self.run_install()
        finally:
            folder.chmod(0o755)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        end = "personal/claude/skills: Permission denied. Fix the access and run install.sh again; nothing was changed."
        lines = r.stderr.splitlines()
        self.assertTrue(any(each.startswith("install.sh: cannot read ") and each.endswith(end) for each in lines),
                        lines)
        self.assertEqual((self.target / FOO).read_text(), "x\n")
        self.assertNotIn("Removed", r.stdout)

    def test_cleanup(self):
        with self.subTest("a removed personal copy of a harness file"):
            self.personal("claude/RTK.md", "mine\n")
            self.ok(self.run_install())
            self.unpersonal("claude/RTK.md")
            r = self.run_install()
            self.ok(r)
            self.assertEqual((self.target / "RTK.md").read_bytes(), (self.repo / "claude" / "RTK.md").read_bytes())
            self.assertNotIn("Removed", r.stdout)
        with self.subTest("a removed personal file"):
            self.use_folder(self.root / "personal file")
            self.personal("claude/LANGUAGES.md", "lang\n")
            self.ok(self.run_install())
            self.unpersonal("claude/LANGUAGES.md")
            r = self.run_install()
            self.ok(r)
            self.assertFalse((self.target / "LANGUAGES.md").exists())
            self.assertIn(f"Removed {self.target}/LANGUAGES.md: it is no longer in personal/.", r.stdout.splitlines())
            self.assertEqual(self.last_archive()["LANGUAGES.md"], b"lang\n")
        with self.subTest("personal back to the skeleton"):
            self.use_folder(self.root / "skeleton")
            paths = ("claude/LANGUAGES.md", "claude/hooks/my hook.sh", "launchd/a.plist")
            for path in paths:
                self.personal(path, "x\n")
            self.personal("claude/settings.json", '{"theme": "dark"}')
            self.ok(self.run_install())
            self.assertEqual(self.target_settings()["theme"], "dark")
            for path in (*paths, "claude/settings.json"):
                self.unpersonal(path)
            r = self.run_install()
            self.ok(r)
            removed = (self.target / "LANGUAGES.md", self.target / "hooks" / "my hook.sh", self.agents / "a.plist")
            for path in removed:
                self.assertFalse(path.exists(), path)
                self.assertIn(f"Removed {path}: it is no longer in personal/.", r.stdout.splitlines())
            self.assertEqual(self.state(), {"claude": [], "launchd": []})
            self.assertEqual(self.target_settings(), self.harness_settings())

    def test_no_write_or_removal_through_a_link_to_outside_the_target(self):
        def outside() -> Path:
            return self.folder / "outside"

        def personal_link(path: str, to: str) -> None:
            link = self.repo / "personal" / "claude" / path
            link.parent.mkdir(parents=True, exist_ok=True)
            link.symlink_to(outside() / to)

        def unpersonal_tree(path: str) -> None:
            entry = self.repo / "personal" / "claude" / path
            if entry.is_symlink():
                entry.unlink()
            else:
                shutil.rmtree(entry)

        def target_link(path: str, to: str) -> None:
            link = self.target / path
            if link.is_dir():
                shutil.rmtree(link)
            link.symlink_to(outside() / to)

        def outside_files() -> dict:
            return {p.relative_to(outside()).as_posix(): p.read_text() for p in outside().rglob("*") if p.is_file()}

        rows = (
            ("link to folder",
             [lambda: personal_link("skills/foo", "foo")],
             [lambda: unpersonal_tree("skills/foo"), lambda: self.personal(f"claude/{FOO}", "mine\n")],
             FOO, "mine\n", None),
            ("link to file",
             [lambda: personal_link("LANGUAGES.md", "LANGUAGES.md")],
             [lambda: unpersonal_tree("LANGUAGES.md"), lambda: self.personal("claude/LANGUAGES.md", "mine\n")],
             "LANGUAGES.md", "mine\n", None),
            ("user link in the target, personal copy",
             [],
             [lambda: target_link("skills/foo", "foo"), lambda: self.personal(f"claude/{FOO}", "mine\n")],
             FOO, "outside\n", NOT_WRITTEN),
            ("user link in the target, cleanup",
             [lambda: self.personal(f"claude/{FOO}", "mine\n")],
             [lambda: unpersonal_tree("skills/foo"), lambda: target_link("skills/foo", "foo")],
             FOO, "outside\n", NOT_REMOVED),
        )
        for name, first, second, path, text, action in rows:
            with self.subTest(name):
                self.use_repo(self.root / name / "repo")
                self.use_folder(self.root / name)
                (outside() / "foo").mkdir(parents=True)
                (outside() / "foo" / "SKILL.md").write_text("outside\n")
                (outside() / "LANGUAGES.md").write_text("outside\n")
                before = outside_files()
                for step in first:
                    step()
                self.ok(self.run_install())
                for step in second:
                    step()
                r = self.run_install()
                self.ok(r)
                self.assertEqual(outside_files(), before)
                self.assertEqual((self.target / path).read_text(), text)
                if action is not None:
                    warning = (f"WARNING: {self.target / path} is behind a link to a folder outside {self.target};"
                               f" {action}")
                    self.assertIn(warning, r.stderr.splitlines())

    def test_auto_mode_environment_rule(self):
        self.target.mkdir()
        (self.target / "settings.json").write_text('{"autoMode": {"environment": ["live"]}}')
        self.ok(self.run_install())
        self.assertEqual(self.target_settings()["autoMode"]["environment"], ["live"])
        self.personal("claude/settings.json", '{"autoMode": {"environment": ["mine"]}}')
        self.ok(self.run_install())
        self.assertEqual(self.target_settings()["autoMode"]["environment"], ["mine"])

    def test_worktree_reads_personal_of_the_main_checkout(self):
        worktree = self.root / "worktree"
        git(self.repo, "worktree", "add", "-q", "-b", "other", str(worktree))
        self.personal("claude/LANGUAGES.md", "main\n")
        self.assertFalse((worktree / "personal" / "claude" / "LANGUAGES.md").exists())
        self.ok(self.run_install(script=worktree / "install.sh"))
        self.assertEqual((self.target / "LANGUAGES.md").read_text(), "main\n")

    def test_second_run_waits_for_the_lock(self):
        self.target.mkdir()
        with open(self.target / ".install.lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            r = self.run_install()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn(LOCKED, r.stderr.splitlines())
        self.assertFalse((self.target / "settings.json").exists())

    def test_unsafe_state_entries_are_skipped(self):
        rows = (("claude", "../x", "x"), ("launchd", "../a.plist", "home/Library/a.plist"))
        for key, entry, victim in rows:
            with self.subTest(f"{key} {entry!r}"):
                self.use_folder(self.root / key)
                self.write_state(json.dumps({"claude": [], "launchd": [], key: [entry]}))
                kept = self.folder / victim
                kept.parent.mkdir(parents=True, exist_ok=True)
                kept.write_text("keep\n")
                self.ok(self.run_install())
                self.assertEqual(kept.read_text(), "keep\n")
        with self.subTest("damaged"):
            self.use_folder(self.root / "damaged")
            self.write_state("{")
            self.ok(self.run_install())
            self.assertEqual(self.state(), {"claude": [], "launchd": []})

    def test_no_module_from_the_working_folder(self):
        marker = self.folder / "imported"
        cwd = self.folder / "cwd"
        cwd.mkdir()
        for name in ("json", "fcntl"):
            (cwd / f"{name}.py").write_text(f"open({str(marker)!r}, 'w').close()\n")
        self.fake(self.bin / "rtk", "#!/bin/sh\nexit 0\n")
        self.fake(self.bin / "claude", "#!/bin/sh\nexit 0\n")
        r = self.run_install(plugins=True, skip_deps=False, path=str(self.bin), cwd=cwd)
        self.ok(r)
        self.assertFalse(marker.exists(), r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
