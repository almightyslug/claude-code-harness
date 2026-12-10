#!/usr/bin/env python3
"""Check a sub-agent report against the repository.

Usage:
  report.py check <report.json> --agent <id> --agent-type <type> --base <sha> [--plan <plan> --task <N> [--red]] [--fix-round <file>]
  report.py route <report.json> --agent <id> --agent-type <type> --plan <plan> [--task <N>] [--round <R>]
  report.py todo --plan <plan>
  report.py rule <fix-round file> --class <label> --option close|accept|drop --ruling <text> --cost <text> --plan <plan> [--task <N>] [--owner-answer <label>]

check prints one "defect:" or "warning:" line per finding, then the decisions the report asks for.
route writes reviewer findings to the findings log and to a fix-round file.
todo copies the Minor entries of the findings log to the "Minor findings" section of the repository to-do file.
rule records the orchestrator's ruling on a class stop in the fix-round file and the findings log.
drop needs --owner-answer, the option label that the owner chose.
check --fix-round demands one fixes item per block of the fix-round file.
check --red runs each Run: command before an Expected: FAIL line of the task at the base, with the test files of
HEAD, and prints a "red:" line when it fails or a defect when it passes or cannot run.
Exit 0: no defect. Exit 1: at least one defect. Exit 2: usage error.
"""
from __future__ import annotations

import argparse
import glob
import os
import re
import signal
import subprocess
import sys
import tempfile

TOOLS_DIR = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.join(TOOLS_DIR, "..", "hooks"))
import _reports  # noqa: E402
from _paths import entry_matches  # noqa: E402

COMPLETED = ("done", "done_with_concerns")
RED_TIMEOUT = 600
TASK_HEADING = re.compile(r"^#+[ \t]+Task[ \t]+([0-9]+)")
RUN_LINE = re.compile(r"^Run:\s*`([^`]+)`")
TEST_LINE = re.compile(r"^-\s+Test:\s*(.*)$")
BACKTICKED = re.compile(r"`([^`]+)`")
TEST_PATH = re.compile(r"(^|/)(tests?|__tests__|spec)/|(^|/)test_[^/]*$|_test\.[^/.]+$|\.(test|spec)\.[^/]+$")
NOT_RUN = "defect: the red check did not run: "
HOME_CLAUDE = "~/.claude/"


def git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], capture_output=True, text=True)


def resolve(rev: str) -> str | None:
    res = git("rev-parse", "--verify", "--quiet", rev + "^{commit}")
    return res.stdout.strip() if res.returncode == 0 else None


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
    return ["Decisions:"] + [f"- {item['question']} ({item['where']}): " + " | ".join(item["options"])
                            for item in items]


def check_against_git(report: dict, args: argparse.Namespace) -> tuple[list[str], list[str]]:
    base = resolve(args.base)
    if base is None:
        return [f"base {args.base} does not exist"], []
    defects, warnings = [], []
    if resolve(str(report.get("base"))) != base:
        defects.append(f"report base {report.get('base')} differs from {args.base}")
    if report.get("status") in COMPLETED:
        changed = git("diff", "--name-only", base + "..HEAD").stdout.split()
        allowed = task_files(args.plan, args.task) if args.plan else None
        if args.plan and allowed is None:
            defects.append(f"task {args.task} is not in {args.plan}")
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


def cmd_check(args: argparse.Namespace) -> int:
    if args.fix_round and not os.path.isfile(args.fix_round):
        print(f"report.py: fix-round file {args.fix_round} does not exist", file=sys.stderr)
        return 2
    with open(args.report, encoding="utf-8") as handle:
        message = handle.read()
    report, defects = _reports.parse_report(message)
    defects += [f"injection marker: {label}" for label in _reports.markers(message, report)]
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
            decisions = decision_lines(report)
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


ENTRY_HEADING = re.compile(r"^## F(\d+)\. (.*)$")


def read_log(path: str) -> tuple[str, int, set[tuple[str, str]]]:
    text = open(path, encoding="utf-8").read() if os.path.exists(path) else ""
    highest, seen, title = 0, set(), None
    for line in text.splitlines():
        match = ENTRY_HEADING.match(line)
        if match:
            highest, title = max(highest, int(match.group(1))), match.group(2)
        elif title is not None and line.startswith("- Where: "):
            seen.add((title, line[len("- Where: "):]))
            title = None
    return text, highest, seen


def log_entry(number: int, item: dict, source: str, status: str | None = None,
              earlier: list[str] | None = None) -> str:
    lines = [f"## F{number}. {item['title']}", "",
             f"- Where: {item['where']}",
             f"- What is wrong: {item['what']}",
             f"- Risk: {item['why']}",
             f"- Cost: {item['fix_cost']}",
             f"- Source: {source} ({item['severity']})",
             f"- Class: {item['class']}"]
    if status:
        lines.append(f"- Status: {status}")
    if earlier:
        lines.append(f"- Earlier ids: {', '.join(earlier)}")
    return "\n".join(lines) + "\n"


def fix_block(item: dict) -> str:
    return (f"## {item['id']}. {item['title']}\n\n- Severity: {item['severity']}\n"
            f"- Class: {item['class']}\n"
            f"- Where: {item['where']}\n- What: {item['what']}\n- Why: {item['why']}\n")


CLASS_STOP_OPTIONS = ("Options: 1. Close the class at the same point or at another point, with a "
                      "named cost. 2. Accept the residual: name what still gets through and its "
                      "cost. 3. Drop the check.")


def class_stop_section(labels: dict[str, list[str]], stopped: list[dict]) -> str:
    """Return the `# Class stop` section: one paragraph per repeated class."""
    paragraphs = []
    for label in dict.fromkeys(item["class"] for item in stopped):
        members = [item for item in stopped if item["class"] == label]
        lines = [f"Class {label}: earlier ids {', '.join(labels[label])}; "
                 f"current ids {', '.join(item['id'] for item in members)}.", ""]
        for item in members:
            lines.append(f"- {item['id']}. {item['title']} ({item['severity']}) at {item['where']}. "
                         f"What: {item['what']} Why: {item['why']}")
        lines += ["", CLASS_STOP_OPTIONS]
        paragraphs.append("\n".join(lines))
    return "# Class stop\n\n" + "\n\n".join(paragraphs) + "\n"


def route_target(report: dict, task: str | None, rnd: int | None) -> tuple[str, str]:
    """Return (fix-round file name, findings-log source) for the report."""
    if task:
        return f"task-{task}-fix-round-{(rnd or 0) + 1}.md", f"Task {task}"
    if report["scope"] == "plan":
        return "plan-fix-round.md", "plan review"
    return "final-fix-round.md", "final review"


def previous_round(workspace: str, task: str | None, rnd: int | None,
                   report: dict) -> tuple[list[str], dict[str, list[str]], list[str]]:
    """Return the finding ids, the ids of each class label and the class-block labels of the previous fix-round file."""
    if not rnd:
        return [], {}, []
    path = os.path.join(workspace, route_target(report, task, rnd - 1)[0])
    if not os.path.exists(path):
        return [], {}, []
    ids, labels, class_blocks, current = [], {}, [], None
    for line in open(path, encoding="utf-8").read().splitlines():
        match = re.match(r"^## (\S+)\. ", line)
        if match and line == f"## {match.group(1)}. Class {match.group(1)}":
            class_blocks.append(match.group(1))
            current = None
        elif match:
            current = match.group(1)
            ids.append(current)
        elif current is not None and line.startswith("- Class: "):
            labels.setdefault(line[len("- Class: "):], []).append(current)
    return ids, labels, class_blocks


def missing_previous_ids(wanted: list[str], class_blocks: list[str], report: dict) -> list[str]:
    kept = {item["id"] for item in report["findings"]}
    classes = {item["class"] for item in report["findings"]}
    return ([f"re-review lacks the finding {fid} of the previous fix round" for fid in wanted
             if fid not in kept]
            + [f"re-review lacks a finding of class {label} for the class block of the previous fix round"
               for label in class_blocks if label not in classes])


def cmd_route(args: argparse.Namespace) -> int:
    with open(args.report, encoding="utf-8") as handle:
        message = handle.read()
    report, defects = _reports.parse_report(message)
    defects += [f"injection marker: {label}" for label in _reports.markers(message, report)]
    if report is not None:
        defects += _reports.validate(report, args.agent_type)
        defects += gate_defects(args.agent)
    workspace = workspace_dir(args.plan) if not defects else None
    if not defects and workspace is None:
        print("report.py: no workspace for the plan (sdd-workspace failed)", file=sys.stderr)
        return 2
    if not defects:
        previous_ids, labels, class_blocks = previous_round(workspace, args.task, args.round, report)
        defects = missing_previous_ids(previous_ids, class_blocks, report)
    if defects:
        print("\n".join(f"defect: {d}" for d in defects))
        return 1

    fix_name, source = route_target(report, args.task, args.round)
    capped = args.round == 2
    root = git("rev-parse", "--show-toplevel").stdout.strip()
    log_path = os.path.join(root, "docs", "superpowers", "findings",
                            re.sub(r"\.md$", "", os.path.basename(args.plan)) + ".md")
    text, highest, seen = read_log(log_path)
    entries, fixes, stopped = [], [], []

    def log(item: dict, status: str | None = None, earlier: list[str] | None = None) -> None:
        key = (item["title"], item["where"])
        if key not in seen:
            seen.add(key)
            entries.append(log_entry(highest + len(entries) + 1, item, source, status, earlier))

    for item in report["findings"]:
        blocking = (item["in_task"] is True and item["severity"] in ("critical", "important")
                    and _reports.is_open(item))
        if item.get("outside"):
            log({**item, "where": "; ".join(item["outside"]), "in_task": False})
        if blocking and capped:
            log(item, "open after cap", labels.get(item["class"]))
        elif blocking and args.round == 1 and item["class"] in labels:
            stopped.append(item)
            log(item, "class stop", labels[item["class"]])
        elif blocking:
            fixes.append(item)
        elif item["severity"] == "minor" or item["in_task"] is not True:
            log(item)
    if entries:
        os.makedirs(os.path.dirname(log_path), exist_ok=True)
        head = text if text else "# Findings log: " + os.path.basename(log_path)[:-3] + "\n"
        with open(log_path, "w", encoding="utf-8") as handle:
            handle.write(head.rstrip("\n") + "\n\n" + "\n".join(entries))
    fix_path = None
    if fixes or stopped:
        os.makedirs(workspace, exist_ok=True)
        fix_path = os.path.join(workspace, fix_name)
        sections = [class_stop_section(labels, stopped)] if stopped else []
        sections += [fix_block(item) for item in fixes]
        with open(fix_path, "w", encoding="utf-8") as handle:
            handle.write("\n".join(sections))
        if fix_name == "plan-fix-round.md":
            subprocess.run([sys.executable, os.path.join(TOOLS_DIR, "stage.py"), "step", "fix", "--plan", args.plan],
                           capture_output=True, check=False)
    print(f"logged: {len(entries)}")
    print(f"fix-round: {fix_path or 'none'}")
    if stopped:
        print(f"class-stop: {fix_path}")
    print("\n".join(decision_lines(report)))
    return 0


MINOR_SECTION = "## Minor findings"
ITEM_GAP = "\0"


def minor_items(log_text: str, plan_name: str) -> list[str]:
    """Return one to-do item per Minor entry of the findings log text. A NUL marks the part that may differ."""
    items = []
    for chunk in re.split(r"(?m)^(?=## F\d+\. )", log_text):
        head = ENTRY_HEADING.match(chunk.split("\n", 1)[0])
        source = re.search(r"(?m)^- Source: (?!plan review).*\(minor\)$", chunk)
        fields = re.search(r"(?s)^- Where: (.*?)\n- What is wrong: (.*?)\n- Risk: ", chunk, re.M)
        if not (head and source and fields):
            continue
        where, what = (" ".join(fields.group(i).split()) for i in (1, 2))
        what = what if what.endswith(".") else what + "."
        where = where[:-1] if where.endswith(".") else where
        items.append(f"- {head.group(2)} ({plan_name}): {ITEM_GAP}{what} Where: {where}.")
    return items


def portable(text: str, root: str) -> str:
    """Return the text with paths under the repository made relative and paths under the home folder after ~/."""
    text = text.replace(root.rstrip("/") + "/", "")
    home = os.path.expanduser("~").rstrip("/")
    return text.replace(home + "/", "~/") if home else text


def same_item(item: str, line: str) -> bool:
    prefix, rest = item.split(ITEM_GAP)
    suffix = " Where: " + rest.split(" Where: ")[-1]
    return line.startswith(prefix) and line.endswith(suffix)


def add_to_minor_section(lines: list[str], new_items: list[str]) -> list[str]:
    """Return the lines with the items at the end of the Minor findings section."""
    if MINOR_SECTION not in lines:
        while lines and not lines[-1].strip():
            lines.pop()
        return lines + ([""] if lines else []) + [MINOR_SECTION, ""] + new_items
    start = lines.index(MINOR_SECTION)
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("#")), len(lines))
    last = end
    while last > start + 1 and not lines[last - 1].strip():
        last -= 1
    gap = [""] if last == start + 1 else []
    trailer = [""] if end < len(lines) else []
    return lines[:last] + gap + new_items + trailer + lines[end:]


def cmd_todo(args: argparse.Namespace) -> int:
    root = git("rev-parse", "--show-toplevel").stdout.strip()
    plan_name = re.sub(r"\.md$", "", os.path.basename(args.plan))
    log_path = os.path.join(root, "docs", "superpowers", "findings", plan_name + ".md")
    try:
        log_text = open(log_path, encoding="utf-8").read() if os.path.exists(log_path) else ""
    except OSError as error:
        print(f"report.py: cannot read the findings log {log_path}: {error.strerror}", file=sys.stderr)
        return 1
    minor = [portable(item, root) for item in minor_items(log_text, plan_name)]
    todo_path = os.path.join(root, "TODO.md")
    todo_text = open(todo_path, encoding="utf-8").read() if os.path.exists(todo_path) else "# TODO\n"
    lines = todo_text.splitlines()
    new_items: list[str] = []
    for item in minor:
        if not any(same_item(item, line) for line in lines + new_items):
            new_items.append(item.replace(ITEM_GAP, ""))
    if new_items:
        with open(todo_path, "w", encoding="utf-8") as handle:
            handle.write("\n".join(add_to_minor_section(lines, new_items)).rstrip("\n") + "\n")
    print(f"todo: {len(new_items)} added, {len(minor)} minor in the log")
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
            "final-fix-round.md": "final review"}.get(os.path.basename(args.fix_round))


def add_ruling_to_log(text: str, label: str, source: str, ruling_lines: str) -> str | None:
    """Return the log text with the ruling added, or None when no class-stop entry matches."""
    chunks = re.split(r"(?m)^(?=## F\d+\. )", text)
    found = False
    for i, chunk in enumerate(chunks):
        if (f"- Class: {label}\n" in chunk and "- Status: class stop\n" in chunk
                and f"- Source: {source} (" in chunk):
            body = chunk.rstrip("\n")
            chunks[i] = body + "\n" + ruling_lines + chunk[len(body):]
            found = True
    return "".join(chunks) if found else None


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
    summary = f"{args.option}: {args.ruling}"
    root = git("rev-parse", "--show-toplevel").stdout.strip()
    log_path = os.path.join(root, "docs", "superpowers", "findings",
                            re.sub(r"\.md$", "", os.path.basename(args.plan)) + ".md")
    if not os.path.isfile(log_path):
        print(f"report.py: findings log {log_path} does not exist", file=sys.stderr)
        return 2
    with open(log_path, encoding="utf-8") as handle:
        log_text = handle.read()
    owner_line = f"- Owner answer: {args.owner_answer}\n" if args.owner_answer is not None else ""
    lines = f"- Ruling: {summary}\n{owner_line}- Cost if wrong: {args.cost}\n"
    new_log = add_ruling_to_log(log_text, args.cls, source, lines)
    if new_log is None:
        print(f"report.py: no class-stop entry of class {args.cls} and source {source} in {log_path}",
              file=sys.stderr)
        return 2
    section = f"# Ruling\n\nClass {args.cls}. {summary} Cost if wrong: {args.cost}\n"
    if args.option != "accept":
        section += (f"\n## {args.cls}. Class {args.cls}\n\n- Ruling: {summary}\n"
                    f"- Cost if wrong: {args.cost}\n- Findings:\n"
                    + "".join(f"  {line}\n" for line in classes[args.cls]))
    with open(log_path, "w", encoding="utf-8") as handle:
        handle.write(new_log)
    with open(args.fix_round, "a", encoding="utf-8") as handle:
        handle.write("\n" + section)
    print(f"Ruling: {summary} - cost if wrong: {args.cost}")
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
    check.set_defaults(run=cmd_check)
    route = commands.add_parser("route")
    route.add_argument("report")
    route.add_argument("--agent", required=True)
    route.add_argument("--agent-type", required=True)
    route.add_argument("--plan", required=True)
    route.add_argument("--task")
    route.add_argument("--round", type=int, choices=(0, 1, 2))
    route.set_defaults(run=cmd_route)
    todo = commands.add_parser("todo")
    todo.add_argument("--plan", required=True)
    todo.set_defaults(run=cmd_todo)
    rule = commands.add_parser("rule")
    rule.add_argument("fix_round")
    rule.add_argument("--class", dest="cls", required=True)
    rule.add_argument("--option", required=True, choices=("close", "accept", "drop"))
    rule.add_argument("--ruling", required=True)
    rule.add_argument("--cost", required=True)
    rule.add_argument("--plan", required=True)
    rule.add_argument("--task")
    rule.add_argument("--owner-answer")
    rule.set_defaults(run=cmd_rule)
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
    if args.command == "rule":
        if args.option == "drop" and args.owner_answer is None:
            print("report.py: --option drop needs --owner-answer", file=sys.stderr)
            return 2
        if args.owner_answer is not None and (
                not args.owner_answer.strip() or "\n" in args.owner_answer or "\r" in args.owner_answer):
            print("report.py: --owner-answer must be one line of text", file=sys.stderr)
            return 2
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
