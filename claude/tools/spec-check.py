#!/usr/bin/env python3
"""Print one line per format defect of a design spec; exit 1 on a defect."""
from __future__ import annotations

import re
import sys
from pathlib import Path

CHANGE_LINE = re.compile(r"^User-visible change: (yes|no)\s*$", re.M)
OUT_OF_SCOPE = re.compile(r"^#{1,6}\s+(?:\d+(?:\.\d+)*\.?\s+)?Out of scope\s*$", re.M)
LABELS = ("- Class:", "- Point of control:", "- Residual:")


def sections(text: str, level: int) -> list[tuple[str, str]]:
    """Split text into (heading text, body) pairs at headings of exactly this level."""
    mark = "#" * level
    heading = re.compile(r"^(#{1,%d})\s+(.*?)\s*$" % level, re.M)
    found = list(heading.finditer(text))
    result = []
    for i, m in enumerate(found):
        if m.group(1) != mark:
            continue
        end = found[i + 1].start() if i + 1 < len(found) else len(text)
        result.append((m.group(2), text[m.end():end]))
    return result


def starts_sentence(body: str, word: str) -> bool:
    paragraphs = [" ".join(p.split("\n")) for p in re.split(r"\n\s*\n", body.strip())]
    return any(
        p.startswith(word) or re.search(r"\.\s+" + re.escape(word), p)
        for p in paragraphs
    )


def check(text: str) -> list[str]:
    """Return the format defects of a spec text, one line each."""
    if not text.strip():
        return ["the file is empty"]
    defects = []
    changes = CHANGE_LINE.findall(text)
    if not changes:
        defects.append('no line "User-visible change: yes" or "User-visible change: no"')
    elif len(changes) > 1:
        defects.append("more than one User-visible change line")

    top = sections(text, 2)
    intent = next((body for head, body in top if "Intent" in head), None)
    if intent is None:
        defects.append("no ## section with Intent in its heading")
    else:
        for word in ("Today", "After this change"):
            if not starts_sentence(intent, word):
                defects.append(
                    f'the Intent section has no sentence that starts with "{word}"')

    changes_body = next((body for head, body in top if "Changes" in head), None)
    if changes_body is None:
        defects.append("no ## section with Changes in its heading")
    else:
        subs = sections(changes_body, 3)
        if not subs:
            defects.append("the Changes section has no ### subsection")
        for head, body in subs:
            for label in LABELS:
                if not re.search(r"^" + re.escape(label), body, re.M):
                    defects.append(f'### {head}: no line that starts with "{label}"')

    if len(OUT_OF_SCOPE.findall(text)) > 1:
        defects.append("more than one Out of scope heading")
    return defects


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: spec-check.py <spec>", file=sys.stderr)
        return 64
    path = Path(argv[1])
    defects = check(path.read_text(encoding="utf-8")) if path.is_file() \
        else ["the file does not exist"]
    for line in defects:
        print(line)
    return 1 if defects else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
