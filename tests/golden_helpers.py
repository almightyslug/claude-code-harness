"""Shared fixtures for the golden.py tests."""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
GOLDEN = REPO / "claude" / "tools" / "golden.py"
ITEMS_TEXT = "~/repos/personal/dev/harness/golden-sets"
DEFAULT_TRUTH = {"verdict": "changes_requested", "findings": [{"file": "a.py", "lines": [1, 2]}]}

_module = None


def load_golden():
    """Import claude/tools/golden.py by path; one module object per test process."""
    global _module
    if _module is None:
        spec = importlib.util.spec_from_file_location("golden", GOLDEN)
        module = importlib.util.module_from_spec(spec)
        sys.modules["golden"] = module
        spec.loader.exec_module(module)
        _module = module
    return _module


class GoldenCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="golden-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.home = self.tmp / "home"
        self.config = self.home / ".claude"
        self.items = self.home / "repos" / "personal" / "dev" / "harness" / "golden-sets"
        self.bin = self.tmp / "bin"
        tmpdir = self.tmp / "tmpdir"
        for folder in (self.config / "workflow", self.items, self.bin, tmpdir):
            folder.mkdir(parents=True)
        shutil.copy(REPO / "claude" / "workflow" / "models.json", self.config / "workflow" / "models.json")
        env = mock.patch.dict(os.environ, {
            "HOME": str(self.home),
            "CLAUDE_CONFIG_DIR": str(self.config),
            "TMPDIR": str(tmpdir),
            "PATH": str(self.bin) + os.pathsep + os.environ.get("PATH", ""),
        })
        env.start()
        self.addCleanup(env.stop)
        temp = mock.patch.object(tempfile, "tempdir", None)
        temp.start()
        self.addCleanup(temp.stop)

    def write_settings(self, **fields):
        settings = {"items": ITEMS_TEXT, "weekly_tokens": 10_000_000}
        settings.update(fields)
        settings = {key: value for key, value in settings.items() if value is not None}
        path = self.config / "local" / "golden.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(settings), encoding="utf-8")

    def golden(self, *argv):
        return subprocess.run([sys.executable, str(GOLDEN), *argv], capture_output=True, text=True,
                              env=dict(os.environ), timeout=120)

    def log(self):
        path = self.config / "state" / "golden.jsonl"
        if not path.exists():
            return []
        lines = []
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                lines.append(json.loads(line))
            except ValueError:
                continue
        return lines

    def make_reviewer_item(self, name, truth=DEFAULT_TRUTH):
        path = self.items / "reviewer" / name
        path.mkdir(parents=True)
        (path / "brief.md").write_text("brief\n", encoding="utf-8")
        (path / "package.diff").write_text("diff\n", encoding="utf-8")
        (path / "truth.json").write_text(json.dumps(truth), encoding="utf-8")
        return path

    def make_implementer_item(self, name, files=None, test="python3 -m unittest"):
        path = self.items / "implementer" / name
        path.mkdir(parents=True)
        (path / "repo.bundle").write_bytes(b"bundle")
        (path / "item.json").write_text(json.dumps({"base": "abc123", "test": test}), encoding="utf-8")
        (path / "brief.md").write_text("brief\n", encoding="utf-8")
        for relative, text in (files if files is not None else {"tests/a.py": "pass\n"}).items():
            target = path / "hidden" / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
        return path

    def fake(self, name, body):
        path = self.bin / name
        path.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
        path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        return path

    def fake_claude(self, scenario):
        """Install a fake `claude` that plays the scenario and records each call in claude-calls.jsonl."""
        path = self.tmp / "scenario.json"
        path.write_text(json.dumps(scenario), encoding="utf-8")
        os.environ["GOLDEN_FAKE"] = str(path)
        body = FAKE_CLAUDE.replace("CALLS_PATH", repr(str(self.tmp / "claude-calls.jsonl")))
        return self.fake("claude", body.replace("CHILD_PATH", repr(str(self.tmp / "child.pid"))))

    def claude_calls(self):
        path = self.tmp / "claude-calls.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


FAKE_CLAUDE = r'''
import json, os, subprocess, sys, time, uuid
from datetime import datetime, timezone

start = time.time()
scenario = json.load(open(os.environ["GOLDEN_FAKE"], encoding="utf-8"))
call = {"argv": sys.argv, "cwd": os.getcwd(), "listing": sorted(os.listdir("."))}
if scenario.get("probe"):
    def git(*argv):
        return subprocess.run(["git", *argv], capture_output=True, text=True).stdout.strip()
    call.update(remote=git("remote"), logs=os.path.exists(".git/logs"), head=git("rev-parse", "HEAD"))
with open(CALLS_PATH, "a", encoding="utf-8") as handle:
    handle.write(json.dumps(call) + "\n")

if sys.argv[1:2] == ["--version"]:
    print(scenario.get("version", "2.1.0") + " (Claude Code)")
    sys.exit(0)
if scenario.get("limit"):
    print(json.dumps({"is_error": True, "result": "Claude AI usage limit reached"}))
    sys.exit(1)
if "exit" in scenario:
    sys.exit(scenario["exit"])
if scenario.get("sleep"):
    child = subprocess.Popen(["sleep", "300"], stdout=subprocess.DEVNULL)
    with open(CHILD_PATH, "w", encoding="utf-8") as handle:
        handle.write(str(child.pid))
    time.sleep(scenario["sleep"])
for relative, text in scenario.get("files", {}).items():
    with open(relative, "w", encoding="utf-8") as handle:
        handle.write(text)

counter = [0]
def stamp():
    counter[0] += 1
    moment = datetime.fromtimestamp(start + 0.01 * counter[0], timezone.utc)
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")

def assistant(message_id, model, content, usage):
    return {"type": "assistant", "timestamp": stamp(),
            "message": {"id": message_id, "model": model, "content": content, "usage": usage}}

def user(content):
    return {"type": "user", "timestamp": stamp(), "message": {"role": "user", "content": content}}

def write(path, lines):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        for line in lines:
            handle.write(json.dumps(line) + "\n")

sid = str(uuid.uuid4())
folder = os.path.join(os.environ["CLAUDE_CONFIG_DIR"], "projects", "-fake")
model = scenario.get("model", "claude-sonnet-5-5")
main_usage = {"input_tokens": 100, "output_tokens": 20, "cache_creation_input_tokens": 300,
              "cache_read_input_tokens": 5000}
main = [user(sys.argv[2])]
if scenario.get("system_text"):
    main.append({"type": "attachment", "timestamp": stamp(),
                 "attachment": {"type": "hook_additional_context", "content": [scenario["system_text"]]}})
if scenario.get("agent_call", True):
    call_block = {"type": "tool_use", "id": "toolu_m1", "name": "Agent",
                  "input": {"subagent_type": scenario.get("agent", "task-reviewer"), "prompt": "p"}}
    main.append(assistant("msg_m1", "claude-opus-5-5", [{"type": "text", "text": "dispatching"}], main_usage))
    main.append(assistant("msg_m1", "claude-opus-5-5", [call_block], main_usage))
    sub = [user("p")]
    if scenario.get("leak"):
        sub.append(assistant("msg_s0", model, [{"type": "tool_use", "id": "toolu_s0", "name": "Bash",
                                                "input": {"command": scenario["leak"]}}],
                             {"input_tokens": 1, "output_tokens": 1}))
        sub.append(user([{"type": "tool_result", "tool_use_id": "toolu_s0", "content": "ok"}]))
    usage = {"input_tokens": 1000, "output_tokens": 200, "cache_creation_input_tokens": 400,
             "cache_read_input_tokens": 9000}
    if scenario.get("report") is None:
        sub.append(assistant("msg_s1", model, [{"type": "text", "text": "nothing"}], usage))
    else:
        sub.append(assistant("msg_s1", model, [{"type": "tool_use", "id": "toolu_h1", "name": "SubagentHandback",
                                                "input": {"message": scenario["report"]}}], usage))
        sub.append(user([{"type": "tool_result", "tool_use_id": "toolu_h1", "content": '{"success": true}'}]))
    write(os.path.join(folder, sid, "subagents", "agent-a1.jsonl"), sub)
    with open(os.path.join(folder, sid, "subagents", "agent-a1.meta.json"), "w", encoding="utf-8") as handle:
        json.dump({"agentType": scenario.get("agent", "task-reviewer")}, handle)
else:
    main.append(assistant("msg_m1", "claude-opus-5-5", [{"type": "text", "text": "no call"}], main_usage))
write(os.path.join(folder, sid + ".jsonl"), main)
print(json.dumps({"session_id": sid, "is_error": False, "result": "done"}))
'''
