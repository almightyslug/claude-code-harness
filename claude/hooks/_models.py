"""Loader and queries for the workflow models file."""
from __future__ import annotations

import json
from pathlib import Path

MAX_BYTES = 1_000_000


class ModelsError(Exception):
    """A defect of the models file; the text is `<path>: <defect>`."""


def models_path() -> Path:
    """Return the path of the models file."""
    return Path.home() / ".claude" / "workflow" / "models.json"


def load_models(path: Path | None = None) -> dict:
    """Return the parsed models file; raise ModelsError on a defect."""
    path = path or models_path()

    def defect(text: str) -> ModelsError:
        return ModelsError(f"{path}: {text}")

    if not path.is_file():
        raise defect("the file does not exist")
    size = path.stat().st_size
    if size == 0:
        raise defect("the file is empty")
    if size > MAX_BYTES:
        raise defect("the file is larger than 1 MB")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        raise defect("not valid JSON") from None
    if not isinstance(data, dict):
        raise defect("not a JSON object")
    for key in ("roles", "aliases", "agents"):
        if not isinstance(data.get(key), list):
            raise defect(f"no {key} list")
    aliases = {entry.get("alias") for entry in data["aliases"]}
    seen = set()
    for entry in data["roles"]:
        if entry["role"] in seen:
            raise defect(f"duplicate role {entry['role']}")
        seen.add(entry["role"])
        if entry["model"] not in aliases:
            raise defect(f"role {entry['role']}: model {entry['model']} is not an alias")
    role_agents = {entry["agent"] for entry in data["roles"]}
    for entry in data["agents"]:
        if entry["agent"] in role_agents:
            raise defect(f"agent {entry['agent']} is in roles and in agents")
    return data


def allowed_models(models: dict, agent: str) -> list[str] | None:
    """Return the model aliases allowed for an agent type, or None when it has no entry."""
    from_roles = []
    for entry in models["roles"]:
        if entry["agent"] == agent and entry["model"] not in from_roles:
            from_roles.append(entry["model"])
    if from_roles:
        return from_roles
    for entry in models["agents"]:
        if entry["agent"] == agent:
            return list(entry["models"])
    return None


def fallback_model(models: dict, agent: str) -> str | None:
    """Return the model alias of the role <agent>-fallback, or None when the agent has no such role."""
    for entry in models["roles"]:
        if entry["role"] == f"{agent}-fallback":
            return entry["model"]
    return None


def role_model(models: dict, role: str) -> str:
    """Return the model alias of a role id."""
    for entry in models["roles"]:
        if entry["role"] == role:
            return entry["model"]
    raise ModelsError(f"{models_path()}: no role {role}")
