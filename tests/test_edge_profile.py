"""edge-questions.py: the validate command on a profile."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.helpers import TOOLS

TOOL = TOOLS / "edge-questions.py"
PROFILE_NAME = "project-profile.yaml"
OLD_FORMAT_LINE = ("project-profile.yaml: format 1 is not supported; rewrite the profile in "
                   "format 2 (see ~/.claude/skills/project-profile/profile-format.md)")


def missing_library_line(package):
    return f"profile check needs the Python package {package}; run: python3 -m pip install {package}"


class CliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def run_tool(self, *args, env=None):
        return subprocess.run([sys.executable, str(TOOL), *args],
                              capture_output=True, text=True, env=env)

    def write_text(self, text):
        path = self.dir / PROFILE_NAME
        path.write_text(text, encoding="utf-8")
        return path

    def run_without_module(self, module, package):
        fake = self.dir / "fake"
        fake.mkdir()
        (fake / f"{module}.py").write_text(f'raise ImportError("no {module}")\n')
        env = {**os.environ, "PYTHONPATH": str(fake)}
        r = self.run_tool("validate", "x.yaml", env=env)
        self.assertEqual(r.returncode, 2)
        self.assertEqual(r.stderr.strip(), missing_library_line(package))

    def test_missing_pyyaml_message(self):
        self.run_without_module("yaml", "pyyaml")

if __name__ == "__main__":
    unittest.main()
