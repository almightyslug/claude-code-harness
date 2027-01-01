"""Shared helpers for the stage runner tests."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
import unittest
from pathlib import Path

from tests.helpers import GIT_ENV, TOOLS, git_repo
from tests.profile_helpers import COPY_NAME, PROFILE_TEXT

SPEC_REL = "docs/superpowers/specs/2026-10-19-x-design.md"
CONTRACT_REL = "docs/superpowers/specs/2026-10-19-x-contract.json"
PLAN_REL = "docs/superpowers/plans/2026-10-19-x.md"
HAS_PROFILE_LIBS = (importlib.util.find_spec("yaml") is not None
                    and importlib.util.find_spec("jsonschema") is not None)
NEEDS_PROFILE_LIBS = "edge-questions.py needs PyYAML and jsonschema to check a profile"


def stage_repo(path: Path) -> Path:
    """Create a git repo holding a spec, its contract and a plan, all committed, with a closed spec stage."""
    git_repo(path)
    for rel, text in (
        (SPEC_REL, "# Spec\n"),
        (CONTRACT_REL, "{}\n"),
        (PLAN_REL, f"# Plan\n\n**Spec:** `{SPEC_REL}`\n"),
    ):
        target = path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
    build_spec_cycle(path, 8)
    env = {**os.environ, **GIT_ENV}
    # The owner's global git ignore holds docs/superpowers/.
    subprocess.run(["git", "add", "-f", "docs"], cwd=path, env=env, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-q", "-m", "docs"], cwd=path, env=env, check=True, capture_output=True)
    return path


# A fake claude needs no Unix socket, so the stage tests also run inside the sandbox.
NO_SOCKET_CHECK = {"HARNESS_STAGE_NO_SOCKET_CHECK": "1"}


def run_stage(
    args: list[str], cwd: Path, home: Path, env: dict | None = None
) -> subprocess.CompletedProcess:
    """Run stage.py from the repo with HOME set to home."""
    return subprocess.run(
        [sys.executable, str(TOOLS / "stage.py"), *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        env=stage_env(home, env),
        timeout=60,
    )


def stage_env(home: Path, env: dict | None = None) -> dict:
    """Return the environment of a runner process: HOME set to home, then env."""
    full_env = {**os.environ, **GIT_ENV, "HOME": str(home), **NO_SOCKET_CHECK}
    full_env.pop("HARNESS_STAGE_SESSION", None)
    full_env.update(env or {})
    return full_env


def load_stage_module():
    """Import stage.py by path."""
    spec = importlib.util.spec_from_file_location("stage", TOOLS / "stage.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["stage"] = module
    spec.loader.exec_module(module)
    return module


FAKE_CLAUDE = """#!{python}
import json, os, re, sys, time

folder = os.environ["FAKE_CLAUDE_DIR"]
steps = json.load(open(os.path.join(folder, "steps.json")))
calls = os.path.join(folder, "calls.jsonl")
n = sum(1 for _ in open(calls)) if os.path.exists(calls) else 0
step = steps[min(n, len(steps) - 1)]
argv = sys.argv[1:]
cwd = os.getcwd()
record = {{
    "argv": argv,
    "cwd": cwd,
    "stdin_devnull": os.path.samestat(os.fstat(0), os.stat(os.devnull)),
    "stage_session": os.environ.get("HARNESS_STAGE_SESSION"),
    "pgid": os.getpgid(0),
    "temp": os.environ["TMPDIR"],
    "claude_temp": os.environ["CLAUDE_CODE_TMPDIR"],
    "temp_files": sorted(os.listdir(os.environ["TMPDIR"])),
    "files": {{p: os.path.exists(p) for p in step.get("expect_files", [])}},
}}
with open(calls, "a") as handle:
    handle.write(json.dumps(record) + "\\n")
os.makedirs(os.path.join(os.environ["TMPDIR"], f"left-{{n}}", "deep"), exist_ok=True)

if step.get("transcript", True):
    for flag in ("--session-id", "--resume"):
        if flag in argv:
            session = argv[argv.index(flag) + 1]
            key = re.sub(r"[^A-Za-z0-9]", "-", cwd)
            target = os.path.join(os.environ["CLAUDE_CONFIG_DIR"], "projects", key, session + ".jsonl")
            os.makedirs(os.path.dirname(target), exist_ok=True)
            open(target, "a").close()

waited = 0.0
while "wait_for" in step and not os.path.exists(step["wait_for"]) and waited < 30:
    time.sleep(0.05)
    waited += 0.05
if step.get("sleep"):
    time.sleep(step["sleep"])
if step.get("fork_sleep"):
    child = os.fork()
    if child == 0:
        null = os.open(os.devnull, os.O_RDWR)
        for fd in (0, 1, 2):
            os.dup2(null, fd)
        time.sleep(step["fork_sleep"])
        os._exit(0)
    with open(os.path.join(folder, "child.pid"), "w") as handle:
        handle.write(str(child))
for rel, value in step.get("write", {{}}).items():
    target = os.path.join(cwd, rel)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with open(target, "w") as handle:
        handle.write(value if isinstance(value, str) else json.dumps(value))
for rel in step.get("append", []):
    with open(os.path.join(cwd, rel), "a") as handle:
        handle.write("changed by the stage\\n")
if "stderr" in step:
    sys.stderr.write(step["stderr"])
out = step.get("stdout", {{"type": "result", "is_error": False, "result": "ok"}})
sys.stdout.write(out if isinstance(out, str) else json.dumps(out) + "\\n")
sys.exit(step.get("exit", 0))
"""


def fake_claude(folder: Path, steps: list[dict]) -> dict:
    """Install a fake claude in folder/bin and return the environment that selects it.

    Each call appends one record to folder/calls.jsonl and runs the step with
    the index of the call; past the end the last step repeats.
    """
    bin_dir = folder / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    script = bin_dir / "claude"
    script.write_text(FAKE_CLAUDE.format(python=sys.executable))
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    (folder / "steps.json").write_text(json.dumps(steps))
    return {
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "FAKE_CLAUDE_DIR": str(folder),
        "CLAUDE_CONFIG_DIR": str(folder / "config"),
        **NO_SOCKET_CHECK,
    }


FAKE_NODE = """#!{python}
import json, os, sys

folder = {folder!r}
args = sys.argv[1:]
if any(arg.endswith("jev-check.mjs") for arg in args):
    with open(os.path.join(folder, "jev-calls.jsonl"), "a") as handle:
        handle.write(json.dumps(args) + "\\n")
    with open(os.path.join(folder, "jev-reply.json")) as handle:
        reply = json.load(handle)
    sys.stdout.write(reply["stdout"])
    sys.stderr.write(reply["stderr"])
    sys.exit(reply["code"])
os.execv({node!r}, [{node!r}, *args])
"""


def fake_node(folder: Path, stdout: str, stderr: str = "", code: int = 0) -> dict:
    """Install a fake node in folder/bin that plays back this reply for jev-check.mjs.

    Every other call runs the real node. Each jev-check.mjs call appends its
    argv to folder/jev-calls.jsonl. Returns the environment that selects it.
    """
    bin_dir = folder / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    script = bin_dir / "node"
    script.write_text(FAKE_NODE.format(python=sys.executable, folder=str(folder), node=shutil.which("node")))
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    (folder / "jev-reply.json").write_text(json.dumps({"stdout": stdout, "stderr": stderr, "code": code}))
    return {"PATH": f"{bin_dir}:{os.environ['PATH']}"}


SPEC_FILES = {
    "spec.json", "spec.lock", "spec-logic-review-1.md", "spec-logic-review-2.md", "spec-ux-review.md",
    "spec-approved.md", "design-approved.md",
}
APPROVAL_TIME = "2026-10-19T10:00:00Z"
SPEC_BODY = (
    "## 1. Intent\n\nToday the owner sees X. After this change the owner sees Y.\n\n"
    "## Added or changed numbers\n\nnone\n\n"
    "## 2. Changes\n\n### 2.1 One\n\n- Class: c.\n- Point of control: p.\n- Residual: r.\n"
    "- Unknown input: refused - the tool prints X.\n"
)
SPEC_TEXT = "# Spec\n\nUser-visible change: no\n\n" + SPEC_BODY
SPEC_FOR_THE_USER = "# Spec\n\nUser-visible change: yes\n\n" + SPEC_BODY
SPEC_WITHOUT_CHANGE_LINE = "# Spec\n\n" + SPEC_BODY
APPROVED_ITEM = {"id": "R1", "kind": "requirement", "source": "the owner", "check": "the tool prints X"}


def items_hash(items: list[dict]) -> str:
    """Hash approved items as the plan fixes it: sorted keys, UTF-8, no ASCII escapes."""
    return hashlib.sha256(json.dumps(items, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def write_or_remove(path: Path, text: str | None) -> None:
    if text is None:
        path.unlink(missing_ok=True)
    else:
        path.write_text(text, encoding="utf-8")


def commit_profile(repo: Path) -> None:
    """Commit a valid project profile; skip the calling test when PyYAML or jsonschema is absent."""
    if not HAS_PROFILE_LIBS:
        raise unittest.SkipTest(NEEDS_PROFILE_LIBS)
    env = {**os.environ, **GIT_ENV}
    (repo / "project-profile.yaml").write_text(PROFILE_TEXT)
    for command in (
        [sys.executable, str(TOOLS / "edge-questions.py"), "schema", str(repo)],
        ["git", "add", "-f", "project-profile.yaml", COPY_NAME],
        ["git", "commit", "-q", "--allow-empty", "-m", "profile"],
    ):
        subprocess.run(command, cwd=repo, env=env, check=True, capture_output=True)


def comparison_file(folder: Path, spec: Path) -> Path:
    """Return the path of the comparison report for the present spec, page and list."""
    parts = (spec, folder / "decision-page.md", folder / "decision-list.md")
    joined = "".join(hashlib.sha256(path.read_bytes()).hexdigest() for path in parts)
    return folder / f"spec-decisions-{hashlib.sha256(joined.encode()).hexdigest()[:12]}.md"


def write_decisions(folder: Path, spec: Path) -> None:
    """Write the own choice, the page, the list and an approving comparison for the present spec."""
    key = hashlib.sha256(spec.read_bytes()).hexdigest()[:12]
    (folder / f"spec-decisions-own-{key}.md").write_text("# Own choice\n")
    (folder / f"spec-read-{key}.md").write_bytes(spec.read_bytes())
    (folder / "decision-page.md").write_text("# Page\n")
    (folder / "decision-list.md").write_text("# List\n")
    comparison_file(folder, spec).write_text("# Comparison\n\nVerdict: Approve\n")


def build_spec_cycle(repo: Path, closed: int, spec_rel: str = SPEC_REL) -> None:
    """Write the cycle files and the spec record so that steps 1 to closed are closed and step closed + 1 is open."""
    spec = repo / spec_rel
    name = spec.name[: -len("-design.md")]
    folder = repo / ".superpowers" / "stages" / name
    contract = spec.with_name(f"{name}-contract.json")
    if closed == 0:
        (repo / "project-profile.yaml").unlink(missing_ok=True)
    elif closed == 1:
        commit_profile(repo)
    spec.parent.mkdir(parents=True, exist_ok=True)
    spec.write_text(SPEC_TEXT if closed >= 6 else SPEC_FOR_THE_USER if closed >= 3 else SPEC_WITHOUT_CHANGE_LINE)
    contract_data = {"spec": spec_rel, "request": "print X", "items": [APPROVED_ITEM]}
    write_or_remove(contract, json.dumps(contract_data, indent=2) if closed >= 2 else None)
    if not folder.exists():
        folder.mkdir(parents=True)
        subprocess.run([str(TOOLS / "repo-local-ignore.sh"), ".superpowers/"], cwd=repo, check=True, capture_output=True)
    approvals: dict = {}
    record: dict = {"approvals": approvals}
    write_or_remove(folder / "design-approved.md", "# Design\n" if closed >= 2 else None)
    if closed >= 4:
        record["jev"] = {
            "spec_sha256": hashlib.sha256(spec.read_bytes()).hexdigest(),
            "contract_sha256": hashlib.sha256(contract.read_bytes()).hexdigest(),
            "missing": 0, "added": 0, "errors": 0,
        }
    write_or_remove(folder / "spec-logic-review-1.md", "# Review\n\nVerdict: Approve\n" if closed >= 5 else None)
    write_or_remove(folder / "spec-logic-review-2.md", None)
    write_or_remove(folder / "spec-ux-review.md", None)
    write_or_remove(folder / "spec-approved.md", None)
    write_or_remove(folder / "spec-of-plan.md", None)
    for pattern in ("spec-decisions-*", "spec-read-*", "decision-*"):
        for path in folder.glob(pattern):
            path.unlink()
    if closed >= 7:
        write_decisions(folder, spec)
    (folder / "spec.json").write_text(json.dumps(record, indent=2))
    if closed >= 8:
        approve_spec(repo, spec_rel)


def approve_spec(repo: Path, spec_rel: str = SPEC_REL) -> None:
    """Record the approval of the present contract and spec and copy the spec to spec-approved.md."""
    spec = repo / spec_rel
    folder = repo / ".superpowers" / "stages" / spec.name[: -len("-design.md")]
    record = json.loads((folder / "spec.json").read_text())
    spec_hash = hashlib.sha256(spec.read_bytes()).hexdigest()
    items = json.loads(spec.with_name(spec.name.replace("-design.md", "-contract.json")).read_text())["items"]
    record["approvals"]["contract"] = {"time": APPROVAL_TIME, "items_sha256": items_hash(items), "items": items}
    record["approvals"]["spec"] = {"time": APPROVAL_TIME, "spec_sha256": spec_hash}
    (folder / "spec.json").write_text(json.dumps(record, indent=2))
    (folder / "spec-approved.md").write_bytes(spec.read_bytes())


def final_review_texts(folder: str) -> dict[str, str]:
    """Return the final message and the text of the pull request, by path below folder, as the result check takes them."""
    return {
        f"{folder}/final-review-message.md":
            "**Было:** а\n\n**Стало:** б\n\n**Риск:** низкий\n\n## Решено без вас\n",
        f"{folder}/pull-request.md": "Closes #1\n\n**Before:** a\n\n**After:** b\n\n**Risk:** low\n",
    }


def clear_stage_files(folder: Path) -> None:
    """Remove every file of a cycle folder that is not a file of the spec stage."""
    for path in folder.iterdir():
        if path.is_file() and path.name not in SPEC_FILES:
            path.unlink()
