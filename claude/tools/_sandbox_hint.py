"""Explain a sandbox permission error on the config folder to the agent."""
from __future__ import annotations

import os
import sys
from types import TracebackType

HINT = (
    "{tool}: cannot write {path}: the command ran inside the sandbox. "
    "Call the tool as one bare command, with no cd, ;, &&, |, >, loop or $(...)."
)


def _config_root() -> str:
    configured = os.environ.get("CLAUDE_CONFIG_DIR")
    return os.path.realpath(configured or os.path.join(os.path.expanduser("~"), ".claude"))


def _under_config(path: str) -> bool:
    parent, name = os.path.split(os.path.abspath(path))
    resolved = os.path.join(os.path.realpath(parent), name)
    root = _config_root()
    return resolved == root or resolved.startswith(root + os.sep)


def install(tool: str) -> None:
    """Make an uncaught permission error under the config folder print the bare-command hint."""
    default = sys.excepthook

    def hook(
        kind: type[BaseException], error: BaseException, trace: TracebackType | None
    ) -> None:
        if isinstance(error, PermissionError) and error.filename is not None:
            path = os.fsdecode(error.filename)
            if _under_config(path):
                print(HINT.format(tool=tool, path=path), file=sys.stderr)
                return
        default(kind, error, trace)

    sys.excepthook = hook
