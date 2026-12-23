"""edge-questions.py: the project schema next to the profile."""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.helpers import REPO, TOOLS, git_repo
from tests.profile_helpers import PROFILE_TEXT, commit_file, git, write_schema_copy
from tests.test_edge_profile import OLD_FORMAT_LINE

TOOL = TOOLS / "edge-questions.py"
SOURCE = REPO / "claude" / "skills" / "project-profile" / "project-profile.schema.json"
COPY_NAME = "project-profile.schema.json"
MISSING_LINE = (f"{COPY_NAME} is missing; to start from the harness schema, run: "
                "python3 ~/.claude/tools/edge-questions.py schema {repo}")


def run_tool(*args):
    return subprocess.run([sys.executable, str(TOOL), *args], capture_output=True, text=True)


class RepoCase(unittest.TestCase):
    """A git repository with a profile path and a schema path."""

    def setUp(self):
        self.repo = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)
        git_repo(self.repo)
        self.profile = self.repo / "project-profile.yaml"
        self.copy = self.repo / COPY_NAME

    def commands(self):
        return {
            "validate": ("validate", str(self.profile)),
        }


class CopyTest(RepoCase):
    def profile_repo(self):
        commit_file(self.repo, "project-profile.yaml", PROFILE_TEXT)
        write_schema_copy(self.repo)
        git(self.repo, "add", COPY_NAME)
        git(self.repo, "commit", "-q", "-m", "copy")

    def test_schema_command_writes_the_source_bytes(self):
        cp = run_tool("schema", str(self.repo))
        self.assertEqual((cp.returncode, cp.stdout, cp.stderr), (0, "", ""))
        self.assertEqual(self.copy.read_bytes(), SOURCE.read_bytes())

if __name__ == "__main__":
    unittest.main()
