#!/usr/bin/env python3
"""Measure the start-up context of a claude dir and fail when it passes the limit."""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

PARTS = ("rules", "skills", "agents", "session_start", "subagent_start")
LABELS = {
    "rules": "rules",
    "skills": "skill descriptions",
    "agents": "agent descriptions",
    "session_start": "session start",
    "subagent_start": "subagent start",
}
LAST_LINE = (
    "Shorten the text that grew. "
    "Only the owner can raise the limit in tests/context-budget.json."
)
# An @path token at the start of a word; trailing punctuation is not part of the path.
IMPORT = re.compile(r"(?<!\S)@([^\s`]+?)[.,;:!?)]*(?=\s|$)")
CODE_SPAN = re.compile(r"(`+).*?\1")
FENCE = re.compile(r"^\s*(```|~~~)")


class BudgetError(Exception):
    """A part cannot be measured."""


def size(text: str) -> int:
    return len(text.encode("utf-8"))


def imports(text: str) -> list[str]:
    """Return the @ import paths of a memory file, outside code blocks and code spans."""
    names = []
    in_fence = False
    for line in text.splitlines():
        if FENCE.match(line):
            in_fence = not in_fence
            continue
        if not in_fence:
            names.extend(IMPORT.findall(CODE_SPAN.sub("", line)))
    return names


def rules_size(claude_dir: Path) -> int:
    seen: set[Path] = set()

    def walk(path: Path) -> int:
        if not path.is_file():
            raise BudgetError(f"missing import: {path.name}")
        seen.add(path.resolve())
        text = path.read_text(encoding="utf-8")
        total = size(text)
        for name in imports(text):
            target = path.parent / name
            # Claude Code skips a missing import; a local-only file such as LANGUAGES.md is absent from a clone.
            if target.is_file() and target.resolve() not in seen:
                total += walk(target)
        return total

    start = claude_dir / "CLAUDE.md"
    return walk(start if start.is_file() else claude_dir / "HARNESS.md")


def stage_rules_size(claude_dir: Path) -> int:
    """Return the UTF-8 bytes of workflow/*.md, 0 when the folder is absent."""
    return sum(size(path.read_text(encoding="utf-8")) for path in (claude_dir / "workflow").glob("*.md"))


def front_matter(path: Path) -> list[str]:
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0].strip() != "---":
        return []
    block = []
    for line in lines[1:]:
        if line.strip() == "---":
            break
        block.append(line)
    return block


def unquote(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] == "'":
        return value[1:-1].replace("''", "'")
    if len(value) >= 2 and value[0] == value[-1] == '"':
        return json.loads(value)
    return value


def description(path: Path) -> str:
    """Return the description value of the YAML front matter, or an empty string."""
    block = front_matter(path)
    for index, line in enumerate(block):
        if not line.startswith("description:"):
            continue
        value = line[len("description:"):].strip()
        rest = []
        for follow in block[index + 1:]:
            if follow[:1] not in (" ", "\t") and follow.strip():
                break
            rest.append(follow.strip())
        if value in (">", ">-", ">+", "|", "|-", "|+"):
            joiner = "\n" if value.startswith("|") else " "
            return joiner.join(part for part in rest if part)
        return unquote(" ".join([value] + [part for part in rest if part]))
    return ""


def descriptions_size(paths: list[Path]) -> int:
    return sum(size(description(path)) for path in paths)


def hook_output(claude_dir: Path, part: str, command: list[str], event: dict) -> int:
    with tempfile.TemporaryDirectory() as home:
        os.symlink(claude_dir.resolve(), Path(home) / ".claude")
        env = {**os.environ, "HOME": home}
        env.pop("HARNESS_CONTEXT_OFF", None)
        result = subprocess.run(
            command,
            input=json.dumps(event).encode(),
            capture_output=True,
            env=env,
        )
    if result.returncode != 0:
        raise BudgetError(f"{part}: hook exited with {result.returncode}")
    if not result.stdout:
        raise BudgetError(f"{part}: hook printed nothing")
    return len(result.stdout)


def measure(claude_dir: Path) -> dict[str, int]:
    """Return the size in UTF-8 bytes of each start-up part."""
    claude_dir = Path(claude_dir)
    skills = sorted((claude_dir / "skills").glob("*/SKILL.md"))
    agents = sorted((claude_dir / "agents").glob("*.md"))
    hooks = claude_dir / "hooks"
    return {
        "rules": rules_size(claude_dir),
        "skills": descriptions_size(skills),
        "agents": descriptions_size(agents),
        "session_start": hook_output(
            claude_dir,
            "session_start",
            ["bash", str(hooks / "harness_context.sh")],
            {"cwd": str(claude_dir.resolve().parent)},
        ),
        "subagent_start": hook_output(
            claude_dir,
            "subagent_start",
            [sys.executable, str(hooks / "subagent_context.py")],
            {"agent_type": "implementer"},
        ),
    }


def fmt(number: int) -> str:
    return f"{number:,}".replace(",", " ")


def load_limit(path: Path) -> dict:
    if not path.is_file():
        raise BudgetError(f"missing limit file: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if "stage_rules" not in data:
        raise BudgetError(f"missing stage_rules in {path}")
    return data


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("claude_dir", type=Path)
    parser.add_argument("--limit", type=Path, required=True)
    args = parser.parse_args()
    try:
        limit_data = load_limit(args.limit)
        parts = measure(args.claude_dir)
    except BudgetError as error:
        print(f"Error: {error}")
        return 1
    limit = limit_data["limit"]
    baseline = limit_data["baseline"]
    stage_limit = limit_data["stage_rules"]
    total = sum(parts.values())
    stage = stage_rules_size(args.claude_dir)
    if total <= limit:
        print(f"Startup context: {fmt(total)} bytes of {fmt(limit)}, margin {fmt(limit - total)} bytes.")
    else:
        for part in PARTS:
            delta = parts[part] - baseline[part]
            print(f"{LABELS[part]}: {fmt(parts[part])} bytes (after cycle {fmt(baseline[part])}, {delta:+d})")
        print(f"Total: {fmt(total)} bytes, limit {fmt(limit)} bytes, over by {fmt(total - limit)} bytes.")
    if stage <= stage_limit:
        print(f"Stage rules (workflow/): {fmt(stage)} bytes of {fmt(stage_limit)}.")
    else:
        print(
            f"Stage rules (workflow/): {fmt(stage)} bytes, limit {fmt(stage_limit)} bytes, "
            f"over by {fmt(stage - stage_limit)} bytes."
        )
    if total <= limit and stage <= stage_limit:
        return 0
    print(LAST_LINE)
    return 1


if __name__ == "__main__":
    sys.exit(main())
