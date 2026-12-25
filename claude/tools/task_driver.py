"""The driver command of the execution stage: the driver state, `task next`, `task answer`, `task checks`, `task reset`
and the claim function."""
from __future__ import annotations

import copy
import fcntl
import hashlib
import os
import re
import shlex
import subprocess
import sys
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

TOOLS = Path(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(TOOLS.parent / "hooks"))
import _models  # noqa: E402
import _reports  # noqa: E402
from _assessment import is_dangerous_path  # noqa: E402
from _findings_log import (  # noqa: E402
    entry_assessment, kept_closed_reason, log_entry, log_path, put_entry, read_log, refused_places, shown_path,
    stopped_assessments,
)
from _languages import LANGUAGES, language_of  # noqa: E402
from _paths import STAGE_SESSION_VAR, main_repo_root, owner_path, project_root, request_rel  # noqa: E402
from _plan_files import SPEC_LINE, task_files  # noqa: E402
from _proposals import (  # noqa: E402
    Round, answers_file, blocks, fix_file, has_answers, next_try, refused_line, round_of, step_line, unaccepted,
)
from _settled import (  # noqa: E402
    action_lines, continue_message, dispatch_items, numbered_items, opened_record, refused_file_lines, sync_records,
)
from _stage_questions import (  # noqa: E402
    Stopped, file_matter, file_permission, owner_accepted_stop, owner_kept_closed, stop_matter,
)
from _state import append_lines, load_json, replace_json, state_lock  # noqa: E402
from report import CHECK_STEP, DESCRIBE_STEP, fix_block, stopped_classes, workspace_script  # noqa: E402
from spec_steps import Refusal, Usage, run_tool  # noqa: E402
from threat_model import NO_MODEL  # noqa: E402

PHASES = ("implement", "review", "propose", "proposal-review", "fix", "re-review", "decision", "blocked", "ruling",
          "checks", "complete")
DRIVER_FILE = "driver.json"
END_SESSION_NOTE = ("note: End your turn now and write no output file. "
                    "stage.py starts a new session for the next plan task.")
ACCEPT_LOCK = "accept.lock"
CMD = "python3 ~/.claude/tools/stage.py task"
NO_COMMIT_NOTE = (
    " This fix round made no commit, so the package holds the whole task. A finding is addressed only when a settled "
    "question rejects it: for an item decided by the stage, the code must prove its reason; for an item decided by the "
    "owner, the code must stay inside the owner_answer. Every other finding is not_addressed."
)
RISKY_NOTE = (
    ' Before the review, read in ~/.claude/skills/security-audit/ the sections "Core discipline" and '
    '"Validation rules" of the file that matches the diff: AI-AND-LLM.md for hooks, agent files, sub-agent prompts, '
    'tools that read model output and MCP; SUPPLY-CHAIN-AND-RELEASE.md for install.sh, CI, dependencies, '
    'plugins and skills from outside; DATA-ISOLATION-AND-LIFECYCLE.md for data of several tenants or owners, '
    'object links, exports and deletion; MEMORY-SAFETY-AND-BINARY.md for unsafe code and calls into C; '
    'WEB-PROTOCOL-AND-AUTH.md for HTTP handlers, sessions and sign-in; RESOURCE-EXHAUSTION-AND-AVAILABILITY.md '
    'for limits, queues and timeouts; CLIENT-SIDE.md for code that runs in a browser; for any other risky diff, the one block of ATTACK-CLASSES.md whose title '
    'matches the changed code. A diff that matches two rows gets both.'
)
MODEL_LINE = re.compile(r"^\**Model:\**\s*(.*)$")
REVIEW_LINE = re.compile(r"^\**Review:\**\s*(.*)$")
FAILING_TEST = re.compile(r"Write the failing tests?", re.IGNORECASE)
CHECKS_LINE = re.compile(r"^\**Checks:\**\s*`?(.*?)`?\s*$")
FULL_CHECKS_LINE = re.compile(r"^\**Full checks:\**\s*`?(.*?)`?\s*$")
RESOURCE_BUSY = 75
PUSH_NAME = "task-done.sh"
TITLE_LINE = re.compile(r"^\**Pull request title:\**\s*`?(.*?)`?\s*$")
FIRST_WORD = re.compile(r"^\s*([A-Za-z0-9-]+)")
TASK_HEADING = re.compile(r"^### Task (\d+)\b")
ANY_TASK_HEADING = re.compile(r"^#+[ \t]+Task[ \t]+[0-9]+")
LEDGER_TASK = re.compile(r"^Task (\d+)")
SECTION_HEADING = re.compile(r"^(#{1,2})\s+(.*?)\s*$")
SENTENCE_END = re.compile(r"\.(?=\s|$)")
TIME_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"
RULING_LINE = re.compile(r"^Class (\S+)\. ")
NO_STATE = "the plan has no driver state; run stage.py task next"
RETURN_AGENTS = {"implement": "implementer", "review": "task-reviewer", "propose": "implementer",
                 "proposal-review": "proposal-reviewer", "fix": "implementer", "re-review": "re-reviewer"}
DESCRIBE_FIXES = (
    'Describe the fix of each open block of {} as "Describe the fix first" of your agent file says. '
    "Change no file and make no commit."
)
REFUSED_FIXES = " The reviewer refused {} of the described fixes. The reasons are in {}. Describe these fixes again."
NOT_STARTED = (
    "The fix of {} defects has not started, because no described fix is recorded as accepted. Nothing is lost: when "
    "you go on, the agents describe these fixes again."
)


@dataclass
class Context:
    """The files of one plan of a running execution stage; ledger holds the lines that the next save appends."""

    root: Path
    folder: Path
    plan: Path
    plan_arg: str
    workspace: Path
    session_id: str
    cwd: Path
    ledger: list[str] = field(default_factory=list)


def run_script(name: str, command: list[str], cwd: Path) -> str:
    """Run a helper and return its stdout; raise Refusal naming the last stderr line when it fails."""
    proc = run_tool(command, cwd)
    if proc.returncode != 0:
        raise Refusal(f"{name} failed: {last_line(proc.stderr) or f'exit {proc.returncode}'}")
    return proc.stdout


def last_line(text: str) -> str:
    found = [line.strip() for line in text.splitlines() if line.strip()]
    return found[-1] if found else ""


def open_context(plan_arg: str, cwd: Path) -> Context:
    """Return the context of a --plan value; raise Usage or Refusal when the plan or the stage does not fit."""
    if not plan_arg:
        raise Usage("--plan is empty")
    root = main_repo_root(str(cwd))
    if root is None:
        raise Usage("not inside a git repository")
    plan = Path(os.path.realpath(cwd / plan_arg))
    if not plan.is_file():
        raise Usage(f"{plan_arg} does not exist")
    folder = Path(root) / ".superpowers" / "stages" / plan.stem
    execution, _ = load_json(folder / "execution.json")
    if not isinstance(execution, dict) or execution.get("status") != "running":
        raise Refusal("the execution stage is not running")
    script = workspace_script()
    if script is None:
        raise Refusal("the sdd-workspace script is not installed")
    workspace = last_line(run_script("sdd-workspace", ["bash", script, str(plan)], cwd))
    if not workspace:
        raise Refusal("sdd-workspace printed no workspace")
    return Context(Path(root), folder, plan, plan_arg, Path(workspace), str(execution.get("session_id") or ""), cwd)


def read_plan(ctx: Context) -> tuple[str, str]:
    """Return the text and the SHA-256 of the plan file; raise Refusal for an empty or too large file."""
    data = ctx.plan.read_bytes()
    if not data:
        raise Refusal(f"{ctx.plan.name}: the file is empty")
    if len(data) > _models.MAX_BYTES:
        raise Refusal(f"{ctx.plan.name}: the file is larger than 1 MB")
    return data.decode("utf-8", errors="replace"), hashlib.sha256(data).hexdigest()


def load_models() -> dict:
    try:
        return _models.load_models()
    except _models.ModelsError as error:
        raise Refusal(str(error)) from None


def load_driver(path: Path) -> dict | None:
    data, defect = load_json(path)
    if defect == "missing":
        return None
    if defect or not isinstance(data, dict):
        raise Refusal(f"{path}: {defect or 'not a JSON object'}")
    return data


def read_driver(folder: Path) -> dict | None:
    """Return the driver state of a cycle folder, or None when it has none."""
    with state_lock(folder):
        return load_driver(folder / DRIVER_FILE)


def open_state(ctx: Context) -> dict | None:
    """Return the driver state, after a write of what the records of its current task lack in the log and the focus."""
    state = read_driver(ctx.folder)
    if state is not None:
        sync_task(ctx, state)
    return state


def sync_task(ctx: Context, state: dict) -> None:
    """Write the records of the current task that the findings log or the focus lacks."""
    task = state["tasks"].get(str(state["task"]), {})
    if not task.get("settled"):
        return
    try:
        sync_records(findings_log(ctx), Path(task["files"]["focus"]), state["task"], task["settled"])
    except ValueError as error:
        raise Refusal(str(error)) from None


def write_driver(folder: Path, state: dict) -> None:
    """Write the driver state of a cycle folder."""
    with state_lock(folder):
        replace_json(folder / DRIVER_FILE, state)


@contextmanager
def accept_lock(folder: Path) -> Iterator[None]:
    """Hold the accept lock of a cycle folder; raise Refusal when another command holds it."""
    fd = os.open(folder / ACCEPT_LOCK, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Refusal("the report is already being accepted") from None
        yield
    finally:
        os.close(fd)


def finish(ctx: Context, before: dict | None, state: dict) -> None:
    """Append the ledger lines of ctx and write the state, in one hold of the lock.

    Raises Refusal when another command changed the driver state after it was read as before.
    """
    path = ctx.folder / DRIVER_FILE
    with state_lock(ctx.folder):
        if load_driver(path) != before:
            raise Refusal("the driver state changed while this command ran; run stage.py task next again")
        append_ledger(ctx)
        if state != before:
            replace_json(path, state)


def append_ledger(ctx: Context) -> None:
    append_lines(ctx.workspace / "progress.md", ctx.ledger)
    ctx.ledger.clear()


def ledger_highest(ctx: Context) -> int | None:
    path = ctx.workspace / "progress.md"
    if not path.is_file():
        return None
    numbers = [int(m.group(1)) for line in path.read_text(encoding="utf-8").splitlines() if (m := LEDGER_TASK.match(line))]
    return max(numbers) if numbers else None


def plan_lines(plan_text: str) -> list[str]:
    found = plan_text.split("\n")
    return found[:-1] if plan_text.endswith("\n") else found


def task_block(plan_text: str, number: int) -> str:
    """Return the lines of task <number> as the task-brief script extracts them, each ended by a newline."""
    own = re.compile(r"^#+[ \t]+Task[ \t]+" + str(number) + r"([^0-9]|$)")
    block, in_fence, in_task = [], False, False
    for line in plan_lines(plan_text):
        if line.startswith("```"):
            in_fence = not in_fence
        if not in_fence and ANY_TASK_HEADING.match(line):
            in_task = bool(own.match(line))
        if in_task:
            block.append(line)
    return "\n".join(block) + "\n" if block else ""


def without_blank_end(lines: list[str]) -> list[str]:
    end = len(lines)
    while end and not lines[end - 1].strip():
        end -= 1
    return lines[:end]


def task_text(block: str) -> str:
    """Return a task block without the blank lines and the --- line at its end, which separate two tasks."""
    lines = without_blank_end(block.split("\n"))
    if lines and lines[-1].rstrip() == "---":
        lines = without_blank_end(lines[:-1])
    return "\n".join(lines)


def task_numbers(plan_text: str) -> list[int]:
    numbers, in_fence = [], False
    for line in plan_lines(plan_text):
        if line.startswith("```"):
            in_fence = not in_fence
        match = None if in_fence else TASK_HEADING.match(line)
        if match:
            numbers.append(int(match.group(1)))
    return numbers


def block_value(block: str, pattern: re.Pattern) -> str | None:
    for line in block.splitlines():
        match = pattern.match(line)
        if match:
            return match.group(1).strip()
    return None


def model_word(ctx: Context, models: dict, block: str, number: int) -> str:
    """Return the first word of the Model: line of a task; raise Refusal when it is not an allowed word."""
    match = FIRST_WORD.match(block_value(block, MODEL_LINE) or "")
    word = match.group(1) if match else ""
    allowed = sorted(_models.allowed_models(models, "implementer") or []) + ["orchestrator"]
    if word not in allowed:
        raise Refusal(
            f'{ctx.plan.name}: task {number}: the Model: line starts with "{word}"; allowed: {", ".join(allowed)}'
        )
    return word


def spec_symptom(ctx: Context, plan_text: str) -> str:
    """Return the Intent text of the spec from the sentence "Today" to the end of the sentence "After this change"."""
    match = SPEC_LINE.search(plan_text)
    if not match:
        raise Refusal(f"{ctx.plan.name} has no **Spec:** line with a backticked path")
    spec = ctx.root / match.group(1)
    if not spec.is_file():
        raise Refusal(f"the spec {match.group(1)} of the plan does not exist")
    body, in_intent = [], False
    for line in spec.read_text(encoding="utf-8").splitlines():
        heading = SECTION_HEADING.match(line)
        if heading:
            in_intent = len(heading.group(1)) == 2 and "Intent" in heading.group(2)
        elif in_intent and line.strip():
            body.append(line.strip())
    text = " ".join(body)
    start = re.search(r"(?:^|(?<=\s))Today\b", text)
    after = re.search(r"(?:^|(?<=\s))After this change\b", text[start.end():]) if start else None
    end = SENTENCE_END.search(text, start.end() + after.start()) if after else None
    if end is None:
        raise Refusal(f'{spec.name}: the Intent section has no sentences from "Today" to "After this change"')
    return text[start.start():end.end()]


def git_head(ctx: Context) -> str:
    return run_script("git", ["git", "rev-parse", "HEAD"], ctx.cwd).strip()


def now_text() -> str:
    return datetime.now(timezone.utc).strftime(TIME_FORMAT)


def mark(number: int, agent: str, model: str | None, kind: str, agent_id: str | None) -> dict:
    return {"task": number, "agent": agent, "model": model, "kind": kind, "agent_id": agent_id, "time": now_text()}


def issue(state: dict, head: list[str], kind: str, agent: str, model: str | None, text: str,
          agent_id: str | None = None) -> list[str]:
    """Record a dispatch or resume action as issued and return its lines; a resume also sets the running mark.

    A dispatch of the agent of a pending fallback uses the fallback model. The prompt of a dispatch ends with the
    settled items of the task that the agent needs.
    """
    task = state["tasks"].get(str(state["task"]), {})
    pending = task.get("fallback_to")
    if kind == "dispatch":
        text += dispatch_items(agent, task.get("settled", []))
        if pending and pending["agent"] == agent:
            model = pending["model"]
    found = head + [f"action: {kind}", f"agent: {agent}"]
    if kind == "resume":
        found += [f"agent_id: {agent_id}", f"message: {text}"]
        state["running"] = mark(state["task"], agent, None, kind, agent_id)
    else:
        found += [f"model: {model}", f"prompt: {text}"]
    prompt = text if kind == "dispatch" else None
    state["issued"] = {"kind": kind, "agent": agent, "model": model, "agent_id": agent_id, "prompt": prompt,
                       "lines": found}
    return found


def workspace_file(ctx: Context, number: int, name: str) -> Path:
    return ctx.workspace / f"task-{number}-{name}"


def read_optional(path: Path) -> str:
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def write_brief(ctx: Context, number: int) -> str:
    folder = Path(workspace_script()).parent
    out = workspace_file(ctx, number, "brief.md")
    run_script("task-brief", ["bash", str(folder / "task-brief"), str(ctx.plan), str(number), str(out)], ctx.cwd)
    return str(out)


def start_task(ctx: Context, state: dict, plan_text: str, number: int, models: dict) -> dict:
    """Record the base of a new task, write its focus and its brief, and return its state."""
    model_word(ctx, models, task_block(plan_text, number), number)
    symptom = spec_symptom(ctx, plan_text)
    base = git_head(ctx)
    focus = run_script(
        "plan-check.mjs",
        ["node", str(TOOLS / "plan-check.mjs"), "focus", str(ctx.plan), str(number), "--symptom", symptom],
        ctx.cwd,
    )
    task = {
        "base": base, "phase": "implement", "return_phase": None, "round": 0, "implementer": None,
        "reviewers": [], "fix_base": None, "returned": 0, "cause": None, "decisions": [], "reset": False,
        "ruling_start": None,
        "files": {"focus": last_line(focus), "brief": write_brief(ctx, number)},
    }
    state["tasks"][str(number)] = task
    ctx.ledger.append(f"Task {number}: start")
    return task


def write_threat_model(ctx: Context) -> Path:
    """Write the threat model of the checkout into the workspace; when the script fails, the file tells why."""
    out = ctx.workspace / "threat-model.md"
    proc = run_tool([sys.executable, str(TOOLS / "threat_model.py"), "--out", str(out)], ctx.cwd)
    if proc.returncode != 0:
        out.write_text(f"{NO_MODEL}threat_model.py failed: {last_line(proc.stderr)}\n", encoding="utf-8")
    return out


def review_package(ctx: Context, task: dict, number: int, base: str, extra: list[tuple[str, Path]]) -> Path | None:
    """Write the review package of the round with the extra sections; return None for an empty commit range.

    The package ends with the path of the threat model. A commit after package_head makes the package stale.
    """
    rnd = task["round"]
    task["package_head"] = git_head(ctx)
    model = write_threat_model(ctx)
    out = workspace_file(ctx, number, f"package-{rnd}.diff")
    script = Path(workspace_script()).parent / "review-package"
    proc = run_tool(["bash", str(script), str(ctx.plan), base, "HEAD", str(out)], ctx.cwd)
    if proc.returncode == 3:
        return None
    if proc.returncode != 0:
        raise Refusal(f"review-package failed: {last_line(proc.stderr) or f'exit {proc.returncode}'}")
    with open(out, "a", encoding="utf-8") as handle:
        for title, path in extra:
            handle.write(f"\n## {title}\n\n{read_optional(path)}\n")
        handle.write(f"\n## Threat model\n\n{model}\n")
    task["files"]["package"] = str(out)
    return out


def agent_model(task: dict, agent_id: str | None) -> str | None:
    """Return the model alias that the agent of agent_id ran on, else None."""
    return task.get("models", {}).get(agent_id)


def block_or_fall_back(ctx: Context, state: dict, task: dict, cause: str, return_phase: str, agent: str,
                       model: str | None) -> None:
    """Block the task, or set it up for one new dispatch of the agent on its fallback model.

    A task gets one fallback dispatch. A model that is not known or that is the fallback model blocks the task.
    The fallback model holds for each dispatch of the agent until the driver accepts a report of the agent.
    """
    alias = _models.fallback_model(load_models(), agent)
    if task.get("fallback") or alias is None or model in (None, alias):
        task.update(phase="blocked", cause=cause, return_phase=return_phase)
        return
    task.update(phase=return_phase, returned=0, reset=True, fallback=True,
                fallback_to={"agent": agent, "model": alias})
    ctx.ledger.append(f"Task {state['task']}: {agent} again on {alias} after: {cause}")


def empty_range(ctx: Context, state: dict, task: dict, plan_text: str, models: dict, base: str,
                return_phase: str) -> list[str]:
    cause = f"empty commit range: {base}..HEAD"
    block_or_fall_back(ctx, state, task, cause, return_phase, "implementer", agent_model(task, task["implementer"]))
    return phase_action(ctx, state, task, plan_text, models)


def has_new_ruling(task: dict) -> bool:
    """Tell whether a question was settled that no reviewer has checked."""
    return any(record["kind"] == "question" and not record["reviewed"] for record in task.get("settled", []))


def practices_sentence(block: str, root: Path) -> str:
    """Return the sentence that names the practice files of the languages of the task files."""
    found = {language_of(root / path) for kind, path in task_files(block) if kind != "Delete"}
    names = ["common"] + [language for language in LANGUAGES if language in found]
    paths = ", ".join(f"~/.claude/practices/{name}.md" for name in names)
    return f" Practices: read {paths} before you start."


def proposal_round(ctx: Context, task: dict, number: int) -> Round:
    return round_of(ctx.workspace, str(number), task["round"])


def proposal_command(ctx: Context, task: dict, number: int, *step: str) -> list[str]:
    """Return the arguments of report.py for a step of the proposals of the fix round."""
    return ["proposal", *step, "--plan", str(ctx.plan), "--round", str(task["round"]), "--task", str(number)]


def output_values(output: str) -> dict[str, str]:
    """Return the values of the `<key>: <value>` lines of report.py proposal."""
    return {key: value for key, _, value in (line.partition(": ") for line in output.splitlines())}


def run_proposal(ctx: Context, task: dict, number: int, *step: str) -> dict[str, str]:
    command = proposal_command(ctx, task, number, *step)
    return output_values(run_script("report.py", [sys.executable, str(TOOLS / "report.py"), *command], ctx.cwd))


def answer_counts(found: dict[str, str]) -> tuple[int, int, int]:
    """Return the numbers open, accepted and refused of report.py proposal."""
    return int(found["open"]), int(found["accepted"]), int(found["refused"])


def after_answers(ctx: Context, task: dict, number: int, open_: int, accepted: int, refused: int) -> None:
    """Set the phase that follows the answers to the described fixes."""
    if open_:
        task["phase"] = "propose"
        return
    if refused:
        ctx.ledger.append(refused_line(f"Task {number}", refused))
    task["phase"] = "fix" if accepted else "checks"


def start_proposals(ctx: Context, task: dict, number: int) -> str | None:
    """Return the prompt that asks for the description of each open block.

    With no open block it sets the next phase and returns None.
    """
    found = run_proposal(ctx, task, number, "start")
    if found["open"] == "0":
        after_answers(ctx, task, number, *answer_counts(found))
        return None
    rnd, current = proposal_round(ctx, task, number), int(found["try"])
    ctx.ledger.append(step_line(f"Task {number}", rnd.number, DESCRIBE_STEP, current))
    text = DESCRIBE_FIXES.format(fix_file(rnd))
    return text if current == 1 else text + REFUSED_FIXES.format(found["open"], answers_file(rnd, current - 1))


def propose_action(ctx: Context, state: dict, task: dict, plan_text: str, models: dict, reset: bool) -> list[str]:
    """Return the action that asks the implementer to describe its fixes, or the action of the phase after it."""
    number, rnd = state["task"], task["round"]
    text = start_proposals(ctx, task, number)
    if text is None:
        task["reset"] = reset
        return phase_action(ctx, state, task, plan_text, models)
    head = [f"task {number} of {len(task_numbers(plan_text))}: propose"]
    if not reset and (rnd == 1 or next_try(proposal_round(ctx, task, number)) > 1):
        return issue(state, head, "resume", "implementer", None, text, task["implementer"])
    model = (model_word(ctx, models, task_block(plan_text, number), number) if rnd == 1
             else _models.role_model(models, "implementer-integration"))
    prompt = (f"{text} The task is in {task['files']['brief']}. The base is {task['base']}; "
              f"the first report is {workspace_file(ctx, number, 'report.json')}.")
    return issue(state, head, "dispatch", "implementer", model, prompt)


def proposal_review_action(ctx: Context, state: dict, task: dict, plan_text: str, models: dict) -> list[str]:
    """Return the dispatch of the proposal reviewer, or the action that follows its saved answers."""
    number, rnd = state["task"], proposal_round(ctx, task, state["task"])
    if has_answers(rnd):
        after_answers(ctx, task, number, *answer_counts(run_proposal(ctx, task, number, "answer", "--saved")))
        return phase_action(ctx, state, task, plan_text, models)
    ctx.ledger.append(step_line(f"Task {number}", rnd.number, CHECK_STEP, next_try(rnd)))
    head = [f"task {number} of {len(task_numbers(plan_text))}: proposal-review"]
    prompt = f"Check the described fixes of task {number} in the package {task['files']['proposals']}."
    return issue(state, head, "dispatch", "proposal-reviewer", _models.role_model(models, "proposal-reviewer"), prompt)


def block_unaccepted(ctx: Context, task: dict, number: int) -> bool:
    """Block the task when a block of its fix round has no accepted proposal; tell whether it did."""
    missing = unaccepted(fix_file(proposal_round(ctx, task, number)))
    if missing:
        task.update(phase="blocked", return_phase="propose", cause=NOT_STARTED.format(len(missing)))
    return bool(missing)


def with_owner_sentence(ctx: Context, number: int) -> str:
    """Return the sentence that names the refused findings of the task, or an empty text when it has none."""
    places = refused_places(read_log(str(findings_log(ctx)))[0], f"Task {number}")
    named = "; ".join(f'"{title}" at {where}' for title, where in places)
    return f" With the owner, do not report again: {named}." if named else ""


def phase_action(ctx: Context, state: dict, task: dict, plan_text: str, models: dict) -> list[str]:
    """Return the action of the phase of the current task and do its mechanical steps."""
    number, phase, rnd = state["task"], task["phase"], task["round"]
    if phase not in PHASES:
        raise Refusal(f"unknown phase {phase!r} in driver.json")
    head = [f"task {number} of {len(task_numbers(plan_text))}: {phase}"]
    plan = ctx.plan_arg
    block = task_block(plan_text, number)
    brief = task["files"]["brief"]
    top = Path(run_script("git", ["git", "rev-parse", "--show-toplevel"], ctx.cwd).strip())
    practices = practices_sentence(block, top)
    reset, task["reset"] = task["reset"], False
    fix_file = workspace_file(ctx, number, f"fix-round-{rnd}.md")
    tail = f" Start with git status and the commits in {task['base']}..HEAD." if reset else ""
    if reset and phase == "fix":
        tail += f" The open fix-round file is {fix_file}."
    check = workspace_file(ctx, number, f"check-{rnd}.txt")
    if phase == "implement":
        word = model_word(ctx, models, block, number)
        if word == "orchestrator":
            return head + ["action: self", f"brief: {brief}", f"command: {CMD} checks --plan {plan}"]
        return issue(state, head, "dispatch", "implementer", word, f"Implement the task in {brief}.{practices}{tail}")
    if phase == "review":
        package = review_package(ctx, task, number, task["base"], [("report.py check", check)])
        if package is None:
            return empty_range(ctx, state, task, plan_text, models, task["base"], "implement")
        risky = block_value(block, REVIEW_LINE) == "risky"
        model = _models.role_model(models, "task-reviewer-risky" if risky else "task-reviewer-default")
        prompt = f"Review task {number} with the brief {brief} and the review package {package}."
        return issue(state, head, "dispatch", "task-reviewer", model, prompt + practices + (RISKY_NOTE if risky else ""))
    if phase == "propose":
        return propose_action(ctx, state, task, plan_text, models, reset)
    if phase == "proposal-review":
        return proposal_review_action(ctx, state, task, plan_text, models)
    if phase == "fix":
        if block_unaccepted(ctx, task, number):
            return phase_action(ctx, state, task, plan_text, models)
        if task["fix_base"] is None:
            task["fix_base"] = git_head(ctx)
            ctx.ledger.append(f"Task {number}: fix round {rnd}/2")
        if rnd == 1 and not reset:
            return issue(state, head, "resume", "implementer", None, f"{fix_file}{practices}", task["implementer"])
        if rnd == 1:
            word = model_word(ctx, models, block, number)
            return issue(state, head, "dispatch", "implementer", word, f"Implement the task in {brief}.{practices}{tail}")
        prompt = (
            f"Fix the findings of {fix_file} for the task in {brief}. The base is {task['base']}; "
            f"the first report is {workspace_file(ctx, number, 'report.json')}.{practices}{tail}"
        )
        return issue(state, head, "dispatch", "implementer", _models.role_model(models, "implementer-integration"), prompt)
    if phase == "re-review":
        fix_report = workspace_file(ctx, number, f"fix-{rnd}-report.json")
        extra = [("report.py check", check), ("Fix report", fix_report)]
        package = review_package(ctx, task, number, task["fix_base"], extra)
        after_checks = task.pop("fix_after_checks", False)
        if package is None and after_checks:
            ctx.ledger.append(f"Task {number}: fix round {rnd} made no commit; the checks run again")
            task["phase"] = "checks"
            return phase_action(ctx, state, task, plan_text, models)
        ruled = package is None and has_new_ruling(task)
        if ruled:
            package = review_package(ctx, task, number, task["base"], extra)
        if package is None:
            return empty_range(ctx, state, task, plan_text, models, task["fix_base"], "fix")
        prompt = (
            f"Re-review fix round {rnd} of task {number} with the fix-round file {fix_file} "
            f"and the review package {package}.{NO_COMMIT_NOTE if ruled else ''}{with_owner_sentence(ctx, number)}"
        )
        return issue(state, head, "dispatch", "re-reviewer", _models.role_model(models, "re-reviewer"), prompt)
    if phase == "decision":
        outcomes = workspace_file(ctx, number, f"outcomes-{len(task.get('settled', [])) + 1}.json")
        return head + action_lines(decision_items(ctx, task), plan, outcomes)
    if phase == "blocked":
        root = project_root(str(ctx.cwd))
        stopped = task_stop(task, number, root, ctx.workspace, findings_log(ctx))
        accept = accept_command(plan, number)
        offer = [line for record in task.get("settled", []) if is_offered(task, record, root)
                 for line in refused_file_lines(stopped, record["status"], plan, accept)]
        return head + [
            "action: ask", f"cause: {task['cause']}", f"command: {CMD} answer --plan {plan} --resume",
            f"command: {CMD} answer --plan {plan} --dispatch <alias>", *(offer or [accept]),
        ]
    if phase == "ruling":
        return head + [
            "action: rule", f"file: {workspace_file(ctx, number, f'fix-round-{rnd + 1}.md')}",
            f'note: Rule each class as "Class stop" in ~/.claude/workflow/execution.md says, '
            f"then run {CMD} next --plan {plan}.",
        ]
    if phase == "checks":
        return head + ["action: run", f"command: {CMD} checks --plan {plan}"]
    if phase == "complete":
        ctx.ledger.append(f"Task {number}: complete")
        later = [n for n in task_numbers(plan_text) if n > number]
        ends_session = bool(later) and bool(os.environ.get(STAGE_SESSION_VAR))
        focus = task["files"].get("focus")
        if (ends_session or not later) and focus and os.path.exists(focus):
            os.remove(focus)
        if not later:
            return head + ["action: done"]
        state["task"] = later[0]
        if ends_session:
            state["session_end"] = True
        return next_action(ctx, state)


def decision_items(ctx: Context, task: dict) -> list[dict]:
    """Return the numbered items of the saved report of the task; raise Refusal when the report cannot be used."""
    path = Path(task["files"]["report"])
    report, defect = load_json(path)
    if not isinstance(report, dict):
        raise Refusal(f"{path}: {defect or 'not a JSON object'}")
    try:
        return numbered_items(report, project_root(str(ctx.cwd)))
    except ValueError as error:
        raise Refusal(f"{path}: {error}") from None


def offered_file(task: dict, root: str) -> str | None:
    """Return the refused file that the task offers to open after a stop of the implementer, else None.

    It is the file that the implementer requested again, else the first protected one; root is a resolved repository
    root.
    """
    if task["phase"] != "blocked" or RETURN_AGENTS.get(task["return_phase"]) != "implementer":
        return None
    refused = [record["path"] for record in task.get("settled", []) if record["outcome"] == "refuse"]
    repeated = task.get("offered_file")
    return repeated if repeated in refused else next((path for path in refused if owner_path(root, path)), None)


def is_offered(task: dict, record: dict, root: str) -> bool:
    """Tell whether the record is the refused file that the task offers to open."""
    return record["kind"] == "file" and record["path"] == offered_file(task, root)


def has_dangerous_block(fix_round: Round, log: Path) -> bool:
    """Tell whether the fix-round file has a finding, or a ruled class with a finding, of the level critical or high."""
    for block in blocks(read_optional(fix_file(fix_round))):
        found = [entry_assessment(block.text)]
        if block.is_class:
            source = fix_round.prefix.replace("task-", "Task ")
            found += [assessment for _, assessment in
                      stopped_assessments(read_log(str(log))[0], block.label, source)]
        if any(map(is_dangerous_path, found)):
            return True
    return False


def task_stop(task: dict, number: int, root: str, workspace: Path, log: Path) -> Stopped | None:
    """Return the stop of the task, or None when the task is in work."""
    if task["phase"] != "blocked" and "checks_failed" not in task:
        return None
    path = offered_file(task, root)
    protected = path is not None and owner_path(root, path)
    return Stopped(number, file_matter(path) if protected else stop_matter(number), path,
                   has_dangerous_block(round_of(workspace, str(number), task["round"]), log))


def stopped_task(folder: Path, root: Path) -> Stopped | None:
    """Return the stop of the current task of a cycle folder, or None when no task is stopped."""
    state = read_driver(folder)
    task = state["tasks"].get(str(state["task"])) if state else None
    if task is None:
        return None
    workspace = Path(task["files"]["brief"]).parent
    return task_stop(task, state["task"], os.path.realpath(root), workspace, log_path(root, f"{folder.name}.md"))


def accept_command(plan: str, number: int) -> str:
    return f"command: {CMD} answer --plan {plan} --accept {number}"


def wait_lines(ctx: Context, state: dict, head: list[str]) -> list[str]:
    running = state["running"]
    started = datetime.strptime(running["time"], TIME_FORMAT).replace(tzinfo=timezone.utc)
    minutes = int((datetime.now(timezone.utc) - started).total_seconds() // 60)
    plan = ctx.plan_arg
    return head + [
        "action: wait", f"agent: {running['agent']}", f"minutes: {minutes}",
        f"note: Run {CMD} accept --plan {plan} --agent {running['agent_id'] or '<agent id>'} after the hand-back, "
        f"or {CMD} reset --plan {plan} when the agent is gone.",
    ]


def next_action(ctx: Context, state: dict) -> list[str]:
    """Return the lines of the next action of the plan task of the state and update the state."""
    plan_text, sha = read_plan(ctx)
    models = load_models()
    number = state["task"]
    task = state["tasks"].get(str(number))
    head = [f"task {number} of {len(task_numbers(plan_text))}: {task['phase'] if task else 'implement'}"]
    if state.get("session_end"):
        return head + ["action: end-session", END_SESSION_NOTE]
    if task is not None:
        if task_text(read_optional(Path(task["files"]["brief"]))) != task_text(task_block(plan_text, number)):
            return head + [
                "action: wait",
                f"note: The text of task {number} changed in the plan. Run {CMD} reset --plan {ctx.plan_arg}.",
            ]
    state["plan_sha256"] = sha
    if state["running"]:
        return wait_lines(ctx, state, head)
    if state["issued"]:
        return list(state["issued"]["lines"])
    if task is None:
        task = start_task(ctx, state, plan_text, number, models)
    if task["phase"] == "ruling":
        leave_ruling(ctx, task, number)
    return phase_action(ctx, state, task, plan_text, models)


def ruled_classes(text: str) -> set[str]:
    found, inside = set(), False
    for line in text.splitlines():
        if line.startswith("#"):
            inside = line == "# Ruling"
        elif inside and (match := RULING_LINE.match(line)):
            found.add(match.group(1))
    return found


def leave_ruling(ctx: Context, task: dict, number: int) -> None:
    """Leave the phase ruling when each stopped class has a ruling; read rulings only from text added after route."""
    text = read_optional(workspace_file(ctx, number, f"fix-round-{task['round'] + 1}.md"))
    start = task.get("ruling_start")
    if start is None:
        # The first call runs inside task accept, before the owner can add a ruling: the text so far is route's,
        # and finding texts in it can hold any line.
        task["ruling_start"] = len(text)
        return
    classes = stopped_classes(text[:start])
    if not classes or not set(classes) <= ruled_classes(text[start:]):
        return
    if any(line.startswith("## ") for line in text.splitlines()):
        task.update(phase="propose", round=task["round"] + 1, fix_base=None, ruling_start=None)
    else:
        task.update(phase="checks", ruling_start=None)


def go_to_open_task(state: dict, plan_text: str) -> bool:
    """Set the current task after a change of the plan; return False when no task is left.

    A task in work stays the current one, else the first task that did not start becomes it.
    """
    number, task = state["task"], state["tasks"].get(str(state["task"]))
    if task is not None and task["phase"] != "complete":
        return True
    first = number if task is None else number + 1
    later = [n for n in task_numbers(plan_text) if n >= first]
    if not later:
        return False
    state["task"] = later[0]
    return True


def task_next(plan_arg: str, cwd: Path, start_from: int | None) -> int:
    """Run `task next`: print the next action of the plan and return the exit code."""
    ctx = open_context(plan_arg, cwd)
    plan_text, sha = read_plan(ctx)
    if start_from is not None and start_from not in task_numbers(plan_text):
        raise Usage(f"task {start_from} is not in the plan")
    state = open_state(ctx)
    before = copy.deepcopy(state)
    if state is not None and start_from is not None:
        raise Usage("--from is valid only when the plan has no driver.json")
    if state is None:
        highest = ledger_highest(ctx)
        if start_from is None and highest is not None:
            raise Refusal(
                f"the ledger already holds task lines (highest: task {highest}); run task next with --from <N>"
            )
        state = {"plan_sha256": sha, "task": start_from or 1, "accepted": [], "issued": None, "running": None,
                 "tasks": {}}
    # Only a saved state is at a task that ended before the change: next_action also runs right after a task ends.
    if state["plan_sha256"] == sha or go_to_open_task(state, plan_text):
        found = next_action(ctx, state)
    else:
        found = [f"task {state['task']} of {len(task_numbers(plan_text))}: complete", "action: done"]
    finish(ctx, before, state)
    print("\n".join(found))
    return 0


def task_reset(plan_arg: str, cwd: Path) -> int:
    """Run `task reset`: clear the running mark and the issued action, write the brief again; return the exit code."""
    ctx = open_context(plan_arg, cwd)
    _, sha = read_plan(ctx)
    state = open_state(ctx)
    if state is None:
        raise Refusal(NO_STATE)
    before = copy.deepcopy(state)
    state.update(running=None, issued=None, plan_sha256=sha)
    task = state["tasks"].get(str(state["task"]))
    if task is not None:
        task["reset"] = True
        task["files"]["brief"] = write_brief(ctx, state["task"])
    finish(ctx, before, state)
    return 0


def current_task(ctx: Context) -> tuple[dict, dict, dict]:
    """Return the driver state, a copy of it as read, and the state of its current task; raise Refusal when absent."""
    state = open_state(ctx)
    task = state["tasks"].get(str(state["task"])) if state else None
    if task is None:
        raise Refusal(NO_STATE)
    return state, copy.deepcopy(state), task


def with_model(state: dict, found: list[str], alias: str) -> list[str]:
    """Return the lines with the model of an issued dispatch set to alias, and record it in the issued action."""
    issued = state["issued"]
    if not issued or issued["kind"] != "dispatch":
        return found
    found = [f"model: {alias}" if line.startswith("model: ") else line for line in found]
    issued.update(model=alias, lines=found)
    return found


def cap_task(ctx: Context, state: dict, task: dict, deferred: int) -> list[str]:
    """Log the blocked task as open after cap on the deferred operation and return the next action.

    The task is complete, except the last task of a plan with a Full checks: line: its checks run first.
    """
    if task["phase"] != "blocked":
        raise Refusal(f"task answer --cap runs in the phase blocked; the phase is {task['phase']}")
    item = {
        "title": "Task blocked on a deferred operation", "severity": "important", "class": "deferred operation",
        "where": f"deferred operation #{deferred}",
        "what": f"the task stopped ({task['cause']}) on deferred operation #{deferred}",
        "why": "the task waits on an operation that the destructive-operation guard deferred", "fix_cost": "unknown",
    }
    log_task_entry(ctx, item, state["task"], "open after cap")
    if full_checks(read_plan(ctx)[0], state["task"]):
        task.update(accepted_stop=True, phase="checks")
    else:
        task["phase"] = "complete"
    return next_action(ctx, state)


def accept_task(ctx: Context, state: dict, task: dict, number: int) -> list[str]:
    """Log the stop of the current task as accepted by the owner and return the next action.

    The task is complete, except the last task of the plan that stopped before its push: its checks push the branch,
    and run the Full checks: command of the plan first, unless the owner accepted its failure.
    Raises Refusal before any write when number is not the current task, when a dispatch runs or is issued, when
    the task is not blocked and its last checks run did not ask or wait, or when the owner did not accept the failure
    of the Full checks: command.
    """
    current, phase = state["task"], task["phase"]
    if number != current:
        raise Refusal(f"task answer --accept {number}: task {number} is not the current task; "
                      f"the current task is {current}")
    issued = state["issued"] or {}
    if state["running"] or issued.get("kind") in ("dispatch", "resume"):
        refusal = (f"task answer --accept is refused while a dispatch of task {current} runs or is issued; "
                   f"the phase is {phase}")
    elif phase != "blocked" and "checks_failed" not in task:
        refusal = ("task answer --accept runs when the task is blocked or its last checks run asked or waited; "
                   f"the phase is {phase}")
    else:
        refusal = None
    if refusal is not None:
        raise Refusal("\n".join([refusal] + next_action(ctx, copy.deepcopy(state))))
    stop = {"where": "blocked", "cause": task["cause"]} if phase == "blocked" else task["checks_failed"]
    item = {
        "title": "Task stop accepted by the owner", "severity": "important", "class": "accepted stop",
        "where": stop["where"], "what": f"the task stopped ({stop['cause']}); the owner accepted the stop",
        "why": "the cause stays open", "fix_cost": "unknown",
    }
    path = offered_file(task, project_root(str(ctx.cwd)))
    execution, _ = load_json(ctx.folder / "execution.json")
    needs_full = full_checks(read_plan(ctx)[0], number) is not None and stop["where"] != PUSH_NAME
    if needs_full and phase != "blocked" and not (
            "call" in stop and owner_accepted_stop(execution, number, stop["call"])):
        raise Refusal(f"task answer --accept {number}: the full checks failed, and the state of the execution stage "
                      "holds no later answer of the owner that accepts this")
    extra = None
    if path is not None and owner_kept_closed(execution, path, current):
        extra = {"Reason": kept_closed_reason(path)}
    log_task_entry(ctx, item, current, "accepted by the owner", extra)
    task.pop("checks_failed", None)
    if needs_full:
        task.update({"accepted_stop" if phase == "blocked" else "accepted_full": True, "phase": "checks"})
    elif "accepted_stop" not in task and stopped_before_push(ctx, phase, stop["where"], number):
        task.update(accepted_stop=True, phase="checks")
    else:
        task["phase"] = "complete"
    return next_action(ctx, state)


def stopped_before_push(ctx: Context, phase: str, where: str, number: int) -> bool:
    """Tell whether the task is the last one of the plan and stopped before task-done.sh pushed the branch."""
    plan_text, _ = read_plan(ctx)
    return number == max(task_numbers(plan_text)) and (phase == "blocked" or where == checks_name(plan_text))


def resume_agent(ctx: Context, state: dict, task: dict, agent: str, text: str) -> list[str]:
    """Return the resume action of the last agent of the task with the message text."""
    number = state["task"]
    agent_id = task["implementer"] if agent == "implementer" else (task["reviewers"] or [None])[-1]
    if agent_id is None:
        raise Refusal(f"task {number} has no agent id of the {agent}; run task answer with --dispatch <alias>")
    plan_text, _ = read_plan(ctx)
    head = [f"task {number} of {len(task_numbers(plan_text))}: {task['phase']}"]
    return issue(state, head, "resume", agent, None, text, agent_id)


def resume_text(ctx: Context, task: dict, number: int) -> str | None:
    """Return the message that resumes the agent of the phase, or None when the files of the round hold its work."""
    if task["phase"] == "propose":
        text = start_proposals(ctx, task, number)
        return None if text is None else f"{text} Continue with the answers that follow."
    if task["phase"] == "proposal-review" and has_answers(proposal_round(ctx, task, number)):
        return None
    return f"Continue task {number} with the answers that follow."


def return_task(ctx: Context, state: dict, task: dict, resume: bool, alias: str | None) -> list[str]:
    """Return the task to its return phase and return the resume or dispatch action."""
    phase, back = task["phase"], task["return_phase"]
    if phase != "blocked":
        settle = ". Run stage.py task next and settle the items." if phase == "decision" else ""
        raise Refusal(f"task answer runs in the phase blocked; the phase is {phase}{settle}")
    agent = RETURN_AGENTS.get(back)
    if agent is None:
        raise Refusal(f"unknown return phase {back!r} in driver.json")
    task.update(phase=back, returned=0)
    if resume:
        text = resume_text(ctx, task, state["task"])
        return next_action(ctx, state) if text is None else resume_agent(ctx, state, task, agent, text)
    allowed = _models.allowed_models(load_models(), agent) or []
    if alias not in allowed:
        raise Refusal(f"{alias} is not an allowed model of {agent}; allowed: {', '.join(allowed)}")
    task["reset"] = True
    return with_model(state, next_action(ctx, state), alias)


def next_again(ctx: Context) -> str:
    return f"Nothing was written. Run {CMD} next --plan {ctx.plan_arg}."


def require_same_plan(ctx: Context, state: dict) -> None:
    """Raise Refusal when the plan differs from the one that the last task next read."""
    if read_plan(ctx)[1] != state["plan_sha256"]:
        raise Refusal(f"The plan changed since task next. {next_again(ctx)}")


def open_file(ctx: Context, state: dict, task: dict, path: str, by_stage: bool) -> list[str]:
    """Replace the record of the refused file that the driver offers, and return the action that resumes the task.

    Raises Refusal when the driver does not offer the file, or when neither the owner nor, for a file that is not
    protected, the stage opens it.
    """
    root, number = project_root(str(ctx.cwd)), state["task"]
    offered = offered_file(task, root)
    if offered is None or offered != request_path(root, path):
        raise Refusal("task answer --open takes only the file that the driver offers")
    require_same_plan(ctx, state)
    if by_stage and owner_path(root, offered):
        raise Refusal(f"task answer --open takes no --by-stage for the protected file {shown_path(offered)}: "
                      "only the owner opens it")
    answer = None if by_stage else owner_permission(ctx, offered, number)
    task["settled"] = [opened_record(record, by_stage, answer) if is_offered(task, record, root) else record
                       for record in task["settled"]]
    opened = [record for record in task["settled"] if record["kind"] == "file" and record["path"] == offered]
    task.update(phase=task["return_phase"], returned=0)
    return resume_agent(ctx, state, task, "implementer", continue_message(number, opened))


def request_path(root: str, path: str) -> str | None:
    """Return the repo-relative path of the file that path names, else None."""
    try:
        return request_rel(root, path)
    except ValueError:
        return None


def owner_permission(ctx: Context, path: str, number: int) -> str:
    """Return the answer with which the owner opened the file for the task; raise Refusal when there is none."""
    execution, _ = load_json(ctx.folder / "execution.json")
    answer = file_permission(execution, path, number)
    if answer is None:
        raise Refusal(f"the state of the execution stage holds no permission of the owner for {shown_path(path)} "
                      f"in task {number}")
    return answer


def task_answer(plan_arg: str, cwd: Path, resume: bool, alias: str | None, deferred: int | None,
                accept: int | None, open_path: str | None, by_stage: bool) -> int:
    """Run `task answer` with the one kind of answer that is given: print the next action, return the exit code.

    by_stage tells that the stage opens the file of open_path, with no permission of the owner.
    """
    ctx = open_context(plan_arg, cwd)
    with accept_lock(ctx.folder):
        state, before, task = current_task(ctx)
        if accept is not None:
            found = accept_task(ctx, state, task, accept)
        elif deferred is not None:
            found = cap_task(ctx, state, task, deferred)
        elif open_path is not None:
            found = open_file(ctx, state, task, open_path, by_stage)
        else:
            found = return_task(ctx, state, task, resume, alias)
        task.pop("offered_file", None)
        finish(ctx, before, state)
        if open_path is not None:
            sync_task(ctx, state)
    print("\n".join(found))
    return 0


def skips_review_by_plan(block: str) -> bool:
    """Tell whether the plan lets a task skip the task review: a failing test step and no risky review line.

    The failing test markers are the markers of plan-check.mjs.
    """
    tested = bool(FAILING_TEST.search(block)) and "Expected: FAIL" in block
    return tested and block_value(block, REVIEW_LINE) != "risky"


def needs_review(block: str, check_output: str) -> bool:
    """Tell whether a task goes to a reviewer: the plan asks for one, or the check found a defect."""
    return not skips_review_by_plan(block) or any(line.startswith("defect:") for line in check_output.splitlines())


def head_value(plan_text: str, pattern: re.Pattern[str]) -> str | None:
    """Return the value of the first line of the plan head that matches pattern, else None."""
    in_fence = False
    for line in plan_lines(plan_text):
        if line.startswith("```"):
            in_fence = not in_fence
        if in_fence:
            continue
        if ANY_TASK_HEADING.match(line):
            return None
        match = pattern.match(line)
        if match and match.group(1):
            return match.group(1)
    return None


def local_checks(plan_text: str) -> str | None:
    """Return the command of the Checks: line of the plan head, else None."""
    return head_value(plan_text, CHECKS_LINE)


def full_checks(plan_text: str, number: int) -> str | None:
    """Return the command of the Full checks: line of the plan head when the task is the last one, else None."""
    return head_value(plan_text, FULL_CHECKS_LINE) if number == max(task_numbers(plan_text)) else None


def checks_name(plan_text: str) -> str:
    """Return the name of the Checks: command in the record of a failed run."""
    return f"Checks: {local_checks(plan_text)}"


def checks_env(task: dict, block: str | None) -> dict[str, str]:
    """Return the environment of a check command of the plan.

    It holds the base and the Test: paths of the task of block; with no block it has neither variable.
    """
    env = {key: value for key, value in os.environ.items() if key not in ("TASK_BASE", "TASK_TESTS")}
    if block is not None:
        tests = [path for kind, path in task_files(block) if kind == "Test"]
        env.update(TASK_BASE=task["base"], TASK_TESTS="\n".join(tests))
    return env


def pull_request_title(plan_text: str) -> str | None:
    """Return the title of the Pull request title: line of the plan head, else None."""
    return head_value(plan_text, TITLE_LINE)


def report_value(path: Path, key: str, allowed: tuple[str, ...]) -> str:
    """Return the value of key in a saved report when it is one of allowed, else none; the report is agent text."""
    data, _ = load_json(path)
    value = data.get(key) if isinstance(data, dict) else None
    return value if value in allowed else "none"


def write_body(ctx: Context, task: dict, number: int, plan_text: str) -> Path:
    rnd = task["round"]
    fix_report = workspace_file(ctx, number, f"fix-{rnd}-report.json")
    implementer = fix_report if rnd and fix_report.is_file() else workspace_file(ctx, number, "report.json")
    title = task_block(plan_text, number).split("\n", 1)[0].lstrip("#").strip()
    status = report_value(implementer, "status", _reports.STATUSES)
    verdict = report_value(workspace_file(ctx, number, f"review-{rnd}.json"), "verdict", _reports.VERDICTS)
    body = workspace_file(ctx, number, "body.md")
    body.write_text(f"{title}\n\n- Implementer status: {status}\n- Review verdict: {verdict}\n", encoding="utf-8")
    task["files"]["body"] = str(body)
    return body


def run_checks(ctx: Context, task: dict, number: int, plan_text: str,
               command: list[str]) -> tuple[int, int, str, str, Path]:
    """Run the checks of a task and save their output.

    The command of the caller runs when there is one. Otherwise the last task of the plan runs task-done.sh, which
    pushes the branch; with a Checks: or a Full checks: line in the plan head the last task runs that command first,
    the full one when there are both, and task-done.sh does not wait for the GitHub checks. After an accepted stop the
    last task only pushes, and does not wait either; the Full checks: command is left out only when the owner accepted
    its failure. An earlier task runs the Checks: command, and has no checks without that line.
    Returns the exit code, the code that the driver routes, the name of the checks, the first stderr line and the log.
    """
    full = full_checks(plan_text, number)
    local = full or local_checks(plan_text)
    pushes = not command and number == max(task_numbers(plan_text))
    if command:
        where, run = shlex.join(command), command
    elif pushes:
        script = Path.home() / ".claude" / "tools" / "task-done.sh"
        if not script.is_file():
            raise Refusal(f"{script} does not exist")
        title = pull_request_title(plan_text)
        if title is None:
            raise Refusal(f"{ctx.plan}: the plan head has no Pull request title: line; add it")
        where = PUSH_NAME
        run = ["bash", str(script), "--body-file", str(write_body(ctx, task, number, plan_text)),
               "--title", title]
        if local and not task.get("accepted_full" if full else "accepted_stop"):
            proc = run_tool(["bash", "-c", local], ctx.cwd, checks_env(task, None))
            if proc.returncode != 0:
                log = workspace_file(ctx, number, f"checks-{task['round']}.log")
                log.write_text(proc.stdout + proc.stderr, encoding="utf-8")
                task["files"]["checks"] = str(log)
                busy = full is not None and proc.returncode == RESOURCE_BUSY
                name = f"Full checks: {full}" if full else checks_name(plan_text)
                return proc.returncode, RESOURCE_BUSY if busy else 1, name, "", log
        if local or task.get("accepted_stop"):
            run.append("--no-wait")
    elif local:
        where, run = checks_name(plan_text), ["bash", "-c", local]
    else:
        where, run = "no Checks: line in the plan head", []
    env = checks_env(task, task_block(plan_text, number)) if local and not command and not pushes else None
    proc = run_tool(run, ctx.cwd, env) if run else subprocess.CompletedProcess(run, 3, "", "")
    log = workspace_file(ctx, number, f"checks-{task['round']}.log")
    log.write_text(proc.stdout + proc.stderr, encoding="utf-8")
    task["files"]["checks"] = str(log)
    routed = proc.returncode if pushes or not run else (0 if proc.returncode == 0 else 1)
    first = next((line.strip() for line in proc.stderr.splitlines() if line.strip()), "")
    return proc.returncode, routed, where, first, log


def findings_log(ctx: Context) -> Path:
    return log_path(run_script("git", ["git", "rev-parse", "--show-toplevel"], ctx.cwd).strip(), ctx.plan)


def log_task_entry(ctx: Context, item: dict, number: int, status: str, extra: dict[str, str] | None = None) -> None:
    """Append the item, with the lines of extra, to the findings log as an entry of task number with the status."""
    put_entry(findings_log(ctx), lambda entry: False,
              lambda new: log_entry(new, item, f"Task {number}", status, extra=extra))


def failed_cause(task: dict, where: str, cause: str) -> str:
    """Record a checks run that asks or waits as the checks_failed field of the task and return its cause line."""
    task["checks_failed"] = {"where": where, "cause": cause}
    return f"cause: {cause}"


def task_checks(plan_arg: str, cwd: Path, command: list[str]) -> int:
    """Run `task checks`: run the checks of the task, route their exit code, print the action; return the exit code."""
    ctx = open_context(plan_arg, cwd)
    with accept_lock(ctx.folder):
        state, before, task = current_task(ctx)
        number, phase, rnd = state["task"], task["phase"], task["round"]
        plan_text, _ = read_plan(ctx)
        orchestrator = model_word(ctx, load_models(), task_block(plan_text, number), number) == "orchestrator"
        if not (phase == "checks" or (phase == "implement" and orchestrator)):
            raise Refusal(f"task checks runs in the phase checks; the phase is {phase}")
        full = full_checks(plan_text, number)
        if command and full:
            raise Refusal("the last task of a plan with a Full checks: line takes no other command")
        code, routed, where, first, log = run_checks(ctx, task, number, plan_text, command)
        head = [f"task {number} of {len(task_numbers(plan_text))}: {phase}"]
        item = {"id": f"K{rnd + 1}", "title": "Failed check of the task", "severity": "important",
                "class": "failed check", "where": where, "what": f"the checks exited {code}; the output is in {log}",
                "why": "the task leaves a failing check", "fix_cost": "unknown"}
        accept = accept_command(ctx.plan_arg, number)
        task.pop("checks_failed", None)
        if routed in (0, 3):
            task["phase"] = "complete"
            found = next_action(ctx, state)
        elif routed == 4:
            found = head + ["action: wait", failed_cause(task, where, "the checks are pending (exit 4)"),
                            f"command: {CMD} checks --plan {ctx.plan_arg}", accept]
        elif routed == RESOURCE_BUSY:
            found = head + ["action: wait", f"cause: {where} exited {code}: another run holds a shared resource",
                            f"command: {CMD} checks --plan {ctx.plan_arg}"]
        elif routed == 1 and full and (orchestrator or rnd >= 2 or task.get("accepted_stop")):
            cause = failed_cause(task, where, f"{where} failed (exit {code}); the output is in {log}")
            task["checks_failed"]["call"] = load_json(ctx.folder / "execution.json")[0].get("calls", 0)
            found = head + ["action: ask", cause, f"command: {CMD} checks --plan {ctx.plan_arg}", accept]
        elif routed == 1 and orchestrator:
            found = head + ["action: ask", failed_cause(task, where, f"the checks failed (exit {code})"), accept]
        elif routed == 1 and rnd < 2:
            workspace_file(ctx, number, f"fix-round-{rnd + 1}.md").write_text(fix_block(item), encoding="utf-8")
            task.update(phase="fix", round=rnd + 1, fix_base=None, fix_after_checks=True)
            found = next_action(ctx, state)
        elif routed == 1:
            log_task_entry(ctx, item, number, "open after cap")
            task["phase"] = "complete"
            found = next_action(ctx, state)
        else:
            found = head + ["action: ask", failed_cause(task, where, first or f"task-done.sh exited {code}"), accept]
        finish(ctx, before, state)
    print("\n".join(found))
    return 0


def driver_folder(cwd: str, session_id: str) -> Path | None:
    """Return the cycle folder of the running execution stage of this session that holds a driver state, else None."""
    if not cwd or not session_id:
        return None
    root = main_repo_root(cwd)
    stages = Path(root) / ".superpowers" / "stages" if root else None
    if stages is None or not stages.is_dir():
        return None
    for folder in sorted(path for path in stages.iterdir() if path.is_dir()):
        execution, _ = load_json(folder / "execution.json")
        if (
            isinstance(execution, dict) and execution.get("status") == "running"
            and execution.get("session_id") == session_id and (folder / DRIVER_FILE).is_file()
        ):
            return folder
    return None


def take_session_end(folder: Path) -> bool:
    """Clear the session end mark of the driver state; return True when the mark was set."""
    path = folder / DRIVER_FILE
    with state_lock(folder):
        state = load_driver(path)
        if not state or not state.get("session_end"):
            return False
        state["session_end"] = False
        replace_json(path, state)
    return True


def claim(folder: Path, agent: str, model: str, prompt: str) -> str | None:
    """Set the running mark for a dispatch that matches the issued action and prompt; return the refusal, else None.

    An issued action without a stored prompt (a driver state from before prompts were stored) checks no prompt.
    """
    path = folder / DRIVER_FILE
    with state_lock(folder):
        state = load_driver(path) or {}
        issued, running = state.get("issued"), state.get("running")
        if not issued or issued.get("kind") != "dispatch":
            return "no dispatch is issued for this plan task. Run stage.py task next."
        if running:
            return (
                f"the {running['agent']} of task {running['task']} already runs. Accept its report with "
                "stage.py task accept, or clear the mark with stage.py task reset."
            )
        if (agent, model) != (issued["agent"], issued["model"]):
            return (
                f"the dispatch ({agent}, {model}) differs from the issued action "
                f"({issued['agent']}, {issued['model']}). Run stage.py task next again."
            )
        expected = issued.get("prompt")
        if expected is not None and prompt.strip() != expected.strip():
            return f"the dispatch prompt differs from the issued prompt. Dispatch again with exactly this prompt: {expected}"
        state["running"] = mark(state["task"], agent, model, "dispatch", None)
        replace_json(path, state)
    return None
