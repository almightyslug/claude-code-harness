"""Shell command parser for the Bash guard."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

TMP_MARKER = "<TMP>"
SHELLS = {"bash", "sh", "zsh", "dash", "ksh"}

_WORD_BREAK = set(" \t\n;&|()")
_RESERVED = {"{", "}", "!", "if", "then", "elif", "else", "fi", "do", "done", "while", "until"}
_ASSIGN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_BRACED_NAME = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
_MKTEMP = re.compile(r'"?(?:\$\(\s*mktemp\b[^()`;&|<>\n#]*\)|`\s*mktemp\b[^`;&|<>\n#]*`)"?')
# zsh reads a group or a number range as a part of the word; the lexer splits the word there.
_GLUED_PATTERN = re.compile(r"\(\S*|<\d*-\d*>\S*")
_ANSI_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "0": "\0"}
_PREFIX_OPTIONS_WITH_ARG = {
    "sudo": {"-u", "-g", "-h", "-p", "-C", "-D", "-r", "-t", "-U", "-T", "-a", "-c", "-R",
             "--user", "--group", "--host", "--prompt", "--close-from", "--chdir", "--role",
             "--type", "--other-user", "--command-timeout", "--chroot"},
    "env": {"-u", "-C", "-P", "-L", "-U", "--unset", "--chdir"},
    "xargs": {"-I", "-n", "-P", "-L", "-d", "-E", "-s", "-a", "-J", "-R", "-S",
              "--max-args", "--max-procs", "--max-lines", "--delimiter", "--eof",
              "--max-chars", "--arg-file", "--replace"},
}


class ParseError(Exception):
    """The command is not valid shell: an unterminated quote, substitution or here-document."""


@dataclass
class Segment:
    """One simple command between two separators.

    argv holds dequoted words and raw_argv the same words with their quotes.
    assigns maps each leading NAME=value word to its raw value, quotes kept.
    redirects holds (operator, raw target) pairs; the operator is >, >> or <.
    heredoc holds the here-document or here-string text given on stdin.
    raw is the source text of the segment without the here-document body.
    glued is the zsh pattern text, "(b)" or "<1-5>" and what follows it, that argv and raw_argv cut off a word.
    """

    argv: list[str] = field(default_factory=list)
    raw_argv: list[str] = field(default_factory=list)
    assigns: dict[str, str] = field(default_factory=dict)
    redirects: list[tuple[str, str]] = field(default_factory=list)
    heredoc: str | None = None
    raw: str = ""
    glued: str = ""


@dataclass
class _Draft:
    segment: Segment
    start: int
    end: int
    tokens: list[str] = field(default_factory=list)
    first_word_token: int = -1


@dataclass
class _Sep:
    text: str
    end: int


class _Lexer:
    def __init__(self, text: str):
        self.s = text
        self.n = len(text)
        self.stream: list[_Draft | _Sep | str] = []
        self.draft: _Draft | None = None
        self.pending: list[tuple[_Draft, str, bool]] = []

    def run(self) -> list[_Draft | _Sep | str]:
        s, i = self.s, 0
        while i < self.n:
            c = s[i]
            if c in " \t":
                i += 1
            elif s.startswith("\\\n", i):
                i += 2
            elif c == "#":
                i = self._line_end(i)
            elif c == "\n":
                self._separator("\n", i + 1)
                i = self._read_bodies(i + 1, self.pending)
                self.pending = []
            elif s.startswith(("&&", "||", "|&"), i):
                self._separator(s[i:i + 2], i + 2)
                i += 2
            elif s.startswith("&>", i):
                i = self._redirect(i, i)
            elif c in ";&|()":
                if self.draft is not None and self.draft.end == i:
                    self._mark_glued(self.draft.segment, i)
                self._separator(c, i + 1)
                i += 1
            elif c in "<>" and not s.startswith("(", i + 1):
                i = self._redirect(i, i)
            else:
                start = i
                raw, value, i = self._read_word(i)
                if raw.isdigit() and i < self.n and s[i] in "<>" and not s.startswith("(", i + 1):
                    i = self._redirect(start, i)
                else:
                    self._word(raw, value, start, i)
        for draft, _, _ in self.pending:
            if draft.segment.heredoc is None:
                draft.segment.heredoc = ""
        return self.stream

    def _current(self, start: int) -> _Draft:
        if self.draft is None:
            self.draft = _Draft(Segment(), start, start)
            self.stream.append(self.draft)
        return self.draft

    def _separator(self, text: str, end: int) -> None:
        self.draft = None
        self.stream.append(_Sep(text, end))

    def _word(self, raw: str, value: str, start: int, end: int) -> None:
        draft = self._current(start)
        seg = draft.segment
        draft.end = end
        draft.tokens.append(raw)
        if not seg.argv:
            if not seg.assigns and raw in _RESERVED:
                return
            if _ASSIGN.match(raw):
                name, _, rest = raw.partition("=")
                seg.assigns[name] = rest
                return
            draft.first_word_token = len(draft.tokens) - 1
        seg.argv.append(value)
        seg.raw_argv.append(raw)

    def _mark_glued(self, seg: Segment, i: int) -> None:
        match = _GLUED_PATTERN.match(self.s, i)
        if match:
            seg.glued = match.group()

    def _redirect(self, start: int, i: int) -> int:
        s = self.s
        operator_start = i
        for op in ("&>>", "&>", "<<<", "<<-", "<<", ">>", ">|", ">&", "<&", "<>", ">", "<"):
            if s.startswith(op, i):
                break
        i += len(op)
        while i < self.n and s[i] in " \t":
            i += 1
        target_start = i
        raw, value, i = self._read_word(i)
        if not raw:
            if self.draft is not None and self.draft.segment.glued:
                return i
            raise ParseError(f"redirect {op} without a target")
        draft = self._current(start)
        draft.end = i
        draft.tokens.extend([s[start:target_start].strip(), raw])
        seg = draft.segment
        self._mark_glued(seg, operator_start)
        if op in ("<<", "<<-"):
            self.pending.append((draft, value, op == "<<-"))
        elif op == "<<<":
            seg.heredoc = value if seg.heredoc is None else seg.heredoc + value
        elif op in (">&", "<&"):
            if op == ">&" and not re.fullmatch(r"\d*-?", value):
                seg.redirects.append((">", raw))
        else:
            normalized = {"&>": ">", ">|": ">", "<>": ">", "&>>": ">>"}.get(op, op)
            seg.redirects.append((normalized, raw))
        return i

    def _read_bodies(self, i: int, pending: list[tuple[_Draft | None, str, bool]]) -> int:
        s = self.s
        for draft, delimiter, strip_tabs in pending:
            body_start = i
            lines = []
            while i < self.n:
                end = s.find("\n", i)
                end = self.n if end < 0 else end
                line = s[i:end]
                i = min(end + 1, self.n)
                if strip_tabs:
                    line = line.lstrip("\t")
                if line == delimiter:
                    break
                lines.append(line + "\n")
            else:
                if draft is None:
                    raise ParseError(f"here-document {delimiter!r} is not terminated")
            if draft is not None:
                body = "".join(lines)
                seg = draft.segment
                seg.heredoc = body if seg.heredoc is None else seg.heredoc + body
                self.stream.append(s[body_start:i])
        return i

    def _line_end(self, i: int) -> int:
        end = self.s.find("\n", i)
        return self.n if end < 0 else end

    def _read_word(self, i: int) -> tuple[str, str, int]:
        s = self.s
        start = i
        value: list[str] = []
        while i < self.n:
            c = s[i]
            if c in _WORD_BREAK:
                break
            if c in "<>":
                if not s.startswith("(", i + 1):
                    break
                j = self._skip_parens(i + 1)
                value.append(s[i:j])
            elif c == "\\":
                if s.startswith("\n", i + 1):
                    j = i + 2
                else:
                    value.append(s[i + 1:i + 2])
                    j = i + 2
            elif c == "'":
                j = self._skip_single(i)
                value.append(s[i + 1:j - 1])
            elif c == '"':
                j, text = self._read_double(i)
                value.append(text)
            elif s.startswith("$(", i):
                j = self._skip_parens(i + 1)
                value.append(s[i:j])
            elif s.startswith("${", i):
                j = self._skip_braces(i + 1)
                value.append(s[i:j])
            elif s.startswith("$'", i):
                j = self._skip_ansi(i + 1)
                value.append(_decode_ansi(s[i + 2:j - 1]))
            elif c == "`":
                j = self._skip_backtick(i)
                value.append(s[i:j])
            else:
                j = i + 1
                value.append(c)
            i = j
        return s[start:i], "".join(value), i

    def _read_double(self, i: int) -> tuple[int, str]:
        s = self.s
        value: list[str] = []
        i += 1
        while i < self.n:
            c = s[i]
            if c == '"':
                return i + 1, "".join(value)
            if c == "\\":
                nxt = s[i + 1:i + 2]
                if nxt in ('"', "\\", "$", "`"):
                    value.append(nxt)
                elif nxt != "\n":
                    value.append(c + nxt)
                j = i + 2
            elif s.startswith("$(", i):
                j = self._skip_parens(i + 1)
                value.append(s[i:j])
            elif s.startswith("${", i):
                j = self._skip_braces(i + 1)
                value.append(s[i:j])
            elif c == "`":
                j = self._skip_backtick(i)
                value.append(s[i:j])
            else:
                j = i + 1
                value.append(c)
            i = j
        raise ParseError("unterminated double quote")

    def _skip_single(self, i: int) -> int:
        end = self.s.find("'", i + 1)
        if end < 0:
            raise ParseError("unterminated single quote")
        return end + 1

    def _skip_double(self, i: int) -> int:
        return self._read_double(i)[0]

    def _skip_ansi(self, i: int) -> int:
        s = self.s
        i += 1
        while i < self.n:
            if s[i] == "\\":
                i += 2
            elif s[i] == "'":
                return i + 1
            else:
                i += 1
        raise ParseError("unterminated $' quote")

    def _skip_backtick(self, i: int) -> int:
        s = self.s
        i += 1
        while i < self.n:
            if s[i] == "\\":
                i += 2
            elif s[i] == "`":
                return i + 1
            else:
                i += 1
        raise ParseError("unterminated backtick")

    def _skip_braces(self, i: int) -> int:
        s = self.s
        depth = 0
        while i < self.n:
            c = s[i]
            if c == "\\":
                i += 2
                continue
            if c == "'":
                i = self._skip_single(i)
                continue
            if c == '"':
                i = self._skip_double(i)
                continue
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    return i + 1
            i += 1
        raise ParseError("unterminated ${")

    def _skip_parens(self, i: int) -> int:
        """Return the index after the parenthesis that closes the one at i."""
        s = self.s
        depth = 0
        pending: list[tuple[_Draft | None, str, bool]] = []
        while i < self.n:
            c = s[i]
            if c == "\\":
                i += 2
            elif c == "'":
                i = self._skip_single(i)
            elif c == '"':
                i = self._skip_double(i)
            elif c == "`":
                i = self._skip_backtick(i)
            elif c == "#" and s[i - 1] in " \t\n;&|(":
                i = self._line_end(i)
            elif s.startswith("<<", i) and not s.startswith("<<<", i):
                i += 2
                strip_tabs = s.startswith("-", i)
                i += strip_tabs
                while i < self.n and s[i] in " \t":
                    i += 1
                raw, delimiter, i = self._read_word(i)
                if not raw:
                    raise ParseError("here-document without a delimiter")
                pending.append((None, delimiter, strip_tabs))
            elif c == "\n" and pending:
                i = self._read_bodies(i + 1, pending)
                pending = []
            else:
                if c == "(":
                    depth += 1
                elif c == ")":
                    depth -= 1
                    if depth == 0:
                        return i + 1
                i += 1
        raise ParseError("unterminated $(")


def _decode_ansi(text: str) -> str:
    return re.sub(r"\\(.)", lambda m: _ANSI_ESCAPES.get(m.group(1), m.group(1)), text, flags=re.S)


def _lex(command: str) -> list[_Draft | _Sep | str]:
    stream = _Lexer(command).run()
    for item in stream:
        if isinstance(item, _Draft):
            item.segment.raw = command[item.start:item.end].strip()
    return stream


def _has_content(seg: Segment) -> bool:
    return bool(seg.argv or seg.assigns or seg.redirects or seg.heredoc is not None)


def parse(command: str) -> list[Segment]:
    """Split a command into its simple commands; raise ParseError on invalid shell."""
    return [
        item.segment for item in _lex(command)
        if isinstance(item, _Draft) and _has_content(item.segment)
    ]


def _split_string(text: str) -> list[str]:
    try:
        return [word for seg in parse(text) for word in seg.argv]
    except ParseError:
        return text.split()


def _skip_options(head: str, args: list[str]) -> list[str]:
    with_arg = _PREFIX_OPTIONS_WITH_ARG[head]
    i = 0
    while i < len(args):
        word = args[i]
        if word == "--":
            return args[i + 1:]
        if head == "env" and word in ("-S", "--split-string"):
            return _split_string(" ".join(args[i + 1:i + 2])) + args[i + 2:]
        if head == "env" and word.startswith(("-S", "--split-string=")):
            return _split_string(word.partition("=")[2] if word.startswith("--") else word[2:]) + args[i + 1:]
        if head in ("env", "sudo") and _ASSIGN.match(word):
            i += 1
        elif word.startswith("-") and word != "-":
            i += 2 if word in with_arg else 1
        else:
            break
    return args[i:]


def command_word(seg: Segment) -> list[str]:
    """Return argv without the leading sudo, env, xargs, rtk and rtk proxy prefixes."""
    argv = list(seg.argv)
    while argv:
        head = argv[0]
        if head == "rtk":
            argv = argv[2:] if argv[1:2] == ["proxy"] else argv[1:]
        elif head in _PREFIX_OPTIONS_WITH_ARG:
            argv = _skip_options(head, argv[1:])
        else:
            break
    return argv


def shell_args(args: list[str]) -> tuple[str | None, bool]:
    """Return the -c command of a shell and whether the shell reads commands from stdin."""
    flags = ""
    i = 0
    while i < len(args):
        word = args[i]
        if word == "--":
            i += 1
            break
        if word in ("-o", "+o"):
            i += 2
        elif word.startswith("--"):
            i += 1
        elif word[:1] in ("-", "+") and len(word) > 1:
            flags += word[1:]
            i += 1
        else:
            break
    rest = args[i:]
    if "c" in flags:
        return (rest[0] if rest else None), False
    return None, not rest or "s" in flags or rest[0] == "-"


def substitutions(word: str, in_heredoc: bool = False) -> list[str]:
    """Return the command text of every $(...), backtick, <(...) and >(...) in a raw word.

    With in_heredoc, word is an unquoted here-document body: quotes are literal.
    Nested substitutions follow the one that holds them. Raise ParseError on invalid shell.
    """
    lexer = _Lexer(word)
    found: list[str] = []
    in_double = in_heredoc
    i = 0
    while i < len(word):
        c = word[i]
        if c == "\\":
            i += 2
            continue
        if c == "'" and not in_double:
            i = lexer._skip_single(i)
            continue
        if word.startswith("$'", i) and not in_double:
            i = lexer._skip_ansi(i + 1)
            continue
        if c == '"' and not in_heredoc:
            in_double = not in_double
            i += 1
            continue
        if word.startswith("$(", i) or (not in_double and word.startswith(("<(", ">("), i)):
            end = lexer._skip_parens(i + 1)
            inner = word[i + 2:end - 1]
        elif c == "`":
            end = lexer._skip_backtick(i)
            inner = word[i + 1:end - 1]
        else:
            i += 1
            continue
        found.append(inner)
        for seg in parse(inner):
            for part in [*seg.raw_argv, *seg.assigns.values(), *(t for _, t in seg.redirects)]:
                found.extend(substitutions(part))
        i = end
    return found


def _strip_rtk(draft: _Draft) -> list[str]:
    tokens = list(draft.tokens)
    k = draft.first_word_token
    if k >= 0 and draft.segment.raw_argv[:1] == ["rtk"]:
        count = 2 if draft.segment.raw_argv[1:2] == ["proxy"] and tokens[k + 1:k + 2] == ["proxy"] else 1
        del tokens[k:k + count]
    return tokens


def normalize(command: str) -> str:
    """Return the command with rtk prefixes removed from every segment and whitespace collapsed.

    A command that does not parse is split on whitespace and loses only a leading rtk prefix.
    """
    try:
        stream = _lex(command)
    except ParseError:
        words = command.split()
        if words[:1] == ["rtk"]:
            words = words[2:] if words[1:2] == ["proxy"] else words[1:]
        return " ".join(words)
    parts: list[str] = []
    for item in stream:
        if isinstance(item, _Draft):
            parts.extend(_strip_rtk(item))
        elif isinstance(item, _Sep):
            parts.append(";" if item.text == "\n" else item.text)
        else:
            parts.append(item)
    while parts and parts[-1] == ";":
        parts.pop()
    return " ".join(part for part in parts if part)


def resolve_cwd(command: str, cwd: str) -> tuple[str, str]:
    """Fold a leading `cd <dir> &&` into cwd and return (cwd, rest of the command)."""
    try:
        stream = _lex(command)
    except ParseError:
        return cwd, command
    if len(stream) < 3 or not isinstance(stream[0], _Draft) or not isinstance(stream[1], _Sep):
        return cwd, command
    seg = stream[0].segment
    if stream[1].text != "&&" or len(seg.raw_argv) != 2 or seg.argv[0] != "cd":
        return cwd, command
    if seg.assigns or seg.redirects or seg.heredoc is not None:
        return cwd, command
    target = expand(seg.raw_argv[1], {})
    if not target or target == "-":
        return cwd, command
    return os.path.normpath(os.path.join(cwd, target)), command[stream[1].end:].strip()


def _lookup(name: str, env: dict[str, str]) -> str | None:
    if name in env:
        return env[name]
    if name in ("HOME", "TMPDIR"):
        return os.environ.get(name)
    return None


def expand(raw_word: str, env: dict[str, str]) -> str | None:
    """Expand ~, $HOME, $TMPDIR and the variables in env inside a raw word.

    Return None when any part cannot be resolved. A $(mktemp ...) word gives TMP_MARKER.
    """
    if _MKTEMP.fullmatch(raw_word):
        return TMP_MARKER
    s = raw_word
    out: list[str] = []
    i = 0
    if s.startswith("~"):
        if s[1:2] not in ("", "/"):
            return None
        home = _lookup("HOME", env)
        if home is None:
            return None
        out.append(home)
        i = 1
    in_double = False
    while i < len(s):
        c = s[i]
        if c == "'" and not in_double:
            end = s.find("'", i + 1)
            if end < 0:
                return None
            out.append(s[i + 1:end])
            i = end + 1
        elif c == '"':
            in_double = not in_double
            i += 1
        elif c == "\\":
            nxt = s[i + 1:i + 2]
            if in_double and nxt not in ('"', "\\", "$", "`"):
                out.append(c)
            out.append(nxt)
            i += 2
        elif c == "$":
            match = _BRACED_NAME.match(s, i + 1) or _NAME.match(s, i + 1)
            if match is None:
                if i + 1 < len(s):
                    return None
                out.append(c)
                i += 1
                continue
            value = _lookup(match.group(1) if match.re is _BRACED_NAME else match.group(0), env)
            if value is None:
                return None
            out.append(value)
            i = match.end()
        elif c == "`":
            return None
        else:
            out.append(c)
            i += 1
    return None if in_double else "".join(out)
