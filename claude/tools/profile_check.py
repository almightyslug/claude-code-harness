#!/usr/bin/env python3
"""Read a project profile and check it against the source schema."""
from __future__ import annotations

from pathlib import Path

try:
    import yaml
except ImportError:
    yaml = None
try:
    import jsonschema
except ImportError:
    jsonschema = None

MAX_BYTES = 1048576
NAME_PATTERN = "^[a-z0-9][a-z0-9-]*$"
BLOCKS = ("zones", "people", "data", "components", "flows")
OLD_FORMAT_LINE = ("project-profile.yaml: format 1 is not supported; rewrite the profile in "
                   "format 2 (see ~/.claude/skills/edge-cases/profile-format.md)")
_VERIFIED_AT_LINE = "verified_at: must be a quoted string of 7 to 40 hexadecimal characters"
_TYPE_WORDS = {"string": "a text", "array": "a list of names",
               "boolean": "true or false", "object": "a mapping"}
_MERGE_TAG = "tag:yaml.org,2002:merge"


class _DuplicateKey(Exception):
    def __init__(self, key):
        super().__init__(key)
        self.key = key


def missing_library() -> str | None:
    """Return the install line for the first missing package, or None when both are present."""
    for module, package in ((yaml, "pyyaml"), (jsonschema, "jsonschema")):
        if module is None:
            return (f"profile check needs the Python package {package}; "
                    f"run: python3 -m pip install {package}")
    return None


def _unique_key_loader():
    class UniqueKeyLoader(yaml.SafeLoader):
        def construct_mapping(self, node, deep=False):
            seen = set()
            for key_node, _ in node.value:
                if key_node.tag == _MERGE_TAG:
                    continue
                key = self.construct_object(key_node, deep=deep)
                try:
                    if key in seen:
                        raise _DuplicateKey(key)
                    seen.add(key)
                except TypeError:
                    # An unhashable key: the base constructor raises its own error.
                    pass
            return super().construct_mapping(node, deep)

    return UniqueKeyLoader


def load_profile(path: Path) -> tuple[dict, list[str]]:
    """Read a YAML profile; return the mapping and its defect lines, or ({}, lines) on a defect."""
    try:
        if path.stat().st_size > MAX_BYTES:
            return {}, [f"{path}: larger than 1 MB"]
        data = yaml.load(path.read_text(encoding="utf-8"), Loader=_unique_key_loader())
    except _DuplicateKey as err:
        return {}, [f"{path}: key {err.key} occurs two times"]
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as err:
        return {}, [f"{path}: cannot read: {str(err).splitlines()[0] if str(err) else type(err).__name__}"]
    if data is None:
        return {}, []
    if not isinstance(data, dict):
        return {}, [f"{path}: must be a mapping"]
    return data, []


def is_old_format(profile: dict) -> bool:
    """Return True for a profile of format 1."""
    schema = profile.get("schema")
    return (schema == 1 and not isinstance(schema, bool)) or "inputs" in profile


def check_profile(profile: dict, schema: dict) -> list[str]:
    """Return one defect line for each defect of the profile, in the order found."""
    if is_old_format(profile):
        return [OLD_FORMAT_LINE]
    lines: list[str] = []
    for error in jsonschema.Draft202012Validator(schema).iter_errors(profile):
        for line in _error_lines(error):
            if line not in lines:
                lines.append(line)
    return lines or _content_lines(profile)


def access_of(profile: dict, name: str) -> str | None:
    """Return the access of the zone of a group of people or a component, or None when undefined."""
    obj = profile["people"].get(name) or profile["components"].get(name)
    if obj is None:
        return None
    return profile["zones"].get(obj["zone"], {}).get("access")


def open_to_internet(profile: dict, flow: dict) -> bool:
    """Return True when the zone of the starter or of the target has the access internet."""
    return "internet" in (access_of(profile, flow["from"]), access_of(profile, flow["to"]))


def _undefined(place: str, key: str, name: str) -> str:
    return f"{place}: {key} {name} is not defined"


def _content_lines(profile: dict) -> list[str]:
    people, components = profile["people"], profile["components"]
    lines: list[str] = []
    for name, obj in people.items():
        place = f"people[{name}]"
        if obj["zone"] not in profile["zones"]:
            lines.append(_undefined(place, "zone", obj["zone"]))
        if name in components:
            lines.append(f"{place}: the name is also a component")
    for name, obj in components.items():
        place = f"components[{name}]"
        if obj["zone"] not in profile["zones"]:
            lines.append(_undefined(place, "zone", obj["zone"]))
        lines += [_undefined(place, "keeps", d) for d in obj.get("keeps", []) if d not in profile["data"]]
        if obj["kind"] == "datastore":
            if "transactional" not in obj:
                lines.append(f"{place}: missing key transactional")
        else:
            lines += [f"{place}: {key} is permitted only for a datastore"
                      for key in ("keeps", "transactional") if key in obj]
    for name, flow in profile["flows"].items():
        place = f"flows[{name}]"
        defects = _reference_lines(profile, place, flow)
        lines += defects
        if defects:
            continue
        if all(flow[key] in people and flow[key] not in components for key in ("from", "to")):
            lines.append(f"{place}: from and to are both groups of people")
        if "auth" not in flow and open_to_internet(profile, flow):
            lines.append(f"{place}: missing key auth (the flow is open to the internet)")
    return lines


def _reference_lines(profile: dict, place: str, flow: dict) -> list[str]:
    lines: list[str] = []
    for key in ("from", "to"):
        end = flow[key]
        if end in profile["people"] or end in profile["components"]:
            if profile["components"].get(end, {}).get("kind") == "datastore":
                lines.append(f"{place}: {key} {end} is a datastore")
        else:
            lines.append(_undefined(place, key, end))
    lines += [_undefined(place, "carries", d) for d in flow.get("carries", []) if d not in profile["data"]]
    for target in flow.get("writes", []):
        if target not in profile["components"]:
            lines.append(_undefined(place, "writes", target))
        elif profile["components"][target]["kind"] != "datastore":
            lines.append(f"{place}: writes {target} is not a datastore")
    return lines


def _place(path: list) -> str:
    if len(path) >= 2 and path[0] in BLOCKS:
        return f"{path[0]}[{path[1]}]"
    return "profile"


def _error_lines(error) -> list[str]:
    path = list(error.absolute_path)
    instance = error.instance
    if path[:1] == ["schema"]:
        return [f"schema: {instance} is not supported, use 2"]
    if path[:1] == ["verified_at"]:
        return [_VERIFIED_AT_LINE]
    if len(path) == 2 and path[0] == "languages":
        return [f"languages: {instance} is not two lower-case letters"]
    if "propertyNames" in error.schema_path:
        return [f"{path[0]}: name {instance} does not match {NAME_PATTERN}"]
    place = _place(path)
    if error.validator == "required":
        return [f"{place}: missing key {key}" for key in error.validator_value if key not in instance]
    if error.validator == "additionalProperties":
        known = error.schema.get("properties", {})
        return [f"{place}: unknown key {key}" for key in instance if key not in known]
    if error.validator == "oneOf":
        values = ", ".join(str(option["const"]) for option in error.validator_value)
        return [f"{place}: {path[-1]} {instance} is not one of {values}"]
    if error.validator == "minItems":
        return [f"{place}: {path[-1]} must hold one or more names"]
    return [_type_line(path, place, error.validator_value)]


def _type_line(path: list, place: str, expected_type: str) -> str:
    if len(path) == 2 and path[0] in BLOCKS:
        return f"{path[0]}: {path[1]} must be a mapping"
    if isinstance(path[-1], int):
        return f"{place}: {path[-2]} must be a list of names"
    return f"{place}: {path[-1]} must be {_TYPE_WORDS[expected_type]}"
