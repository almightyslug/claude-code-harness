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
    "profile", "contract", "spec format", "coverage", "logic review", "UX review", "decisions",
    "contract approval",
)
ALL_CLOSED = len(STEP_NAMES) + 1
SPEC_SUFFIX = "-design.md"
RECORD_NAME = "spec.json"
LOCK_NAME = "spec.lock"
REVIEW_1, REVIEW_2 = "spec-logic-review-1.md", "spec-logic-review-2.md"
UX_REPORT = "spec-ux-review.md"
DESIGN_APPROVED = "design-approved.md"
DECISION_PAGE = "decision-page.md"
DECISION_LIST = "decision-list.md"
OWN_CHOICE_PREFIX = "spec-decisions-own-"
KEY_LENGTH = 12
MAX_COMPARISONS = 2
APPROVE = "Verdict: Approve"
APPROVE_WITH_FIXES = "Verdict: Approve with fixes"
REVISE = "Verdict: Revise"
VERDICTS = (APPROVE, APPROVE_WITH_FIXES, REVISE)
OPEN_SECTION = re.compile(r"^#+\s*(Critical|Important)\b")
CHANGE_LABEL = re.compile(r"^User-visible change:.*$", re.M)
CHANGE_LINE = re.compile(r"^User-visible change: (yes|no)\s*$", re.M)
COUNTS_LINE = re.compile(r"^covered (\d+), missing (\d+), added (\d+), errors (\d+)$")
SKIP_PREFIX = "jev-check skipped:"
JEV_ERROR_PREFIX = "jev-check: "
APPROVAL_KINDS = ("coverage", "spec")
SPEC_APPROVED = "spec-approved.md"
PAGE_APPROVED = "decision-page-approved.md"
COMPARISON_APPROVED = "spec-decisions-approved.md"
SPEC_OF_PLAN = "spec-of-plan.md"
ADDED_NOTE = 'note: act on each added flag as the contract skill says, section "4. Act on each flag"'

ACTION_PROFILE = (
    "Brainstorming: the builder check does not run. After the owner approves the design, "
    "run the project-profile skill."
)
ACTION_CONTRACT = (
    "After the owner approves the design, save the text that the owner approved word for word as "
    "{folder}/" + DESIGN_APPROVED + ". Then run the contract skill, step 1: write {name}-contract.json. "
    "The owner approves the contract together with the spec, after the comparison of the decision page."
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
TAKE_FINDINGS = (
    "Ask the owner nothing: take the proposed fix of each finding, as the contract skill says, "
    'section "6. Take the findings".'
)
ACTION_REVIEW_1 = (
    "Dispatch subagent_type spec-logic-reviewer with model opus; the prompt gives the spec path and the "
    "contract path. Save its report as {folder}/spec-logic-review-1.md. " + TAKE_FINDINGS
)
ACTION_REVIEW_2 = (
    "Fix every Critical and Important finding of round 1 in the spec, then dispatch the reviewer again and "
    "save its report as {folder}/spec-logic-review-2.md. Ask the owner nothing: fix each Minor finding of round 2 "
    "in the spec, and keep each Critical and Important one for part 2 of the decision page, "
    'as the contract skill says, section "7. Show the decision page to the user".'
)
ACTION_UX_YES = (
    "Dispatch subagent_type spec-ux-reviewer with model opus; the prompt gives the spec path, the repo path "
    "and the report path {folder}/spec-ux-review.md. " + TAKE_FINDINGS
)
RUN_AGAIN = "then run this command again."
ACTION_OWN_CHOICE = (
    "Dispatch subagent_type spec-decision-reader with model opus for step 1 of its agent file; the prompt gives only "
    "the path of the spec: {spec} Save its report as {folder}/{own}, " + RUN_AGAIN
)
ACTION_OWN_CHOICE_AGAIN = (
    "The spec changed. Ask the spec-decision-reader (model opus) for step 1 of its agent file; the prompt gives only "
    "these paths: the spec {spec} its earlier own choice {folder}/{earlier} and the spec of that version "
    "{folder}/{earlier_spec} Save its report as {folder}/{own}, update the page and the list for the present version "
    "of the spec, " + RUN_AGAIN
)
ACTION_DECISION_PAGE = (
    "Write {folder}/decision-page.md and {folder}/decision-list.md as ~/.claude/workflow/decision-page.md says. The "
    "page gets each decision of the author and each one of the own choice of the reader, {folder}/{own} "
    "After that, run this command again."
)
ACTION_COMPARE = (
    "Ask the spec-decision-reader for step 2 of its agent file; the prompt gives these paths: {paths} {earlier_note}"
    "A new agent also gets its own choice {folder}/{own} Save its report as {folder}/{report}, " + RUN_AGAIN
)
NO_EARLIER_VERSION = "There is no earlier version to compare with, and part 3 of the page says so. "
ACTION_DECISIONS_REVISE = (
    "Put each named decision, difference and finding of {folder}/{report} on the page and correct each named "
    "sentence, " + RUN_AGAIN
)
PLAN_EXISTS = (
    "A plan for the earlier version exists. After this approval only the tasks that the change affects "
    "are written again. The finished tasks stay."
)
SHOW_PAGE = 'as the contract skill says, section "7. Show the decision page to the user". '
ACTION_SPEC_APPROVAL = (
    "Show {folder}/" + DECISION_PAGE + " to the owner as written, in one message, " + SHOW_PAGE
)
ACTION_SPEC_CHANGED = (
    "The spec changed after the approval of the owner. Start the message with \"Changed since your last approval:\" "
    "and one line for each difference between the spec and {folder}/" + SPEC_APPROVED + ", also a small one. Then "
    "show the parts of {folder}/" + DECISION_PAGE + " that differ from {folder}/" + PAGE_APPROVED + ", " + SHOW_PAGE
)
ACTION_CONTRACT_CHANGED = (
    "Only the contract changed after the approval of the owner. In one sentence, say what changed in it and that the "
    "spec is the same. "
)
ACTION_PLAN_EXISTS = f'In the message, also say: "{PLAN_EXISTS}" '
ACTION_ASK_APPROVAL = (
    "Name the path of the spec: {spec} End the message with: "
    '"Read it and ask what you want. Say when I may open the approval prompt." '
    "After the reply of the owner, run: "
    "python3 ~/.claude/tools/stage.py spec approve spec --spec {spec} "
    "It records the approval of the contract and of the spec. "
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
    contract: Path


@dataclass
class Evaluation:
    """The first open step (ALL_CLOSED when all are closed) and the lines that describe it.

    changed names the file whose change after the coverage check opened the coverage step.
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


def items_sha256(items: list[dict]) -> str:
    """Return the SHA-256 of the items as JSON with sorted keys."""
    return hashlib.sha256(json.dumps(items, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def file_sha256(path: Path) -> str:
    """Return the SHA-256 of the file bytes."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def has_text(path: Path) -> bool:
    """Tell whether the file exists and holds a character that is no white space."""
    try:
        return bool(path.read_text(encoding="utf-8", errors="replace").strip())
    except FileNotFoundError:
        return False


def spec_key(spec: Path) -> str:
    """Return the key of the present version of the spec."""
    return file_sha256(spec)[:KEY_LENGTH]


def comparison_key(cycle: SpecCycle) -> str:
    parts = (cycle.spec, cycle.folder / DECISION_PAGE, cycle.folder / DECISION_LIST)
    digests = "".join(map(file_sha256, parts))
    return hashlib.sha256(digests.encode("ascii")).hexdigest()[:KEY_LENGTH]


def comparison_name(cycle: SpecCycle) -> str:
    """Return the file name of the comparison report for the present spec, page and list."""
    return f"spec-decisions-{comparison_key(cycle)}.md"


def own_choice_name(key: str) -> str:
    return f"{OWN_CHOICE_PREFIX}{key}.md"


def read_spec_name(key: str) -> str:
    return f"spec-read-{key}.md"


def latest_own_choice(folder: Path) -> str | None:
    """Return the spec key of the newest own choice whose version of the spec is kept, or None."""
    keys = (path.stem.removeprefix(OWN_CHOICE_PREFIX) for path in folder.glob(own_choice_name("*")))
    kept = [key for key in keys if has_text(folder / own_choice_name(key)) and (folder / read_spec_name(key)).is_file()]
    return max(kept, key=lambda key: (folder / own_choice_name(key)).stat().st_mtime, default=None)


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
    if contract is None or items_sha256(contract["items"]) != approved_contract:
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


def run_tool(command: list[str], cwd: Path, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            command, cwd=cwd, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace",
        )
    except OSError as error:
        return subprocess.CompletedProcess(command, 127, "", str(error))


def file_defects(path: Path, defect: str | None) -> list[str]:
    return [f"{path.name}: {defect}"] if defect else []


def read_verdict(path: Path, allowed: tuple[str, ...] = VERDICTS) -> tuple[str | None, str | None]:
    """Return the verdict line of a review report, or None and the defect; an absent report has no defect.

    allowed holds the verdicts that the reviewer of this report can give.
    """
    try:
        lines = text_lines(path.read_text(encoding="utf-8", errors="replace"))
    except FileNotFoundError:
        return None, None
    if not lines:
        return None, "the file is empty"
    last = lines[-1].strip()
    return (last, None) if last in allowed else (None, "no verdict line")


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
    new = {str(item.get("id")): item for item in current if isinstance(item, dict)}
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
    """The checks of the steps; each returns None for a closed step.

    run_jev permits a Jev run and the copy of the spec that the decision reader gets.
    """

    def __init__(self, cycle: SpecCycle, record: dict, run_jev: bool):
        self.cycle = cycle
        self.record = record
        self.run_jev = run_jev
        self.info: list[str] = []

    def fill(self, text: str, **extra: str) -> str:
        cycle = self.cycle
        return text.format(name=cycle.name, spec=cycle.spec_arg, folder=f".superpowers/stages/{cycle.name}", **extra)

    def profile(self) -> OpenStep | None:
        if read_listing(self.cycle.contract, "items")[0] is not None:
            return None
        profile = str(self.cycle.root / "project-profile.yaml")
        check = [sys.executable, str(TOOLS / "edge-questions.py"), "validate", profile]
        if run_tool(check, self.cycle.root).returncode == 0:
            return None
        return OpenStep([], self.fill(ACTION_PROFILE))

    def contract(self) -> OpenStep | None:
        contract, defect = read_listing(self.cycle.contract, "items")
        has_design = (self.cycle.folder / DESIGN_APPROVED).is_file()
        # A contract that the owner approved needs no comparison with the first design.
        if contract is not None and (has_design or approval_of(self.record, "contract")):
            return None
        return OpenStep(file_defects(self.cycle.contract, defect), self.fill(ACTION_CONTRACT))

    def spec_format(self) -> OpenStep | None:
        spec = self.cycle.spec
        # A rule that is newer than the approval applies from the next change of the spec.
        if spec.is_file() and file_sha256(spec) == approved_spec(self.record):
            return None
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
        if second == REVISE or (second == APPROVE_WITH_FIXES and has_open_findings(folder / REVIEW_2)):
            self.info.append(self.fill("open: {folder}/" + REVIEW_2))
        return None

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

    def own_choice(self, key: str) -> OpenStep:
        folder = self.cycle.folder
        earlier = latest_own_choice(folder)
        if self.run_jev:
            replace_file(folder / read_spec_name(key), self.cycle.spec.read_bytes())
        if earlier is None:
            return OpenStep([], self.fill(ACTION_OWN_CHOICE, own=own_choice_name(key)))
        names = {"earlier": own_choice_name(earlier), "earlier_spec": read_spec_name(earlier)}
        return OpenStep([], self.fill(ACTION_OWN_CHOICE_AGAIN, own=own_choice_name(key), **names))

    def comparison(self, own: str, report: str) -> str:
        """Return the action that asks for the comparison report."""
        cycle = self.cycle
        earlier = [name for name in (DESIGN_APPROVED, SPEC_APPROVED) if (cycle.folder / name).is_file()][:1]
        reviews = [name for name in (REVIEW_1, REVIEW_2, UX_REPORT) if (cycle.folder / name).is_file()]
        names = [DECISION_PAGE, DECISION_LIST, *earlier, *reviews]
        contract = str(Path(cycle.spec_arg).with_name(cycle.contract.name))
        paths = [cycle.spec_arg, contract, *(self.fill("{folder}/" + name) for name in names)]
        note = "" if earlier else NO_EARLIER_VERSION
        return self.fill(ACTION_COMPARE, paths=", ".join(paths), earlier_note=note, own=own, report=report)

    def count_comparison(self, spec: str, compared: str) -> int:
        """Record a comparison of the present version of the spec and return its position, from 1."""
        stored = as_dict(self.record.get("decisions"))
        keys = stored["compared"] if stored.get("spec") == spec else []
        if compared not in keys:
            keys = [*keys, compared]
        self.record["decisions"] = {"spec": spec, "compared": keys}
        return keys.index(compared) + 1

    def decisions(self) -> OpenStep | None:
        cycle = self.cycle
        if approved_spec(self.record) == file_sha256(cycle.spec):
            return None
        key = spec_key(cycle.spec)
        own = own_choice_name(key)
        if not has_text(cycle.folder / own):
            return self.own_choice(key)
        if not (has_text(cycle.folder / DECISION_PAGE) and has_text(cycle.folder / DECISION_LIST)):
            return OpenStep([], self.fill(ACTION_DECISION_PAGE, own=own))
        report = comparison_name(cycle)
        verdict, defect = read_verdict(cycle.folder / report, (APPROVE, REVISE))
        if verdict is None:
            return OpenStep(file_defects(cycle.folder / report, defect), self.comparison(own, report))
        position = self.count_comparison(key, comparison_key(cycle))
        if verdict == APPROVE:
            return None
        if position < MAX_COMPARISONS:
            return OpenStep([], self.fill(ACTION_DECISIONS_REVISE, report=report))
        self.info.append(self.fill("open: {folder}/{report}", report=report))
        return None

    def spec_approval(self) -> OpenStep | None:
        if unapproved(self.cycle, self.record) is None:
            return None
        contract, _ = read_listing(self.cycle.contract, "items")
        approval = approval_of(self.record, "contract")
        if approval:
            self.info += item_changes(approval.get("items"), contract["items"])
        approved = approved_spec(self.record)
        if approved is None:
            action = ACTION_SPEC_APPROVAL
        elif approved == file_sha256(self.cycle.spec):
            action = ACTION_CONTRACT_CHANGED
        else:
            action = ACTION_SPEC_CHANGED
        if has_earlier_plan(self.cycle.folder, self.cycle.spec):
            action += ACTION_PLAN_EXISTS
        return OpenStep([], self.fill(action + ACTION_ASK_APPROVAL))


def evaluate(cycle: SpecCycle, record: dict, run_jev: bool) -> Evaluation:
    """Return the first open step and store the counted comparisons in record["decisions"].

    With run_jev True, a Jev run updates record["jev"] in place, and the step "decisions" keeps a copy of the spec
    for the reader.
    """
    steps = Steps(cycle, record, run_jev)
    checks = (
        steps.profile, steps.contract, steps.spec_format, steps.coverage,
        steps.logic_review, steps.ux_review, steps.decisions, steps.spec_approval,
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
    if kind == "coverage":
        jev = as_dict(record.get("jev"))
        try:
            current = jev.get("spec_sha256") == file_sha256(cycle.spec) and jev.get("contract_sha256") == file_sha256(cycle.contract)
        except OSError:
            current = False
        if not (current and count(jev, "missing") == 0 and (count(jev, "errors") or 0) > 0):
            raise Refusal("the coverage check has no open error")
    else:
        result = evaluate(cycle, record, run_jev=False)
        if result.step < len(STEP_NAMES):
            raise Refusal(open_step_line(result))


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


def keep_decisions(cycle: SpecCycle) -> None:
    """Keep the approved page, and its comparison report when the verdict is Revise."""
    page = cycle.folder / DECISION_PAGE
    if not has_text(page):
        return
    replace_file(cycle.folder / PAGE_APPROVED, page.read_bytes())
    if not has_text(cycle.folder / DECISION_LIST):
        return
    report = cycle.folder / comparison_name(cycle)
    if read_verdict(report)[0] == REVISE:
        replace_file(cycle.folder / COMPARISON_APPROVED, report.read_bytes())


def approve(kind: str, spec_arg: str, cwd: Path) -> int:
    """Record one owner approval in the spec record; raise Refusal when its condition does not hold."""
    cycle = locate(spec_arg, cwd)
    lock_fd = lock_cycle(cycle)
    try:
        record, _ = read_record(cycle)
        refuse_approval(cycle, record, kind)
        entry: dict = {"time": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
        approvals = as_dict(record.get("approvals"))
        if kind == "coverage":
            entry.update(spec_sha256=file_sha256(cycle.spec), contract_sha256=file_sha256(cycle.contract))
        else:
            contract, _ = read_listing(cycle.contract, "items")
            items = contract["items"]
            approvals["contract"] = {**entry, "items_sha256": items_sha256(items), "items": items}
            entry.update(spec_sha256=keep_approved_spec(cycle, record))
            keep_decisions(cycle)
        approvals[kind] = entry
        record["approvals"] = approvals
        write_record(cycle, record)
    finally:
        os.close(lock_fd)
    print(f"recorded: {kind}")
    return 0
