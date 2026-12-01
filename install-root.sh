#!/usr/bin/env bash
# Install the root-owned sandbox files from claude/root: the managed settings of Claude Code and the colima mounts.
# Usage: sudo ./install-root.sh    (shows a diff and asks before each install)
#        ./install-root.sh --check (any user, writes nothing; exit 3 when a file is stale)
# HARNESS_ROOT_PREFIX=<folder> puts the managed settings under <folder> and skips the root checks and chown.
# With it, HARNESS_ROOT_UID=<uid> sets the owner that counts as root (default: the effective user).
set -euo pipefail

mode=install
if [ "${1:-}" = --check ]; then
  mode=check
fi
script_dir="$(cd -- "$(dirname -- "$0")" && pwd)"

if [ "$(uname -s)" != Darwin ]; then
  [ "$mode" = check ] || echo "install-root.sh: macOS only, nothing installed."
  exit 0
fi

run_as=""
if [ "$mode" = install ] && [ -z "${HARNESS_ROOT_PREFIX:-}" ]; then
  if [ "$(id -u)" != 0 ]; then
    echo "install-root.sh: run it with sudo" >&2
    exit 2
  fi
  if [ -z "${SUDO_USER:-}" ] || [ "$SUDO_USER" = root ]; then
    echo "install-root.sh: run it with sudo from your own account" >&2
    exit 2
  fi
  run_as="$SUDO_USER"
fi

program="$(cat <<'PY'
import collections
import difflib
import json
import os
import pwd
import re
import secrets
import subprocess
import sys
import unicodedata

Context = collections.namedtuple("Context", "prefix home chown root_uid")
PREFIX = "install-root.sh: "
MANAGED_DIR = "/Library/Application Support/ClaudeCode"
MANAGED_NAME = "managed-settings.json"
COLIMA_NAME = "colima.yaml"
DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
PLACEHOLDER = re.compile(r"__(HOME|HARNESS|USER_TEMP)__")
# A control (Cc) or format (Cf) character other than a newline can move the cursor or reorder
# the text, and so hide or change a diff line on the terminal.
HIDING_CATEGORIES = ("Cc", "Cf")
LOCATION = re.compile(r"[ -]*location: /")
SESSION_LINE = "start a new Claude Code session to load the sandbox settings."
COLIMA_LINE = (
    "colima mounts changed. Running containers keep the old mounts, which include the whole home"
    " folder, until you run: colima restart (it stops the running containers). Start colima with:"
    " colima start --save-config=false; a plain colima start fails, because it rewrites the"
    " root-owned colima.yaml."
)


class InvalidSource(Exception):
    def __init__(self, kind, message):
        super().__init__(kind, message)
        self.kind = kind
        self.message = message


def say(text):
    print(PREFIX + text)


def fail(text):
    print(PREFIX + text, file=sys.stderr)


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
    status = git(script_dir, run_as, "status", "--porcelain", "--", "install-root.sh", "claude/root/")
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


def split_lines(text):
    parts = text.split("\n")
    lines = [part + "\n" for part in parts[:-1]]
    if parts[-1]:
        lines.append(parts[-1])
    return lines


def control_line(text):
    for index, char in enumerate(text):
        if char != "\n" and unicodedata.category(char) in HIDING_CATEGORIES:
            return text.count("\n", 0, index) + 1
    return None


def rendered_source(text, values, encode):
    if not text.strip():
        raise InvalidSource("empty", "the file has no text")
    rendered = PLACEHOLDER.sub(lambda found: encode(values[found.group(1)]), text)
    for candidate in (text, rendered):
        line = control_line(candidate)
        if line is not None:
            raise InvalidSource("invalid text", "control character at line %d" % line)
    return rendered


def settings_text(text, values):
    rendered = rendered_source(text, values, lambda value: json.dumps(value)[1:-1])
    try:
        data = json.loads(rendered)
    except ValueError as error:
        raise InvalidSource("invalid JSON", str(error)) from error
    if not isinstance(data, dict):
        raise InvalidSource("invalid JSON", "not an object")
    return rendered


def mounts_block(text, values):
    rendered = rendered_source(text, values, lambda value: value)
    lines = rendered.rstrip("\n").split("\n")
    if lines[0] != "mounts:":
        raise InvalidSource("invalid mounts block", 'line 1 is not "mounts:"')
    for number, line in enumerate(lines[1:], start=2):
        if not line.startswith((" ", "-")):
            raise InvalidSource("invalid mounts block", 'line %d does not start with a space or "-"' % number)
    if not any(LOCATION.match(line) for line in lines):
        raise InvalidSource("invalid mounts block", 'no "location: /" line in lines 1 to %d' % len(lines))
    return "\n".join(lines) + "\n"


def block_span(lines):
    for start, line in enumerate(lines):
        if line.startswith("mounts:"):
            end = start + 1
            while end < len(lines) and lines[end][:1] in (" ", "-"):
                end += 1
            return start, end
    return None


def with_block(text, block):
    lines = split_lines(text)
    span = block_span(lines)
    if span is None:
        return text + ("" if not text or text.endswith("\n") else "\n") + block
    start, end = span
    return "".join(lines[:start]) + block + "".join(lines[end:])


def installed_block(text):
    lines = split_lines(text)
    span = block_span(lines)
    if span is None:
        return ""
    return "".join(lines[span[0]:span[1]]).rstrip("\n") + "\n"


def decode(data):
    return data.decode("utf-8", "surrogateescape")


def read_at(dir_fd, name):
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=dir_fd)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as handle:
        return decode(handle.read())


def read_path(path):
    try:
        with open(path, "rb") as handle:
            return decode(handle.read())
    except FileNotFoundError:
        return None


def write_at(dir_fd, name, text, chown):
    tmp = ".%s.%s.tmp" % (name, secrets.token_hex(8))
    fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600, dir_fd=dir_fd)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(text.encode("utf-8", "surrogateescape"))
            handle.flush()
            os.fsync(handle.fileno())
            os.fchmod(handle.fileno(), 0o644)
            if chown:
                os.fchown(handle.fileno(), 0, 0)
        os.replace(tmp, name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
    except BaseException:
        try:
            os.unlink(tmp, dir_fd=dir_fd)
        except FileNotFoundError:
            pass
        raise


def ask(question):
    if not sys.stdin.isatty():
        return False
    sys.stdout.write(PREFIX + question)
    sys.stdout.flush()
    return sys.stdin.readline().strip() in ("y", "Y")


def approved(path, old, new, owner_is_root=True):
    if old == new and owner_is_root:
        say(path + ": up to date")
        return False
    for line in difflib.unified_diff(split_lines(old or ""), split_lines(new), path, path):
        sys.stdout.write(line if line.endswith("\n") else line + "\n")
    if ask("Install %s? [y/N] " % path):
        return True
    say(path + ": not installed")
    return False


def install_managed(ctx, text):
    folder = ctx.prefix + MANAGED_DIR
    path = folder + "/" + MANAGED_NAME
    if not approved(path, read_path(path), text):
        return
    if not os.path.isdir(folder):
        os.makedirs(folder, mode=0o755, exist_ok=True)
        os.chmod(folder, 0o755)
    dir_fd = os.open(folder, DIR_FLAGS)
    try:
        write_at(dir_fd, MANAGED_NAME, text, ctx.chown)
    finally:
        os.close(dir_fd)
    say(SESSION_LINE)


def colima_target(home):
    folder = home + "/.colima/default"
    path = folder + "/" + COLIMA_NAME
    if not os.path.lexists(path):
        say("no colima profile at %s; mounts skipped. After the first colima start, run it again." % path)
        return None
    expected = os.path.join(os.path.realpath(home), ".colima", "default")
    if os.path.realpath(folder) != expected or os.path.islink(path):
        say("%s is a symbolic link; mounts skipped." % path)
        return None
    return folder


def install_colima(ctx, block):
    folder = colima_target(ctx.home)
    if folder is None:
        return
    dir_fd = os.open(folder, DIR_FLAGS)
    try:
        old = read_at(dir_fd, COLIMA_NAME) or ""
        new = with_block(old, block)
        owner = os.stat(COLIMA_NAME, dir_fd=dir_fd, follow_symlinks=False).st_uid
        if not approved(folder + "/" + COLIMA_NAME, old, new, owner == ctx.root_uid):
            return
        write_at(dir_fd, COLIMA_NAME, new, ctx.chown)
    finally:
        os.close(dir_fd)
    say(COLIMA_LINE)


def check_colima(ctx, block):
    path = ctx.home + "/.colima/default/" + COLIMA_NAME
    text = read_path(path)
    if text is None:
        return None
    if installed_block(text) != block:
        return "differs from the repository"
    if os.stat(path).st_uid != ctx.root_uid:
        return "is not owned by root"
    return None


def check_managed(ctx, text):
    installed = read_path(ctx.prefix + MANAGED_DIR + "/" + MANAGED_NAME)
    if installed is None:
        return "is missing"
    return None if installed == text else "differs from the repository"


def main(mode, script_dir, run_as):
    prefix = os.environ.get("HARNESS_ROOT_PREFIX", "")
    ctx = Context(
        prefix=prefix,
        home=pwd.getpwnam(run_as).pw_dir if run_as else os.environ["HOME"],
        chown=not prefix,
        root_uid=int(os.environ.get("HARNESS_ROOT_UID", os.geteuid())) if prefix else 0,
    )
    harness = harness_path(script_dir, run_as)
    note = branch_note(script_dir, run_as)
    if note and mode == "install":
        say(note)
    root = script_dir + "/claude/root/"
    sources = [
        (
            root + MANAGED_NAME,
            prefix + MANAGED_DIR + "/" + MANAGED_NAME,
            settings_text,
            install_managed,
            check_managed,
        ),
        (
            root + "colima-mounts.yaml",
            ctx.home + "/.colima/default/" + COLIMA_NAME,
            mounts_block,
            install_colima,
            check_colima,
        ),
    ]
    texts = []
    for source, _installed, _render, _install, _check in sources:
        with open(source, encoding="utf-8", errors="surrogateescape") as handle:
            texts.append(handle.read())
    values = {"HOME": ctx.home, "HARNESS": harness, "USER_TEMP": ""}
    if any("__USER_TEMP__" in text for text in texts):
        values["USER_TEMP"] = user_temp(run_as)
        if values["USER_TEMP"] is None:
            fail("getconf DARWIN_USER_TEMP_DIR gave no absolute path; nothing installed.")
            return 1
    invalid = False
    stale = []
    for (source, installed, render, install, check), text in zip(sources, texts):
        try:
            new = render(text, values)
        except InvalidSource as error:
            fail(
                "%s: %s: %s. %s kept; fix the source and run it again."
                % (source, error.kind, error.message, installed)
            )
            invalid = True
            continue
        if mode == "install":
            install(ctx, new)
            continue
        reason = check(ctx, new)
        if reason is not None:
            stale.append("WARNING: %s: %s." % (installed, reason))
    if mode == "install":
        return 1 if invalid else 0
    if stale:
        action = "WARNING: the sandbox files are stale. The owner runs in a terminal: sudo %s/install-root.sh" % harness
        for line in stale + [action + (" (%s)" % note if note else "")]:
            print(line, file=sys.stderr)
    if invalid:
        return 1
    if stale:
        return 3
    print("Sandbox files: up to date.")
    return 0


sys.stdout.reconfigure(line_buffering=True, errors="backslashreplace")
sys.exit(main(sys.argv[1], sys.argv[2], sys.argv[3]))
PY
)"

exec /usr/bin/python3 -I -c "$program" "$mode" "$script_dir" "$run_as"
