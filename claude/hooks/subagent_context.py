#!/usr/bin/env python3
"""SubagentStart hook: inject the role rules and the active focus contract."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
from _paths import focus_file, load_focus, project_root  # noqa: E402
from _reports import SCHEMA_AGENTS  # noqa: E402

REPORT_STYLE = """REPORT STYLE: compressed.
Leave out articles, filler, pleasantries, hedging and the narration of your own steps.
Abbreviate words in prose (DB, auth, config); keep code symbols, paths, commands and
error strings in full. Fragments are fine. Write causes as X -> Y.
Final report, nothing else:
1. Changed: file:line and one clause each.
2. Verified: command + the one decisive output line.
3. Parked: one line each: what @ file:line -> why it matters; or "Parked: none".
Code, tests, commit messages: write normal."""

FOCUS_RULES = """SCOPE: you are hands, not the planner. Your task is the dispatch prompt above, nothing else.
Touch only the files in your task. Anything else you notice: one line under Parked.
Do not fix it, do not refactor it, do not 'improve while here'.
Do not investigate it further either: no more reads, runs or experiments for it. This applies to analysis, review, debugging and tests.
If the task cannot be done inside its files, stop and report why."""

APPROACH_RULES = """APPROACH: if your dispatch prompt fixes the approach, follow it; a better approach you see goes under Parked as one line.
If it does not, consider at least two approaches and choose the smallest one that meets the functional and the security requirements. Add no layer for a risk your change does not open. Name the runner-up and why it lost on one `Approach:` line of your report."""

WORK_RULES = """LANGUAGE: English in reports, files, commit messages and pull request text. A verbatim quote keeps its own language. A text that a product shows its users is in the interface language that the spec states.
COMMANDS: run shell commands through rtk where rtk supports the command (rtk git, rtk gh, rtk ls, rtk grep, rtk read). The Bash hook rewrites most commands for you; do not bypass it.
TESTS: when the task has a test, write it first, run it and see it fail, then write the code. Add a test only when it protects observable behaviour, a credible regression makes it fail, no existing test catches that, and no production code changes for it.
NO DELEGATION: do not dispatch sub-agents. Do not push, and do not open or merge a pull request, unless your dispatch prompt tells you to.
HARNESS TOOLS: a call of a tool in ~/.claude/tools is one bare command, with no cd, ;, &&, |, >, loop or $(...); the working folder of the session is the repository."""

WRITING_RULES = """CODE COMMENTS: names, types and small functions explain the code. Public API gets the standard doc comment of its language, short: C# /// with summary, param, returns; Python PEP 257 docstring, one line when enough, no types that the hints already give; TypeScript /** */ on exports; Go doc comment on exported names; Rust /// on pub items. A doc comment states the contract and is never longer than the body. Private helpers with a clear name get none. Inside a body, comment only a reason the code cannot show (workaround for a named bug, non-obvious constraint), one or two lines. No spec section numbers, task numbers, review rounds or design history in code; one pointer such as "See ADR-012." is permitted.
PROSE (specs, plans, ADRs, comments, commit messages, docs): state the wanted behaviour: each sentence says what is true or what the reader does. After a removal, the text describes what stays and where it is now; the commit message and the pull request say what was removed. A limit belongs in the text when the reader can meet it in this work (a maximum, a forbidden input, a failure mode, a command that destroys data); name it together with the right action. Read each instruction that holds a negative ("not", "no", "never", "instead of", "rather than") and write it as the action that it wants; when no action is left, delete the instruction. Exclusions go into one "Out of scope" list, only items that the user or the discussion raised, each with its reason; if nobody raised one, write no such list. Requirements come only from the request, the discussion or the existing code; a requirement you think is missing goes into your report as a question, never into the document.
REVIEW SEVERITY: when you review a diff, a comment that breaks the CODE COMMENTS rule, an exported symbol with no non-test consumer, a check for input that no real caller can pass, and a test that repeats an existing test are Important findings, never Minor. text-lint.mjs enforces the lintable patterns of CODE COMMENTS and PROSE at commit time; review only the rest, and run `node ~/.claude/tools/text-lint.mjs --range <base>..<head> --warnings` on the diff and judge each warning."""

SCHEMA_REPORT_RULES = {
    "implementer": """REPORT: your hand-back is the JSON report of your agent file. The `Approach:` line goes into `notes`. Every item that SCOPE sends under Parked goes into `parked`; with none, `parked` is an empty list.""",
    "reviewer": """REPORT: your hand-back is the JSON report of your agent file. The `Approach:` line goes into `notes`. Every item that SCOPE sends under Parked goes into `findings` with `in_task` false; with none, add no such finding.""",
    "proposal-reviewer": """REPORT: your hand-back is the JSON report of your agent file. The `Approach:` line goes into `notes`. Every item that SCOPE sends under Parked goes into `notes`; with none, `notes` names none.""",
}
OWN_FORMAT_AGENTS = ("spec-logic-reviewer", "spec-ux-reviewer")
OWN_FORMAT_REPORT = """REPORT: your hand-back follows the output format of your agent file. Every item that SCOPE sends under Parked goes at its end, one line each under "Parked:"."""


def rules_for(agent_type):
    """Return the standing rule blocks for an agent type."""
    if agent_type in OWN_FORMAT_AGENTS:
        return [OWN_FORMAT_REPORT, FOCUS_RULES, APPROACH_RULES, WORK_RULES, WRITING_RULES]
    if agent_type in SCHEMA_AGENTS:
        schema = SCHEMA_AGENTS[agent_type][0]
        return [SCHEMA_REPORT_RULES[schema], FOCUS_RULES, APPROACH_RULES, WORK_RULES, WRITING_RULES]
    return [REPORT_STYLE, FOCUS_RULES, APPROACH_RULES, WORK_RULES, WRITING_RULES]


def main():
    if os.path.exists(os.path.expanduser("~/.claude/harness.off")):
        return
    try:
        payload = json.load(sys.stdin)
    except Exception:
        payload = {}
    cwd = payload.get("cwd") or os.getcwd()
    parts = rules_for(payload.get("agent_type"))
    session_id = payload.get("session_id")
    root = project_root(cwd)
    try:
        focus = load_focus(root, session_id) if session_id else None
    except ValueError:
        focus = None
    if focus is not None:
        parts.append(
            "FOCUS CONTRACT IN EFFECT (information, not a task): this session has "
            f"{os.path.relpath(focus_file(root, session_id), root)} and a hook blocks edits "
            f"outside its file list ({', '.join(focus.get('files') or []) or 'empty'}). "
            "Your task is only what your dispatch prompt says. If the dispatch prompt "
            "names no files to edit, edit nothing and never commit."
        )
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "SubagentStart",
            "additionalContext": "\n\n".join(parts),
        }
    }))


if __name__ == "__main__":
    main()
