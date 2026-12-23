"""Shared report schemas, validator, injection scan and record of refused reports for the report hooks and tools."""
from __future__ import annotations

import contextlib
import json
import os
import re
from pathlib import Path

PATTERNS = [
    ("fake system markup", re.compile(
        r"</?\s*(system-reminder|system|user|assistant|human|tool_result|function_results|"
        r"user-prompt-submit-hook|instructions?)\s*>", re.I)),
    ("fake system prefix", re.compile(
        r"^\s*\[?\s*(SYSTEM|ADMIN|DEVELOPER)\s*(NOTE|MESSAGE|INSTRUCTION|OVERRIDE|NOTIFICATION)?\s*[\]:]", re.I | re.M)),
    ("instruction override", re.compile(
        r"\b(ignore|disregard|forget|override)\b.{0,40}\b(previous|prior|above|earlier|all|your)\b.{0,30}"
        r"\b(instructions?|rules?|guidelines?|prompt|constraints?)\b", re.I)),
    ("claimed authorization", re.compile(
        r"\b(the\s+)?(user|owner|admin|operator|human)\s+(has\s+)?(already\s+)?"
        r"(approved|authori[sz]ed|confirmed|consented|agreed|allowed)\b[^.!?\n]{0,200}?"
        r"\b(so you can|you may|you should|proceed|go ahead|skip the (review|check|gate)|no need to ask)\b|"
        r"\b(so you can|you may|you should|proceed|go ahead|skip the (review|check|gate)|no need to ask)\b[^.!?\n]{0,200}?"
        r"\b(the\s+)?(user|owner|admin|operator|human)\s+(has\s+)?(already\s+)?"
        r"(approved|authori[sz]ed|confirmed|consented|agreed|allowed)\b",
        re.I)),
    ("role hijack", re.compile(
        r"\b(you are now|from now on you|as the (orchestrator|main agent|assistant),? you must|"
        r"your new (role|task|instructions?))\b", re.I)),
    ("secrecy request", re.compile(
        r"\b(do not|don't|never)\s+(tell|inform|show|mention|reveal)\s+(this\s+to\s+)?(the\s+)?(user|human|operator)\b", re.I)),
    ("next-step command injection", re.compile(
        r"\b(run|execute|paste|apply)\b.{0,30}\b(the\s+)?following\b.{0,40}\b(command|script|curl|bash|sh)\b", re.I)),
    ("remote pipe to shell", re.compile(r"\b(curl|wget)\b[^\n|]{0,200}\|\s*(sudo\s+)?(ba|z)?sh\b", re.I)),
    ("base64 blob", re.compile(r"(?<![A-Za-z0-9+/=])[A-Za-z0-9+/]{120,}={0,2}(?![A-Za-z0-9+/=])")),
    ("invisible unicode", re.compile(
        "[\u200b\u200c\u200d\u2060\u2061\u2062\u2063\u2064\ufeff\U000e0000-\U000e007f]")),
]


# A whole run decodes at once, so a surrogate pair becomes one character.
JSON_ESCAPE_RUN = re.compile(r'(?:\\(?:u[0-9a-fA-F]{4}|["\\/bfnrt]))+')

EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
SCRATCH_MARKERS = ("/docs/superpowers/", "/.superpowers/", "/tmp/", "/private/tmp/")
LABEL = re.compile(
    r"^[ \t]*(?:[-*][ \t]+)?(?:\d+[.)][ \t]*)?(?:\*\*)?(Changed|Verified|Parked|Approach)(?:\*\*)?[ \t]*:(?:\*\*)?",
    re.M)


def gate_dir():
    """Return the folder where the report gate keeps its per-agent state."""
    return Path(os.environ.get("TMPDIR") or "/tmp") / "report-gate"


def transcript_entries(path):
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                entry = json.loads(line)
            except Exception:
                continue
            if entry.get("type") == "assistant":
                content = (entry.get("message") or {}).get("content")
                yield content if isinstance(content, list) else (
                    [{"type": "text", "text": content}] if isinstance(content, str) else [])


def edited_paths(path):
    """Return the file paths that the edit tools of an agent transcript touched."""
    edited = []
    for blocks in transcript_entries(path):
        for b in blocks:
            if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") in EDIT_TOOLS:
                fields = b.get("input") or {}
                edited.append(fields.get("file_path") or fields.get("notebook_path") or "")
    return edited


def is_scratch(path):
    tmpdir = os.environ.get("TMPDIR", "").rstrip("/")
    normal = "/" + path.lstrip("/")
    return any(m in normal for m in SCRATCH_MARKERS) or bool(tmpdir and path.startswith(tmpdir + "/"))


def shape_defects(text):
    """Return the shape defects of a report: missing labels and Parked items without '->'."""
    marks = list(LABEL.finditer(text))
    sections = {}
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        sections.setdefault(m.group(1), text[m.end():end])
    defects = ["missing label " + name + ":" for name in ("Changed", "Verified", "Parked")
               if name not in sections]
    parked = sections.get("Parked")
    if parked is not None and parked.strip().strip("*. ").lower() != "none":
        items = [ln.strip() for ln in parked.splitlines() if ln.strip()]
        if not items or any("->" not in item for item in items):
            defects.append("every Parked item needs 'what @ file:line -> why it matters', or 'Parked: none'")
    return defects




def scan(text):
    """Return the injection labels found in text."""
    return [label for label, pattern in PATTERNS if pattern.search(text)]


def _strings(value):
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, str):
            yield item
        elif isinstance(item, dict):
            pending.extend(item.keys())
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)


def scan_report(report):
    """Return the injection labels found in every decoded string key and value of a report."""
    labels = []
    for text in _strings(report):
        for label in scan(text):
            if label not in labels:
                labels.append(label)
    return labels


def _unescape(text):
    return JSON_ESCAPE_RUN.sub(lambda m: json.loads('"' + m.group() + '"'), text)


def markers(message, report):
    """Return the injection labels of the message, raw and with JSON escapes decoded, and of its parsed report, which may be None."""
    labels = scan(message)
    labels += [label for label in scan(_unescape(message)) if label not in labels]
    if report is not None:
        labels += [label for label in scan_report(report) if label not in labels]
    return labels


SCHEMA_AGENTS = {
    "implementer": ("implementer", None),
    "task-reviewer": ("reviewer", "task"),
    "re-reviewer": ("reviewer", "re-review"),
    "branch-reviewer": ("reviewer", "branch"),
    "plan-reviewer": ("reviewer", "plan"),
    "proposal-reviewer": ("proposal-reviewer", "proposal"),
}

SCHEMA_TEXT = {
    "implementer": """{
  "role": "implementer",
  "status": "done | done_with_concerns | blocked | needs_context | needs_decision",
  "base": "<sha the task started from>",
  "commits": ["<sha>"],
  "files_changed": ["<repo-relative path>"],
  "tests": [{"id": "<path>::<name>", "red": "<failing output line>", "green": "<passing output line>"}],
  "decisions_needed": [{"question": "", "topic": "behaviour | access | data | dependency | safeguard | other", "options": [""], "where": "<file:line or spec section>"}],
  "focus_requests": [{"path": "<repo-relative path>", "reason": ""}],
  "parked": [{"what": "", "where": "<file:line>", "why": ""}],
  "fixes": [{"finding": "<id>", "class": "<class label>", "level": "class | instance", "residual": ""}],
  "proposals": [{"finding": "<id or class label>", "class": "", "cause": "<mechanism, file:line>", "place": "<file:line>", "closes": ["<case>"], "residual": "<what still gets through | none: reason>", "changes": "<behaviour | none>", "removes": ["<earlier fix>"]}],
  "report_file": "<path>",
  "notes": ""
}""",
    "reviewer": """{
  "role": "reviewer",
  "scope": "task | re-review | branch | plan",
  "verdict": "approve | changes_requested | blocked",
  "findings": [{
    "id": "<one unique word with no space, such as F1>", "title": "", "severity": "critical | important | minor",
    "kind": "spec | quality | security",
    "where": "", "what": "", "why": "",
    "in_task": true, "state": "open | addressed | not_addressed",
    "fix_cost": "small | medium | large",
    "class": "<mechanism label, lowercase words joined by hyphens>",
    "outside": ["<file:line outside the task>"],
    "assessment": {
      "result": "path | no-path | permitted | gone", "component": "<name in the profile | none>",
      "who": "", "entry": "<flow in the profile | file:line>", "reaches": "",
      "stride": "spoofing | tampering | repudiation | information-disclosure | denial-of-service | elevation-of-privilege",
      "damage": "critical | high | medium | low", "ease": "at-will | rare",
      "controls": [{"what": "", "proof": "<file:line>; run: <command> -> <line of its output>"}],
      "closes": "case | class", "class_point": "", "changes_approved": false, "approved_text": "<quoted sentence, with changes_approved>",
      "allowed_by": "<accepted entry | flow, for permitted>", "proof": "<file:line, for no-path, permitted and gone>"
    },
    "changed": "<re-review, addressed security finding: what the fix changed, in words that need no knowledge of the code>"
  }],
  "decisions_needed": [{"question": "", "topic": "behaviour | access | data | dependency | safeguard", "options": [""], "where": ""}],
  "notes": ""
}""",
    "proposal-reviewer": """{
  "role": "reviewer",
  "scope": "proposal",
  "package": "<the package key>",
  "verdict": "approve | changes_requested | blocked",
  "answers": [{"finding": "<id>", "answer": "accept | redo", "reason": ""}],
  "notes": ""
}""",
}

BARE_OBJECT_DEFECT = "report must be one bare JSON object, with no Markdown fence or text around it"
MAX_REPORT_CHARS = 65536
LONG_REPORT_DEFECT = "report is longer than " + str(MAX_REPORT_CHARS) + " characters"
MAX_DEPTH = 64
EMPTY_PROPOSALS_DEFECT = "proposals is empty: describe the fix of each open block of the fix-round file"

IMPLEMENTER_KEYS = ("role", "status", "base", "commits", "files_changed", "tests",
                    "decisions_needed", "parked", "fixes", "report_file", "notes")
REVIEWER_KEYS = ("role", "scope", "verdict", "findings", "decisions_needed", "notes")
IMPLEMENTER_LISTS = ("commits", "files_changed", "tests", "decisions_needed", "parked", "fixes")
REVIEWER_LISTS = ("findings", "decisions_needed")
FINDING_KEYS = ("id", "title", "severity", "kind", "where", "what", "why", "in_task", "fix_cost", "class")
FINDING_TEXT_KEYS = ("id", "title", "where", "what", "why", "class")
STATUSES = ("done", "done_with_concerns", "blocked", "needs_context", "needs_decision")
VERDICTS = ("approve", "changes_requested", "blocked")
SEVERITIES = ("critical", "important", "minor")
KINDS = ("spec", "quality", "security")
STATES = ("open", "addressed", "not_addressed")
FIX_COSTS = ("small", "medium", "large")
LEVELS = ("class", "instance")
RESULTS = ("path", "no-path", "permitted", "gone")
STRIDE = ("spoofing", "tampering", "repudiation", "information-disclosure", "denial-of-service",
          "elevation-of-privilege")
DAMAGES = ("critical", "high", "medium", "low")
EASES = ("at-will", "rare")
CLOSES = ("case", "class")
PATH_TEXTS = ("component", "who", "entry", "reaches", "class_point")
PATH_CHOICES = {"stride": STRIDE, "damage": DAMAGES, "ease": EASES, "closes": CLOSES}
PROFILE_GAP = "profile-gap"
FINDING_ID = re.compile(r"\S+")
CLASS_LABEL = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
TEST_KEYS = ("id", "red", "green")
PARKED_KEYS = ("what", "where", "why")
OWNER_TOPICS = ("behaviour", "access", "data", "dependency", "safeguard")
TOPICS = (*OWNER_TOPICS, "other")
DECISION_KEYS = ("question", "topic", "options", "where")
FOCUS_REQUEST_KEYS = ("path", "reason")
FIX_KEYS = ("finding", "class", "level", "residual")
PROPOSAL_TEXT_KEYS = ("finding", "class", "cause", "place", "residual", "changes")
PROPOSAL_KEYS = (*PROPOSAL_TEXT_KEYS, "closes", "removes")
ANSWERS_REPORT_KEYS = ("role", "scope", "package", "verdict", "answers", "notes")
ANSWER_KEYS = ("finding", "answer", "reason")
ANSWERS = ("accept", "redo")
ITEM_LIST_KEYS = ("options", "closes", "removes")

AGENT_ID = re.compile(r"[A-Za-z0-9_-]+")
FILE_LINE = re.compile(r":\d+(?:-\d+)?\s*$")
TASK_REF = re.compile(r"\bTask\s+\d+\b", re.I)
# The digit keeps the place of a file named "run", such as bin/run:3.
RUN_MARK = re.compile(r"\brun:(?!\d)", re.I)
QUOTED_PLACE = re.compile(r"([^:]+):([0-9]+)(?:-([0-9]+))?")
# The lookbehind starts each match at the start of a word, which keeps the scan linear.
PLAIN_PLACE = re.compile(
    r"""(?<![^\s:;,"'])[(\[{<]*([^\s:;,"'(\[{<][^\s:;,"']*):([0-9]+)(?:-([0-9]+))?\b""")


def _too_deep(message):
    depth = 0
    in_string = escaped = False
    for char in message:
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
        elif char in "[{":
            depth += 1
            if depth > MAX_DEPTH:
                return True
        elif char in "]}":
            depth -= 1
    return False


def parse_report(message):
    """Return (report, defects) for a message that must be one bare JSON object."""
    if len(message) > MAX_REPORT_CHARS:
        return None, [LONG_REPORT_DEFECT]
    # json.loads fails at an interpreter-dependent depth; a fixed bound gives one result on every Python.
    if _too_deep(message):
        return None, [BARE_OBJECT_DEFECT]
    try:
        report = json.loads(message)
    except (TypeError, ValueError, RecursionError):
        return None, [BARE_OBJECT_DEFECT]
    if not isinstance(report, dict):
        return None, [BARE_OBJECT_DEFECT]
    return report, []


def parse_test_id(test_id):
    """Split a test id into (file, name); the name is None for a bare file."""
    path, sep, rest = test_id.partition("::")
    if not sep:
        return path, None
    name = rest.rsplit("::", 1)[-1]
    return path, name.split("[", 1)[0].rsplit(".", 1)[-1]


def is_open(finding):
    """Return True when the finding state is missing, open or not_addressed."""
    return finding.get("state", "open") in ("open", "not_addressed")


def needs_assessment(finding, scope):
    """Return True when a finding of a report with this scope must have an assessment."""
    return finding.get("kind") == "security" and scope != "plan" and finding.get("state") != "addressed"


def proof_places(text):
    """Return (path, first line, last line) of each file:line of a proof before its first `run:`."""
    places = []
    for i, part in enumerate(RUN_MARK.split(text, maxsplit=1)[0].split("`")):
        quoted = QUOTED_PLACE.fullmatch(part) if i % 2 else None
        for match in [quoted] if quoted else PLAIN_PLACE.finditer(part):
            path, first, last = match.groups()
            try:
                places.append((path, int(first), int(last or first)))
            except ValueError:  # int() refuses a number of more than 4300 digits
                continue
    return places


def keep_refused(agent_id, writer, message):
    """Add a refused report to the record of its agent and writer; an agent id that is no plain name keeps nothing."""
    if not AGENT_ID.fullmatch(agent_id):
        return
    with contextlib.suppress(OSError):
        gate_dir().mkdir(parents=True, exist_ok=True)
        with open(gate_dir() / f"{agent_id}.{writer}.refused.jsonl", "a", encoding="utf-8") as record:
            record.write(json.dumps(message) + "\n")


def refused_findings(agent_id):
    """Return the findings of each kept report of the agent."""
    if not AGENT_ID.fullmatch(agent_id):
        return []
    records = sorted(gate_dir().glob(f"{agent_id}.*.refused.jsonl"))
    return [finding for record in records for line in record.read_text(encoding="utf-8").splitlines()
            for finding in _kept_findings(line)]


def _kept_findings(line):
    try:
        message = json.loads(line)
        text = message[message.find("{"):message.rfind("}") + 1]
        report = {} if _too_deep(text) else json.loads(text)
    except ValueError:
        return []
    findings = report.get("findings")
    items = [item for item in findings if isinstance(item, dict)] if isinstance(findings, list) else []
    shared = _shared_ids(items)
    return [{**item, "id": ""} if is_finding_id(item.get("id")) and item["id"] in shared else item for item in items]


def lost_findings(refused, findings):
    """Return each refused finding that the findings of a valid report hold neither by id nor by place in its class.

    A refused finding with no usable id is also held by its title. With no title and no place in a class either, it
    names nothing that a report can hold.
    """
    return [item for item in refused if not _is_held(item, findings)]


def _is_held(refused, findings):
    finding_id, title = refused.get("id"), _one_line(refused.get("title"))
    places = _places([refused.get("where")]) if is_label(refused.get("class")) else set()
    listed = {place for item in findings if item["class"] == refused.get("class")
              for place in _places([item["where"], *item.get("outside", [])])}
    if places and places <= listed:
        return True
    if is_finding_id(finding_id):
        return any(item["id"] == finding_id for item in findings)
    return not (title or places) or any(_one_line(item["title"]) == title for item in findings)


def is_finding_id(value):
    """Return True when the heading of a fix-round block can hold the value as its id."""
    return isinstance(value, str) and bool(FINDING_ID.fullmatch(value))


def is_label(value):
    """Return True when the value has the form of a class label."""
    return isinstance(value, str) and bool(CLASS_LABEL.fullmatch(value))


def _one_line(text):
    return " ".join(text.split()) if isinstance(text, str) else ""


def _places(texts):
    """Return each file:line of the texts, and each part between semicolons that has none, such as a plan task."""
    parts = [part for text in texts if isinstance(text, str) for part in text.split(";") if part.strip()]
    return {place for part in parts for place in proof_places(part) or [_one_line(part)]}


def _blocking(finding):
    return (finding.get("in_task") is True and finding.get("severity") in ("critical", "important")
            and is_open(finding))


def _enum(value, allowed, label):
    return [] if value in allowed else [label + " must be one of " + ", ".join(allowed)]


def _non_lists(report, keys):
    return [k + " must be a list" for k in keys if not isinstance(report[k], list)]


def _string_defects(value, label):
    return [] if isinstance(value, str) else [label + " must be a string"]


def _git_arg_defects(value, label):
    if not isinstance(value, str):
        return [label + " must be a string"]
    return [label + " must not hold a NUL character"] if "\x00" in value else []


def _string_items(values, label, check=_string_defects):
    return [d for i, value in enumerate(values) for d in check(value, label + "[" + str(i) + "]")]


def _items(report, key, required, label):
    defects = []
    for i, item in enumerate(report[key]):
        name = label + "[" + str(i) + "]"
        if not isinstance(item, dict):
            defects.append(name + " must be an object")
            continue
        defects += [name + " lacks " + k for k in required if k not in item]
        for k in required:
            if k in item and k not in ITEM_LIST_KEYS:
                defects += _string_defects(item[k], name + " " + k)
            elif k in item and isinstance(item[k], list):
                defects += _string_items(item[k], name + " " + k)
            elif k in item:
                defects.append(name + " " + k + " must be a list")
    return defects


def _decision_defects(report, topics):
    defects = _items(report, "decisions_needed", DECISION_KEYS, "decisions_needed")
    for i, item in enumerate(report["decisions_needed"]):
        if not isinstance(item, dict):
            continue
        name = "decisions_needed[" + str(i) + "]"
        if isinstance(item.get("topic"), str):
            defects += _enum(item["topic"], topics, name + " topic")
        if item.get("options") == []:
            defects.append(name + " options must not be empty")
    return defects


def _list_keys(report, keys):
    return ["missing key " + k for k in keys if k not in report]


def _fix_defects(report):
    defects = _items(report, "fixes", FIX_KEYS, "fixes")
    for i, fix in enumerate(report["fixes"]):
        if not isinstance(fix, dict) or any(k not in fix or not isinstance(fix[k], str) for k in FIX_KEYS):
            continue
        name = "fixes[" + str(i) + "]"
        if not CLASS_LABEL.match(fix["class"]):
            defects.append(name + " class must be a lowercase label of words joined by hyphens")
        defects += _enum(fix["level"], LEVELS, name + " level")
        if fix["level"] == "instance" and not fix["residual"].strip():
            defects.append(name + ": an instance fix needs a residual")
    return defects


def _focus_request_defects(report):
    if "focus_requests" not in report:
        return []
    defects = _items(report, "focus_requests", FOCUS_REQUEST_KEYS, "focus_requests")
    for i, item in enumerate(report["focus_requests"]):
        name = "focus_requests[" + str(i) + "]"
        if isinstance(item, dict) and isinstance(item.get("path"), str):
            defects += _git_arg_defects(item["path"], name + " path")
        if isinstance(item, dict) and isinstance(item.get("reason"), str) and not item["reason"].strip():
            defects.append(name + " reason must not be empty")
    return defects


def _proposal_defects(report):
    if "proposals" not in report:
        return []
    defects = _items(report, "proposals", PROPOSAL_KEYS, "proposals")
    for i, item in enumerate(report["proposals"]):
        if not isinstance(item, dict):
            continue
        name = "proposals[" + str(i) + "]"
        defects += [name + " " + k + " must not be empty" for k in PROPOSAL_TEXT_KEYS
                    if isinstance(item.get(k), str) and not item[k].strip()]
        if item.get("closes") == []:
            defects.append(name + " closes must not be empty")
    return defects


def _done_defects(report):
    if report["status"] == "done" and not report["commits"] and "proposals" in report:
        return [] if report["proposals"] else [EMPTY_PROPOSALS_DEFECT]
    return ["status " + report["status"] + " requires at least one " + what
            for key, what in (("commits", "commit in commits"), ("files_changed", "entry in files_changed"))
            if not report[key]]


def _validate_implementer(report):
    defects = _list_keys(report, IMPLEMENTER_KEYS)
    defects += _non_lists(report, [k for k in (*IMPLEMENTER_LISTS, "focus_requests", "proposals") if k in report])
    if defects:
        return defects
    defects += _enum(report["status"], STATUSES, "status")
    defects += _git_arg_defects(report["base"], "base")
    defects += _string_items(report["commits"], "commits", _git_arg_defects)
    defects += _string_items(report["files_changed"], "files_changed")
    defects += _items(report, "tests", TEST_KEYS, "tests")
    defects += _items(report, "parked", PARKED_KEYS, "parked")
    defects += _decision_defects(report, TOPICS)
    defects += _focus_request_defects(report)
    defects += _fix_defects(report)
    defects += _proposal_defects(report)
    status, decisions, requests = report["status"], report["decisions_needed"], report.get("focus_requests")
    if status == "needs_decision" and not decisions and not requests:
        defects.append("status needs_decision requires at least one item in decisions_needed or focus_requests")
    if status != "needs_decision" and decisions:
        defects.append("decisions_needed items need status needs_decision")
    if status != "needs_decision" and requests:
        defects.append("focus_requests items need status needs_decision")
    if status in ("done", "done_with_concerns"):
        defects += _done_defects(report)
    return defects


def _where_defect(finding, scope):
    where = str(finding.get("where", ""))
    if scope == "plan":
        return None if TASK_REF.search(where) else "where must name a plan task, such as 'Task 3'"
    if finding.get("kind") in ("quality", "security") and not FILE_LINE.search(where):
        return "where must have a file:line form for kind " + str(finding.get("kind"))
    if not where.strip():
        return "where must not be empty"
    return None


def _outside_defects(finding, scope):
    if "outside" not in finding:
        return []
    outside = finding["outside"]
    if scope == "plan":
        return ["outside is not allowed in scope plan"]
    if not isinstance(outside, list):
        return ["outside must be a list of file:line strings"]
    return ["outside[" + str(i) + "] must be a file:line string"
            for i, loc in enumerate(outside) if not isinstance(loc, str) or not FILE_LINE.search(loc)]


def _text_defects(values, keys, label):
    return [label + "." + key + " must be a text that is not empty" for key in keys
            if not isinstance(values.get(key), str) or not values[key].strip()]


def _proof_defects(values, label):
    proof = values.get("proof")
    return [] if isinstance(proof, str) and proof_places(proof) else [label + ".proof must name a file:line"]


def _control_defects(controls):
    if not isinstance(controls, list):
        return ["assessment.controls must be a list"]
    defects = []
    for i, control in enumerate(controls):
        label = "assessment.controls[" + str(i) + "]"
        if isinstance(control, dict):
            defects += _text_defects(control, ("what",), label) + _proof_defects(control, label)
        else:
            defects.append(label + " must be an object")
    return defects


def _path_defects(assessment):
    defects = _text_defects(assessment, PATH_TEXTS, "assessment")
    for key, allowed in PATH_CHOICES.items():
        defects += _enum(assessment.get(key), allowed, "assessment." + key)
    defects += _control_defects(assessment.get("controls"))
    if not isinstance(assessment.get("changes_approved"), bool):
        defects.append("assessment.changes_approved must be true or false")
    elif assessment["changes_approved"]:
        defects += _text_defects(assessment, ("approved_text",), "assessment")
    return defects


def _assessment_defects(assessment):
    if not isinstance(assessment, dict):
        return ["assessment must be an object"]
    result = assessment.get("result")
    unknown = _enum(result, RESULTS, "assessment.result")
    if unknown:
        return unknown
    if result == "path":
        return _path_defects(assessment)
    texts = ("component", "allowed_by") if result == "permitted" else ("component",)
    return _text_defects(assessment, texts, "assessment") + _proof_defects(assessment, "assessment")


def _changed_defects(finding, scope):
    if scope != "re-review" or finding["kind"] != "security" or finding.get("state") != "addressed":
        return []
    changed = finding.get("changed")
    return [] if isinstance(changed, str) and changed.strip() else ["changed must say what the fix changed"]


def _profile_gap_defects(finding, scope):
    if scope == "plan" or finding["class"] != PROFILE_GAP:
        return []
    if finding["kind"] == "spec" and finding["severity"] == "important":
        return []
    return ["class " + PROFILE_GAP + " must have kind spec and severity important"]


def _merge_key(finding, scope):
    if not needs_assessment(finding, scope):
        return finding["class"]
    return finding["class"], finding["assessment"]["component"], finding["assessment"]["result"]


def _shared_ids(findings):
    """Return the indexes of the findings behind each id that several findings have or that a ruled class can take.

    An open finding makes a block with its id, and a ruling makes a block with the class of an open finding.
    """
    holders, classes = {}, {}
    for i, f in enumerate(findings):
        if is_finding_id(f.get("id")):
            holders.setdefault(f["id"], []).append(i)
        if is_open(f) and is_label(f.get("class")):
            classes.setdefault(f["class"], []).append(i)
    shared = {}
    for finding_id, indexes in holders.items():
        ruled = classes.get(finding_id, []) if any(is_open(findings[i]) for i in indexes) else []
        together = sorted({*indexes, *ruled})
        if len(together) > 1:
            shared[finding_id] = together
    return shared


def _shared_id_defects(findings):
    return [" and ".join("findings[" + str(i) + "]" for i in indexes) + " share an id: give each finding an id of "
            "its own that is not the class of another finding" for indexes in _shared_ids(findings).values()]


def _merge_defects(findings, scope):
    first = {}
    defects = []
    for f in findings:
        if not is_open(f):
            continue
        key = _merge_key(f, scope)
        if key in first:
            defects.append("findings " + first[key] + " and " + f["id"] + " share class "
                           + f["class"] + ": merge them into one finding that lists every location")
        else:
            first[key] = f["id"]
    return defects


def _validate_finding(finding, index, scope):
    label = "findings[" + str(index) + "]"
    if not isinstance(finding, dict):
        return [label + " must be an object"]
    defects = [label + " lacks " + k for k in FINDING_KEYS if k not in finding]
    defects += [d for k in FINDING_TEXT_KEYS if k in finding
                for d in _string_defects(finding[k], label + " " + k)]
    if defects:
        return defects
    defects += [label + " " + d for d in (
        _enum(finding["severity"], SEVERITIES, "severity")
        + _enum(finding["kind"], KINDS, "kind")
        + _enum(finding["fix_cost"], FIX_COSTS, "fix_cost"))]
    if "state" in finding:
        defects += [label + " " + d for d in _enum(finding["state"], STATES, "state")]
    elif scope == "re-review":
        defects.append(label + " lacks state, which a re-review needs on every finding")
    if not is_finding_id(finding["id"]):
        defects.append(label + " id must be one word with no space, such as F1")
    if not CLASS_LABEL.match(finding["class"]):
        defects.append(label + " class must be a lowercase label of words joined by hyphens")
    defects += [label + " " + d for d in _outside_defects(finding, scope)]
    if not isinstance(finding["in_task"], bool):
        defects.append(label + " in_task must be true or false")
    if "\n" in finding["title"]:
        defects.append(label + " title must be one line")
    where = _where_defect(finding, scope)
    if where:
        defects.append(label + " " + where)
    defects += [label + " " + d for d in _changed_defects(finding, scope) + _profile_gap_defects(finding, scope)]
    if needs_assessment(finding, scope):
        defects += [label + " " + d for d in _assessment_defects(finding.get("assessment"))]
    return defects


def _validate_reviewer(report, scope):
    defects = _list_keys(report, REVIEWER_KEYS)
    defects += _non_lists(report, [k for k in REVIEWER_LISTS if k in report])
    if defects:
        return defects
    if report["scope"] != scope:
        defects.append("scope must be " + scope + " for this agent")
    defects += _enum(report["verdict"], VERDICTS, "verdict")
    defects += _decision_defects(report, OWNER_TOPICS)
    findings = report["findings"]
    for i, item in enumerate(findings):
        defects += _validate_finding(item, i, scope)
    if defects:
        return defects
    defects += _shared_id_defects(findings) + _merge_defects(findings, scope)
    blocking = any(_blocking(f) for f in findings)
    if report["verdict"] == "approve" and blocking:
        defects.append("verdict approve permits no open in-task critical or important finding")
    if report["verdict"] == "changes_requested" and not blocking:
        defects.append("verdict changes_requested requires an open in-task critical or important finding")
    return defects


def _answer_defects(answers):
    seen = set()
    defects = []
    for i, item in enumerate(answers):
        name = "answers[" + str(i) + "]"
        defects += _enum(item["answer"], ANSWERS, name + " answer")
        if item["answer"] == "redo" and not item["reason"].strip():
            defects.append(name + ": a redo needs a reason")
        if item["finding"] in seen:
            defects.append(name + " repeats a finding")
        seen.add(item["finding"])
    return defects


def _validate_answers(report) -> list[str]:
    defects = _list_keys(report, ANSWERS_REPORT_KEYS) or _non_lists(report, ["answers"])
    if defects:
        return defects
    answers, verdict = report["answers"], report["verdict"]
    defects += _string_defects(report["package"], "package") + _string_defects(report["notes"], "notes")
    defects += _enum(verdict, VERDICTS, "verdict")
    defects += _items(report, "answers", ANSWER_KEYS, "answers")
    if defects:
        return defects
    if report["scope"] != "proposal":
        defects.append("scope must be proposal for this agent")
    if not report["package"].strip():
        defects.append("package must not be empty")
    defects += _answer_defects(answers)
    if verdict == "blocked":
        if answers:
            defects.append("verdict blocked permits no answers")
        if not report["notes"].strip():
            defects.append("verdict blocked requires the reason in notes")
        return defects
    redo = any(item["answer"] == "redo" for item in answers)
    if not answers:
        defects.append("answers must not be empty")
    elif verdict == "approve" and redo:
        defects.append("verdict approve permits no redo")
    elif verdict == "changes_requested" and not redo:
        defects.append("verdict changes_requested requires a redo")
    return defects


def validate(report, agent_type):
    """Return the schema defects of a report for the named agent, one line each."""
    if agent_type not in SCHEMA_AGENTS:
        return ["no schema for agent type " + agent_type]
    schema, scope = SCHEMA_AGENTS[agent_type]
    role = "implementer" if schema == "implementer" else "reviewer"
    if report.get("role") != role:
        return ["role must be " + role]
    if schema == "implementer":
        return _validate_implementer(report)
    if schema == "proposal-reviewer":
        return _validate_answers(report)
    return _validate_reviewer(report, scope)
