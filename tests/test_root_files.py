"""Tests of the example managed settings in personal/root."""
from __future__ import annotations

import json
import unittest

from tests.helpers import REPO, TOOLS

ROOT = REPO / "personal" / "root"
INTERPRETERS = {".mjs": "node", ".sh": "bash", ".py": "python3"}
FIXED_EXCLUDED = {
    "gh *",
    "__HARNESS__/install.sh *",
    "brew install *",
    "brew upgrade *",
    "docker *",
}


def tool_files() -> list[str]:
    """Return the names of the tool files that need a sandbox exclusion."""
    return sorted(
        p.name
        for p in TOOLS.iterdir()
        if p.is_file()
        and p.suffix in INTERPRETERS
        and not p.name.startswith("_")
        and not p.name.endswith(".test.mjs")
        # The copy check runs inside the sandbox and writes only in the project folder and the
        # temporary folder; each project runs its own copy. affected-tests.py only reads the project.
        # threat_model.py reads git and writes only the file that the caller names in the project.
        and p.name not in ("copy_check.py", "affected-tests.py", "threat_model.py")
    )


def sandbox() -> dict:
    return json.loads((ROOT / "managed-settings.json.example").read_text())["sandbox"]


class ManagedSettingsTest(unittest.TestCase):
    def test_excluded_commands_name_each_tool_file(self):
        excluded = sandbox()["excludedCommands"]
        self.assertEqual(len(excluded), len(set(excluded)))
        expected = set(FIXED_EXCLUDED)
        for name in tool_files():
            interpreter = INTERPRETERS[name[name.rindex(".") :]]
            for base in ("~", "__HOME__"):
                expected.add(f"{interpreter} {base}/.claude/tools/{name} *")
                expected.add(f"{base}/.claude/tools/{name} *")
        self.assertEqual(set(excluded), expected)


if __name__ == "__main__":
    unittest.main()
