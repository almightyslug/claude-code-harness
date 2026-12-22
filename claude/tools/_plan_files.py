"""The files that a plan task block lists, and the line that names the spec of a plan."""
from __future__ import annotations

import re

SPEC_LINE = re.compile(r"\*\*Spec:\*\*[^`]*`([^`]+)`")
PATH_ITEM = re.compile(r"^-\s+(Create|Modify|Test|Delete):\s*(.*)$")


def task_files(block: str) -> list[tuple[str, str]]:
    """Return (kind, path) of the Create, Modify, Test and Delete lines of the task block, as plan-check.mjs reads them."""
    found = []
    for line in block.splitlines():
        match = PATH_ITEM.match(line)
        if match:
            entries = re.sub(r"\([^)]*\)", "", match.group(2))
            found += [(match.group(1), re.sub(r":\d+(?:[-,]\d+)*$", "", path))
                      for path in re.findall(r"`([^`]+)`", entries)]
    return found
