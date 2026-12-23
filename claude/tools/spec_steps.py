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
    "spec format", "coverage", "logic review", "UX review", "spec approval",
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
CHANGE_LABEL = re.compile(r"^User-visible change:.*$", re.M)
CHANGE_LINE = re.compile(r"^User-visible change: (yes|no)\s*$", re.M)
COUNTS_LINE = re.compile(r"^covered (\d+), missing (\d+), added (\d+), errors (\d+)$")
SKIP_PREFIX = "jev-check skipped:"
JEV_ERROR_PREFIX = "jev-check: "
APPROVAL_KINDS = ("contract", "coverage", "logic-review", "spec")
SPEC_APPROVED = "spec-approved.md"
SPEC_OF_PLAN = "spec-of-plan.md"
ADDED_NOTE = 'note: act on each added flag as the contract skill says, section "4. Act on each flag"'

ACTION_PROFILE = (
    "Brainstorming: the builder check does not run. After the owner approves the design, "
    "run the edge-cases skill, section 1 (profile)."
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
PLAN_EXISTS = (
    "A plan for the earlier version exists. After this approval only the tasks that the change affects "
    "are written again. The finished tasks stay."
)
ACTION_SPEC_CHANGED = (
    "The spec changed after your approval. Show the owner what is different from {folder}/" + SPEC_APPROVED + ". "
)
ACTION_PLAN_EXISTS = f'In the message, also say: "{PLAN_EXISTS}" '
ACTION_SPEC_APPROVAL = (
    "In one message, tell the owner in plain words what the spec changes, list each decision of the spec that "
    "the contract does not hold, and name the path of the spec: {spec} End the message with: "
    '"Read it and ask what you want. Say when I may open the approval prompt." '
    "After the reply of the owner, run: "
    "python3 ~/.claude/tools/stage.py spec approve spec --spec {spec} "
    "The native prompt of that command is the owner's approval; ask no choice form about it. "
    "When the owner declines the prompt, ask in the chat what to change, and run spec next after the change. "
    "With no change, wait at this step."
)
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
    """The first open step (10 when all are closed) and the lines that describe it.

    changed names the file whose change after the coverage check opened step 6.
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


def replace_file(path: Path, data: bytes) -> None:
    """Write a file through a temp file and an atomic replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".spec.", suffix=".tmp")
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


def write_record(cycle: SpecCycle, record: dict) -> None:
    text = json.dumps(record, indent=2, ensure_ascii=False) + "\n"
    replace_file(cycle.folder / RECORD_NAME, text.encode("utf-8"))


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


def approval_of(record: dict, kind: str) -> dict:
    """Return the entry of an approval kind, or {} when the record has none."""
    return as_dict(as_dict(record.get("approvals")).get(kind))


def approved_spec(record: dict) -> str | None:
    """Return the SHA-256 of the spec that the owner approved, or None."""
    value = approval_of(record, "spec").get("spec_sha256")
    return value if isinstance(value, str) else None


def unapproved(cycle: SpecCycle, record: dict) -> Path | None:
    """Return the contract or the spec whose present version has no approval, or None."""
    contract, _ = read_listing(cycle.contract, "items")
    approved_contract = approval_of(record, "contract").get("items_sha256")
    if contract is None or items_sha256(approved_items(contract)) != approved_contract:
        return cycle.contract
    if not cycle.spec.is_file() or file_sha256(cycle.spec) != approved_spec(record):
        return cycle.spec
    return None


def has_earlier_plan(folder: Path, spec: Path) -> bool:
    """Tell whether the cycle folder holds the spec of a plan and its bytes differ from the spec."""
    plan_spec = folder / SPEC_OF_PLAN
    return plan_spec.exists() and plan_spec.read_bytes() != spec.read_bytes()


def user_visible_change(spec: Path) -> str | None:
    """Return "yes" or "no" from the User-visible change line, or None when it is absent, malformed or repeated."""
    lines = CHANGE_LABEL.findall(spec.read_text(encoding="utf-8", errors="replace"))
    match = CHANGE_LINE.match(lines[0]) if len(lines) == 1 else None
    return match.group(1) if match else None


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
    approval = approval_of(record, "coverage")
    return approval.get("spec_sha256") == spec_hash and approval.get("contract_sha256") == contract_hash


def jev_failure(proc: subprocess.CompletedProcess) -> str:
    errors = text_lines(proc.stderr)
    if not errors:
        return f"exit {proc.returncode} without a counts line"
    last = errors[-1].strip()
    return last[len(JEV_ERROR_PREFIX):] if last.startswith(JEV_ERROR_PREFIX) else last


class Steps:
    """The checks of the nine steps; each returns None for a closed step."""

    def __init__(self, cycle: SpecCycle, record: dict, run_jev: bool):
        self.cycle = cycle
        self.record = record
        self.run_jev = run_jev
        self.info: list[str] = []

    def fill(self, text: str, **extra: str) -> str:
        cycle = self.cycle
        return text.format(name=cycle.name, spec=cycle.spec_arg, folder=f".superpowers/stages/{cycle.name}", **extra)

    def profile(self) -> OpenStep | None:
        if self.questions() is None:
            return None
        profile = str(self.cycle.root / "project-profile.yaml")
        check = [sys.executable, str(TOOLS / "edge-questions.py"), "validate", profile]
        if run_tool(check, self.cycle.root).returncode == 0:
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
        approval = approval_of(self.record, "contract")
        if approval.get("items_sha256") == items_sha256(items):
            return None
        if not approval:
            return OpenStep([], self.fill(ACTION_CONTRACT_FIRST))
        self.info += item_changes(approval.get("items"), items)
        return OpenStep([], self.fill(ACTION_CONTRACT_LATER))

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
        if second == APPROVE or "logic-review" in as_dict(self.record.get("approvals")):
            return None
        if second == APPROVE_WITH_FIXES and not has_open_findings(folder / REVIEW_2):
            return None
        return OpenStep([], self.fill(ACTION_REVIEW_DECISION))

    def ux_review(self) -> OpenStep | None:
        if user_visible_change(self.cycle.spec) == "no":
            return None
        report = self.cycle.folder / UX_REPORT
        if not report.is_file():
            return OpenStep([], self.fill(ACTION_UX_YES))
        proc = run_tool(["node", str(TOOLS / "ux-report-check.mjs"), str(report)], self.cycle.root)
        if proc.returncode == 0:
            return None
        return OpenStep([f"{UX_REPORT}: {line}" for line in text_lines(proc.stdout)], self.fill(ACTION_UX_YES))

    def spec_approval(self) -> OpenStep | None:
        approved = approved_spec(self.record)
        if approved == file_sha256(self.cycle.spec):
            return None
        action = ACTION_SPEC_CHANGED if approved else ""
        if has_earlier_plan(self.cycle.folder, self.cycle.spec):
            action += ACTION_PLAN_EXISTS
        return OpenStep([], self.fill(action + ACTION_SPEC_APPROVAL))


def evaluate(cycle: SpecCycle, record: dict, run_jev: bool) -> Evaluation:
    """Return the first open step; with run_jev True a Jev run updates record["jev"] in place."""
    steps = Steps(cycle, record, run_jev)
    checks = (
        steps.profile, steps.questions, steps.answers, steps.contract_approval,
        steps.spec_format, steps.coverage, steps.logic_review, steps.ux_review, steps.spec_approval,
    )
    for number, check in enumerate(checks, 1):
        found = check()
        if found is not None:
            return Evaluation(number, found.defects, steps.info, found.action, found.changed)
    return Evaluation(ALL_CLOSED, [], steps.info, steps.fill(ACTION_ALL_CLOSED))


def lock_cycle(cycle: SpecCycle) -> int:
    """Take the lock of the spec stage and return its descriptor; wait while another run holds it."""
    created = not cycle.folder.exists()
    cycle.folder.mkdir(parents=True, exist_ok=True)
    if created:
        script = str(TOOLS / "repo-local-ignore.sh")
        subprocess.run([script, ".superpowers/"], cwd=cycle.root, capture_output=True, check=False)
    fd = os.open(cycle.folder / LOCK_NAME, os.O_CREAT | os.O_RDWR, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX)
    return fd


def open_step_line(result: Evaluation) -> str:
    """Return the refusal text that names the open step."""
    return f"the spec stage is not done: step {result.step} ({STEP_NAMES[result.step - 1]}) is open; run stage.py spec next"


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
    elif kind == "spec":
        result = evaluate(cycle, record, run_jev=False)
        if result.step < len(STEP_NAMES):
            raise Refusal(open_step_line(result))
    else:
        verdict, _ = read_verdict(cycle.folder / REVIEW_2)
        if verdict is None or verdict == APPROVE:
            raise Refusal("round 2 of the logic review has no open verdict")


def keep_approved_spec(cycle: SpecCycle, record: dict) -> str:
    """Copy the spec into the cycle folder and return the SHA-256 of the copied bytes.

    A finished plan with no recorded version belongs to the first approved spec, so that approval also writes
    the spec of the plan.
    """
    data = cycle.spec.read_bytes()
    plan, _ = read_object(cycle.folder / "plan.json")
    plan_spec = cycle.folder / SPEC_OF_PLAN
    unversioned = plan is not None and plan.get("status") == "done" and "spec_sha256" not in plan
    if unversioned and approved_spec(record) is None and not plan_spec.exists():
        replace_file(plan_spec, data)
    replace_file(cycle.folder / SPEC_APPROVED, data)
    return hashlib.sha256(data).hexdigest()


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
        elif kind == "spec":
            entry.update(spec_sha256=keep_approved_spec(cycle, record))
        approvals = as_dict(record.get("approvals"))
        approvals[kind] = entry
        record["approvals"] = approvals
        write_record(cycle, record)
    finally:
        os.close(lock_fd)
    print(f"recorded: {kind}")
    return 0
