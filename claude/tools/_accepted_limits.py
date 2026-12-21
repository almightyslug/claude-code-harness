"""The accepted limits of a project profile."""
from __future__ import annotations

from typing import NamedTuple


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
