"""Read, ask about, write and check the installed root files."""
import difflib
import errno
import os
import secrets
import stat
import sys

from common import (
    COLIMA_LINE,
    COLIMA_NAME,
    DIR_FLAGS,
    DROPIN_DIR,
    MANAGED_DIR,
    MANAGED_NAME,
    PREFIX,
    SESSION_LINE,
    InvalidSource,
    say,
)
from text import installed_block, split_lines, with_block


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
    make_folder(folder)
    dir_fd = os.open(folder, DIR_FLAGS)
    try:
        write_at(dir_fd, MANAGED_NAME, text, ctx.chown)
    finally:
        os.close(dir_fd)
    say(SESSION_LINE)


def make_folder(folder):
    if not os.path.isdir(folder):
        os.makedirs(folder, mode=0o755, exist_ok=True)
        os.chmod(folder, 0o755)


def dropin_names(dir_fd):
    """Return the names Claude Code merges from a managed-settings.d folder: *.json, not hidden."""
    return sorted(name for name in os.listdir(dir_fd) if name.endswith(".json") and not name.startswith("."))


def read_dropins(folder):
    """Return (name, text) for each drop-in in folder; text is an InvalidSource for a non-regular file.

    Raises InvalidSource when folder exists but is not a plain folder.
    """
    try:
        dir_fd = os.open(folder, DIR_FLAGS)
    except FileNotFoundError:
        return []
    except OSError as error:
        raise InvalidSource("not a plain folder", os.strerror(error.errno)) from error
    try:
        return [(name, read_regular(dir_fd, name)) for name in dropin_names(dir_fd)]
    finally:
        os.close(dir_fd)


def read_regular(dir_fd, name):
    # O_NONBLOCK: opening a FIFO for reading must not wait for a writer.
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)
    except OSError as error:
        if error.errno != errno.ELOOP:
            raise
        return InvalidSource("symbolic link", "the installer does not follow it")
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        return InvalidSource("not a regular file", "only plain files are installed")
    with os.fdopen(fd, "rb") as handle:
        return decode(handle.read())


def dropin_folder(ctx):
    return ctx.prefix + MANAGED_DIR + "/" + DROPIN_DIR


def installed_dropins(ctx):
    try:
        dir_fd = os.open(dropin_folder(ctx), DIR_FLAGS)
    except FileNotFoundError:
        return {}
    try:
        return {name: read_at(dir_fd, name) for name in dropin_names(dir_fd)}
    finally:
        os.close(dir_fd)


def install_dropins(ctx, rendered, kept):
    """Install the rendered drop-ins and offer to remove installed ones that have no source.

    kept names the drop-ins whose source is invalid: their installed file stays as it is.
    """
    folder = dropin_folder(ctx)
    old = installed_dropins(ctx)
    changed = False
    for name, text in sorted(rendered.items()):
        if not approved(folder + "/" + name, old.get(name), text):
            continue
        make_folder(folder)
        dir_fd = os.open(folder, DIR_FLAGS)
        try:
            write_at(dir_fd, name, text, ctx.chown)
        finally:
            os.close(dir_fd)
        changed = True
    for name in sorted(set(old) - set(rendered) - set(kept)):
        path = folder + "/" + name
        for line in difflib.unified_diff(split_lines(old[name] or ""), [], path, path):
            sys.stdout.write(line if line.endswith("\n") else line + "\n")
        if not ask("Remove %s? [y/N] " % path):
            say(path + ": kept")
            continue
        dir_fd = os.open(folder, DIR_FLAGS)
        try:
            os.unlink(name, dir_fd=dir_fd)
        finally:
            os.close(dir_fd)
        changed = True
    if changed:
        say(SESSION_LINE)


def check_dropins(ctx, rendered, kept):
    """Return (path, reason) for each drop-in that is missing, differs or has no source."""
    folder = dropin_folder(ctx)
    old = installed_dropins(ctx)
    stale = []
    for name, text in sorted(rendered.items()):
        if name not in old:
            stale.append((folder + "/" + name, "is missing"))
        elif old[name] != text:
            stale.append((folder + "/" + name, "differs from the repository"))
    for name in sorted(set(old) - set(rendered) - set(kept)):
        stale.append((folder + "/" + name, "is not in the repository"))
    return stale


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
