"""The findings log of a plan: its path, its lock and its entries."""
from __future__ import annotations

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
ENTRY_HEADING = re.compile(r"^## F(\d+)\. (.*)$")
# Each key that an entry can have; put_entry keeps a line with another key as a line by hand.
ENTRY_KEYS = ("Where", "What is wrong", "Risk", "Cost", "Source", "Class", "Status", "Earlier ids", "Options")
# The heading, one empty line and the lines up to the next empty line or heading.
ENTRY = re.compile(r"^## F(\d+)\. .*\n?(?:\r?\n)?(?:(?!## |\r?\n).+\n?)*", re.MULTILINE)
WRITTEN_LINE = re.compile(rf"## F\d+\. |\r?\n|- (?:{'|'.join(ENTRY_KEYS)}):")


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
              options: list[str] | None = None) -> str:
    """Return the text of an entry, with each value on one line."""
    values = [("Where", item["where"]), ("What is wrong", item["what"]), ("Risk", item["why"]),
              ("Cost", item["fix_cost"]), ("Source", f"{source} ({item['severity']})"), ("Class", item["class"])]
    if status:
        values.append(("Status", status))
    if earlier:
        values.append(("Earlier ids", ", ".join(earlier)))
    if options:
        values.append(("Options", " | ".join(options)))
    lines = [f"## F{number}. {one_line(item['title'])}", "", *(f"- {key}: {one_line(value)}" for key, value in values)]
    return "\n".join(lines) + "\n"


def split_entry(block: str) -> tuple[str, str]:
    """Return the entry as a writer rendered it, and the lines by hand between and directly below its lines."""
    written, by_hand = "", ""
    for line in re.findall(r".*\n|.+", block):
        if WRITTEN_LINE.match(line):
            written += line
        else:
            by_hand += line
    return written, by_hand


def put_entry(path: Path, match: Callable[[str], bool], render: Callable[[int], str]) -> None:
    """Replace the entry that match accepts and keep its number, or append an entry with the next number.

    A line by hand stays, directly below the entry. An equal text writes nothing.
    """
    with log_lock(path):
        text, highest, _ = read_log(str(path))
        for block in ENTRY.finditer(text):
            written, by_hand = split_entry(block.group())
            if match(written):
                entry = render(int(block.group(1)))
                if entry != written:
                    write_log(path, text[:block.start()] + entry + by_hand + text[block.end():])
                return
        write_log(path, with_entries(path, text, [render(highest + 1)]))
