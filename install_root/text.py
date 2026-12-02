"""Parse, check and render the root file sources and the colima mounts block."""
import json
import unicodedata

from common import HIDING_CATEGORIES, InvalidSource, LOCATION, PLACEHOLDER


def split_lines(text):
    parts = text.split("\n")
    lines = [part + "\n" for part in parts[:-1]]
    if parts[-1]:
        lines.append(parts[-1])
    return lines


def control_line(text):
    for index, char in enumerate(text):
        if char != "\n" and unicodedata.category(char) in HIDING_CATEGORIES:
            return text.count("\n", 0, index) + 1
    return None


def rendered_source(text, values, encode):
    if not text.strip():
        raise InvalidSource("empty", "the file has no text")
    rendered = PLACEHOLDER.sub(lambda found: encode(values[found.group(1)]), text)
    for candidate in (text, rendered):
        line = control_line(candidate)
        if line is not None:
            raise InvalidSource("invalid text", "control character at line %d" % line)
    return rendered


def settings_text(text, values):
    rendered = rendered_source(text, values, lambda value: json.dumps(value)[1:-1])
    try:
        data = json.loads(rendered)
    except ValueError as error:
        raise InvalidSource("invalid JSON", str(error)) from error
    if not isinstance(data, dict):
        raise InvalidSource("invalid JSON", "not an object")
    return rendered


def mounts_block(text, values):
    rendered = rendered_source(text, values, lambda value: value)
    lines = rendered.rstrip("\n").split("\n")
    if lines[0] != "mounts:":
        raise InvalidSource("invalid mounts block", 'line 1 is not "mounts:"')
    for number, line in enumerate(lines[1:], start=2):
        if not line.startswith((" ", "-")):
            raise InvalidSource("invalid mounts block", 'line %d does not start with a space or "-"' % number)
    if not any(LOCATION.match(line) for line in lines):
        raise InvalidSource("invalid mounts block", 'no "location: /" line in lines 1 to %d' % len(lines))
    return "\n".join(lines) + "\n"


def block_span(lines):
    for start, line in enumerate(lines):
        if line.startswith("mounts:"):
            end = start + 1
            while end < len(lines) and lines[end][:1] in (" ", "-"):
                end += 1
            return start, end
    return None


def with_block(text, block):
    lines = split_lines(text)
    span = block_span(lines)
    if span is None:
        return text + ("" if not text or text.endswith("\n") else "\n") + block
    start, end = span
    return "".join(lines[:start]) + block + "".join(lines[end:])


def installed_block(text):
    lines = split_lines(text)
    span = block_span(lines)
    if span is None:
        return ""
    return "".join(lines[span[0]:span[1]]).rstrip("\n") + "\n"
