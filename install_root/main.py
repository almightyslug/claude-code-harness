"""Entry point of the root installer that install-root.sh runs with python3 -I."""
import importlib.util
import os
import pwd
import sys


def load(name):
    """Load name.py from the folder of this file by its full path, never through sys.path."""
    path = os.path.join(os.path.dirname(os.path.realpath(__file__)), name + ".py")
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)


for sibling in ("common", "repo", "text", "files"):
    load(sibling)

from common import COLIMA_NAME, Context, DROPIN_DIR, InvalidSource, MANAGED_DIR, MANAGED_NAME, fail, say  # noqa: E402
from repo import branch_note, harness_path, user_temp  # noqa: E402
from text import mounts_block, settings_text  # noqa: E402
from files import (  # noqa: E402
    check_colima,
    check_dropins,
    check_managed,
    dropin_folder,
    install_colima,
    install_dropins,
    install_managed,
    read_dropins,
)


NO_MANAGED_LINE = (
    "No personal/root/managed-settings.json: no sandbox is installed. See personal/root/managed-settings.json.example."
)
OLD_DROPIN_LINE = (
    "claude/root/managed-settings.d/ is no longer read. Move its files to personal/root/managed-settings.d/"
    " and run install-root.sh again; answer no to the removal below until then."
)


def fail_kept(source, error, installed):
    fail("%s: %s: %s. %s kept; fix the source and run it again." % (source, error.kind, error.message, installed))


def read_source(path):
    try:
        with open(path, encoding="utf-8", errors="surrogateescape") as handle:
            return handle.read()
    except FileNotFoundError:
        return None


def has_old_dropins(harness):
    try:
        names = os.listdir(harness + "/claude/root/" + DROPIN_DIR)
    except (FileNotFoundError, NotADirectoryError):
        return False
    return any(not name.startswith(".") for name in names)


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
    # personal/ is git-ignored, so a worktree has none: read it from the main checkout.
    root = harness + "/personal/root/"
    sources = [
        (
            root + MANAGED_NAME,
            prefix + MANAGED_DIR + "/" + MANAGED_NAME,
            settings_text,
            install_managed,
            check_managed,
            NO_MANAGED_LINE,
        ),
        (
            root + "colima-mounts.yaml",
            ctx.home + "/.colima/default/" + COLIMA_NAME,
            mounts_block,
            install_colima,
            check_colima,
            None,
        ),
    ]
    texts = [read_source(entry[0]) for entry in sources]
    dropin_source = root + DROPIN_DIR
    invalid = False
    try:
        dropins = read_dropins(dropin_source)
    except InvalidSource as error:
        fail_kept(dropin_source, error, dropin_folder(ctx))
        invalid = True
        dropins = None
    dropin_texts = [text for _name, text in dropins or [] if isinstance(text, str)]
    values = {"HOME": ctx.home, "HARNESS": harness, "USER_TEMP": ""}
    if any("__USER_TEMP__" in text for text in texts + dropin_texts if text is not None):
        values["USER_TEMP"] = user_temp(run_as)
        if values["USER_TEMP"] is None:
            fail("getconf DARWIN_USER_TEMP_DIR gave no absolute path; nothing installed.")
            return 1
    stale = []
    for (source, installed, render, install, check, missing_line), text in zip(sources, texts):
        if text is None:
            if missing_line and mode == "install":
                say(missing_line)
            continue
        try:
            new = render(text, values)
        except InvalidSource as error:
            fail_kept(source, error, installed)
            invalid = True
            continue
        if mode == "install":
            install(ctx, new)
            continue
        reason = check(ctx, new)
        if reason is not None:
            stale.append("WARNING: %s: %s." % (installed, reason))
    rendered = {}
    kept = []
    for name, text in dropins or []:
        try:
            if isinstance(text, InvalidSource):
                raise text
            rendered[name] = settings_text(text, values)
        except InvalidSource as error:
            fail_kept(dropin_source + "/" + name, error, dropin_folder(ctx) + "/" + name)
            invalid = True
            kept.append(name)
    if mode == "install" and has_old_dropins(harness):
        say(OLD_DROPIN_LINE)
    if dropins is not None and mode == "install":
        install_dropins(ctx, rendered, kept)
    elif dropins is not None:
        stale +=["WARNING: %s: %s." % found for found in check_dropins(ctx, rendered, kept)]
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
