"""The findings log of a plan: its path, its lock and its entries."""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
from _state import state_lock  # noqa: E402

STAGE_DECIDED = "decided by the stage"
OWNER_DECIDED = "decided by the owner"
OWNER_QUESTION = "question for the owner"
TECH_DEBT = "technical debt"
SECURITY_QUESTION = "security question"
CLOSED = "closed"
STOP_ACCEPTED = "accepted by the owner"
LIMIT_ACCEPTED = f"{CLOSED}: {STOP_ACCEPTED}"
FIXED = "fixed"
CLASS_STOP = "class stop"
OPEN_AFTER_CAP = "open after cap"
OPEN_STATUSES = (SECURITY_QUESTION, OPEN_AFTER_CAP, TECH_DEBT)
ENTRY_HEADING = re.compile(r"^## F(\d+)\. (.*)$")
# Each key that the entry of a finding, and of a settled item, can have; put_entry keeps a line with another key
# as a line by hand.
ENTRY_KEYS = ("Where", "What is wrong", "Risk", "Cost", "Source", "Class", "Status", "Assessment", "Reason",
              "Asked by", "Missing facts", "Recorded before", "Changed", "Lines", "Fix round", "Earlier ids", "Options")
SETTLED_KEYS = ("File", "Question", "Choice", "Why", "Cost if wrong", "Owner answer", "Source", "Status")
# The heading, one empty line and the lines up to the next empty line or heading.
ENTRY = re.compile(r"^## F(\d+)\. .*\n?(?:\r?\n)?(?:(?!## |\r?\n).+\n?)*", re.MULTILINE)
WRITTEN_LINE = re.compile(rf"## F\d+\. |\r?\n|- (?:{'|'.join(ENTRY_KEYS)}):")
SETTLED_LINE = re.compile(rf"## F\d+\. |\r?\n|- (?:{'|'.join(SETTLED_KEYS)}):")
SETTLED_ENTRY = re.compile(r"## F\d+\. .*\n\r?\n- (?:File|Question): ")


def one_line(text: str) -> str:
    return " ".join(text.split())


def log_path(top: str | Path, plan: str | Path) -> Path:
    """Return the path of the findings log of a plan in the git top level folder."""
    return Path(top) / "docs" / "superpowers" / "findings" / f"{Path(plan).stem}.md"


@contextmanager
def log_lock(path: Path) -> Iterator[None]:
    """Make the folder of the log and hold its lock; wait while another writer holds it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with state_lock(path.parent):
        yield


def read_log(path: str) -> tuple[str, int, set[tuple[str, str]]]:
    """Return the text of the log, its highest entry number and the title and place of each entry."""
    text = ""
    if os.path.exists(path):
        with open(path, encoding="utf-8", newline="") as handle:
            text = handle.read()
    highest, seen, title = 0, set(), None
    for line in text.splitlines():
        match = ENTRY_HEADING.match(line)
        if match:
            highest, title = max(highest, int(match.group(1))), match.group(2)
        elif title is not None and line.startswith("- Where: "):
            seen.add((title, line[len("- Where: "):]))
            title = None
    return text, highest, seen


def split_entries(text: str) -> list[str]:
    """Return the text before the first entry of the log, then the text of each entry."""
    return re.split(r"(?m)^(?=## F\d+\. )", text)


def entry_values(block: str) -> dict[str, str]:
    """Return the title of an entry under the key Title, and the value of the first line `- <key>:` of each key."""
    heading, *lines = block.splitlines() or [""]
    values = {"Title": heading.partition(". ")[2]}
    for line in lines:
        key, colon, value = line.partition(": ")
        if key.startswith("- ") and colon:
            values.setdefault(key.removeprefix("- "), value)
    return values


def entry_value(entry: str, key: str) -> str | None:
    """Return the value of the first line `- <key>:` of an entry, or None when the entry has no such line."""
    return entry_values(entry).get(key)


def entry_assessment(entry: str) -> dict:
    """Return the assessment of an entry; it is empty when the entry has none or a person broke its line."""
    try:
        found = json.loads(entry_value(entry, "Assessment") or "{}")
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


def assessed_entries(text: str) -> set[tuple[str, str, str, str, str, str]]:
    """Return title, place, component, result, level and Status of each entry with an assessment.

    The Status is an empty text when it is neither CLASS_STOP nor FIXED.
    """
    found = set()
    for entry in split_entries(text)[1:]:
        assessment = entry_assessment(entry)
        if assessment:
            values = entry_values(entry)
            component, result, level = (str(assessment.get(key, "")) for key in ("component", "result", "level"))
            status = values.get("Status")
            found.add((values["Title"], values.get("Where", ""), component, result, level,
                       status if status in (CLASS_STOP, FIXED) else ""))
    return found


def open_entry(text: str, key: tuple[str, str], wanted: dict, shared: bool, taken: set[str]) -> re.Match[str] | None:
    """Return the open entry of the log whose judgement a finding with the title and place key replaces.

    Of several such entries the one with the component, and then the class, of the assessment wanted counts. shared
    tells that the report has several findings of this title and place: then only an entry with the component, the
    class and the result of wanted counts. taken has the numbers of the entries that other findings replaced.
    """
    found = [(block, entry_assessment(block.group())) for block in ENTRY.finditer(text)
             if block.group(1) not in taken and _is_open_judgement(entry_values(block.group()))
             and tuple(entry_value(block.group(), name) for name in ("Title", "Where")) == key]
    for fields in [("component", "class", "result")] if shared else [("component", "class"), ("component",), ()]:
        same = [block for block, known in found if known and all(known.get(name) == wanted[name] for name in fields)]
        if len(same) == 1:
            return same[0]
    return None


def _is_open_judgement(values: dict[str, str]) -> bool:
    return values.get("Status") in OPEN_STATUSES and "Owner answer" not in values and "Ruling" not in values


def title_and_place(item: dict) -> tuple[str, str]:
    """Return the title and the place of a finding as its entry shows them."""
    return one_line(item["title"]), one_line(item["where"])


def is_stop_of(entry: str, label: str, source: str) -> bool:
    """Tell whether the entry of the log is a class stop with the class and the source."""
    values = entry_values(entry)
    return (values.get("Class") == label and values.get("Status") == CLASS_STOP
            and values.get("Source", "").startswith(f"{source} ("))


def stopped_assessments(text: str, label: str, source: str) -> list[tuple[tuple[str, str], dict]]:
    """Return the title and place, and the assessment, of each class stop of the class and the source that has one."""
    found = []
    for entry in split_entries(text)[1:]:
        assessment = entry_assessment(entry)
        if assessment and is_stop_of(entry, label, source):
            values = entry_values(entry)
            found.append(((values["Title"], values.get("Where", "")), assessment))
    return found


def decision_counts(text: str) -> tuple[int, int]:
    """Return how many files and how many questions of the log the stage decided without the owner.

    A ruling with no owner answer counts as a question.
    """
    files = questions = 0
    for entry in split_entries(text):
        lines = entry.splitlines()
        keys = {line.partition(":")[0] for line in lines}
        by_stage = f"- Status: {STAGE_DECIDED}" in lines
        ruled_alone = "- Ruling" in keys and "- Owner answer" not in keys
        if by_stage and "- File" in keys:
            files += 1
        elif (by_stage and "- Question" in keys) or ruled_alone:
            questions += 1
    return files, questions


def review_counts(text: str) -> tuple[int, int, int, int]:
    """Return how many findings of the log are fixed, asked to the owner, recorded without a question, and closed.

    A fixed or closed finding with an owner answer also counts as asked. A limit that the owner accepted is not closed.
    """
    fixed = asked = recorded = closed = 0
    for entry in split_entries(text)[1:]:
        if SETTLED_ENTRY.match(entry):
            continue
        values = entry_values(entry)
        status, answered = values.get("Status", ""), "Owner answer" in values
        fixed += status == FIXED
        asked += answered or _needs_question(values)
        recorded += status == TECH_DEBT and not answered
        closed += status.startswith(CLOSED) and status != LIMIT_ACCEPTED
    return fixed, asked, recorded, closed


def _needs_question(values: dict[str, str]) -> bool:
    status = values.get("Status", "")
    decided = status in (STOP_ACCEPTED, STAGE_DECIDED, OWNER_DECIDED, FIXED, TECH_DEBT) or status.startswith(CLOSED)
    is_security = status == SECURITY_QUESTION or (status == OPEN_AFTER_CAP and "Assessment" in values)
    is_minor = values.get("Source", "").endswith("(minor)") and not is_security
    return not decided and "Ruling" not in values and not is_minor


def write_log(path: Path, text: str) -> None:
    """Replace the log in one step; the caller holds the lock."""
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="", dir=path.parent, prefix=f".{path.stem}.",
                                     delete=False) as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(handle.name, path)


def with_entries(path: Path, text: str, entries: list[str]) -> str:
    """Return the text of the log with the entries at its end."""
    head = text or f"# Findings log: {path.stem}\n"
    return head.rstrip("\n") + "\n\n" + "\n".join(entries)


def log_entry(number: int, item: dict, source: str, status: str | None = None, earlier: list[str] | None = None,
              options: list[str] | None = None, extra: dict[str, str] | None = None) -> str:
    """Return the text of an entry, with each value on one line; the lines of extra follow the Status."""
    values = [("Where", item["where"]), ("What is wrong", item["what"]), ("Risk", item["why"]),
              ("Cost", item["fix_cost"]), ("Source", f"{source} ({item['severity']})"), ("Class", item["class"])]
    if status:
        values.append(("Status", status))
    values += (extra or {}).items()
    if earlier:
        values.append(("Earlier ids", ", ".join(earlier)))
    if options:
        values.append(("Options", " | ".join(options)))
    lines = [f"## F{number}. {one_line(item['title'])}", "", *(f"- {key}: {one_line(value)}" for key, value in values)]
    return "\n".join(lines) + "\n"


def shown_path(path: str) -> str:
    """Return the path on one line; a path that white space would change is a JSON string."""
    return path if path == one_line(path) else json.dumps(path)


def settled_line(record: dict) -> str:
    """Return the line of an entry that names the item of a settled record."""
    if record["kind"] == "file":
        return f"- File: {shown_path(record['path'])}"
    return f"- Question: {one_line(record['question'])}"


def settled_entry(number: int, task: int, record: dict) -> str:
    """Return the text of the entry of a settled item, with each value on one line."""
    why = record["why"]
    if record["kind"] == "file":
        title = f"File outside the plan: {shown_path(record['path'])}"
        why = f"{why.rstrip('.')}. Reason of the agent: {record['reason']}"
    else:
        title = f"Question of the agent: {one_line(record['question'])}"
    values = [("Choice", record["choice"]), ("Why", why), ("Cost if wrong", record["cost"])]
    if record["owner_answer"] is not None:
        values.append(("Owner answer", record["owner_answer"]))
    values += [("Source", f"Task {task}"), ("Status", record["status"])]
    lines = [f"## F{number}. {title}", "", settled_line(record),
             *(f"- {key}: {one_line(value)}" for key, value in values)]
    return "\n".join(lines) + "\n"


def is_settled_entry(chunk: str, task: int, record: dict) -> bool:
    """Tell whether the entry is the one of the settled item of the task."""
    return {settled_line(record), f"- Source: Task {task}"} <= set(chunk.splitlines())


def split_entry(block: str) -> tuple[str, str]:
    """Return the entry as a writer rendered it, and the lines by hand between and directly below its lines."""
    written_line = SETTLED_LINE if SETTLED_ENTRY.match(block) else WRITTEN_LINE
    written, by_hand = "", ""
    for line in re.findall(r".*\n|.+", block):
        if written_line.match(line):
            written += line
        else:
            by_hand += line
    return written, by_hand


def replace_entry(text: str, block: re.Match[str], entry: str) -> str:
    """Return the text of the log with the entry in the place of the block; a line by hand stays directly below it."""
    written, by_hand = split_entry(block.group())
    return text if entry == written else text[:block.start()] + entry + by_hand + text[block.end():]


def put_entry(path: Path, match: Callable[[str], bool], render: Callable[[int], str]) -> None:
    """Replace the entry that match accepts and keep its number, or append an entry with the next number.

    A line by hand stays, directly below the entry. An equal text writes nothing.
    """
    with log_lock(path):
        text, highest, _ = read_log(str(path))
        for block in ENTRY.finditer(text):
            if match(split_entry(block.group())[0]):
                changed = replace_entry(text, block, render(int(block.group(1))))
                if changed != text:
                    write_log(path, changed)
                return
        write_log(path, with_entries(path, text, [render(highest + 1)]))
