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
    "spec-logic-reviewer": ("spec-logic-reviewer", "opus"),
    "spec-ux-reviewer": ("spec-ux-reviewer", "opus"),
    "plan-sandbox-reviewer": ("plan-sandbox-reviewer", "opus"),
    "branch-reviewer": ("branch-reviewer", "opus"),
    "implementer-fallback": ("implementer", "opus"),
    "task-reviewer-fallback": ("task-reviewer", "opus"),
    "re-reviewer-fallback": ("re-reviewer", "opus"),
}
AGENTS = [
    "Explore", "Plan", "general-purpose", "claude", "claude-code-guide",
    "web-fetch", "statusline-setup", "impeccable-asset-producer",
    "impeccable-documenter", "impeccable-finish-reviewer",
    "impeccable-manual-edit-applier",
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

    def test_file_holds_every_role(self):
        roles = self.data["roles"]
        self.assertEqual([r["role"] for r in roles], list(ROLES))
        for entry in roles:
            agent, model = ROLES[entry["role"]]
            self.assertEqual((entry["agent"], entry["model"]), (agent, model))
            self.assertTrue(entry["use"].strip())

    def test_aliases_and_agents(self):
        self.assertEqual(
            {a["alias"]: a["model"] for a in self.data["aliases"]},
            {"sonnet": "claude-sonnet-5-5", "haiku": "claude-haiku-5-5",
             "opus": "claude-opus-5-5", "fable": "claude-fable-5-2"},
        )
        self.assertEqual([a["agent"] for a in self.data["agents"]], AGENTS)
        for entry in self.data["agents"]:
            self.assertEqual(entry["models"], ["sonnet", "haiku", "opus", "fable"])

    def test_no_agent_type_in_both_lists(self):
        in_roles = {r["agent"] for r in self.data["roles"]}
        in_agents = {a["agent"] for a in self.data["agents"]}
        self.assertEqual(in_roles & in_agents, set())

    def test_loader_defects(self):
        both = minimal()
        both["agents"] = [{"agent": "a1", "models": ["sonnet"]}]
        dup = minimal()
        dup["roles"] = dup["roles"] * 2
        bad_model = minimal()
        bad_model["roles"][0]["model"] = "gpt"
        cases = [
            (None, "the file does not exist"),
            (b"", "the file is empty"),
            (b"x" * 1_000_001, "the file is larger than 1 MB"),
            (b"{", "not valid JSON"),
            (b"[]", "not a JSON object"),
            (json.dumps(without("roles")).encode(), "no roles list"),
            (json.dumps(without("aliases")).encode(), "no aliases list"),
            (json.dumps(without("agents")).encode(), "no agents list"),
            (json.dumps(bad_model).encode(), "role r1: model gpt is not an alias"),
            (json.dumps(both).encode(), "agent a1 is in roles and in agents"),
            (json.dumps(dup).encode(), "duplicate role r1"),
        ]
        for content, defect in cases:
            with self.subTest(defect=defect):
                path = self.tmp / "models.json"
                path.unlink(missing_ok=True)
                if content is not None:
                    path.write_bytes(content)
                with self.assertRaises(_models.ModelsError) as ctx:
                    _models.load_models(path)
                self.assertEqual(str(ctx.exception), f"{path}: {defect}")

    def test_allowed_models(self):
        m = _models.load_models(REPO_FILE)
        self.assertEqual(_models.allowed_models(m, "implementer"), ["sonnet", "haiku", "opus"])
        self.assertEqual(len(_models.allowed_models(m, "Explore")), 4)
        self.assertIsNone(_models.allowed_models(m, "nobody"))
        self.assertEqual(_models.role_model(m, "task-reviewer-risky"), "opus")
        self.assertEqual(_models.allowed_models(m, "re-reviewer"), ["sonnet", "opus"])
        self.assertEqual(_models.fallback_model(m, "implementer"), "opus")
        self.assertIsNone(_models.fallback_model(m, "branch-reviewer"))
        with self.assertRaises(_models.ModelsError) as ctx:
            _models.role_model(m, "nope")
        self.assertTrue(str(ctx.exception).endswith("no role nope"))

    def test_install_models(self):
        home = temp_home()
        self.addCleanup(shutil.rmtree, home, ignore_errors=True)
        target = install_models(home)
        self.assertEqual(target.read_bytes(), REPO_FILE.read_bytes())
        install_models(home)


if __name__ == "__main__":
    unittest.main()
