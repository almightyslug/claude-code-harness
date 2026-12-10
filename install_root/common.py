"""Constants, the source error and the output helpers of the root installer."""
import collections
import os
import re
import sys


Context = collections.namedtuple("Context", "prefix home chown root_uid")
PREFIX = "install-root.sh: "
MANAGED_DIR = "/Library/Application Support/ClaudeCode"
MANAGED_NAME = "managed-settings.json"
DROPIN_DIR = "managed-settings.d"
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
