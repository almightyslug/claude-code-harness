from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.helpers import GIT_ENV, git_repo, hook_json, run_hook, temp_home


class BaselineHooksTest(unittest.TestCase):
    def setUp(self):
        self.home = temp_home()
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        self.repo = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)
        git_repo(self.repo)

    def test_subagent_context_injects_rules(self):
        cp = run_hook("subagent_context.py", {"cwd": str(self.repo)}, self.home)
        context = hook_json(cp)["hookSpecificOutput"]["additionalContext"]
        self.assertIn("REPORT STYLE", context)
        self.assertIn("APPROACH:", context)

    def test_harness_context_injects_global_entry(self):
        tool = self.home / ".claude" / "tools" / "harness.mjs"
        env = {"HOME": str(self.home), "PATH": os.environ["PATH"], **GIT_ENV}
        subprocess.run(
            ["node", str(tool), "add", "--kind", "prompt", "--scope", "global",
             "--title", "baseline entry", "--content", "baseline content"],
            env=env, check=True, capture_output=True,
        )
        listed = subprocess.run(
            ["node", str(tool), "list", "--scope", "global", "--json"],
            env=env, check=True, capture_output=True, text=True,
        ).stdout
        entry_id = json.loads(listed)[0]["id"]
        cp = run_hook("harness_context.sh", {"cwd": str(self.repo)}, self.home)
        self.assertIn(entry_id, cp.stdout)

    def test_herdr_agent_state_silent_without_herdr(self):
        cp = run_hook("herdr-agent-state.sh", {}, self.home, args=["session"])
        self.assertEqual(cp.returncode, 0)
        self.assertEqual(cp.stdout, "")

    def test_harness_off_silences_subagent_context(self):
        (self.home / ".claude" / "harness.off").touch()
        cp = run_hook("subagent_context.py", {"cwd": str(self.repo)}, self.home)
        self.assertNotIn("REPORT STYLE", cp.stdout)


if __name__ == "__main__":
    unittest.main()
