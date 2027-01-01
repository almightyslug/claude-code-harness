"""bash_guard.py: the owner prompt of the spec approvals, and prompts that name each call of a command."""
from __future__ import annotations

import json
import unittest

from tests.helpers import HookCase, bash_guard_output
from tests.stage_helpers import SPEC_REL, build_spec_cycle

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
SPEC_TEXT_ONLY = (
    "this command holds the text of a spec approval, and the prompt cannot tell what the command approves. It can "
    "approve the finished spec of a cycle, and then the plan, the code and the final review follow each other "
    "without your approval. Decline, unless the command only handles this text."
)
SHORT_PATH = "python3 ~/.claude/tools/short-path.py"
SHORT_PATH_TEXT_ONLY = (
    "this command holds the text of a short path approval, and the prompt cannot tell which change the command "
    "lets the agent commit. Decline, unless the command only handles this text."
)
SPEC_FORM = f"{STAGE} {APPROVE} <kind> --spec <spec>"
SHORT_PATH_FORM = f"{SHORT_PATH} approve [--repo <folder>] [--type <type>]"
FLAG = "--grant-" + "config"


def grant(stage: str) -> str:
    return (
        f"this starts the {stage} stage with the right to edit agent configuration (~/.claude, .claude/, CLAUDE.md) "
        "until the stage ends, because the plan edits such files. Declining starts nothing."
    )


def approve(kind: str, spec: str = SPEC_REL) -> str:
    return f"{STAGE} {APPROVE} {kind} --spec {spec}"


def spec_prompt(change: str, plan: str = "", page: bool = False) -> str:
    start = (
        "this approves the decision page and the finished spec of 2026-10-19-x, with the contract that the agents "
        "check it against."
        if page else
        "this approves the finished spec of 2026-10-19-x, with the contract that the agents check it against. "
        "This cycle has no decision page."
    )
    return (
        f"{start} {change} After this, the plan, the code and the final "
        "review follow each other without your approval. They wait for you only when a question comes back, when a "
        "protected file is needed, or when a dangerous security finding needs your decision. If the plan edits "
        "~/.claude, you are asked for that permission at the start of the code and of the final review. "
        f"{plan}Declining records nothing."
    )


class BashGuardSpecApproveTest(HookCase):
    def setUp(self):
        super().setUp()
        build_spec_cycle(self.repo, 4)

    def call(self, command: str) -> dict:
        return bash_guard_output(command, self.repo, self.home)

    def assert_asks(self, command: str, text: str) -> None:
        out = self.call(command)["hookSpecificOutput"]
        self.assertEqual(out["permissionDecision"], "ask")
        self.assertEqual(out["permissionDecisionReason"], f"bash_guard: {text}")

    def assert_denied(self, command: str, form: str) -> None:
        out = self.call(command)["hookSpecificOutput"]
        self.assertEqual(out["permissionDecision"], "deny", out)
        self.assertIn(form, out["permissionDecisionReason"])

    def test_prompt_texts(self):
        path = self.repo / RECORD
        record = json.loads(path.read_text())
        record["jev"]["errors"] = 2
        path.write_text(json.dumps(record))
        coverage = (
            "this records that the plan stage of 2026-10-19-x may start although Jev returned "
            "2 errors." + TAIL
        )
        self.assert_asks(approve("coverage"), coverage)

    def test_a_spec_approval_in_another_form_is_denied(self):
        spec = approve("spec")
        for command in (
            f"{approve('coverage')} && {spec}",
            f'{STAGE} {APPROVE} spec --spec "$SPEC"',
            f'bash -c "{spec}"',
            approve(f'"$({spec} >/dev/null; echo coverage)"'),
        ):
            with self.subTest(command=command):
                self.assert_denied(command, SPEC_FORM)

    def test_text_of_a_spec_approval_asks_with_its_largest_effect(self):
        words = approve("spec").split()
        self.assert_asks(f'python3 -c "import subprocess; subprocess.run({words})"', SPEC_TEXT_ONLY)

    def test_prompt_of_the_finished_spec(self):
        rows = [
            ("yes", "User-visible change: yes\n", CHANGES_SOMETHING),
            ("no", "User-visible change: no\n", CHANGES_NOTHING),
            ("no line", "# Spec\n", UNREADABLE),
        ]
        for label, text, sentence in rows:
            with self.subTest(label):
                (self.repo / SPEC_REL).write_text(text)
                self.assert_asks(approve("spec"), spec_prompt(sentence))
        plan_spec = self.repo / FOLDER / "spec-of-plan.md"
        plan_spec.write_text("# Spec\n")
        self.assert_asks(approve("spec"), spec_prompt(UNREADABLE))
        plan_spec.write_text("# Earlier\n")
        self.assert_asks(approve("spec"), spec_prompt(UNREADABLE, PLAN_EXISTS + " "))
        (self.repo / FOLDER / "decision-page.md").write_text("# Page\n")
        self.assert_asks(approve("spec"), spec_prompt(UNREADABLE, PLAN_EXISTS + " ", page=True))

    def test_other_spec_commands_pass(self):
        self.assertEqual(self.call(f"{STAGE} spec next --spec {self.repo / SPEC_REL}"), {})

    def test_a_short_path_approval_in_another_form_is_denied(self):
        for command in (
            f"{SHORT_PATH} approve --repo a && {SHORT_PATH} approve --repo b",
            f"{SHORT_PATH} approve --repo $B",
        ):
            with self.subTest(command=command):
                self.assert_denied(command, SHORT_PATH_FORM)

    def test_text_of_a_short_path_approval_names_no_repository(self):
        self.assert_asks("python3 -c \"['short-path.py', 'approve']\"", SHORT_PATH_TEXT_ONLY)

    def test_the_grant_prompt_names_each_stage_that_gets_the_flag(self):
        self.assert_asks(
            f"{STAGE} start plan --spec s.md {FLAG}; {STAGE} start execution --plan p.md {FLAG}",
            f"{grant('plan')}\n{grant('execution')}",
        )

    def test_the_installer_prompt_names_each_effect(self):
        installer = self.home / "H" / "install.sh"
        (installer.parent / "claude" / "hooks").mkdir(parents=True)
        installer.write_text("#!/bin/sh\n")
        link = (
            "this command links ~/.claude, guards included, into /tmp/cfg; "
            "approve only if /tmp/cfg is a config folder of yours."
        )
        replace = "this command replaces the guards in ~/.claude with the files of the repository"
        linked = f"{installer} --link-only --link /tmp/cfg"
        self.assert_asks(f"{linked} && {installer}", f"{link}\n{replace}")
        self.assert_asks(f"{installer}; {installer}", replace)


if __name__ == "__main__":
    unittest.main()
