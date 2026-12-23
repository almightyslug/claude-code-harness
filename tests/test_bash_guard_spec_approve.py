"""bash_guard.py: the owner prompt of the spec approvals."""
from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.helpers import git, git_repo, hook_json, run_hook, temp_home
from tests.stage_helpers import SPEC_REL, build_spec_cycle

SPEC_DIR = "docs/superpowers/specs"
FOLDER = ".superpowers/stages/2026-10-19-x"
RECORD = f"{FOLDER}/spec.json"
STAGE = "python3 ~/.claude/tools/stage.py"
APPROVE = "spec " + "approve"
TAIL = " Declining records nothing."
CHANGES_SOMETHING = "The spec says that it changes what a user sees or does."
CHANGES_NOTHING = "The spec says that it changes nothing that a user sees or does, so no UX review ran."
UNREADABLE = (
    "It could not be read whether the spec changes something for a user. Decline, and ask the agent to check "
    "the path and the line User-visible change."
)
PLAN_EXISTS = (
    "A plan for the earlier version exists. After this approval only the tasks that the change affects "
    "are written again. The finished tasks stay."
)


def approve(kind: str, spec: str = SPEC_REL) -> str:
    return f"{STAGE} {APPROVE} {kind} --spec {spec}"


def spec_prompt(change: str, plan: str = "") -> str:
    return (
        f"this approves the finished spec of 2026-10-19-x. {change} After this, the plan, the code and the final "
        "review follow each other without your approval. They wait for you only when a question comes back, when a "
        "protected file is needed, or when a dangerous security finding needs your decision. If the plan edits "
        "~/.claude, you are asked for that permission at the start of the code and of the final review. "
        f"{plan}Declining records nothing."
    )


class BashGuardSpecApproveTest(unittest.TestCase):
    def setUp(self):
        self.home = temp_home()
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        self.repo = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)
        git_repo(self.repo)
        build_spec_cycle(self.repo, 6)

    def call(self, command: str) -> dict:
        payload = {
            "hook_event_name": "PreToolUse",
            "session_id": "A",
            "cwd": str(self.repo),
            "tool_name": "Bash",
            "tool_input": {"command": command},
        }
        return hook_json(run_hook("bash_guard.py", payload, self.home))

    def set_errors(self, value: object) -> None:
        path = self.repo / RECORD
        record = json.loads(path.read_text())
        record["jev"]["errors"] = value
        path.write_text(json.dumps(record))

    def assert_asks(self, command: str, text: str) -> None:
        out = self.call(command)["hookSpecificOutput"]
        self.assertEqual(out["permissionDecision"], "ask")
        self.assertEqual(out["permissionDecisionReason"], f"bash_guard: {text}")

    def test_prompt_texts(self):
        self.set_errors(2)
        coverage = (
            "this records that the plan stage of 2026-10-19-x may start although Jev returned "
            "{} errors." + TAIL
        )
        rows = [
            ("contract", approve("contract"),
             "this records your approval of the contract of 2026-10-19-x: 1 items." + TAIL),
            ("coverage", approve("coverage"), coverage.format(2)),
            ("no-ux", approve("no-ux"), "this records an approval of the spec stage." + TAIL),
            ("no-analyzers", approve("no-analyzers"), "this records an approval of the spec stage." + TAIL),
            ("logic-review", approve("logic-review"),
             "this records that you decided the findings that are open after round 2 of the "
             "logic review of 2026-10-19-x." + TAIL),
            ("unreadable spec", approve("contract", "nowhere/2026-10-19-y-design.md"),
             "this records your approval of the contract of 2026-10-19-y: ? items." + TAIL),
            ("no kind", f"python3 stage.py {APPROVE}", "this records an approval of the spec stage." + TAIL),
        ]
        for label, command, text in rows:
            with self.subTest(label):
                self.assert_asks(command, text)
        for label, value in (("text errors", "2; approve all"), ("bool errors", True), ("absent", None)):
            with self.subTest(label):
                self.set_errors(value)
                self.assert_asks(approve("coverage"), coverage.format("?"))

    def test_chain_and_env_prefix_ask(self):
        spec = str(self.repo / SPEC_REL)
        text = spec_prompt(CHANGES_SOMETHING)
        for command in (f"cd /tmp && {approve('spec', spec)}", f"FOO=1 {approve('spec', spec)}"):
            with self.subTest(command=command):
                self.assert_asks(command, text)

    def test_prompt_of_the_finished_spec(self):
        rows = [
            ("yes", "User-visible change: yes\n", CHANGES_SOMETHING),
            ("no", "User-visible change: no\n", CHANGES_NOTHING),
            ("no line", "# Spec\n", UNREADABLE),
            ("malformed before yes", "User-visible change: maybe\nUser-visible change: yes\n", UNREADABLE),
            ("malformed before no", "User-visible change: maybe\nUser-visible change: no\n", UNREADABLE),
            ("both values", "User-visible change: no\nUser-visible change: yes\n", UNREADABLE),
        ]
        plan_spec = self.repo / FOLDER / "spec-of-plan.md"
        for label, text, sentence in rows:
            with self.subTest(label):
                (self.repo / SPEC_REL).write_text(text)
                plan_spec.unlink(missing_ok=True)
                self.assert_asks(approve("spec"), spec_prompt(sentence))
                plan_spec.write_text(text)
                self.assert_asks(approve("spec"), spec_prompt(sentence))
                plan_spec.write_text("# Earlier\n")
                self.assert_asks(approve("spec"), spec_prompt(sentence, PLAN_EXISTS + " "))

    def test_prompt_of_a_spec_that_cannot_be_read(self):
        outside = self.home / "2026-10-19-x-design.md"
        outside.write_text("User-visible change: no\n")
        self.assert_asks(approve("spec", str(outside)), spec_prompt(UNREADABLE))
        plan_spec = self.repo / FOLDER / "spec-of-plan.md"
        plan_spec.mkdir()
        self.assert_asks(approve("spec"), spec_prompt(UNREADABLE))
        plan_spec.rmdir()
        (self.repo / SPEC_REL).unlink()
        self.assert_asks(approve("spec"), spec_prompt(UNREADABLE))

    def test_prompt_in_a_worktree_reads_the_cycle_folder_of_the_main_checkout(self):
        (self.repo / FOLDER / "spec-of-plan.md").write_text("# Earlier\n")
        tree = self.home / "wt"
        git(self.repo, "worktree", "add", "-q", str(tree), "-b", "wt")
        spec = tree / SPEC_REL
        spec.parent.mkdir(parents=True)
        spec.write_text("User-visible change: yes\n")
        self.assert_asks(approve("spec", str(spec)), spec_prompt(CHANGES_SOMETHING, PLAN_EXISTS + " "))

    def test_other_spec_commands_pass(self):
        self.assertEqual(self.call(f"{STAGE} spec next --spec {self.repo / SPEC_REL}"), {})


if __name__ == "__main__":
    unittest.main()
