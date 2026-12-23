"""Tests for the models file and its loader."""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from tests.helpers import HOOKS, REPO, install_models, temp_home

sys.path.insert(0, str(HOOKS))
import _models  # noqa: E402

REPO_FILE = REPO / "claude" / "workflow" / "models.json"

ROLES = {
    "implementer-default": ("implementer", "sonnet"),
    "implementer-mechanical": ("implementer", "haiku"),
    "implementer-integration": ("implementer", "opus"),
    "task-reviewer-default": ("task-reviewer", "sonnet"),
    "task-reviewer-risky": ("task-reviewer", "opus"),
    "re-reviewer": ("re-reviewer", "sonnet"),
    "proposal-reviewer": ("proposal-reviewer", "opus"),
    "spec-logic-reviewer": ("spec-logic-reviewer", "opus"),
    "spec-ux-reviewer": ("spec-ux-reviewer", "opus"),
    "plan-reviewer": ("plan-reviewer", "opus"),
    "branch-reviewer": ("branch-reviewer", "opus"),
    "implementer-fallback": ("implementer", "opus"),
    "task-reviewer-fallback": ("task-reviewer", "opus"),
    "re-reviewer-fallback": ("re-reviewer", "opus"),
}
AGENTS = [
    "Explore", "Plan", "general-purpose", "claude", "claude-code-guide",
    "web-fetch", "statusline-setup",
]


def minimal() -> dict:
    return {
        "aliases": [{"alias": "sonnet", "model": "claude-sonnet-5-5"}],
        "roles": [{"role": "r1", "agent": "a1", "model": "sonnet", "use": "u"}],
        "agents": [{"agent": "Explore", "models": ["sonnet"]}],
    }


def without(key: str) -> dict:
    data = minimal()
    del data[key]
    return data


class ModelsFileTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.data = json.loads(REPO_FILE.read_text())

if __name__ == "__main__":
    unittest.main()
