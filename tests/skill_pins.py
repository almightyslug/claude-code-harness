"""Check that third-party skill folders match the hashes in third-party-skills.json."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
RECORD = REPO / "third-party-skills.json"
SKILL_ROOTS = ("claude/skills", "claude/.agents/skills")


def skill_folders(root: Path = REPO) -> list[str]:
    """Return the skill folders of the repo, relative to the repo root."""
    found = []
    for skill_root in SKILL_ROOTS:
        base = root / skill_root
        if base.is_dir():
            found += [f"{skill_root}/{p.name}" for p in base.iterdir() if p.is_dir()]
    return sorted(found)


def folder_hash(folder: str, root: Path = REPO) -> str:
    """Return the SHA-256 over the git-tracked files of a folder."""
    out = subprocess.run(
        ["git", "ls-files", "-z", "--", folder],
        cwd=root, check=True, capture_output=True,
    ).stdout
    tracked = [p for p in out.decode().split("\0") if p]
    prefix = folder.rstrip("/") + "/"
    relative = sorted(p[len(prefix):] for p in tracked)
    digest = hashlib.sha256()
    for rel in relative:
        digest.update(rel.encode() + b"\0")
        digest.update((root / folder / rel).read_bytes() + b"\0")
    return digest.hexdigest()


def problems(root: Path = REPO) -> list[str]:
    """Return one text per folder that has no entry or differs from its record."""
    record = json.loads((root / "third-party-skills.json").read_text())
    found = []
    for folder in skill_folders(root):
        entry = record.get(folder)
        if entry is None:
            found.append(
                f"{folder} has no entry in third-party-skills.json; add it as own or third-party"
            )
        elif entry["kind"] == "third-party" and entry["sha256"] != folder_hash(folder, root):
            found.append(
                f"{folder}: the files differ from the record; review the change of the "
                f"third-party code, then run python3 tests/skill_pins.py update {folder}"
            )
    return found


def update(folder: str, root: Path = REPO) -> None:
    """Rewrite the sha256 of a third-party folder in the record."""
    path = root / "third-party-skills.json"
    record = json.loads(path.read_text())
    record[folder]["sha256"] = folder_hash(folder, root)
    path.write_text(json.dumps(record, indent=2) + "\n")


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "update":
        sys.exit("usage: python3 tests/skill_pins.py update <folder>")
    update(sys.argv[2])
