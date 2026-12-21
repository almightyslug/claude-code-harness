"""The local list of technical debt, a file that git ignores."""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "hooks"))
from _findings_log import entry_assessment, entry_value  # noqa: E402
from _reports import proof_places  # noqa: E402

RECORDED = re.compile(r"(\d{4}-\d{2}-\d{2}), cycle (.+)")


def debt_path(main_root: Path) -> Path:
    """Return the path of the list in the main checkout."""
    return main_root / "docs" / "superpowers" / "tech-debt.md"


def find_recorded(text: str, component: str, label: str, files: set[str]) -> tuple[str, str] | None:
    """Return the date and the cycle of the first entry with the component, the class label and each of the files."""
    for entry in re.split(r"(?m)^(?=## )", text):
        assessment = entry_assessment(entry)
        recorded = RECORDED.fullmatch(entry_value(entry, "Recorded") or "")
        listed = {path for path, _, _ in proof_places(entry_value(entry, "Where") or "")}
        if (recorded and files and files <= listed
                and (assessment.get("component"), assessment.get("class")) == (component, label)):
            return recorded.group(1), recorded.group(2)
    return None
