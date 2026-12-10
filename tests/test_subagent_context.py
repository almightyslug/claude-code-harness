"""Tests for the role-aware context of subagent_context.py."""
from __future__ import annotations

import shutil
import unittest

from tests.helpers import hook_json, run_hook, temp_home


def context_for(agent_type, test):
    home = temp_home()
    test.addCleanup(shutil.rmtree, home, ignore_errors=True)
    payload = {"cwd": str(home), "hook_event_name": "SubagentStart"}
    if agent_type:
        payload["agent_type"] = agent_type
    cp = run_hook("subagent_context.py", payload, home)
    test.assertEqual(cp.returncode, 0, cp.stderr)
    return hook_json(cp)["hookSpecificOutput"]["additionalContext"]


class SubagentContextTest(unittest.TestCase):
    def test_context_for_schema_agent(self):
        text = context_for("implementer", self)
        self.assertNotIn("REPORT STYLE: compressed", text)
        self.assertIn("`Approach:` line goes into `notes`", text)
        self.assertIn("into `parked`", text)

    def test_context_for_reviewer(self):
        text = context_for("task-reviewer", self)
        self.assertNotIn("REPORT STYLE: compressed", text)
        self.assertIn("`in_task` false", text)

    def test_context_for_spec_reviewers(self):
        for agent_type in ("spec-logic-reviewer", "spec-ux-reviewer"):
            with self.subTest(agent_type=agent_type):
                text = context_for(agent_type, self)
                self.assertNotIn("REPORT STYLE: compressed", text)
                self.assertIn("output format of your agent file", text)

    def test_language_rule_permits_quotes(self):
        text = context_for("implementer", self)
        self.assertIn("A verbatim quote keeps its own language", text)
        self.assertIn("interface language", text)

    def test_harness_tool_rule_for_every_agent_type(self):
        line = (
            "HARNESS TOOLS: a call of a tool in ~/.claude/tools is one bare command, "
            "with no cd, ;, &&, |, >, loop or $(...); the working folder of the "
            "session is the repository."
        )
        for agent_type in ("implementer", "task-reviewer", "spec-logic-reviewer", "general-purpose", None):
            with self.subTest(agent_type=agent_type):
                self.assertIn(line, context_for(agent_type, self))

    def test_context_for_general_purpose(self):
        text = context_for("general-purpose", self)
        self.assertIn("REPORT STYLE: compressed", text)

    def test_context_without_agent_type(self):
        self.assertIn("REPORT STYLE: compressed", context_for(None, self))


if __name__ == "__main__":
    unittest.main()
