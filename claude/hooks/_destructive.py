"""Classify a Bash command as ordinary, a rule violation or an irreversible operation."""
from __future__ import annotations

import os
import re
import shlex
from dataclasses import dataclass, replace

from _paths import SAFE_BUILD_DIRS
from _shell import (
    TMP_MARKER,
    ParseError,
    Segment,
    _Draft,
    _lex,
    _Sep,
    command_word,
    expand,
    substitutions,
)

_REJECTED_REASONS = {
    "git-add-all": "Stage explicit paths of files you changed in this session.",
    "git-no-verify": "Fix what the hook reports; never skip it.",
    "git-discard": (
        "These commands discard the uncommitted work of every agent in this checkout. "
        "To undo your own change, use `git restore <your file>` or `git revert <commit>`."
    ),
}
_DEFERRED_REASONS = {
    "git-force-push": "A force push rewrites the history of a remote branch.",
    "git-push-delete": "The push deletes a remote branch.",
    "git-push-default": "The push writes to the default branch.",
    "gh-pr-merge": "The merge changes the target branch of the pull request.",
    "gh-repo-delete": "The command deletes a GitHub repository.",
    "gh-release-delete": "The command deletes a GitHub release.",
    "gh-api-delete": "The API call deletes a GitHub resource.",
    "rm-recursive": "The command deletes a folder outside the safe locations.",
    "find-delete": "find deletes files outside the safe locations.",
    "remote-rm": "The command deletes a folder on another host.",
    "sql-drop": "The statement drops a database object.",
    "sql-truncate": "The statement empties a table.",
    "sql-delete-all": "DELETE without WHERE removes every row of a table.",
    "db-flush": "The command removes every key of a data store.",
    "db-drop": "The command drops a database.",
    "db-downgrade": "The migration downgrade can drop data.",
    "db-reset": "The command drops and recreates a database.",
    "terraform-destroy": "The command destroys infrastructure.",
    "kubectl-delete": "The command deletes Kubernetes resources.",
    "helm-uninstall": "The command uninstalls a Helm release.",
    "docker-volume-delete": "The command deletes Docker volumes or data.",
    "aws-delete": "The command deletes AWS resources.",
    "gcloud-delete": "The command deletes Google Cloud resources.",
}

_SHELLS = {"bash", "sh", "zsh", "dash", "ksh"}
_DB_CLIENTS = {"psql", "mysql", "mariadb", "sqlite3", "clickhouse-client", "mongosh", "mongo", "redis-cli"}
_INTERPRETER = re.compile(r"(?:python[\d.]*|node|ruby|perl)$")
_TEMP_ROOTS = ("/tmp", "/private/tmp")
_MAX_DEPTH = 8
_MAX_FILE_BYTES = 1_000_000

_GIT_GLOBAL_WITH_ARG = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env", "--exec-path"}
_PUSH_WITH_ARG = {"-o", "--push-option", "--repo", "--receive-pack", "--exec"}
_COMMIT_SHORT_WITH_ARG = set("mFCct")
_SSH_SHORT_WITH_ARG = set("BbcDEeFIiJLlmOoPpQRSWw")
_DOCKER_GLOBAL_WITH_ARG = {"-H", "--host", "--context", "-c", "--config", "-l", "--log-level"}
_DOCKER_EXEC_WITH_ARG = {"-e", "--env", "--env-file", "-u", "--user", "-w", "--workdir", "--detach-keys"}
_COMPOSE_GLOBAL_WITH_ARG = {"-f", "--file", "-p", "--project-name", "--profile", "--env-file", "--project-directory"}
_COMPOSE_EXEC_WITH_ARG = {"-e", "--env", "-u", "--user", "-w", "--workdir", "--index"}
_KUBECTL_GLOBAL_WITH_ARG = {"-n", "--namespace", "--context", "--kubeconfig", "-s", "--server", "--cluster", "--user"}
_KUBECTL_EXEC_WITH_ARG = {"-c", "--container", "-n", "--namespace", "-f", "--filename", "--pod-running-timeout"}
_AWS_WITH_ARG = {"--profile", "--region", "--output", "--endpoint-url", "--query", "--color"}
_FIND_LEADING_OPTIONS = {"-H", "-L", "-P", "-E", "-X", "-d", "-s", "-x"}
_RUN_WITH_ARG = {
    "uv": {"-w", "--with", "--with-editable", "--with-requirements", "-p", "--python", "--package",
           "--project", "--directory", "--extra", "--group", "--only-group", "--no-group", "--env-file",
           "--index", "--default-index", "--index-url", "--extra-index-url", "--cache-dir",
           "--config-file", "--color"},
    "poetry": {"-C", "--directory", "-P", "--project"},
    "pipenv": set(),
}
_NPX_WITH_ARG = {"-p", "--package", "-c", "--call"}
_WATCH_WITH_ARG = {"-n", "--interval", "-q", "--equexit"}

_SQL = [
    (re.compile(r"\bDROP\s+(?:TABLE|DATABASE|SCHEMA)\b|\bALTER\s+TABLE\b.*\bDROP\s+COLUMN\b"
                r"|\bdropDatabase\b|\.drop\(\)", re.I | re.S), "sql-drop"),
    (re.compile(r"\bTRUNCATE\s+\w", re.I), "sql-truncate"),
    (re.compile(r"\bFLUSH(?:ALL|DB)\b", re.I), "db-flush"),
]
_DELETE_FROM = re.compile(r"\bDELETE\s+FROM\b", re.I)
_WHERE = re.compile(r"\bWHERE\b", re.I)

_KEYWORDS = [(re.compile(pattern, re.I | re.S), rule) for pattern, rule in [
    (r"\bgit\b.*\bpush\b.*(?:\s--force|\s--mirror|\s-[a-z]*f|\s\+\w)", "git-force-push"),
    (r"\bgit\b.*\bpush\b.*(?:\s--delete\b|\s-[a-z]*d\b|\s:\w)", "git-push-delete"),
    (r"\bgit\b.*\bpush\b.*\b(?:main|master)\b", "git-push-default"),
    (r"\bgh\s+pr\s+merge\b", "gh-pr-merge"),
    (r"\bgh\s+repo\s+delete\b", "gh-repo-delete"),
    (r"\bgh\s+release\s+delete\b", "gh-release-delete"),
    (r"\bgh\s+api\b.*(?:-X\s*|--method[\s=]+)DELETE\b", "gh-api-delete"),
    (r"\brm\b[^;&|\n]*\s(?:-[a-z]*r[a-z]*|--recursive)\b", "rm-recursive"),
    (r"\bfind\b.*\s(?:-delete\b|-exec(?:dir)?\s+rm\b)", "find-delete"),
    (r"\bdropdb\b", "db-drop"),
    (r"\balembic\b.*\bdowngrade\b", "db-downgrade"),
    (r"\bdb:(?:drop|reset)\b|\bprisma\s+migrate\s+reset\b|\bmanage\.py\s+flush\b", "db-reset"),
    (r"\b(?:terraform|tofu)\b.*(?:\bdestroy\b|\s-destroy\b)", "terraform-destroy"),
    (r"\bkubectl\b.*\bdelete\b", "kubectl-delete"),
    (r"\bhelm\s+(?:uninstall|delete)\b", "helm-uninstall"),
    (r"\bdocker\b.*\b(?:volume\s+(?:rm|prune)|system\s+prune)\b|\bdown\b.*\s(?:-v|--volumes)\b",
     "docker-volume-delete"),
    (r"\baws\b.*(?:\bdelete-|\bs3\s+rb\b|\bs3\s+rm\b)", "aws-delete"),
    (r"\bgcloud\b.*\bdelete\b", "gcloud-delete"),
]]

_HEREDOC_DELIMITER = re.compile(r"(?<!<)<<(?!<)-?\s*(\S+)")
_GLOB = re.compile(r"[*?\[]")
_ASSIGN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")


@dataclass
class Verdict:
    """The class of a command (1 passes, 2 is rejected, 3 is deferred), its rule and its reason."""

    cls: int
    rule: str
    reason: str


_PASS = Verdict(1, "", "")


@dataclass(frozen=True)
class _Context:
    cwd: str | None
    git_root: str | None
    protected: frozenset
    current_branch: str | None
    remote: bool = False
    depth: int = 0


def classify(
    command: str,
    cwd: str,
    git_root: str | None,
    default_branch: str | None,
    current_branch: str | None,
) -> Verdict:
    """Return the highest class found in any segment or scanned body of the command."""
    protected = frozenset({"main", "master"} | ({default_branch} if default_branch else set()))
    ctx = _Context(cwd, git_root, protected, current_branch)
    found: list[Verdict] = []
    try:
        _scan_shell(command, ctx, {}, found)
    except ParseError:
        found = _keywords(command)
    best = _PASS
    for verdict in found:
        if verdict.cls > best.cls:
            best = verdict
    return best


def _hit(rule: str) -> Verdict:
    if rule in _REJECTED_REASONS:
        return Verdict(2, rule, _REJECTED_REASONS[rule])
    return Verdict(3, rule, _DEFERRED_REASONS[rule])


def _keywords(text: str) -> list[Verdict]:
    found = [_hit(rule) for pattern, rule in _KEYWORDS if pattern.search(text)]
    _sql(text, found)
    return found


def _sql(text: str, found: list[Verdict]) -> None:
    for statement in text.split(";"):
        for pattern, rule in _SQL:
            if pattern.search(statement):
                found.append(_hit(rule))
        if _DELETE_FROM.search(statement) and not _WHERE.search(statement):
            found.append(_hit("sql-delete-all"))


def _scan_nested(text: str, ctx: _Context, env: dict[str, str], found: list[Verdict]) -> None:
    if ctx.depth >= _MAX_DEPTH:
        found.extend(_keywords(text))
        return
    try:
        _scan_shell(text, replace(ctx, depth=ctx.depth + 1), dict(env), found)
    except ParseError:
        found.extend(_keywords(text))


def _scan_shell(text: str, ctx: _Context, env: dict[str, str], found: list[Verdict]) -> None:
    previous: Segment | None = None
    piped = False
    subshell_cwds: list[str | None] = []
    for item in _lex(text):
        if isinstance(item, _Sep):
            piped = item.text in ("|", "|&")
            if item.text == "(":
                subshell_cwds.append(ctx.cwd)
            elif item.text == ")" and subshell_cwds:
                ctx = replace(ctx, cwd=subshell_cwds.pop())
        elif isinstance(item, _Draft):
            seg = item.segment
            _scan_segment(seg, previous if piped else None, ctx, env, found)
            if seg.argv[:1] in (["cd"], ["pushd"]):
                ctx = replace(ctx, cwd=_cd_target(seg, ctx.cwd, env))
            elif seg.argv[:1] == ["popd"]:
                ctx = replace(ctx, cwd=None)
            previous, piped = seg, False


def _cd_target(seg: Segment, cwd: str | None, env: dict[str, str]) -> str | None:
    args = [(word, raw) for word, raw in zip(seg.argv[1:], seg.raw_argv[1:])
            if word not in ("-L", "-P", "-e", "-@", "--")]
    words = [word for word, _ in args]
    if seg.argv[0] == "pushd":
        if "-n" in words:
            return cwd
        if not words or re.fullmatch(r"[+-]\d+", words[0]):
            return None
    raw_args = [raw for _, raw in args]
    if not raw_args or raw_args[0] == "~":
        return os.environ.get("HOME")
    target = expand(raw_args[0], env)
    if target is None or target == "-":
        return None
    if os.path.isabs(target):
        return os.path.normpath(target)
    return None if cwd is None else os.path.normpath(os.path.join(cwd, target))


def _scan_segment(
    seg: Segment, feeder: Segment | None, ctx: _Context, env: dict[str, str], found: list[Verdict]
) -> None:
    if not seg.argv:
        for name, raw in seg.assigns.items():
            _assign(env, name, raw)
    if seg.argv[:1] == ["export"]:
        for raw in seg.raw_argv[1:]:
            if _ASSIGN.match(raw):
                name, _, value = raw.partition("=")
                _assign(env, name, value)
    for inner in substitutions(seg.raw):
        _scan_nested(inner, ctx, env, found)

    argv = _strip_prefixes(seg.argv)
    stripped = len(seg.argv) - len(argv)
    raw_args = seg.raw_argv[stripped + 1:] if seg.argv[stripped:] == argv else argv[1:]
    from_xargs = "xargs" in seg.argv[:stripped]
    if argv:
        _scan_argv(argv, raw_args, from_xargs, ctx, env, found)
        for body in _stdin_texts(seg, feeder, ctx, env):
            _scan_stdin(argv, body, ctx, env, found)
    if seg.heredoc and _heredoc_expands(seg.raw):
        quoted = '"' + seg.heredoc.replace('"', '\\"') + '"'
        try:
            inners = substitutions(quoted)
        except ParseError:
            inners = []
            found.extend(_keywords(seg.heredoc))
        for inner in inners:
            _scan_nested(inner, ctx, env, found)


def _assign(env: dict[str, str], name: str, raw: str) -> None:
    value = expand(raw, env)
    if value is None:
        env.pop(name, None)
    else:
        env[name] = value


def _heredoc_expands(raw: str) -> bool:
    return any(not re.search(r"['\"\\]", m.group(1)) for m in _HEREDOC_DELIMITER.finditer(raw))


def _strip_prefixes(argv: list[str]) -> list[str]:
    argv = list(argv)
    while argv:
        argv = command_word(Segment(argv=argv))
        head, rest = (argv[0], argv[1:]) if argv else ("", [])
        if head in ("nohup", "exec", "command", "time"):
            if head == "command" and any(w in ("-v", "-V") for w in rest[:2]):
                return []
            rest = _skip_options(rest, {"-a"} if head == "exec" else set())
        elif head == "nice":
            rest = _skip_options(rest, {"-n", "--adjustment"})
        elif head == "timeout":
            rest = _skip_options(rest, {"-s", "--signal", "-k", "--kill-after"})[1:]
        elif head in _RUN_WITH_ARG:
            rest = _skip_options(rest, _RUN_WITH_ARG[head])
            if rest[:1] != ["run"]:
                return argv
            rest = _skip_options(rest[1:], _RUN_WITH_ARG[head])
        elif head in ("npx", "bunx"):
            options = rest[:_first_positional(rest, _NPX_WITH_ARG)]
            script = _npx_call(options)
            if script is not None:
                return ["sh", "-c", script]
            rest = rest[len(options):]
        elif head == "watch":
            options = rest[:_first_positional(rest, _WATCH_WITH_ARG)]
            rest = rest[len(options):]
            if not _watch_execs(options):
                # Without -x, watch joins its arguments and runs them through sh -c.
                return ["sh", "-c", " ".join(rest)] if rest else []
        else:
            return argv
        argv = rest
    return argv


def _npx_call(options: list[str]) -> str | None:
    for i, word in enumerate(options):
        if word in ("-c", "--call") and i + 1 < len(options):
            return options[i + 1]
        if word.startswith("--call="):
            return word.partition("=")[2]
    return None


def _watch_execs(options: list[str]) -> bool:
    return any(w == "--exec" or (w[:1] == "-" and w[1:2] != "-" and "x" in w[1:]) for w in options)


def _skip_options(args: list[str], with_arg: set[str]) -> list[str]:
    return args[_first_positional(args, with_arg):]


def _first_positional(args: list[str], with_arg: set[str]) -> int:
    i = 0
    while i < len(args):
        word = args[i]
        if word == "--":
            return i + 1
        if not word.startswith("-") or word == "-":
            return i
        i += 2 if word in with_arg else 1
    return i


def _positionals(args: list[str], with_arg: set[str]) -> list[str]:
    words: list[str] = []
    i = 0
    while i < len(args):
        word = args[i]
        if word == "--":
            return words + args[i + 1:]
        if word.startswith("-") and word != "-":
            i += 2 if word in with_arg else 1
        else:
            words.append(word)
            i += 1
    return words


def _short_flags(args: list[str]) -> str:
    return "".join(w[1:] for w in args if w.startswith("-") and not w.startswith("--") and w != "-")


def _long_flags(args: list[str]) -> set[str]:
    return {w.split("=", 1)[0] for w in args if w.startswith("--") and w != "--"}


def _has_long(long: set[str], *names: str) -> bool:
    # git accepts any unique prefix of a long option, so `--forc` means `--force`.
    return any(name.startswith(flag) for flag in long for name in names)


def _scan_argv(
    argv: list[str],
    raw_args: list[str],
    from_xargs: bool,
    ctx: _Context,
    env: dict[str, str],
    found: list[Verdict],
) -> None:
    name = os.path.basename(argv[0])
    args = argv[1:]
    remote = _remote(argv)
    if remote is not None:
        _scan_nested(remote[0], replace(ctx, remote=True), env, found)
    elif name == "git":
        _git(args, ctx, found)
    elif name == "gh":
        _gh(args, found)
    elif name == "rm":
        _rm(args, raw_args, from_xargs, ctx, env, found)
    elif name == "find":
        _find(args, raw_args, ctx, env, found)
    elif name in _DB_CLIENTS:
        _sql(" ".join(args), found)
        for i, word in enumerate(args):
            if word in ("-f", "--file") and i + 1 < len(args):
                _sql(_read(args[i + 1], ctx), found)
            elif word.startswith("--file="):
                _sql(_read(word.partition("=")[2], ctx), found)
    elif name in _SHELLS:
        command, _ = _shell_args(args)
        if command is not None:
            _scan_nested(command, ctx, env, found)
    found.extend(_hit(rule) for rule in _tool_rules(name, argv))


def _git(args: list[str], ctx: _Context, found: list[Verdict]) -> None:
    i = _first_positional(args, _GIT_GLOBAL_WITH_ARG)
    if i >= len(args):
        return
    sub, rest = args[i], args[i + 1:]
    short, long = _short_flags(rest), _long_flags(rest)
    if sub == "push":
        _git_push(rest, ctx, found)
    elif sub == "add":
        if "." in rest or _has_long(long, "--all") or "A" in short:
            found.append(_hit("git-add-all"))
    elif sub == "commit":
        if _has_long(long, "--no-verify") or _commit_skips_hooks(rest):
            found.append(_hit("git-no-verify"))
    elif sub == "reset":
        if _has_long(long, "--hard"):
            found.append(_hit("git-discard"))
    elif sub == "clean":
        if _has_long(long, "--force") or "f" in short:
            found.append(_hit("git-discard"))
    elif sub in ("checkout", "restore"):
        if "." in rest:
            found.append(_hit("git-discard"))
    elif sub == "stash":
        if not rest or rest[0] not in ("list", "show"):
            found.append(_hit("git-discard"))


def _commit_skips_hooks(args: list[str]) -> bool:
    i = 0
    while i < len(args):
        word = args[i]
        i += 1
        if word == "--":
            return False
        if not word.startswith("-") or word.startswith("--") or word == "-":
            continue
        for k, flag in enumerate(word[1:], start=1):
            if flag == "n":
                return True
            if flag in _COMMIT_SHORT_WITH_ARG:
                i += k == len(word) - 1
                break
    return False


def _git_push(args: list[str], ctx: _Context, found: list[Verdict]) -> None:
    short, long = _short_flags(args), _long_flags(args)
    positional = _positionals(args, _PUSH_WITH_ARG)
    refspecs = positional[1:]
    if ("f" in short or _has_long(long, "--force", "--force-with-lease", "--force-if-includes", "--mirror")
            or any(r.startswith("+") for r in refspecs)):
        found.append(_hit("git-force-push"))
    if "d" in short or _has_long(long, "--delete") or any(r.startswith(":") for r in refspecs):
        found.append(_hit("git-push-delete"))
    targets = [_push_target(r, ctx.current_branch) for r in refspecs] or [ctx.current_branch]
    if _has_long(long, "--all") or any(t in ctx.protected for t in targets if t):
        found.append(_hit("git-push-default"))
    if _has_long(long, "--no-verify"):
        found.append(_hit("git-no-verify"))


def _push_target(refspec: str, current_branch: str | None) -> str | None:
    target = refspec.lstrip("+").rpartition(":")[2]
    if target == "HEAD":
        return current_branch
    return target[len("refs/heads/"):] if target.startswith("refs/heads/") else target


def _gh(args: list[str], found: list[Verdict]) -> None:
    pair = tuple(_positionals(args, {"-R", "--repo"})[:2])
    rule = {
        ("pr", "merge"): "gh-pr-merge",
        ("repo", "delete"): "gh-repo-delete",
        ("release", "delete"): "gh-release-delete",
    }.get(pair)
    if rule:
        found.append(_hit(rule))
    if pair[:1] == ("api",):
        for i, word in enumerate(args):
            method = args[i + 1] if word in ("-X", "--method") and i + 1 < len(args) else ""
            if word.upper() in ("-XDELETE", "--METHOD=DELETE") or method.upper() == "DELETE":
                found.append(_hit("gh-api-delete"))
                return


def _rm(
    args: list[str],
    raw_args: list[str],
    from_xargs: bool,
    ctx: _Context,
    env: dict[str, str],
    found: list[Verdict],
) -> None:
    recursive = False
    targets: list[str] = []
    options_done = False
    for word, raw in zip(args, raw_args):
        if options_done or not word.startswith("-") or word == "-":
            targets.append(raw)
        elif word == "--":
            options_done = True
        elif word.startswith("--"):
            recursive |= word == "--recursive"
        else:
            recursive |= "r" in word or "R" in word
    if not recursive:
        return
    if ctx.remote:
        found.append(_hit("remote-rm"))
    elif from_xargs or not all(_safe_location(t, ctx, env) for t in targets):
        found.append(_hit("rm-recursive"))


def _find(
    args: list[str], raw_args: list[str], ctx: _Context, env: dict[str, str], found: list[Verdict]
) -> None:
    i = 0
    while i < len(args) and args[i] in _FIND_LEADING_OPTIONS:
        i += 1
    start = i
    while i < len(args) and not args[i].startswith("-") and args[i] not in ("(", "!", ")"):
        i += 1
    paths = raw_args[start:i] or ["."]
    expression = args[i:]
    deletes = "-delete" in expression or any(
        word in ("-exec", "-execdir", "-ok", "-okdir") and os.path.basename(expression[k + 1]) == "rm"
        for k, word in enumerate(expression[:-1])
    )
    if deletes and (ctx.remote or not all(_safe_location(p, ctx, env) for p in paths)):
        found.append(_hit("find-delete"))


def _safe_location(raw: str, ctx: _Context, env: dict[str, str]) -> bool:
    path = expand(raw, env)
    if path is None:
        return False
    if path == TMP_MARKER or path.startswith(TMP_MARKER + "/"):
        normalized = os.path.normpath(path)
        return normalized == TMP_MARKER or normalized.startswith(TMP_MARKER + "/")
    head, tail = os.path.split(path)
    if _GLOB.search(head):
        return False
    children = bool(_GLOB.search(tail))
    if children:
        if not head:
            return False
        path = head
    if ctx.cwd is None and not os.path.isabs(path):
        return False
    location = os.path.normpath(os.path.join(ctx.cwd or "/", path))
    home = os.environ.get("HOME")
    home = os.path.normpath(home) if home else None
    if not children and location in ("/", home, ctx.git_root):
        return False
    for root in _temp_roots():
        if location.startswith(root + os.sep) or (children and location == root):
            return True
    if ctx.git_root and location.startswith(ctx.git_root + os.sep):
        parts = os.path.relpath(location, ctx.git_root).split(os.sep)
        return any(part in SAFE_BUILD_DIRS for part in parts)
    return False


def _temp_roots() -> list[str]:
    roots = list(_TEMP_ROOTS)
    tmpdir = os.environ.get("TMPDIR")
    if tmpdir:
        roots += [os.path.normpath(tmpdir), os.path.realpath(tmpdir)]
    return roots


def _tool_rules(name: str, argv: list[str]) -> list[str]:
    args = argv[1:]
    words = [os.path.basename(w) for w in argv]
    rules: list[str] = []
    if name == "dropdb":
        rules.append("db-drop")
    if name == "alembic" and _positionals(args, {"-c", "--config", "-n", "--name", "-x"})[:1] == ["downgrade"]:
        rules.append("db-downgrade")
    if name in ("rails", "rake"):
        if "db:drop" in args:
            rules.append("db-drop")
        if "db:reset" in args:
            rules.append("db-reset")
    if _has_run(words, ["prisma", "migrate", "reset"]) or _has_run(words, ["manage.py", "flush"]):
        rules.append("db-reset")
    if name in ("terraform", "tofu"):
        first = _positionals(args, set())[:1]
        if first == ["destroy"] or (first == ["apply"] and {"-destroy", "--destroy"} & set(args)):
            rules.append("terraform-destroy")
    if name == "kubectl" and _positionals(args, _KUBECTL_GLOBAL_WITH_ARG)[:1] == ["delete"]:
        rules.append("kubectl-delete")
    if name == "helm" and _positionals(args, {"-n", "--namespace", "--kube-context"})[:1] in (["uninstall"], ["delete"]):
        rules.append("helm-uninstall")
    if name in ("docker", "docker-compose"):
        positional = _positionals(args, _DOCKER_GLOBAL_WITH_ARG)
        compose = name == "docker-compose" or positional[:1] == ["compose"]
        if positional[:2] in (["volume", "rm"], ["volume", "prune"], ["system", "prune"]) or (
            compose and "down" in positional and ("-v" in args or "--volumes" in args)
        ):
            rules.append("docker-volume-delete")
    if name == "aws":
        positional = _positionals(args, _AWS_WITH_ARG)
        if (any(w.startswith("delete-") for w in positional) or positional[:2] == ["s3", "rb"]
                or (positional[:2] == ["s3", "rm"] and "--recursive" in args)):
            rules.append("aws-delete")
    if name == "gcloud" and "delete" in args:
        rules.append("gcloud-delete")
    return rules


def _has_run(words: list[str], run: list[str]) -> bool:
    return any(words[i:i + len(run)] == run for i in range(len(words)))


def _remote(argv: list[str]) -> tuple[str, list[str]] | None:
    """Return the remote command text and argv of ssh, docker exec or kubectl exec."""
    name = os.path.basename(argv[0])
    args = argv[1:]
    if name == "ssh":
        i = _ssh_host(args)
        if i >= len(args):
            return None
        text = " ".join(args[i + 1:])
        try:
            return text, shlex.split(text)
        except ValueError:
            return text, text.split()
    words: list[str] | None = None
    if name in ("docker", "docker-compose"):
        rest = args[_first_positional(args, _DOCKER_GLOBAL_WITH_ARG):] if name == "docker" else ["compose", *args]
        if rest[:1] == ["exec"]:
            words = _after_target(rest[1:], _DOCKER_EXEC_WITH_ARG)
        elif rest[:1] == ["compose"]:
            sub = rest[1:]
            sub = sub[_first_positional(sub, _COMPOSE_GLOBAL_WITH_ARG):]
            if sub[:1] == ["exec"]:
                words = _after_target(sub[1:], _COMPOSE_EXEC_WITH_ARG)
    elif name == "kubectl":
        rest = args[_first_positional(args, _KUBECTL_GLOBAL_WITH_ARG):]
        if rest[:1] == ["exec"]:
            sub = rest[1:]
            words = sub[sub.index("--") + 1:] if "--" in sub else _after_target(sub, _KUBECTL_EXEC_WITH_ARG)
    if words is None:
        return None
    return shlex.join(words), words


def _ssh_host(args: list[str]) -> int:
    i = 0
    while i < len(args) and args[i].startswith("-") and args[i] != "-":
        word = args[i]
        i += 1
        if word == "--":
            break
        for k, flag in enumerate(word[1:], start=1):
            if flag in _SSH_SHORT_WITH_ARG:
                i += k == len(word) - 1
                break
    return i


def _after_target(args: list[str], with_arg: set[str]) -> list[str]:
    return args[_first_positional(args, with_arg) + 1:]


def _shell_args(args: list[str]) -> tuple[str | None, bool]:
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


def _stdin_texts(seg: Segment, feeder: Segment | None, ctx: _Context, env: dict[str, str]) -> list[str]:
    texts = [] if seg.heredoc is None else [seg.heredoc]
    for op, target in seg.redirects:
        if op == "<":
            path = expand(target, env)
            if path is not None:
                texts.append(_read(path, ctx))
    if feeder is not None and feeder.heredoc is not None:
        texts.append(feeder.heredoc)
    return texts


def _read(path: str, ctx: _Context) -> str:
    if ctx.remote or (ctx.cwd is None and not os.path.isabs(path)):
        return ""
    try:
        with open(os.path.join(ctx.cwd or "/", path), errors="replace") as fh:
            return fh.read(_MAX_FILE_BYTES)
    except OSError:
        return ""


def _scan_stdin(argv: list[str], text: str, ctx: _Context, env: dict[str, str], found: list[Verdict]) -> None:
    name = os.path.basename(argv[0])
    remote = _remote(argv)
    if remote is not None:
        remote_ctx = replace(ctx, remote=True)
        if remote[1]:
            _scan_stdin(remote[1], text, remote_ctx, env, found)
        else:
            _scan_nested(text, remote_ctx, env, found)
    elif name in _SHELLS:
        if _shell_args(argv[1:])[1]:
            _scan_nested(text, ctx, env, found)
    elif name in _DB_CLIENTS:
        _sql(text, found)
    elif _INTERPRETER.match(name):
        found.extend(_keywords(text))
