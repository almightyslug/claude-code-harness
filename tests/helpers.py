"""Shared helpers for hook and tool tests."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
HOOKS = REPO / "claude" / "hooks"
TOOLS = REPO / "claude" / "tools"
MANAGED_REL = "Library/Application Support/ClaudeCode/managed-settings.json"
INSTALL_PATHS = (
    "install.sh", "install-root.sh", ".gitignore", "install_root", "install_home", "launchd", "claude", "personal",
)

GIT_ENV = {
    "GIT_AUTHOR_NAME": "Test",
    "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "Test",
    "GIT_COMMITTER_EMAIL": "test@example.com",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    # Background maintenance writes into a test repository while the test removes it.
    "GIT_CONFIG_COUNT": "1",
    "GIT_CONFIG_KEY_0": "maintenance.auto",
    "GIT_CONFIG_VALUE_0": "false",
}


def run_hook(
    name: str,
    payload: dict,
    home: Path,
    env: dict | None = None,
    args: list[str] | None = None,
) -> subprocess.CompletedProcess:
    """Run a hook from the repo with JSON on stdin, HOME set to home and the managed settings looked up under home."""
    interpreter = sys.executable if name.endswith(".py") else "bash"
    full_env = {**os.environ, **GIT_ENV, "HOME": str(home), "HARNESS_ROOT_PREFIX": str(home)}
    full_env.pop("HARNESS_STAGE_SESSION", None)
    full_env.update(env or {})
    return subprocess.run(
        [interpreter, str(HOOKS / name), *(args or [])],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env=full_env,
        timeout=60,
    )


def temp_home() -> Path:
    """Create a temporary home holding copies of the repo hooks and tools.

    The caller removes it with addCleanup(shutil.rmtree, home, ignore_errors=True).
    """
    home = Path(tempfile.mkdtemp())
    claude = home / ".claude"
    claude.mkdir()
    shutil.copytree(HOOKS, claude / "hooks")
    shutil.copytree(TOOLS, claude / "tools")
    return home


def install_models(home: Path) -> Path:
    """Copy the repo models file to home and return the copy."""
    target = home / ".claude" / "workflow" / "models.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(REPO / "claude" / "workflow" / "models.json", target)
    return target


def git_repo(path: Path) -> Path:
    """Initialise path as a git repo with one commit on main."""
    env = {**os.environ, **GIT_ENV}
    for cmd in (
        ["git", "init", "-q", "-b", "main"],
        ["git", "commit", "-q", "--allow-empty", "-m", "init"],
    ):
        subprocess.run(cmd, cwd=path, env=env, check=True, capture_output=True)
    return path


class HookCase(unittest.TestCase):
    """A temp home with the hooks, a git repository and a folder for TMPDIR."""

    def setUp(self) -> None:
        self.home = temp_home()
        self.repo = Path(tempfile.mkdtemp()).resolve()
        self.tmpdir = Path(tempfile.mkdtemp()).resolve()
        for folder in (self.home, self.repo, self.tmpdir):
            self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        git_repo(self.repo)


def write(repo: Path, path: str, text: str) -> None:
    """Write text to path under repo; create the missing folders."""
    target = repo / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text)


def git(cwd: Path, *args: str) -> None:
    """Run git with args in cwd under GIT_ENV."""
    subprocess.run(
        ["git", *args], cwd=cwd, env={**os.environ, **GIT_ENV}, check=True, capture_output=True, timeout=60
    )


def user_temp() -> str:
    """Return the per-user temp folder of macOS, else the default temp folder, with no final /."""
    if sys.platform != "darwin":
        return tempfile.gettempdir()
    return subprocess.run(
        ["getconf", "DARWIN_USER_TEMP_DIR"], capture_output=True, text=True, check=True, timeout=30
    ).stdout.rstrip("\n").removesuffix("/")


def install_repo(path: Path) -> Path:
    """Create a git repository at path, on main with one commit, with copies of the install files; return path.

    Only the files that git lists for REPO are copied, so ignored files never reach the copy.
    """
    listed = subprocess.run(
        ["git", "-C", str(REPO), "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--",
         *INSTALL_PATHS],
        capture_output=True, text=True, check=True, timeout=30,
    ).stdout.split("\0")
    path.mkdir(parents=True)
    for name in filter(None, listed):
        source = REPO / name
        # The index still lists a file that the working tree has deleted.
        if not source.is_symlink() and not source.is_file():
            continue
        target = path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target, follow_symlinks=False)
    git(path, "init", "-q", "-b", "main")
    git(path, "add", "--", *(name for name in INSTALL_PATHS if (path / name).exists()))
    git(path, "commit", "-q", "-m", "init")
    return path


def matching_root_prefix(home: Path, folder: Path, repo: Path) -> Path:
    """Write under folder the managed settings and drop-ins that install-root.sh of repo renders for home.

    Returns folder.
    """
    values = {"__HOME__": str(home), "__HARNESS__": os.path.realpath(repo), "__USER_TEMP__": user_temp()}
    root = repo / "personal" / "root"
    sources = []
    if (root / "managed-settings.json").is_file():
        sources.append((root / "managed-settings.json", folder / MANAGED_REL))
    dropins = root / "managed-settings.d"
    if dropins.is_dir():
        target = (folder / MANAGED_REL).with_name("managed-settings.d")
        sources += [
            (source, target / source.name)
            for source in sorted(dropins.glob("*.json"))
            if not source.name.startswith(".")
        ]
    for source, installed in sources:
        text = source.read_text()
        for placeholder, value in values.items():
            text = text.replace(placeholder, json.dumps(value)[1:-1])
        installed.parent.mkdir(parents=True, exist_ok=True)
        installed.write_text(text)
    return folder


def hook_json(cp: subprocess.CompletedProcess) -> dict:
    """Parse hook stdout as JSON; empty stdout gives {}."""
    return json.loads(cp.stdout) if cp.stdout.strip() else {}


def bash_guard_output(command: str, cwd: Path, home: Path, env: dict | None = None) -> dict:
    """Run bash_guard.py on a PreToolUse Bash call of session A and return its parsed output."""
    payload = {"hook_event_name": "PreToolUse", "session_id": "A", "cwd": str(cwd), "tool_name": "Bash",
               "tool_input": {"command": command}}
    return hook_json(run_hook("bash_guard.py", payload, home, env=env))
