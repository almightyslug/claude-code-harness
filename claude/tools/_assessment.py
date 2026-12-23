"""The assessment of a security finding: its check against the code, its level and the table that decides its place."""
from __future__ import annotations

import io
import json
import os
import re
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "hooks"))
from _findings_log import (  # noqa: E402
    CLOSED, OPEN_AFTER_CAP, SECURITY_QUESTION, TECH_DEBT, entry_assessment, one_line, stopped_assessments,
    title_and_place,
)
from _paths import marker_root  # noqa: E402
from _plan_files import SPEC_LINE  # noqa: E402
from _reports import DAMAGES, PROFILE_GAP, is_open, needs_assessment, proof_places  # noqa: E402
from _state import load_json  # noqa: E402
from threat_model import PROFILE_NAME, Model, NoModel  # noqa: E402

NO_COMPONENT = "none"
DANGEROUS = ("critical", "high")
SEVERITY_OF = {"critical": "critical", "high": "important", "medium": "minor", "low": "minor"}
LAST_ROUND = 2
OUTSIDE_REASON = "the defect is older than this work and outside its task"
ROUNDS_REASON = "two fix rounds did not close it"
FIX = "Fix it now"
CLOSE_CLASS = "Close the class"
RECORD = "Record it in the local list"
LEAVE = "Leave it recorded"
ACCEPT = "It is meant to be so"
REJECT = "Reject it"


class Place(NamedTuple):
    """Where a finding goes: fix, join, question, cap, debt or closed; its Status in the log and why the owner is asked."""

    kind: str
    status: str | None
    reasons: list[str]


def level(assessment: dict, complete: bool) -> str:
    """Return the level of a path; with incomplete facts nothing lowers the damage."""
    steps = (assessment["ease"] == "rare") + bool(assessment["controls"]) if complete else 0
    return DAMAGES[min(DAMAGES.index(assessment["damage"]) + steps, len(DAMAGES) - 1)]


def finding_level(finding: dict, model: Model | None) -> str:
    """Return the level of the finding, or an empty text for a result other than path."""
    assessment = finding["assessment"]
    if assessment["result"] != "path":
        return ""
    return level(assessment, model is not None and not model.missing(assessment["component"]))


def approved_texts(plan: Path) -> list[str]:
    """Return the text of the spec of the plan and each text of its contract, each on one line."""
    named = SPEC_LINE.search(_text(plan))
    if named is None:
        return []
    spec = Path(marker_root(str(plan.parent))) / named.group(1)
    contract, _ = load_json(spec.with_name(spec.name.removesuffix("-design.md") + "-contract.json"))
    return [one_line(text) for text in (_text(spec), *_strings_of(contract))]


def code_defects(findings: list[dict], root: Path, model: Model | None, approved: list[str]) -> list[str]:
    """Return a line for each field of an assessment that the code, the profile or the approved texts do not confirm."""
    has_gap = any(finding["class"] == PROFILE_GAP and is_open(finding) for finding in findings)
    defects = []
    for index, finding in enumerate(findings):
        # Each scope that has assessments follows the same rule, and the findings of a plan review have none.
        if not needs_assessment(finding, "task"):
            continue
        found = _field_defects(finding["assessment"], root, model, approved)
        if not found:
            found = _severity_defects(finding, model)
            if model and not has_gap and finding.get("state") != "not_addressed":
                found += _gap_defects(finding["assessment"], model)
        defects += [f"findings[{index}] {line}" for line in found]
    return defects


def place(finding: dict, found: str, rnd: int) -> Place:
    """Return the place of an assessed finding of the level found in the fix round rnd."""
    assessment = finding["assessment"]
    if assessment["result"] != "path":
        return Place("closed", f"{CLOSED}: {_cause(assessment)}", [])
    if found in DANGEROUS:
        return _dangerous_place(finding, rnd)
    joins = (finding["in_task"] and finding["fix_cost"] == "small" and not assessment["changes_approved"]
             and finding.get("state") != "not_addressed" and rnd < LAST_ROUND)
    return Place("join" if joins else "debt", TECH_DEBT, [])


def options(finding: dict, model: Model | None, recorded: bool) -> list[str]:
    """Return the answers that the owner can give about the finding, the recommended one first."""
    first = [FIX, RECORD]
    if recorded:
        first = [FIX, LEAVE] if finding["in_task"] else [LEAVE, FIX]
    can_accept = model is not None and model.takes_limits and finding["assessment"]["component"] != NO_COMPONENT
    return [*first, *([ACCEPT] if can_accept else []), REJECT]


def assessment_line(finding: dict, found: str) -> str:
    """Return the assessment with the class and the level of the finding as one line of JSON."""
    values = {**finding["assessment"], "class": finding["class"], "level": found}
    return one_line(json.dumps(values, sort_keys=True, ensure_ascii=False))


def known_assessment(finding: dict, source: str, fix_text: str, log_text: str) -> dict | None:
    """Return the assessment that an earlier review gave the finding, from its fix-round block or from its class stop.

    With several class stops of the class, only the one with the title and the place of the finding counts.
    """
    heading = f"## {one_line(finding['id'])}. "
    block = next((part for part in re.split(r"(?m)^(?=## )", fix_text) if part.startswith(heading)), "")
    in_block = entry_assessment(block)
    if in_block:
        return in_block
    stops = stopped_assessments(log_text, finding["class"], source)
    if len(stops) == 1:
        return stops[0][1]
    return next((assessment for key, assessment in stops if key == title_and_place(finding)), None)


def is_dangerous_path(assessment: dict) -> bool:
    """Tell whether an assessment of a block or an entry is a path of the level critical or high."""
    return assessment.get("result") == "path" and assessment.get("level") in DANGEROUS


def readable_lines(finding: dict, found: str) -> list[str]:
    """Return the lines that show the assessment of a path to the agent that fixes it."""
    assessment = finding["assessment"]
    values = (("Who", assessment["who"]), ("Entry", assessment["entry"]), ("Reaches", assessment["reaches"]),
              ("Level", found), ("Closes the class at", assessment["class_point"]))
    return [f"- {key}: {one_line(value)}" for key, value in values]


def no_model_reason(error: NoModel) -> str:
    """Return why the project has no threat model, in the words of the line `- Missing facts:`."""
    if error.kind == "broken":
        return f"{PROFILE_NAME} has a mistake: {error.defects[0]}"
    return {"absent": f"this project has no {PROFILE_NAME}",
            "no-base": "git finds no common commit with the default branch; run git fetch origin"}[error.kind]


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def _strings_of(value: object) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, (dict, list)):
        for item in value.values() if isinstance(value, dict) else value:
            yield from _strings_of(item)


def _shown(text: str) -> str:
    # A lone surrogate of a JSON escape cannot be printed.
    return one_line(text).encode("utf-8", "backslashreplace").decode("utf-8")


def _cause(assessment: dict) -> str:
    return {"no-path": "no path", "gone": "gone"}.get(assessment["result"]) or f"permitted by {assessment['allowed_by']}"


def _dangerous_place(finding: dict, rnd: int) -> Place:
    assessment, in_task = finding["assessment"], finding["in_task"]
    reasons = []
    if assessment["changes_approved"]:
        reasons.append(f'the fix contradicts this text that you approved: "{one_line(assessment["approved_text"])}"')
    if not in_task:
        reasons.append(OUTSIDE_REASON)
    if reasons:
        if in_task and rnd == LAST_ROUND and finding.get("state") == "not_addressed":
            reasons.append(ROUNDS_REASON)
        return Place("question", SECURITY_QUESTION, reasons)
    return Place("cap", OPEN_AFTER_CAP, [ROUNDS_REASON]) if rnd == LAST_ROUND else Place("fix", None, [])


def _field_defects(assessment: dict, root: Path, model: Model | None, approved: list[str]) -> list[str]:
    component = assessment["component"]
    if model and component != NO_COMPONENT and component not in model.components():
        return [f"assessment.component {_shown(component)} is not a component of {PROFILE_NAME}"]
    if assessment["result"] == "path":
        return _path_defects(assessment, root, model, approved)
    defects = _missing_places("assessment.proof", assessment["proof"], root)
    if assessment["result"] == "permitted":
        defects += _permission_defects(assessment, model)
    return defects


def _path_defects(assessment: dict, root: Path, model: Model | None, approved: list[str]) -> list[str]:
    defects = []
    for index, control in enumerate(assessment["controls"]):
        defects += _missing_places(f"assessment.controls[{index}].proof", control["proof"], root)
    entry = assessment["entry"]
    if not _is_flow(entry, model):
        defects += _missing_places("assessment.entry", entry, root)
        if model and not proof_places(entry):
            defects.append(f"assessment.entry {_shown(entry)} is neither a flow of {PROFILE_NAME} nor a file:line")
    if assessment["changes_approved"]:
        quote = one_line(assessment["approved_text"])
        if not any(quote in text for text in approved):
            defects.append("assessment.approved_text is not in the spec or the contract")
    return defects


def _permission_defects(assessment: dict, model: Model | None) -> list[str]:
    if model is None or model.missing(assessment["component"]):
        return [f"assessment.result permitted needs all facts of the component in the {PROFILE_NAME} of the default "
                "branch: take the finding out, it goes into the notes"]
    name = assessment["allowed_by"]
    if name in model.accepted(assessment["component"]) or name in model.base_flows():
        return []
    return [f"assessment.allowed_by {_shown(name)} is neither an accepted limit of the component nor a flow in the "
            f"{PROFILE_NAME} of the default branch"]


def _severity_defects(finding: dict, model: Model | None) -> list[str]:
    found = finding_level(finding, model)
    expected = SEVERITY_OF[found] if found else "minor"
    if finding["severity"] == expected:
        return []
    cause = f"the computed level is {found}" if found else f"the result is {finding['assessment']['result']}"
    return [f"severity must be {expected}: {cause}"]


def _gap_defects(assessment: dict, model: Model) -> list[str]:
    field = None
    if assessment["component"] == NO_COMPONENT:
        field = "component"
    elif assessment["result"] == "path" and not _is_flow(assessment["entry"], model):
        field = "entry"
    if field is None:
        return []
    return [f"assessment.{field} names a part that {PROFILE_NAME} lacks: add an important finding of the kind spec "
            f"and the class {PROFILE_GAP}"]


def _is_flow(entry: str, model: Model | None) -> bool:
    return model is not None and any(entry in model.flows_to(name) for name in model.components())


def _missing_places(field: str, text: str, root: Path) -> list[str]:
    return [f"{field} names {_shown(path)}:{first}-{last}, and HEAD has no such lines"
            for path, first, last in proof_places(text) if not 1 <= first <= last <= _line_count(root, path)]


def _line_count(root: Path, path: str) -> int:
    """Return the number of lines of a file at HEAD; a path that names no file has none."""
    try:
        blob = subprocess.run(["git", "-C", str(root), "cat-file", "blob", f"HEAD:{path}"], capture_output=True)
    except ValueError:  # a path with a NUL or a lone surrogate cannot be an argument
        return 0
    return len(io.BytesIO(blob.stdout).readlines())
