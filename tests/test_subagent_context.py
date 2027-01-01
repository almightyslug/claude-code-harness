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

    def test_context_for_general_purpose(self):
        text = context_for("general-purpose", self)
        self.assertIn("REPORT STYLE: compressed", text)

    def test_context_for_an_agent_with_its_own_format(self):
        text = context_for("spec-decision-reader", self)
        self.assertNotIn("REPORT STYLE: compressed", text)
        self.assertIn("follows the output format of your agent file", text)

if __name__ == "__main__":
    unittest.main()
