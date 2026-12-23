#!/usr/bin/env python3
"""Check a sub-agent report against the repository.

Usage:
  report.py check <report.json> --agent <id> --agent-type <type> --base <sha> [--plan <plan> --task <N> [--red] [--widened <path>]...] [--fix-round <file>]
  report.py route <report.json> --agent <id> --agent-type <type> --plan <plan> --head <commit> [--fix-base <commit>] [--task <N>] [--round <R>]
  report.py rule <fix-round file> --class <label> --option close|accept|drop --ruling <text> --cost <text> --plan <plan> [--task <N>] [--owner-answer <label> | --stage-answer <label>]
  report.py fixed --plan <plan> --entry F<n> --base <commit> --changed <text>
  report.py answer --plan <plan> --entry F<n> --option fix|record|accept|reject|leave (--owner-answer <text> | --stage-answer <label>) [--name <name> --text <text>]
  report.py keep-closed --plan <plan> --path <path> (--finding <id> | --entry F<n>)
  report.py record-debt --plan <plan> [--unanswered]
  report.py proposal start --plan <plan> --round <r> [--task <N>]
  report.py proposal check <report> --plan <plan> --round <r> [--task <N>] [--agent <id>]
  report.py proposal answer <report>|--saved --plan <plan> --round <r> [--task <N>]

check prints one "defect:" or "warning:" line per finding, then the decisions the report asks for.
check without --task, and proposal check with --agent and without --task, print "protected file: <path>" for the first
request of an agent for a protected file. For its second request, or when it then hands back blocked, they print
"protected file: ask with the id file:<path>".
route writes reviewer findings to the findings log and to a fix-round file.
route checks the assessment of each security finding against the code and the profile, and decides its place.
route --head names the commit that the review package ends with; an agent of the type plan-reviewer has none.
route --fix-base names the commit before the fix round; a re-reviewer needs it. An addressed security path of the
level critical or high gets an entry with the Status fixed, what changed and the changed lines without tests.
route keeps each report that it refuses, and demands each finding of a refused report of the agent.
route keeps each report of a task review and of the final review as a findings file in the workspace.
route puts a finding whose fix the reviewer refused into no fix round while its entry in the log has no answer.
route renames the line "- Stage answer:" of an entry whose finding the report has again to "- Earlier stage answer:",
so the entry has no answer. A new entry of this finding, or of its class in the same source, names the entry in a line
"- Follows:". An entry with such an earlier answer and a Status that is not open holds its finding back no longer.
A security finding that a later review judges again keeps its entry: route replaces the judgement of the entry with the
same title and place that waits for an answer or is technical debt. An entry that waits for an answer
changes only for a finding of the same class.
With several findings of one title and place in the report, the component, the class and the result must match too.
With several of them in the log, a question stays open and the other judgement gets an entry of its own.
route --task also writes each question of the report to the findings log and prints their number.
rule records the orchestrator's ruling on a class stop in the fix-round file and the findings log.
drop needs --owner-answer or --stage-answer, the option label that the owner or the stage chose.
A class stop with a security path of the level critical or high takes only --option close.
fixed gives an entry of the findings log the Status fixed, after its fix was approved. --base is the commit before the
fix.
answer writes the answer of the owner or of the stage to a security question or to an entry that is open after the cap.
record makes it technical debt. leave keeps its Status and orders no fix. accept closes it and adds the accepted limit
--name with the text --text to the profile; only the owner can accept. For a path of the level critical or high the
stage can only choose fix. An entry with no Status, or a question for the owner, takes fix, leave and reject, and its
Status then says who decided. An answer of the owner replaces an answer of the stage: after fix the entry is open after
the cap until report.py fixed.
keep-closed gives a finding of final-fix-round.md, or an entry of the log, the Status "accepted by the owner" after the
owner chose in the final review to keep the protected file closed. A path of the level critical or high is refused.
route puts a finding that stays undone this way into no fix round and adds no entry.
record-debt writes the technical debt of the findings log into docs/superpowers/tech-debt.md of the main checkout,
which git ignores. --unanswered also writes each security finding that waits for an answer.
check --fix-round demands one fixes item and one accepted proposal per block of the fix-round file; the block of a
failed check needs no proposal.
check --widened adds a path to the task file list.
check --red runs each Run: command before an Expected: FAIL line of the task at the base, with the test files of
HEAD, and prints a "red:" line when it fails or a defect when it passes or cannot run.
proposal start records the state of the repository before the agent describes its fixes, and prints the round, the try
and the number of open blocks. The later commands of the round take the printed round.
proposal check compares the proposals with the open blocks and the repository with the record, and writes the package
of the reviewer. For a report that asks for something it prints "package: none" and the decisions.
proposal answer saves the answers of the reviewer to the newest package. After the last answer of the round it writes
the findings that were refused three times into the findings log, and then the accepted proposals into the fix-round
file. --saved, and proposal start in a round with no open block, do this last step again from the saved answers.
Exit 0: no defect. Exit 1: at least one defect, or a change that was refused. Exit 2: usage error, or for route and
proposal a file or a package that cannot be read or written. Exit 3, for route: HEAD is not the commit of --head, and nothing is
written.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
from collections import Counter
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import NamedTuple

TOOLS_DIR = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, TOOLS_DIR)
sys.path.insert(0, os.path.join(TOOLS_DIR, "..", "hooks"))
import _reports  # noqa: E402
from _accepted_limits import add_limit  # noqa: E402
from _assessment import (  # noqa: E402
    ACCEPT, CLOSE_CLASS, DANGEROUS, FIX, LAST_ROUND, NO_COMPONENT, Place, approved_texts, assessment_line, code_defects,
    finding_level, is_dangerous_path, known_assessment, no_model_reason, options, place, readable_lines,
)
from _debt_list import NotIgnored, debt_path, find_recorded, keep_out_of_git, record  # noqa: E402
from _findings_log import (  # noqa: E402
    CLASS_STOP, CLOSED, EARLIER_ANSWER, ENTRY, FINAL_REVIEW, FIXED, FOLLOWS, LIMIT_ACCEPTED, NEEDS_ANSWER,
    OPEN_AFTER_CAP, OWNER_ANSWER, OWNER_DECIDED, OWNER_KEPT, OWNER_QUESTION, SECURITY_QUESTION, STAGE_ANSWER,
    STAGE_DECIDED, STOP_ACCEPTED, TECH_DEBT, assessed_entries, closed_places, entry_assessment, entry_value,
    entry_values, followed_entry, has_answer, is_stop_of, log_entry, log_lock, log_path, one_line, open_entry, read_log,
    refused_entries, refused_places, reopened, replace_entry, shown_path, split_entries, split_entry,
    stopped_assessments, title_and_place, with_entries, write_log,
)
from _paths import entry_matches, marker_root, owner_path, request_rel  # noqa: E402
from _plan_files import SPEC_LINE  # noqa: E402
from _proposals import (  # noqa: E402
    MAX_PROPOSALS, Outcome, Refused as RefusedFix, Round, answer_defects, answers_file, blocks, has_answers, is_current,
    next_try, proposal_defects, refused_line, repository_changes, reviewed_findings, round_of, round_outcome,
    save_answers, settle_round, start_file, start_round, step_line, unaccepted, with_lines, write_package,
)
from _stage_questions import FILE_PREFIX, KEEP_CLOSED, file_matter, find_answer  # noqa: E402
from _state import append_lines, load_json, replace_json  # noqa: E402
from profile_check import HARNESS_SCHEMA, SCHEMA_NAME, check_profile, load_schema, parse_profile  # noqa: E402
from threat_model import PROFILE_NAME, Model, NoModel, load_model  # noqa: E402

COMPLETED = ("done", "done_with_concerns")
ASKING = ("needs_decision", "blocked", "needs_context")
RED_TIMEOUT = 600
STALE_EXIT = 3
TASK_HEADING = re.compile(r"^#+[ \t]+Task[ \t]+([0-9]+)")
RUN_LINE = re.compile(r"^Run:\s*`([^`]+)`")
TEST_LINE = re.compile(r"^-\s+Test:\s*(.*)$")
BACKTICKED = re.compile(r"`([^`]+)`")
TEST_PATH = re.compile(r"(^|/)(tests?|__tests__|spec)/|(^|/)test_[^/]*$|_test\.[^/.]+$|\.(test|spec)\.[^/]+$")
NOT_RUN = "defect: the red check did not run: "
HOME_CLAUDE = "~/.claude/"
NO_BASE = "{} is no commit before HEAD; give the commit before the fix"
MAIN_SESSION = "main session"
ANSWER_STATUS = {"record": TECH_DEBT, "accept": LIMIT_ACCEPTED}
FIX_RECORD = ("Changed", "Lines", "Fix round")
RUN_AGAIN = "correct this, then run the command again"
REFUSED_REASON = "the agents described a fix three times and the reviewer refused each one, the last time because {}. {}"
NO_CODE = "No code was written for it."
EARLIER_FIX = "An earlier fix is in the branch and does not close the defect."
DEFER = "Defer to TODO.md"
ACCEPT_GAP = "Accept the gap"
SAME_REFUSAL = ("Title", "Where", "What is wrong", "Class", "Status", "Assessment")
NO_WORKSPACE = "no workspace for the plan (sdd-workspace failed)"
CONCERNS = "hand back done with the proposals, or needs_decision"
DESCRIBE_STEP = "the agent describes the fix"
CHECK_STEP = "the reviewer checks the described fix"
NO_PROPOSALS = "proposals is missing: describe the fix of each open block of the fix-round file"


def git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], capture_output=True, text=True)


def resolve(rev: str) -> str | None:
    res = git("rev-parse", "--verify", "--quiet", rev + "^{commit}")
    return res.stdout.strip() if res.returncode == 0 else None


def commit_before(rev: str, head: str) -> str | None:
    """Return the commit of rev, or None when it does not exist or is no ancestor of head."""
    commit = resolve(rev)
    if commit is None or git("merge-base", "--is-ancestor", commit, head).returncode != 0:
        return None
    return commit


def fix_lines(base: str, head: str) -> int:
    """Return the number of added and removed lines between two commits, without the test files."""
    out = subprocess.run(["git", "diff", "--numstat", "-z", "-M", base, head], check=True, capture_output=True,
                         encoding="utf-8", errors="surrogateescape").stdout
    total = 0
    parts = iter(out.split("\0")[:-1])
    for part in parts:
        added, removed, path = part.split("\t", 2)
        if not path:  # the old and the new path of a renamed file follow as parts of their own
            next(parts)
            path = next(parts)
        if added != "-" and not TEST_PATH.search(path):  # git shows "-" for a binary file
            total += int(added) + int(removed)
    return total


def task_files(plan: str, task: str) -> list[str] | None:
    res = subprocess.run(["node", os.path.join(TOOLS_DIR, "plan-check.mjs"), "files", plan, task],
                         capture_output=True, text=True)
    if res.returncode != 0:
        return None
    return [line.replace("~/.claude/", "claude/", 1) for line in res.stdout.splitlines() if line]


def added_lines(base: str, path: str) -> list[str]:
    out = git("diff", "-U0", base + "..HEAD", "--", path).stdout
    return [line[1:] for line in out.splitlines() if line.startswith("+") and not line.startswith("+++")]


def check_commits(report: dict, base: str) -> list[str]:
    in_range = set(git("rev-list", base + "..HEAD").stdout.split())
    defects = []
    for commit in report.get("commits", []):
        full = resolve(commit)
        if full is None:
            defects.append(f"commit {commit} does not exist")
        elif full not in in_range:
            defects.append(f"commit {commit} is not in {base}..HEAD")
    return defects


def check_files(report: dict, changed: list[str], allowed: list[str] | None) -> list[str]:
    reported = set(report.get("files_changed", []))
    missing = sorted(set(changed) - reported)
    extra = sorted(reported - set(changed))
    defects = []
    if missing or extra:
        defects.append("files_changed differs from git diff: missing " + (", ".join(missing) or "none")
                       + "; extra " + (", ".join(extra) or "none"))
    if allowed is not None:
        defects += [f"{path} is not in the task file list" for path in changed
                    if not any(entry_matches(path, entry) for entry in allowed)]
    return defects


def check_tests(report: dict, base: str, changed: list[str]) -> tuple[list[str], list[str]]:
    defects, warnings = [], []
    for test in report.get("tests", []):
        path, name = _reports.parse_test_id(test["id"])
        if path not in changed:
            defects.append(f"test file {path} is not in the diff")
        elif name is not None:
            pattern = re.compile(r"\b" + re.escape(name) + r"\b")
            if any(pattern.search(line) for line in added_lines(base, path)):
                continue
            if pattern.search(git("show", "HEAD:" + path).stdout):
                warnings.append(f"test {name} in {path} exists at HEAD and no added line holds it")
            else:
                defects.append(f"test {name} does not occur in {path}")
    return defects, warnings


def gate_defects(agent: str) -> list[str]:
    path = _reports.gate_dir() / f"{agent}.defects"
    if not path.exists():
        return []
    return ["the report gate let this report pass with defects: " + path.read_text().strip()]


def decision_lines(report: dict) -> list[str]:
    items = report.get("decisions_needed", [])
    if not items:
        return []
    return ["Decisions:"] + [
        one_line(f"- {item['question']} [{item['topic']}] ({item['where']}): " + " | ".join(item["options"]))
        for item in items]


def protected_lines(report: dict, agent: str, root: str) -> list[str]:
    """Return a line for each protected file that the agent requests for the first time, or that the owner decides.

    The owner decides after a second request of the file, and when the agent is blocked after the first one.
    Raises ValueError when a requested path names no file of the repository; the request then does not count.
    """
    record = _reports.gate_dir() / f"{agent}.protected"
    before = load_json(record)[0] or []
    requested = dict.fromkeys(request_rel(root, item["path"]) for item in report.get("focus_requests", []))
    protected = [path for path in requested if owner_path(root, path)]
    asked = before if report["status"] == "blocked" else [path for path in protected if path in before]
    first = [path for path in protected if path not in before]
    if asked or first:
        record.parent.mkdir(parents=True, exist_ok=True)
        replace_json(record, [path for path in before if path not in asked] + first)
    return [f"protected file: ask with the id {FILE_PREFIX}{path}" for path in asked] + [
        f"protected file: {path}" for path in first]


def repo_root() -> str:
    """Return the resolved root of the checkout."""
    return os.path.realpath(git("rev-parse", "--show-toplevel").stdout.strip())


def check_against_git(report: dict, args: argparse.Namespace) -> tuple[list[str], list[str]]:
    base = resolve(args.base)
    if base is None:
        return [f"base {args.base} does not exist"], []
    defects, warnings = [], []
    if resolve(str(report.get("base"))) != base:
        defects.append(f"report base {report.get('base')} differs from {args.base}")
    if report.get("status") in COMPLETED:
        changed = changed_paths(base)
        allowed = task_files(args.plan, args.task) if args.plan else None
        if args.plan and allowed is None:
            defects.append(f"task {args.task} is not in {args.plan}")
        elif allowed is not None:
            allowed += args.widened
        test_defects, warnings = check_tests(report, base, changed)
        defects += check_commits(report, base) + check_files(report, changed, allowed) + test_defects
    return defects, warnings


def task_lines(plan: str, task: str) -> list[str]:
    """Return the lines of the task outside code fences."""
    found, in_fence, in_task = [], False, False
    with open(plan, encoding="utf-8") as handle:
        for line in handle.read().splitlines():
            if line.startswith("```"):
                in_fence = not in_fence
                continue
            if in_fence:
                continue
            heading = TASK_HEADING.match(line)
            if heading:
                in_task = heading.group(1) == task
            elif in_task:
                found.append(line)
    return found


def red_commands(lines: list[str]) -> list[str]:
    """Return each Run: command whose next non-empty line starts with Expected: FAIL."""
    commands = []
    for i, line in enumerate(lines):
        match = RUN_LINE.match(line)
        following = next((rest for rest in lines[i + 1:] if rest.strip()), "")
        if match and following.startswith("Expected: FAIL"):
            commands.append(match.group(1))
    return commands


def changed_paths(base: str) -> list[str]:
    out = subprocess.run(["git", "diff", "--name-only", "-z", base + "..HEAD"], capture_output=True, text=True).stdout
    return [path for path in out.split("\0") if path]


def red_test_files(report: dict, lines: list[str], base: str) -> list[str]:
    """Return the changed files that the report or the Test: lines name as tests, or whose path marks a test."""
    named = {_reports.parse_test_id(test["id"])[0] for test in report.get("tests", [])}
    for line in lines:
        match = TEST_LINE.match(line)
        if match:
            named.update(path.replace(HOME_CLAUDE, "claude/", 1) for path in BACKTICKED.findall(match.group(1)))
    return sorted(path for path in changed_paths(base) if path in named or TEST_PATH.search(path))


def run_in(tree: str, command: str) -> int | None:
    """Run the command in the tree and return its exit code, or None when it does not finish in time."""
    proc = subprocess.Popen(["bash", "-c", command], cwd=tree, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        return proc.wait(timeout=RED_TIMEOUT)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.wait()
        return None


def run_red(base_tree: str, head_tree: str, commands: list[str]) -> list[str]:
    lines = []
    late = f"did not finish in {RED_TIMEOUT // 60} minutes"
    for command in commands:
        at_head = run_in(head_tree, command)
        if at_head != 0:
            reason = late if at_head is None else f"exits {at_head} at HEAD in a clean tree"
            lines.append(f"{NOT_RUN}{command} {reason}")
            continue
        at_base = run_in(base_tree, command)
        if at_base is None:
            lines.append(f"{NOT_RUN}{command} {late}")
        elif at_base == 0:
            lines.append(f"defect: the failing-test command passes at the base with the new tests: {command}")
        else:
            lines.append(f"red: {command} exited {at_base} at the base with the new tests")
    return sorted(lines, key=lambda line: not line.startswith("defect: "))


def copy_from_head(paths: list[str], tree: str) -> None:
    """Write the HEAD content of each path into the tree; a path whose folder leaves the tree is skipped."""
    root = os.path.realpath(tree)
    for path in paths:
        shown = subprocess.run(["git", "show", f"HEAD:{path}"], capture_output=True)
        target = os.path.join(tree, path)
        folder = os.path.realpath(os.path.dirname(target))
        if shown.returncode != 0 or not (folder + os.sep).startswith(root + os.sep):
            continue
        os.makedirs(folder, exist_ok=True)
        if os.path.islink(target):
            os.unlink(target)
        with open(target, "wb") as handle:
            handle.write(shown.stdout)


def red_check(report: dict, plan: str, task: str, base: str) -> list[str]:
    """Run the failing-test commands of the task at the base with the test files of HEAD, and at HEAD.

    Return a red line per command that fails at the base and passes at HEAD, else defect lines first.
    """
    lines = task_lines(plan, task)
    commands = red_commands(lines)
    if not commands:
        return [f"{NOT_RUN}the task has no Run: line before an Expected: FAIL line"]
    tests = red_test_files(report, lines, base)
    if not tests:
        return [f"{NOT_RUN}the task changes no test file"]
    with tempfile.TemporaryDirectory() as tmp:
        base_tree, head_tree = os.path.join(tmp, "base"), os.path.join(tmp, "head")
        try:
            for tree, rev in ((base_tree, base), (head_tree, "HEAD")):
                added = git("worktree", "add", "--detach", "--quiet", tree, rev)
                if added.returncode != 0:
                    return [f"{NOT_RUN}git worktree add failed: {added.stderr.strip()}"]
            copy_from_head(tests, base_tree)
            return run_red(base_tree, head_tree, commands)
        finally:
            for tree in (base_tree, head_tree):
                if os.path.isdir(tree):
                    git("worktree", "remove", "--force", tree)


def fix_round_defects(report: dict, fix_round: str) -> list[str]:
    with open(fix_round, encoding="utf-8") as handle:
        wanted = re.findall(r"(?m)^## (\S+)\. ", handle.read())
    named = {fix["finding"] for fix in report["fixes"]}
    return [f"fixes lacks finding {fid} of the fix round" for fid in wanted if fid not in named]


def read_report(path: str) -> tuple[str, dict | None, list[str]]:
    """Return the text of a report, its object and the defects of its form."""
    with open(path, encoding="utf-8") as handle:
        message = handle.read()
    report, defects = _reports.parse_report(message)
    return message, report, defects + [f"injection marker: {label}" for label in _reports.markers(message, report)]


def cmd_check(args: argparse.Namespace) -> int:
    if args.fix_round and not os.path.isfile(args.fix_round):
        print(f"report.py: fix-round file {args.fix_round} does not exist", file=sys.stderr)
        return 2
    _, report, defects = read_report(args.report)
    warnings: list[str] = []
    decisions: list[str] = []
    if report is not None:
        shape = _reports.validate(report, args.agent_type)
        defects += shape
        defects += gate_defects(args.agent)
        if not shape:
            git_defects, warnings = check_against_git(report, args)
            defects += git_defects
            if args.fix_round:
                defects += fix_round_defects(report, args.fix_round)
                defects += [f"{label} has no accepted proposal" for label in unaccepted(Path(args.fix_round))]
            decisions = decision_lines(report)
            if not args.task and not defects:
                try:
                    decisions = protected_lines(report, args.agent, repo_root()) + decisions
                except ValueError as error:
                    defects.append(f"focus_requests: {error}")
    red: list[str] = []
    if args.red and report is not None and not defects and report.get("status") in COMPLETED:
        red = red_check(report, args.plan, args.task, args.base)
    lines = [f"defect: {d}" for d in defects] + red + [f"warning: {w}" for w in warnings] + decisions
    if lines:
        print("\n".join(lines))
    return 1 if defects or any(line.startswith("defect: ") for line in red) else 0


def workspace_script() -> str | None:
    override = os.environ.get("SDD_WORKSPACE_SCRIPT")
    if override:
        return override
    pattern = os.path.expanduser("~/.claude/plugins/cache/claude-plugins-official/superpowers/*"
                                 "/skills/subagent-driven-development/scripts/sdd-workspace")

    def version(path: str) -> tuple[int, ...]:
        name = path.split("/superpowers/")[1].split("/")[0]
        return tuple(int(part) if part.isdigit() else 0 for part in name.split("."))

    found = glob.glob(pattern)
    return max(found, key=version) if found else None


def workspace_dir(plan: str) -> str | None:
    script = workspace_script()
    if script is None:
        return None
    res = subprocess.run(["bash", script, plan], capture_output=True, text=True)
    return res.stdout.strip() if res.returncode == 0 and res.stdout.strip() else None


def fix_block(item: dict, found: str = "") -> str:
    """Return the block of a finding in the fix-round file; found is the level of a finding with an assessment."""
    lines = [f"## {one_line(item['id'])}. {one_line(item['title'])}", "",
             *(f"- {key.capitalize()}: {one_line(item[key])}" for key in ("severity", "class", "where", "what", "why"))]
    if found:
        lines += [*readable_lines(item, found), f"- Assessment: {assessment_line(item, found)}"]
    return "\n".join(lines) + "\n"


CLASS_STOP_OPTIONS = ("Options: 1. Close the class at the same point or at another point, with a "
                      "named cost. 2. Accept the residual: name what still gets through and its "
                      "cost. 3. Drop the check.")


def class_stop_section(labels: dict[str, list[str]], stopped: list[tuple[dict, str]]) -> str:
    """Return the `# Class stop` section: one paragraph per repeated class.

    Each finding comes with its level, which is empty for a finding with no assessment.
    """
    paragraphs = []
    for label in dict.fromkeys(item["class"] for item, _ in stopped):
        members = [(item, found) for item, found in stopped if item["class"] == label]
        lines = [f"Class {label}: earlier ids {', '.join(labels[label])}; "
                 f"current ids {', '.join(one_line(item['id']) for item, _ in members)}.", ""]
        for item, found in members:
            lines.append(one_line(f"- {item['id']}. {item['title']} ({item['severity']}) at {item['where']}. "
                                  f"What: {item['what']} Why: {item['why']}"))
            if found:
                lines += [f"  {line}" for line in readable_lines(item, found)]
        lines += ["", CLASS_STOP_OPTIONS]
        paragraphs.append("\n".join(lines))
    return "# Class stop\n\n" + "\n\n".join(paragraphs) + "\n"


def route_target(report: dict, task: str | None, rnd: int | None) -> tuple[str, str]:
    """Return (fix-round file name, findings-log source) for the report."""
    if task:
        return f"task-{task}-fix-round-{(rnd or 0) + 1}.md", f"Task {task}"
    if report["scope"] == "plan":
        return "plan-fix-round.md", "plan review"
    return "final-fix-round.md", FINAL_REVIEW


def previous_fix_text(workspace: str, task: str | None, rnd: int | None, report: dict) -> str:
    """Return the text of the previous fix-round file, or an empty text when there is none."""
    path = Path(workspace, route_target(report, task, rnd - 1)[0]) if rnd else None
    return path.read_text(encoding="utf-8") if path and path.exists() else ""


def previous_round(fix_text: str) -> tuple[list[str], dict[str, list[str]], list[str]]:
    """Return the finding ids, the ids of each class label and the class-block labels of a fix-round file."""
    ids, labels, class_blocks, current = [], {}, [], None
    for line in fix_text.splitlines():
        match = re.match(r"^## (\S+)\. ", line)
        if match and line == f"## {match.group(1)}. Class {match.group(1)}":
            class_blocks.append(match.group(1))
            labels.setdefault(match.group(1), []).append(match.group(1))
            current = None
        elif match:
            current = match.group(1)
            ids.append(current)
        elif current is not None and line.startswith("- Class: "):
            labels.setdefault(line[len("- Class: "):], []).append(current)
    return ids, labels, class_blocks


def missing_previous_ids(wanted: list[str], stops: dict[str, list[tuple[str, str]]], report: dict) -> list[str]:
    """Return a line for each finding of the previous fix round that the report lacks.

    stops has the title and place of each stopped finding with an assessment, for each class block.
    """
    kept = {item["id"] for item in report["findings"]}
    defects = [f"re-review lacks the finding {fid} of the previous fix round" for fid in wanted if fid not in kept]
    for label, stopped in stops.items():
        given = [title_and_place(item) for item in report["findings"] if item["class"] == label]
        if len(stopped) > 1:
            defects += [f're-review lacks the finding "{title}" of the class stop {label}'
                        for title, _ in (Counter(stopped) - Counter(given)).elements()]
        elif not given:
            defects.append(f"re-review lacks a finding of class {label} for the class block of the previous fix round")
    return defects


def fixed_findings(findings: list[dict], source: str, fix_text: str,
                   log_text: str) -> tuple[list[tuple[dict, dict]], list[str]]:
    """Return each fixed security finding of a re-review with its assessment, and a defect for each unclear one."""
    found, defects = [], []
    for index, item in enumerate(findings, 1):
        if item["kind"] != "security" or item["state"] != "addressed":
            continue
        known = known_assessment(item, source, fix_text, log_text)
        if known:
            found.append((item, known))
        elif stopped_assessments(log_text, item["class"], source):
            defects.append(f"finding {index} of class {item['class']} needs the title and the place of the class stop")
    return found, defects


class LogRow(NamedTuple):
    """A finding for the log; with only_replaces it changes its open entry and never adds one."""

    item: dict
    status: str | None = None
    earlier: list[str] | None = None
    options: list[str] | None = None
    extra: dict[str, str] | None = None
    only_replaces: bool = False
    refused: bool = False

    def entry(self, number: int, source: str) -> str:
        answers = self.options
        if self.earlier and self.status == OPEN_AFTER_CAP:
            answers = [CLOSE_CLASS if answer == FIX else answer for answer in answers or [FIX, ACCEPT_GAP]]
        return log_entry(number, self.item, source, self.status, self.earlier, answers, self.extra)

    def new_entry(self, number: int, source: str, text: str) -> str:
        """Return the entry for the end of the log text; a finding names the entry that the stage answered before."""
        entry = self.entry(number, source)
        followed = followed_entry(text, self.item, source) if self.status != OWNER_QUESTION else None
        return f"{entry}- {FOLLOWS}: {followed}\n" if followed else entry


class Facts(NamedTuple):
    """What the project says about a security finding; no_model tells why there is no model."""

    model: Model | None
    no_model: str
    debt_list: str


class Routed(NamedTuple):
    """The rows of the log, the blocks of the fix round and the findings of a class stop with their levels."""

    rows: list[LogRow]
    fixes: list[str]
    stopped: list[tuple[dict, str]]


def question_row(decision: dict) -> LogRow:
    item = {"title": decision["question"], "where": decision["where"], "what": decision["question"],
            "why": "the review needs the answer of the owner",
            "fix_cost": "one more fix and a review before the merge",
            "severity": "important", "class": "owner-question"}
    return LogRow(item, OWNER_QUESTION, options=decision["options"])


def write_rows(log: Path, source: str, rows: list[LogRow], shared: set[tuple[str, str]]) -> int:
    """Write the rows into the log, and return the number of new entries.

    A row with an assessment replaces the judgement of its open entry, and one entry takes at most one row; a class
    stop leaves that entry to the next review. Then each other row is added when the log lacks it: a row is known by
    its title and place, and a row with an assessment also by its judgement; for a refused row an entry with an answer
    does not count. shared has each title and place that several findings of the report have.
    """
    with log_lock(log):
        before, highest, seen = read_log(str(log))
        text, others = replace_judgements(before, source, rows, shared)
        judged = assessed_entries(text)
        unanswered = assessed_entries("".join(
            entry for entry in split_entries(text)[1:] if not has_answer(entry_values(entry))))
        entries: list[str] = []
        for row in others:
            entry = row.new_entry(highest + len(entries) + 1, source, text)
            judgement = assessed_entries(entry)
            key = title_and_place(row.item)
            known = unanswered if row.refused else judged
            if row.only_replaces or (judgement <= known if judgement else key in seen):
                continue
            seen.add(key)
            judged |= judgement
            unanswered |= judgement
            entries.append(entry)
        changed = with_entries(log, text, entries) if entries else text
        if changed != before:
            write_log(log, changed)
    return len(entries)


def replace_judgements(text: str, source: str, rows: list[LogRow],
                       shared: set[tuple[str, str]]) -> tuple[str, list[LogRow]]:
    """Return the text of the log with the new judgement of each open entry, and the rows that have no open entry."""
    others: list[LogRow] = []
    taken: set[str] = set()
    for row in rows:
        wanted = entry_assessment(row.entry(0, source))
        if row.only_replaces:
            wanted["result"] = "path"  # a fix round takes only a path
        key = title_and_place(row.item)
        asks = row.status in NEEDS_ANSWER
        old = (open_entry(text, key, wanted, asks, key in shared, taken)
               if wanted and row.status != CLASS_STOP else None)
        if old is None:
            others.append(row)
            continue
        taken.add(old.group(1))
        entry = row.entry(int(old.group(1)), source)
        if not leaves_the_merge(old.group(), entry, source):
            text = replace_entry(text, old, entry)
    return text, others


def leaves_the_merge(old: str, new: str, source: str) -> bool:
    """Tell whether the review of one task would take a question away from the final review, for which the merge waits.

    A defect outside the task under review can come from an earlier task of the branch.
    """
    asked = [entry_value(entry, "Asked by") for entry in (old, new)]
    return source != FINAL_REVIEW and asked == [FINAL_REVIEW, MAIN_SESSION]


def load_facts(root: str) -> Facts:
    """Read the threat model and the local list; raise RuntimeError with the install line of a missing package."""
    path = debt_path(Path(marker_root(root)))
    debt_list = path.read_text(encoding="utf-8") if path.is_file() else ""
    try:
        return Facts(load_model(Path(root)), "", debt_list)
    except NoModel as error:
        return Facts(None, no_model_reason(error), debt_list)


def assessed_row(item: dict, found: str, decided: Place, facts: Facts) -> LogRow:
    """Return the log row of a security finding that the fix round does not take."""
    component = item["assessment"]["component"]
    extra = {"Assessment": assessment_line(item, found)}
    if decided.kind == "closed":
        return LogRow(item, decided.status, extra=extra)
    files = {path for path, _, _ in _reports.proof_places(item["where"])}
    recorded = find_recorded(facts.debt_list, component, item["class"], files, found)
    missing = facts.no_model or ", ".join(facts.model.missing(component))
    if decided.reasons:
        extra["Reason"] = "; ".join(decided.reasons)
        extra["Asked by"] = FINAL_REVIEW if item["in_task"] else MAIN_SESSION
    if missing:
        extra["Missing facts"] = missing
    if recorded:
        extra["Recorded before"] = f"{recorded[0]}, cycle {recorded[1]}"
    answers = options(item, facts.model, recorded is not None) if decided.reasons else None
    return LogRow(item, decided.status, options=answers, extra=extra)


def refused_row(item: dict, found: str, because: str, facts: Facts) -> LogRow:
    """Return the log row of a security path whose fix the reviewer refused: the owner gets it, or the debt list."""
    if found not in DANGEROUS:
        return assessed_row(item, found, Place("debt", TECH_DEBT, []), facts)._replace(refused=True)
    sentence = EARLIER_FIX if item.get("state") == "not_addressed" else NO_CODE
    reason = REFUSED_REASON.format(because.rstrip("."), sentence)
    row = assessed_row(item, found, Place("cap", OPEN_AFTER_CAP, [reason]), facts)
    return row._replace(options=[CLOSE_CLASS if answer == FIX else answer for answer in row.options],
                        extra={**row.extra, "Asked by": FINAL_REVIEW}, refused=True)


def with_refusal(row: LogRow, entries: dict[tuple[str, str], dict[str, str]]) -> LogRow | None:
    """Return the row with the lines of its refusal, or None when an entry that counts the finding asks already."""
    if not row.refused:
        return row
    key = title_and_place(row.item)
    values = entries[key]
    kept = ["Refused proposals", "Refused because"]
    if (values["Title"], values.get("Where", "")) == key:
        kept.append("Counts for")
        if "Reason" in row.extra:
            kept.append("Reason")
    elif values.get("Status") in NEEDS_ANSWER:
        return None
    return row._replace(extra={**row.extra, **{name: values[name] for name in kept if name in values}})


def fixed_row(item: dict, known: dict, lines: int, rnd: int) -> LogRow:
    """Return the log row of a finding that the fix round rnd closed with the changed lines."""
    return LogRow(item, FIXED, extra={
        "Assessment": assessment_line({**item, "assessment": known}, known["level"]), "Changed": item["changed"],
        "Lines": str(lines), "Fix round": str(rnd)})


def gone_row(item: dict, known: dict) -> LogRow:
    """Return the log row of a medium or low finding that a fix round closed."""
    return LogRow(item, f"{CLOSED}: gone", only_replaces=True, extra={
        "Assessment": assessment_line({**item, "assessment": {**known, "result": "gone"}}, ""),
        "Changed": item["changed"]})


def outside_finding(item: dict) -> dict | None:
    """Return the part of a finding that lies outside the task, or None when it has none."""
    return {**item, "where": "; ".join(item["outside"]), "in_task": False} if item.get("outside") else None


def shared_places(findings: list[dict]) -> set[tuple[str, str]]:
    """Return each title and place that several findings have, inside or outside the task."""
    parts = [*findings, *filter(None, map(outside_finding, findings))]
    return {key for key, count in Counter(map(title_and_place, parts)).items() if count > 1}


def open_places(findings: list[dict]) -> set[tuple[str, str]]:
    """Return the title and place of each finding, and of each part outside the task, that the report has open."""
    return {title_and_place(part) for part in
            (*filter(_reports.is_open, findings), *filter(None, map(outside_finding, findings)))}


def reopen_entries(log: Path, places: set[tuple[str, str]]) -> str:
    """Let no stage answer about a finding of the places count, and return the new text of the log."""
    with log_lock(log):
        before = read_log(str(log))[0]
        text = reopened(before, places)
        if text != before:
            write_log(log, text)
    return text


def route_findings(report: dict, facts: Facts | None, labels: dict[str, list[str]], rnd: int,
                   waiting: dict[tuple[str, str], str], closed: set[tuple[str, str]]) -> Routed:
    """Give each open finding its place; facts is None when no finding needs an assessment.

    waiting has the reason of the last refusal for each title and place that waits for an answer. closed has the
    title and place of each finding that the owner left undone; a path of the level critical or high stays open there.
    """
    rows, fixes, joins, stopped = [], [], [], []
    for item in report["findings"]:
        outside = outside_finding(item)
        if not _reports.is_open(item):
            rows += [LogRow(outside)] if outside else []
            continue
        earlier = labels.get(item["class"])
        because = waiting.get(title_and_place(item))
        is_undone = title_and_place(item) in closed
        if _reports.needs_assessment(item, report["scope"]):
            found = finding_level(item, facts.model)
            if outside:
                rows.append(assessed_row(outside, found, place(outside, found, rnd), facts))
            if is_undone and not (item["assessment"]["result"] == "path" and found in DANGEROUS):
                continue
            if because is not None and item["assessment"]["result"] == "path":
                rows.append(refused_row(item, found, because, facts))
                continue
            decided = place(item, found, rnd)
            row = assessed_row(item, found, decided, facts)
            if decided.kind == "fix" and rnd == 1 and earlier:
                stopped.append((item, found))
                rows.append(LogRow(item, CLASS_STOP, earlier, extra={"Assessment": assessment_line(item, found)}))
            elif decided.kind == "fix":
                fixes.append(fix_block(item, found))
            elif decided.kind == "join":
                joins.append((fix_block(item, found), row))
            else:
                rows.append(row._replace(earlier=earlier) if decided.kind == "cap" else row)
            continue
        blocking = item["in_task"] is True and item["severity"] in ("critical", "important")
        if outside:
            rows.append(LogRow(outside))
        if because is not None or is_undone:
            continue
        if blocking and rnd == LAST_ROUND:
            rows.append(LogRow(item, OPEN_AFTER_CAP, earlier))
        elif blocking and rnd == 1 and earlier:
            stopped.append((item, ""))
            rows.append(LogRow(item, CLASS_STOP, earlier))
        elif blocking:
            fixes.append(fix_block(item))
        elif item["severity"] == "minor" or item["in_task"] is not True:
            rows.append(LogRow(item))
    if fixes:
        fixes += [block for block, _ in joins]
    else:
        rows += [row for _, row in joins]
    return Routed(rows, fixes, stopped)


def keep_findings(workspace: str, task: str | None, rnd: int, report: dict) -> None:
    """Write the report into the findings file of its review; a plan review has none.

    A task review replaces the file of its round. The final review takes the first number from its round on that
    has no file or already holds this report.
    """
    if report["scope"] == "plan":
        return
    os.makedirs(workspace, exist_ok=True)
    if task:
        path = Path(workspace, f"task-{task}-findings-{rnd}.json")
    else:
        while (path := Path(workspace, f"final-findings-{rnd}.json")).exists() and load_json(path)[0] != report:
            rnd += 1
    replace_json(path, report)


def lost_defects(refused: list[dict], findings: list[dict], model: Model | None) -> list[str]:
    """Return a line for each class of a refused finding that the report lost.

    A finding with the result permitted may leave the report when the profile lacks facts of its component.
    """
    def goes_to_notes(item: dict) -> bool:
        return is_permitted(item) and (model is None or bool(model.missing(str(item["assessment"].get("component")))))

    lost = _reports.lost_findings([item for item in refused if not goes_to_notes(item)], findings)
    names = [f"a finding of the class {item['class']}" if _reports.is_label(item.get("class")) else "a finding"
             for item in lost]
    return [f"{name} of a refused report is missing: keep its id, or list its place in a finding of the same class"
            for name in dict.fromkeys(names)]


def is_permitted(refused: dict) -> bool:
    assessment = refused.get("assessment")
    return isinstance(assessment, dict) and assessment.get("result") == "permitted"


def run_on_files(run: Callable[[argparse.Namespace], int], args: argparse.Namespace) -> int:
    """Run a command; for a file that cannot be read or written, or a missing package, print the cause and return 2."""
    try:
        return run(args)
    except (OSError, UnicodeError, RuntimeError) as error:
        print(f"report.py: {one_line(str(error))}; {RUN_AGAIN}", file=sys.stderr)
        return 2


def cmd_route(args: argparse.Namespace) -> int:
    return run_on_files(route_report, args)


def route_report(args: argparse.Namespace) -> int:
    """Check the report, write its findings to the log and to the fix-round file, and return the exit code."""
    head = resolve("HEAD")
    if args.head is not None and resolve(args.head) != head:
        print(f"stale: the review package ends at {args.head}, HEAD is {head}")
        return STALE_EXIT
    fix_base = commit_before(args.fix_base, head) if args.fix_base is not None else None
    if args.fix_base is not None and fix_base is None:
        print(f"report.py: {NO_BASE.format(args.fix_base)}", file=sys.stderr)
        return 2
    message, report, defects = read_report(args.report)
    if report is not None:
        defects += _reports.validate(report, args.agent_type)
        defects += gate_defects(args.agent)
    workspace = workspace_dir(args.plan) if not defects else None
    if not defects and workspace is None:
        print(f"report.py: {NO_WORKSPACE}", file=sys.stderr)
        return 2
    if not defects:
        root = git("rev-parse", "--show-toplevel").stdout.strip()
        log = log_path(root, args.plan)
        log_text = read_log(str(log))[0]
        fix_name, source = route_target(report, args.task, args.round)
        previous = previous_fix_text(workspace, args.task, args.round, report)
        previous_ids, labels, class_blocks = previous_round(previous)
        stops = {label: [key for key, _ in stopped_assessments(log_text, label, source)] for label in class_blocks}
        defects = missing_previous_ids(previous_ids, stops, report)
        fixed = []
        if report["scope"] == "re-review":
            fixed, unclear = fixed_findings(report["findings"], source, previous, log_text)
            defects += unclear
        facts = None
        refused = _reports.refused_findings(args.agent)
        if (any(_reports.needs_assessment(item, report["scope"]) for item in report["findings"])
                or any(map(is_permitted, refused))):
            try:
                facts = load_facts(root)
            except RuntimeError as error:
                print(f"report.py: {error}", file=sys.stderr)
                return 2
            defects += code_defects(report["findings"], Path(root), facts.model, approved_texts(Path(args.plan)))
        defects += lost_defects(refused, report["findings"], facts.model if facts else None)
    if defects:
        _reports.keep_refused(args.agent, "route", message)
        print("\n".join(f"defect: {d}" for d in defects))
        return 1

    rnd = args.round or 0
    keep_findings(workspace, args.task, rnd, report)
    log_text = reopen_entries(log, open_places(report["findings"]))
    rows, fixes, stopped = route_findings(report, facts, labels, rnd, refused_places(log_text),
                                         closed_places(log_text))
    entries = refused_entries(log_text)
    rows = [kept for row in rows if (kept := with_refusal(row, entries))]
    if fixed:
        lines = fix_lines(fix_base, head)
        rows += [fixed_row(item, known, lines, rnd) if is_dangerous_path(known) else gone_row(item, known)
                 for item, known in fixed]
    if args.task:
        rows += [question_row(decision) for decision in report["decisions_needed"]]
    logged = write_rows(log, source, rows, shared_places(report["findings"]))
    fix_path = None
    if fixes or stopped:
        os.makedirs(workspace, exist_ok=True)
        fix_path = os.path.join(workspace, fix_name)
        sections = [class_stop_section(labels, stopped)] if stopped else []
        sections += fixes
        with open(fix_path, "w", encoding="utf-8") as handle:
            handle.write("\n".join(sections))
        if fix_name == "plan-fix-round.md":
            subprocess.run([sys.executable, os.path.join(TOOLS_DIR, "stage.py"), "step", "fix", "--plan", args.plan],
                           capture_output=True, check=False)
    print(f"logged: {logged}")
    print(f"fix-round: {fix_path or 'none'}")
    if stopped:
        print(f"class-stop: {fix_path}")
    if args.task:
        print(f"owner-questions: {len(report['decisions_needed'])}")
    else:
        print("\n".join(decision_lines(report)))
    return 0


def stopped_classes(fix_text: str) -> dict[str, list[str]]:
    """Return the stopped findings of each class in the `# Class stop` section."""
    classes: dict[str, list[str]] = {}
    current = None
    for line in fix_text.split("\n## ")[0].splitlines():
        match = re.match(r"^Class (\S+): earlier ids", line)
        if match:
            current = classes.setdefault(match.group(1), [])
        elif current is not None and re.match(r"^- \S+\. ", line):
            current.append(line)
    return classes


def rule_source(args: argparse.Namespace) -> str | None:
    if args.task:
        return f"Task {args.task}"
    return {"plan-fix-round.md": "plan review",
            "final-fix-round.md": FINAL_REVIEW}.get(os.path.basename(args.fix_round))


def holds_dangerous_path(text: str, label: str, source: str) -> bool:
    """Tell whether a class stop of the class and the source has a path of the level critical or high."""
    return any(is_dangerous_path(assessment) for _, assessment in stopped_assessments(text, label, source))


def add_ruling_to_log(text: str, label: str, source: str, ruling_lines: str) -> str | None:
    """Return the log text with the ruling added, or None when no class-stop entry matches."""
    chunks = split_entries(text)
    found = False
    for i, chunk in enumerate(chunks):
        if is_stop_of(chunk, label, source):
            chunks[i] = with_lines(chunk, ruling_lines)
            found = True
    return "".join(chunks) if found else None


def given_answer(args: argparse.Namespace) -> tuple[str, str] | None:
    """Return the key of the log line and the text of the answer that the command got, or None when it got none."""
    if args.stage_answer is not None:
        return STAGE_ANSWER, args.stage_answer
    return (OWNER_ANSWER, args.owner_answer) if args.owner_answer is not None else None


def answer_option(key: str) -> str:
    """Return the option of the command line that gives the answer of the log line."""
    return "--" + key.lower().replace(" ", "-")


def cmd_rule(args: argparse.Namespace) -> int:
    source = rule_source(args)
    if source is None:
        print("report.py: --task is needed for this fix-round file", file=sys.stderr)
        return 2
    if not os.path.isfile(args.fix_round):
        print(f"report.py: fix-round file {args.fix_round} does not exist", file=sys.stderr)
        return 2
    with open(args.fix_round, encoding="utf-8") as handle:
        fix_text = handle.read()
    classes = stopped_classes(fix_text)
    if args.cls not in classes:
        print(f"defect: class {args.cls} is not in the class stop of {os.path.basename(args.fix_round)}")
        return 1
    summary, cost = one_line(f"{args.option}: {args.ruling}"), one_line(args.cost)
    root = git("rev-parse", "--show-toplevel").stdout.strip()
    log = log_path(root, args.plan)
    answer = given_answer(args)
    answer_line = f"- {answer[0]}: {one_line(answer[1])}\n" if answer else ""
    lines = f"- Ruling: {summary}\n{answer_line}- Cost if wrong: {cost}\n"
    with log_lock(log):
        if not log.is_file():
            print(f"report.py: findings log {log} does not exist", file=sys.stderr)
            return 2
        text = read_log(str(log))[0]
        if args.option != "close" and holds_dangerous_path(text, args.cls, source):
            print(f"defect: class {args.cls} holds a finding that blocks: use --option close")
            return 1
        new_log = add_ruling_to_log(text, args.cls, source, lines)
        if new_log is None:
            print(f"report.py: no class-stop entry of class {args.cls} and source {source} in {log}",
                  file=sys.stderr)
            return 2
        write_log(log, new_log)
    section = f"# Ruling\n\nClass {args.cls}. {summary} Cost if wrong: {cost}\n"
    if args.option != "accept":
        section += (f"\n## {args.cls}. Class {args.cls}\n\n- Ruling: {summary}\n"
                    f"- Cost if wrong: {cost}\n- Findings:\n"
                    + "".join(f"  {line}\n" for line in classes[args.cls]))
    with open(args.fix_round, "a", encoding="utf-8") as handle:
        handle.write("\n" + section)
    print(f"Ruling: {summary} - cost if wrong: {cost}")
    return 0


class Refused(Exception):
    """Why a command changes no entry of the findings log, and what to do."""


def with_status(entry: str, status: str, *lines: str) -> str:
    """Return the entry with the Status, and the lines below it; a new Status goes below the lines of the program."""
    written = "\n".join([f"- Status: {status}", *lines])
    if entry_value(entry, "Status") is None:
        block = ENTRY.match(entry)
        return replace_entry(entry, block, with_lines(split_entry(block.group())[0], written))
    return re.sub(r"(?m)^- Status: [^\r\n]*", lambda _: written, entry, count=1)


def without_lines(entry: str, keys: tuple[str, ...]) -> str:
    """Return the entry without its lines of the keys; a note below its first empty line stays."""
    end = ENTRY.match(entry).end()
    return re.sub(rf"(?m)^- (?:{'|'.join(keys)}): .*\n?", "", entry[:end]) + entry[end:]


def fixed_entry(entry: str, changed: str, lines: int) -> str:
    """Return the entry with the Status fixed, what the fix changed and its lines; raise Refused without an approval."""
    values = entry_values(entry)
    status = values.get("Status", "none")
    if status != TECH_DEBT and not (status in NEEDS_ANSWER and has_answer(values)):
        raise Refused(f'the entry has the Status "{status}" and no approved fix; name an entry with the Status '
                      f'"{TECH_DEBT}", or a question with a line "- {OWNER_ANSWER}:" or "- {STAGE_ANSWER}:"')
    return with_status(entry, FIXED, f"- Changed: {changed}", f"- Lines: {lines}")


def change_entry(root: str, args: argparse.Namespace, change: Callable[[str], str]) -> None:
    """Replace the entry of the log with what change returns for it, under the lock of the log."""
    log = log_path(root, args.plan)
    with log_lock(log):
        chunks = split_entries(read_log(str(log))[0])
        number = next((i for i, chunk in enumerate(chunks) if chunk.startswith(f"## {args.entry}. ")), None)
        if number is None:
            raise Refused(f"{log} has no entry {args.entry}; name an entry in the form F<n>")
        chunks[number] = change(chunks[number])
        write_log(log, "".join(chunks))


def set_fixed(args: argparse.Namespace) -> None:
    """Write the entry of the log as fixed; raise Refused when that is not possible."""
    changed = one_line(args.changed)
    if not changed:
        raise Refused("--changed is empty; say what the fix changed")
    base = commit_before(args.base, "HEAD")
    if base is None:
        raise Refused(NO_BASE.format(args.base))
    lines = fix_lines(base, "HEAD")
    change_entry(git("rev-parse", "--show-toplevel").stdout.strip(), args,
                 lambda entry: fixed_entry(entry, changed, lines))


def accept_limit(root: Path, component: str, name: str, text: str) -> None:
    """Add the accepted limit to the profile of the checkout; raise Refused when the project cannot take it."""
    try:
        model = load_model(root)
    except NoModel as error:
        raise Refused(f"{no_model_reason(error)}; {RUN_AGAIN}") from error
    except RuntimeError as error:
        raise Refused(str(error)) from error
    if ACCEPT not in options({"assessment": {"component": component}}, model, False):
        raise Refused(f"the project takes no accepted limit for the component {component}; choose another answer")
    path = root / PROFILE_NAME
    with open(path, encoding="utf-8", newline="") as handle:
        old = handle.read()
    try:
        new = add_limit(old, component, name, text)
    except ValueError as error:
        raise Refused(f"{error}; correct --name or --text, or add the limit to {PROFILE_NAME} by hand and run the "
                      "command again") from error
    schema = root / SCHEMA_NAME
    defects = check_profile(parse_profile(new, PROFILE_NAME)[0],
                            load_schema(schema if schema.exists() else HARNESS_SCHEMA)[0])
    if defects:
        raise Refused(f"{defects[0]}; {RUN_AGAIN}")
    mode = path.stat().st_mode
    write_log(path, new)
    path.chmod(mode)


def answer_defect(values: dict[str, str], option: str, by_stage: bool, dangerous: bool) -> str | None:
    """Return why the entry with these values does not take the answer, and what to do; None when it takes it."""
    if OWNER_ANSWER in values:
        return f'the entry has the owner answer "{values[OWNER_ANSWER]}"; name an entry with no answer'
    if by_stage:
        if STAGE_ANSWER in values:
            return f'the entry has the stage answer "{values[STAGE_ANSWER]}"; only --owner-answer replaces it'
        if option == "accept":
            return "only the owner accepts a limit; give --owner-answer, or choose another option"
        if dangerous and option != "fix":
            return "the entry is a path of the level critical or high; use --option fix, or give --owner-answer"
    elif STAGE_ANSWER in values or EARLIER_ANSWER in values:
        return None
    status = values.get("Status", "none")
    if status in ("none", OWNER_QUESTION):
        return (f'the entry has the Status "{status}"; use --option fix, leave or reject' if option in ANSWER_STATUS
                else None)
    if status not in NEEDS_ANSWER:
        return (f'the entry has the Status "{status}"; name an entry with the Status "{SECURITY_QUESTION}", '
                f'"{OPEN_AFTER_CAP}" or "{OWNER_QUESTION}", or with no Status')
    return None


def with_answer(entry: str, option: str, by_stage: bool, answer: str) -> str:
    """Return the entry with the answer in place of an answer of the stage, and with the Status that follows from it."""
    values = entry_values(entry)
    status = values.get("Status")
    line = f"- {STAGE_ANSWER if by_stage else OWNER_ANSWER}: {answer}"
    if option in ANSWER_STATUS:
        status = ANSWER_STATUS[option]
    elif status in (None, OWNER_QUESTION):
        status = STAGE_DECIDED if by_stage else OWNER_DECIDED
    elif option == "fix" and (STAGE_ANSWER in values or status not in NEEDS_ANSWER):
        status = OPEN_AFTER_CAP
    elif status == STAGE_DECIDED:
        status = OWNER_DECIDED
    stale = (STAGE_ANSWER, *(FIX_RECORD if values.get("Status") == FIXED != status else ()))
    return with_status(without_lines(entry, stale), status, line)


def set_answer(args: argparse.Namespace) -> None:
    """Write the answer into the entry of the log; raise Refused when that is not possible."""
    key, text = given_answer(args)
    by_stage, answer = key == STAGE_ANSWER, one_line(text)
    if not answer:
        raise Refused(f"{answer_option(key)} is empty; give the answer")
    if args.option == "accept" and (args.name is None or args.text is None):
        raise Refused("--option accept has no name or no text; give --name and --text")
    root = git("rev-parse", "--show-toplevel").stdout.strip()

    def answered(entry: str) -> str:
        assessment = entry_assessment(entry)
        defect = answer_defect(entry_values(entry), args.option, by_stage, is_dangerous_path(assessment))
        if defect:
            raise Refused(defect)
        if args.option == "accept":
            accept_limit(Path(root), str(assessment.get("component", NO_COMPONENT)), args.name, args.text)
        return with_answer(entry, args.option, by_stage, answer)

    change_entry(root, args, answered)


def owner_kept_closed(root: str, plan: str, path: str) -> bool:
    """Tell whether the owner chose in the final review of the plan to keep the file closed."""
    state, _ = load_json(Path(marker_root(root), ".superpowers", "stages", Path(plan).stem, "final-review.json"))
    answers = state.get("answers", []) if isinstance(state, dict) else []
    record = find_answer(answers, file_matter(path), None)
    return record is not None and (record["by"], record["label"]) == ("owner", KEEP_CLOSED)


def refuse_dangerous(text: str, name: str) -> None:
    """Raise Refused when the block or the entry has a path of the level critical or high."""
    if is_dangerous_path(entry_assessment(text)):
        raise Refused(f"{name} is a path of the level critical or high, which cannot stay undone; fix it, or end the "
                      "stage with blocked")


def final_finding(workspace: Path, fid: str) -> dict:
    """Return the finding of a block of final-fix-round.md from the newest findings file of the final review."""
    fix_text = (workspace / "final-fix-round.md").read_text(encoding="utf-8")
    block = next((block for block in blocks(fix_text) if block.label == fid), None)
    if block is None:
        raise Refused(f"final-fix-round.md has no finding {fid}; name its entry of the findings log with --entry")
    refuse_dangerous(block.text, fid)
    newest = max(workspace.glob("final-findings-*.json"), key=lambda path: int(path.stem.rpartition("-")[2]))
    values = entry_values(block.text)
    for item in load_json(newest)[0]["findings"]:
        if item["id"] == fid and title_and_place(item) == (values["Title"], values.get("Where")):
            return item
    raise Refused(f"{newest.name} has another finding {fid} than final-fix-round.md; name its entry of the findings "
                  "log with --entry")


def set_kept_closed(args: argparse.Namespace) -> None:
    """Record that a finding or an entry stays undone because the owner kept the file closed; raise Refused if not."""
    root = repo_root()
    try:
        path = request_rel(root, args.path)
    except ValueError as error:
        raise Refused(f"--path: {error}") from error
    if not owner_kept_closed(root, args.plan, path):
        raise Refused(f"no answer of the owner keeps {shown_path(path)} closed; ask with the id {file_matter(path)}")
    reason = f"{OWNER_KEPT}{shown_path(path)} closed"

    def kept(entry: str) -> str:
        refuse_dangerous(entry, args.entry)
        return with_status(without_lines(entry, ("Reason",)), STOP_ACCEPTED, f"- Reason: {reason}")

    if args.entry is not None:
        change_entry(root, args, kept)
        return
    item = final_finding(proposal_folders(args.plan)[0], args.finding)
    log = log_path(root, args.plan)
    with log_lock(log):
        text, highest, _ = read_log(str(log))
        if title_and_place(item) not in closed_places(text):
            entry = log_entry(highest + 1, item, FINAL_REVIEW, STOP_ACCEPTED, extra={"Reason": reason})
            write_log(log, with_entries(log, text, [entry]))


def run_change(change: Callable[[argparse.Namespace], None], args: argparse.Namespace) -> int:
    """Run a command that changes one entry of the log; print why it is refused, and return the exit code."""
    try:
        change(args)
    except Refused as error:
        cause = str(error)
    except (OSError, UnicodeError) as error:
        cause = f"{error}; {RUN_AGAIN}"
    else:
        return 0
    print(f"report.py: {one_line(cause)}", file=sys.stderr)
    return 1


def cmd_fixed(args: argparse.Namespace) -> int:
    return run_change(set_fixed, args)


def cmd_answer(args: argparse.Namespace) -> int:
    return run_change(set_answer, args)


def cmd_keep_closed(args: argparse.Namespace) -> int:
    return run_change(set_kept_closed, args)


def cmd_record_debt(args: argparse.Namespace) -> int:
    root = git("rev-parse", "--show-toplevel").stdout.strip()
    log = log_path(root, args.plan)
    main_root = Path(marker_root(root))
    path = debt_path(main_root)
    count = 0
    try:
        if log.is_file():
            log_text = read_log(str(log))[0]
            keep_out_of_git(main_root)
            count = record(log_text, log.stem, date.today().isoformat(), path, args.unanswered)
    except NotIgnored as error:
        cause = str(error)
    except (OSError, UnicodeError) as error:
        cause = f"cannot write {path}: {error}"
    else:
        print(f"recorded: {count}\nlist: {path}")
        return 0
    print(f"report.py: the local list was not written: {one_line(cause)}. The findings are only in {log}.",
          file=sys.stderr)
    return 1


def cmd_proposal(args: argparse.Namespace) -> int:
    return run_on_files(args.step, args)


def proposal_folders(plan: str) -> tuple[Path, Path]:
    """Return the workspace of the plan and the root of the checkout."""
    workspace = workspace_dir(plan)
    if workspace is None:
        raise FileNotFoundError(NO_WORKSPACE)
    return Path(workspace), Path(git("rev-parse", "--show-toplevel").stdout.strip())


def final_step(args: argparse.Namespace, rnd: Round, step: str) -> None:
    final_line(args, rnd, step_line(FINAL_REVIEW.capitalize(), rnd.number, step, next_try(rnd)))


def final_line(args: argparse.Namespace, rnd: Round, line: str) -> None:
    """Write the line of a final round into the ledger; the driver writes the ledger of a task."""
    if not args.task:
        append_lines(rnd.workspace / "progress.md", [line])


def is_refused_stop(entry: str, refused: RefusedFix, source: str) -> bool:
    """Tell whether the entry is a class stop of a finding that the refused class counts."""
    values = entry_values(entry)
    places = [title_and_place(refused.finding), *refused.counts_for]
    return (refused.block.is_class and is_stop_of(entry, refused.block.label, source)
            and (values["Title"], values.get("Where", "")) in places)


def refusal_row(refused: RefusedFix, facts: Facts | None, stops: list[str]) -> LogRow:
    """Return the log row of a finding after its last redo; stops has the class-stop entries of its class."""
    item = refused.finding
    if "assessment" in item:
        row = refused_row(item, finding_level(item, facts.model), refused.reason, facts)
    else:
        row = LogRow(item, OPEN_AFTER_CAP, options=[CLOSE_CLASS, DEFER, ACCEPT_GAP], extra={}, refused=True)
    lines = {"Refused proposals": str(MAX_PROPOSALS), "Refused because": refused.reason}
    if refused.counts_for:
        lines["Counts for"] = json.dumps(refused.counts_for, ensure_ascii=False)
    earlier = entry_value(stops[-1], "Earlier ids") if stops else None
    return row._replace(earlier=[earlier] if earlier else None, extra={**row.extra, **lines})


def put_refusal(log: Path, source: str, row: LogRow) -> None:
    """Write the row of a refused finding with no assessment; an entry with an answer stays."""
    wanted = entry_values(row.entry(0, source))

    def is_same(entry: str) -> bool:
        values = entry_values(entry)
        return ("Refused proposals" in values and not has_answer(values)
                and all(values.get(key) == wanted.get(key) for key in SAME_REFUSAL))

    with log_lock(log):
        before, highest, _ = read_log(str(log))
        same = next((block for block in ENTRY.finditer(before) if is_same(block.group())), None)
        if same:
            text = replace_entry(before, same, row.entry(int(same.group(1)), source))
        else:
            text = with_entries(log, before, [row.new_entry(highest + 1, source, before)])
        write_log(log, text)


def log_refusals(args: argparse.Namespace, rnd: Round, root: Path, refusals: list[RefusedFix]) -> None:
    """Write an entry for each refused finding, and mark the class stops of a refused class."""
    log = log_path(root, args.plan)
    source = f"Task {args.task}" if args.task else FINAL_REVIEW
    facts = load_facts(str(root)) if any("assessment" in refused.finding for refused in refusals) else None
    entries = split_entries(read_log(str(log))[0])
    rows = [refusal_row(refused, facts, [entry for entry in entries if is_refused_stop(entry, refused, source)])
            for refused in refusals]
    write_rows(log, source, [row for row in rows if "assessment" in row.item], shared_places(reviewed_findings(rnd)))
    for row in rows:
        if "assessment" not in row.item:
            put_refusal(log, source, row)
    with log_lock(log):
        text = read_log(str(log))[0]
        marked = "".join(
            with_lines(entry, f"- Refused proposals: {MAX_PROPOSALS}\n")
            if entry_value(entry, "Refused proposals") is None
            and any(is_refused_stop(entry, refused, source) for refused in refusals) else entry
            for entry in split_entries(text))
        if marked != text:
            write_log(log, marked)


def last_step(args: argparse.Namespace, rnd: Round, root: Path) -> Outcome:
    """Write the result of a round with no open block, first into the log; it can run again after a stop."""
    outcome = round_outcome(rnd)
    if outcome.open:
        final_step(args, rnd, DESCRIBE_STEP)
        return outcome
    log_refusals(args, rnd, root, outcome.unsettled)
    settle_round(rnd)
    if outcome.refused:
        final_line(args, rnd, refused_line(FINAL_REVIEW.capitalize(), outcome.refused))
    return outcome


def proposal_start(args: argparse.Namespace) -> int:
    workspace, root = proposal_folders(args.plan)
    rnd = start_round(workspace, args.task, args.round, root)
    outcome = last_step(args, rnd, root)
    print(f"round: {rnd.number}\ntry: {next_try(rnd)}\nopen: {outcome.open}")
    if not outcome.open:
        print(f"accepted: {outcome.accepted}\nrefused: {outcome.refused}")
    return 0


def proposal_report_defects(rnd: Round, report: dict) -> list[str]:
    status = report.get("status")
    if status == "done_with_concerns":
        return [CONCERNS]
    if status == "done" and "proposals" not in report:
        return [NO_PROPOSALS]
    return _reports.validate(report, "implementer") or (
        proposal_defects(rnd, report["proposals"]) if status == "done" else [])


def proposal_brief(rnd: Round, args: argparse.Namespace) -> str:
    """Return the text of the task brief, or the paths of the plan and of its spec for the final review."""
    if args.task:
        return (rnd.workspace / f"task-{args.task}-brief.md").read_text(encoding="utf-8")
    spec = SPEC_LINE.search(Path(args.plan).read_text(encoding="utf-8")).group(1)
    return f"Plan: `{args.plan}`\nSpec: `{spec}`"


def proposal_check(args: argparse.Namespace) -> int:
    """Check the proposals of a report and write the package of the reviewer; return the exit code."""
    workspace, root = proposal_folders(args.plan)
    rnd = round_of(workspace, args.task, args.round)
    if not start_file(rnd).is_file():
        print(f"report.py: round {args.round} has no start; run report.py proposal start first", file=sys.stderr)
        return 2
    _, report, defects = read_report(args.report)
    if report is not None:
        defects += proposal_report_defects(rnd, report)
    asks = report is not None and report.get("status") in ASKING
    protected: list[str] = []
    if asks and args.agent is not None and not args.task and not defects:
        try:
            protected = protected_lines(report, args.agent, os.path.realpath(root))
        except ValueError as error:
            defects.append(f"focus_requests: {error}")
    changes, new_files = ([], []) if asks else repository_changes(rnd, root)
    defects += changes
    if defects:
        print("\n".join(f"defect: {defect}" for defect in defects))
        return 1
    if asks:
        print("\n".join(["package: none", *protected, *decision_lines(report)]))
        return 0
    package = write_package(rnd, report, new_files, proposal_brief(rnd, args))
    final_step(args, rnd, CHECK_STEP)
    print(f"package: {package}")
    return 0


def proposal_answer(args: argparse.Namespace) -> int:
    """Save the answers of a report, finish the round after its last answer, and return the exit code."""
    workspace, root = proposal_folders(args.plan)
    rnd = round_of(workspace, args.task, args.round)
    if not is_current(rnd):
        print(f"report.py: a newer review ended round {args.round}; run report.py proposal start first",
              file=sys.stderr)
        return 2
    if args.saved:
        if not has_answers(rnd):
            print(f"report.py: round {args.round} has no saved answers for its newest package; give the report",
                  file=sys.stderr)
            return 2
    else:
        _, report, defects = read_report(args.report)
        if report is not None:
            defects += _reports.validate(report, "proposal-reviewer") or answer_defects(rnd, report)
        if defects:
            print("\n".join(f"defect: {defect}" for defect in defects))
            return 1
        if report["verdict"] == "blocked":
            print(f"blocked: {one_line(report['notes'])}")
            return 0
        save_answers(rnd, report)
    outcome = last_step(args, rnd, root)
    print(f"open: {outcome.open}\naccepted: {outcome.accepted}\nrefused: {outcome.refused}\n"
          f"reasons: {answers_file(rnd, next_try(rnd) - 1)}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="report.py")
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check")
    check.add_argument("report")
    check.add_argument("--agent", required=True)
    check.add_argument("--agent-type", required=True)
    check.add_argument("--base", required=True)
    check.add_argument("--plan")
    check.add_argument("--task")
    check.add_argument("--fix-round")
    check.add_argument("--red", action="store_true")
    check.add_argument("--widened", action="append", default=[])
    check.set_defaults(run=cmd_check)
    route = commands.add_parser("route")
    route.add_argument("report")
    route.add_argument("--agent", required=True)
    route.add_argument("--agent-type", required=True)
    route.add_argument("--plan", required=True)
    route.add_argument("--head")
    route.add_argument("--fix-base")
    route.add_argument("--task")
    route.add_argument("--round", type=int, choices=(0, 1, 2))
    route.set_defaults(run=cmd_route)
    rule = commands.add_parser("rule")
    rule.add_argument("fix_round")
    rule.add_argument("--class", dest="cls", required=True)
    rule.add_argument("--option", required=True, choices=("close", "accept", "drop"))
    rule.add_argument("--ruling", required=True)
    rule.add_argument("--cost", required=True)
    rule.add_argument("--plan", required=True)
    rule.add_argument("--task")
    who = rule.add_mutually_exclusive_group()
    who.add_argument("--owner-answer")
    who.add_argument("--stage-answer")
    rule.set_defaults(run=cmd_rule)
    fixed = commands.add_parser("fixed")
    fixed.add_argument("--plan", required=True)
    fixed.add_argument("--entry", required=True)
    fixed.add_argument("--base", required=True)
    fixed.add_argument("--changed", required=True)
    fixed.set_defaults(run=cmd_fixed)
    answer = commands.add_parser("answer")
    answer.add_argument("--plan", required=True)
    answer.add_argument("--entry", required=True)
    answer.add_argument("--option", required=True, choices=("fix", "record", "accept", "reject", "leave"))
    who = answer.add_mutually_exclusive_group(required=True)
    who.add_argument("--owner-answer")
    who.add_argument("--stage-answer")
    answer.add_argument("--name")
    answer.add_argument("--text")
    answer.set_defaults(run=cmd_answer)
    keep_closed = commands.add_parser("keep-closed")
    keep_closed.add_argument("--plan", required=True)
    keep_closed.add_argument("--path", required=True)
    target = keep_closed.add_mutually_exclusive_group(required=True)
    target.add_argument("--finding")
    target.add_argument("--entry")
    keep_closed.set_defaults(run=cmd_keep_closed)
    record_debt = commands.add_parser("record-debt")
    record_debt.add_argument("--plan", required=True)
    record_debt.add_argument("--unanswered", action="store_true")
    record_debt.set_defaults(run=cmd_record_debt)
    steps = commands.add_parser("proposal").add_subparsers(dest="step_name", required=True)
    start = steps.add_parser("start")
    start.set_defaults(step=proposal_start)
    checked = steps.add_parser("check")
    checked.add_argument("report")
    checked.add_argument("--agent")
    checked.set_defaults(step=proposal_check)
    answered = steps.add_parser("answer")
    source = answered.add_mutually_exclusive_group(required=True)
    source.add_argument("report", nargs="?")
    source.add_argument("--saved", action="store_true")
    answered.set_defaults(step=proposal_answer)
    for step in (start, checked, answered):
        step.add_argument("--plan", required=True)
        step.add_argument("--round", type=int, required=True)
        step.add_argument("--task")
        step.set_defaults(run=cmd_proposal)
    return parser


def main(argv: list[str]) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exit_:
        return int(exit_.code or 0)
    if args.command == "check" and bool(args.plan) != bool(args.task):
        print("report.py: --plan and --task go together", file=sys.stderr)
        return 2
    if args.command == "check" and args.red and not args.plan:
        print("report.py: --red needs --plan and --task", file=sys.stderr)
        return 2
    if args.command == "route" and args.task is not None and args.round is None:
        print("report.py: --task needs --round", file=sys.stderr)
        return 2
    if args.command == "route" and args.head is None and args.agent_type != "plan-reviewer":
        print(f"report.py: --agent-type {args.agent_type} needs --head <commit>", file=sys.stderr)
        return 2
    if args.command == "route" and args.fix_base is None and args.agent_type == "re-reviewer":
        print("report.py: --agent-type re-reviewer needs --fix-base <commit>", file=sys.stderr)
        return 2
    if args.command == "rule":
        given = given_answer(args)
        if args.option == "drop" and given is None:
            print("report.py: --option drop needs --owner-answer or --stage-answer", file=sys.stderr)
            return 2
        if given and (not given[1].strip() or "\n" in given[1] or "\r" in given[1]):
            print(f"report.py: {answer_option(given[0])} must be one line of text", file=sys.stderr)
            return 2
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
