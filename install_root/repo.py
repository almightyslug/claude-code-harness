"""Git, getconf and other commands that the root installer runs as the sudo user."""
import os
import subprocess


def as_user(run_as, cmd):
    return ["sudo", "-u", run_as, "--", *cmd] if run_as else cmd


def git(script_dir, run_as, *args):
    cmd = as_user(run_as, ["git", "--no-optional-locks", "-C", script_dir, *args])
    return subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=30).stdout


def harness_path(script_dir, run_as):
    common = git(script_dir, run_as, "rev-parse", "--path-format=absolute", "--git-common-dir").strip()
    return os.path.dirname(os.path.realpath(common))


def branch_note(script_dir, run_as):
    branch = git(script_dir, run_as, "rev-parse", "--abbrev-ref", "HEAD").strip()
    status = git(script_dir, run_as, "status", "--porcelain", "--", "install-root.sh", "install_root/", "claude/root/")
    changed = sorted(line[3:].split(" -> ")[-1] for line in status.splitlines() if line)
    if branch == "main" and not changed:
        return ""
    note = "from branch " + branch
    if changed:
        note += ", with uncommitted changes in " + ", ".join(changed)
    return note


def user_temp(run_as):
    try:
        result = subprocess.run(
            as_user(run_as, ["getconf", "DARWIN_USER_TEMP_DIR"]), capture_output=True, text=True, timeout=30
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    value = result.stdout.rstrip("\n")
    if value.endswith("/"):
        value = value[:-1]
    if result.returncode != 0 or not os.path.isabs(value):
        return None
    return value
