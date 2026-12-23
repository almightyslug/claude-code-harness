"""bash_guard.py: the owner prompt of the spec approvals, and prompts that name each call of a command."""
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
GRANT_TEXT_ONLY = (
    f"this command holds {FLAG}, the flag that gives a stage session the right to edit "
    "agent configuration (~/.claude, .claude/, CLAUDE.md). Declining runs nothing."
)


def grant(stage: str) -> str:
    return (
        f"this starts the {stage} stage with the right to edit agent configuration (~/.claude, .claude/, CLAUDE.md) "
        "until the stage ends, because the plan edits such files. Declining starts nothing."
    )


def approve(kind: str, spec: str = SPEC_REL) -> str:
    return f"{STAGE} {APPROVE} {kind} --spec {spec}"


def substitutions(word: str, inner: str) -> list[str]:
    """Return the word printed by a substitution that first runs inner, in three forms, and the word with inner glued."""
    script = f"{inner} >/dev/null; echo {word}"
    return [f'"$({script})"', f"$({script})", f"`{script}`", f'{word}"$({inner})"']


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
        build_spec_cycle(self.repo, 5)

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

    def assert_denied(self, command: str, form: str) -> None:
        out = self.call(command)["hookSpecificOutput"]
        self.assertEqual(out["permissionDecision"], "deny", out)
        self.assertIn(form, out["permissionDecisionReason"])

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
            ("quoted spec", approve("contract", f"'{SPEC_REL}'"),
             "this records your approval of the contract of 2026-10-19-x: 1 items." + TAIL),
        ]
        for label, command, text in rows:
            with self.subTest(label):
                self.assert_asks(command, text)
        for label, value in (("text errors", "2; approve all"), ("bool errors", True), ("absent", None)):
            with self.subTest(label):
                self.set_errors(value)
                self.assert_asks(approve("coverage"), coverage.format("?"))

    def test_a_spec_approval_in_another_form_is_denied(self):
        spec = approve("spec")
        for command in (
            f"{approve('logic-review')} && {spec}",
            f"{approve('coverage')}; {spec}",
            f"{approve('contract')} | {spec}",
            f"{approve('contract')}\n{spec}",
            f"cd /tmp && {spec}",
            f"FOO=1 {spec}",
            f"! {spec}",
            f"({spec})",
            f"{spec} &",
            f"{spec} 2>&1",
            f"{spec} > out.txt",
            f"{spec} # a comment",
            f"{spec} --spec other-design.md",
            f"{STAGE} {APPROVE} spec --spec={SPEC_REL}",
            f"{STAGE} {APPROVE} --spec {SPEC_REL} spec",
            f"{STAGE} {APPROVE}",
            f'{STAGE} {APPROVE} spec --spec "$SPEC"',
            f"{STAGE} {APPROVE} spec --spec docs/*-design.md",
            f"{STAGE} {APPROVE} spec --spec $(cat path)",
            f"{STAGE} spec 'approve' spec --spec {SPEC_REL}",
            f"{STAGE} spec appr\\ove spec --spec {SPEC_REL}",
            f"A=approve; {STAGE} spec $A spec --spec {SPEC_REL}",
            f"T=~/.claude/tools/stage.py; python3 $T {APPROVE} spec --spec {SPEC_REL}",
            f'"$TOOLS/stage.py" {APPROVE} spec --spec {SPEC_REL}',
            f"bash ~/.claude/tools/stage.py {APPROVE} spec --spec {SPEC_REL}",
            f'bash -c "{spec}"',
            f"echo $({spec})",
        ):
            with self.subTest(command=command):
                self.assert_denied(command, SPEC_FORM)

    def assert_each_word_is_literal(self, accepted: str, tool: str, form: str) -> None:
        self.assertEqual(self.call(accepted)["hookSpecificOutput"]["permissionDecision"], "ask")
        words = accepted.split()
        for index, word in enumerate(words):
            rows = [(raw, SPEC_FORM) for raw in substitutions(word, approve("spec"))]
            if word != "approve":
                rows += [(f"{lead}{word}", form) for lead in ("$X", "${X}", "*", "{a,b}", "=")]
                if word != tool:
                    rows += [(raw, form) for raw in substitutions(word, "true")]
            for raw, expected in rows:
                command = " ".join([*words[:index], raw, *words[index + 1:]])
                with self.subTest(command=command):
                    self.assert_denied(command, expected)

    def test_a_spec_approval_with_an_expanded_word_is_denied(self):
        self.assert_each_word_is_literal(approve("spec"), STAGE.split()[1], SPEC_FORM)
        for kind in substitutions("coverage", approve("spec")):
            with self.subTest(kind=kind):
                self.assert_denied(approve(kind), SPEC_FORM)

    def test_a_short_path_approval_with_an_expanded_word_is_denied(self):
        accepted = f"{SHORT_PATH} approve --repo proj --type fix"
        self.assert_each_word_is_literal(accepted, SHORT_PATH.split()[1], SHORT_PATH_FORM)

    def test_a_harmless_substitution_that_hides_the_call_asks_with_the_largest_effect(self):
        for tool, tail, text in (
            (STAGE.split()[1], f"{APPROVE} spec --spec {SPEC_REL}", SPEC_TEXT_ONLY),
            (SHORT_PATH.split()[1], "approve", SHORT_PATH_TEXT_ONLY),
        ):
            glued = tail.replace("approve", "approve$(true)")
            for command in (*(f"python3 {raw} {tail}" for raw in substitutions(tool, "true")), f"python3 {tool} {glued}"):
                with self.subTest(command=command):
                    self.assert_asks(command, text)

    def test_a_spec_path_below_home_is_read(self):
        (self.home / "2026-10-19-y-contract.json").write_text(json.dumps({"items": [{}, {"question": "q"}]}))
        self.assert_asks(
            approve("contract", "~/2026-10-19-y-design.md"),
            "this records your approval of the contract of 2026-10-19-y: 2 items." + TAIL,
        )

    def test_text_of_a_spec_approval_asks_with_its_largest_effect(self):
        words = approve("spec").split()
        for command in (
            f"grep -rn 'stage.py {APPROVE}' docs",
            f'python3 -c "import subprocess; subprocess.run({words})"',
            f"python3 - <<'EOF'\nimport subprocess\nsubprocess.run({json.dumps(words)})\nEOF",
            f"echo 'stage.py {APPROVE} spec",
        ):
            with self.subTest(command=command):
                self.assert_asks(command, SPEC_TEXT_ONLY)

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

    def test_a_short_path_approval_in_another_form_is_denied(self):
        for command in (
            f"{SHORT_PATH} approve --repo a && {SHORT_PATH} approve --repo b",
            f"cd /tmp && {SHORT_PATH} approve",
            f"{SHORT_PATH} approve 2>&1",
            f"{SHORT_PATH} approve --repo a --repo b",
            f"{SHORT_PATH} approve --repo=a --repo b",
            f"{SHORT_PATH} approve --type fix --type docs",
            f"{SHORT_PATH} approve --rep b",
            f"{SHORT_PATH} approve --repo=~/b",
            f"{SHORT_PATH} approve --repo $B",
            f"{SHORT_PATH} approve --repo",
            f"{SHORT_PATH} 'approve' other",
            "python3 other.py --repo short-path.py approve",
            "> out.txt python3 short-path.py approve",
            f'bash -c "{SHORT_PATH} approve"',
        ):
            with self.subTest(command=command):
                self.assert_denied(command, SHORT_PATH_FORM)

    def test_a_short_path_folder_below_home_is_read(self):
        git_repo_in_home = self.home / "proj"
        git_repo_in_home.mkdir()
        git_repo(git_repo_in_home)
        out = self.call(f"{SHORT_PATH} approve --repo ~/proj")["hookSpecificOutput"]
        self.assertIn("the guard change in proj through the short path", out["permissionDecisionReason"])

    def test_text_of_a_short_path_approval_names_no_repository(self):
        for command in (f"grep -rn 'short-path.py approve' docs", "python3 -c \"['short-path.py', 'approve']\""):
            with self.subTest(command=command):
                self.assert_asks(command, SHORT_PATH_TEXT_ONLY)

    def test_the_grant_prompt_names_each_stage_that_gets_the_flag(self):
        plan = f"{STAGE} start plan --spec s.md"
        execution = f"{STAGE} start execution --plan p.md"
        listed = f"python3 -c \"['stage.py', 'start', 'execution', '{FLAG}']\""
        rows = [
            (f"{plan} && {execution} {FLAG}", [grant("execution")]),
            (f"{plan} {FLAG}; {execution} {FLAG}", [grant("plan"), grant("execution")]),
            (f"{STAGE} start --plan p.md execution {FLAG}", [GRANT_TEXT_ONLY]),
            (f"{plan} {FLAG} && {listed}", [grant("plan"), GRANT_TEXT_ONLY]),
            (f"{plan} --grant''-config && {listed}", [grant("plan"), GRANT_TEXT_ONLY]),
            (f'{plan} {FLAG} "$({listed})"', [grant("plan"), GRANT_TEXT_ONLY]),
        ]
        for command, lines in rows:
            with self.subTest(command=command):
                self.assert_asks(command, "\n".join(lines))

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
