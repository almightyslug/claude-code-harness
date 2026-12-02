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

from common import COLIMA_NAME, Context, InvalidSource, MANAGED_DIR, MANAGED_NAME, fail, say  # noqa: E402
from repo import branch_note, harness_path, user_temp  # noqa: E402
from text import mounts_block, settings_text  # noqa: E402
from files import check_colima, check_managed, install_colima, install_managed  # noqa: E402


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
