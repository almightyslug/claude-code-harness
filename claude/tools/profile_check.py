#!/usr/bin/env python3
"""Read a project profile, check it against the schema of its project and the needs of the harness tools."""
from __future__ import annotations

import json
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
_TYPE_WORDS = {"string": "a text", "array": "a list of names",
               "boolean": "true or false", "object": "a mapping"}
_MERGE_TAG = "tag:yaml.org,2002:merge"
SCHEMA_NAME = "project-profile.schema.json"
HARNESS_SCHEMA = Path(__file__).resolve().parent.parent / "skills" / "edge-cases" / "project-profile.schema.json"
TOOL_FIELDS = {"zones": ("access",), "people": ("zone",), "data": ("class",),
               "components": ("zone", "kind"), "flows": ("from", "to")}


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
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as err:
        return {}, [f"{path}: cannot read: {_first_line(err)}"]
    return parse_profile(text, str(path))


def parse_profile(text: str, name: str) -> tuple[dict, list[str]]:
    """Parse the YAML text of a profile; return the mapping and its defect lines, or ({}, lines) on a defect.

    name stands at the start of each defect line.
    """
    try:
        data = yaml.load(text, Loader=_unique_key_loader())
    except _DuplicateKey as err:
        return {}, [f"{name}: key {err.key} occurs two times"]
    except yaml.reader.ReaderError as err:
        line = text.count("\n", 0, err.position) + 1
        return {}, [f"{name}: cannot read: line {line}: {err.reason}"]
    except yaml.MarkedYAMLError as err:
        return {}, [f"{name}: cannot read: line {err.problem_mark.line + 1}: {err.problem}"]
    # The loader raises plain Python errors too: for an impossible date, a wrong explicit tag, very deep nesting.
    except Exception as err:  # noqa: BLE001
        return {}, [f"{name}: cannot read: {_first_line(err)}"]
    if data is None:
        return {}, []
    if not isinstance(data, dict):
        return {}, [f"{name}: must be a mapping"]
    return data, []


def _first_line(err: Exception) -> str:
    return str(err).splitlines()[0] if str(err) else type(err).__name__


def is_old_format(profile: dict) -> bool:
    """Return True for a profile of format 1."""
    schema = profile.get("schema")
    return (schema == 1 and not isinstance(schema, bool)) or "inputs" in profile


def load_schema(path: Path) -> tuple[dict, list[str]]:
    """Read a JSON Schema file; return the schema and one line per defect, or ({}, lines) on a defect."""
    try:
        schema = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as err:
        return {}, [f"{path.name}: cannot read: {err}"]
    if not isinstance(schema, dict):
        return {}, [f"{path.name}: must be a JSON object"]
    validator = jsonschema.validators.validator_for(schema, default=jsonschema.Draft202012Validator)
    lines = [f"{path.name}: {_location(list(error.absolute_path))}: {error.message}"
             for error in validator(validator.META_SCHEMA).iter_errors(schema)]
    return ({}, lines) if lines else (schema, [])


def schema_lines(instance: dict, schema: dict) -> list[str]:
    """Return one defect line for each error of the instance against the project schema, in the order found."""
    validator = jsonschema.validators.validator_for(schema, default=jsonschema.Draft202012Validator)
    try:
        errors = list(validator(schema).iter_errors(instance))
    # The schema is a file of the project: any failure of its evaluation is a defect of that file.
    except Exception as err:  # noqa: BLE001
        return [f"{SCHEMA_NAME}: cannot check the profile: {type(err).__name__}: {str(err).splitlines()[0] if str(err) else ''}"]
    lines: list[str] = []
    for error in errors:
        lines += [line for line in _error_lines(error) if line not in lines]
    return lines


def _shape(node):
    if isinstance(node, dict):
        return {key: _shape(value) for key, value in node.items()
                if key != "required" and not (key == "additionalProperties" and value is False)}
    if isinstance(node, list):
        return [_shape(value) for value in node]
    return node


def check_profile(profile: dict, schema: dict) -> list[str]:
    """Return the defect lines of the profile against its project schema, then of its references."""
    lines = schema_lines(profile, schema)
    if lines:
        return [OLD_FORMAT_LINE] if is_old_format(profile) else lines
    known = {block: set(profile.get(block, {})) if isinstance(profile.get(block), dict) else set()
             for block in BLOCKS}
    return _content_lines(tool_view(profile)[0], known)


def _gap(where: str, field: str) -> str:
    return f"{where}: no {field}; the edge-case questions that need {field} are not asked"


def tool_view(profile: dict) -> tuple[dict, list[str]]:
    """Return the profile as the edge-case tools read it, and one line per field they need and do not get."""
    shape = _shape(json.loads(HARNESS_SCHEMA.read_text(encoding="utf-8")))
    view = {key: dict(value) if key in BLOCKS and isinstance(value, dict) else value
            for key, value in profile.items()}
    gaps: list[str] = []
    for error in jsonschema.Draft202012Validator(shape).iter_errors(profile):
        path = list(error.absolute_path)
        if len(path) >= 2 and path[0] in BLOCKS:
            if view[path[0]].pop(path[1], None) is not None:
                gaps.append(f"{_where(path)}: {error.message}; the edge-case questions leave "
                            f"{_place(path)} out")
        elif view.pop(path[0], None) is not None:
            gaps.append(f"{path[0]}: {error.message}; the edge-case questions leave it out")
    for key, empty in (*((block, {}) for block in BLOCKS), ("languages", [])):
        if key not in view:
            gaps.append(_gap("profile", key))
            view[key] = empty
    for block, fields in TOOL_FIELDS.items():
        for name, obj in list(view[block].items()):
            needed = [*fields, "transactional"] if obj.get("kind") == "datastore" else fields
            missing = [field for field in needed if field not in obj]
            gaps += [_gap(f"{block}[{name}]", field) for field in missing]
            if block == "flows" and missing:
                del view[block][name]
    return view, gaps


def access_of(profile: dict, name: str) -> str | None:
    """Return the access of the zone of a group of people or a component, or None when unknown."""
    obj = profile["people"].get(name) or profile["components"].get(name)
    if obj is None:
        return None
    return profile["zones"].get(obj.get("zone"), {}).get("access")


def open_to_internet(profile: dict, flow: dict) -> bool:
    """Return True when the zone of the starter or of the target has the access internet."""
    return "internet" in (access_of(profile, flow["from"]), access_of(profile, flow["to"]))


def _undefined(place: str, key: str, name: str) -> str:
    return f"{place}: {key} {name} is not defined"


def _content_lines(profile: dict, known: dict[str, set]) -> list[str]:
    """Check the references of the tool view; a name in known exists also when the view left its object out."""
    people, components = profile["people"], profile["components"]
    lines: list[str] = []
    for name, obj in people.items():
        place = f"people[{name}]"
        if "zone" in obj and obj["zone"] not in known["zones"]:
            lines.append(_undefined(place, "zone", obj["zone"]))
        if name in known["components"]:
            lines.append(f"{place}: the name is also a component")
    for name, obj in components.items():
        place = f"components[{name}]"
        if "zone" in obj and obj["zone"] not in known["zones"]:
            lines.append(_undefined(place, "zone", obj["zone"]))
        lines += [_undefined(place, "keeps", d) for d in obj.get("keeps", []) if d not in known["data"]]
        if obj.get("kind", "datastore") != "datastore":
            lines += [f"{place}: {key} is permitted only for a datastore"
                      for key in ("keeps", "transactional") if key in obj]
    for name, flow in profile["flows"].items():
        place = f"flows[{name}]"
        defects = _reference_lines(profile, known, place, flow)
        lines += defects
        if not defects and all(flow[key] in people and flow[key] not in components for key in ("from", "to")):
            lines.append(f"{place}: from and to are both groups of people")
    return lines


def _reference_lines(profile: dict, known: dict[str, set], place: str, flow: dict) -> list[str]:
    lines: list[str] = []
    for key in ("from", "to"):
        end = flow[key]
        if end in known["people"] or end in known["components"]:
            if profile["components"].get(end, {}).get("kind") == "datastore":
                lines.append(f"{place}: {key} {end} is a datastore")
        else:
            lines.append(_undefined(place, key, end))
    lines += [_undefined(place, "carries", d) for d in flow.get("carries", []) if d not in known["data"]]
    for target in flow.get("writes", []):
        if target not in known["components"]:
            lines.append(_undefined(place, "writes", target))
        elif profile["components"].get(target, {}).get("kind", "datastore") != "datastore":
            lines.append(f"{place}: writes {target} is not a datastore")
    return lines


def _place(path: list) -> str:
    if len(path) >= 2 and path[0] in BLOCKS:
        return f"{path[0]}[{path[1]}]"
    return "profile"


def _location(path: list) -> str:
    return ".".join(str(part) for part in path) or "profile"


def _where(path: list) -> str:
    if len(path) > 2 and path[0] in BLOCKS:
        return f"{_place(path)}: {_location(path[2:])}"
    return _place(path) if len(path) == 2 and path[0] in BLOCKS else _location(path)


def _error_lines(error) -> list[str]:
    path = list(error.absolute_path)
    instance, kind, value = error.instance, error.validator, error.validator_value
    if path == ["schema"] and kind == "const":
        return [f"schema: {instance} is not supported, use {value}"]
    if len(path) == 2 and path[0] == "languages" and kind == "pattern":
        return [f"languages: {instance} is not two lower-case letters"]
    if "propertyNames" in error.schema_path and "pattern" in error.schema:
        return [f"{_location(path)}: name {instance} does not match {error.schema['pattern']}"]
    place = _place(path)
    if kind == "required":
        return [f"{_where(path)}: missing key {key}" for key in value if key not in instance]
    if kind == "additionalProperties" and value is False:
        known = error.schema.get("properties", {})
        return [f"{_where(path)}: unknown key {key}" for key in instance if key not in known]
    if len(path) == 3 and path[0] in BLOCKS:
        if kind == "oneOf" and all("const" in option for option in value):
            values = ", ".join(str(option["const"]) for option in value)
            return [f"{place}: {path[-1]} {instance} is not one of {values}"]
        if kind == "minItems" and value == 1:
            return [f"{place}: {path[-1]} must hold one or more names"]
    if kind == "type" and value in _TYPE_WORDS:
        if len(path) == 2 and path[0] in BLOCKS:
            return [f"{path[0]}: {path[1]} must be a mapping"]
        if len(path) == 4 and path[0] in BLOCKS and isinstance(path[-1], int):
            return [f"{place}: {path[-2]} must be a list of names"]
        if len(path) == 3 and path[0] in BLOCKS or len(path) == 1:
            return [f"{place}: {path[-1]} must be {_TYPE_WORDS[value]}"]
    return [f"{_where(path)}: {error.message}"]
