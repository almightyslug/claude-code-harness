"""Load, merge, check and write settings.json for the harness and the personal layer."""
from __future__ import annotations

import copy
import json
import os
import tempfile
from pathlib import Path
from typing import Any

JsonObject = dict[str, Any]


class SettingsError(Exception):
    """A defect of a settings file or of a merge, with the key path where it occurs."""

    def __init__(self, key_path: str, defect: str) -> None:
        super().__init__(f"{key_path}: {defect}")
        self.key_path = key_path
        self.defect = defect


def load(path: Path, home: str) -> JsonObject | None:
    """Return the object of the file with __HOME__ replaced by home, or None when the file is missing."""
    if not path.exists():
        return None
    try:
        text = path.read_text(encoding="utf-8").replace("__HOME__", json.dumps(home)[1:-1])
    except UnicodeDecodeError as error:
        raise SettingsError("top level", "the file is not UTF-8 text") from error
    except OSError as error:
        raise SettingsError("top level", f"the file cannot be read ({error.strerror})") from error
    if not text.strip():
        raise SettingsError("top level", "the file is empty")
    try:
        value = json.loads(text)
    except json.JSONDecodeError as error:
        raise SettingsError(f"line {error.lineno}", f"not valid JSON ({error.msg})") from error
    if not isinstance(value, dict):
        raise SettingsError("top level", "the value is not an object")
    return value


def _kind(value: Any) -> str:
    if isinstance(value, dict):
        return "an object"
    if isinstance(value, list):
        return "an array"
    if isinstance(value, str):
        return "a string"
    if isinstance(value, bool):
        return "true or false"
    if value is None:
        return "null"
    return "a number"


def _merge_value(harness: Any, personal: Any, key_path: str) -> Any:
    if isinstance(harness, dict) and isinstance(personal, dict):
        merged = copy.deepcopy(harness)
        for key, value in personal.items():
            path = f"{key_path}.{key}" if key_path else key
            merged[key] = _merge_value(harness[key], value, path) if key in harness else copy.deepcopy(value)
        return merged
    if isinstance(harness, list) and isinstance(personal, list):
        merged_list = copy.deepcopy(harness)
        merged_list.extend(item for item in copy.deepcopy(personal) if item not in merged_list)
        return merged_list
    structured = (dict, list)
    if isinstance(harness, structured) or isinstance(personal, structured):
        raise SettingsError(
            key_path, f"the harness value is {_kind(harness)}, the personal value is {_kind(personal)}"
        )
    return copy.deepcopy(personal)


def merge(harness: JsonObject, personal: JsonObject) -> JsonObject:
    """Return a new object: objects merge by key, personal scalars win, personal arrays append without repeats."""
    merged: JsonObject = _merge_value(harness, personal, "")
    return merged


def widening(settings: JsonObject) -> str | None:
    """Return the key text of the first setting that widens the sandbox, or None."""
    if "sandbox" in settings:
        return "sandbox"
    permissions = settings.get("permissions")
    if not isinstance(permissions, dict):
        return None
    if "additionalDirectories" in permissions:
        return "permissions.additionalDirectories"
    for entry in permissions.get("allow", []):
        if isinstance(entry, str) and entry.startswith(("Edit(", "Write(")):
            return f"permissions.allow: {entry}"
    return None


def final(harness: JsonObject, personal: JsonObject | None, live: JsonObject | None) -> JsonObject:
    """Return the merged settings with autoMode.environment from personal, else live, else the merge."""
    personal = personal or {}
    result = merge(harness, personal)
    chosen = None
    personal_mode = personal.get("autoMode")
    live_mode = (live or {}).get("autoMode")
    if isinstance(personal_mode, dict) and "environment" in personal_mode:
        chosen = personal_mode["environment"]
    elif isinstance(live_mode, dict) and "environment" in live_mode:
        chosen = live_mode["environment"]
    if chosen is not None:
        result.setdefault("autoMode", {})["environment"] = copy.deepcopy(chosen)
    return result


def write(path: Path, settings: JsonObject) -> None:
    """Replace the file with the formatted settings through a temporary file and an atomic rename."""
    text = json.dumps(settings, indent=2, ensure_ascii=False) + "\n"
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as file:
        file.write(text)
        file.flush()
        os.fsync(file.fileno())
    os.replace(file.name, path)
