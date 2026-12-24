from __future__ import annotations

import json
import os
import subprocess
import unittest

from tests.helpers import GIT_ENV, HookCase, run_hook


class BaselineHooksTest(HookCase):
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


if __name__ == "__main__":
    unittest.main()
