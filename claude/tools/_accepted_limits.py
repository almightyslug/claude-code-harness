"""The accepted limits of a project profile."""
from __future__ import annotations

import json
import os
import sys
from typing import NamedTuple

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
from profile_check import parse_profile, yaml  # noqa: E402


class LimitChange(NamedTuple):
    """One accepted limit that differs between two profiles; old or new is None when that profile lacks it."""

    component: str
    name: str
    old: str | None
    new: str | None


def _items(value: object) -> list[tuple]:
    return list(value.items()) if isinstance(value, dict) else []


def limits(profile: dict) -> dict[tuple[str, str], str]:
    """Return the text of each accepted limit by component and name; a part of a wrong form is ignored."""
    return {
        (component, name): text
        for component, fields in _items(profile.get("components"))
        for name, text in _items(fields.get("accepted") if isinstance(fields, dict) else None)
        if isinstance(component, str) and isinstance(name, str) and isinstance(text, str)
    }


def changed_limits(old: dict, new: dict) -> list[LimitChange]:
    """Return the limits that differ between two profiles, sorted by component and name."""
    before, after = limits(old), limits(new)
    return [LimitChange(*key, before.get(key), after.get(key))
            for key in sorted(before.keys() | after.keys()) if before.get(key) != after.get(key)]


def add_limit(text: str, component: str, name: str, limit: str) -> str:
    """Return the text of a profile with one more accepted limit of a component; every other character stays.

    A limit that the profile has with the same text changes nothing. Raises ValueError with the cause.
    """
    if not limit.strip() or limit.splitlines() != [limit]:
        raise ValueError("the text of the limit is not one line of text")
    profile = parse_profile(text, "the profile")[0]
    components = dict(_items(profile.get("components")))
    fields = components.get(component)
    if not isinstance(fields, dict):
        raise ValueError(f"the profile has no component {component}")
    accepted = dict(_items(fields.get("accepted")))
    if accepted.get(name) == limit:
        return text
    if name in accepted:
        raise ValueError(f"the component {component} has the accepted limit {name} with another text")
    wanted = {**profile, "components": {**components, component: {**fields, "accepted": {**accepted, name: limit}}}}
    node = _child(_child(yaml.compose(text, Loader=yaml.SafeLoader), "components"), component)
    entry = f"{name}: {json.dumps(limit, ensure_ascii=False)}"
    target = _child(node, "accepted")
    if target is None:
        target, entry = node, f"accepted: {{ {entry} }}"
    changed = _with_entry(text, target, entry) if isinstance(target, yaml.MappingNode) else text
    if parse_profile(changed, "the profile")[0] != wanted:
        raise ValueError(f"the accepted limit {name} does not fit into the text of the component {component}")
    return changed


def _child(node: object, key: str) -> object:
    pairs = node.value if isinstance(node, yaml.MappingNode) else []
    return next((value for name, value in pairs if name.value == key), None)


def _with_entry(text: str, mapping: yaml.MappingNode, entry: str) -> str:
    """Return the text with the entry behind the last one of the mapping."""
    if mapping.flow_style:
        if not mapping.value:
            end = mapping.end_mark.index - 1
            return text[:end] + entry + text[end:]
        end = mapping.value[-1][1].end_mark.index
        return f"{text[:end]}, {entry}{text[end:]}"
    last = mapping
    while not isinstance(last, yaml.ScalarNode) and not last.flow_style:
        last = last.value[-1] if isinstance(last, yaml.SequenceNode) else last.value[-1][1]
    end = last.end_mark.index
    if last.end_mark.column:  # a block scalar ends at the start of the next line
        end = text.find("\n", end) + 1 or len(text)
    before = text[:end] if text[:end].endswith("\n") else text[:end] + "\n"
    return f"{before}{' ' * mapping.value[0][0].start_mark.column}{entry}\n{text[end:]}"
