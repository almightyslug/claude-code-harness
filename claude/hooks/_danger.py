"""Tell whether a Bash command is dangerous: the decision of cc-safety-net and the checks that its rules cannot hold."""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import NamedTuple

from _git import default_branch, git_call, git_output
from _paths import guard_hits, is_harness_guard, project_root

_PROGRAM = os.path.join(os.path.dirname(os.path.realpath(__file__)), "cc-safety-net")
_TIMEOUT_SECONDS = 10
_RULE_PREFIX = "custom.harness/"
_ERROR_LINE = re.compile(r"^\w*Error\b.*", re.M)
_REASON_PREFIX = re.compile(r"^\[harness/[^\]]*\] ")

_REJECTED = {"git-add-all", "git-commit-no-verify", "git-push-no-verify"}
_DISCARDS = {
    "git.reset-hard", "git.clean-force", "git.checkout-double-dash", "git.stash-drop", "git.stash-clear",
    "git-stash", "git-restore-all",
}
_DISCARD_TEXT = (
    "These commands discard the uncommitted work of every agent in this checkout. "
    "To undo your own change, use `git restore <your file>` or `git revert <commit>`."
)

_SQL_CLIENTS = {"psql", "mysql", "mariadb", "sqlite3", "clickhouse-client", "mongosh", "mongo"}
_SQL_DROP = re.compile(
    r"\bDROP\s+(?:TABLE|DATABASE|SCHEMA)\b|\bALTER\s+TABLE\b.*\bDROP\s+COLUMN\b|\bdropDatabase\b|\.drop\(\)",
    re.I | re.S,
)
_SQL_TRUNCATE = re.compile(r"\bTRUNCATE\s+\w", re.I)
_SQL_DELETE = re.compile(r"\bDELETE\s+FROM\b", re.I)
_SQL_WHERE = re.compile(r"\bWHERE\b", re.I)
_RECURSIVE_RM = re.compile(r"\brm\b[^;&|\n]*\s(?:-[a-z]*r[a-z]*|--recursive)\b", re.I)


class Verdict(NamedTuple):
    """The rule that a dangerous command meets, its reason, and whether the agent never runs such a command."""

    rule: str
    reason: str
    rejected: bool = False


def program_verdict(command: str, cwd: str) -> Verdict | None:
    """Return the verdict of cc-safety-net, or None when it permits the command; raise when it gives no decision."""
    env = {name: value for name, value in os.environ.items() if "SAFETY_NET" not in name}
    env["CC_SAFETY_NET_HOME"] = os.path.join(_PROGRAM, "config")
    # Without this value a file .cc-safety-net/policy.json of the project can switch the rules off.
    env["CC_SAFETY_NET_PROJECT_TIGHTEN_ONLY"] = "1"
    run = subprocess.run(
        ["node", os.path.join(_PROGRAM, "check.mjs")], input=json.dumps({"command": command, "cwd": cwd}),
        capture_output=True, text=True, env=env, timeout=_TIMEOUT_SECONDS,
    )
    if run.returncode:
        error = _ERROR_LINE.search(run.stderr)
        raise RuntimeError(f"cc-safety-net gave no decision: {error.group() if error else run.returncode}")
    decision = json.loads(run.stdout)
    if decision["kind"] == "allow":
        return None
    rule = decision["ruleId"].removeprefix(_RULE_PREFIX)
    if rule in _DISCARDS:
        return Verdict(rule, _DISCARD_TEXT, rejected=True)
    return Verdict(rule, _REASON_PREFIX.sub("", decision["reason"]), rejected=rule in _REJECTED)


def own_verdict(words: list[str], heredoc: str, folder: str, guards: bool) -> Verdict | None:
    """Return the verdict on one simple command that runs in folder, or None.

    words are the command and its arguments with no sudo, env or similar prefix.
    With guards set, the removal of a guard file of the harness counts too.
    """
    name = os.path.basename(words[0])
    text = " ".join([*words, heredoc])
    if name == "dropdb":
        return Verdict("db-drop", "The command drops a database.")
    if name == "ssh":
        if _RECURSIVE_RM.search(text):
            return Verdict("remote-rm", "The command deletes a folder on another host.")
        words = text.split()
    if any(os.path.basename(word) in _SQL_CLIENTS for word in words):
        verdict = _sql(text)
        if verdict is not None:
            return verdict
    call = git_call(words, folder)
    if call is not None and call[0] == "push" and _pushes_default(call[1], call[2]):
        return Verdict("git-push-default", "The push writes to the default branch.")
    removed = _removed_guard(name, words, folder) if guards else None
    if removed is not None:
        return Verdict("guard-delete", f"The command removes a guard file of the harness ({removed}).")
    return None


def _sql(text: str) -> Verdict | None:
    for statement in text.split(";"):
        if _SQL_DROP.search(statement):
            return Verdict("sql-drop", "The statement drops a database object.")
        if _SQL_TRUNCATE.search(statement):
            return Verdict("sql-truncate", "The statement empties a table.")
        if _SQL_DELETE.search(statement) and not _SQL_WHERE.search(statement):
            return Verdict("sql-delete-all", "DELETE without WHERE removes every row of a table.")
    return None


def _pushes_default(args: list[str], folder: str) -> bool:
    refspecs = [word for word in args if not word.startswith("-")][1:] or ["HEAD"]
    targets = {refspec.rpartition(":")[2] for refspec in refspecs}
    if "HEAD" in targets:
        targets.add(git_output(folder, "branch", "--show-current"))
    return bool(targets & {"main", "master", default_branch(folder)})


def _removed_guard(name: str, words: list[str], folder: str) -> str | None:
    """Return the first guard file that rm, mv or git rm takes away from a harness checkout or a project, or None."""
    operands = words[1:]
    call = git_call(words, folder)
    if call is not None and call[0] == "rm":
        _, operands, folder = call
    elif name not in ("rm", "mv"):
        return None
    for operand in operands:
        path = os.path.normpath(os.path.join(folder, operand))
        # The hook asks for rm and mv of the installed guards and of the settings as for each other write.
        installed = guard_hits(os.path.realpath(path), project_root(folder)) if call else []
        found = [*installed, *_checkout_guards(path)]
        if found:
            return found[0]
    return None


def _checkout_guards(path: str) -> list[str]:
    root = next((str(top) for top in (Path(path), *Path(path).parents) if (top / "claude" / "hooks").is_dir()), None)
    if root is None:
        return []
    files = git_output(root, "ls-files", "-z", "--", path).split("\0")
    return [file for file in files if file and is_harness_guard(file)]
