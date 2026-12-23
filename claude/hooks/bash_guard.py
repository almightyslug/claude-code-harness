#!/usr/bin/env python3
"""Guard Bash commands: rule violations, irreversible operations, focus and agent configuration.

PreToolUse: before every other check, a command whose text names the kill switch
or an approval mark folder is denied, and so is a command that writes to one of
them, to a folder that holds one, or to a path in any folder with a part of one
of their names. Then a class 2 command is denied with the reason of its rule. A
class 3 command of a stage session is recorded in the deferred store and denied
(a released entry asks); in any other session it asks. A write into the project
outside the focus of the session is denied. Then the first write of each guard file of
config_gate.py in a session and project asks, a parallel write of the same file
while its prompt is open is denied, a guard folder asks on every run, and the
first write to other agent configuration in a session and project asks. A
session with a stage grant passes the guard paths. Every ask of one command
shows in one joined prompt. `short-path.py approve` asks on every run, with the counts of the change.
An approval of the spec stage or of the short path is denied unless it is the whole command in its plain form.
PostToolUse marks a released or deferred entry done and writes the approval marks
that config_gate.py also reads: one per approved guard file, and the session marker
for other configuration; PostToolUseFailure marks a released or deferred entry failed
and removes the "prompt shown" marks. A target that does not resolve asks only when
the raw command names a protected path. An internal error in PreToolUse asks the
owner and names the error; the kill switch denials run before any helper beyond
_protect, _shell, _destructive and _paths is needed, a command on which the
protected path match fails is denied, and a class 3 command of a stage session is
denied when the deferred store fails. PostToolUse and PostToolUseFailure print
nothing on an error.

Kill switch: ~/.claude/harness.off.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, os.path.dirname(__file__))

# A helper that fails to import must not stop the kill switch denials; main raises the kept errors.
_IMPORT_ERRORS: list[Exception] = []
_PROTECT_READY = _PARSER_READY = False
try:
    from _protect import check_failed_text, name_denial, named_text, protected_denial, raw_protected  # noqa: E402
    _PROTECT_READY = True
except Exception as _exc:
    _IMPORT_ERRORS.append(_exc)
try:
    from _destructive import _SHELLS, Verdict, _shell_args, classify  # noqa: E402
    from _paths import (  # noqa: E402
        FOLDER_TEXT, GUARD_TEXT, HOME, REPEAT_TEXT, SEPARATE_TEXT, STAGE_SESSION_VAR, STATE_DIR, TOOLS_DIR,
        approve_guards, cleanup, focus_allows, focus_denial, focus_file, guard_asks, guard_hits, has_grant,
        is_protected, load_focus, main_repo_root, marker_path, marker_root, plain_word, release_prompt,
        ungranted_guards, unreadable_focus,
    )
    from _shell import TMP_MARKER, ParseError, Segment, command_word, expand, parse, substitutions  # noqa: E402
    _PARSER_READY = True
except Exception as _exc:
    _IMPORT_ERRORS.append(_exc)
try:
    import _deferred  # noqa: E402
    import _secrets  # noqa: E402
    from _excluded import excluded_denial  # noqa: E402
except Exception as _exc:
    _IMPORT_ERRORS.append(_exc)

_GIT_OPTIONS_WITH_ARG = {"-c", "--git-dir", "--work-tree", "--namespace"}
_HEREDOC_MESSAGE = re.compile(r"\$\(\s*cat\s*<<-?\s*(['\"]?)(\w+)\1[ \t]*\n(.*?)\n[ \t]*\2[ \t]*\n?\s*\)", re.S)
_SHORT_MESSAGE_FLAGS = re.compile(r"-[a-zA-Z]*m")
_SPEC_APPROVE = re.compile(r"""spec[\s'"\\,]+approve\b""")
_SPEC_APPROVE_DENIAL = (
    "run each approval of the spec stage as its own Bash call, with nothing before or after it, in exactly this form: "
    "python3 ~/.claude/tools/stage.py spec approve <kind> --spec <spec>"
)
_SPEC_APPROVE_TEXT_ONLY = (
    "this command holds the text of a spec approval, and the prompt cannot tell what the command approves. It can "
    "approve the finished spec of a cycle, and then the plan, the code and the final review follow each other "
    "without your approval. Decline, unless the command only handles this text."
)
# The shell expands ~ only at the start of a word, so a word has one of the two leads.
_LITERAL_LEAD = re.compile(r"^(?:~/|--[a-z]+=)")
_APPROVE_WORD = re.compile(r"\bapprove\b")
_SHORT_PATH_DENIAL = (
    "run a short path approval as its own Bash call, with nothing before or after it, in exactly this form: "
    "python3 ~/.claude/tools/short-path.py approve [--repo <folder>] [--type <type>]"
)
_SHORT_PATH_TEXT_ONLY = (
    "this command holds the text of a short path approval, and the prompt cannot tell which change the command "
    "lets the agent commit. Decline, unless the command only handles this text."
)
_GUARD_PATH = re.compile(r"[A-Za-z0-9._/-]+", re.ASCII)
_SHORT_PATH_TOOL = "~/.claude/tools/short-path.py"
_SHORT_PATH_TIMEOUT = 10
_SHORT_PATH_LEAD = "this lets the agent commit the guard change in {name} through the short path: "
_SHORT_PATH_TAIL = " Declining keeps the change uncommitted."
_SHORT_PATH_UNREAD = (
    "?: ? changed lines; other files: ? files, ? changed lines."
    + _SHORT_PATH_TAIL
    + " The hook could not read the change. Decline, and ask the agent to run short-path.py again."
)
_SPEC_APPROVE_TEXTS = {
    "contract": "this records your approval of the contract of {name}: {count} items. Declining records nothing.",
    "coverage": (
        "this records that the plan stage of {name} may start although Jev returned {count} errors. "
        "Declining records nothing."
    ),
    "logic-review": (
        "this records that you decided the findings that are open after round 2 of the logic review "
        "of {name}. Declining records nothing."
    ),
    "spec": (
        "this approves the finished spec of {name}. {change} After this, the plan, the code and the final review "
        "follow each other without your approval. They wait for you only when a question comes back, when a "
        "protected file is needed, or when a dangerous security finding needs your decision. If the plan edits "
        "~/.claude, you are asked for that permission at the start of the code and of the final review. "
        "{plan}Declining records nothing."
    ),
}
_SPEC_CHANGE_TEXTS = {
    "yes": "The spec says that it changes what a user sees or does.",
    "no": "The spec says that it changes nothing that a user sees or does, so no UX review ran.",
    None: (
        "It could not be read whether the spec changes something for a user. Decline, and ask the agent to "
        "check the path and the line User-visible change."
    ),
}
_SPEC_APPROVE_GENERIC = "this records an approval of the spec stage. Declining records nothing."

PROTECTED_TOKENS = (".claude/", ".claude-personal/", "CLAUDE.md", ".mcp.json")
_GUARD_LINE = "this edits a guard of the harness ({path})."
_CONFIG_APPROVAL = "Approving once allows every such edit for the rest of this session in this project."
_CONFIG_GRANT = "every other edit of agent configuration in this project"
_READERS = {"cat", "less", "head", "tail", "grep", "diff", "wc", "git"}
_PLAIN_READERS = {"cat", "head", "tail", "grep", "diff", "wc", "ls"}
_STDIN_SHELLS = {"bash", "sh", "zsh"}
HARNESS_WRITES = {"add", "update", "rm", "apply", "rollback"}

_OPTIONS_WITH_ARG = {
    "tee": set(),
    "rm": set(),
    "touch": {"-r", "-t", "-d", "-A"},
    "truncate": {"-s", "-r", "--size", "--reference"},
    "cp": {"-S", "--suffix"},
    "mv": {"-S", "--suffix"},
    "ln": {"-S", "--suffix"},
    "install": {"-m", "--mode", "-o", "--owner", "-g", "--group", "-S", "--suffix"},
    "rsync": {"-e", "--rsh", "-f", "--filter", "--exclude", "--include"},
}
_TARGET_DIRECTORY = ("-t", "--target-directory")
_COPY_COMMANDS = ("cp", "mv", "install", "rsync", "ln")
_CONTENTS_SUFFIXES = ("/", "/.")
_INTERPRETER = re.compile(r"python[\d.]*|node|perl")
_CODE_FLAGS = {"python": {"-c"}, "node": {"-e", "--eval", "-p", "--print"}, "perl": {"-e", "-E"}}
_WRITE_CALL = re.compile(
    r"""\bopen\s*\((?:[^()]|\([^()]*\))*?,\s*(?:mode\s*=\s*)?['"][rbt]*[wax+>]"""
    r"|write_text|write_bytes|writeFileSync|appendFileSync|os\.remove|unlink|shutil\."
)
_STRING_LITERAL = re.compile(r"""(['"])([~\w./-]+)\1""")
_PATH_LIKE = re.compile(r".*/.*|.*\w\.\w+")
_CHMOD_MODE = re.compile(r"(?:[0-7]+|[ugoa]*(?:[-+=][rwxXstugo]*)+)(?:,[ugoa]*(?:[-+=][rwxXstugo]*)+)*")
_PERL_INPLACE = re.compile(r"-[lnpaswWT0-9]*i")
_REMOTE_PATH = re.compile(r"[^/]*:")
_DYNAMIC_WORD = re.compile(r"[$`]")
# A here-document body expands only when no character of its delimiter is quoted.
_UNQUOTED_HEREDOC = re.compile(r"(?<!<)<<-?[ \t]*[\w.-]+(?![^\s;&|<>()])")


@dataclass
class _Visit:
    seg: Segment
    cwd: str
    env: dict
    cwd_unknown: bool


class _Target(NamedTuple):
    """The path of a write target, None when it does not resolve, and the raw word that names it."""

    path: str | None
    word: str


def write_targets(
    segments: list[Segment], env: dict, cwd: str, visits: list[_Visit] | None = None,
    cwd_unknown: bool = False,
) -> tuple[list[_Target], bool, list[str]]:
    """Return the write targets of the segments, whether a target did not resolve, and the names.

    cwd is the folder that the segments start in; a relative target is relative to
    it. With cwd_unknown set, that folder is unknown and a relative target does not
    resolve. Variables that the segments assign are added to env. The names are every
    expanded target as the command writes it, also when its folder is unknown, and
    every operand of ln. When visits is given, it receives each segment that runs,
    nested ones included, with its folder and the variables set before it.
    """
    targets: list[_Target] = []
    names: list[str | None] = []
    unknown = False
    base = None if cwd_unknown else _Target("", "")
    previous_heredoc: str | None = None
    for seg in segments:
        # A pipe is not recorded, so a heredoc of the previous segment counts as stdin.
        stdin_text = seg.heredoc if seg.heredoc is not None else previous_heredoc
        previous_heredoc = seg.heredoc
        _track_assigns(seg, env)
        if seg.argv[:1] == ["cd"] or _pushd_folder(seg):
            base = _cd(seg, base, env)
            continue
        if seg.argv[:1] in (["pushd"], ["popd"]):
            base = None
            continue
        seg_cwd = os.path.join(cwd, base.path) if base and base.path else cwd
        if visits is not None:
            visits.append(_Visit(seg, seg_cwd, dict(env), base is None))
        values = [_target(target, env) for op, target in seg.redirects if op in (">", ">>")]
        argv = command_word(seg)
        inner_texts = substitutions(seg.raw)
        if seg.heredoc is not None and _UNQUOTED_HEREDOC.search(seg.raw):
            inner_texts += substitutions(seg.heredoc, in_heredoc=True)
        if argv:
            stripped = len(seg.argv) - len(argv)
            verbatim = seg.argv[stripped:] == argv
            raw_command = seg.raw_argv[stripped] if verbatim else argv[0]
            unknown |= "xargs" in seg.argv[:stripped] or bool(_DYNAMIC_WORD.search(raw_command))
            inner_texts += _shell_text(argv, stdin_text)
            raw_args = seg.raw_argv[stripped + 1:] if verbatim else argv[1:]
            found, code_unknown = _command_targets(argv, raw_args, seg.heredoc, env, seg_cwd)
            if not verbatim:
                found = [target._replace(word=seg.raw) for target in found]
            values += found
            unknown |= code_unknown
            if os.path.basename(argv[0]) == "ln":
                # A link made here can move a later write of the same command into a protected folder.
                names += [expand(raw_args[i], env) for i in _operands(argv[1:], _OPTIONS_WITH_ARG["ln"])]
        names += [target.path for target in values]
        for text in inner_texts:
            try:
                inner_targets, inner_unknown, inner_names = write_targets(
                    parse(text), dict(env), seg_cwd, visits, cwd_unknown=base is None,
                )
            except ParseError:
                inner_targets, inner_unknown, inner_names = [], True, []
            unknown |= inner_unknown
            names += inner_names
            values += inner_targets
        for target in values:
            if target.path is not None and target.path.startswith(TMP_MARKER):
                continue
            if target.path is None or (base is None and not os.path.isabs(target.path)):
                unknown = True
            else:
                targets.append(_below(base, target._replace(word=target.word + seg.glued)))
    return targets, unknown, [name for name in names if name is not None]


def _target(raw: str, env: dict) -> _Target:
    return _Target(expand(raw, env), raw)


def _below(base: _Target | None, target: _Target) -> _Target:
    if base is None or not base.path or os.path.isabs(target.path):
        return target
    return _Target(os.path.join(base.path, target.path), f"{base.word}/{target.word}")


def _pushd_folder(seg: Segment) -> bool:
    return seg.argv[:1] == ["pushd"] and len(seg.argv) == 2 and not seg.argv[1].startswith(("+", "-"))


def _track_assigns(seg: Segment, env: dict) -> None:
    pairs = list(seg.assigns.items()) if not seg.argv else []
    if seg.argv[:1] == ["export"]:
        pairs += [tuple(raw.split("=", 1)) for raw in seg.raw_argv[1:] if re.match(r"[A-Za-z_]\w*=", raw)]
    for name, raw in pairs:
        value = expand(raw, env)
        if value is None:
            env.pop(name, None)
        else:
            env[name] = value


def _shell_text(argv: list[str], stdin_text: str | None) -> list[str]:
    if os.path.basename(argv[0]) not in _SHELLS:
        return []
    command, reads_stdin = _shell_args(argv[1:])
    if command is None and reads_stdin:
        command = stdin_text
    return [] if command is None else [command]


def _cd(seg: Segment, base: _Target | None, env: dict) -> _Target | None:
    raw_args = [raw for word, raw in zip(seg.argv[1:], seg.raw_argv[1:]) if word not in ("-L", "-P")]
    path = expand(raw_args[0], env) if raw_args else os.environ.get("HOME")
    if path is None or path == "-":
        return None
    # zsh replaces the first of two operands in the current folder, so the word holds all of them.
    word = (" ".join(raw_args) or "~") + seg.glued
    if os.path.isabs(path):
        return _Target(os.path.normpath(path), word)
    return None if base is None else _below(base, _Target(path, word))


def _command_targets(
    argv: list[str], raw_args: list[str], heredoc: str | None, env: dict, cwd: str,
) -> tuple[list[_Target], bool]:
    name = os.path.basename(argv[0])
    if name in _COPY_COMMANDS:
        return _copy_targets(name, argv[1:], raw_args, env, cwd), False
    raws, unknown = _raw_targets(argv, raw_args, heredoc)
    return [_target(raw, env) for raw in raws], unknown


def _raw_targets(argv: list[str], raw_args: list[str], heredoc: str | None) -> tuple[list[str], bool]:
    name = os.path.basename(argv[0])
    args = argv[1:]
    if _is_harness_write(argv):
        return [os.path.join(HOME, ".claude", "harness")], False
    if name in ("tee", "rm", "touch", "truncate"):
        return [raw_args[i] for i in _operands(args, _OPTIONS_WITH_ARG[name])], False
    if name == "dd":
        outputs = [raw for word, raw in zip(args, raw_args) if word.startswith("of=")]
        quoted = any(not raw.startswith("of=") for raw in outputs)
        return [raw[3:] for raw in outputs if raw.startswith("of=")], quoted
    if name == "chmod":
        return [raw for word, raw in zip(args, raw_args)
                if not _CHMOD_MODE.fullmatch(word) and not word.startswith("-")], False
    if name == "sed":
        return _sed_files(args, raw_args), False
    if _INTERPRETER.fullmatch(name):
        kind = "python" if name.startswith("python") else name
        files = _perl_files(args, raw_args) if kind == "perl" else []
        literals, unknown = _code_targets(_code_texts(kind, args, heredoc))
        return files + literals, unknown
    return [], False


def _is_harness_write(argv: list[str]) -> bool:
    words = [os.path.basename(word) for word in argv[:2]]
    k = 0 if words[:1] == ["harness.mjs"] else 1 if words == ["node", "harness.mjs"] else -1
    return k >= 0 and argv[k + 1:k + 2] != [] and argv[k + 1] in HARNESS_WRITES


def _operands(args: list[str], with_arg: set[str]) -> list[int]:
    found: list[int] = []
    options = True
    i = 0
    while i < len(args):
        word = args[i]
        if options and word == "--":
            options = False
        elif options and word.startswith("-") and word != "-":
            i += word in with_arg
        else:
            found.append(i)
        i += 1
    return found


def _copy_targets(name: str, args: list[str], raw_args: list[str], env: dict, cwd: str) -> list[_Target]:
    operands = _copy_operands(name, args, raw_args)
    if operands is None:
        return []
    sources, raw_destination = operands
    destination = _target(raw_destination, env)
    writes_destination = destination.path is None or not os.path.isdir(os.path.join(cwd, destination.path))
    targets: list[_Target] = []
    for raw in sources:
        source = _target(raw, env)
        if name == "mv":
            targets.append(source)
        if source.path is None:
            writes_destination = True
            continue
        if source.path.endswith(_CONTENTS_SUFFIXES):
            writes_destination = True
        elif destination.path is not None:
            word = raw_destination if plain_word(raw) else raw
            targets.append(_Target(os.path.join(destination.path, os.path.basename(source.path)), word))
    if writes_destination:
        targets.append(destination)
    return targets


def _copy_operands(name: str, args: list[str], raw_args: list[str]) -> tuple[list[str], str] | None:
    # rsync -t keeps modification times; it names no target folder.
    directory_flags = () if name == "rsync" else _TARGET_DIRECTORY
    operands = _operands(args, _OPTIONS_WITH_ARG[name] | set(directory_flags))
    sources = [raw_args[i] for i in operands]
    for i, word in enumerate(args):
        if word in directory_flags and i + 1 < len(args):
            return sources, raw_args[i + 1]
        if directory_flags and word.startswith("--target-directory="):
            return sources, raw_args[i].split("=", 1)[1]
    if len(operands) < 2 or (name == "rsync" and _REMOTE_PATH.match(args[operands[-1]])):
        return None
    return sources[:-1], sources[-1]


def _sed_files(args: list[str], raw_args: list[str]) -> list[str]:
    inplace = script_given = False
    files: list[str] = []
    i = 0
    while i < len(args):
        word = args[i]
        if word in ("-e", "-f", "--expression", "--file"):
            script_given = True
            i += 1
        elif word.startswith(("--expression=", "--file=")):
            script_given = True
        elif word.startswith("--in-place"):
            inplace = True
        elif word.startswith("-") and word != "-" and not word.startswith("--"):
            flags = word[1:]
            if "i" in flags:
                inplace = True
                suffix = args[i + 1] if flags.endswith("i") and i + 1 < len(args) else None
                # BSD sed takes the next word as the backup suffix: `sed -i '' ...`.
                if suffix is not None and (suffix == "" or (suffix.startswith(".") and "/" not in suffix)):
                    i += 1
            elif flags[-1:] in ("e", "f"):
                script_given = True
                i += 1
        else:
            files.append(raw_args[i])
        i += 1
    if not inplace:
        return []
    return files if script_given else files[1:]


def _perl_files(args: list[str], raw_args: list[str]) -> list[str]:
    inplace = script_given = False
    files: list[str] = []
    i = 0
    while i < len(args):
        word = args[i]
        if word == "--":
            files += raw_args[i + 1:]
            break
        if word.startswith("-") and word != "-":
            inplace |= bool(_PERL_INPLACE.match(word))
            if word[-1] in "eE":
                script_given = True
                i += 1
        else:
            files.append(raw_args[i])
        i += 1
    if not inplace:
        return []
    return files if script_given else files[1:]


def _code_texts(kind: str, args: list[str], heredoc: str | None) -> list[str]:
    flags = _CODE_FLAGS[kind]
    texts = [
        args[i + 1] for i, word in enumerate(args[:-1])
        if word in flags or (kind == "perl" and re.fullmatch(r"-[a-zA-Z]*[eE]", word))
    ]
    if not texts and heredoc is not None and all(word.startswith("-") for word in args):
        texts.append(heredoc)
    return texts


def _code_targets(texts: list[str]) -> tuple[list[str], bool]:
    targets: list[str] = []
    unknown = False
    for text in texts:
        if not _WRITE_CALL.search(text):
            continue
        # Any path in the code may be computed, so the target set is never complete.
        unknown = True
        targets += [m.group(2) for m in _STRING_LITERAL.finditer(text) if _PATH_LIKE.fullmatch(m.group(2))]
    return targets, unknown


def _git(cwd: str, *args: str) -> str:
    try:
        cp = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, timeout=5)
    except Exception:
        return ""
    return cp.stdout.strip() if cp.returncode == 0 else ""


def _default_branch(cwd: str) -> str | None:
    head = _git(cwd, "symbolic-ref", "--short", "refs/remotes/origin/HEAD")
    if head:
        return head[len("origin/"):] if head.startswith("origin/") else head
    for name in ("main", "master"):
        if _git(cwd, "rev-parse", "--verify", "--quiet", "refs/heads/" + name):
            return name
    return None


def _resolved_targets(command: str, cwd: str) -> tuple[list[str], list[str], bool, list[str]]:
    """Return the real path and the word of each write target, whether a target did not resolve, and the names."""
    try:
        found, unknown, names = write_targets(parse(command), {}, cwd)
    except ParseError:
        return [], [], True, []
    paths = [os.path.realpath(os.path.join(cwd, target.path)) for target in found]
    return paths, [target.word for target in found], unknown, names


def _only_reads(seg: Segment) -> bool:
    writes = any(op != "<" and target != "/dev/null" for op, target in seg.redirects)
    return bool(seg.argv) and seg.argv[0] in _PLAIN_READERS and not writes and not substitutions(seg.raw)


def _without_last_reads(command: str) -> str:
    """Return the command without its last reads: no write comes after them to use what they read."""
    try:
        segments = parse(command)
    except ParseError:
        return command
    while segments and _only_reads(segments[-1]):
        before, _, after = command.rpartition(segments.pop().raw)
        command = before + after
    return command


def _config_targets(
    command: str, targets: list[str], unknown: bool, cwd: str, root: str,
) -> tuple[list[str], str | None]:
    """Return the guard paths of the targets and the label of the first other configuration write, or None."""
    guards: list[str] = []
    label = None
    for target in targets:
        hit = guard_hits(target, root)
        guards += hit
        if not hit and label is None and is_protected(target, cwd, root):
            label = os.path.relpath(target, root if target.startswith(root + os.sep) else HOME)
    if label is None and unknown and any(token in _without_last_reads(command) for token in PROTECTED_TOKENS):
        label = "a path the guard cannot resolve"
    return list(dict.fromkeys(guards)), label


def _ask_reason(once: list[str], files: list[str], label: str | None) -> str | None:
    """Return the one prompt text for the asks, or None; once holds texts that grant nothing for the session."""
    config_line = f"this command writes agent configuration ({label})." if label else None
    if len(once) + len(files) + bool(label) < 2:
        if once:
            return once[0]
        if files:
            return GUARD_TEXT.format(path=files[0])
        if config_line:
            return f"{config_line} {_CONFIG_APPROVAL} {SEPARATE_TEXT}"
        return None
    lines = once + [_GUARD_LINE.format(path=path) for path in files] + ([config_line] if config_line else [])
    grants = (["edits of " + ", ".join(files)] if files else []) + ([_CONFIG_GRANT] if label else [])
    if grants:
        lines.append("Approving allows, for the rest of this session: " + "; and ".join(grants) + ".")
    return "\n".join(lines)


def _installer_hit(visit: _Visit) -> list[str] | None:
    """Return the words after the install.sh of a harness checkout that the segment names, else None."""
    seg = visit.seg
    named = [(i, raw) for i, raw in enumerate(seg.raw_argv)] + [(-1, raw) for op, raw in seg.redirects if op == "<"]
    for i, raw in named:
        word = seg.argv[i] if i >= 0 else raw
        value = expand(raw, visit.env)
        if os.path.basename(word if value is None else value) != "install.sh":
            continue
        if value is None or (visit.cwd_unknown and not os.path.isabs(value)):
            return seg.argv[i + 1:]
        folder = os.path.dirname(os.path.realpath(os.path.join(visit.cwd, value)))
        if os.path.isdir(os.path.join(folder, "claude", "hooks")):
            return seg.argv[i + 1:]
    return None


def _link_dirs(args: list[str]) -> list[str]:
    return [args[i + 1] for i, arg in enumerate(args[:-1]) if arg == "--link"]


GRANT_FLAG = "--grant-config"
_STAGE_NAME = re.compile(r"[a-z][a-z-]*")
_GRANT_TEXT_ONLY = (
    f"this command holds {GRANT_FLAG}, the flag that gives a stage session the right to edit "
    "agent configuration (~/.claude, .claude/, CLAUDE.md). Declining runs nothing."
)


def _visits(command: str, cwd: str) -> list[_Visit]:
    """Return each segment that the command runs, nested ones included; invalid shell ends the list."""
    visits: list[_Visit] = []
    try:
        write_targets(parse(command), {}, cwd, visits)
    except ParseError:
        return visits
    return visits


def _words(visit: _Visit) -> list[str]:
    """Return the expanded words of a segment; a word that does not resolve keeps its dequoted text."""
    expanded = (expand(raw, visit.env) for raw in visit.seg.raw_argv)
    return [word if value is None else value for word, value in zip(visit.seg.argv, expanded)]


def _tool_words(visit: _Visit, tool: str) -> list[str]:
    """Return the words after the first word that names the file of the tool."""
    words = _words(visit)
    names = [os.path.basename(word) for word in words]
    return words[names.index(tool) + 1:] if tool in names else []


def _is_grant_word(word: str) -> bool:
    return word == GRANT_FLAG or word.startswith(GRANT_FLAG + "=")


def _grant_reason(visit: _Visit) -> str:
    verb, stage = [*_tool_words(visit, "stage.py"), "", ""][:2]
    if verb not in ("start", "resume") or not _STAGE_NAME.fullmatch(stage):
        return _GRANT_TEXT_ONLY
    return (
        f"this {'starts' if verb == 'start' else 'continues'} the {stage} stage with the right to edit agent "
        "configuration (~/.claude, .claude/, CLAUDE.md) until the stage ends, because the plan edits such files. "
        "Declining starts nothing."
    )


def _grant_reasons(command: str, visits: list[_Visit]) -> list[str]:
    """Return one prompt text for each stage that gets the grant flag, and one for a flag outside these calls."""
    reasons: list[str] = []
    rest = command
    for visit in visits:
        flags = [_is_grant_word(word) for word in _words(visit)]
        if any(flags):
            reasons.append(_grant_reason(visit))
            others = [raw for raw, is_flag in zip(visit.seg.raw_argv, flags) if not is_flag]
            rest = " ".join([rest.replace(visit.seg.raw, ""), *others])
    if GRANT_FLAG in rest:
        reasons.append(_GRANT_TEXT_ONLY)
    return list(dict.fromkeys(reasons))


def _installer_reasons(visits: list[_Visit]) -> list[str]:
    """Return one ask text for each effect of the install.sh of a harness checkout that the command runs."""
    reasons: list[str] = []
    previous: list[str] | None = None
    for visit in visits:
        argv = command_word(visit.seg)
        name = os.path.basename(argv[0]) if argv else ""
        named = _installer_hit(visit)
        hit = named
        if name in _READERS:
            hit = None
        elif hit is None and name in _STDIN_SHELLS and _shell_args(argv[1:]) == (None, True):
            hit = previous
        previous = named
        if hit is None:
            continue
        if "--link-only" in hit:
            dirs = ", ".join(_link_dirs(hit))
            reasons.append(
                f"this command links ~/.claude, guards included, into {dirs}; "
                f"approve only if {dirs} is a config folder of yours."
            )
        else:
            reasons.append("this command replaces the guards in ~/.claude with the files of the repository")
    return list(dict.fromkeys(reasons))


def _git_call(argv: list[str], cwd: str) -> tuple[str, list[str], str] | None:
    """Return (subcommand, its arguments, working directory) of a git command, or None."""
    if not argv or os.path.basename(argv[0]) != "git":
        return None
    directory = cwd
    i = 1
    while i < len(argv) and argv[i].startswith("-"):
        if argv[i] == "-C" and i + 1 < len(argv):
            directory = os.path.join(directory, argv[i + 1])
            i += 2
        else:
            i += 2 if argv[i] in _GIT_OPTIONS_WITH_ARG else 1
    return (argv[i], argv[i + 1:], directory) if i < len(argv) else None


def _commit_message(args: list[str], directory: str) -> str:
    """Return the message that the -m and -F options of a git commit give."""
    parts: list[str] = []
    i = 0
    while i < len(args):
        arg = args[i]
        value = None
        if arg.startswith("--message=") or arg.startswith("--file="):
            value = arg.split("=", 1)[1]
        elif arg in ("--message", "--file") or (_SHORT_MESSAGE_FLAGS.fullmatch(arg) or arg == "-F"):
            i += 1
            value = args[i] if i < len(args) else None
        elif arg.startswith("-m") and not arg.startswith("--"):
            value = arg[2:]
        elif arg.startswith("-F") and not arg.startswith("--"):
            value = arg[2:]
        if value is not None:
            if arg.startswith(("--file", "-F")):
                try:
                    with open(os.path.join(directory, value)) as fh:
                        value = fh.read()
                except OSError:
                    value = None
            else:
                match = _HEREDOC_MESSAGE.search(value)
                value = match.group(3) if match else value
        if value is not None:
            parts.append(value)
        i += 1
    return "\n\n".join(parts)


_GIT_OVERRIDE = re.compile(r"GIT_(?:INDEX_FILE|DIR|WORK_TREE)=|--git-dir|--work-tree")


def _cd_target(argv: list[str]) -> str | None:
    """Return the folder that a plain `cd <folder>` names, else None."""
    if len(argv) == 2 and argv[0] == "cd" and not argv[1].startswith(("-", "~")) and "$" not in argv[1]:
        return argv[1]
    return None


def _git_commits(command: str, cwd: str) -> list[tuple[str, list[str], list[list[str]], bool]]:
    """Return (directory, arguments, arguments of each earlier git add, unreadable) per git commit.

    Unreadable is true when an earlier git add ran in another folder, or when a segment sets a
    git index, repository or work-tree override.
    A command that the parser cannot read gives no commits, because the shell does not run it.
    """
    commits: list[tuple[str, list[str], list[list[str]], bool]] = []
    adds: list[tuple[str, list[str]]] = []
    folder = cwd
    other = False
    try:
        segments = parse(command)
    except ParseError:
        return []
    for seg in segments:
        argv = command_word(seg)
        other |= any(_GIT_OVERRIDE.match(word) for word in [*seg.argv, *(f"{name}=" for name in seg.assigns)])
        target = _cd_target(argv)
        if target is not None:
            folder = os.path.join(folder, target)
            continue
        call = _git_call(argv, folder)
        if call is not None and call[0] == "add":
            adds.append((call[2], call[1]))
        elif call is not None and call[0] == "commit":
            name, args, directory = call
            same = all(os.path.realpath(where) == os.path.realpath(directory) for where, _ in adds)
            commits.append((directory, args, [a for _, a in adds], other or not same))
    return commits


def _secret_gate(command: str, cwd: str) -> dict | None:
    """Return the denial for a git commit that adds a key or personal text, or the ask for a large one."""
    for directory, args, adds, other in _git_commits(command, cwd):
        if other:
            return _decision("deny", _secrets.UNREADABLE_TEXT)
        message = _commit_message(args, directory)
        lines = _secrets.added_lines(directory, args, adds)
        lines += [("commit message", number, text) for number, text in enumerate(message.splitlines(), 1)]
        if sum(len(text.encode("utf-8")) + 1 for _, _, text in lines) > _secrets.SCAN_LIMIT_BYTES:
            return _decision("ask", _secrets.LARGE_TEXT)
        hits = _secrets.scan(lines, personal=_secrets.is_public(directory))
        if hits:
            shown = [f"{name}:{number}: {kind}" for name, number, kind in hits]
            return _decision("deny", "\n".join([_secrets.SECRET_TEXT_HEAD, *shown, _secrets.SECRET_TEXT_TAIL]))
    return None


def _commit_gate(command: str, cwd: str) -> str | None:
    """Return the linter errors for a git commit in the command, or None."""
    for directory, args, adds, _ in _git_commits(command, cwd):
        paths = [a for add in adds for a in add if not a.startswith("-")]
        errors = _lint_commit(directory, _commit_message(args, directory), paths)
        if errors:
            return errors
    return None


def _lint_commit(directory: str, message: str, paths: list[str]) -> str | None:
    tool = os.path.join(HOME, ".claude", "tools", "text-lint.mjs")
    if not os.path.exists(tool):
        return None
    with tempfile.TemporaryDirectory() as tmp:
        message_file = os.path.join(tmp, "message")
        with open(message_file, "w") as fh:
            fh.write(message)
        cmd = ["node", tool, "--staged", "--message", message_file]
        if paths:
            cmd += ["--paths", *paths]
        cp = subprocess.run(cmd, cwd=directory, capture_output=True, text=True, timeout=30)
    return cp.stdout.strip() if cp.returncode == 1 else None


def _decision(kind: str, reason: str) -> dict:
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": kind,
            "permissionDecisionReason": "bash_guard: " + reason,
        }
    }


def _focus_denial(targets: list[str], words: list[str], root: str, session_id: str | None) -> dict | None:
    inside = [(target, word) for target, word in zip(targets, words) if target.startswith(root + os.sep)]
    if not session_id or not inside:
        return None
    focus_path = os.path.relpath(focus_file(root, session_id), root)
    try:
        focus = load_focus(root, session_id)
    except ValueError as exc:
        return _decision("deny", unreadable_focus(focus_path, str(exc)))
    if focus is None:
        return None
    for target, word in inside:
        if not focus_allows(root, focus, target, word):
            return _decision("deny", focus_denial(root, focus, target, focus_path, word))
    return None


def _deferred_decision(command: str, cwd: str, verdict: Verdict, session_id: str | None) -> tuple[str, str]:
    stage_session = bool(os.environ.get(STAGE_SESSION_VAR))
    try:
        entry = _deferred.find(cwd, command)
        if entry and entry["status"] == "released":
            return "ask", (
                f"released deferred operation #{entry['id']} ({entry['rule']}). {verdict.reason} "
                "Approve to run it now."
            )
        if stage_session and (not entry or entry["status"] != "deferred"):
            entry = _deferred.add(cwd, command, verdict.rule, session_id)
    except Exception:
        if stage_session:
            return "deny", "deferred store unavailable; the command was not run"
    if not stage_session:
        return "ask", f"destructive command ({verdict.rule}). {verdict.reason} Approve to run it now."
    return "deny", (
        f"the command is recorded as deferred operation #{entry['id']} ({entry['rule']}); "
        "do not retry it and do not work around it; continue with work that does not need it. "
        + verdict.reason
    )


def _mark_released(command: str, cwd: str, status: str) -> None:
    entry = _deferred.find(cwd, command)
    if entry and entry["status"] in _deferred.WAITING:
        _deferred.set_status(_deferred.store_key(entry["cwd"]), entry["id"], status)


def _protected_command_denial(command: str, cwd: str) -> dict | None:
    """Return the denial for a command that names or writes the kill switch or an approval mark folder, else None."""
    named = raw_protected(command)
    reason = None
    if _PARSER_READY:
        try:
            targets, _, _, names = _resolved_targets(command, cwd)
        except Exception:
            # The string rule holds when the parser fails; main reports the failure when the string rule is silent.
            targets, names = [], []
        try:
            reasons = [*map(protected_denial, targets), *map(name_denial, names)]
        except Exception as exc:
            return _decision("deny", check_failed_text(exc))
        reason = next((text for text in reasons if text), None)
    if reason is None and named is not None:
        reason = named_text(named)
    return None if reason is None else _decision("deny", reason)


def _json_object(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _spec_sentences(spec_arg: str, cwd: str) -> tuple[str, str]:
    """Return the prompt sentences about the user-visible change and about a plan for an earlier version."""
    sys.path.insert(0, TOOLS_DIR)
    try:
        from spec_steps import PLAN_EXISTS, has_earlier_plan, locate, user_visible_change
        cycle = locate(spec_arg, Path(cwd))
        change = _SPEC_CHANGE_TEXTS[user_visible_change(cycle.spec)]
        return change, f"{PLAN_EXISTS} " if has_earlier_plan(cycle.folder, cycle.spec) else ""
    except Exception:
        # The prompt itself tells the owner to decline.
        return _SPEC_CHANGE_TEXTS[None], ""


def _is_literal(raw: str) -> bool:
    return plain_word(_LITERAL_LEAD.sub("", raw))


def _plain_call(command: str, tool: str) -> Segment | None:
    """Return the segment when a command is one `python3 <path>/<tool>` call of literal words and nothing else."""
    segment = parse(command)[0]
    raw_argv = segment.raw_argv
    if " ".join(raw_argv) != command.strip() or raw_argv[0] != "python3":
        return None
    if not all(map(_is_literal, raw_argv)):
        return None
    return segment if os.path.basename(expand(raw_argv[1], {}) or "") == tool else None


def _spec_approval(command: str, cwd: str, visits: list[_Visit]) -> tuple[str, str] | None:
    """Return the decision and its text for a command that holds a spec approval, else None."""
    if not any("approve" in _tool_words(visit, "stage.py") for visit in visits):
        if "stage.py" in command and _SPEC_APPROVE.search(command):
            return "ask", _SPEC_APPROVE_TEXT_ONLY
        return None
    call = _plain_call(command, "stage.py")
    if call is None or len(call.argv) != 7 or call.raw_argv[2:4] != ["spec", "approve"]:
        return "deny", _SPEC_APPROVE_DENIAL
    kind, option, _ = call.argv[4:]
    if option != "--spec":
        return "deny", _SPEC_APPROVE_DENIAL
    return "ask", _spec_approve_reason(kind, expand(call.raw_argv[6], {}) or "", cwd)


def _spec_approve_reason(kind: str, spec_arg: str, cwd: str) -> str:
    """Return the prompt text for a spec approval; unreadable files show ? in the counts."""
    if kind not in _SPEC_APPROVE_TEXTS:
        return _SPEC_APPROVE_GENERIC
    spec = os.path.realpath(os.path.join(cwd, spec_arg))
    base = os.path.basename(spec)
    name = base[: -len("-design.md")] if base.endswith("-design.md") else base
    shown: object = "?"
    change = plan = ""
    if kind == "contract":
        items = _json_object(os.path.join(os.path.dirname(spec), f"{name}-contract.json")).get("items")
        if isinstance(items, list):
            shown = sum(1 for item in items if isinstance(item, dict) and "question" not in item)
    elif kind == "coverage":
        repo = main_repo_root(cwd)
        jev = _json_object(os.path.join(repo, ".superpowers", "stages", name, "spec.json")).get("jev") if repo else None
        errors = jev.get("errors") if isinstance(jev, dict) else None
        if isinstance(errors, int) and not isinstance(errors, bool):
            shown = errors
    elif kind == "spec":
        change, plan = _spec_sentences(spec_arg, cwd)
    return _SPEC_APPROVE_TEXTS[kind].format(name=name, count=shown, change=change, plan=plan)


def _short_path_counts(folder: str, change_type: list[str]) -> str | None:
    """Return the counts text of the guarded change in folder, or None when the tool output is not exit 3 in full."""
    try:
        run = subprocess.run(
            [sys.executable, os.path.expanduser(_SHORT_PATH_TOOL), "--repo", folder, *change_type],
            capture_output=True, text=True, timeout=_SHORT_PATH_TIMEOUT,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if run.returncode != 3:
        return None
    rows = [line.split(" ") for line in run.stdout.splitlines()]
    *guards, other = rows if rows else [[]]
    if not guards or len(other) != 3 or other[0] != "other" or not all(part.isdecimal() for part in other[1:]):
        return None
    parts = []
    for row in guards:
        if len(row) != 3 or row[0] != "guard" or not row[2].isdecimal() or not _GUARD_PATH.fullmatch(row[1]):
            return None
        parts.append(f"{row[1]}: {int(row[2])} changed lines")
    parts.append(f"other files: {int(other[1])} files, {int(other[2])} changed lines")
    return "; ".join(parts) + "."


def _short_path_options(call: Segment) -> dict[str, str] | None:
    """Return the words of a short path approval by option name, or None when a word is not of the accepted form."""
    options: dict[str, str] = {}
    raws = iter(call.raw_argv[2:])
    for raw in raws:
        name, equals, value = raw.partition("=")
        if raw not in ("approve", "--"):
            if name not in ("--repo", "--type"):
                return None
            value = value if equals else next(raws, "")
            if not value:
                return None
        if name in options:
            return None
        options[name] = expand(value, {}) or ""
    return options if "approve" in options else None


def _short_path_approval(command: str, cwd: str, visits: list[_Visit]) -> tuple[str, str] | None:
    """Return the decision and its text for a command that holds a short path approval, else None."""
    if not any("approve" in _tool_words(visit, "short-path.py") for visit in visits):
        if "short-path.py" in command and _APPROVE_WORD.search(command):
            return "ask", _SHORT_PATH_TEXT_ONLY
        return None
    call = _plain_call(command, "short-path.py")
    options = _short_path_options(call) if call else None
    if options is None:
        return "deny", _SHORT_PATH_DENIAL
    return "ask", _short_path_reason(os.path.join(cwd, options.get("--repo", "")), options.get("--type"))


def _short_path_reason(folder: str, change_type: str | None) -> str:
    """Return the prompt text for a short path approval; an unreadable change shows ? in the counts."""
    name = os.path.basename(main_repo_root(folder) or os.path.realpath(folder))
    counts = _short_path_counts(folder, ["--type", change_type] if change_type else [])
    lead = _SHORT_PATH_LEAD.format(name=name)
    return lead + (counts + _SHORT_PATH_TAIL if counts else _SHORT_PATH_UNREAD)


def _pre_tool_use(command: str, cwd: str, git_root: str | None, root: str, session_id: str | None) -> dict | None:
    targets, words, unknown, _ = _resolved_targets(command, cwd)
    current = default = None
    if git_root:
        current = _git(cwd, "branch", "--show-current") or None
        default = _default_branch(cwd)
    verdict = classify(command, cwd, git_root, default, current)
    if verdict.cls == 2:
        return _decision("deny", verdict.reason)
    excluded = excluded_denial(command)
    if excluded:
        return _decision("deny", excluded)
    once: list[str] = []
    if verdict.cls == 3:
        kind, deferred_reason = _deferred_decision(command, cwd, verdict, session_id)
        if kind == "deny":
            return _decision("deny", deferred_reason)
        once.append(deferred_reason)
    secret_decision = _secret_gate(command, cwd)
    if secret_decision:
        return secret_decision
    lint_errors = _commit_gate(command, cwd)
    if lint_errors:
        return _decision("deny", "Fix the message before the commit.\n" + lint_errors)
    denial = _focus_denial(targets, words, root, session_id)
    if denial:
        return denial
    visits = _visits(command, cwd)
    once += _grant_reasons(command, visits)
    for approval in (_spec_approval(command, cwd, visits), _short_path_approval(command, cwd, visits)):
        if approval is None:
            continue
        kind, text = approval
        if kind == "deny":
            return _decision("deny", text)
        once.append(text)
    if not has_grant(session_id or "no-session"):
        once += _installer_reasons(visits)
    guards, label = _config_targets(command, targets, unknown, cwd, root)
    files: list[str] = []
    if guards or label is not None:
        session = session_id or "no-session"
        os.makedirs(STATE_DIR, exist_ok=True)
        cleanup()
        mark_root = marker_root(cwd)
        if os.path.exists(marker_path(session, mark_root)):
            label = None
        # Claims come last, so no later denial leaves a "prompt shown" mark behind.
        asks, repeat = guard_asks(session, mark_root, root, guards)
        if repeat is not None:
            return _decision("deny", REPEAT_TEXT.format(path=repeat))
        once += [FOLDER_TEXT.format(path=shown) for shown, folder in asks if folder]
        files = [shown for shown, folder in asks if not folder]
    reason = _ask_reason(once, files, label)
    return None if reason is None else _decision("ask", reason)


def _post_tool_use(command: str, cwd: str, root: str, session_id: str | None) -> None:
    targets, _, unknown, _ = _resolved_targets(command, cwd)
    guards, label = _config_targets(command, targets, unknown, cwd, root)
    session = session_id or "no-session"
    if not guards and label is None:
        return
    os.makedirs(STATE_DIR, exist_ok=True)
    cleanup()
    mark_root = marker_root(cwd)
    approve_guards(session, mark_root, root, ungranted_guards(session, root, guards))
    if label is not None and not has_grant(session):
        with open(marker_path(session, mark_root), "w") as fh:
            fh.write(root + "\n")


def _release_prompts(command: str, cwd: str, root: str, session_id: str | None) -> None:
    targets, _, unknown, _ = _resolved_targets(command, cwd)
    guards, _ = _config_targets(command, targets, unknown, cwd, root)
    for guard in guards:
        release_prompt(session_id or "no-session", marker_root(cwd), guard)


def _failure_ask(exc: Exception) -> dict:
    return _decision("ask", (
        f"internal error, the check did not run: {type(exc).__name__}: {str(exc)[:300]}. "
        "Approving runs this one command without the check. Every command asks until bash_guard is fixed; "
        "to stop the prompts, the owner runs: touch ~/.claude/harness.off"
    ))


def main() -> None:
    if os.path.exists(os.path.join(os.path.expanduser("~"), ".claude", "harness.off")):
        return
    try:
        payload = json.load(sys.stdin)
        command = (payload.get("tool_input") or {}).get("command")
        cwd = payload.get("cwd") or os.getcwd()
        event = payload.get("hook_event_name", "")
    except Exception:
        return
    if not command:
        return
    if _PROTECT_READY and event == "PreToolUse":
        denial = _protected_command_denial(command, cwd)
        if denial:
            print(json.dumps(denial))
            return
    try:
        if _IMPORT_ERRORS:
            raise _IMPORT_ERRORS[0]
        git_root = _git(cwd, "rev-parse", "--show-toplevel") or None
        root = os.path.realpath(git_root or cwd)
        session_id = payload.get("session_id")
        if event == "PreToolUse":
            output = _pre_tool_use(command, cwd, git_root, root, session_id)
            if output:
                print(json.dumps(output))
        elif event == "PostToolUse":
            _mark_released(command, cwd, "done")
            _post_tool_use(command, cwd, root, session_id)
        elif event == "PostToolUseFailure":
            _mark_released(command, cwd, "failed")
            _release_prompts(command, cwd, root, session_id)
    except Exception as exc:
        if event == "PreToolUse":
            print(json.dumps(_failure_ask(exc)))


if __name__ == "__main__":
    main()
