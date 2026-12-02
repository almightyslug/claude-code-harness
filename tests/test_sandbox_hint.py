from __future__ import annotations

import contextlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.helpers import TOOLS, temp_home

sys.path.insert(0, str(TOOLS))
import _sandbox_hint  # noqa: E402

WRITERS_PY = ("stage.py", "deferred.py", "stall-watch.py", "cycle-stats.py", "golden.py")
WRITERS_MJS = ("harness.mjs", "jev-check.mjs")


def hint(tool: str, path: str) -> str:
    return (
        f"{tool}: cannot write {path}: the command ran inside the sandbox. "
        "Call the tool as one bare command, with no cd, ;, &&, |, >, loop or $(...).\n"
    )


class HookTableTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        (self.home / ".claude").mkdir()
        saved = sys.excepthook
        self.addCleanup(setattr, sys, "excepthook", saved)

    def run_hook(self, error: BaseException, env: dict | None = None) -> str:
        with mock.patch.dict(os.environ, {"HOME": str(self.home), **(env or {})}):
            if not env:
                os.environ.pop("CLAUDE_CONFIG_DIR", None)
            _sandbox_hint.install("t.py")
            buffer = io.StringIO()
            with contextlib.redirect_stderr(buffer):
                sys.excepthook(type(error), error, None)
        return buffer.getvalue()

    def test_hook_table(self):
        other = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, other, ignore_errors=True)
        inside = f"{self.home}/.claude/state/x"
        cases = [
            ("eperm", PermissionError(1, "Operation not permitted", inside), None, True),
            ("eacces", PermissionError(13, "Permission denied", inside), None, True),
            (
                "config dir variable",
                PermissionError(13, "Permission denied", f"{other}/y"),
                {"CLAUDE_CONFIG_DIR": str(other)},
                True,
            ),
            (
                "outside",
                PermissionError(13, "Permission denied", f"{self.home}/other/x"),
                None,
                False,
            ),
            (
                "dot dot escape",
                PermissionError(13, "Permission denied", f"{self.home}/.claude/../x"),
                None,
                False,
            ),
            (
                "missing file",
                FileNotFoundError(2, "No such file", inside),
                None,
                False,
            ),
        ]
        for name, error, env, hinted in cases:
            with self.subTest(name):
                text = self.run_hook(error, env)
                if hinted:
                    self.assertEqual(text, hint("t.py", error.filename))
                else:
                    self.assertIn(type(error).__name__, text)
                    self.assertNotIn("sandbox", text)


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

    def test_each_writer_installs_the_hook(self):
        for name in WRITERS_PY:
            with self.subTest(name):
                self.assertIn(f'install("{name}")', (TOOLS / name).read_text())
        for name in WRITERS_MJS:
            with self.subTest(name):
                self.assertIn(f'installSandboxHint("{name}")', (TOOLS / name).read_text())


if __name__ == "__main__":
    unittest.main()
