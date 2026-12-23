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
from typing import NamedTuple

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "hooks"))
from _paths import marker_root  # noqa: E402
from _state import state_lock  # noqa: E402

STAGE_DECIDED = "decided by the stage"
OWNER_DECIDED = "decided by the owner"
OWNER_QUESTION = "question for the owner"
TECH_DEBT = "technical debt"
SECURITY_QUESTION = "security question"
CLOSED = "closed"
STOP_ACCEPTED = "accepted by the owner"
LIMIT_ACCEPTED = f"{CLOSED}: {STOP_ACCEPTED}"
OWNER_KEPT = "the owner kept "
FIXED = "fixed"
CLASS_STOP = "class stop"
OPEN_AFTER_CAP = "open after cap"
NEEDS_ANSWER = (SECURITY_QUESTION, OPEN_AFTER_CAP)
OPEN_STATUSES = (*NEEDS_ANSWER, TECH_DEBT)
OWNER_ANSWER = "Owner answer"
STAGE_ANSWER = "Stage answer"
EARLIER_ANSWER = "Earlier stage answer"
FOLLOWS = "Follows"
FINAL_REVIEW = "final review"
JUDGEMENT = ("component", "class", "result", "level")
# Each key that the entry of a finding, and of a settled item, can have; put_entry keeps a line with another key
# as a line by hand.
ENTRY_KEYS = ("Where", "What is wrong", "Risk", "Cost", "Source", "Class", "Status", "Assessment", "Reason",
              "Asked by", "Missing facts", "Recorded before", "Changed", "Lines", "Fix round",
              "Refused proposals", "Refused because", "Counts for", "Earlier ids", "Options")
SETTLED_KEYS = ("File", "Question", "Choice", "Other options", "Why", "Cost if wrong", "Owner answer", "Matter", "Task",
                "Source", "Status")
# The heading, one empty line and the lines up to the next empty line or heading.
ENTRY = re.compile(r"^## F(\d+)\. .*\n?(?:\r?\n)?(?:(?!## |\r?\n).+\n?)*", re.MULTILINE)
WRITTEN_LINE = re.compile(rf"## F\d+\. |\r?\n|- (?:{'|'.join(ENTRY_KEYS)}):")
SETTLED_LINE = re.compile(rf"## F\d+\. |\r?\n|- (?:{'|'.join(SETTLED_KEYS)}):")
SETTLED_ENTRY = re.compile(r"## F\d+\. .*\n\r?\n- (?:File|Question): ")


def one_line(text: str) -> str:
    return " ".join(text.split())


def log_path(folder: str | Path, plan: str | Path) -> Path:
    """Return the path of the findings log of a plan in the main checkout of folder, outside git in folder itself."""
    return Path(marker_root(str(folder))) / "docs" / "superpowers" / "findings" / f"{Path(plan).stem}.md"


@contextmanager
def log_lock(path: Path) -> Iterator[None]:
    """Make the folder of the log and hold its lock; wait while another writer holds it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with state_lock(path.parent):
        yield


def read_log(path: str) -> tuple[str, int, set[tuple[str, str]]]:
    """Return the text of the log, its highest entry number and the title and place of each entry that still counts.

    An entry ruled closed does not count, nor a settled one whose stage answer did not help.
    """
    text = ""
    if os.path.exists(path):
        with open(path, encoding="utf-8", newline="") as handle:
            text = handle.read()
    highest, seen = 0, set()
    for entry in split_entries(text)[1:]:
        highest = max(highest, int(ENTRY.match(entry).group(1)))
        values = entry_values(entry)
        key = values["Title"], values.get("Where", "")
        if any(line.startswith("- Ruling: close: ") for line in entry.splitlines()):
            seen.discard(key)
        elif not is_settled_in_vain(values):
            seen.add(key)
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


def has_answer(values: dict[str, str]) -> bool:
    """Tell whether the owner or the stage answered the entry with these values."""
    return OWNER_ANSWER in values or STAGE_ANSWER in values


def is_settled_in_vain(values: dict[str, str]) -> bool:
    """Tell whether a stage answer settled the entry and a review then reported its finding again."""
    status = values.get("Status")
    return (EARLIER_ANSWER in values and status not in NEEDS_ANSWER
            and (status == FIXED or not has_answer(values)))


def reopened(text: str, places: set[tuple[str, str]]) -> str:
    """Return the text of the log in which no stage answer of an entry with one of the titles and places counts."""
    entries = split_entries(text)
    for i, entry in enumerate(entries):
        values = entry_values(entry)
        if (values["Title"], values.get("Where", "")) in places:
            entries[i] = re.sub(rf"(?m)^- {STAGE_ANSWER}: ", f"- {EARLIER_ANSWER}: ", entry)
    return "".join(entries)


def closed_places(text: str) -> set[tuple[str, str]]:
    """Return the title and place of each entry that stays undone because the owner kept a file closed."""
    entries = [entry_values(entry) for entry in split_entries(text)[1:]]
    return {(values["Title"], values.get("Where", "")) for values in entries
            if values.get("Status") == STOP_ACCEPTED and values.get("Reason", "").startswith(OWNER_KEPT)}


def followed_entry(text: str, item: dict, source: str) -> str | None:
    """Return the newest entry, as F<n>, that the stage answered about the finding, else about its class and source."""
    same_place = same_class = None
    for entry in split_entries(text)[1:]:
        values = entry_values(entry)
        if STAGE_ANSWER not in values and EARLIER_ANSWER not in values:
            continue
        number = entry.partition(". ")[0].removeprefix("## ")
        if (values["Title"], values.get("Where")) == title_and_place(item):
            same_place = number
        elif values.get("Class") == one_line(item["class"]) and _is_of_source(values, source):
            same_class = number
    return same_place or same_class


def _is_of_source(values: dict[str, str], source: str) -> bool:
    return values.get("Source", "").startswith(f"{source} (")


def entry_assessment(entry: str) -> dict:
    """Return the assessment of an entry; it is empty when the entry has none or a person broke its line."""
    try:
        found = json.loads(entry_value(entry, "Assessment") or "{}")
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


def assessed_entries(text: str) -> set[tuple[str, ...]]:
    """Return title, place, component, class, result, level and Status of each entry with an assessment.

    The Status is an empty text when it is neither CLASS_STOP nor FIXED.
    """
    found = set()
    for entry in split_entries(text)[1:]:
        assessment = entry_assessment(entry)
        if assessment:
            values = entry_values(entry)
            status = values.get("Status")
            found.add((values["Title"], values.get("Where", ""), *(str(assessment.get(key, "")) for key in JUDGEMENT),
                       status if status in (CLASS_STOP, FIXED) else ""))
    return found


class _Assessed(NamedTuple):
    """An entry of the log that has an assessment."""

    block: re.Match[str]
    values: dict[str, str]
    assessment: dict

    def has(self, wanted: dict, fields: tuple[str, ...]) -> bool:
        return all(self.assessment.get(name) == wanted.get(name) for name in fields)


def open_entry(text: str, key: tuple[str, str], wanted: dict, asks: bool, shared: bool,
               taken: set[str]) -> re.Match[str] | None:
    """Return the open entry of the log whose judgement a finding with the title and place key replaces.

    The entry nearest to the assessment wanted counts, and only when it is the only one. shared tells that the report
    has several findings of this title and place: then the component, the class and the result must match. A question
    changes only for a finding of the same class. When the log has several findings of this title and place, that
    finding must also ask the owner with the same judgement. taken has the numbers of the entries that other findings
    replaced.
    """
    findings = _findings_at(text, key)
    waiting = [entry for entry in findings
               if entry.block.group(1) not in taken and _is_open_judgement(entry.values)]
    steps = [(JUDGEMENT, waiting), (("component", "class", "result"), waiting)]
    if not shared:
        steps += [(("component", "class"), findings), (("component",), findings), ((), findings)]
    for fields, entries in steps:
        same = [entry for entry in entries if entry.has(wanted, fields)]
        if len(same) == 1:
            found = same[0]
            is_same = asks and found.has(wanted, JUDGEMENT) if len(findings) > 1 else found.has(wanted, ("class",))
            stays = found.values.get("Status") in NEEDS_ANSWER and not is_same
            return found.block if found in waiting and not stays else None
    return None


def _findings_at(text: str, key: tuple[str, str]) -> list[_Assessed]:
    """Return the assessed entries of a title and place, without each class stop whose finding has another entry."""
    found = [_Assessed(block, entry_values(block.group()), entry_assessment(block.group()))
             for block in ENTRY.finditer(text)]
    found = [entry for entry in found
             if entry.assessment and (entry.values["Title"], entry.values.get("Where")) == key]
    own = [entry for entry in found if entry.values.get("Status") != CLASS_STOP]
    return [entry for entry in found if entry in own
            or not any(other.has(entry.assessment, ("component", "class")) for other in own)]


def _is_open_judgement(values: dict[str, str]) -> bool:
    return values.get("Status") in OPEN_STATUSES and not has_answer(values) and "Ruling" not in values


def title_and_place(item: dict) -> tuple[str, str]:
    """Return the title and the place of a finding as its entry shows them."""
    return one_line(item["title"]), one_line(item["where"])


def is_stop_of(entry: str, label: str, source: str) -> bool:
    """Tell whether the entry of the log is a class stop with the class and the source."""
    values = entry_values(entry)
    return (values.get("Class") == label and values.get("Status") == CLASS_STOP
            and _is_of_source(values, source))


def stopped_assessments(text: str, label: str, source: str) -> list[tuple[tuple[str, str], dict]]:
    """Return the title and place, and the assessment, of each class stop of the class and the source that has one."""
    found = []
    for entry in split_entries(text)[1:]:
        assessment = entry_assessment(entry)
        if assessment and is_stop_of(entry, label, source):
            values = entry_values(entry)
            found.append(((values["Title"], values.get("Where", "")), assessment))
    return found


def refused_entries(text: str, source: str | None = None) -> dict[tuple[str, str], dict[str, str]]:
    """Return each title and place of a refused finding without an answer, with the values of its entry.

    An entry that a stage answer settled in vain does not count.
    The pairs of `- Counts for:` are included; an entry of the finding itself wins over one that only counts it.
    With source, only the entries of that source count.
    """
    found: dict[tuple[str, str], dict[str, str]] = {}
    for entry in split_entries(text)[1:]:
        values = entry_values(entry)
        if ("Refused proposals" not in values or has_answer(values) or is_settled_in_vain(values)
                or values.get("Status") == CLASS_STOP or (source and not _is_of_source(values, source))):
            continue
        for pair in _counted_pairs(values):
            found.setdefault(pair, values)
        found[values["Title"], values.get("Where", "")] = values
    return found


def refused_places(text: str, source: str | None = None) -> dict[tuple[str, str], str]:
    """Return the text of `- Refused because:` for each title and place of refused_entries."""
    return {key: values.get("Refused because", "") for key, values in refused_entries(text, source).items()}


def _counted_pairs(values: dict[str, str]) -> list[tuple[str, str]]:
    # A person can break the line.
    try:
        return [(one_line(title), one_line(where)) for title, where in json.loads(values.get("Counts for", "[]"))]
    except (ValueError, TypeError, AttributeError):
        return []


def decision_counts(text: str) -> tuple[int, int]:
    """Return how many files and how many questions of the log the stage decided without the owner.

    A ruling that follows no question counts as a question, unless the reviewer refused the fix of the entry.
    """
    not_alone = {f"- {key}" for key in (OWNER_ANSWER, STAGE_ANSWER, EARLIER_ANSWER, "Refused proposals")}
    files = questions = 0
    for entry in split_entries(text):
        lines = entry.splitlines()
        keys = {line.partition(":")[0] for line in lines}
        by_stage = f"- Status: {STAGE_DECIDED}" in lines
        ruled_alone = "- Ruling" in keys and not keys & not_alone
        if by_stage and "- File" in keys:
            files += 1
        elif (by_stage and "- Question" in keys) or ruled_alone:
            questions += 1
    return files, questions


def stage_choices(text: str, sources: tuple[str, ...]) -> list[str]:
    """Return the choice of each question that the stage decided and whose Source starts with one of sources."""
    entries = [entry_values(entry) for entry in split_entries(text)[1:]]
    return [values.get("Choice", "") for values in entries
            if "Question" in values and values.get("Status") == STAGE_DECIDED
            and values.get("Source", "").startswith(sources)]


def review_counts(text: str) -> tuple[int, int, int, int]:
    """Return how many findings of the log are fixed, asked to the owner, recorded without a question, and closed.

    A fixed or closed finding with an owner answer also counts as asked. A limit that the owner accepted is not closed.
    """
    fixed = asked = recorded = closed = 0
    for entry in split_entries(text)[1:]:
        if SETTLED_ENTRY.match(entry):
            continue
        values = entry_values(entry)
        status, by_owner = values.get("Status", ""), OWNER_ANSWER in values
        fixed += status == FIXED
        asked += by_owner or _needs_question(values)
        recorded += status == TECH_DEBT and not by_owner
        closed += status.startswith(CLOSED) and status != LIMIT_ACCEPTED
    return fixed, asked, recorded, closed


def _needs_question(values: dict[str, str]) -> bool:
    status = values.get("Status", "")
    decided = status in (STOP_ACCEPTED, STAGE_DECIDED, OWNER_DECIDED, FIXED, TECH_DEBT) or status.startswith(CLOSED)
    is_security = status == SECURITY_QUESTION or (status == OPEN_AFTER_CAP and "Assessment" in values)
    is_minor = values.get("Source", "").endswith("(minor)") and not is_security
    return not decided and not has_answer(values) and "Ruling" not in values and not is_minor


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


def kept_closed_reason(path: str) -> str:
    """Return the Reason of an entry that stays undone because the owner kept the file closed."""
    return f"{OWNER_KEPT}{shown_path(path)} closed"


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
        values.append((OWNER_ANSWER, record["owner_answer"]))
    values += [("Source", f"Task {task}"), ("Status", record["status"])]
    lines = [f"## F{number}. {title}", "", settled_line(record),
             *(f"- {key}: {one_line(value)}" for key, value in values)]
    return "\n".join(lines) + "\n"


def question_entry(number: int, values: list[tuple[str, str]], title: str) -> str:
    """Return the text of the entry of a question of a stage; the title and each value are on one line already."""
    return "\n".join([f"## F{number}. {title}", "", *(f"- {key}: {value}" for key, value in values)]) + "\n"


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
