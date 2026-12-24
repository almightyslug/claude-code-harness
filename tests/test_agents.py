"""The agent files print the report format that the report gate enforces."""
from __future__ import annotations

import sys
import unittest

from tests.helpers import HOOKS, REPO

sys.path.insert(0, str(HOOKS))
from _reports import SCHEMA_AGENTS, SCHEMA_TEXT  # noqa: E402

AGENTS = REPO / "claude" / "agents"


def read_agent(name):
    text = (AGENTS / (name + ".md")).read_text(encoding="utf-8")
    head, body = text.split("---\n", 2)[1:]
    fields = dict(line.split(": ", 1) for line in head.strip().splitlines())
    return fields, body


class AgentFilesTest(unittest.TestCase):
    def test_every_schema_agent_has_a_file(self):
        for name, (role, _scope) in SCHEMA_AGENTS.items():
            fields, body = read_agent(name)
            self.assertEqual(fields["name"], name)
            self.assertIn(SCHEMA_TEXT[role], body)


if __name__ == "__main__":
    unittest.main()
