"""Shared helpers for hook and tool tests."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
HOOKS = REPO / "claude" / "hooks"
TOOLS = REPO / "claude" / "tools"
MANAGED_REL = "Library/Application Support/ClaudeCode/managed-settings.json"

GIT_ENV = {
    "GIT_AUTHOR_NAME": "Test",
    "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "Test",
    "GIT_COMMITTER_EMAIL": "test@example.com",
    "GIT_CONFIG_GLOBAL": "/dev/null",
}


def run_hook(
    name: str,
    payload: dict,
    home: Path,
    env: dict | None = None,
    args: list[str] | None = None,
) -> subprocess.CompletedProcess:
    """Run a hook from the repo with JSON on stdin and HOME set to home."""
    interpreter = sys.executable if name.endswith(".py") else "bash"
    full_env = {**os.environ, **GIT_ENV, "HOME": str(home)}
    full_env.pop("HERDR_ENV", None)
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


def main_checkout() -> Path:
    """Return the main checkout of the git repository that holds REPO."""
    common = subprocess.run(
        ["git", "-C", str(REPO), "rev-parse", "--path-format=absolute", "--git-common-dir"],
        capture_output=True, text=True, check=True, timeout=30,
    ).stdout.strip()
    return Path(common).resolve().parent


def matching_root_prefix(home: Path, folder: Path) -> Path:
    """Write under folder the managed settings that install-root.sh renders for home; return folder."""
    temp = subprocess.run(
        ["getconf", "DARWIN_USER_TEMP_DIR"], capture_output=True, text=True, check=True, timeout=30
    ).stdout.rstrip("\n").removesuffix("/")
    values = {"__HOME__": str(home), "__HARNESS__": str(main_checkout()), "__USER_TEMP__": temp}
    text = (REPO / "claude" / "root" / "managed-settings.json").read_text()
    for placeholder, value in values.items():
        text = text.replace(placeholder, json.dumps(value)[1:-1])
    managed = folder / MANAGED_REL
    managed.parent.mkdir(parents=True, exist_ok=True)
    managed.write_text(text)
    return folder


def hook_json(cp: subprocess.CompletedProcess) -> dict:
    """Parse hook stdout as JSON; empty stdout gives {}."""
    return json.loads(cp.stdout) if cp.stdout.strip() else {}
