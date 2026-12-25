"""The questions of a stage: their options, their answers in the state of the stage and what the owner permits."""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "hooks"))
from _assessment import CLOSE_CLASS, FIX, is_dangerous_path  # noqa: E402
from _findings_log import (  # noqa: E402
    EARLIER_ANSWER, FINAL_REVIEW, FOLLOWS, OWNER_ANSWER, OWNER_DECIDED, SECURITY_QUESTION, STAGE_ANSWER, STAGE_DECIDED,
    entry_assessment, entry_values, one_line, put_entry, question_entry, shown_path, split_entries,
)
from _paths import owner_path, request_rel  # noqa: E402

MAX_QUESTIONS = 4
MAX_OPTIONS = 4
QUESTION_TEXTS = ("id", "question", "why", "cost")
FILE_PREFIX = "file:"
ACCEPT_STOP = "Accept the stop"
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


class Scene(NamedTuple):
    """What decides who answers the questions of one call.

    root is the main checkout, answers has the records of the state of the stage, call is the number of the call that
    wrote the questions file, and stopped is the stop of the current task of the execution stage.
    """

    stage: str
    root: Path
    log_text: str
    answers: list[dict]
    call: int
    stopped: Stopped | None


class Asked(NamedTuple):
    """A question with its matter as id; reason tells why the owner is asked, and None means that the stage answers."""

    question: dict
    task: int | None
    reason: str | None


def file_matter(path: str) -> str:
    """Return the matter of a question about a protected file."""
    return f"{FILE_PREFIX}{path}"


def stop_matter(task: int) -> str:
    """Return the matter of a question about a stopped task that offers no protected file."""
    return f"task-{task}-stopped"


def find_answer(answers: list[dict], matter: str, task: int | None) -> dict | None:
    """Return the record of the answer about the matter for the task, else None."""
    return next((record for record in answers if (record["matter"], record["task"]) == (matter, task)), None)


def with_record(answers: list[dict], record: dict) -> list[dict]:
    """Return the records with this one at the end, in place of an earlier one about the same matter and task."""
    earlier = find_answer(answers, record["matter"], record["task"])
    return [*(other for other in answers if other is not earlier), record]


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


def owner_kept_closed(state: dict, path: str, task: int | None) -> bool:
    """Tell whether the owner chose to keep the file closed for the task, or in the final review when task is None.

    state is the state of that stage, and path is the one that request_rel returns.
    """
    record = find_answer(state.get("answers", []), file_matter(path), task)
    return record is not None and (record["by"], record["label"]) == ("owner", KEEP_CLOSED)


def owner_accepted_stop(state: dict, task: int, since: int) -> bool:
    """Tell whether the owner accepted the stop of the task in an answer from call number since or a later one.

    state is the state of the execution stage.
    """
    record = find_answer(state.get("answers", []), stop_matter(task), task)
    return (record is not None and record["by"] == "owner" and record["call"] >= since
            and one_line(record["label"] or "").startswith(ACCEPT_STOP))


def check_questions(data: object, scene: Scene) -> str | None:
    """Return None for a valid questions file of the stage, else the defect text."""
    if not isinstance(data, dict) or set(data) != {"stage", "questions"}:
        return "the questions file must be an object with stage and questions"
    if data["stage"] != scene.stage:
        return f"stage must be {scene.stage!r}"
    questions = data["questions"]
    if not isinstance(questions, list) or not 1 <= len(questions) <= MAX_QUESTIONS:
        return f"questions must be a list of 1 to {MAX_QUESTIONS}"
    if scene.stopped and len(questions) != 1:
        return "the file has one question while the task is stopped"
    seen: set[str] = set()
    for index, question in enumerate(questions):
        defect = _form_defect(question)
        if defect:
            return f"questions[{index}] {defect}"
        try:
            matter = _matter(question["id"], scene)
        except ValueError as error:
            return f"question {question['id']!r}: {error}"
        defect = "is repeated" if matter in seen else _label_defect(question, matter, scene)
        if defect:
            return f"question {question['id']!r} {defect}"
        seen.add(matter)
    return None


def check_answers(data: object, questions: dict) -> str | None:
    """Return None for valid answers to the questions file, else the defect text."""
    if not isinstance(data, dict) or set(data) != {"answers"} or not isinstance(data["answers"], dict):
        return "the answers file must be an object with answers"
    sizes = {question["id"]: len(question["options"]) for question in questions["questions"]}
    if set(data["answers"]) != set(sizes):
        return f"answers must cover exactly the questions {', '.join(sizes)}"
    for matter, answer in data["answers"].items():
        if not isinstance(answer, dict) or not answer or not set(answer) <= {"option", "text"}:
            return f"answer {matter} must hold option, text or both"
        if "option" in answer and not _is_index(answer["option"], sizes[matter]):
            return f"option of {matter} is not an option index"
        if "text" in answer and not _is_text(answer["text"]):
            return f"text of {matter} is empty"
    return None


def decide(questions: list[dict], scene: Scene) -> list[Asked]:
    """Return who answers each question of a valid questions file."""
    task = scene.stopped.task if scene.stopped else None
    named = [{**question, "id": _matter(question["id"], scene)} for question in questions]
    return [Asked(question, task, _owner_reason(question, task, scene)) for question in named]


def answer_record(asked: Asked, by: str, call: int, option: int | None, text: str | None) -> dict:
    """Return the record of the answer for the state of the stage; by is stage or owner."""
    question = asked.question
    label = None if option is None else question["options"][option]["label"]
    return {"matter": question["id"], "task": asked.task, "question": question["question"], "option": option,
            "label": label, "text": text, "by": by, "call": call}


def put_answer(log: Path, stage: str, asked: Asked, record: dict) -> None:
    """Write the answer into the log, in place of an earlier answer of the stage about the same matter."""
    question, option = asked.question, record["option"]
    is_file = record["matter"].startswith(FILE_PREFIX)
    matter = file_matter(shown_path(record["matter"].removeprefix(FILE_PREFIX))) if is_file else record["matter"]
    place = [("Matter", matter), *([("Task", str(record["task"]))] if is_file and record["task"] is not None else []),
             ("Source", f"{stage.replace('-', ' ')} stage")]
    others = [one_line(other["label"]) for index, other in enumerate(question["options"]) if index != option]
    given = record["text"] or record["label"]
    if record["by"] == "owner":
        reason, status = [("Why", "the owner chose it"), (OWNER_ANSWER, one_line(given))], OWNER_DECIDED
    else:
        reason = [("Why", one_line(question["why"])), ("Cost if wrong", one_line(question["cost"]))]
        status = STAGE_DECIDED
    text = one_line(question["question"])
    values = [("Question", text), ("Choice", one_line(record["label"] or given)), ("Other options", " | ".join(others)),
              *reason, *place, ("Status", status)]

    def is_same(entry: str) -> bool:
        found = entry_values(entry)
        return [(key, found[key]) for key in ("Matter", "Task", "Source") if key in found] == place

    put_entry(log, is_same, lambda number: question_entry(number, values, f"Question of the stage: {text}"))


def earlier_answers(log_text: str) -> str:
    """Return the answers to the questions of the stages as one JSON list, or an empty text when the log has none."""
    entries = [entry_values(entry) for entry in split_entries(log_text)[1:]]
    found = [{"matter": values["Matter"], "question": values.get("Question", ""), "choice": values.get("Choice", ""),
              "by": "owner" if values.get("Status") == OWNER_DECIDED else "stage"}
             for values in entries if "Matter" in values]
    return json.dumps(found, ensure_ascii=False) if found else ""


def _is_text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _is_index(value: object, size: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value < size


def _form_defect(question: object) -> str | None:
    if not isinstance(question, dict) or set(question) != {*QUESTION_TEXTS, "options", "recommended"}:
        return "needs id, question, why, cost, options and recommended"
    empty = next((key for key in QUESTION_TEXTS if not _is_text(question[key])), None)
    if empty:
        return f"has no text in {empty}"
    options = question["options"]
    if not isinstance(options, list) or not 2 <= len(options) <= MAX_OPTIONS:
        return f"needs 2 to {MAX_OPTIONS} options"
    if not all(isinstance(option, dict) and set(option) == {"label", "description"}
               and all(map(_is_text, option.values())) for option in options):
        return "needs a label and a description in each option"
    if not _is_index(question["recommended"], len(options)):
        return "has a recommended that is no option index"
    return None


def _matter(name: str, scene: Scene) -> str:
    """Return the matter of a question with this id; raise ValueError when the id names none."""
    if scene.stopped:
        return scene.stopped.matter
    if name.startswith(FILE_PREFIX):
        return file_matter(request_rel(os.path.realpath(scene.root), name.removeprefix(FILE_PREFIX)))
    matter = one_line(name)
    if re.fullmatch(r"[qQ][0-9]+", matter):
        raise ValueError("the id names no matter")
    if re.fullmatch(r"F[0-9]+", matter) and _logged_entry(scene.log_text, matter) is None:
        raise ValueError(f"the findings log has no entry {matter}")
    return matter


def _logged_entry(log_text: str, number: str) -> str | None:
    return next((entry for entry in split_entries(log_text)[1:] if entry.startswith(f"## {number}. ")), None)


def _protected_path(matter: str, scene: Scene) -> str | None:
    path = matter.removeprefix(FILE_PREFIX)
    return path if path != matter and owner_path(os.path.realpath(scene.root), path) else None


def _label_defect(question: dict, matter: str, scene: Scene) -> str | None:
    labels = [option["label"] for option in question["options"]]
    if one_line(labels[question["recommended"]]).startswith(ACCEPT_STOP):
        return "recommends to accept the stop, which only the owner can choose"
    path = _protected_path(matter, scene)
    if path is None:
        return None
    in_final_review = scene.stage == "final-review"
    first = (OPEN_FOR_FIX if in_final_review else OPEN_FOR_TASK).format(path=shown_path(path))
    short = [first, STOP_WORK]
    wanted = short if scene.stopped and scene.stopped.dangerous else [first, KEEP_CLOSED, STOP_WORK]
    # No state tells whether the finding of a final review has a dangerous path, for which KEEP_CLOSED is missing.
    if labels == wanted or (in_final_review and labels == short):
        return None
    return f"needs the labels: {' | '.join(wanted)}, in this order"


def _owner_reason(question: dict, task: int | None, scene: Scene) -> str | None:
    matter = question["id"]
    entry = _logged_entry(scene.log_text, matter) or ""
    earlier = _earlier_answer(matter, task, scene) or _answer_in_vain(entry_values(entry), scene.log_text)
    if earlier:
        by, given = earlier
        chose = f'You answered "{given}",' if by == "owner" else f'The stage chose "{given}" without you,'
        return f"this question came up before. {chose} and that did not settle it."
    path = _protected_path(matter, scene)
    if path is not None:
        return f"the work cannot be finished without the protected file {shown_path(path)}."
    return _security_reason(question, entry)


def _earlier_answer(matter: str, task: int | None, scene: Scene) -> tuple[str, str] | None:
    """Return who answered the matter in an earlier call of the stage, and the answer."""
    record = find_answer(scene.answers, matter, task)
    if record is None or record["call"] >= scene.call:
        return None
    return record["by"], one_line(record["label"] or record["text"])


def _answer_in_vain(values: dict[str, str], log_text: str) -> tuple[str, str] | None:
    """Return who gave an answer that did not help, in the entry or in the one that it follows, and the answer."""
    if EARLIER_ANSWER not in values and FOLLOWS not in values:
        return None
    keys = (OWNER_ANSWER, STAGE_ANSWER, EARLIER_ANSWER)
    if not any(key in values for key in keys):
        values = entry_values(_logged_entry(log_text, values[FOLLOWS]) or "")
    key = next((key for key in keys if key in values), None)
    return "owner" if key == OWNER_ANSWER else "stage", values.get(key, "")


def _security_reason(question: dict, entry: str) -> str | None:
    values = entry_values(entry)
    if values.get("Status") == SECURITY_QUESTION and values.get("Asked by") == FINAL_REVIEW:
        return "the fix of a dangerous security finding changes the spec that you approved."
    recommended = question["options"][question["recommended"]]["label"]
    if is_dangerous_path(entry_assessment(entry)) and recommended not in (FIX, CLOSE_CLASS):
        return "the stage has no fix for a dangerous security finding."
    return None
