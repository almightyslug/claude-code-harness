#!/usr/bin/env python3
"""Validate a project profile and write its schema and its reference page."""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))

import profile_check
from profile_check import BLOCKS, HARNESS_SCHEMA, tool_view

_MISSING_LIBRARY = profile_check.missing_library()
if _MISSING_LIBRARY:
    print(_MISSING_LIBRARY, file=sys.stderr)
    sys.exit(2)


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


SCHEMA_COPY_NAME = "project-profile.schema.json"
SCHEMA_COMMAND = "python3 ~/.claude/tools/edge-questions.py schema"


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


def main(argv: list[str]) -> int:
    if len(argv) == 3 and argv[1] == "validate":
        profile, defects = _checked_profile(Path(argv[2]))
        notes = [] if defects else [f"note: {line}" for line in tool_view(profile)[1]]
        for line in defects + notes:
            print(line)
        return 1 if defects else 0
    if len(argv) == 3 and argv[1] == "schema":
        target = Path(argv[2]) / SCHEMA_COPY_NAME
        if not write_new(target, HARNESS_SCHEMA.read_bytes()):
            print(f"{target} exists; it belongs to the project and stays unchanged")
        return 0
    if len(argv) == 2 and argv[1] == "reference":
        sys.stdout.write(reference_page(json.loads(HARNESS_SCHEMA.read_text(encoding="utf-8"))))
        return 0
    print("usage: edge-questions.py validate <profile.yaml> | schema <repo> | reference",
          file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
