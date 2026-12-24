from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.helpers import temp_home


class EndToEndTest(unittest.TestCase):
    def setUp(self):
        self.home = temp_home()
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)

    def lock(self, rel: str) -> Path:
        folder = self.home / ".claude" / rel
        folder.mkdir(parents=True, exist_ok=True)
        folder.chmod(0o500)
        self.addCleanup(folder.chmod, 0o700)
        return folder

    def run_tool(self, argv: list[str], **kwargs) -> subprocess.CompletedProcess:
        env = {**os.environ, "HOME": str(self.home)}
        env.pop("CLAUDE_CONFIG_DIR", None)
        return subprocess.run(argv, capture_output=True, text=True, env=env, timeout=60, **kwargs)

    @unittest.skipIf(os.geteuid() == 0, "root ignores directory modes")
    def test_python_tool_end_to_end(self):
        repo = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, repo, ignore_errors=True)
        hooks = self.home / ".claude" / "hooks"
        seed = (
            f"import sys; sys.path.insert(0, {str(hooks)!r}); import _deferred; "
            "_deferred.add(sys.argv[1], 'ls', 'r', None)"
        )
        self.assertEqual(self.run_tool([sys.executable, "-c", seed, str(repo)]).returncode, 0)
        self.lock("state/deferred")
        tool = self.home / ".claude" / "tools" / "deferred.py"
        result = self.run_tool([sys.executable, str(tool), "release", "1"], cwd=repo)
        self.assertEqual(result.returncode, 1)
        self.assertRegex(
            result.stderr,
            r"^deferred\.py: cannot write \S+/\.claude/state/deferred/\S+: the command ran inside "
            r"the sandbox\. Call the tool as one bare command, with no cd, ;, &&, \|, >, loop or "
            r"\$\(\.\.\.\)\.\n$",
        )

    @unittest.skipIf(os.geteuid() == 0, "root ignores directory modes")
    def test_node_tool_end_to_end(self):
        self.lock("harness")
        result = self.run_tool(
            ["node", str(self.home / ".claude" / "tools" / "harness.mjs"), "add",
             "--scope", "global", "--kind", "memory", "--title", "t", "--content", "c"],
        )
        self.assertEqual(result.returncode, 1)
        self.assertRegex(
            result.stderr,
            r"^harness\.mjs: cannot write \S+/\.claude/harness/global: the command ran inside the sandbox\. "
            r"Call the tool as one bare command, with no cd, ;, &&, \|, >, loop or \$\(\.\.\.\)\.\n$",
        )


if __name__ == "__main__":
    unittest.main()
