from __future__ import annotations

import unittest

from tests.helpers import HookCase, bash_guard_output


FLAG = "--grant-" + "config"


def grant_reason(stage: str) -> str:
    return (
        f"bash_guard: this starts the {stage} stage with the right to edit agent configuration "
        "(~/.claude, .claude/, CLAUDE.md) until the stage ends, because the plan edits such files. "
        "Declining starts nothing."
    )


NO_FORM_REASON = (
    f"bash_guard: this command holds {FLAG}, the flag that gives a stage session the right to edit "
    "agent configuration (~/.claude, .claude/, CLAUDE.md). Declining runs nothing."
)


class BashGuardGrantTest(HookCase):
    def assert_ask(self, out: dict, reason: str) -> None:
        spec = out["hookSpecificOutput"]
        self.assertEqual(spec["permissionDecision"], "ask")
        self.assertEqual(spec["permissionDecisionReason"], reason)

    def test_grant_flag_asks(self):
        start = f"python3 ~/.claude/tools/stage.py start execution --plan p.md {FLAG}"
        for command, reason in ((start, grant_reason("execution")), (f"echo {FLAG}", NO_FORM_REASON)):
            with self.subTest(command=command):
                self.assert_ask(bash_guard_output(command, self.repo, self.home), reason)


if __name__ == "__main__":
    unittest.main()
