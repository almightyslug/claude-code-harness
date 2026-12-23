"""The questions of a stage: their options, their answers in the state of the stage and what the owner permits."""
from __future__ import annotations

import os
import sys
from typing import NamedTuple

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
from _findings_log import shown_path  # noqa: E402

MAX_QUESTIONS = 4
OPEN_FOR_TASK = "Open {path} for this task"
OPEN_FOR_FIX = "Open {path} for this fix"
KEEP_CLOSED = "Keep the file closed and go on"
STOP_WORK = "Stop the work"
OPEN_AND_GO_ON = "Open {path} and go on with the task"
PROTECTED_QUESTION = (
    "The work needs a change in the protected file {path}, which the plan does not list. The change: <what>. "
    "Reason: <reason>. This file <what it protects>. You can also answer in your own words and set a condition."
)


class Stopped(NamedTuple):
    """The stop of a plan task; path is the refused file that the driver offers to open.

    dangerous tells that the fix round of the task has a security finding of the level critical or high.
    """

    task: int
    matter: str
    path: str | None
    dangerous: bool


def file_matter(path: str) -> str:
    """Return the matter of a question about a protected file."""
    return f"file:{path}"


def stop_matter(task: int) -> str:
    """Return the matter of a question about a stopped task that offers no protected file."""
    return f"task-{task}-stopped"


def find_answer(answers: list[dict], matter: str, task: int | None) -> dict | None:
    """Return the record of the answer about the matter for the task, else None."""
    return next((record for record in answers if (record["matter"], record["task"]) == (matter, task)), None)


def file_permission(state: dict, path: str, task: int) -> str | None:
    """Return the words, else the option, with which the owner opened the file for the task, else None.

    state is the state of the execution stage, and path is relative to the repository root.
    """
    path = os.path.normpath(path)
    labels = [option.format(path=shown_path(path)) for option in (OPEN_FOR_TASK, OPEN_AND_GO_ON)]
    for matter in (file_matter(path), stop_matter(task)):
        record = find_answer(state.get("answers", []), matter, task)
        if record is not None and record["by"] == "owner" and record["label"] in labels:
            return record["text"] or record["label"]
    return None
