"""edge-questions.py: a bad or missing input file ends in a defect line, never a traceback."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.helpers import TOOLS
from tests.profile_helpers import COPY_NAME, PROFILE_TEXT, write_schema_copy

TOOL = TOOLS / "edge-questions.py"


def run_tool(*args, env=None):
    return subprocess.run([sys.executable, str(TOOL), *args], capture_output=True, text=True,
                          env=env)


class BadInputFileTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)

    def write(self, name, text):
        path = self.dir / name
        path.write_text(text, encoding="utf-8")
        return path

    def assertDefectLine(self, cp, code=1):
        self.assertEqual(cp.returncode, code, cp.stdout + cp.stderr)
        self.assertNotIn("Traceback", cp.stderr)
        self.assertTrue(cp.stdout.strip(), "a defect line is expected")
        for line in cp.stdout.splitlines():
            self.assertFalse(line.startswith(COPY_NAME), line)
