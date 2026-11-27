from __future__ import annotations

import importlib.util
import os
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

from tests.helpers import TOOLS, temp_home
from tests.test_stage_herdr import fake_herdr, herdr_calls
from tests.test_stage_start import tmp_dir

REMOTE = 'id = "claude"\nversion = "2026.10.11.1"\n\n[[rules]]\nid = "live_prompt_box"\nstate = "idle"\n'
RELOAD = ["server", "reload-agent-manifests"]


def load_tool():
    spec = importlib.util.spec_from_file_location("herdr_rule", TOOLS / "herdr-rule.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestHerdrRule(unittest.TestCase):
    def setUp(self):
        self.home = temp_home()
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        self.herdr_dir = tmp_dir(self)
        self.herdr = fake_herdr(self.herdr_dir)
        self.remote = self.home / ".local/state/herdr/agent-detection/remote/claude.toml"
        self.override = self.home / ".config/herdr/agent-detection/claude.toml"
        self.rule = load_tool().RULE

    def put_remote(self, text: str) -> None:
        self.remote.parent.mkdir(parents=True, exist_ok=True)
        self.remote.write_text(text)

    def run_tool(self, herdr: str | None = None) -> subprocess.CompletedProcess:
        env = {**os.environ, "HOME": str(self.home), "HERDR_BIN_PATH": herdr or self.herdr}
        return subprocess.run(
            [sys.executable, str(TOOLS / "herdr-rule.py")], env=env, capture_output=True, text=True, timeout=30
        )

    def test_override_follows_the_remote_manifest(self):
        self.put_remote(REMOTE)
        self.assertEqual(self.run_tool().returncode, 0)
        self.assertEqual(self.override.read_text(), REMOTE + "\n" + self.rule)
        self.assertEqual(herdr_calls(self.herdr_dir), [RELOAD])

        self.assertEqual(self.run_tool().returncode, 0)
        self.assertEqual(herdr_calls(self.herdr_dir), [RELOAD])

        newer = REMOTE.replace("2026.10.11.1", "2026.12.01.1")
        self.put_remote(newer)
        self.assertEqual(self.run_tool().returncode, 0)
        self.assertEqual(self.override.read_text(), newer + "\n" + self.rule)
        self.assertEqual(herdr_calls(self.herdr_dir), [RELOAD, RELOAD])

    def test_no_remote_manifest(self):
        done = self.run_tool()
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "", ""))
        self.assertFalse(self.override.exists())
        self.assertEqual(herdr_calls(self.herdr_dir), [])

    def test_herdr_failure_is_silent(self):
        self.put_remote(REMOTE)
        for name, herdr in (("exit 1", fake_herdr(tmp_dir(self), code=1)), ("missing", str(self.herdr_dir / "absent"))):
            with self.subTest(name):
                self.override.unlink(missing_ok=True)
                done = self.run_tool(herdr)
                self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "", ""))
                self.assertTrue(self.override.exists())

    def test_rule_matches_the_footer_of_a_background_command(self):
        pattern = re.compile(re.search(r"line_regex = \['(.+)'\]", self.rule).group(1))
        rows = [
            ("  ⏵⏵ auto mode on · 1 shell · ← 1 agent · ↓ to manage", True),
            ("  ⏵⏵ auto mode on · 1 shell · esc to interrupt · ← 1 agent · ↓ to manage", True),
            ("  12 shells · ↓ to manage", True),
            ("  ⏸ plan mode on · 2 shells", True),
            ("  ⏵⏵ auto mode on (shift+tab to cycle) · ← 1 agent", False),
            ("  ⏵⏵ auto mode on · 0 shells · ← 1 agent", False),
            ("  harness · main · ctx 13% · run 1 shell script", False),
        ]
        for line, matches in rows:
            with self.subTest(line):
                self.assertEqual(bool(pattern.search(line)), matches)


if __name__ == "__main__":
    unittest.main()
