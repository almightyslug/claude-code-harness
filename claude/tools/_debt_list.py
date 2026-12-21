"""The local list of technical debt, a file that git ignores."""
from __future__ import annotations

import contextlib
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "hooks"))
from _findings_log import (  # noqa: E402
    OPEN_AFTER_CAP, SECURITY_QUESTION, TECH_DEBT, entry_assessment, entry_value, entry_values, log_lock, one_line,
    read_log, split_entries, with_entries, write_log,
)
from _reports import DAMAGES, proof_places  # noqa: E402

LIST = "docs/superpowers/tech-debt.md"
LOCK = "docs/superpowers/state.lock"
IGNORE_SCRIPT = os.path.join(os.path.dirname(os.path.realpath(__file__)), "repo-local-ignore.sh")
INTRODUCTION = """# Local technical debt

This file stays on this machine: git ignores it. `report.py record-debt` adds an entry for each recorded finding.
"""
FIX_SIZES = {"small": "easy", "medium": "medium", "large": "hard"}
ABSENT = "not in the findings log"
RECORDED = re.compile(r"(\d{4}-\d{2}-\d{2}), cycle (.+)")


class NotIgnored(Exception):
    """Why a commit could hold the local list."""


def debt_path(main_root: Path) -> Path:
    """Return the path of the list in the main checkout."""
    return main_root / LIST


def find_recorded(text: str, component: str, label: str, files: set[str], level: str) -> tuple[str, str] | None:
    """Return the date and the cycle of the first entry with the component, the class label and each of the files.

    An entry of a lower level than the finding does not count.
    """
    for entry in _listed_entries(text):
        assessment = entry_assessment(entry)
        recorded = RECORDED.fullmatch(entry_value(entry, "Recorded") or "")
        listed = {path for path, _, _ in proof_places(entry_value(entry, "Where") or "")}
        if (recorded and files and files <= listed and _covers(entry, level)
                and (assessment.get("component"), assessment.get("class")) == (component, label)):
            return recorded.group(1), recorded.group(2)
    return None


def keep_out_of_git(main_root: Path) -> None:
    """Make git ignore the list and its lock in this clone; raise NotIgnored when it does not ignore the list."""
    if _git_accepts(main_root, "ls-files", "--error-unmatch", LIST):
        raise NotIgnored(f"git tracks {LIST}")
    visible = [path for path in (LIST, LOCK) if not _git_accepts(main_root, "check-ignore", "-q", path)]
    if visible:
        subprocess.run(["bash", IGNORE_SCRIPT, *visible], cwd=main_root, capture_output=True, check=False)
        if not _git_accepts(main_root, "check-ignore", "-q", LIST):
            raise NotIgnored(f"git does not ignore {LIST}")


def debt_entry(entry: dict[str, str], date: str, cycle: str) -> str:
    """Return the text of the list for an entry of the findings log, given as its values.

    A cost that is no known size stands as it is. An incomplete assessment leaves the risk of the log.
    """
    assessment = entry_assessment(f"\n- Assessment: {entry.get('Assessment', '{}')}")
    defect, place, risk, cost = (entry.get(key, ABSENT) for key in ("What is wrong", "Where", "Risk", "Cost"))
    fix = FIX_SIZES.get(cost, cost)
    with contextlib.suppress(KeyError, TypeError):  # the entry has no assessment, or a person broke its line
        limits = "; ".join(control["what"] for control in assessment["controls"]) or "nothing was found"
        risk = (f"{assessment['who']} can {assessment['reaches']} through {assessment['entry']}. "
                f"What limits it: {limits}.")
        fix += f" - closes the class at {assessment['class_point']}"
    values = [("Recorded", f"{date}, cycle {cycle}"), ("What is wrong", defect), ("Where", place),
              ("What it risks", risk), ("Fix", fix)]
    if "Assessment" in entry:
        values.append(("Assessment", entry["Assessment"]))
    lines = [f"## {entry['Title']}", "", *(f"- {key}: {one_line(value)}" for key, value in values)]
    if _waits_for_owner(entry):
        lines.append(f"- Waits for an answer of the owner since {date}.")
    return "\n".join(lines) + "\n"


def record(log_text: str, cycle: str, date: str, path: Path, unanswered: bool) -> int:
    """Add the technical debt of a findings log to the list; return the number of new entries.

    With unanswered, each security finding that waits for an answer of the owner is added too.
    """
    with log_lock(path):
        text = read_log(str(path))[0]
        listed = _listed_entries(text)
        same_cycle = [entry for entry in listed if _cycle(entry) == cycle]
        earlier = "".join(entry for entry in listed if _cycle(entry) != cycle)
        added = []
        for block in split_entries(log_text)[1:]:
            values = entry_values(block)
            wanted = values.get("Status") == TECH_DEBT or (unanswered and _waits_for_owner(values))
            if not wanted or _is_recorded(earlier, block):
                continue
            entry = debt_entry(values, date, cycle)
            if not any(_title_and_place(other) == _title_and_place(entry) and _covers(other, _level(entry))
                       for other in same_cycle):
                same_cycle.append(entry)
                added.append(entry)
        if added:
            write_log(path, with_entries(path, text or INTRODUCTION, added))
    return len(added)


def _git_accepts(folder: Path, *args: str) -> bool:
    return subprocess.run(["git", "-C", str(folder), *args], capture_output=True).returncode == 0


def _listed_entries(text: str) -> list[str]:
    return re.split(r"(?m)^(?=## )", text)


def _cycle(entry: str) -> str | None:
    recorded = RECORDED.fullmatch(entry_value(entry, "Recorded") or "")
    return recorded.group(2) if recorded else None


def _title_and_place(entry: str) -> tuple[str, str | None]:
    return entry.partition("\n")[0], entry_value(entry, "Where")


def _level(entry: str) -> str:
    return str(entry_assessment(entry).get("level", ""))


def _covers(entry: str, level: str) -> bool:
    """Tell whether the level of the entry is the same or higher; an entry with no assessment has the lowest one."""
    own, other = (DAMAGES.index(name) if name in DAMAGES else len(DAMAGES) for name in (_level(entry), level))
    return own <= other


def _is_recorded(earlier: str, block: str) -> bool:
    files = {path for path, _, _ in proof_places(entry_value(block, "Where") or "")}
    component = entry_assessment(block).get("component")
    return find_recorded(earlier, component, entry_value(block, "Class"), files, _level(block)) is not None


def _waits_for_owner(entry: dict[str, str]) -> bool:
    status = entry.get("Status")
    is_question = status == SECURITY_QUESTION or (status == OPEN_AFTER_CAP and "Assessment" in entry)
    return is_question and "Owner answer" not in entry
