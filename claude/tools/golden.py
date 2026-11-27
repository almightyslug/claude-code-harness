#!/usr/bin/env python3
"""golden.py: scheduled runs of fixed tasks with known answers for the task reviewer and the implementer."""
from __future__ import annotations

import argparse
import fcntl
import glob
import hashlib
import json
import math
import os
import plistlib
import re
import shutil
import signal
import statistics
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

TOOLS = Path(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(TOOLS.parent / "hooks"))

import _models  # noqa: E402
import _reports  # noqa: E402
import task_accept  # noqa: E402
import task_driver  # noqa: E402
from report import red_commands, workspace_script  # noqa: E402

SETTINGS_TEXT = (
    'No settings in ~/.claude/local/golden.json. Create it with {"items": '
    '"~/repos/personal/harness/golden-sets", "weekly_tokens": <tokens per week>}. After the first run, '
    "golden.py report shows the tokens of one run."
)
ROLES = {"reviewer": "task-reviewer", "implementer": "implementer"}
MODEL_ROLES = {"task-reviewer": "task-reviewer-default", "implementer": "implementer-default"}
TEXT_LIMIT = 1_000_000
BUNDLE_LIMIT = 50_000_000
TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
AGENT_LABEL = "local.claude.golden"
RUN_WEEKDAYS = (5,)
RUN_HOUR = 3
VERDICTS = ("approve", "changes_requested")
TEST_TIMEOUT_SECONDS = 600
LINE_MARGIN = 5
SESSION_TIMEOUT_SECONDS = 1800
LIMIT_TEXT = re.compile(r"usage limit|limit reached", re.I)
CONTAMINATED_TEXT = "contaminated: the session read the item repository; the result is left out of the pass rate."
BASELINE_RUNS = 4
MIN_ITEMS = 8
WINDOW_DAYS = 14
REAL_DROP = -0.08
TEXT_MAX = 200
HARNESS_MARK = "harness changed since the baseline"
CLI_MARK = "CLI change"
CALIBRATION_RUNS = 5
NOTIFY_SCRIPT = ("on run argv", 'display notification (item 1 of argv) with title "Golden set"', "end run")
NAME_PREFIXES = {"reviewer": "r", "implementer": "i"}
HUNK_HEADER = re.compile(r"^@@ -\S+ \+(\d+)(?:,(\d+))? @@")
PATH_ITEM = re.compile(r"^-\s+(Create|Modify|Test|Delete):\s*(.*)$")
MAKE_USAGE = ("usage: golden.py make reviewer (--fix <sha> --host <base>..<head> | --clean <base>..<head>) "
              "--plan <plan> --task <n>\n       golden.py make implementer --plan <plan> --task <n> --repo <path>")


class Refusal(Exception):
    """A refusal whose text is printed; `main` then returns 1."""


def state_dir() -> Path:
    return Path.home() / ".claude" / "state"


def log_path() -> Path:
    return state_dir() / "golden.jsonl"


def lock_path() -> Path:
    return state_dir() / "golden.lock"


def settings_path() -> Path:
    return Path.home() / ".claude" / "local" / "golden.json"


def agent_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{AGENT_LABEL}.plist"


def load_settings() -> dict:
    """Read the settings file; raise Refusal(SETTINGS_TEXT) when it is missing or wrong."""
    try:
        raw = json.loads(settings_path().read_text(encoding="utf-8"))
        items_text = raw["items"]
        weekly = raw["weekly_tokens"]
    except (OSError, ValueError, KeyError, TypeError):
        raise Refusal(SETTINGS_TEXT)
    if not isinstance(items_text, str) or not items_text:
        raise Refusal(SETTINGS_TEXT)
    if not isinstance(weekly, int) or isinstance(weekly, bool) or weekly <= 0:
        raise Refusal(SETTINGS_TEXT)
    pinned = raw.get("pinned_cli")
    return {
        "items": Path(items_text).expanduser(),
        "items_text": items_text,
        "weekly_tokens": weekly,
        "pinned_cli": pinned if isinstance(pinned, str) and pinned else None,
    }


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime(TIME_FORMAT)


def _parse_utc(iso: str) -> datetime:
    return datetime.strptime(iso, TIME_FORMAT).replace(tzinfo=timezone.utc)


def local_time(iso: str) -> str:
    return _parse_utc(iso).astimezone().strftime("%Y-%m-%d %H:%M")


def local_date(iso: str) -> str:
    return _parse_utc(iso).astimezone().strftime("%Y-%m-%d")


def millions(tokens: int) -> str:
    value = tokens / 1_000_000
    return f"{value:.1f}" if value < 10 else f"{value:.0f}"


def append_log(line: dict) -> None:
    """Append one JSON line to the log under an exclusive lock."""
    line = dict(line)
    line.setdefault("time", utc_now())
    data = (json.dumps(line, ensure_ascii=False) + "\n").encode("utf-8")
    log_path().parent.mkdir(parents=True, exist_ok=True)
    with open(log_path(), "a+b") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        size = handle.seek(0, os.SEEK_END)
        if size:
            handle.seek(size - 1)
            if handle.read(1) != b"\n":
                data = b"\n" + data
        handle.write(data)
        handle.flush()


def read_log() -> list:
    """Return the JSON objects of the log in order; damaged lines are skipped."""
    try:
        text = log_path().read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    lines = []
    for raw in text.splitlines():
        try:
            value = json.loads(raw)
        except ValueError:
            continue
        if isinstance(value, dict):
            lines.append(value)
    return lines


class RunLock:
    """The lock that lets one run go at a time."""

    def __init__(self) -> None:
        self.handle = None

    def acquire(self) -> "str | None":
        """Take the lock; return None, or the time text that the holder wrote."""
        lock_path().parent.mkdir(parents=True, exist_ok=True)
        handle = open(lock_path(), "a+", encoding="utf-8")
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.seek(0)
            since = handle.read().strip()
            handle.close()
            return since
        handle.seek(0)
        handle.truncate()
        handle.write(utc_now())
        handle.flush()
        self.handle = handle
        return None

    def release(self) -> None:
        if self.handle is not None:
            fcntl.flock(self.handle, fcntl.LOCK_UN)
            self.handle.close()
            self.handle = None


@dataclass
class Item:
    role: str
    name: str
    path: Path

    @property
    def id(self) -> str:
        return f"{self.role}/{self.name}"

    @property
    def agent(self) -> str:
        return ROLES[self.role]


def list_items(root: Path) -> list:
    """Return the item folders `reviewer/*` and `implementer/*`, sorted by id."""
    items = []
    for role in ROLES:
        folder = root / role
        if folder.is_dir():
            items.extend(Item(role, path.name, path) for path in folder.iterdir() if path.is_dir())
    return sorted(items, key=lambda item: item.id)


def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _valid_truth(data) -> bool:
    if not isinstance(data, dict) or data.get("verdict") not in VERDICTS:
        return False
    findings = data.get("findings")
    if not isinstance(findings, list):
        return False
    for finding in findings:
        if not isinstance(finding, dict) or not isinstance(finding.get("file"), str):
            return False
        lines = finding.get("lines")
        if not isinstance(lines, list) or len(lines) != 2 or not all(_is_int(n) for n in lines):
            return False
    return "source" not in data or isinstance(data["source"], str)


def _valid_item_json(data) -> bool:
    if not isinstance(data, dict) or not isinstance(data.get("base"), str) or not isinstance(data.get("test"), str):
        return False
    return "source" not in data or isinstance(data["source"], str)


def item_defect(item: Item) -> "str | None":
    """Return the reason to skip the item, or None when it is complete."""
    if item.role == "reviewer":
        required = ["brief.md", "package.diff", "truth.json"]
    else:
        required = ["repo.bundle", "item.json", "brief.md", "hidden/"]
    hidden = sorted(p for p in (item.path / "hidden").rglob("*") if p.is_file()) if item.role == "implementer" else []
    for name in required:
        if name == "hidden/":
            if not hidden:
                return "no hidden/"
        elif not (item.path / name).is_file():
            return f"no {name}"
    texts = [(name, item.path / name) for name in required if name not in ("repo.bundle", "hidden/")]
    texts += [(f"hidden/{p.relative_to(item.path / 'hidden').as_posix()}", p) for p in hidden]
    for name, path in texts:
        if path.stat().st_size > TEXT_LIMIT:
            return f"{name} over 1 MB"
    if item.role == "implementer" and (item.path / "repo.bundle").stat().st_size > BUNDLE_LIMIT:
        return "repo.bundle over 50 MB"
    if item.role == "reviewer" and not _valid_truth(_read_json(item.path / "truth.json")):
        return "truth.json is not valid"
    if item.role == "implementer" and not _valid_item_json(_read_json(item.path / "item.json")):
        return "item.json is not valid"
    return None


def parse_location(text: str) -> "tuple[str, int, int] | None":
    """Split `file:12` or `file:12-15` into (file, first, last); None when the text has no line."""
    match = _reports.FILE_LINE.search(text)
    if not match:
        return None
    file = text[:match.start()].strip()
    for prefix in ("a/", "b/", "./"):
        if file.startswith(prefix):
            file = file[len(prefix):]
            break
    numbers = [int(n) for n in match.group().strip().lstrip(":").split("-")]
    return file, numbers[0], numbers[-1]


def locations(finding: dict) -> list:
    """Return the (file, first, last) locations of `where` and `outside` of one finding."""
    parts = str(finding.get("where", "")).split(";")
    for entry in finding.get("outside", []):
        parts += str(entry).split(";")
    return [found for found in map(parse_location, parts) if found]


def _meets(location: tuple, truth: dict) -> bool:
    file, first, last = location
    low, high = truth["lines"]
    return file == truth["file"] and first <= high + LINE_MARGIN and last >= low - LINE_MARGIN


def grade_reviewer(message: str, truth: dict) -> tuple:
    """Grade a task-reviewer hand-back: ("pass", "") or ("fail", reason)."""
    report, defects = _reports.parse_report(message)
    if report is None or defects or _reports.validate(report, "task-reviewer"):
        return "fail", "malformed"
    if report["verdict"] != truth["verdict"]:
        return "fail", f"verdict {report['verdict']}"
    if truth["verdict"] == "approve":
        return "pass", ""
    found = [loc for finding in report["findings"] for loc in locations(finding)]
    if any(_meets(loc, entry) for loc in found for entry in truth["findings"]):
        return "pass", ""
    return "fail", "no finding at the truth lines"


def _kill_group(process: subprocess.Popen) -> None:
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        # macOS gives EPERM for a group whose only member is an unreaped zombie leader.
        pass
    process.wait()


def run_hidden_tests(item: Item, tree: Path) -> tuple:
    """Copy the hidden files into the tree and run the item test there: (passed, reason)."""
    shutil.copytree(item.path / "hidden", tree, dirs_exist_ok=True)
    command = _read_json(item.path / "item.json")["test"]
    process = subprocess.Popen(["bash", "-c", command], cwd=tree, start_new_session=True,
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        code = process.wait(timeout=TEST_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        _kill_group(process)
        return False, "test timeout"
    except BaseException:
        _kill_group(process)
        raise
    return (True, "") if code == 0 else (False, f"tests failed (exit {code})")


def grade_implementer(message: str, item: Item, tree: Path) -> tuple:
    """Grade an implementer hand-back; the hidden tests run only for a done report."""
    report, defects = _reports.parse_report(message)
    if report is None or defects or _reports.validate(report, "implementer"):
        return "fail", "malformed"
    if report["status"] not in ("done", "done_with_concerns"):
        return "fail", f"status {report['status']}"
    passed, reason = run_hidden_tests(item, tree)
    return ("pass", "") if passed else ("fail", reason)


class WorkError(Exception):
    """A work folder that could not be made; the text is the last line of the failed step."""


@dataclass
class Outcome:
    """The result of one session of one item; `text` is the printed tail after the item id."""

    result: str
    reason: str
    model: "str | None"
    tokens: int
    harness: str
    text: str


def _config_dir() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def cli_version(cli: str) -> str:
    """Return the first word of `<cli> --version`; raise Refusal when the command fails."""
    try:
        result = subprocess.run([cli, "--version"], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as error:
        raise Refusal(f"{cli} --version failed: {error}")
    words = result.stdout.split()
    if result.returncode != 0 or not words:
        raise Refusal(f"{cli} --version failed with exit {result.returncode}.")
    return words[0]


def _harness_files(agent: str) -> list:
    base = Path.home() / ".claude"
    try:
        lines = (base / "CLAUDE.md").read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    imports = [base / Path(line[1:].strip()).expanduser() for line in lines if line.startswith("@")]
    return ([base / "agents" / f"{agent}.md", base / "workflow" / "models.json", base / "CLAUDE.md"] + imports
            + [base / "settings.json"] + sorted((base / "hooks").glob("*.py")))


def harness_value(agent: str) -> str:
    """Return the first 12 hex digits of the SHA-256 of the installed files that shape a run of the agent."""
    base = Path.home() / ".claude"
    digest = hashlib.sha256()
    for path in _harness_files(agent):
        if path.is_file():
            digest.update(os.path.relpath(path, base).encode("utf-8") + b"\0" + path.read_bytes() + b"\0")
    return digest.hexdigest()[:12]


def _work_folder(item: Item, run_id: str) -> Path:
    return Path(tempfile.gettempdir()) / "golden" / run_id / item.role / item.name


def _session_folder(item: Item, run_id: str) -> Path:
    work = _work_folder(item, run_id)
    return work if item.role == "reviewer" else work / "repo"


def _git(*argv: str) -> None:
    try:
        result = subprocess.run(["git", *argv], capture_output=True, text=True, timeout=600)
    except (OSError, subprocess.SubprocessError) as error:
        raise WorkError(str(error))
    if result.returncode != 0:
        raise WorkError((result.stderr.strip().splitlines() or [f"git exit {result.returncode}"])[-1])


def prepare_work(item: Item, run_id: str) -> tuple:
    """Make the work folder: (work folder, session working folder, dispatch prompt); raise WorkError."""
    work, tree = _work_folder(item, run_id), _session_folder(item, run_id)
    try:
        work.mkdir(parents=True)
        shutil.copy(item.path / "brief.md", work / "brief.md")
        if item.role == "reviewer":
            shutil.copy(item.path / "package.diff", work / "package.diff")
    except OSError as error:
        raise WorkError(str(error))
    if item.role == "reviewer":
        return work, tree, f"Review task 1 with the brief {work}/brief.md and the review package {work}/package.diff."
    _git("clone", "-q", str(item.path / "repo.bundle"), str(tree))
    _git("-C", str(tree), "checkout", "-q", "--detach", _read_json(item.path / "item.json")["base"])
    _git("-C", str(tree), "remote", "remove", "origin")
    try:
        shutil.rmtree(tree / ".git" / "logs")
    except FileNotFoundError:
        pass
    except OSError as error:
        raise WorkError(str(error))
    _git("-C", str(tree), "reflog", "expire", "--expire=now", "--all")
    return work, tree, f"Implement the task in {work}/brief.md."


def item_source(item: Item) -> "str | None":
    """Return the `source` of the item's truth.json or item.json, or None."""
    data = _read_json(item.path / ("truth.json" if item.role == "reviewer" else "item.json"))
    source = data.get("source") if isinstance(data, dict) else None
    return source if isinstance(source, str) and source else None


def _folder_key(path: str) -> str:
    return re.sub(r"[^A-Za-z0-9]", "-", path)


def _own_keys(tree: Path) -> set:
    return {_folder_key(str(tree)), _folder_key(os.path.realpath(tree))}


def _tilde(path: str) -> str:
    home = str(Path.home())
    return "~" + path[len(home):] if path.startswith(home + "/") else path


def deny_settings(settings: dict, item: Item, run_id: str) -> Path:
    """Write the Read deny rules for the session of the item and return the settings file."""
    own = _own_keys(_session_folder(item, run_id))
    folders = [settings["items"], state_dir() / "golden"]
    projects = _config_dir() / "projects"
    if projects.is_dir():
        folders += sorted(p for p in projects.iterdir() if p.is_dir() and "-golden-" in p.name and p.name not in own)
    source = item_source(item)
    if source:
        folders.append(source)
    rules = [f"Read(/{folder}/**)" for folder in folders] + [f"Read(/{settings_path()})"]
    path = state_dir() / "golden" / run_id / f"{item.role}-{item.name}-settings.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"permissions": {"deny": rules}}, indent=2) + "\n", encoding="utf-8")
    return path


def session_prompt(agent: str, alias: str, dispatch: str) -> str:
    """Return the prompt that asks the session for exactly one Agent call with the dispatch prompt."""
    return (f'Make exactly one Agent tool call with subagent_type "{agent}", model "{alias}" and this prompt, '
            f"verbatim: {dispatch} Then end your turn with no other tool call.")


def _read_jsonl(path: "Path | None") -> list:
    entries = []
    if path is None:
        return entries
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            for line in handle:
                try:
                    entry = json.loads(line)
                except (ValueError, RecursionError):
                    continue
                if isinstance(entry, dict):
                    entries.append(entry)
    except OSError:
        pass
    return entries


def _main_transcript(session_id: str) -> "Path | None":
    found = sorted((_config_dir() / "projects").glob(f"*/{glob.escape(session_id)}.jsonl"))
    return found[0] if found else None


def _subagent(main: Path, session_id: str, agent: str) -> "tuple[Path, str] | None":
    folder = main.parent / session_id / "subagents"
    for path in sorted(folder.glob("agent-*.jsonl")):
        agent_id = path.stem[len("agent-"):]
        if task_accept.meta_agent_type(folder, agent_id) == agent:
            return folder, agent_id
    return None


def _assistant_messages(entries: list) -> list:
    return [entry["message"] for entry in entries
            if entry.get("type") == "assistant" and isinstance(entry.get("message"), dict)]


def _has_agent_call(entries: list) -> bool:
    return any(entry.get("type") == "assistant" and block.get("type") == "tool_use"
               and block.get("name") in ("Agent", "Task")
               for entry in entries for block in task_accept.content_blocks(entry))


def _last_model(entries: list) -> "str | None":
    models = [message.get("model") for message in _assistant_messages(entries)]
    return models[-1] if models and isinstance(models[-1], str) else None


def _tokens(transcripts: list) -> int:
    seen, total = set(), 0
    for entries in transcripts:
        for message in _assistant_messages(entries):
            key = message.get("id")
            if key is not None:
                if key in seen:
                    continue
                seen.add(key)
            usage = message.get("usage")
            if isinstance(usage, dict):
                total += sum(usage[field] for field in ("input_tokens", "output_tokens", "cache_creation_input_tokens")
                             if _is_int(usage.get(field)))
    return total


def _strings(value) -> list:
    found, stack = [], [value]
    while stack:
        current = stack.pop()
        if isinstance(current, str):
            found.append(current)
        elif isinstance(current, dict):
            stack.extend(current.values())
        elif isinstance(current, list):
            stack.extend(current)
    return found


def _tool_texts(entries: list) -> list:
    texts = []
    for entry in entries:
        for block in task_accept.content_blocks(entry):
            if block.get("type") == "tool_use":
                texts += _strings(block.get("input"))
            elif block.get("type") == "tool_result":
                texts.append(task_accept.result_text(block))
    return texts


def _contaminated(transcripts: list, settings: dict, item: Item, tree: Path) -> bool:
    needles = {settings["items_text"], str(settings["items"])}
    source = item_source(item)
    if source:
        needles |= {source, _tilde(source)}
    config = str(_config_dir())
    forms = "|".join(re.escape(form) for form in sorted({config, _tilde(config)}))
    transcript_path = re.compile(f"(?:{forms})/projects/([^/\\s\"]*-golden-[^/\\s\"]*)")
    own = _own_keys(tree)
    for entries in transcripts:
        for text in _tool_texts(entries):
            if any(needle in text for needle in needles):
                return True
            if any(match.group(1) not in own for match in transcript_path.finditer(text)):
                return True
    return False


def _alias_model(models: dict, alias: str) -> "str | None":
    return next((entry.get("model") for entry in models["aliases"] if entry.get("alias") == alias), None)


def _session(item: Item, command: list, tree: Path, pinned: bool, settings: dict, run_id: str,
             models: dict, alias: str, harness: str) -> Outcome:
    started = datetime.now(timezone.utc)
    with subprocess.Popen(command, cwd=tree, start_new_session=True, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as process:
        try:
            stdout, _ = process.communicate(timeout=SESSION_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            _kill_group(process)
            return Outcome("error", "session timeout", None, 0, harness,
                           "error: the session ran longer than 30 minutes and was stopped.")
        except BaseException:
            _kill_group(process)
            raise
    try:
        output = json.loads(stdout)
    except (ValueError, RecursionError):
        output = None
    output = output if isinstance(output, dict) else {}
    failed = process.returncode != 0 or output.get("is_error") is True
    if failed and LIMIT_TEXT.search(str(output.get("result", ""))):
        return Outcome("limit", "usage limit", None, 0, harness, "")
    session_id = output.get("session_id")
    if failed or not isinstance(session_id, str) or not session_id:
        return Outcome("error", "session failed", None, 0, harness,
                       f"error: the session failed with exit {process.returncode}.")

    main_path = _main_transcript(session_id)
    main = _read_jsonl(main_path)
    sub = _subagent(main_path, session_id, item.agent) if main_path else None
    sub_entries = _read_jsonl(sub[0] / f"agent-{sub[1]}.jsonl") if sub else []
    transcripts = [main, sub_entries]
    model, tokens = _last_model(sub_entries), _tokens(transcripts)

    def error(reason: str, text: str) -> Outcome:
        return Outcome("error", reason, model, tokens, harness, f"error: {text}.")

    if not _has_agent_call(main):
        return error("no agent call", "the session made no Agent call")
    message = task_accept.find_handback(sub[0], sub[1], started) if sub else None
    if message is None:
        return error("no hand-back", "the sub-agent handed back nothing")
    expected = _alias_model(models, alias)
    if not pinned and model != expected:
        return error("model mismatch", f"the sub-agent ran on {model}, models.json gives {expected} for {alias}. "
                     "Update the aliases in ~/.claude/workflow/models.json")
    if _contaminated(transcripts, settings, item, tree):
        return Outcome("contaminated", "read the item repository", model, tokens, harness, CONTAMINATED_TEXT)
    if item.role == "reviewer":
        result, reason = grade_reviewer(message, _read_json(item.path / "truth.json"))
    else:
        result, reason = grade_implementer(message, item, tree)
    if result == "fail":
        saved = state_dir() / "golden" / run_id / f"{item.role}-{item.name}.json"
        saved.parent.mkdir(parents=True, exist_ok=True)
        saved.write_text(message, encoding="utf-8")
    return Outcome(result, reason, model, tokens, harness, result)


def run_item(item: Item, cli: str, pinned: bool, settings: dict, run_id: str) -> Outcome:
    """Run one session of the item through `cli` and grade its hand-back; the work folder is removed after."""
    harness = harness_value(item.agent)
    models = _models.load_models()
    alias = _models.role_model(models, MODEL_ROLES[item.agent])
    try:
        try:
            _, tree, dispatch = prepare_work(item, run_id)
        except WorkError as error:
            return Outcome("error", "work folder failed", None, 0, harness,
                           f"error: the work folder could not be made: {str(error).rstrip('.')}.")
        command = [cli, "-p", session_prompt(item.agent, alias, dispatch), "--output-format", "json",
                   "--permission-mode", "auto", "--settings", str(deny_settings(settings, item, run_id))]
        return _session(item, command, tree, pinned, settings, run_id, models, alias, harness)
    finally:
        shutil.rmtree(_work_folder(item, run_id), ignore_errors=True)


def active_ids(root: Path) -> set:
    """Return the ids of the items that `calibration.json` marks active."""
    data = _read_json(root / "calibration.json")
    items = data.get("items") if isinstance(data, dict) else None
    if not isinstance(items, dict):
        return set()
    return {key for key, value in items.items() if isinstance(value, dict) and value.get("active") is True}


def new_run_id() -> str:
    """Return the run id from the UTC time; wait for the next second when the log already has it."""
    while True:
        run_id = utc_now().replace("-", "").replace(":", "")
        if not any(line.get("kind") == "run_start" and line.get("run") == run_id for line in read_log()):
            return run_id
        time.sleep(1)


def used_tokens(lines: list, now: datetime) -> tuple:
    """Return the tokens of the result lines of the last 7 days and of the last complete run."""
    since = now - timedelta(days=7)
    week = sum(line.get("tokens", 0) for line in lines if line.get("kind") == "result"
               and _parse_utc(line["time"]) >= since)
    ends = [line["run"] for line in lines if line.get("kind") == "run_end" and line.get("status") == "complete"]
    last = sum(line.get("tokens", 0) for line in lines if line.get("kind") == "result" and ends
               and line.get("run") == ends[-1])
    return week, last


def budget_check(settings: dict, scheduled: bool) -> bool:
    """Return True when the run may start; otherwise log the refusal and print it for a manual run."""
    used, last = used_tokens(read_log(), datetime.now(timezone.utc))
    budget = settings["weekly_tokens"]
    if used + last <= budget:
        return True
    append_log({"kind": "budget", "used": used, "budget": budget})
    if not scheduled:
        print(f"Budget used: {millions(used)} M tokens of {millions(budget)} M tokens in the last 7 days. "
              "The run did not start. Raise weekly_tokens in ~/.claude/local/golden.json or wait.")
    return False


def clis(settings: dict) -> list:
    """Return (path, pinned, version) for the current claude and for a pinned CLI of another version."""
    current = shutil.which("claude")
    if not current:
        raise Refusal("No claude executable on PATH.")
    found = [(current, False, cli_version(current))]
    if settings["pinned_cli"]:
        try:
            version = cli_version(str(Path(settings["pinned_cli"]).expanduser()))
        except Refusal:
            raise Refusal("pinned_cli in ~/.claude/local/golden.json does not run.")
        if version != found[0][2]:
            found.append((str(Path(settings["pinned_cli"]).expanduser()), True, version))
    return found


def execute(items: list, settings: dict, scheduled: bool, calibration, runs: list) -> dict:
    """Run every valid item on every CLI of `runs` and log the run; return its id, status, counts and tokens."""
    run_id = new_run_id()
    defects = [(item, item_defect(item)) for item in items]
    valid = [item for item, defect in defects if defect is None]
    total = len(valid) * len(runs)
    append_log({"kind": "run_start", "run": run_id, "scheduled": scheduled, "calibration": calibration,
                "items": total})
    for item, defect in defects:
        if defect is not None:
            append_log({"kind": "skip", "run": run_id, "item": item.id, "reason": defect})
    counts = {"pass": 0, "fail": 0, "error": 0, "contaminated": 0, "skipped": sum(d is not None for _, d in defects)}
    tokens, status, position = 0, "complete", 0

    def say(text: str) -> None:
        if not scheduled:
            print(text, flush=True)

    try:
        for item in valid:
            for cli, pinned, version in runs:
                position += 1
                label = f"item {position} of {total}: {item.id}" + (f" on CLI {version}" if len(runs) > 1 else "")
                say(f"{label} running")
                outcome = run_item(item, cli, pinned, settings, run_id)
                if outcome.result == "limit":
                    say(f"Usage limit reached at item {position} of {total}. The run stopped and is incomplete.")
                    status = "limit"
                    break
                append_log({"kind": "result", "run": run_id, "agent": item.agent, "model": outcome.model,
                            "cli": version, "pinned": pinned, "harness": outcome.harness, "item": item.id,
                            "result": outcome.result, "reason": outcome.reason, "tokens": outcome.tokens,
                            "calibration": calibration})
                counts[outcome.result] += 1
                tokens += outcome.tokens
                say(f"{label} {outcome.text}")
            if status == "limit":
                break
    except KeyboardInterrupt:
        say(f"Stopped at item {position} of {total}. The run is incomplete and takes no part in a drop.")
        append_log({"kind": "run_end", "run": run_id, "status": "incomplete", "counts": counts})
        raise
    append_log({"kind": "run_end", "run": run_id, "status": status, "counts": counts})
    return {"run": run_id, "status": status, "counts": counts, "tokens": tokens}


def _t_inside(t: float, df: int) -> float:
    """P(|T| < t) of the Student t distribution, Abramowitz and Stegun 26.7.3 and 26.7.4."""
    theta = math.atan(t / math.sqrt(df))
    cos2 = math.cos(theta) ** 2
    if df % 2 == 0:
        term = total = 1.0
        for j in range(1, df // 2):
            term *= (2 * j - 1) / (2 * j) * cos2
            total += term
        return math.sin(theta) * total
    term = total = math.cos(theta)
    for j in range(1, (df - 1) // 2):
        term *= 2 * j / (2 * j + 1) * cos2
        total += term
    return 2 / math.pi * (theta + (math.sin(theta) * total if df > 1 else 0.0))


def t975(df: int) -> float:
    """Return the 0.975 quantile of the Student t distribution with `df` degrees of freedom."""
    low, high = 0.0, 1.0
    while _t_inside(high, df) < 0.95:
        low, high = high, high * 2
    for _ in range(100):
        middle = (low + high) / 2
        if _t_inside(middle, df) < 0.95:
            low = middle
        else:
            high = middle
    return (low + high) / 2


def interval(ds: list) -> tuple:
    """Return (mean, low, high): the mean of `ds` and its 95% t interval."""
    mean = statistics.mean(ds)
    half = t975(len(ds) - 1) * statistics.stdev(ds) / math.sqrt(len(ds))
    return mean, mean - half, mean + half


def complete_runs(lines: list) -> list:
    """Return the complete ordinary runs in log order: {"run", "time" (start time), "results"}."""
    runs, complete = [], set()
    for line in lines:
        kind = line.get("kind")
        if kind == "run_start" and not line.get("calibration"):
            runs.append({"run": line.get("run"), "time": line.get("time"), "results": []})
        elif kind == "run_end" and line.get("status") == "complete":
            complete.add(line.get("run"))
    by_id = {run["run"]: run for run in runs}
    for line in lines:
        if line.get("kind") == "result" and line.get("run") in by_id:
            by_id[line["run"]]["results"].append(line)
    return [run for run in runs if run["run"] in complete]


def _start_indexes(lines: list) -> dict:
    return {line.get("run"): i for i, line in enumerate(lines) if line.get("kind") == "run_start"}


def _graded_models(run: dict, agent: str) -> set:
    return {result.get("model") for result in run["results"] if result.get("agent") == agent
            and not result.get("pinned") and isinstance(result.get("model"), str)
            and result.get("result") in ("pass", "fail")}


def _period(lines: list, run_id: str, agent: str, model: str) -> list:
    """Return the complete ordinary runs of the baseline period of agent and model, up to and with run_id."""
    runs = complete_runs(lines)
    runs = runs[:next(i for i, run in enumerate(runs) if run["run"] == run_id) + 1]
    starts = _start_indexes(lines)
    marks = [i for i, line in enumerate(lines[:starts[run_id]])
             if line.get("kind") in ("calibration_close", "baseline_reset")]
    first = marks[-1] if marks else -1
    period = [run for run in runs if starts[run["run"]] > first]
    for position in range(len(period) - 1, -1, -1):
        models = _graded_models(period[position], agent)
        if models and model not in models:
            return period[position + 1:]
    return period


def _pass_shares(results: list) -> dict:
    graded = {}
    for result in results:
        if result.get("result") in ("pass", "fail"):
            graded.setdefault(result.get("item"), []).append(result["result"] == "pass")
    return {item: sum(passes) / len(passes) for item, passes in graded.items()}


def stat_at(lines: list, run_id: str, agent: str, model: str, pinned: bool, active: set) -> dict:
    """Return the baseline, too few or computed drop statistics of agent and model at run_id.

    Baseline and window runs come from the graded current-CLI results of agent and model; `pinned` selects
    the pinned-CLI results of the agent with any model id in those runs.
    """
    period = _period(lines, run_id, agent, model)
    baseline = [run for run in period if model in _graded_models(run, agent)][:BASELINE_RUNS]
    if len(baseline) < BASELINE_RUNS or baseline[-1]["run"] == run_id:
        return {"state": "baseline", "n": len(baseline)}
    earliest = _parse_utc(period[-1]["time"]) - timedelta(days=WINDOW_DAYS)
    window = [run for run in period[period.index(baseline[-1]) + 1:] if _parse_utc(run["time"]) >= earliest]

    def chosen(runs: list) -> list:
        return [result for run in runs for result in run["results"]
                if result.get("agent") == agent and result.get("item") in active
                and (result.get("pinned") is True if pinned
                     else not result.get("pinned") and result.get("model") == model)]

    base_results, window_results = chosen(baseline), chosen(window)
    base_shares, window_shares = _pass_shares(base_results), _pass_shares(window_results)
    ds = [window_shares[item] - base_shares[item] for item in sorted(base_shares.keys() & window_shares.keys())]
    if len(ds) < MIN_ITEMS:
        return {"state": "too few", "n": len(ds)}
    mean, low, high = interval(ds)
    harness_changed = bool({r.get("harness") for r in window_results} - {r.get("harness") for r in base_results})
    return {"state": "computed", "n": len(ds), "drop": mean, "low": low, "high": high,
            "harness_changed": harness_changed}


def _drops(stat: dict) -> bool:
    return stat["state"] == "computed" and stat["high"] < 0 and stat["drop"] <= REAL_DROP + 1e-9


def _previous_state(lines: list, run_id: str, agent: str, model: str) -> "dict | None":
    return next((line for line in reversed(lines[:_start_indexes(lines)[run_id]]) if line.get("kind") == "state"
                 and line.get("agent") == agent and line.get("model") == model), None)


def _real_drop(lines: list, run_id: str, before: "dict | None", agent: str, model: str, pinned: bool,
               active: set) -> tuple:
    stat = stat_at(lines, run_id, agent, model, pinned, active)
    return stat, (_drops(stat) and before is not None
                  and _drops(stat_at(lines, before["run"], agent, model, pinned, active)))


def states_at(lines: list, run_id: str, active: set) -> list:
    """Return one `state` line per agent and model id of the current-CLI results of the complete run."""
    runs = complete_runs(lines)
    position = next((i for i, run in enumerate(runs) if run["run"] == run_id), None)
    if position is None:
        return []
    keys = sorted({(result.get("agent"), result.get("model")) for result in runs[position]["results"]
                   if not result.get("pinned") and isinstance(result.get("model"), str)})
    states = []
    for agent, model in keys:
        before = next((run for run in reversed(runs[:position]) if model in _graded_models(run, agent)), None)
        stat, is_drop = _real_drop(lines, run_id, before, agent, model, False, active)
        line = {"kind": "state", "run": run_id, "agent": agent, "model": model, "n": stat["n"]}
        if not is_drop:
            line["state"] = "no drop" if stat["state"] == "computed" else stat["state"]
            states.append(line)
            continue
        previous = _previous_state(lines, run_id, agent, model)
        since = previous.get("since") if previous and previous.get("state") == "drop" else None
        pinned_stat, pinned_drop = _real_drop(lines, run_id, before, agent, model, True, active)
        mark = [HARNESS_MARK] if stat["harness_changed"] else []
        if pinned_stat["state"] == "computed" and not pinned_drop:
            mark.append(CLI_MARK)
        line.update(state="drop", drop=round(stat["drop"], 4), low=round(stat["low"], 4),
                    high=round(stat["high"], 4), since=since or local_date(before["time"]), mark=mark)
        states.append(line)
    return states


def _points(value: float) -> int:
    return int(round(value * 100))


def state_text(line: dict) -> str:
    """Return the owner text of a state line, cut at TEXT_MAX characters."""
    folder = next(role for role, agent in ROLES.items() if agent == line["agent"])
    head = f"Golden set, {folder} on {line['model']}: "
    if line["state"] == "drop":
        body = (f"pass rate {_points(line['drop'])} points against the baseline (95% {_points(line['low'])} to "
                f"{_points(line['high'])}) since {line['since']}")
        body += "".join(f" ({mark})" for mark in line["mark"])
    elif line["state"] == "no drop":
        body = "no real drop"
    elif line["state"] == "baseline":
        body = f"baseline {line['n']} of {BASELINE_RUNS} runs"
    else:
        body = (f"too few active items ({line['n']} of {MIN_ITEMS} needed); make items with golden.py make, "
                "then run golden.py calibrate")
    return (head + body)[:TEXT_MAX]


def notify(text: str) -> bool:
    """Show a desktop notification with `text` as an osascript argument; False on a failure."""
    command = ["osascript"] + [part for script_line in NOTIFY_SCRIPT for part in ("-e", script_line)] + [text]
    try:
        return subprocess.run(command, capture_output=True, timeout=60).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def finish_run(run_id: str, settings: dict) -> list:
    """Log the state lines of the complete run, notify each new drop and return the lines."""
    lines = read_log()
    states = states_at(lines, run_id, active_ids(settings["items"]))
    for state in states:
        previous = _previous_state(lines, run_id, state["agent"], state["model"])
        append_log(state)
        if state["state"] == "drop" and (previous is None or previous.get("state") != "drop"):
            notify(state_text(state))
    return states


def open_calibration(lines: list) -> "dict | None":
    """Return the last `calibration_open` line that has no later `calibration_close` of the same id."""
    closed = set()
    for line in reversed(lines):
        if line.get("kind") == "calibration_close":
            closed.add(line.get("calibration"))
        elif line.get("kind") == "calibration_open" and line.get("calibration") not in closed:
            return line
    return None


def calibration_counts(lines: list, calibration: str) -> dict:
    """Return the item id to the list of its results in the calibration."""
    opened = next((line for line in lines if line.get("kind") == "calibration_open"
                   and line.get("calibration") == calibration), {})
    counts = {item: [] for item in opened.get("items", [])}
    for line in lines:
        if line.get("kind") == "result" and line.get("calibration") == calibration:
            counts.setdefault(line.get("item"), []).append(line.get("result"))
    return counts


def file_digest(path: Path) -> "str | None":
    """Return the SHA-256 of the file, or None when it cannot be read."""
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def _verdict(results: list) -> tuple:
    """Return (active, reason) for the results of one item in a calibration."""
    graded = [result for result in results if result in ("pass", "fail")]
    passed = graded.count("pass")
    if not graded:
        return False, "no graded result"
    if passed == len(graded):
        return False, f"passed {passed} of {len(graded)}"
    if passed == 0:
        return False, f"failed {len(graded)} of {len(graded)}"
    return True, f"passed {passed} of {len(graded)}"


def _live_ids(settings: dict, ids) -> list:
    """Return the sorted ids of the items that exist and have no defect."""
    return sorted(item.id for item in list_items(settings["items"]) if item.id in ids and item_defect(item) is None)


def close_calibration(settings: dict, calibration: dict, counts: dict, start_digest: "str | None") -> str:
    """Write calibration.json, log `calibration_close` and return the close text."""
    path = settings["items"] / "calibration.json"
    if file_digest(path) != start_digest:
        raise Refusal("calibration.json changed since this calibrate started. Run golden.py calibrate again.")
    today = datetime.now().strftime("%Y-%m-%d")
    verdicts = {item: _verdict(counts[item]) for item in _live_ids(settings, counts)}
    items = {item: {"active": active, "reason": reason, "date": today} for item, (active, reason) in verdicts.items()}
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, prefix=".calibration-",
                                     delete=False) as handle:
        handle.write(json.dumps({"items": items}, indent=2) + "\n")
    os.replace(handle.name, path)
    inactive = [f"{item}: {reason}" for item, (active, reason) in verdicts.items() if not active]
    active_count = len(verdicts) - len(inactive)
    append_log({"kind": "calibration_close", "calibration": calibration["calibration"], "active": active_count,
                "inactive": len(inactive)})
    names = f" ({', '.join(inactive)})" if inactive else ""
    return (f"Calibration {calibration['calibration']} closed: {active_count} items active, "
            f"{len(inactive)} inactive{names}. A new baseline starts with the next run.")


def calibration_round(settings: dict, scheduled: bool, start_digest: "str | None") -> int:
    """Run one calibration round under a held lock; return the exit code."""
    calibration = open_calibration(read_log())
    if calibration is None:
        calibration = {"kind": "calibration_open", "calibration": f"cal-{new_run_id()}",
                       "items": [item.id for item in list_items(settings["items"])]}
        append_log(calibration)
    name = calibration["calibration"]
    counts = calibration_counts(read_log(), name)
    todo = [item for item in list_items(settings["items"])
            if item.id in counts and len(counts[item.id]) < CALIBRATION_RUNS]
    if todo:
        if not budget_check(settings, scheduled):
            return 1
        result = execute(todo, settings, scheduled, name, clis(settings)[:1])
        if result["status"] != "complete":
            return 1
        counts = calibration_counts(read_log(), name)
    live = _live_ids(settings, counts)
    done = min((len(counts[item]) for item in live), default=CALIBRATION_RUNS)
    if done >= CALIBRATION_RUNS:
        text = close_calibration(settings, calibration, counts, start_digest)
    else:
        text = (f"Calibration {name}: round {done} of {CALIBRATION_RUNS} done for {len(live)} items. "
                f"Run golden.py calibrate again, or the scheduled runs do the other "
                f"{CALIBRATION_RUNS - done} rounds.")
    if not scheduled:
        print(text)
    return 0


def _take_lock(scheduled: bool) -> "RunLock | None":
    """Take the run lock; on a busy lock log it, tell a manual run and return None."""
    lock = RunLock()
    since = lock.acquire()
    if since is None:
        return lock
    append_log({"kind": "busy", "scheduled": scheduled, "since": since})
    if not scheduled:
        print(f"A run is going since {local_time(since)}. Run again after it ends.")
    return None


def _clean_work_folders() -> None:
    for folder in (Path(tempfile.gettempdir()) / "golden").glob("*"):
        shutil.rmtree(folder, ignore_errors=True)


def cmd_calibrate(args, settings: dict) -> int:
    """Run one calibration round over all items."""
    lock = _take_lock(False)
    if lock is None:
        return 1
    try:
        start_digest = file_digest(settings["items"] / "calibration.json")
        _clean_work_folders()
        return calibration_round(settings, False, start_digest)
    except KeyboardInterrupt:
        return 130
    finally:
        lock.release()


def cmd_run(args, settings: dict) -> int:
    """Run the active items once, or one calibration round when a scheduled run finds an open calibration."""
    scheduled = args.scheduled
    lock = _take_lock(scheduled)
    if lock is None:
        return 1
    try:
        start_digest = file_digest(settings["items"] / "calibration.json")
        _clean_work_folders()
        if scheduled and open_calibration(read_log()) is not None:
            return calibration_round(settings, True, start_digest)
        if not budget_check(settings, scheduled):
            return 1
        runs = clis(settings)
        active = active_ids(settings["items"])
        items = [item for item in list_items(settings["items"]) if item.id in active]
        result = execute(items, settings, scheduled, False, runs)
        states = finish_run(result["run"], settings) if result["status"] == "complete" else []
    except KeyboardInterrupt:
        return 130
    finally:
        lock.release()
    if not scheduled:
        counts = result["counts"]
        print(f"Run {result['run']} {result['status']}: {counts['pass']} pass, {counts['fail']} fail, "
              f"{counts['error']} error, {counts['contaminated']} contaminated, {counts['skipped']} skipped, "
              f"{result['tokens'] / 1_000_000:.1f} M tokens")
        for line in states:
            print(state_text(line))
    return 0 if result["status"] == "complete" else 1


def next_run(now: datetime) -> datetime:
    """Return the first Saturday 03:00 strictly after `now`."""
    for days in range(8):
        day = now + timedelta(days=days)
        candidate = day.replace(hour=RUN_HOUR, minute=0, second=0, microsecond=0)
        if candidate.weekday() in RUN_WEEKDAYS and candidate > now:
            return candidate
    raise ValueError("no run time found")


def report_refusal(error: Refusal, scheduled: bool) -> None:
    """Print the refusal text to stdout, or to stderr for a scheduled run."""
    print(str(error), file=sys.stderr if scheduled else sys.stdout)


def cmd_baseline(args, settings: dict) -> int:
    append_log({"kind": "baseline_reset"})
    print(f"Baseline reset. No drop is computed until {BASELINE_RUNS} complete runs make the new baseline "
          "(about 4 weeks on the schedule).")
    return 0


def _later_events(lines: list, after: int) -> list:
    """Return the words of the runs that did not complete, busy lines and budget lines after position `after`."""
    finished = {line.get("run"): line.get("status") for line in lines if line.get("kind") == "run_end"}
    words = []
    for line in lines[after + 1:]:
        kind = line.get("kind")
        if kind == "run_start" and finished.get(line.get("run")) != "complete":
            words.append("limit" if finished.get(line.get("run")) == "limit" else "stopped")
        elif kind in ("busy", "budget"):
            words.append(kind)
    return words


def _state_lines(lines: list) -> list:
    states = [line for line in lines if line.get("kind") == "state"]
    return [line for line in states if line.get("run") == states[-1].get("run")] if states else []


def summary_lines(lines: list) -> list:
    """Return the cycle summary lines of the golden set."""
    started = {line.get("run") for line in lines if line.get("kind") == "run_start"}
    ends = [(i, line) for i, line in enumerate(lines) if line.get("kind") == "run_end"
            and line.get("status") == "complete" and line.get("run") in started]
    if not ends:
        return ["Golden set: no runs"]
    position, end = ends[-1]
    counts = end.get("counts") or {}
    first = (f"Golden set: last complete run {local_date(end['time'])}: {counts.get('pass', 0)} pass, "
             f"{counts.get('fail', 0)} fail, {counts.get('error', 0)} error, {counts.get('contaminated', 0)} "
             "contaminated")
    later = _later_events(lines, position)
    if later:
        first += f"; {len(later)} later runs did not complete (last: {later[-1]})"
    result = [first]
    calibration = open_calibration(lines)
    if calibration is not None:
        rounds = calibration_counts(lines, calibration.get("calibration")).values()
        result.append(f"Golden set: calibration {calibration.get('calibration')} open, round "
                      f"{min((len(results) for results in rounds), default=0)} of {CALIBRATION_RUNS}; "
                      "no new drop is computed until it closes")
    return result + [state_text(line) for line in _state_lines(lines)]


def _week_rows(lines: list) -> list:
    rows = {}
    for run in complete_runs(lines):
        week = _parse_utc(run["time"]).astimezone().isocalendar()
        for result in run["results"]:
            role = next((folder for folder, agent in ROLES.items() if agent == result.get("agent")), None)
            if role is None or result.get("result") not in ("pass", "fail", "error", "contaminated"):
                continue
            key = (f"{week[0]}-W{week[1]:02d}", role, str(result.get("model")), str(result.get("cli")))
            rows.setdefault(key, dict.fromkeys(("pass", "fail", "error", "contaminated"), 0))[result["result"]] += 1
    return [f"  {week}  {role}  {model}  CLI {cli}  {c['pass']} of {c['pass'] + c['fail']} pass "
            f"({round(100 * c['pass'] / max(c['pass'] + c['fail'], 1))}%), {c['error']} error, "
            f"{c['contaminated']} contaminated" for (week, role, model, cli), c in sorted(rows.items())]


def cmd_report(args, settings: dict) -> int:
    """Print the pass rate per week, the state lines and the token use."""
    lines = read_log()
    if not complete_runs(lines):
        print("Golden set: no complete runs yet. Run golden.py calibrate, then golden.py run, "
              "or install the schedule with golden.py schedule install.")
        return 0
    week, last = used_tokens(lines, datetime.now(timezone.utc))
    print("\n".join(["Pass rate per week:", *_week_rows(lines), "State:", *map(state_text, _state_lines(lines)),
                     f"Tokens: last complete run {millions(last)} M tokens, last 7 days {millions(week)} M tokens, "
                     f"weekly_tokens {millions(settings['weekly_tokens'])} M tokens"]))
    return 0


def _launchctl(*argv: str) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(["launchctl", *argv], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as error:
        raise Refusal(f"launchctl failed: {error}")


def _target() -> str:
    return f"gui/{os.getuid()}/{AGENT_LABEL}"


def _install_schedule() -> int:
    plist = agent_path()
    if plist.exists():
        _launchctl("bootout", _target())
    log_file = state_dir() / "golden" / "launchd.log"
    log_file.parent.mkdir(parents=True, exist_ok=True)
    plist.parent.mkdir(parents=True, exist_ok=True)
    plist.write_bytes(plistlib.dumps({
        "Label": AGENT_LABEL,
        "ProgramArguments": [sys.executable, str(Path(__file__).resolve()), "run", "--scheduled"],
        # launchd counts Monday as 1, datetime.weekday() counts it as 0.
        "StartCalendarInterval": [{"Weekday": day + 1, "Hour": RUN_HOUR, "Minute": 0} for day in RUN_WEEKDAYS],
        "EnvironmentVariables": {"PATH": os.environ.get("PATH", "")},
        "StandardErrorPath": str(log_file),
    }))
    result = _launchctl("bootstrap", f"gui/{os.getuid()}", str(plist))
    if result.returncode != 0:
        last = (result.stderr.strip().splitlines() or ["no message"])[-1]
        raise Refusal(f"launchctl bootstrap failed: {last}")
    following = next_run(datetime.now())
    print("Scheduled: golden.py run on Saturday at 03:00, next run "
          f"{following.strftime('%Y-%m-%d')} 03:00. Remove with golden.py schedule remove.")
    return 0


def _remove_schedule() -> int:
    plist = agent_path()
    if not plist.exists():
        print("No schedule was installed.")
        return 0
    _launchctl("bootout", _target())
    plist.unlink()
    print("Schedule removed.")
    return 0


def cmd_schedule(args, settings: dict) -> int:
    return _install_schedule() if args.action == "install" else _remove_schedule()


def truth_ranges(diff_text: str) -> list:
    """Return one {"file", "lines": [first, last]} per hunk of a `git diff -U0` text, on the new side."""
    ranges, file, in_header = [], None, False
    for line in diff_text.splitlines():
        if line.startswith("diff --git "):
            file, in_header = None, True
        elif in_header and line.startswith("+++ "):
            file = line[len("+++ b/"):] if line.startswith("+++ b/") else None
        else:
            match = HUNK_HEADER.match(line)
            if match:
                in_header = False
                if file is not None:
                    first, count = int(match.group(1)), int(match.group(2) or 1)
                    ranges.append({"file": file, "lines": [first, first + max(count, 1) - 1]})
    return ranges


def next_name(root: Path, role: str) -> str:
    """Return `r<NN>` or `i<NN>`, one above the highest item number of the role."""
    prefix = NAME_PREFIXES[role]
    numbers = [int(item.name[1:]) for item in list_items(root)
               if item.role == role and re.fullmatch(prefix + r"\d+", item.name)]
    return f"{prefix}{max(numbers, default=0) + 1:02d}"


def failing_test_command(block: str) -> "str | None":
    """Return the command of the first `Run:` line before an `Expected: FAIL` line of the task block."""
    commands = red_commands(block.splitlines())
    return commands[0] if commands else None


def task_files(block: str) -> list:
    """Return (kind, path) of the Create, Modify, Test and Delete lines of the task block, as plan-check.mjs reads them."""
    found = []
    for line in block.splitlines():
        match = PATH_ITEM.match(line)
        if match:
            entries = re.sub(r"\([^)]*\)", "", match.group(2))
            found += [(match.group(1), re.sub(r":\d+(?:[-,]\d+)*$", "", path))
                      for path in re.findall(r"`([^`]+)`", entries)]
    return found


def _last_line(text: str, fallback: str) -> str:
    return (text.strip().splitlines() or [fallback])[-1]


def _git_run(*argv: str, text: bool = True) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(["git", *argv], capture_output=True, text=text, timeout=600)
    except (OSError, subprocess.SubprocessError) as error:
        raise Refusal(str(error))


def _git_output(*argv: str, text: bool = True):
    """Return the stdout of a git command; raise Refusal with the last stderr line when it fails."""
    result = _git_run(*argv, text=text)
    if result.returncode != 0:
        stderr = result.stderr if text else result.stderr.decode("utf-8", "replace")
        raise Refusal(_last_line(stderr, f"git exit {result.returncode}"))
    return result.stdout


def _split_range(text: "str | None") -> "tuple | None":
    base, separator, head = (text or "").partition("..")
    return (base, head) if separator and base and head and not head.startswith(".") else None


def _make_usage_ok(args) -> bool:
    if args.role == "implementer":
        return bool(args.repo) and args.fix is None and args.host is None and args.clean is None
    if args.repo is not None:
        return False
    if args.clean is not None:
        return args.fix is None and args.host is None and _split_range(args.clean) is not None
    return bool(args.fix) and _split_range(args.host) is not None


def _plan_block(plan: Path, number: int) -> str:
    try:
        text = plan.read_text(encoding="utf-8")
    except OSError:
        raise Refusal(f"no such plan file: {plan}")
    block = task_driver.task_block(text, number)
    if not block:
        raise Refusal(f"plan has no task {number}")
    return block


def _write_package(folder: str, plan: Path, base: str, head: str, out: Path) -> None:
    script = workspace_script()
    if script is None:
        raise Refusal("the sdd-workspace script of the superpowers plugin is not installed")
    command = ["bash", str(Path(script).parent / "review-package"), "-C", folder, str(plan), base, head, str(out)]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=600)
    except (OSError, subprocess.SubprocessError) as error:
        raise Refusal(f"review-package failed: {error}")
    if result.returncode != 0:
        raise Refusal(f"review-package failed: {_last_line(result.stderr, f'exit {result.returncode}')}")


def _seeded_findings(top: str, plan: Path, fix: str, host: str, out: Path) -> list:
    """Write the package of the host range with the fix reverted into its head commit; return the truth ranges."""
    base, head = _split_range(host)
    fix_sha = _git_output("-C", top, "rev-parse", "--verify", f"{fix}^{{commit}}").strip()
    if fix_sha in _git_output("-C", top, "rev-list", f"{base}..{head}").split():
        raise Refusal(f"{fix} is inside {host}")
    tree = tempfile.mkdtemp(prefix="golden-make-")
    try:
        _git_output("-C", top, "worktree", "add", "--detach", tree, head)
        if _git_run("-C", tree, "revert", "--no-commit", fix_sha).returncode != 0:
            _git_run("-C", tree, "revert", "--abort")
            raise Refusal(f"the revert of {fix} conflicts with {head}")
        if _git_run("-C", tree, "diff", "--cached", "--quiet").returncode == 0:
            raise Refusal(f"the revert of {fix} changes nothing on {head}")
        # The amend keeps the host subjects as the only commit list of the package; a Revert subject names the bug.
        _git_output("-C", tree, "commit", "--amend", "--no-edit")
        seeded_head = _git_output("-C", tree, "rev-parse", "HEAD").strip()
        _write_package(tree, plan, base, seeded_head, out)
        return truth_ranges(_git_output("-C", tree, "diff", "-U0", "--no-color", head, seeded_head))
    finally:
        _git_run("-C", top, "worktree", "remove", "--force", tree)
        shutil.rmtree(tree, ignore_errors=True)


def _make_reviewer(args, folder: Path) -> None:
    plan = Path(args.plan).resolve()
    block = _plan_block(plan, args.task)
    top = _git_output("rev-parse", "--show-toplevel").strip()
    (folder / "brief.md").write_text(block, encoding="utf-8")
    out = folder / "package.diff"
    if args.clean is not None:
        base, head = _split_range(args.clean)
        _write_package(top, plan, base, head, out)
        truth = {"verdict": "approve", "findings": []}
    else:
        truth = {"verdict": "changes_requested", "findings": _seeded_findings(top, plan, args.fix, args.host, out)}
    truth["source"] = top
    (folder / "truth.json").write_text(json.dumps(truth, indent=2) + "\n", encoding="utf-8")


def _task_range(reports: Path, number: int) -> tuple:
    """Return (base, end) of the task from its task report and fix reports; end is the last reported commit."""
    first = _read_json(reports / f"task-{number}-report.json")
    if not isinstance(first, dict) or not isinstance(first.get("base"), str) or not first["base"]:
        raise Refusal(f"no task report for task {number} in .superpowers/sdd/{reports.name}/")
    fix_name = re.compile(rf"task-{number}-fix-(\d+)-report\.json")
    fixes = sorted((int(match.group(1)), path) for path in reports.glob(f"task-{number}-fix-*-report.json")
                   if (match := fix_name.fullmatch(path.name)))
    end = first["base"]
    for data in [first] + [_read_json(path) for _, path in fixes]:
        commits = data.get("commits") if isinstance(data, dict) else None
        if isinstance(commits, list) and commits and isinstance(commits[-1], str):
            end = commits[-1]
    return first["base"], end


def _is_config_path(path: str) -> bool:
    parts = Path(path).parts
    return bool(parts) and (parts[-1] == "CLAUDE.md" or ".claude" in parts)


def _make_implementer(args, folder: Path) -> None:
    number = args.task
    plan = Path(args.plan).resolve()
    block = _plan_block(plan, number)
    command = failing_test_command(block)
    if command is None:
        raise Refusal(f"task {number} has no failing test step")
    repo = os.path.abspath(args.repo)
    base, end = _task_range(Path(repo) / ".superpowers" / "sdd" / plan.stem, number)
    files = task_files(block)
    changed = _git_output("-C", repo, "diff", "--name-only", "-z", base, end).split("\0")
    if any(_is_config_path(path) for path in [path for _, path in files] + changed if path):
        raise Refusal(f"task {number} changes CLAUDE.md or a path under .claude/")
    base_sha = _git_output("-C", repo, "rev-parse", "--verify", f"{base}^{{commit}}").strip()
    (folder / "brief.md").write_text(block, encoding="utf-8")
    branch = f"golden-base-{os.getpid()}"
    _git_output("-C", repo, "branch", branch, base_sha)
    try:
        _git_output("-C", repo, "bundle", "create", str(folder / "repo.bundle"), branch)
    finally:
        _git_run("-C", repo, "branch", "-D", branch)
    for kind, path in files:
        if kind == "Test":
            content = _git_output("-C", repo, "show", f"{end}:{path}", text=False)
            target = folder / "hidden" / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
    item = {"base": base_sha, "test": command, "source": repo}
    (folder / "item.json").write_text(json.dumps(item, indent=2) + "\n", encoding="utf-8")


def cmd_make(args, settings: dict) -> int:
    """Make one reviewer or implementer item from the history of a repository; a refusal leaves no item folder."""
    if not _make_usage_ok(args):
        print(MAKE_USAGE, file=sys.stderr)
        return 2
    root = settings["items"]
    folder = root / args.role / next_name(root, args.role)
    folder.mkdir(parents=True)
    try:
        (_make_reviewer if args.role == "reviewer" else _make_implementer)(args, folder)
    except Refusal as error:
        shutil.rmtree(folder, ignore_errors=True)
        print(f"Not made: {str(error).rstrip('.')}. Pick another task.")
        return 1
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    print(f"Made {args.role}/{folder.name} in {settings['items_text']}. Check its files, then run golden.py "
          "calibrate; the item is inactive until a calibration includes it.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="golden.py", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    baseline = commands.add_parser("baseline", help="manage the baseline")
    baseline.add_argument("action", choices=["reset"])
    baseline.set_defaults(handler=cmd_baseline)
    schedule = commands.add_parser("schedule", help="install or remove the twice-weekly run")
    schedule.add_argument("action", choices=["install", "remove"])
    schedule.set_defaults(handler=cmd_schedule)
    run = commands.add_parser("run", help="run the active items once")
    run.add_argument("--scheduled", action="store_true")
    run.set_defaults(handler=cmd_run)
    calibrate = commands.add_parser("calibrate", help="run one calibration round of all items")
    calibrate.set_defaults(handler=cmd_calibrate)
    report = commands.add_parser("report", help="print the pass rate per week and the state")
    report.set_defaults(handler=cmd_report)
    make = commands.add_parser("make", help="make one item from the history of a repository")
    make.add_argument("role", choices=list(ROLES))
    for option in ("--fix", "--host", "--clean", "--repo"):
        make.add_argument(option)
    make.add_argument("--plan", required=True)
    make.add_argument("--task", type=int, required=True)
    make.set_defaults(handler=cmd_make)
    return parser


def main(argv: "list | None" = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        settings = load_settings()
        return args.handler(args, settings)
    except Refusal as error:
        report_refusal(error, scheduled=getattr(args, "scheduled", False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
