"""keep_awake.sh starts one caffeinate for the claude ancestor of the hook."""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from tests.helpers import HOOKS, temp_home

FAKE_PS = """#!/bin/sh
# usage: ps -o ppid=|comm= -p PID ; CHAIN is "pid:comm:ppid;..."
field=$2; pid=$4
echo "$CHAIN" | tr ';' '\\n' | while IFS=: read -r p c pp; do
  [ "$p" = "$pid" ] || continue
  case "$field" in ppid=) echo "$pp" ;; comm=) echo "$c" ;; esac
done
"""

FAKE_PGREP = """#!/bin/sh
# usage: pgrep -f PATTERN ; RUNNING holds one command line per line
[ "$1" = "-f" ] || exit 2
printf '%s\\n' "$RUNNING" | grep -Eq -- "$2" && { echo 9999; exit 0; }
exit 1
"""


FAKE_NOHUP = """#!/bin/sh
exec "$@"
"""


def fake_caffeinate(log: Path, seconds: int) -> str:
    return f'#!/bin/sh\necho "$@" >> "{log}"\nsleep {seconds}\n'


class KeepAwakeTest(unittest.TestCase):
    def setUp(self):
        self.home = temp_home()
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        self.bin = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.bin, ignore_errors=True)
        self.log = self.bin / "caffeinate.log"
        self.install("ps", FAKE_PS)
        self.install("pgrep", FAKE_PGREP)
        self.install("nohup", FAKE_NOHUP)
        self.install("caffeinate", fake_caffeinate(self.log, 0))

    def install(self, name: str, body: str) -> None:
        path = self.bin / name
        path.write_text(body)
        path.chmod(path.stat().st_mode | stat.S_IXUSR)

    def run_hook(self, with_claude: bool = True, extra_env: dict | None = None):
        top = "claude" if with_claude else "login"
        chain = f"{os.getpid()}:zsh:4242;4242:{top}:1"
        env = {**os.environ, "HOME": str(self.home), "CHAIN": chain,
               "PATH": f"{self.bin}:/usr/bin:/bin"}
        env.update(extra_env or {})
        started = time.time()
        cp = subprocess.run(
            ["bash", str(HOOKS / "keep_awake.sh")],
            input="{}", capture_output=True, text=True, env=env, timeout=20,
        )
        return cp, time.time() - started

    def logged(self) -> str:
        time.sleep(0.5)
        return self.log.read_text().strip() if self.log.exists() else ""

    def test_starts_caffeinate_for_claude_ancestor(self):
        cp, _ = self.run_hook()
        self.assertEqual(cp.returncode, 0)
        self.assertEqual(self.logged(), "-i -w 4242")

    def test_no_second_caffeinate(self):
        cp, _ = self.run_hook(extra_env={"RUNNING": "caffeinate -i -w 4242"})
        self.assertEqual(cp.returncode, 0)
        self.assertEqual(self.logged(), "")

    def test_caffeinate_for_longer_pid_does_not_count(self):
        cp, _ = self.run_hook(extra_env={"RUNNING": "caffeinate -i -w 42421"})
        self.assertEqual(cp.returncode, 0)
        self.assertEqual(self.logged(), "-i -w 4242")

    def test_no_caffeinate_installed(self):
        (self.bin / "caffeinate").unlink()
        cp, _ = self.run_hook()
        self.assertEqual(cp.returncode, 0)
        self.assertEqual(cp.stdout + cp.stderr, "")

    def test_kill_switch(self):
        (self.home / ".claude" / "harness.off").write_text("")
        cp, _ = self.run_hook()
        self.assertEqual(cp.returncode, 0)
        self.assertEqual(self.logged(), "")

    def test_no_claude_ancestor(self):
        cp, _ = self.run_hook(with_claude=False)
        self.assertEqual(cp.returncode, 0)
        self.assertEqual(self.logged(), "")

    def test_returns_at_once(self):
        self.install("caffeinate", fake_caffeinate(self.log, 30))
        cp, elapsed = self.run_hook()
        self.assertEqual(cp.returncode, 0)
        self.assertLess(elapsed, 5)


if __name__ == "__main__":
    unittest.main()
