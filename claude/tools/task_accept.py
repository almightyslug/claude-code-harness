"""`stage.py task accept`: read the hand-back of the running agent, check and route it, and print the next action."""
from __future__ import annotations

import copy
import glob
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

TOOLS = Path(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(TOOLS.parent / "hooks"))
import _models  # noqa: E402
import _reports  # noqa: E402
import task_driver  # noqa: E402
from _paths import focus_allows, project_root, request_rel  # noqa: E402
from _settled import added_paths, read_focus, repeated_item  # noqa: E402
from _state import load_json  # noqa: E402
from report import STALE_EXIT  # noqa: E402
from spec_steps import Refusal, run_tool  # noqa: E402

RETURNED_LIMIT = 2
RETURNED = "returned"
STALE = "stale"
OUTCOME_LOG = "node-outcomes.jsonl"
DEFECT = "defect: "
COMPLETED = ("done", "done_with_concerns")
AGAIN = "run stage.py task next again"
OWNER_QUESTIONS = "owner-questions: "
CODE_PHASE = "proposals belongs to the step before the code: hand back the report of the code"
NOT_USABLE = "The agent did not deliver a usable description of the fix: "
NOT_CHECKED = "The reviewer could not check the described fixes: "
DECISION_NOTE = (
    "note: The findings log holds the questions of this review. They wait for the end of the cycle, as "
    '"Decisions" in ~/.claude/workflow/common.md says. Go on with the printed action.'
)


def parse_time(text: object) -> datetime | None:
    if not isinstance(text, str):
        return None
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def content_blocks(entry: dict) -> list[dict]:
    message = entry.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    return [block for block in content if isinstance(block, dict)] if isinstance(content, list) else []


def result_text(block: dict) -> str:
    content = block.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(str(part.get("text", "")) for part in content if isinstance(part, dict))
    return ""


def is_delivered(block: dict) -> bool:
    """Return True when the whole tool result is the delivery object; a denial is text that can quote the report."""
    if block.get("is_error") is True:
        return False
    try:
        result = json.loads(result_text(block))
    except (ValueError, RecursionError):
        return False
    return isinstance(result, dict) and result.get("success") is True


def handback_message(entry: dict, block: dict) -> str | None:
    if not (entry.get("type") == "assistant" and block.get("type") == "tool_use"
            and block.get("name") == "SubagentHandback"):
        return None
    fields = block.get("input")
    message = fields.get("message") if isinstance(fields, dict) else None
    return message if isinstance(message, str) else None


def find_handback(subagents: Path, agent_id: str, after: datetime) -> str | None:
    """Return the message of the last delivered SubagentHandback call of the agent later than after, else None."""
    path = subagents / f"agent-{agent_id}.jsonl"
    if not path.is_file():
        return None
    calls: dict[str, str] = {}
    found = None
    with open(path, encoding="utf-8", errors="replace") as handle:
        for line in handle:
            try:
                entry = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if not isinstance(entry, dict):
                continue
            moment = parse_time(entry.get("timestamp"))
            for block in content_blocks(entry):
                message, call_id = handback_message(entry, block), block.get("id")
                if message is not None and isinstance(call_id, str) and moment is not None and moment > after:
                    calls[call_id] = message
                result_id = block.get("tool_use_id")
                if (entry.get("type") == "user" and block.get("type") == "tool_result"
                        and isinstance(result_id, str) and result_id in calls and is_delivered(block)):
                    found = calls[result_id]
    return found


def subagents_folder(session_id: str, agent_id: str) -> Path | None:
    """Return the subagents folder of the stage session that holds the transcript of the agent, else None."""
    if not session_id:
        return None
    config = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    for folder in sorted((config / "projects").glob(f"*/{glob.escape(session_id)}/subagents")):
        if (folder / f"agent-{agent_id}.jsonl").is_file():
            return folder
    return None


def meta_agent_type(folder: Path | None, agent_id: str) -> object:
    if folder is None:
        return None
    meta, _ = load_json(folder / f"agent-{agent_id}.meta.json")
    return meta.get("agentType") if isinstance(meta, dict) else None


def running_mark(ctx: task_driver.Context, state: dict | None, agent_id: str, file: str | None) -> dict:
    """Return the running mark that the agent may hand back to; raise Refusal when it does not fit."""
    running = state.get("running") if state else None
    if not running:
        raise Refusal("no agent runs for this plan")
    _, sha = task_driver.read_plan(ctx)
    if sha != state["plan_sha256"]:
        raise Refusal(f"the plan changed since task next; {AGAIN}")
    if running["kind"] == "resume":
        if running["agent_id"] != agent_id:
            raise Refusal(f"agent {agent_id} is not the agent of the running mark; {AGAIN}")
        return running
    if agent_id in state["accepted"] or (
        file is None and meta_agent_type(subagents_folder(ctx.session_id, agent_id), agent_id) != running["agent"]
    ):
        raise Refusal(f"agent {agent_id} belongs to a closed task or round, or to another agent; {AGAIN}")
    return running


def read_file(path: Path, name: str) -> str:
    if not path.is_file():
        raise Refusal(f"{name}: the file does not exist")
    size = path.stat().st_size
    if size == 0:
        raise Refusal(f"{name}: the file is empty")
    if size > _models.MAX_BYTES:
        raise Refusal(f"{name}: the file is larger than 1 MB")
    return path.read_text(encoding="utf-8", errors="replace")


def read_report(ctx: task_driver.Context, running: dict, agent_id: str, file: str | None) -> str:
    if file is not None:
        return read_file(ctx.cwd / file, file)
    folder = subagents_folder(ctx.session_id, agent_id)
    after = parse_time(running["time"])
    message = find_handback(folder, agent_id, after) if folder and after else None
    if message is None:
        raise Refusal(f"agent {agent_id} has not handed back yet")
    return message


def numbered_findings(report: dict) -> dict:
    """Return a copy of the report in which each string finding id is `finding <index>`, 1-based."""
    findings = report.get("findings")
    if not isinstance(findings, list):
        return report
    numbered = [
        {**item, "id": f"finding {index}"} if isinstance(item, dict) and isinstance(item.get("id"), str) else item
        for index, item in enumerate(findings, 1)
    ]
    return {**report, "findings": numbered}


def form_check(message: str, agent: str) -> tuple[dict | None, list[str]]:
    """Return the report and its form defects; a defect names no finding id of the report."""
    report, defects = _reports.parse_report(message)
    defects += [f"injection marker: {label}" for label in _reports.markers(message, report)]
    if report is not None:
        defects += _reports.validate(numbered_findings(report), agent)
    return report, defects


def request_defects(report: dict, root: str) -> list[str]:
    """Return the defect of the first focus request whose path names no file of the repository root."""
    for index, item in enumerate(report.get("focus_requests", [])):
        try:
            request_rel(root, item["path"])
        except ValueError as error:
            return [f"focus_requests[{index}]: {error}"]
    return []


def find_repeated(report: dict, task: dict, root: str) -> tuple[str, dict | None] | None:
    """Return the defect of an item of the report that this task settled, and the record of a refused file."""
    def is_open(path: str) -> bool:
        if path in added_paths(task):
            return True
        focus = read_focus(Path(task["files"]["focus"]))
        return focus is not None and focus_allows(root, focus, os.path.join(root, path))

    try:
        return repeated_item(report, task.get("settled", []), is_open, root)
    except ValueError as error:
        raise Refusal(str(error)) from None


def run_report(command: list[str], cwd: Path) -> subprocess.CompletedProcess:
    """Run report.py; raise Refusal with its stderr line when it fails without printing a defect first."""
    proc = run_tool([sys.executable, str(TOOLS / "report.py"), *command], cwd)
    if command[0] == "route" and proc.returncode == STALE_EXIT:
        return proc
    if proc.returncode not in (0, 1) or (proc.returncode == 1 and not proc.stdout.startswith(DEFECT)):
        raise Refusal(task_driver.last_line(proc.stderr) or f"report.py failed: exit {proc.returncode}")
    return proc


def defect_lines(text: str) -> list[str]:
    return [line[len(DEFECT):] for line in text.splitlines() if line.startswith(DEFECT)]


def one_text(defects: list[str]) -> str:
    """Return the defects as one text that a sentence can hold."""
    return "; ".join(defect.removesuffix(".") for defect in defects)


def check_proposal(ctx: task_driver.Context, task: dict, number: int, message: str,
                   saved: Path) -> tuple[dict | None, list[str]]:
    """Return the report of the described fixes and its defects; a report with status done gives the package."""
    proc = run_report(task_driver.proposal_command(ctx, task, number, "check", str(saved)), ctx.cwd)
    if proc.returncode == 0:
        task["files"]["proposals"] = task_driver.output_values(proc.stdout)["package"]
    return _reports.parse_report(message)[0], defect_lines(proc.stdout)


def accept_proposal(ctx: task_driver.Context, state: dict, task: dict, model: str | None, status: str) -> None:
    """Set the phase after a report of the described fixes that has no defect."""
    if status == "done":
        task["phase"] = "proposal-review"
    else:
        stop_implementer(ctx, state, task, model, status)


def stop_implementer(ctx: task_driver.Context, state: dict, task: dict, model: str | None, status: str) -> None:
    """Set the phase after an implementer report whose status is not a completed one."""
    phase = task["phase"]
    if status == "needs_decision":
        task.update(phase="decision", return_phase=phase)
    else:
        task_driver.block_or_fall_back(ctx, state, task, f"implementer status {status}", phase, "implementer", model)


def accept_answers(ctx: task_driver.Context, task: dict, number: int, saved: Path,
                   verdict: str) -> tuple[str, str | None]:
    """Save the answers to the described fixes and set the phase; return the outcome of the report and its defect."""
    proc = run_report(task_driver.proposal_command(ctx, task, number, "answer", str(saved)), ctx.cwd)
    if proc.returncode == 1:
        return RETURNED, one_text(defect_lines(proc.stdout))
    found = task_driver.output_values(proc.stdout)
    if verdict == "blocked":
        task.update(phase="blocked", return_phase=task["phase"], cause=NOT_CHECKED + found["blocked"])
    else:
        task_driver.after_answers(ctx, task, number, *task_driver.answer_counts(found))
    return verdict, None


def accept_implementer(ctx: task_driver.Context, state: dict, task: dict, number: int, agent_id: str,
                       model: str | None, saved: Path, status: str) -> None:
    phase, rnd = task["phase"], task["round"]
    plan_text, _ = task_driver.read_plan(ctx)
    block = task_driver.task_block(plan_text, number)
    command = ["check", str(saved), "--agent", agent_id, "--agent-type", "implementer", "--base", task["base"],
               "--plan", str(ctx.plan), "--task", str(number),
               *(f"--widened={path}" for path in added_paths(task))]
    if phase == "fix":
        command += ["--fix-round", str(task_driver.workspace_file(ctx, number, f"fix-round-{rnd}.md"))]
    elif status in COMPLETED and task_driver.skips_review_by_plan(block):
        command.append("--red")
    output = run_report(command, ctx.cwd).stdout
    ctx.ledger.extend(f"Task {number}: {line}" for line in output.splitlines() if line.startswith("red: "))
    check = task_driver.workspace_file(ctx, number, f"check-{rnd}.txt")
    check.write_text(output, encoding="utf-8")
    task["files"]["check"] = str(check)
    if status in COMPLETED:
        reviewed = task_driver.needs_review(block, output) or bool(task.get("settled"))
        if phase == "implement":
            task["reviewed"] = reviewed
            if not reviewed:
                ctx.ledger.append(f"Task {number}: no task review")
        if reviewed or task.get("reviewed"):
            task["phase"] = "review" if phase == "implement" else "re-review"
        else:
            task["phase"] = "checks"
    else:
        stop_implementer(ctx, state, task, model, status)


def accept_reviewer(ctx: task_driver.Context, task: dict, number: int, agent: str, agent_id: str, model: str | None,
                    saved: Path, verdict: str) -> tuple[str, str | None, int]:
    """Route a reviewer report and set the phase; return its outcome, its defect and the number of questions.

    A package that ends before HEAD makes the report stale: the same reviewer starts again on its model.
    """
    rnd, phase = task["round"], task["phase"]
    head = task.get("package_head")
    fix_base = ["--fix-base", task["fix_base"]] if phase == "re-review" else []
    proc = run_report(["route", str(saved), "--agent", agent_id, "--agent-type", agent, "--plan", str(ctx.plan),
                       "--task", str(number), "--round", str(rnd), "--head", head, *fix_base], ctx.cwd) if head else None
    if proc is None or proc.returncode == STALE_EXIT:
        task["fallback_to"] = {"agent": agent, "model": model}
        return STALE, None, 0
    if proc.returncode == 1:
        return RETURNED, one_text(defect_lines(proc.stdout)), 0
    if verdict != "blocked":
        for record in task.get("settled", []):
            record["reviewed"] = True
    out = proc.stdout.splitlines()
    if any(line.startswith("class-stop: ") for line in out):
        task["phase"] = "ruling"
    elif verdict == "blocked":
        task.update(phase="blocked", return_phase=phase, cause="reviewer verdict blocked")
    elif verdict == "approve" or "fix-round: none" in out or rnd == 2:
        task["phase"] = "checks"
    else:
        task.update(phase="propose", round=rnd + 1, fix_base=None)
    questions = next(int(line[len(OWNER_QUESTIONS):]) for line in out if line.startswith(OWNER_QUESTIONS))
    return verdict, None, questions


def return_report(ctx: task_driver.Context, state: dict, task: dict, agent: str, agent_id: str,
                  model: str | None, defect: str) -> list[str]:
    """Resume the agent with the defect of its report.

    The second returned report of a phase dispatches the agent again on its fallback model, or blocks the task.
    """
    task["returned"] += 1
    if task["returned"] >= RETURNED_LIMIT:
        cause = NOT_USABLE + defect if task["phase"] == "propose" else defect
        task_driver.block_or_fall_back(ctx, state, task, cause, task["phase"], agent, model)
        return task_driver.next_action(ctx, state)
    plan_text, _ = task_driver.read_plan(ctx)
    head = [f"task {state['task']} of {len(task_driver.task_numbers(plan_text))}: {task['phase']}"]
    text = f"Your report was returned: {defect}. Hand back one corrected report."
    return task_driver.issue(state, head, "resume", agent, None, text, agent_id)


def save_report(ctx: task_driver.Context, task: dict, number: int, message: str) -> Path:
    rnd = task["round"]
    names = {"implement": "report.json", "propose": f"propose-{rnd}-report.json", "fix": f"fix-{rnd}-report.json",
             "proposal-review": f"proposal-review-{rnd}.json"}
    path = task_driver.workspace_file(ctx, number, names.get(task["phase"], f"review-{rnd}.json"))
    with open(path, "w", encoding="utf-8", newline="") as handle:
        handle.write(message)
    task["files"]["report"] = str(path)
    return path


def log_outcome(ctx: task_driver.Context, row: dict) -> list[str]:
    """Append the row to the outcome log; return a note line when the log cannot be written."""
    path = Path(os.path.expanduser("~")) / ".claude" / "state" / OUTCOME_LOG
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps({"time": task_driver.now_text(), "repo": str(ctx.root),
                                     "cycle": ctx.plan.stem, **row}) + "\n")
    except OSError as error:
        return [f"note: the outcome log {path} was not written: {error}"]
    return []


def route_report(ctx: task_driver.Context, state: dict, task: dict, agent: str, agent_id: str,
                 model: str | None, saved: Path, message: str) -> tuple[list[str], str]:
    """Route the report and change the state; return the lines of the next action and the outcome of the report."""
    number, phase = state["task"], task["phase"]
    task.pop("offered_file", None)
    if phase == "fix" and task_driver.block_unaccepted(ctx, task, number):
        return task_driver.next_action(ctx, state), STALE
    if phase == "propose":
        report, defects = check_proposal(ctx, task, number, message, saved)
    else:
        report, defects = form_check(message, agent)
        if agent == "implementer" and report is not None and "proposals" in report:
            defects.append(CODE_PHASE)
    if defects:
        _reports.keep_refused(agent_id, "accept", message)
        return return_report(ctx, state, task, agent, agent_id, model, one_text(defects)), RETURNED
    questions = 0
    if agent == "implementer":
        root = project_root(str(ctx.cwd))
        defects = request_defects(report, root)
        if defects:
            return return_report(ctx, state, task, agent, agent_id, model, defects[0]), RETURNED
        repeated = find_repeated(report, task, root)
        if repeated is not None:
            defect, refused = repeated
            if refused is not None:
                task["offered_file"] = refused["path"]
            return return_report(ctx, state, task, agent, agent_id, model, defect), RETURNED
        outcome = report["status"]
        if phase == "propose":
            accept_proposal(ctx, state, task, model, outcome)
        else:
            accept_implementer(ctx, state, task, number, agent_id, model, saved, outcome)
    else:
        if phase == "proposal-review":
            outcome, defect = accept_answers(ctx, task, number, saved, report["verdict"])
        else:
            outcome, defect, questions = accept_reviewer(ctx, task, number, agent, agent_id, model, saved,
                                                         report["verdict"])
        if defect is not None:
            return return_report(ctx, state, task, agent, agent_id, model, defect), outcome
    task.update(returned=0)
    found = task_driver.next_action(ctx, state)
    if questions:
        found = found + [DECISION_NOTE]
        if state["issued"]:
            state["issued"]["lines"] = found
    return found, outcome


def accept(ctx: task_driver.Context, state: dict, running: dict, agent_id: str, message: str) -> list[str]:
    """Check and route the report, log its outcome, change the state and return the lines of the next action."""
    number = state["task"]
    task = state["tasks"][str(number)]
    agent = running["agent"]
    phase, rnd = task["phase"], task["round"]
    model = running.get("model") or task_driver.agent_model(task, agent_id)
    if model is not None:
        task.setdefault("models", {})[agent_id] = model
    if agent == "implementer":
        task["implementer"] = agent_id
    elif agent_id not in task["reviewers"]:
        task["reviewers"].append(agent_id)
    if task.get("fallback_to", {}).get("agent") == agent:
        del task["fallback_to"]
    saved = save_report(ctx, task, number, message)
    if agent_id not in state["accepted"]:
        state["accepted"].append(agent_id)
    state.update(issued=None, running=None)
    found, outcome = route_report(ctx, state, task, agent, agent_id, model, saved, message)
    row = {"task": number, "agent": agent, "model": model, "phase": phase, "round": rnd, "outcome": outcome}
    return found + log_outcome(ctx, row)


def task_accept(plan_arg: str, cwd: Path, agent_id: str, file: str | None) -> int:
    """Run `task accept`: accept the report of the running agent, print the next action and return the exit code."""
    ctx = task_driver.open_context(plan_arg, cwd)
    with task_driver.accept_lock(ctx.folder):
        state = task_driver.open_state(ctx)
        before = copy.deepcopy(state)
        running = running_mark(ctx, state, agent_id, file)
        message = read_report(ctx, running, agent_id, file)
        found = accept(ctx, state, running, agent_id, message)
        task_driver.finish(ctx, before, state)
    print("\n".join(found))
    return 0
