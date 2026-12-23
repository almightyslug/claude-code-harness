"""Tests for the named agent files and the removed harness entry."""
from __future__ import annotations

import json
import sys
import unittest

from tests.helpers import HOOKS, REPO

sys.path.insert(0, str(HOOKS))
import subagent_context  # noqa: E402
from _reports import (  # noqa: E402
    CLOSES, DAMAGES, EASES, OWNER_TOPICS, PROFILE_GAP, RESULTS, SCHEMA_AGENTS, SCHEMA_TEXT, STRIDE,
)

AGENTS = REPO / "claude" / "agents"
SANDBOX_ENTRY = "subagent-plan-sandbox-reviewer-build-the-plan-before-exec"
SECURITY_DIR = REPO / "claude" / "skills" / "security-audit"
EVIDENCE_BAR = (
    "A finding of kind security names the attacker (the lower-trust party and what it controls), "
    "the boundary that is crossed, and the result that the owner can observe. "
    "A concern that names no attacker goes into the notes. "
    "A missing best practice with no affected party is not a finding. "
    "A text rule or a prompt is not a security boundary; only a deterministic check, "
    "an isolation or a permission is."
)
FIX_SIZES = ("1 to 10", "11 to 50", "51 or more")
KEPT_ENTRY = "prompt-ui-change-look-at-it-in-a-headless-browser-befor"


def read_agent(name):
    text = (AGENTS / (name + ".md")).read_text(encoding="utf-8")
    head, body = text.split("---\n", 2)[1:]
    fields = dict(line.split(": ", 1) for line in head.strip().splitlines())
    return fields, body


class AgentFilesTest(unittest.TestCase):
    SEVERITY_RULE = (
        "A defect that can delete, overwrite or corrupt, without the intent of the user, "
        "the data that the product stores or handles, the code of the product or its tests, "
        "is at least `important`. It is `critical` when a normal run reaches it and the loss "
        "cannot be undone."
    )

    def test_every_schema_agent_has_a_file(self):
        for name, (role, _scope) in SCHEMA_AGENTS.items():
            fields, body = read_agent(name)
            self.assertEqual(fields["name"], name)
            self.assertIn(SCHEMA_TEXT[role], body)

if __name__ == "__main__":
    unittest.main()
