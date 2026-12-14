#!/usr/bin/env python3
"""Validate a project profile and select edge-case questions for a design."""
from __future__ import annotations

import argparse
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Callable, NamedTuple

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))

import profile_check
from profile_check import BLOCKS, HARNESS_SCHEMA, access_of, open_to_internet, tool_view

_MISSING_LIBRARY = profile_check.missing_library()
if _MISSING_LIBRARY:
    print(_MISSING_LIBRARY, file=sys.stderr)
    sys.exit(2)

import yaml

_HASH = re.compile(r"[0-9a-fA-F]{7,40}")


def _resolve(spec: dict, schema: dict) -> dict:
    """Merge the target of a $ref into the spec; the spec's own keys win."""
    if "$ref" not in spec:
        return spec
    target = schema["$defs"][spec["$ref"].rsplit("/", 1)[1]]
    return {**target, **{key: value for key, value in spec.items() if key != "$ref"}}


def _field_table(properties: dict, required: list, schema: dict) -> list[str]:
    lines = ["| Field | Required | Meaning |", "| --- | --- | --- |"]
    for name, spec in properties.items():
        spec = _resolve(spec, schema)
        meaning = spec.get("description", "")
        if "const" in spec:
            meaning += f" Fixed value: `{spec['const']}`."
        lines.append(f"| `{name}` | {'yes' if name in required else 'no'} | {meaning} |")
    return lines


def _value_tables(properties: dict, schema: dict) -> list[str]:
    lines: list[str] = []
    for name, spec in properties.items():
        options = _resolve(spec, schema).get("oneOf", [])
        if not options or not all("const" in option for option in options):
            continue
        lines += ["", f"### Values of `{name}`", "", "| Value | Meaning |", "| --- | --- |"]
        lines += [f"| `{option['const']}` | {option.get('description', '')} |" for option in options]
    return lines


def reference_page(schema: dict) -> str:
    """Render the Markdown reference page of the profile format from its schema."""
    lines = ["# Project profile format", "", schema["description"], "",
             "## Top-level keys", ""]
    lines += _field_table(schema["properties"], schema["required"], schema)
    for block in BLOCKS:
        spec = schema["properties"][block]
        item = _resolve(spec["additionalProperties"], schema)
        lines += ["", f"## {block}", "", spec["description"], ""]
        lines += _field_table(item["properties"], item.get("required", []), schema)
        lines += _value_tables(item["properties"], schema)
    return "\n".join(lines) + "\n"


PROFILE_NAME = "project-profile.yaml"
SCHEMA_COPY_NAME = "project-profile.schema.json"
SCHEMA_COMMAND = "python3 ~/.claude/tools/edge-questions.py schema"
_VERIFIED_LINE = re.compile(r'^verified_at:[ \t]*(?:"[^"\n]*"|\'[^\'\n]*\'|[^\s#]*)', re.MULTILINE)


def write_whole(path: Path, data: bytes) -> None:
    """Replace path with data through a temporary file of the same folder; keep the mode, 0o644 for a new file."""
    path = Path(path)
    try:
        mode = stat.S_IMODE(path.stat().st_mode)
    except FileNotFoundError:
        mode = 0o644
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def project_schema(folder: Path) -> tuple[dict, list[str]]:
    """Read the schema of the project next to its profile; return it and its defect lines."""
    path = Path(folder) / SCHEMA_COPY_NAME
    if not path.exists():
        return {}, [f"{SCHEMA_COPY_NAME} is missing; to start from the harness schema, run: {SCHEMA_COMMAND} {folder}"]
    return profile_check.load_schema(path)


def write_new(path: Path, data: bytes) -> bool:
    """Create path with data and the mode 0o644; return False and write nothing when path exists."""
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
        os.chmod(temporary, 0o644)
        os.link(temporary, path)
    except FileExistsError:
        return False
    finally:
        Path(temporary).unlink(missing_ok=True)
    return True


def read_profile(profile_path: Path) -> tuple[dict, dict, list[str]]:
    """Read a profile and the schema of its project; return both and the defect lines of the read."""
    profile, defects = profile_check.load_profile(profile_path)
    if defects:
        return profile, {}, defects
    schema, defects = project_schema(Path(profile_path).parent)
    if defects and profile_check.is_old_format(profile):
        defects = [profile_check.OLD_FORMAT_LINE]
    return profile, schema, defects


def _checked_profile(profile_path: Path) -> tuple[dict, list[str]]:
    profile, schema, defects = read_profile(profile_path)
    if not defects:
        defects = profile_check.check_profile(profile, schema)
    return profile, defects


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True)


def _git_output(repo: Path, *args: str) -> str:
    result = _git(repo, *args)
    if result.returncode != 0:
        raise ValueError(f"git {args[0]} failed: {result.stderr.strip()}")
    return result.stdout


def changed_since(repo: Path, verified_at: str) -> list[str]:
    """List paths changed in verified_at..HEAD except the profile and its schema copy; every tracked path for an unknown commit."""
    if verified_at is None:
        raise ValueError(f"verified_at: missing; the freshness of the profile is not checked; "
                         f"run: python3 ~/.claude/tools/edge-questions.py stamp {repo}")
    if not isinstance(verified_at, str) or not _HASH.fullmatch(verified_at):
        raise ValueError("verified_at: must be 7 to 40 hexadecimal characters")
    known = _git(repo, "cat-file", "-e", f"{verified_at}^{{commit}}").returncode == 0
    if known:
        out = _git_output(repo, "diff", "--name-only", f"{verified_at}..HEAD", "--")
    else:
        out = _git_output(repo, "ls-files")
    return [p for p in out.splitlines() if p and p not in (PROFILE_NAME, SCHEMA_COPY_NAME)]


def profile_is_new(repo: Path) -> bool:
    """True when the profile file is not in HEAD."""
    return _git(repo, "cat-file", "-e", f"HEAD:{PROFILE_NAME}").returncode != 0


def write_verified_at(path: Path, value: str) -> None:
    """Replace the value of the verified_at line, keeping the rest of the text."""
    text = Path(path).read_bytes().decode()
    new, count = _VERIFIED_LINE.subn(lambda m: f'verified_at: "{value}"', text, count=1)
    if count == 0:
        raise ValueError("verified_at: the profile has no verified_at line")
    write_whole(Path(path), new.encode())


def stamp(repo: Path) -> str:
    """Write the short HEAD hash into the profile and return it."""
    value = _git_output(repo, "rev-parse", "--short", "HEAD").strip()
    write_verified_at(Path(repo) / PROFILE_NAME, value)
    return value


CATALOG_PATH = Path(__file__).resolve().parent.parent / "skills" / "edge-cases" / "catalog.yaml"
FLOW_SCOPE = "flow"
PROJECT_SCOPES = ["project", "project-per-datastore", "project-per-external"]
TOUCH_RULES = ["people", "datastore", "external"]
NO_DESIGN_FLOW = "the design has no flow"
EXTERNAL_KINDS = ("external", "llm")
EXPOSED_KINDS = ("service", "job")
LEAK_CLASSES = ("personal", "restricted")


def check_design(design: dict) -> list[str]:
    """Return the defect lines of the design file itself: unknown top-level keys and blocks that are not mappings."""
    lines = [f"design: unknown key {key}" for key in design if key not in BLOCKS]
    lines += [f"design: {block} must be a mapping" for block in BLOCKS
              if block in design and not isinstance(design[block], dict)]
    return lines


def merge_design(profile: dict, design: dict) -> dict:
    """Return the profile with each design object put in by name; a profile block that is not a mapping stays."""
    merged = dict(profile)
    for block in BLOCKS:
        if isinstance(profile.get(block, {}), dict) and design.get(block):
            merged[block] = {**profile.get(block, {}), **design[block]}
    return merged


def mark_design(lines: list[str], design: dict) -> list[str]:
    """Prefix `design: ` to each defect line whose object comes from the design file."""
    starts, whole = [], set()
    for block in BLOCKS:
        for name in design.get(block, {}):
            starts += [f"{block}[{name}]: ", f"{block}: name {name} does not match "]
            whole.add(f"{block}: {name} must be a mapping")
    whole |= {f"people[{name}]: the name is also a component" for name in design.get("components", {})}
    return [f"design: {line}" if line in whole or line.startswith(tuple(starts)) else line
            for line in lines]


def is_local(profile: dict, flow: dict) -> bool:
    """Return True when the starter is local and the target is no service or job in an internet zone."""
    exposed = (_kind(profile, flow["to"]) in EXPOSED_KINDS
               and access_of(profile, flow["to"]) == "internet")
    return access_of(profile, flow["from"]) == "local" and not exposed


class _Case(NamedTuple):
    profile: dict
    name: str
    flow: dict
    item: str


def _kind(profile: dict, name: str) -> str | None:
    return profile["components"].get(name, {}).get("kind")


def _writes(flow: dict) -> list[str]:
    return flow.get("writes", [])


def _carries_leak(profile: dict, flow: dict) -> bool:
    return any(profile["data"].get(name, {}).get("class") in LEAK_CLASSES for name in flow.get("carries", []))


def _with_people(profile: dict, flow: dict) -> bool:
    return flow["from"] in profile["people"] or flow["to"] in profile["people"]


def _keeps(case: _Case, data_class: str) -> bool:
    kept = case.profile["components"][case.item].get("keeps", [])
    return any(case.profile["data"].get(name, {}).get("class") == data_class for name in kept)


def _shared_datastore(case: _Case) -> bool:
    mine = set(_writes(case.flow))
    return any(mine & set(_writes(other))
               for name, other in case.profile["flows"].items() if name != case.name)


PREDICATES: dict[str, Callable[[_Case], bool]] = {
    "always": lambda c: True,
    "never": lambda c: False,
    "writes": lambda c: "writes" in c.flow,
    "shared_datastore": _shared_datastore,
    "internet": lambda c: open_to_internet(c.profile, c.flow),
    "to_external": lambda c: _kind(c.profile, c.flow["to"]) in EXTERNAL_KINDS,
    "to_llm": lambda c: _kind(c.profile, c.flow["to"]) == "llm",
    "feeder_writes": lambda c: any("writes" in other for other in c.profile["flows"].values()
                                   if other["to"] == c.flow["from"]),
    "not_transactional": lambda c: any(c.profile["components"].get(name, {}).get("transactional") is False
                                       for name in _writes(c.flow)),
    "multi_write": lambda c: len(_writes(c.flow)) >= 2,
    "write_and_external": lambda c: "writes" in c.flow and _kind(c.profile, c.flow["to"]) in EXTERNAL_KINDS,
    "people_2": lambda c: len(c.profile["people"]) >= 2,
    "from_people": lambda c: c.flow["from"] in c.profile["people"],
    "carries_pd": lambda c: _carries_leak(c.profile, c.flow),
    "languages_2_people_flow": lambda c: len(c.profile["languages"]) >= 2
    and any(_with_people(c.profile, flow) for flow in c.profile["flows"].values()),
    "keeps_personal": lambda c: _keeps(c, "personal"),
    "keeps_secret": lambda c: _keeps(c, "secret"),
    "gets_pd": lambda c: any(flow["to"] == c.item and _carries_leak(c.profile, flow)
                             for flow in c.profile["flows"].values()),
}


def load_catalog(path: Path = CATALOG_PATH) -> dict:
    """Read the question catalog; raise ValueError on an unknown scope, touch rule or predicate."""
    catalog = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    for entry in catalog["entries"]:
        where = f"catalog entry {entry.get('id')}"
        if entry["scope"] not in [FLOW_SCOPE, *PROJECT_SCOPES]:
            raise ValueError(f"{where}: unknown scope {entry['scope']}")
        if entry["scope"] in PROJECT_SCOPES and entry.get("touch") not in TOUCH_RULES:
            raise ValueError(f"{where}: unknown touch {entry.get('touch')}")
        for name in entry["when"] + entry["critical_when"]:
            if name not in PREDICATES:
                raise ValueError(f"{where}: unknown predicate {name}")
    return catalog


def _touched(touch: str, item: str, merged: dict, design: dict) -> bool:
    design_flows = [merged["flows"][name] for name in design.get("flows", {}) if name in merged["flows"]]
    if touch == "people":
        return any(_with_people(merged, flow) for flow in design_flows)
    if item in design.get("components", {}):
        return True
    if touch == "datastore":
        return any(item in _writes(flow) for flow in design_flows)
    return any(flow["to"] == item for flow in design_flows)


def _cases(entry, merged, design, profile_new):
    """Yield (case, question id) for every design flow or item that the entry applies to."""
    eid, scope = entry["id"], entry["scope"]
    if scope == FLOW_SCOPE:
        for name in design.get("flows", {}):
            if name in merged["flows"]:
                yield _Case(merged, name, merged["flows"][name], ""), f"{eid}:{name}"
        return
    if scope == "project":
        if profile_new or _touched(entry["touch"], "", merged, design):
            yield _Case(merged, "", {}, ""), eid
        return
    kinds = ("datastore",) if scope == "project-per-datastore" else EXTERNAL_KINDS
    for name, component in merged["components"].items():
        if component.get("kind") in kinds and (profile_new or _touched(entry["touch"], name, merged, design)):
            yield _Case(merged, "", {}, name), f"{eid}:{name}"


def _fill(text, values):
    for key, value in values.items():
        text = text.replace("{" + key + "}", value)
    return text


def _question(entry, case, ident):
    question = {"id": ident, "entry": entry["id"]}
    on_flow = entry["scope"] == FLOW_SCOPE
    if on_flow:
        question["flow"] = case.name
    critical = any(PREDICATES[name](case) for name in entry["critical_when"])
    if on_flow and is_local(case.profile, case.flow):
        critical = False
    question["weight"] = "critical" if critical else "ordinary"
    values = {"flow": case.name, "item": case.flow["to"] if on_flow else case.item}
    for key in ("question", "default"):
        question[key] = _fill(entry[key], values)
    return question


def select_questions(profile: dict, design: dict, catalog: dict, profile_new: bool) -> dict:
    """Apply every catalog entry to the design flows and the merged profile; return questions, skipped topics and gaps."""
    merged, gaps = tool_view(merge_design(profile, design))
    questions = []
    for entry in catalog["entries"]:
        for case, ident in _cases(entry, merged, design, profile_new):
            if all(PREDICATES[name](case) for name in entry["when"]):
                questions.append(_question(entry, case, ident))
    asked = {q["entry"] for q in questions}
    design_empty = not any(design.get(block) for block in BLOCKS)
    skipped, seen = [], set()
    for entry in catalog["entries"]:
        topic = entry["topic"]
        if topic in seen:
            continue
        seen.add(topic)
        if any(e["id"] in asked for e in catalog["entries"] if e["topic"] == topic):
            continue
        reason = NO_DESIGN_FLOW if design_empty else entry["off_reason"]
        skipped.append({"topic": topic, "reason": reason})
    return {"questions": questions, "skipped": skipped, "gaps": gaps}


def _checked_design(profile_path: Path, design_path: Path) -> tuple[dict, dict, list[str]]:
    profile, schema, defects = read_profile(profile_path)
    if defects:
        return profile, {}, defects
    design, defects = profile_check.load_profile(design_path)
    defects = defects or check_design(design)
    if defects:
        return profile, design, defects
    merged = merge_design(profile, design)
    return profile, design, mark_design(profile_check.check_profile(merged, schema), design)


def _select_cli(args: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="edge-questions.py select")
    parser.add_argument("repo", type=Path)
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    opts = parser.parse_args(args)
    profile, design, defects = _checked_design(opts.repo / PROFILE_NAME, opts.inputs)
    if not defects:
        try:
            changed = changed_since(opts.repo, profile.get("verified_at"))
            catalog = load_catalog()
        except ValueError as err:
            defects = [str(err)]
        else:
            if changed:
                defects = [f"{PROFILE_NAME} is stale; changed since verified_at:", *changed]
    for line in defects:
        print(line)
    if defects:
        return 1
    result = select_questions(profile, design, catalog, profile_is_new(opts.repo))
    for line in result["gaps"]:
        print(f"note: {line}")
    write_whole(opts.out, (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    return 0


def main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[1] == "select":
        return _select_cli(argv[2:])
    if len(argv) == 3 and argv[1] == "validate":
        profile, defects = _checked_profile(Path(argv[2]))
        notes = [] if defects else [f"note: {line}" for line in tool_view(profile)[1]]
        for line in defects + notes:
            print(line)
        return 1 if defects else 0
    if len(argv) == 3 and argv[1] == "stale":
        repo = Path(argv[2])
        profile, defects = _checked_profile(repo / PROFILE_NAME)
        if defects:
            for line in defects:
                print(line)
            return 1
        try:
            changed = changed_since(repo, profile.get("verified_at"))
        except ValueError as err:
            print(err)
            return 1
        for line in changed:
            print(line)
        return 1 if changed else 0
    if len(argv) == 3 and argv[1] == "stamp":
        try:
            print(stamp(Path(argv[2])))
        except ValueError as err:
            print(err)
            return 1
        return 0
    if len(argv) == 3 and argv[1] == "schema":
        target = Path(argv[2]) / SCHEMA_COPY_NAME
        if not write_new(target, HARNESS_SCHEMA.read_bytes()):
            print(f"{target} exists; it belongs to the project and stays unchanged")
        return 0
    if len(argv) == 2 and argv[1] == "reference":
        sys.stdout.write(reference_page(json.loads(HARNESS_SCHEMA.read_text(encoding="utf-8"))))
        return 0
    print("usage: edge-questions.py validate <profile.yaml> | stale <repo> | stamp <repo> | schema <repo> | reference"
          " | select <repo> --inputs <inputs.yaml> --out <questions.json>",
          file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
