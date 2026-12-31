#!/usr/bin/env python3
"""Print one line per format defect of a design spec; exit 1 on a defect."""
from __future__ import annotations

import re
import sys
from pathlib import Path

CHANGE_LINE = re.compile(r"^User-visible change: (yes|no)\s*$", re.M)
OUT_OF_SCOPE = re.compile(r"^#{1,6}\s+(?:\d+(?:\.\d+)*\.?\s+)?Out of scope\s*$", re.M)
LABELS = ("- Class:", "- Point of control:", "- Residual:")
UNKNOWN_INPUT = re.compile(r"Unknown input: (?:refused|limited|passes|not applicable) - \S.*")
UNKNOWN_INPUT_FORMS = (
    'write one of "- Unknown input: refused - <what the person sees>", '
    '"- Unknown input: limited - <the other place that limits the consequences, and what it still permits>", '
    '"- Unknown input: passes - <what this costs>", '
    '"- Unknown input: not applicable - <why the change reads and checks no input>"'
)
NUMBERS_HEAD = re.compile(r"(?:\d+(?:\.\d+)*\.?\s+)?Added or changed numbers")
NUMBERS_FORMAT = '(format: "Numbers" in ~/.claude/practices/common.md)'
VALUE = "<value> - <reason> (source: measurement | judgement | document <URL>)"
NUMBER_TEMPLATES = {
    "Was": "<the values before the change> | new",
    "Exact answer": "<what was examined, and why it does not give the answer>",
    "Caused by": "<who or what can cause the state that the number stops> | none - <what the choice decides>",
    "Controls": "<what it protects or controls>",
    "Changed by": "nobody | administrator | user",
    "Value": VALUE,
    "Default": VALUE,
    "Minimum": VALUE,
    "Maximum": VALUE,
    "Shares": "<the other settings that use the same resource, and what happens when all are at their maximum> | none",
}
CONSTANT_LABELS = ("Value",)
SETTING_LABELS = ("Default", "Minimum", "Maximum")
VALUE_LABELS = CONSTANT_LABELS + SETTING_LABELS
SOURCE = re.compile(r"measurement|judgement|document\s+https?://\S+")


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


FENCE = re.compile(r"(`{3,}|~{3,})(.*)")


def without_fences(text: str) -> str:
    """Blank the lines of fenced code blocks, fence lines included."""
    out = []
    opening = ""
    for line in text.split("\n"):
        m = FENCE.fullmatch(line)
        if opening:
            if m and m.group(1)[0] == opening[0] and len(m.group(1)) >= len(opening) \
                    and not m.group(2).strip():
                opening = ""
            out.append("")
        elif m and not (m.group(1)[0] == "`" and "`" in m.group(2)):
            opening = m.group(1)
            out.append("")
        else:
            out.append(line)
    return "\n".join(out)


def items(body: str) -> list[str]:
    """Return the list items of a body, each with its continuation lines joined by a space."""
    found: list[list[str]] = []
    for line in body.split("\n"):
        if line.startswith("- "):
            found.append([line[2:].strip()])
        elif not line.strip() or re.match(r"#{1,6}\s", line):
            found.append([])
        elif found and found[-1]:
            found[-1].append(line.strip())
    return [" ".join(parts) for parts in found if parts]


def unknown_input_defect(head: str, body: str) -> str | None:
    """Return the defect line of the unknown input answer of a subsection, or None."""
    found = [item for item in items(without_fences(body)) if item.startswith("Unknown input:")]
    if len(found) == 1 and UNKNOWN_INPUT.fullmatch(found[0]):
        return None
    if not found:
        cause = 'no line that starts with "- Unknown input:"'
    elif len(found) > 1:
        cause = 'more than one line that starts with "- Unknown input:"'
    else:
        cause = f'"{found[0]}" has none of the four forms'
    return f"### {head}: {cause}; {UNKNOWN_INPUT_FORMS}"


def value_defect(text: str) -> str | None:
    """Return what is wrong with the text of a value line, or None."""
    head, sep, rest = text.partition(" - ")
    start = rest.rfind("(source: ")
    if not sep or not head.strip() or (start >= 0 and not rest[:start].strip()):
        return "has no reason"
    if start < 0 or not rest.endswith(")"):
        return "has no source at its end"
    if not SOURCE.fullmatch(rest[start + len("(source: "):-1]):
        return "has an unknown source"
    return None


def forbidden_defect(name: str, label: str, line: str, kind: str | None) -> str | None:
    """Return the defect line of a label that the kind of the number forbids, or None."""
    if kind == "nobody" and label in SETTING_LABELS:
        return (f'### {name}: "{line}" is a line of a setting; a constant '
                f'(Changed by: nobody) has only "Value: {VALUE}"')
    if kind in ("administrator", "user") and label in CONSTANT_LABELS:
        return (f'### {name}: "{line}" is a line of a constant; a setting has '
                '"Default:", "Minimum:" and "Maximum:"')
    return None


def label_defect(name: str, label: str, line: str, text: str) -> str | None:
    """Return the defect line of the text of one present line of a number, or None."""
    template = f'write "{label}: {NUMBER_TEMPLATES[label]}"'
    if not text:
        return f'### {name}: "{label}:" has no text; {template}'
    if label == "Maximum" and re.match(r"none\b", text, re.I) and text != "none (owner decision)":
        return f'### {name}: "{line}" has no owner decision; write "Maximum: none (owner decision)"'
    if label == "Maximum" and text == "none (owner decision)":
        return None
    if label == "Caused by" and text.lower() == "none":
        return (f'### {name}: "{line}" does not say what the choice decides; '
                'write "Caused by: none - <what the choice decides>"')
    if label == "Changed by" and text not in ("nobody", "administrator", "user"):
        return f'### {name}: "{line}" names nobody that the format knows; {template}'
    if label in VALUE_LABELS:
        problem = value_defect(text)
        if problem:
            return f'### {name}: "{line}" {problem}; {template}'
    return None


def number_defects(text: str) -> list[str]:
    """Return the defect lines of the section of added or changed numbers."""
    found = [body for head, body in sections(without_fences(text), 2) if NUMBERS_HEAD.fullmatch(head)]
    if not found:
        return ['no "## Added or changed numbers" section; add it with the body "none" when the '
                'change adds or changes no number, else with one ### subsection per number '
                + NUMBERS_FORMAT]
    if len(found) > 1:
        return [f'more than one "## Added or changed numbers" section; keep one {NUMBERS_FORMAT}']
    subs = sections(found[0], 3)
    if not subs:
        if found[0].strip() == "none":
            return []
        return ['the "## Added or changed numbers" section has no ### subsection and its body is '
                f'not "none" {NUMBERS_FORMAT}']
    defects = []
    for name, body in subs:
        by_label: dict[str, list[str]] = {label: [] for label in NUMBER_TEMPLATES}
        for item in items(body):
            label = item.split(":", 1)[0]
            if ":" in item and label in by_label:
                by_label[label].append(item)
        changed = by_label["Changed by"]
        kind = changed[0].split(":", 1)[1].strip() if len(changed) == 1 else None
        kind = kind if kind in ("nobody", "administrator", "user") else None
        required = {"Was", "Exact answer", "Caused by", "Controls", "Changed by", "Shares"}
        if kind == "nobody":
            required |= set(CONSTANT_LABELS)
        elif kind:
            required |= set(SETTING_LABELS)
        for label, lines in by_label.items():
            if not lines:
                if label in required:
                    defects.append(f'### {name}: no line that starts with "- {label}:"; '
                                   f'write "{label}: {NUMBER_TEMPLATES[label]}"')
                continue
            text = lines[0].split(":", 1)[1].strip()
            forbidden = forbidden_defect(name, label, lines[0], kind)
            if forbidden:
                defects.append(forbidden)
            elif len(lines) > 1:
                defects.append(f'### {name}: more than one line that starts with "- {label}:"; keep one')
            else:
                problem = label_defect(name, label, lines[0], text)
                if problem:
                    defects.append(problem)
    return defects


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
            problem = unknown_input_defect(head, body)
            if problem:
                defects.append(problem)

    defects.extend(number_defects(text))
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
