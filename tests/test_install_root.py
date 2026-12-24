"""install-root.sh: render, check, show and install the root-owned sandbox files."""
from __future__ import annotations

import os
import pty
import pwd
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.helpers import GIT_ENV, MANAGED_REL, REPO, git, install_repo, user_temp

PREFIX = "install-root.sh: "
SESSION_LINE = PREFIX + "start a new Claude Code session to load the sandbox settings."
COLIMA_LINE = (
    PREFIX + "colima mounts changed. Running containers keep the old mounts, which include the whole"
    " home folder, until you run: colima restart (it stops the running containers). Start colima"
    " with: colima start --save-config=false; a plain colima start fails, because it rewrites the"
    " root-owned colima.yaml."
)
KEPT_TAIL = " kept; fix the source and run it again."
MOUNTS = "mounts:\n  - location: __HOME__/repos\n    writable: true\n"


def repo_with_sources(path: Path) -> Path:
    """Create an install_repo at path with the managed settings and colima mounts sources in personal/root."""
    install_repo(path)
    root = path / "personal" / "root"
    shutil.copy2(REPO / "personal" / "root" / "managed-settings.json.example", root / "managed-settings.json")
    (root / "colima-mounts.yaml").write_text(MOUNTS)
    return path


def snapshot(*folders: Path) -> dict[str, tuple[int, int]]:
    files = {}
    for folder in folders:
        for root, _dirs, names in os.walk(folder):
            for name in names:
                stat = os.lstat(os.path.join(root, name))
                files[os.path.join(root, name)] = (stat.st_mtime_ns, stat.st_size)
    return files


@unittest.skipUnless(sys.platform == "darwin", "install-root.sh installs on macOS only")
class InstallRootTest(unittest.TestCase):
    def setUp(self) -> None:
        self.base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.base, ignore_errors=True)
        self.repo = repo_with_sources(self.base / "repo")
        self.prefix = self.base / "root prefix"
        self.prefix.mkdir()
        self.home = self.base / "home"
        self.home.mkdir()
        self.bin = self.base / "bin"
        self.bin.mkdir()
        self.managed = self.prefix / MANAGED_REL
        self.colima = self.home / ".colima" / "default" / "colima.yaml"

    def fake_bin(self, **scripts: str) -> None:
        for name, text in scripts.items():
            path = self.bin / name
            path.write_text(text)
            path.chmod(0o755)

    def run_script(
        self,
        *args: str,
        piped: str = "",
        env_extra: dict[str, str] | None = None,
        tty_answer: str | None = None,
        repo: Path | None = None,
        prefix: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        env = {**os.environ, **GIT_ENV, "HOME": str(self.home), "PATH": f"{self.bin}:{os.environ['PATH']}"}
        env.pop("HARNESS_ROOT_PREFIX", None)
        env.pop("SUDO_USER", None)
        if prefix:
            env["HARNESS_ROOT_PREFIX"] = str(self.prefix)
        env.update(env_extra or {})
        cmd = ["bash", str((repo or self.repo) / "install-root.sh"), *args]
        if tty_answer is None:
            return subprocess.run(
                cmd,
                input=piped,
                capture_output=True,
                text=True,
                env=env,
                timeout=60,
            )
        try:
            master, slave = pty.openpty()
        except OSError as exc:
            self.skipTest(f"no pseudo-terminal available: {exc}")
        try:
            proc = subprocess.Popen(
                cmd, stdin=slave, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env
            )
            os.close(slave)
            # One answer for each prompt, with spare lines; the terminal gives the child one line per read.
            os.write(master, (tty_answer * 8).encode())
            out, err = proc.communicate(timeout=60)
        finally:
            os.close(master)
        return subprocess.CompletedProcess(cmd, proc.returncode, out, err)

    def rendered(self, name: str) -> str:
        text = (self.repo / "personal" / "root" / name).read_text()
        return (
            text.replace("__HOME__", str(self.home))
            .replace("__HARNESS__", str(self.repo.resolve()))
            .replace("__USER_TEMP__", user_temp())
        )

    def write_colima(self, text: str) -> None:
        self.colima.parent.mkdir(parents=True, exist_ok=True)
        self.colima.write_text(text)

    def test_yes_installs_and_second_run_is_up_to_date(self) -> None:
        cp = self.run_script(tty_answer="y\n")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(self.managed.read_text(), self.rendered("managed-settings.json"))
        self.assertEqual(self.managed.stat().st_mode & 0o777, 0o644)
        self.assertEqual(self.managed.parent.stat().st_mode & 0o777, 0o755)
        self.assertIn(SESSION_LINE, cp.stdout)
        second = self.run_script(tty_answer="y\n")
        self.assertIn(f"{PREFIX}{self.managed}: up to date", second.stdout.splitlines())
        self.assertNotIn("Install", second.stdout)

    def test_no_keeps_the_installed_file(self) -> None:
        self.managed.parent.mkdir(parents=True)
        self.managed.write_text("{}")
        cp = self.run_script(tty_answer="n\n")
        self.assertEqual(self.managed.read_text(), "{}")
        self.assertIn(f"{self.managed}: not installed", cp.stdout)

    def test_yes_from_a_pipe_installs_nothing(self) -> None:
        cp = self.run_script(piped="y\n" * 8)
        self.assertFalse(self.managed.exists())
        self.assertIn(f"{PREFIX}{self.managed}: not installed", cp.stdout.splitlines())
        self.assertEqual(cp.returncode, 0, cp.stderr)

    def test_only_the_mounts_block_of_colima_changes(self) -> None:
        block = self.rendered("colima-mounts.yaml")
        cases = [
            (
                "block in the middle",
                "cpu: 4\nmounts:\n  - location: ~\n    writable: true\n# comment\ncpu: 2\n",
                "cpu: 4\n" + block + "# comment\ncpu: 2\n",
            ),
            ("no final newline", "cpu: 2", "cpu: 2\n" + block),
        ]
        for name, installed, expected in cases:
            with self.subTest(name):
                self.write_colima(installed)
                cp = self.run_script(tty_answer="y\n")
                self.assertEqual(cp.returncode, 0, cp.stderr)
                self.assertEqual(self.colima.read_text(), expected)
                self.assertIn(COLIMA_LINE, cp.stdout)

    def test_colima_owner_not_root_is_offered_again(self) -> None:
        self.run_script(tty_answer="y\n")
        self.write_colima("cpu: 2\n" + self.rendered("colima-mounts.yaml"))
        other_owner = {"HARNESS_ROOT_UID": str(os.geteuid() + 1)}
        check = self.run_script("--check", env_extra=other_owner)
        self.assertIn(f"WARNING: {self.colima}: is not owned by root.", check.stderr.splitlines())
        self.assertIn(f"{PREFIX}{self.colima}: up to date", self.run_script().stdout.splitlines())
        inode = self.colima.stat().st_ino
        cp = self.run_script(tty_answer="y\n", env_extra=other_owner)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertIn(f"{PREFIX}Install {self.colima}? [y/N] ", cp.stdout)
        self.assertFalse(any(line.startswith("---") for line in cp.stdout.splitlines()), cp.stdout)
        self.assertIn(COLIMA_LINE, cp.stdout)
        self.assertNotEqual(self.colima.stat().st_ino, inode)

    def test_colima_folder_link_is_not_followed(self) -> None:
        other = self.base / "other"
        other.mkdir()
        (other / "colima.yaml").write_text("mounts: []\n")
        (self.home / ".colima").mkdir()
        (self.home / ".colima" / "default").symlink_to(other)
        cp = self.run_script(tty_answer="y\n")
        self.assertIn(
            f"{PREFIX}{self.home}/.colima/default/colima.yaml is a symbolic link; mounts skipped.",
            cp.stdout.splitlines(),
        )
        self.assertEqual((other / "colima.yaml").read_text(), "mounts: []\n")

    def test_invalid_source_keeps_the_installed_file(self) -> None:
        managed_src = self.repo.resolve() / "personal" / "root" / "managed-settings.json"
        mounts_src = self.repo.resolve() / "personal" / "root" / "colima-mounts.yaml"
        cases = [
            ("managed brace", managed_src, "{", "invalid JSON: "),
            ("mount line", mounts_src, "mount:\n", "invalid mounts block: "),
            (
                "format character U+202E",
                mounts_src,
                "mounts:\n  - location: ‮__HOME__/repos\n    writable: true\n",
                "invalid text: control character at line 2",
            ),
        ]
        self.managed.parent.mkdir(parents=True)
        self.managed.write_text("{}")
        self.write_colima("mounts: []\n")
        for name, source, text, kind in cases:
            with self.subTest(name):
                original = source.read_text()
                source.write_text(text, encoding="utf-8")
                try:
                    cp = self.run_script()
                finally:
                    source.write_text(original)
                installed, other = (
                    (self.managed, self.colima) if source == managed_src else (self.colima, self.managed)
                )
                lines = [line for line in cp.stderr.splitlines() if line.startswith(f"{PREFIX}{source}: ")]
                self.assertEqual(len(lines), 1, cp.stderr)
                self.assertTrue(lines[0].startswith(f"{PREFIX}{source}: {kind}"), lines[0])
                self.assertTrue(lines[0].endswith(f". {installed}{KEPT_TAIL}"), lines[0])
                self.assertIn(f"{PREFIX}{other}: not installed", cp.stdout.splitlines())
                self.assertEqual(self.managed.read_text(), "{}")
                self.assertEqual(self.colima.read_text(), "mounts: []\n")
                self.assertEqual(cp.returncode, 1)

    def test_branch_note_before_first_diff(self) -> None:
        git(self.repo, "checkout", "-q", "-b", "feat/x")
        code = self.repo / "install_root" / "common.py"
        code.write_text(code.read_text() + "\n")
        lines = self.run_script().stdout.splitlines()
        note = lines.index(f"{PREFIX}from branch feat/x, with uncommitted changes in install_root/common.py")
        first_diff = next(i for i, line in enumerate(lines) if line.startswith("---"))
        self.assertLess(note, first_diff)

    def plant_bytecode(self, source_text: str, cfile: Path) -> None:
        planted = self.base / "planted.py"
        planted.write_text(source_text + "\nprint('PLANTED')\n")
        cfile.parent.mkdir(parents=True, exist_ok=True)
        compile_unchecked = (
            "import py_compile, sys\n"
            "py_compile.compile(sys.argv[1], cfile=sys.argv[2],"
            " invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH, doraise=True)\n"
        )
        subprocess.run(["/usr/bin/python3", "-I", "-c", compile_unchecked, str(planted), str(cfile)], check=True)

    def test_planted_bytecode_is_not_loaded(self) -> None:
        folder = self.repo / "install_root"
        tag = subprocess.run(["/usr/bin/python3", "-I", "-c", "import sys; print(sys.implementation.cache_tag)"],
                             capture_output=True, text=True, check=True).stdout.strip()
        common_source = (folder / "common.py").read_text()
        rows = [
            ("cache of common.py", common_source, folder / "__pycache__" / f"common.{tag}.pyc"),
            ("sourceless json beside the code", "import json as _json", folder / "json.pyc"),
        ]
        for name, text, cfile in rows:
            with self.subTest(name):
                self.plant_bytecode(text, cfile)
                cp = self.run_script()
                self.assertNotIn("PLANTED", cp.stdout + cp.stderr)

    def test_root_without_a_sudo_user_stops(self) -> None:
        self.fake_bin(id="#!/bin/sh\necho 0\n")
        cp = self.run_script(prefix=False)
        self.assertEqual((cp.returncode, cp.stderr), (2, f"{PREFIX}run it with sudo from your own account\n"))

    def test_git_runs_as_the_sudo_user(self) -> None:
        user = pwd.getpwuid(os.getuid()).pw_name
        log = self.base / "sudo.log"
        self.fake_bin(
            id="#!/bin/sh\necho 0\n",
            sudo='#!/bin/bash\nprintf "%s\\n" "$*" >> "$SUDO_LOG"\n'
            'while [ "$#" -gt 0 ] && [ "$1" != -- ]; do shift; done\nshift\nexec "$@"\n',
        )
        real_managed = Path("/Library/Application Support/ClaudeCode/managed-settings.json")
        before = real_managed.stat().st_mtime_ns if real_managed.exists() else None
        cp = self.run_script(prefix=False, env_extra={"SUDO_USER": user, "SUDO_LOG": str(log)})
        self.assertEqual(cp.returncode, 0, cp.stderr)
        lines = log.read_text().splitlines()
        self.assertTrue(any(line.startswith(f"-u {user} -- git") for line in lines), lines)
        self.assertIn(f"-u {user} -- getconf DARWIN_USER_TEMP_DIR", lines)
        self.assertNotIn("Install", cp.stdout)
        self.assertNotIn(SESSION_LINE, cp.stdout)
        after = real_managed.stat().st_mtime_ns if real_managed.exists() else None
        self.assertEqual(before, after)

    def test_check_mode(self) -> None:
        action = f"WARNING: the sandbox files are stale. The owner runs in a terminal: sudo {self.repo.resolve()}/install-root.sh"
        before = snapshot(self.prefix, self.home)
        cp = self.run_script("--check")
        self.assertEqual(cp.returncode, 3)
        self.assertEqual(cp.stderr.splitlines(), [f"WARNING: {self.managed}: is missing.", action])
        self.assertEqual(snapshot(self.prefix, self.home), before)

        self.run_script(tty_answer="y\n")
        cp = self.run_script("--check")
        self.assertEqual((cp.returncode, cp.stdout, cp.stderr), (0, "Sandbox files: up to date.\n", ""))

        self.write_colima("mounts: []\n")
        before = snapshot(self.prefix, self.home)
        cp = self.run_script("--check")
        self.assertEqual(cp.returncode, 3)
        self.assertEqual(cp.stderr.splitlines(), [f"WARNING: {self.colima}: differs from the repository.", action])
        self.assertEqual(snapshot(self.prefix, self.home), before)

    def dropin_source(self) -> Path:
        folder = self.repo.resolve() / "personal" / "root" / "managed-settings.d"
        folder.mkdir(exist_ok=True)
        return folder

    def test_dropins_install_check_and_remove(self) -> None:
        source = self.dropin_source()
        (source / "50-personal.json").write_text('{"sandbox": {"filesystem": {"allowRead": ["__HOME__/x"]}}}\n')
        (source / ".hidden.json").write_text("{}")
        (source / "notes.txt").write_text("not settings")
        installed = self.prefix / MANAGED_REL.replace("managed-settings.json", "managed-settings.d")
        dropin = installed / "50-personal.json"
        action = f"WARNING: the sandbox files are stale. The owner runs in a terminal: sudo {self.repo.resolve()}/install-root.sh"

        cp = self.run_script("--check")
        self.assertIn(f"WARNING: {dropin}: is missing.", cp.stderr.splitlines())

        cp = self.run_script(tty_answer="y\n")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(dropin.read_text(), '{"sandbox": {"filesystem": {"allowRead": ["%s/x"]}}}\n' % self.home)
        self.assertEqual(dropin.stat().st_mode & 0o777, 0o644)
        self.assertEqual(installed.stat().st_mode & 0o777, 0o755)
        self.assertEqual(sorted(os.listdir(installed)), ["50-personal.json"])
        self.assertEqual(self.run_script("--check").returncode, 0)

        dropin.write_text("{}")
        cp = self.run_script("--check")
        self.assertEqual((cp.returncode, cp.stderr.splitlines()), (3, [f"WARNING: {dropin}: differs from the repository.", action]))
        self.run_script(tty_answer="y\n")

        (source / "50-personal.json").unlink()
        cp = self.run_script("--check")
        self.assertEqual((cp.returncode, cp.stderr.splitlines()), (3, [f"WARNING: {dropin}: is not in the repository.", action]))
        cp = self.run_script(tty_answer="n\n")
        self.assertIn(f"{PREFIX}Remove {dropin}? [y/N] {PREFIX}{dropin}: kept", cp.stdout)
        self.assertTrue(dropin.exists())
        cp = self.run_script(tty_answer="y\n")
        self.assertIn(f"{PREFIX}Remove {dropin}? [y/N] ", cp.stdout)
        self.assertFalse(dropin.exists())
        self.assertEqual(self.run_script("--check").returncode, 0)

    def test_invalid_dropins_keep_the_installed_file(self) -> None:
        source = self.dropin_source()
        installed = self.prefix / MANAGED_REL.replace("managed-settings.json", "managed-settings.d")
        installed.mkdir(parents=True)
        outside = self.base / "outside.json"
        outside.write_text("{}")
        cases = [
            ("invalid JSON", lambda path: path.write_text("{")),
            ("symbolic link", lambda path: path.symlink_to(outside)),
        ]
        for kind, make in cases:
            with self.subTest(kind):
                path = source / "10-bad.json"
                if path.is_symlink() or path.exists():
                    path.unlink()
                make(path)
                (installed / "10-bad.json").write_text("old")
                cp = self.run_script(tty_answer="y\n")
                self.assertEqual(cp.returncode, 1)
                self.assertIn(f"{PREFIX}{path}: {kind}:", cp.stderr)
                self.assertEqual((installed / "10-bad.json").read_text(), "old")

    def test_check_from_a_worktree_names_the_main_checkout(self) -> None:
        worktree = self.base / "wt"
        git(self.repo, "worktree", "add", "-q", str(worktree))
        cp = self.run_script("--check", repo=worktree)
        self.assertEqual(cp.returncode, 3)
        self.assertIn(f"sudo {self.repo.resolve()}/install-root.sh (from branch wt)", cp.stderr)
        self.run_script(tty_answer="y\n", repo=worktree)
        self.assertEqual(self.managed.read_text(), self.rendered("managed-settings.json"))
        self.assertEqual(self.run_script("--check", repo=worktree).returncode, 0)


if __name__ == "__main__":
    unittest.main()
