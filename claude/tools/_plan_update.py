"""The update of a plan after a changed spec: the tasks that stay, the comparison and the difference of the spec."""
from __future__ import annotations

import difflib
import os
import sys
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
from spec_steps import SPEC_APPROVED, SPEC_OF_PLAN  # noqa: E402
from task_driver import task_block, task_numbers, task_text  # noqa: E402

PLAN_BEFORE = "plan-before.md"
SPEC_DIFF, PLAN_DIFF = "spec-change.diff", "plan-change.diff"
LAST_TASK_DEFECT = (
    "the plan needs a last task with `Model: orchestrator`, whose checks run `Full checks:` and push the branch"
)


class Progress(NamedTuple):
    """The tasks that an update keeps: kept are finished or in work; pushed tells that the last task is complete."""

    kept: tuple[int, ...]
    in_work: int | None
    pushed: bool


def progress(driver: dict | None, before: str) -> Progress:
    """Return how far the driver state is in the plan from before the update."""
    if driver is None:
        return Progress((), None, False)
    numbers = task_numbers(before)
    phases = {int(number): task["phase"] for number, task in driver["tasks"].items()}
    current = driver["task"]
    in_work = current if phases.get(current, "complete") != "complete" else None
    kept = tuple(n for n in numbers if n < current or n == in_work or phases.get(n) == "complete")
    return Progress(kept, in_work, phases.get(max(numbers)) == "complete")


def update_defect(before: str, after: str, found: Progress) -> str | None:
    """Return why the updated plan does not fit the work that is done, or None."""
    numbers = task_numbers(after)
    for number in found.kept:
        count = numbers.count(number)
        if count != 1:
            has = f"has it {count} times" if count else "does not have it"
            return f"task {number} is finished or in work, and the plan {has}"
    for number in found.kept:
        if task_text(task_block(before, number)) != task_text(task_block(after, number)):
            return f"task {number} is finished or in work, and its text changed"
    has_open_task = found.in_work is not None or max(numbers, default=0) > max(found.kept, default=0)
    return None if has_open_task or found.pushed else LAST_TASK_DEFECT


def spec_difference(folder: Path) -> str:
    """Return the unified diff from the spec of the plan to the approved spec of a cycle folder."""
    # split keeps an empty last item for a final line break, so a difference in only that line break shows.
    old, new = ((folder / name).read_bytes().decode(errors="replace").split("\n")
                for name in (SPEC_OF_PLAN, SPEC_APPROVED))
    lines = list(difflib.unified_diff(old, new, SPEC_OF_PLAN, SPEC_APPROVED, lineterm=""))
    return "\n".join(lines) + "\n" if lines else ""
