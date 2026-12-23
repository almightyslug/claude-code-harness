"""Shared helpers for the driver command tests: a repository with a plan, a running execution stage and fake scripts."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from tests.helpers import GIT_ENV, TOOLS, git_repo, install_models, temp_home
from tests.stage_helpers import APPROVAL_TIME, APPROVED_ITEM, approve_spec, items_hash

sys.path.insert(0, str(TOOLS))
from _proposals import ACCEPTED_KEY, blocks, unaccepted, with_lines  # noqa: E402

SID = "11111111-2222-3333-4444-555555555555"
PLAN_REL = "docs/superpowers/plans/2026-11-11-d.md"
SPEC_REL = "docs/superpowers/specs/2026-11-11-d-design.md"
CONTRACT_REL = "docs/superpowers/specs/2026-11-11-d-contract.json"
PLAN_STEM = "2026-11-11-d"
DELIVERED = '{"success":true,"message":"Report delivered to your caller."}'
DENIAL_PREFIX = "PreToolUse:SubagentHandback hook error: "
BARE_OBJECT_DENIAL = "report must be one bare JSON object, with no Markdown fence or text around it."

SPEC_TEXT = "\n".join([
    "# D Design",
    "",
    "User-visible change: yes",
    "",
    "## 1. Intent",
    "",
    "Today the owner runs X by hand.",
    "After this change one command runs X.",
    "The rest of the intent.",
    "",
    "## Added or changed numbers",
    "",
    "none",
    "",
    "## 2. Changes",
    "",
]) + "\n"

PLAN_TEXT = "\n".join([
    "# D Implementation Plan",
    "",
    f"**Spec:** `{SPEC_REL}`",
    "**Pull request title:** `feat: write a and b`",
    "",
    "### Task 1: Write a",
    "",
    "**Model:** sonnet",
    "",
    "**Files:**",
    "- Create: `a.txt`",
    "",
    "- [ ] **Step 1: Write a**",
    "",
    "### Task 2: Read the logs",
    "",
    "**Model:** orchestrator (reads logs)",
    "",
    "- [ ] **Step 1: Read the logs**",
    "",
    "### Task 3: Write b",
    "",
    "**Model:** haiku",
    "",
    "**Review:** risky",
    "",
    "**Files:**",
    "- Create: `b.txt`",
    "",
    "- [ ] **Step 1: Write b**",
]) + "\n"

TASK_BRIEF = "\n".join([
    "#!/usr/bin/env bash",
    "set -euo pipefail",
    "plan=$1",
    "n=$2",
    'out=${3:-"{workspace}/task-${n}-brief.md"}',
    "awk -v n=\"$n\" '",
    "  /^```/ { infence = !infence }",
    "  !infence && /^#+[ \\t]+Task[ \\t]+[0-9]+/ {",
    "    intask = ($0 ~ (\"^#+[ \\t]+Task[ \\t]+\" n \"([^0-9]|$)\"))",
    "  }",
    "  intask { print }",
    "' \"$plan\" > \"$out\"",
    'if [ ! -s "$out" ]; then echo "task ${n} not found in ${plan}" >&2; exit 3; fi',
    'echo "wrote ${out}"',
]) + "\n"

REVIEW_PACKAGE = "\n".join([
    "#!/usr/bin/env bash",
    "set -euo pipefail",
    '[ $# -eq 4 ] || { echo "usage: review-package PLAN_FILE BASE HEAD OUTFILE" >&2; exit 2; }',
    "base=$2",
    "head=$3",
    "out=$4",
    '[ "$(git rev-list --count "${base}..${head}")" -gt 0 ] || { echo "empty commit range: ${base}..${head}" >&2; exit 3; }',
    '{ echo "# Review package: ${base}..${head}"; git diff "${base}..${head}"; } > "$out"',
    'echo "wrote ${out}"',
]) + "\n"


@dataclass
class DriverRepo:
    """A test repository with a running execution stage; env runs the driver against it."""

    repo: Path
    home: Path
    env: dict
    folder: Path
    workspace: Path
    subagents: Path


def git(d: DriverRepo, *args: str) -> str:
    """Run git in the repository of d and return its stdout."""
    return subprocess.run(
        ["git", *args], cwd=d.repo, env={**os.environ, **GIT_ENV}, check=True, capture_output=True, text=True,
    ).stdout.strip()


def driver_repo(tmp: Path) -> DriverRepo:
    """Create the repository, the cycle folder, the fake scripts and the environment under tmp.

    The caller removes tmp and the returned home.
    """
    tmp = Path(os.path.realpath(tmp))
    repo = tmp / "repo"
    repo.mkdir()
    git_repo(repo)
    contract = json.dumps({"items": [APPROVED_ITEM]})
    for rel, text in ((SPEC_REL, SPEC_TEXT), (CONTRACT_REL, contract), (PLAN_REL, PLAN_TEXT)):
        target = repo / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
    env = {**os.environ, **GIT_ENV}
    env.pop("HARNESS_STAGE_SESSION", None)
    # The owner's global git ignore holds docs/superpowers/.
    subprocess.run(["git", "add", "-f", "docs"], cwd=repo, env=env, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-q", "-m", "docs"], cwd=repo, env=env, check=True, capture_output=True)
    folder = repo / ".superpowers" / "stages" / PLAN_STEM
    folder.mkdir(parents=True)
    (folder / "execution.json").write_text(json.dumps({"status": "running", "session_id": SID}))
    approval = {"time": APPROVAL_TIME, "items_sha256": items_hash([APPROVED_ITEM]), "items": [APPROVED_ITEM]}
    (folder / "spec.json").write_text(json.dumps({"approvals": {"contract": approval}}))
    approve_spec(repo, SPEC_REL)
    workspace = repo / ".superpowers" / "sdd" / PLAN_STEM
    scripts = tmp / "sdd"
    scripts.mkdir()
    (scripts / "sdd-workspace").write_text(
        "\n".join(["#!/usr/bin/env bash", f'mkdir -p "{workspace}"', f'echo "{workspace}"']) + "\n"
    )
    (scripts / "task-brief").write_text(TASK_BRIEF.replace("{workspace}", str(workspace)))
    (scripts / "review-package").write_text(REVIEW_PACKAGE)
    home = temp_home()
    install_models(home)
    config = tmp / "config"
    subagents = config / "projects" / "-r" / SID / "subagents"
    subagents.mkdir(parents=True)
    (tmp / "tmp").mkdir()
    env.update({
        "HOME": str(home),
        "CLAUDE_CONFIG_DIR": str(config),
        "TMPDIR": str(tmp / "tmp"),
        "SDD_WORKSPACE_SCRIPT": str(scripts / "sdd-workspace"),
        "CLAUDE_CODE_SESSION_ID": SID,
        "JEV_API_KEY": "",
        "JEV_KEY_FILE": "",
    })
    return DriverRepo(repo, home, env, folder, workspace, subagents)


def driver_repo_for(case: unittest.TestCase, plan_text: str | None = None) -> DriverRepo:
    """Return a driver repository that the test case removes at its end, with plan_text as the plan when given."""
    tmp = Path(tempfile.mkdtemp())
    case.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
    d = driver_repo(tmp)
    case.addCleanup(shutil.rmtree, d.home, ignore_errors=True)
    if plan_text is not None:
        (d.repo / PLAN_REL).write_text(plan_text)
    return d


def run_driver(d: DriverRepo, *args: str, cwd: Path | None = None) -> subprocess.CompletedProcess:
    """Run `stage.py task <args>` of the repo in the repository of d, or in cwd."""
    return subprocess.run(
        [sys.executable, str(TOOLS / "stage.py"), "task", *args],
        cwd=cwd or d.repo, env=d.env, capture_output=True, text=True, timeout=60,
    )


def lines(cp: subprocess.CompletedProcess) -> list[str]:
    """Return the stdout lines of a driver command."""
    return cp.stdout.splitlines()


def values(cp: subprocess.CompletedProcess, key: str) -> list[str]:
    """Return the values of the `<key>: <value>` lines of a driver command."""
    prefix = f"{key}: "
    return [line[len(prefix):] for line in lines(cp) if line.startswith(prefix)]


def state(d: DriverRepo) -> dict:
    """Return the driver state of the cycle of d."""
    return json.loads((d.folder / "driver.json").read_text())


def issued_prompt(d: DriverRepo) -> str:
    """Return the prompt of the dispatch that the driver state of d holds as issued."""
    return state(d)["issued"]["prompt"]


def transcript_time(moment: datetime) -> str:
    """Return a transcript timestamp of moment, with milliseconds."""
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


def handback_entries(message: str, at: datetime, denial: str | None = None) -> list[dict]:
    """Return the transcript entries of one SubagentHandback call and its tool result.

    With a denial, the result is a report_gate denial with that reason, in the shape of a real transcript.
    """
    tool_id = "toolu_" + uuid.uuid4().hex
    stamp = transcript_time(at)
    call = {"type": "assistant", "timestamp": stamp, "message": {"content": [
        {"type": "tool_use", "id": tool_id, "name": "SubagentHandback", "input": {"message": message}},
    ]}}
    if denial is None:
        result = {"type": "tool_result", "tool_use_id": tool_id, "content": [{"type": "text", "text": DELIVERED}]}
    else:
        result = {"type": "tool_result", "tool_use_id": tool_id, "is_error": True,
                  "content": f"{DENIAL_PREFIX}report_gate: {denial}"}
    return [call, {"type": "user", "timestamp": stamp, "message": {"content": [result]}}]


def write_handback(d: DriverRepo, agent_id: str, agent_type: str, message: str, at: datetime | None = None,
                   denied_first: bool = False, truncated: bool = False) -> None:
    """Append a delivered SubagentHandback call to the transcript of the agent and write its meta file.

    at defaults to one second after now; denied_first adds an earlier denied call with another message;
    truncated ends the transcript with half a JSON line.
    """
    at = at or datetime.now(timezone.utc) + timedelta(seconds=1)
    entries = handback_entries("denied report", at, denial=BARE_OBJECT_DENIAL) if denied_first else []
    entries += handback_entries(message, at)
    text = "".join(json.dumps(entry) + "\n" for entry in entries)
    if truncated:
        text += '{"type": "assistant", "timestamp": "'
    with open(d.subagents / f"agent-{agent_id}.jsonl", "a", encoding="utf-8") as handle:
        handle.write(text)
    meta = {"agentType": agent_type, "model": "sonnet"}
    (d.subagents / f"agent-{agent_id}.meta.json").write_text(json.dumps(meta))


def accept_fixes(d: DriverRepo, number: int, rnd: int) -> None:
    """Record an accepted description for each block of the fix-round file that needs one."""
    path = d.workspace / f"task-{number}-fix-round-{rnd}.md"
    labels = unaccepted(path)
    text = path.read_text()
    for block in blocks(text):
        if block.label in labels:
            text = text.replace(block.text, with_lines(block.text, f"- {ACCEPTED_KEY}: try 1\n"))
    path.write_text(text)
    answers = [{"finding": label, "answer": "accept", "reason": ""} for label in labels]
    (d.workspace / f"task-{number}-answers-{rnd}-1.json").write_text(json.dumps({"answers": answers}))


def implementer_report(d: DriverRepo, status: str, **over: object) -> str:
    """Return a valid implementer report of the current task of d, with HEAD as the commit and a.txt as the file."""
    data = state(d)
    done = status in ("done", "done_with_concerns")
    decisions = [{"question": "Keep X?", "topic": "other", "options": ["yes", "no"], "where": "a.txt:1"}]
    report = {
        "role": "implementer", "status": status, "base": data["tasks"][str(data["task"])]["base"],
        "commits": [git(d, "rev-parse", "HEAD")] if done else [], "files_changed": ["a.txt"] if done else [],
        "tests": [], "decisions_needed": decisions if status == "needs_decision" else [], "parked": [],
        "fixes": [], "report_file": "", "notes": "",
    }
    report.update(over)
    return json.dumps(report)


def question(text: str, topic: str, options: tuple[str, ...] = ("yes", "no"), where: str = "a.txt:1") -> dict:
    """Return one item of decisions_needed."""
    return {"question": text, "topic": topic, "options": list(options), "where": where}


def file_request(path: str, reason: str = "the helper is there") -> dict:
    """Return one item of focus_requests."""
    return {"path": path, "reason": reason}


def decision_report(d: DriverRepo, *items: dict) -> str:
    """Return a needs_decision report of the current task of d with the questions and the file requests."""
    return implementer_report(d, "needs_decision", decisions_needed=[item for item in items if "question" in item],
                              focus_requests=[item for item in items if "path" in item])


def reviewer_report(findings: list[dict], verdict: str, **over: object) -> str:
    """Return a task review report with the findings and the verdict."""
    report = {"role": "reviewer", "scope": "task", "verdict": verdict, "findings": findings,
              "decisions_needed": [], "notes": ""}
    report.update(over)
    return json.dumps(report)
