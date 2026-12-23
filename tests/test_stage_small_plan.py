"""Tests of the small plan rule and the final review prompt."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.helpers import GIT_ENV, TOOLS, git_repo
from tests.stage_helpers import PLAN_REL, SPEC_REL, load_stage_module

sys.path.insert(0, str(TOOLS))
from _stage_questions import KEEP_CLOSED, OPEN_FOR_FIX, PROTECTED_QUESTION, STOP_WORK  # noqa: E402

SKIP = ("The whole-branch review did not run: the plan has 3 tasks (at most 4), no task is marked as risky, "
        "and the branch changes no protected file (hooks, settings, the stage tools).")
OWNER_LIST = (
    'whose Status is not "accepted by the owner", "decided by the stage" or "decided by the owner"',
    'Ask each entry with the Status "question for the owner" with its own options',
    'end the question with "The branch now does this: <current behaviour>."',
    '"Decided without you"', '"Decided by you"', "the final state of each entry whose decision led to a change", "the line about a reversal",
)
SECURITY = (
    '"security question"', "record-debt", "threat_model.py", '"Fixed without a question"', '"Recorded, not fixed"',
    "report.py answer", "report.py fixed", '"- Asked by: main session"', "Your merge also accepts this limit.",
    '"- Asked by: final review"', '"open after cap"', "chore(profile): add an accepted limit",
    "the number F<n> of the entry as the id of the question",
    "--stage-answer for an answer that the message marks with stage and with --owner-answer for one that it marks with "
    "owner",
    'an "- Owner answer:" line or a "- Stage answer:" line already',
    '--option record for "Record it in the local list" and "Leave it recorded"',
)
REFUSED = (
    'an "- Earlier ids:" line or a "- Refused proposals:" line',
    'An entry with a "- Refused proposals:" line is the second case there, also when it has both lines.',
    '--option fix for "Close the class" and --option leave for "Defer to TODO.md" and "Accept the gap"',
    'Leave each class-stop entry with a "- Refused proposals:" line out of "Decided without you".',
)
PROTECTED = (
    '"protected file: <path>"', '"protected file: ask with the id file:<path>"',
    PROTECTED_QUESTION.format(path="<path>"), f'"{OPEN_FOR_FIX.format(path="<path>")}"', f'"{KEEP_CLOSED}"',
    f'"{STOP_WORK}"', f"report.py keep-closed --plan {PLAN_REL} --path <path>",
    '"A protected file" in end of cycle step 2 of execution.md',
)
DECIDED = (
    'Ask nothing about an entry that has an "- Owner answer:" line or a "- Stage answer:" line already.',
    '"<n>. The agent asked: <question>. The stage chose: <choice>, because <why>. If this is wrong: <cost>."',
    '"<n>. The question was: <question>. The stage chose: <choice>, because <why>. The other options were: <labels>. '
    'If this is wrong: <cost>."',
    'An entry with the line "- Matter: F<n>" ends with the result of that finding, and that finding has no item of its own.',
)
MODEL = "threat_model.py --out"
ACCEPTED = "stop accepted by the owner, the cause is still open: check it before the merge"
KEPT = (
    'An entry with the Status "accepted by the owner" whose "- Reason:" line starts with "the owner kept " stands only '
    'under "Decided by you", with the text "Not done, because you kept <path> closed: <what is missing>." '
    f'Each other entry with this Status has the result "{ACCEPTED}".'
)


def plan_text(tasks: int, risky: int | None = None, fenced: bool = False) -> str:
    lines = ["# Plan", "", f"**Spec:** `{SPEC_REL}`", ""]
    for number in range(1, tasks + 1):
        lines += [f"### Task {number}: T{number}", "", "**Model:** sonnet", ""]
        if number == risky:
            lines += ["**Review:** risky", ""]
        if number == 1 and fenced:
            lines += ["```", "### Task 5: fake", "```", ""]
    return "\n".join(lines) + "\n"


def git(path: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=path, env={**os.environ, **GIT_ENV}, check=True, capture_output=True)


def write(path: Path, rel: str) -> None:
    target = path / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("x\n")


def prompt(repo: Path) -> tuple[int | None, str]:
    stage = load_stage_module()
    cycle = stage.find_cycle("final-review", None, PLAN_REL, repo)
    return stage.small_plan_tasks(cycle), stage.build_prompt(cycle, "final-review", False)


class SmallPlanTest(unittest.TestCase):
    def make_repo(self, tasks=2, risky=None, fenced=False, changes=(), moves=(), branch="main", origin_head=False):
        path = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, path, ignore_errors=True)
        git_repo(path)
        for rel, text in ((SPEC_REL, "# Spec\n"), (PLAN_REL, plan_text(tasks, risky, fenced))):
            target = path / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text)
        for source, _ in moves:
            write(path, source)
        git(path, "add", "-f", "docs", *[source for source, _ in moves])
        git(path, "commit", "-q", "-m", "docs")
        if branch != "main":
            git(path, "branch", "-m", "main", branch)
        git(path, "update-ref", "refs/remotes/origin/trunk", "HEAD")
        if origin_head:
            git(path, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk")
        git(path, "checkout", "-q", "-b", "feature")
        for rel in changes:
            write(path, rel)
        for source, target in moves:
            (path / target).parent.mkdir(parents=True, exist_ok=True)
            git(path, "mv", source, target)
        git(path, "add", "-A")
        git(path, "commit", "-q", "--allow-empty", "-m", "work")
        return path

    def test_small_plan_table(self):
        rows = [
            ("fenced heading", dict(tasks=4, fenced=True, changes=["src/a.py"]), 4),
            ("origin HEAD", dict(tasks=2, changes=["src/a.py"], branch="work", origin_head=True), 2),
            ("five tasks", dict(tasks=5, changes=["src/a.py"]), None),
            ("risky task", dict(tasks=2, risky=2, changes=["src/a.py"]), None),
            ("hook", dict(tasks=2, changes=["claude/hooks/x.py"]), None),
            ("install script", dict(tasks=2, changes=["install.sh"]), None),
            ("short path", dict(tasks=2, changes=["claude/tools/short-path.py"]), None),
            ("plan check", dict(tasks=2, changes=["claude/tools/plan-check.mjs"]), None),
            ("moved hook", dict(tasks=2, moves=[("claude/hooks/x.py", "claude/other/x.py")]), None),
            ("merge-base fails", dict(tasks=2, changes=["src/a.py"], branch="trunk"), None),
            ("branch with no change", dict(tasks=2), None),
            ("non-ASCII hook name", dict(tasks=2, changes=["claude/hooks/хук.py"]), None),
        ]
        for name, options, expected in rows:
            with self.subTest(name):
                tasks, text = prompt(self.make_repo(**options))
                self.assertEqual(tasks, expected)
                for needle in OWNER_LIST:
                    self.assertIn(needle, text)
                if expected is None:
                    self.assertIn("Run end of cycle steps 1 to 3 of execution.md", text)
                    self.assertNotIn("Skip end of cycle steps 1 and 2", text)
                    self.assertNotIn("The whole-branch review did not run", text)
                    self.assertIn(ACCEPTED, text)
                else:
                    self.assertIn(f"the plan has {expected} tasks (at most 4)", text)

    def both_prompts(self) -> list[tuple[str, str]]:
        return [(name, prompt(self.make_repo(tasks=tasks, changes=["src/a.py"]))[1])
                for name, tasks in (("small", 2), ("large", 5))]

if __name__ == "__main__":
    unittest.main()
