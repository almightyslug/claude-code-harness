"""The files of a described fix: the start of its round, the proposals, the package of the reviewer and the answers."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

TOOLS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS_DIR))
sys.path.insert(0, str(TOOLS_DIR.parent / "hooks"))
from _assessment import LAST_ROUND  # noqa: E402
from _findings_log import (  # noqa: E402
    entry_assessment, entry_value, entry_values, one_line, shown_path, title_and_place, write_log,
)
from _reports import FINDING_ID, PROPOSAL_KEYS, SEVERITIES  # noqa: E402
from _state import replace_json  # noqa: E402

TRIES_AFTER_REFUSAL = 2
MAX_PROPOSALS = 1 + TRIES_AFTER_REFUSAL
FAILED_CHECK = "failed check"
ACCEPTED_KEY = "Accepted proposal"
FINAL_PREFIX = "final"
NOT_KEPT = "not kept"  # the recorded state of a path that is there and is no file or link, such as a submodule
SUBMODULE_MODE = "160000"
TASK_FIX_FILE = re.compile(r"(task-\d+)-fix-round-(\d+)\.md")
BLOCK_HEADING = re.compile(rf"## ({FINDING_ID.pattern})\. (.*)")
FINDINGS_FILE = re.compile(rf"(task-\d+|{FINAL_PREFIX})-findings-(\d+)\.json")
STOPPED_FINDING = re.compile(
    r"(?m)^  - (?P<id>\S+)\. (?P<title>.*) \((?P<severity>\w+)\) at (?P<where>.*?)\. "
    r"What: (?P<what>.*) Why: (?P<why>.*)$")
NO_RESIDUAL = re.compile(r"none\s*(?:$|[:,.;]|-\s)", re.I)
NO_HINT = "Jev found no repeated cause and no open harm."


class Block(NamedTuple):
    """A finding of a fix-round file, or a class that a ruling closes; the label is the finding id or the class."""

    label: str
    is_class: bool
    text: str


class Round(NamedTuple):
    """A fix round of a workspace; the prefix of its files is `task-<N>` or `final`."""

    workspace: Path
    prefix: str
    number: int


class Refused(NamedTuple):
    """A finding, or a class that a ruling closes, whose last proposal the reviewer refused.

    reason is the one of the last redo; counts_for has the title and place of each other stopped finding of the class.
    """

    block: Block
    finding: dict
    reason: str
    counts_for: list[tuple[str, str]]


class Outcome(NamedTuple):
    """How many blocks of a round are open, accepted and refused; unsettled has the refused ones still in the file."""

    open: int
    accepted: int
    refused: int
    unsettled: list[Refused]


def round_of(workspace: Path, task: str | None, number: int) -> Round:
    return Round(workspace, f"task-{task}" if task else FINAL_PREFIX, number)


def blocks(fix_text: str) -> list[Block]:
    """Return the blocks of a fix-round file."""
    return [block for part in _parts(fix_text) if (block := _block_of(part))]


def _parts(fix_text: str) -> list[str]:
    return re.split(r"(?m)^(?=##? )", fix_text)


def _block_of(part: str) -> Block | None:
    heading = BLOCK_HEADING.match(part)
    if heading is None:
        return None
    label, title = heading.groups()
    return Block(label, title == f"Class {label}", part)


def fix_file(rnd: Round) -> Path:
    name = "final-fix-round.md" if rnd.prefix == FINAL_PREFIX else f"{rnd.prefix}-fix-round-{rnd.number}.md"
    return rnd.workspace / name


def start_file(rnd: Round) -> Path:
    return rnd.workspace / f"{rnd.prefix}-proposal-{rnd.number}-start.json"


def start_round(workspace: Path, task: str | None, number: int, root: Path) -> Round:
    """Record the state of the repository, or keep the record that the round has already.

    A final round takes the first number from number on that is free or that started after the newest final review.
    """
    rnd = round_of(workspace, task, number)
    while not task and start_file(rnd).exists() and not is_current(rnd):
        rnd = rnd._replace(number=rnd.number + 1)
    if start_file(rnd).exists():
        return rnd
    if not fix_file(rnd).is_file():
        raise FileNotFoundError(f"the fix-round file {fix_file(rnd)} does not exist")
    files = {path: _file_state(root / path) for path in _uncommitted(root)}
    shutil.rmtree(_kept_folder(rnd), ignore_errors=True)
    for path, state in files.items():
        if state not in (None, NOT_KEPT):
            kept = _kept_folder(rnd) / path
            kept.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(root / path, kept, follow_symlinks=False)
    replace_json(start_file(rnd), {
        "review": _newest_review(rnd), "head": _git(root, "rev-parse", "HEAD").strip(),
        "tree": _git(root, "rev-parse", "HEAD^{tree}").strip(), "files": files, "untracked": _untracked(rnd, root)})
    return rnd


def is_current(rnd: Round) -> bool:
    """Tell whether no review came after the start of the round."""
    return _load(start_file(rnd))["review"] == _newest_review(rnd)


def _newest_review(rnd: Round) -> int | None:
    return max((number for prefix, number, _ in _findings_files(rnd.workspace) if prefix == rnd.prefix), default=None)


def unaccepted(fix_file: Path) -> list[str]:
    """Return the label of each block of the file that is no failed check and has no accepted proposal."""
    if not fix_file.is_file():
        return []
    rnd = _round_of_file(fix_file)
    accepted = {(label, f"try {number}") for label, number in _accepted_tries(rnd).items()} if rnd else set()
    return [block.label for block in blocks(fix_file.read_text(encoding="utf-8"))
            if entry_value(block.text, "Class") != FAILED_CHECK
            and (block.label, entry_value(block.text, ACCEPTED_KEY)) not in accepted]


def _round_of_file(path: Path) -> Round | None:
    """Return the round of a fix-round file; the final file belongs to the final round with the highest number."""
    if match := TASK_FIX_FILE.fullmatch(path.name):
        return Round(path.parent, match[1], int(match[2]))
    if path.name != f"{FINAL_PREFIX}-fix-round.md":
        return None
    starts = path.parent.glob(f"{FINAL_PREFIX}-proposal-*-start.json")
    return Round(path.parent, FINAL_PREFIX, max((int(start.name.split("-")[2]) for start in starts), default=0))


def next_try(rnd: Round) -> int:
    """Return the number of the next proposal of the round."""
    return 1 + len(_answers(rnd))


def open_blocks(rnd: Round) -> list[Block]:
    """Return the blocks that need a proposal: neither a failed check, nor accepted, nor refused too often."""
    closed = {*_accepted_tries(rnd), *_refusals(rnd)}
    return [block for block in blocks(fix_file(rnd).read_text(encoding="utf-8"))
            if entry_value(block.text, "Class") != FAILED_CHECK and block.label not in closed]


def _accepted_tries(rnd: Round) -> dict[str, int]:
    """Return the try of each accepted proposal, by the label of its block."""
    return {item["finding"]: number for number, report in enumerate(_answers(rnd), 1) for item in report["answers"]
            if item["answer"] == "accept"}


def _refusals(rnd: Round) -> dict[str, str]:
    """Return the reason of the last redo for the label of each block that was refused too often."""
    reasons: dict[str, list[str]] = {}
    for report in _answers(rnd):
        for item in report["answers"]:
            if item["answer"] == "redo":
                reasons.setdefault(item["finding"], []).append(item["reason"])
    return {label: given[-1] for label, given in reasons.items() if len(given) >= MAX_PROPOSALS}


def proposal_defects(rnd: Round, proposals: list[dict]) -> list[str]:
    """Return a line for each open block without a proposal and for each proposal without an open block of its own."""
    labels = [block.label for block in open_blocks(rnd)]
    defects, seen = [], set()
    for index, item in enumerate(proposals):
        if item["finding"] not in labels:
            defects.append(f"proposals[{index}] names no open block")
        elif item["finding"] in seen:
            defects.append(f"proposals[{index}] repeats a finding")
        seen.add(item["finding"])
    return defects + [f"proposals lacks the open block {label}" for label in labels if label not in seen]


def repository_changes(rnd: Round, root: Path) -> tuple[list[str], list[str]]:
    """Return a defect line for each tracked file that changed since the start, and the new files."""
    start = _load(start_file(rnd))
    known = start["files"]
    committed = set(_names(root, "diff", "--name-only", "--no-renames", start["tree"], "HEAD"))
    commits = _git(root, "rev-list", f"{start['head']}..HEAD").split() if committed else []
    staged = set(_names(root, "diff", "--cached", "--name-only", "--no-renames"))
    modes = {path: entry.split()[0] for entry, _, path in
             (line.partition("\t") for line in _names(root, "ls-tree", "-r", start["tree"]))}
    before = {path: NOT_KEPT for path, mode in modes.items() if mode == SUBMODULE_MODE} | known
    changed = committed | (set(_uncommitted(root)) - set(known))
    changed |= {path for path, state in known.items() if _file_state(root / path) != state}
    defects = [f"{shown_path(path)} changed since the start. Take your change out: "
               f"{_undo(rnd, before, path, commits if path in committed else [], path in staged, path in modes)}."
               for path in sorted(changed)]
    return defects, sorted(set(_untracked(rnd, root)) - set(start["untracked"]))


def _undo(rnd: Round, before: dict[str, str | None], path: str, commits: list[str], staged: bool, tracked: bool) -> str:
    """Return the steps that give the path its state of the start; commits has the commits that changed it.

    before has the recorded states and the submodules, and tracked tells that the tree of the start holds the path.
    Only a path that was absent at the start gets a deletion.
    """
    name = shlex.quote(path) if path.isprintable() else shown_path(path)
    revert = f"git revert --no-edit {' '.join(commits)}"
    first = f"{revert}, then " if commits else ""
    if path in before:
        if before[path] is None:
            return f"{first}delete {name} again"
        if before[path] == NOT_KEPT:
            return revert if commits else f"git restore --staged {name}"
        return f"{first}copy {shlex.quote(str(_kept_folder(rnd) / path))} back to {name}"
    if not tracked:  # the start has no copy of this file, and a revert or a restore of the worktree would delete it
        return f"{first}git restore --source={commits[0]} {name}" if commits else f"git restore --staged {name}"
    flags = "--staged --worktree " if staged else ""
    return f"git restore {flags}{name}, or {revert if commits else 'git revert --no-edit <commit>'} for a commit"


def finding_of(rnd: Round, block: Block) -> dict:
    """Return the finding of the block; a ruled class gives its stopped finding with the highest severity.

    With equal severity, a security path of the level critical or high comes first.
    """
    def rank(item: dict) -> tuple[int, bool]:
        # The severity follows the level, so a security path that is not minor has the level critical or high.
        is_path = item["kind"] == "security" and item["assessment"]["result"] == "path"
        return SEVERITIES.index(item["severity"]), not is_path

    return min(_findings_of(rnd, block), key=rank)


def _findings_of(rnd: Round, block: Block) -> list[dict]:
    """Return the finding of the block, or each stopped finding of a ruled class."""
    built = {"kind": "quality", "in_task": True, "fix_cost": "unknown"}
    if block.is_class:
        items = [{**built, **match.groupdict(), "class": block.label} for match in STOPPED_FINDING.finditer(block.text)]
    else:
        values = {key.lower(): value for key, value in entry_values(block.text).items()}
        assessment = entry_assessment(block.text)
        items = [{**built, "id": block.label, **{key: values.get(key, "") for key in
                                                 ("title", "severity", "class", "where", "what", "why")},
                  **({"kind": "security", "assessment": assessment} if assessment else {})}]
    reviewed = {item["id"]: item for prefix, _, path in _findings_files(rnd.workspace) if prefix == rnd.prefix
                for item in _load(path)["findings"]}
    return [reviewed.get(item["id"], item) for item in items]


def write_package(rnd: Round, report: dict, new_files: list[str], brief: str) -> Path:
    """Write the proposals and the package of the reviewer, and return the path of the package.

    brief is the text of the task brief, or the paths of the plan and of the spec.
    """
    number, proposals = next_try(rnd), report["proposals"]
    digest = hashlib.sha256(json.dumps(proposals, sort_keys=True).encode()).hexdigest()
    key = f"{rnd.number}-{number}-{digest}"
    replace_json(_proposal_file(rnd, number), {"key": key, "proposals": proposals})
    parts = [f"Package key: {key}", "# The fix-round file", fix_file(rnd).read_text(encoding="utf-8"),
             "# The proposals", _fenced(proposals), "# The hints of Jev", "\n".join(_hints(rnd, number, proposals))]
    if new_files:
        parts += ["# Warnings", "\n".join(f"- New file since the start: {shown_path(path)}" for path in new_files)]
    parts += ["# The task", brief]
    for earlier, answers in enumerate(_answers(rnd), 1):
        parts += [f"# Try {earlier}: the proposals and the answers",
                  _fenced(_load(_proposal_file(rnd, earlier))["proposals"]), _fenced(answers["answers"])]
    path = rnd.workspace / f"{rnd.prefix}-proposal-package-{rnd.number}-{number}.md"
    write_log(path, "\n\n".join(parts) + "\n")
    return path


def has_answers(rnd: Round) -> bool:
    """Tell whether the reviewer answered the newest package of the round."""
    return next_try(rnd) > 1 and not _proposal_file(rnd, next_try(rnd)).exists()


def answer_defects(rnd: Round, report: dict) -> list[str]:
    """Return a line for each answer that does not fit the newest package; saved answers must be equal."""
    path = _proposal_file(rnd, next_try(rnd) - has_answers(rnd))
    if not path.exists():
        raise FileNotFoundError(f"round {rnd.number} has no package; run report.py proposal check first")
    package = _load(path)
    if report["package"] != package["key"]:
        return [f"package must be {package['key']}, the key of the newest package"]
    if has_answers(rnd):
        same = report["answers"] == _answers(rnd)[-1]["answers"]
        return [] if same else ["answers differ from the saved answers for this package"]
    if report["verdict"] == "blocked":
        return []
    labels = [item["finding"] for item in package["proposals"]]
    given = [item["finding"] for item in report["answers"]]
    return ([f"answers[{index}] names no proposal of the package" for index, label in enumerate(given)
             if label not in labels]
            + [f"answers lacks the finding {label}" for label in labels if label not in given])


def save_answers(rnd: Round, report: dict) -> None:
    """Keep the answers to the newest package; answers that are saved already stay as they are."""
    if not has_answers(rnd):
        replace_json(answers_file(rnd, next_try(rnd)), report)


def round_outcome(rnd: Round) -> Outcome:
    """Return the outcome of the answers up to now."""
    refusals = _refusals(rnd)
    unsettled = []
    for block in blocks(fix_file(rnd).read_text(encoding="utf-8")):
        if block.label in refusals:
            chosen = finding_of(rnd, block)
            others = [title_and_place(item) for item in _findings_of(rnd, block) if item["id"] != chosen["id"]]
            unsettled.append(Refused(block, chosen, refusals[block.label], others))
    return Outcome(len(open_blocks(rnd)), len(_accepted_tries(rnd)), len(refusals), unsettled)


def settle_round(rnd: Round) -> None:
    """Write each accepted proposal into its block of the fix-round file, and take each refused block out.

    The caller first writes the refused findings into the findings log: their text is lost with the block.
    """
    path = fix_file(rnd)
    text = path.read_text(encoding="utf-8")
    accepted, refusals = _accepted_tries(rnd), _refusals(rnd)
    parts = []
    for part in _parts(text):
        block = _block_of(part)
        if block and block.label in refusals:
            continue
        if block and block.label in accepted and entry_value(part, ACCEPTED_KEY) is None:
            part = with_lines(part, _accepted_lines(rnd, block.label, accepted[block.label]))
        parts.append(part)
    if "".join(parts) != text:
        write_log(path, "".join(parts))


def with_lines(entry: str, lines: str) -> str:
    """Return the block or the log entry with the lines directly below its text."""
    body = entry.rstrip("\n")
    return f"{body}\n{lines}{entry[len(body):]}"


def _accepted_lines(rnd: Round, label: str, number: int) -> str:
    [proposal] = [item for item in _load(_proposal_file(rnd, number))["proposals"] if item["finding"] == label]
    lines = [f"- {ACCEPTED_KEY}: try {number}"]
    for key in PROPOSAL_KEYS:
        if key != "finding":
            value = proposal[key]
            text = value if isinstance(value, str) else "; ".join(value) or "none"
            lines.append(f"- Proposed {key}: {one_line(text)}")
    return "".join(f"{line}\n" for line in lines)


def reviewed_findings(rnd: Round) -> list[dict]:
    """Return each finding of the review that opened the round."""
    review = _load(start_file(rnd))["review"]
    return [item for prefix, number, path in _findings_files(rnd.workspace) if (prefix, number) == (rnd.prefix, review)
            for item in _load(path)["findings"]]


def refused_line(name: str, count: int) -> str:
    """Return the ledger line of a round with refused findings; name is "Task <N>" or "Final review"."""
    return f"{name}: {count} defects without an accepted fix"


def step_line(name: str, rnd: int, step: str, number: int) -> str:
    """Return the ledger line of a step; name is "Task <N>" or "Final review", number is the try."""
    limit = f"/{LAST_ROUND}" if rnd <= LAST_ROUND else ""
    return f"{name}: fix round {rnd}{limit}, {step} (try {number} of {MAX_PROPOSALS})"


def _hints(rnd: Round, number: int, proposals: list[dict]) -> list[str]:
    """Compare the findings of the cycle and return the lines about the answers of Jev."""
    data = _comparison(rnd, proposals)
    path = rnd.workspace / f"{rnd.prefix}-jev-{rnd.number}-{number}.json"
    replace_json(path, data)
    try:
        done = subprocess.run(["node", str(TOOLS_DIR / "jev-check.mjs"), "findings", str(path)],
                              capture_output=True, encoding="utf-8", errors="replace")
    except OSError:
        return ["The comparison was not done: node did not start."]
    try:
        result = json.loads(done.stdout)
    except ValueError:
        return [f"The comparison was not done: jev-check.mjs failed (exit {done.returncode})."]
    if result["skipped"] is not None:
        return [f"The comparison was not done: {one_line(result['skipped'])}."]
    labels = {asked["finding"]: item["finding"] for asked, item in zip(data["proposals"], proposals, strict=True)}
    titles = [one_line(item["title"]) for item in data["findings"]]
    lines = []
    for hint in result["hints"]:
        label, other = labels[hint["finding"]], hint["other"]
        lines.append(f"- {hint['p']:.2f}: " + (
            f"the residual of {label} can still permit its harm" if other is None
            else f"{label} can have the same cause as {json.dumps(titles[other], ensure_ascii=False)}"))
    lines = lines or [NO_HINT]
    for failed in result["failed"]:
        name = f"the residual of {labels[failed['finding']]}" if failed["other"] is None else titles[failed["other"]]
        lines.append(f"- Not compared: {name}. Cause: {one_line(failed['cause'])}.")
    return lines


def _comparison(rnd: Round, proposals: list[dict]) -> dict:
    """Return the input of `jev-check.mjs findings`: the findings of the cycle and the proposals to compare."""
    rows: list[dict] = []
    places: dict[tuple[str, str], int] = {}

    def add(prefix: str, item: dict) -> int:
        places[prefix, item["id"]] = len(rows)
        rows.append({"task": prefix, "id": item["id"], "title": item["title"], "where": item["where"],
                     "text": item["what"], "harm": item["why"]})
        return len(rows) - 1

    for prefix, _, path in _findings_files(rnd.workspace):
        for item in _load(path)["findings"]:
            add(prefix, item)
    named = {block.label: block for block in open_blocks(rnd)}
    asked = []
    for item in proposals:
        block = named[item["finding"]]
        chosen = finding_of(rnd, block)["id"]
        own = {found["id"]: found for found in _findings_of(rnd, block)}
        indexes = {fid: places[rnd.prefix, fid] if (rnd.prefix, fid) in places else add(rnd.prefix, found)
                   for fid, found in own.items()}
        residual = item["residual"].strip()
        asked.append({"finding": indexes[chosen], "skip": [index for fid, index in indexes.items() if fid != chosen],
                      "residual": None if NO_RESIDUAL.match(residual) else residual})
    return {"findings": rows, "proposals": asked}


def _findings_files(workspace: Path) -> list[tuple[str, int, Path]]:
    """Return the prefix, the number and the path of each findings file, the newest of a prefix last."""
    return sorted((match.group(1), int(match.group(2)), path) for path in workspace.iterdir()
                  if (match := FINDINGS_FILE.fullmatch(path.name)))


def _answers(rnd: Round) -> list[dict]:
    """Return the report of each answers file of the round, by its try."""
    count = len(list(rnd.workspace.glob(f"{rnd.prefix}-answers-{rnd.number}-*.json")))
    return [_load(answers_file(rnd, number)) for number in range(1, count + 1)]


def answers_file(rnd: Round, number: int) -> Path:
    return rnd.workspace / f"{rnd.prefix}-answers-{rnd.number}-{number}.json"


def _proposal_file(rnd: Round, number: int) -> Path:
    return rnd.workspace / f"{rnd.prefix}-proposal-{rnd.number}-{number}.json"


def _kept_folder(rnd: Round) -> Path:
    return rnd.workspace / f"{rnd.prefix}-proposal-{rnd.number}-kept"


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _fenced(value: object) -> str:
    return f"```json\n{json.dumps(value, indent=2)}\n```"


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, encoding="utf-8",
                          errors="surrogateescape").stdout


def _names(root: Path, command: str, *args: str) -> list[str]:
    return _git(root, command, "-z", *args, "--").split("\0")[:-1]


def _uncommitted(root: Path) -> list[str]:
    return _names(root, "diff", "--name-only", "--no-renames", "HEAD")


def _untracked(rnd: Round, root: Path) -> list[str]:
    """Return each untracked file outside the workspace that git does not ignore."""
    workspace = rnd.workspace.resolve()
    return [path for path in _names(root, "ls-files", "--others", "--exclude-standard")
            if not (root.resolve() / path).is_relative_to(workspace)]


def _file_state(path: Path) -> str | None:
    """Return a hash of the content with the mode that git knows, NOT_KEPT for no file or link, or None for no path."""
    if path.is_symlink():
        kind, content = "link", os.fsencode(os.readlink(path))
    elif path.is_file():
        kind, content = "executable" if path.stat().st_mode & 0o100 else "file", path.read_bytes()
    else:
        return NOT_KEPT if path.exists() else None
    return f"{kind} {hashlib.sha256(content).hexdigest()}"
