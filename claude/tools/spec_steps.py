"""The step machine of the spec stage: the first open step of a cycle and its one action."""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

TOOLS = Path(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, str(TOOLS.parent / "hooks"))
from _paths import main_repo_root  # noqa: E402

STEP_NAMES = (
    "profile", "questions", "answers", "contract approval",
    "spec format", "coverage", "logic review", "UX review",
)
ALL_CLOSED = len(STEP_NAMES) + 1
SPEC_SUFFIX = "-design.md"
RECORD_NAME = "spec.json"
LOCK_NAME = "spec.lock"
REVIEW_1, REVIEW_2 = "spec-logic-review-1.md", "spec-logic-review-2.md"
UX_REPORT = "spec-ux-review.md"
APPROVE = "Verdict: Approve"
APPROVE_WITH_FIXES = "Verdict: Approve with fixes"
VERDICTS = (APPROVE, APPROVE_WITH_FIXES, "Verdict: Revise")
OPEN_SECTION = re.compile(r"^#+\s*(Critical|Important)\b")
CHANGE_LINE = re.compile(r"^User-visible change: (yes|no)\s*$", re.M)
COUNTS_LINE = re.compile(r"^covered (\d+), missing (\d+), added (\d+), errors (\d+)$")
SKIP_PREFIX = "jev-check skipped:"
JEV_ERROR_PREFIX = "jev-check: "
APPROVAL_KINDS = ("contract", "coverage", "no-ux", "logic-review", "no-analyzers")
ADDED_NOTE = 'note: act on each added flag as the contract skill says, section "4. Act on each flag"'

ACTION_PROFILE = (
    "Brainstorming: the builder check does not run. After the owner approves the design, "
    "run the edge-cases skill, section 1 (profile and document freshness)."
)
ACTION_QUESTIONS = (
    "After the owner approves the design, run the edge-cases skill, sections 2 and 3: "
    "write {name}-inputs.yaml, run edge-questions.py select, ask the owner the batch."
)
ACTION_ANSWERS = (
    "Run the edge-cases skill, section 4, and the contract skill, step 1: "
    "write {name}-contract.json with one item per question."
)
ACTION_CONTRACT_FIRST = (
    "Show the owner the contract items that have no question field, then run: "
    "python3 ~/.claude/tools/stage.py spec approve contract --spec {spec} "
    "The native prompt of that command is the owner's approval; ask no choice form about the contract."
)
ACTION_CONTRACT_LATER = (
    "Show the owner only the items listed above, then run: "
    "python3 ~/.claude/tools/stage.py spec approve contract --spec {spec} "
    "The native prompt of that command is the owner's approval; ask no choice form about the contract."
)
ACTION_SPEC_FORMAT = "Write or fix the spec. Defects of spec-check.py are listed above."
ACTION_COVERAGE_MISSING = (
    'Act on each flag as the contract skill says, section "4. Act on each flag", then run this command again.'
)
ACTION_COVERAGE_ERRORS = (
    "Run this command again once; it asks Jev again. If the error stays, tell the owner which items Jev "
    "cannot check and ask with the question tool. After the approval run: "
    "python3 ~/.claude/tools/stage.py spec approve coverage --spec {spec}"
)
ACTION_COVERAGE_SKIP = (
    "Jev is unavailable: {reason}. The plan stage does not start without the coverage check. Tell the owner "
    "that Jev is unavailable and that the plan stage waits for the coverage check. Run this command again later."
)
ACTION_JEV_FAILED = "Fix the cause that the defect line names, then run this command again."
ACTION_REVIEW_1 = (
    "Dispatch subagent_type spec-logic-reviewer with model opus; the prompt gives the spec path and the "
    "contract path. Save its report as {folder}/spec-logic-review-1.md. Tell the owner each finding and "
    "its fix in plain words; fix each Minor finding in the spec without a question."
)
ACTION_REVIEW_2 = (
    "Fix every Critical and Important finding of round 1 in the spec, then dispatch the reviewer again and "
    "save its report as {folder}/spec-logic-review-2.md. Tell the owner each finding and its fix in plain "
    "words; fix each Minor finding in the spec without a question."
)
ACTION_REVIEW_DECISION = (
    "Ask the owner about each open Critical and Important finding with the question tool. "
    "Then run: python3 ~/.claude/tools/stage.py spec approve logic-review --spec {spec}"
)
ACTION_UX_YES = (
    "Dispatch subagent_type spec-ux-reviewer with model opus; the prompt gives the spec path, the repo path "
    "and the report path {folder}/spec-ux-review.md. Show the findings to the owner with the question tool. "
    "Write each accepted finding into the spec and into the contract as a decision."
)
ACTION_UX_NO = "Run: python3 ~/.claude/tools/stage.py spec approve no-ux --spec {spec}"
ACTION_ALL_CLOSED = (
    "read ~/.claude/workflow/stages.md, then run: python3 ~/.claude/tools/stage.py start plan --spec {spec}"
)


class Usage(Exception):
    """A usage error: exit 64, no session starts and no file is written."""


class Refusal(Exception):
    """A refused command: exit 4, the state stays unchanged."""


@dataclass
class SpecCycle:
    """The files of one spec cycle; spec_arg is the --spec value as the command got it."""

    root: Path
    name: str
    spec: Path
    spec_arg: str
    folder: Path
    questions: Path
    contract: Path


@dataclass
class Evaluation:
    """The first open step (9 when all are closed) and the lines that describe it.

    changed names the file that changed after the contract approval or after
    the coverage check when that change opened step 4 or step 6.
    """

    step: int
    defects: list[str]
    info: list[str]
    action: str
    changed: str | None = None


@dataclass
class OpenStep:
    defects: list[str]
    action: str
    changed: str | None = None


def make_cycle(root: Path, spec: Path, spec_arg: str) -> SpecCycle:
    """Return the cycle of a spec path inside the repository root."""
    name = spec.name[: -len(SPEC_SUFFIX)]
    return SpecCycle(
        root=root,
        name=name,
        spec=spec,
        spec_arg=spec_arg,
        folder=root / ".superpowers" / "stages" / name,
        questions=spec.with_name(f"{name}-questions.json"),
        contract=spec.with_name(f"{name}-contract.json"),
    )


def locate(spec_arg: str, cwd: Path) -> SpecCycle:
    """Return the cycle of a --spec value; the spec file may be absent. Raise Usage on a defect."""
    spec = Path(os.path.realpath(cwd / spec_arg))
    if not spec.name.endswith(SPEC_SUFFIX) or spec.name == SPEC_SUFFIX:
        raise Usage(f"the spec file name {spec.name} must end with {SPEC_SUFFIX}")
    folder = spec.parent
    while not folder.is_dir():
        folder = folder.parent
    root = main_repo_root(str(folder))
    if root is None:
        raise Usage("not inside a git repository")
    return make_cycle(Path(root), spec, spec_arg)


def read_object(path: Path) -> tuple[dict | None, str | None]:
    """Return the JSON object of a file, or None and the defect; an absent file has no defect."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None, None
    except ValueError:
        return None, "not valid JSON"
    if not text.strip():
        return None, "the file is empty"
    try:
        data = json.loads(text)
    except ValueError:
        return None, "not valid JSON"
    if not isinstance(data, dict):
        return None, "not a JSON object"
    return data, None


def read_listing(path: Path, key: str) -> tuple[dict | None, str | None]:
    """Return the JSON object of a file whose key holds a list, or None and the defect."""
    data, defect = read_object(path)
    if data is not None and not isinstance(data.get(key), list):
        return None, f"no {key} list"
    return data, defect


def read_record(cycle: SpecCycle) -> tuple[dict, str | None]:
    """Return the spec record, or {} and the defect text."""
    data, defect = read_object(cycle.folder / RECORD_NAME)
    return (data if data is not None else {}), defect


def write_record(cycle: SpecCycle, record: dict) -> None:
    """Write the spec record through a temp file and an atomic replace."""
    cycle.folder.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=cycle.folder, prefix=".spec.", suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(record, handle, indent=2, ensure_ascii=False)
        handle.write("\n")
    os.replace(tmp, cycle.folder / RECORD_NAME)


def approved_items(contract: dict) -> list[dict]:
    """Return the contract items that have no question field."""
    return [item for item in contract["items"] if isinstance(item, dict) and "question" not in item]


def items_sha256(items: list[dict]) -> str:
    """Return the SHA-256 of the items as JSON with sorted keys."""
    return hashlib.sha256(json.dumps(items, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def file_sha256(path: Path) -> str:
    """Return the SHA-256 of the file bytes."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def as_dict(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def text_lines(text: str) -> list[str]:
    return [line for line in text.splitlines() if line.strip()]


def run_tool(command: list[str], cwd: Path) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            command, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace",
        )
    except OSError as error:
        return subprocess.CompletedProcess(command, 127, "", str(error))


def file_defects(path: Path, defect: str | None) -> list[str]:
    return [f"{path.name}: {defect}"] if defect else []


def read_verdict(path: Path) -> tuple[str | None, str | None]:
    """Return the verdict line of a review report, or None and the defect; an absent report has no defect."""
    try:
        lines = text_lines(path.read_text(encoding="utf-8", errors="replace"))
    except FileNotFoundError:
        return None, None
    if not lines:
        return None, "the file is empty"
    last = lines[-1].strip()
    return (last, None) if last in VERDICTS else (None, "no verdict line")


def has_open_findings(path: Path) -> bool:
    """Tell whether a review report holds a Critical or an Important section with a finding."""
    section, found = False, False
    for line in text_lines(path.read_text(encoding="utf-8", errors="replace")):
        heading = OPEN_SECTION.match(line)
        if heading or line.startswith("#"):
            section = bool(heading)
        elif section and line.strip().rstrip(".").lower() not in ("none", "- none") and line.strip() not in VERDICTS:
            found = True
    return found


def item_changes(stored: object, current: list[dict]) -> list[str]:
    """Return one item line per approved item that was added, changed or removed since the approval."""
    old = {str(item.get("id")): item for item in stored if isinstance(item, dict)} if isinstance(stored, list) else {}
    new = {str(item.get("id")): item for item in current}
    lines = [f"item: {key} {'changed' if key in old else 'added'}" for key, item in new.items() if old.get(key) != item]
    return lines + [f"item: {key} removed" for key in old if key not in new]


def coverage_closed(record: dict, spec_hash: str, contract_hash: str) -> bool:
    jev = as_dict(record.get("jev"))
    if jev.get("spec_sha256") != spec_hash or jev.get("contract_sha256") != contract_hash or jev.get("missing") != 0:
        return False
    if jev.get("errors") == 0:
        return True
    approval = as_dict(as_dict(record.get("approvals")).get("coverage"))
    return approval.get("spec_sha256") == spec_hash and approval.get("contract_sha256") == contract_hash


def jev_failure(proc: subprocess.CompletedProcess) -> str:
    errors = text_lines(proc.stderr)
    if not errors:
        return f"exit {proc.returncode} without a counts line"
    last = errors[-1].strip()
    return last[len(JEV_ERROR_PREFIX):] if last.startswith(JEV_ERROR_PREFIX) else last


class Steps:
    """The checks of the eight steps; each returns None for a closed step."""

    def __init__(self, cycle: SpecCycle, record: dict, run_jev: bool):
        self.cycle = cycle
        self.record = record
        self.run_jev = run_jev
        self.info: list[str] = []

    def fill(self, text: str, **extra: str) -> str:
        cycle = self.cycle
        return text.format(name=cycle.name, spec=cycle.spec_arg, folder=f".superpowers/stages/{cycle.name}", **extra)

    def approvals(self) -> dict:
        return as_dict(self.record.get("approvals"))

    def profile(self) -> OpenStep | None:
        if self.questions() is None:
            return None
        root = str(self.cycle.root)
        profile = [sys.executable, str(TOOLS / "edge-questions.py"), "stale", root]
        documents = [sys.executable, str(TOOLS / "doc-fresh.py"), "stale", root]
        if all(run_tool(check, self.cycle.root).returncode == 0 for check in (profile, documents)):
            return None
        return OpenStep([], self.fill(ACTION_PROFILE))

    def questions(self) -> OpenStep | None:
        data, defect = read_listing(self.cycle.questions, "questions")
        if data is not None:
            return None
        return OpenStep(file_defects(self.cycle.questions, defect), self.fill(ACTION_QUESTIONS))

    def answers(self) -> OpenStep | None:
        questions, _ = read_listing(self.cycle.questions, "questions")
        contract, defect = read_listing(self.cycle.contract, "items")
        if contract is not None:
            answered = [item.get("question") for item in contract["items"] if isinstance(item, dict)]
            ids = [q["id"] for q in questions["questions"] if isinstance(q, dict) and "id" in q]
            if all(qid in answered for qid in ids):
                return None
        return OpenStep(file_defects(self.cycle.contract, defect), self.fill(ACTION_ANSWERS))

    def contract_approval(self) -> OpenStep | None:
        contract, _ = read_listing(self.cycle.contract, "items")
        items = approved_items(contract)
        approval = as_dict(self.approvals().get("contract"))
        if approval.get("items_sha256") == items_sha256(items):
            return None
        if not approval:
            return OpenStep([], self.fill(ACTION_CONTRACT_FIRST))
        self.info += item_changes(approval.get("items"), items)
        return OpenStep([], self.fill(ACTION_CONTRACT_LATER), self.cycle.contract.name)

    def spec_format(self) -> OpenStep | None:
        proc = run_tool([sys.executable, str(TOOLS / "spec-check.py"), str(self.cycle.spec)], self.cycle.root)
        if proc.returncode == 0:
            return None
        defects = [f"{self.cycle.spec.name}: {line}" for line in text_lines(proc.stdout)]
        return OpenStep(defects, self.fill(ACTION_SPEC_FORMAT))

    def coverage_change(self, spec_hash: str, contract_hash: str) -> str | None:
        jev = as_dict(self.record.get("jev"))
        if jev.get("spec_sha256", spec_hash) != spec_hash:
            return self.cycle.spec.name
        if jev.get("contract_sha256", contract_hash) != contract_hash:
            return self.cycle.contract.name
        return None

    def coverage(self) -> OpenStep | None:
        cycle = self.cycle
        spec_hash, contract_hash = file_sha256(cycle.spec), file_sha256(cycle.contract)
        if coverage_closed(self.record, spec_hash, contract_hash):
            return None
        changed = self.coverage_change(spec_hash, contract_hash)
        if not self.run_jev:
            return OpenStep([], "", changed)
        command = ["node", str(TOOLS / "jev-check.mjs"), "spec", str(cycle.spec), "--contract", str(cycle.contract)]
        proc = run_tool(command, cycle.root)
        output = text_lines(proc.stdout)
        if proc.stdout.startswith(SKIP_PREFIX):
            reason = output[0][len(SKIP_PREFIX):].strip()
            return OpenStep([], self.fill(ACTION_COVERAGE_SKIP, reason=reason), changed)
        counts = [match for match in map(COUNTS_LINE.match, output) if match]
        if proc.returncode != 0 or not counts:
            return OpenStep([f"jev-check.mjs: {jev_failure(proc)}"], self.fill(ACTION_JEV_FAILED), changed)
        missing, added, errors = (int(n) for n in counts[-1].groups()[1:])
        self.record["jev"] = {
            "spec_sha256": spec_hash, "contract_sha256": contract_hash,
            "missing": missing, "added": added, "errors": errors,
        }
        if coverage_closed(self.record, spec_hash, contract_hash):
            if added:
                self.info += [*output, ADDED_NOTE]
            return None
        self.info += output
        return OpenStep([], self.fill(ACTION_COVERAGE_MISSING if missing else ACTION_COVERAGE_ERRORS))

    def logic_review(self) -> OpenStep | None:
        folder = self.cycle.folder
        first, defect = read_verdict(folder / REVIEW_1)
        if first is None:
            return OpenStep(file_defects(folder / REVIEW_1, defect), self.fill(ACTION_REVIEW_1))
        if first == APPROVE:
            return None
        second, defect = read_verdict(folder / REVIEW_2)
        if second is None:
            return OpenStep(file_defects(folder / REVIEW_2, defect), self.fill(ACTION_REVIEW_2))
        if second == APPROVE or "logic-review" in self.approvals():
            return None
        if second == APPROVE_WITH_FIXES and not has_open_findings(folder / REVIEW_2):
            return None
        return OpenStep([], self.fill(ACTION_REVIEW_DECISION))

    def ux_review(self) -> OpenStep | None:
        match = CHANGE_LINE.search(self.cycle.spec.read_text(encoding="utf-8", errors="replace"))
        if match and match.group(1) == "no":
            return None if "no-ux" in self.approvals() else OpenStep([], self.fill(ACTION_UX_NO))
        report = self.cycle.folder / UX_REPORT
        if not report.is_file():
            return OpenStep([], self.fill(ACTION_UX_YES))
        proc = run_tool(["node", str(TOOLS / "ux-report-check.mjs"), str(report)], self.cycle.root)
        if proc.returncode == 0:
            return None
        return OpenStep([f"{UX_REPORT}: {line}" for line in text_lines(proc.stdout)], self.fill(ACTION_UX_YES))


def evaluate(cycle: SpecCycle, record: dict, run_jev: bool) -> Evaluation:
    """Return the first open step; with run_jev True a Jev run updates record["jev"] in place."""
    steps = Steps(cycle, record, run_jev)
    checks = (
        steps.profile, steps.questions, steps.answers, steps.contract_approval,
        steps.spec_format, steps.coverage, steps.logic_review, steps.ux_review,
    )
    for number, check in enumerate(checks, 1):
        found = check()
        if found is not None:
            return Evaluation(number, found.defects, steps.info, found.action, found.changed)
    return Evaluation(ALL_CLOSED, [], steps.info, steps.fill(ACTION_ALL_CLOSED))


def lock_cycle(cycle: SpecCycle) -> int:
    """Take the lock of the spec stage and return its descriptor; raise Refusal when another run holds it."""
    created = not cycle.folder.exists()
    cycle.folder.mkdir(parents=True, exist_ok=True)
    if created:
        script = str(TOOLS / "repo-local-ignore.sh")
        subprocess.run([script, ".superpowers/"], cwd=cycle.root, capture_output=True, check=False)
    fd = os.open(cycle.folder / LOCK_NAME, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        raise Refusal("the spec step check already runs") from None
    return fd


def render(result: Evaluation) -> str:
    if result.step == ALL_CLOSED:
        head = f"spec stage: all {len(STEP_NAMES)} steps are closed"
    else:
        head = f"spec step {result.step} of {len(STEP_NAMES)}: {STEP_NAMES[result.step - 1]}"
    defects = [f"defect: {defect}" for defect in result.defects]
    return "\n".join([head, *defects, *result.info, f"action: {result.action}"]) + "\n"


def spec_next(spec_arg: str, cwd: Path) -> int:
    """Evaluate the steps of a spec cycle, store the first open step and print its action."""
    cycle = locate(spec_arg, cwd)
    lock_fd = lock_cycle(cycle)
    try:
        record, defect = read_record(cycle)
        result = evaluate(cycle, record, run_jev=True)
        if defect:
            result.defects.insert(0, f"{RECORD_NAME}: {defect}")
        record["step"] = result.step
        write_record(cycle, record)
    finally:
        os.close(lock_fd)
    print(render(result), end="")
    return 0


def count(jev: dict, key: str) -> int | None:
    value = jev.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def refuse_approval(cycle: SpecCycle, record: dict, kind: str) -> None:
    """Raise Refusal when the condition of the approval does not hold."""
    if kind == "contract":
        if evaluate(cycle, record, run_jev=False).step <= STEP_NAMES.index("contract approval"):
            raise Refusal("no contract to approve")
    elif kind == "coverage":
        jev = as_dict(record.get("jev"))
        try:
            current = jev.get("spec_sha256") == file_sha256(cycle.spec) and jev.get("contract_sha256") == file_sha256(cycle.contract)
        except OSError:
            current = False
        if not (current and count(jev, "missing") == 0 and (count(jev, "errors") or 0) > 0):
            raise Refusal("the coverage check has no open error")
    elif kind == "no-analyzers":
        if "contract" not in as_dict(record.get("approvals")):
            raise Refusal("the cycle has no approved contract")
    elif kind == "no-ux":
        match = CHANGE_LINE.search(cycle.spec.read_text(encoding="utf-8", errors="replace")) if cycle.spec.is_file() else None
        if not match or match.group(1) != "no":
            raise Refusal("the spec says User-visible change: yes")
    else:
        verdict, _ = read_verdict(cycle.folder / REVIEW_2)
        if verdict is None or verdict == APPROVE:
            raise Refusal("round 2 of the logic review has no open verdict")


def approve(kind: str, spec_arg: str, cwd: Path) -> int:
    """Record one owner approval in the spec record; raise Refusal when its condition does not hold."""
    cycle = locate(spec_arg, cwd)
    lock_fd = lock_cycle(cycle)
    try:
        record, _ = read_record(cycle)
        refuse_approval(cycle, record, kind)
        entry: dict = {"time": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
        if kind == "contract":
            contract, _ = read_listing(cycle.contract, "items")
            items = approved_items(contract)
            entry.update(items_sha256=items_sha256(items), items=items)
        elif kind == "coverage":
            entry.update(spec_sha256=file_sha256(cycle.spec), contract_sha256=file_sha256(cycle.contract))
        approvals = as_dict(record.get("approvals"))
        approvals[kind] = entry
        record["approvals"] = approvals
        write_record(cycle, record)
    finally:
        os.close(lock_fd)
    print(f"recorded: {kind}")
    return 0
