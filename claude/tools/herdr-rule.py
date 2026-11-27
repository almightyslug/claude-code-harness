#!/usr/bin/env python3
"""Keep the local herdr detection manifest for Claude Code equal to the remote manifest plus one rule.

The rule marks a pane as working while its footer shows a background command.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

REMOTE = ".local/state/herdr/agent-detection/remote/claude.toml"
OVERRIDE = ".config/herdr/agent-detection/claude.toml"
RELOAD_TIMEOUT = 5
# Priority 965 is above the idle prompt rule (950) and below the blocked rules (980).
RULE = r"""[[rules]]
id = "background_shell_working"
state = "working"
priority = 965
region = "bottom_non_empty_lines(2)"
visible_working = true
line_regex = ['(?:^|·)\s*[1-9]\d* shells?\s*(?:·|$)']
"""


def main() -> None:
    remote, override = Path.home() / REMOTE, Path.home() / OVERRIDE
    if not remote.is_file():
        return
    wanted = remote.read_text() + "\n" + RULE
    if override.is_file() and override.read_text() == wanted:
        return
    override.parent.mkdir(parents=True, exist_ok=True)
    pending = override.with_suffix(".tmp")
    pending.write_text(wanted)
    pending.replace(override)
    try:
        subprocess.run(
            [os.environ.get("HERDR_BIN_PATH") or "herdr", "server", "reload-agent-manifests"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=RELOAD_TIMEOUT, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        pass


if __name__ == "__main__":
    main()
