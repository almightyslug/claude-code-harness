"""statusline-command.sh names the subscription of the logged-in account after the model."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.helpers import REPO

SCRIPT = REPO / "claude" / "statusline-command.sh"
GREEN, YELLOW = "\033[32m", "\033[33m"
PAYLOAD = {"cwd": "/", "model": {"display_name": "Opus"}}


class StatuslinePlanTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)

    def write_account(self, folder: Path, org_type: str) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        (folder / ".claude.json").write_text(json.dumps({"oauthAccount": {"organizationType": org_type}}))

    def line(self, config_dir: Path | None = None) -> str:
        env = {**os.environ, "HOME": str(self.home)}
        env.pop("CLAUDE_CONFIG_DIR", None)
        if config_dir is not None:
            env["CLAUDE_CONFIG_DIR"] = str(config_dir)
        return subprocess.run(
            ["bash", str(SCRIPT)], input=json.dumps(PAYLOAD), capture_output=True, text=True, env=env, timeout=30
        ).stdout

    def test_plan_label_per_organization_type(self):
        cases = [
            ("claude_max", f"{GREEN}personal"),
            ("claude_pro", f"{GREEN}personal"),
            ("claude_team", f"{YELLOW}corporate"),
            ("claude_enterprise", f"{YELLOW}corporate"),
        ]
        for org_type, label in cases:
            with self.subTest(org_type=org_type):
                self.write_account(self.home, org_type)
                out = self.line()
                self.assertIn("Opus", out)
                self.assertIn(label, out)

    def test_config_dir_account_wins_over_home(self):
        self.write_account(self.home, "claude_max")
        work = self.home / ".claude-work"
        self.write_account(work, "claude_team")
        out = self.line(work)
        self.assertIn("corporate", out)
        self.assertNotIn("personal", out)

    def test_no_account_file_drops_the_label(self):
        out = self.line()
        self.assertIn("Opus", out)
        self.assertNotIn("personal", out)
        self.assertNotIn("corporate", out)


DIM, OFF = "\033[2m", "\033[0m"
SEP = f" {DIM}·{OFF} "


class StatuslineSegmentsTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)

    def run_line(self, payload: dict) -> subprocess.CompletedProcess:
        env = {**os.environ, "HOME": str(self.home)}
        env.pop("CLAUDE_CONFIG_DIR", None)
        return subprocess.run(
            ["bash", str(SCRIPT)], input=json.dumps(payload), capture_output=True, text=True, env=env, timeout=30
        )

    def repo_with_spec_state(self, text: str) -> Path:
        repo = self.home / "work"
        repo.mkdir()
        subprocess.run(["git", "init", "-q", str(repo)], check=True, timeout=30)
        state = repo / ".superpowers" / "stages" / "c"
        state.mkdir(parents=True)
        (state / "spec.json").write_text(text)
        return repo

    def test_effort_segment_follows_model(self):
        out = self.run_line({**PAYLOAD, "effort": {"level": "high"}}).stdout
        self.assertIn(f"{DIM}Opus{OFF}{SEP}{DIM}effort{OFF} high", out)
        self.assertNotIn("effort", self.run_line(PAYLOAD).stdout)

    def test_stage_segment_is_last(self):
        repo = self.repo_with_spec_state(json.dumps({"step": 4}))
        out = self.run_line({**PAYLOAD, "cwd": str(repo)}).stdout
        self.assertTrue(out.endswith(f"{SEP}spec 4/8 contract approval"), out)

    def test_damaged_state_drops_segment(self):
        repo = self.repo_with_spec_state("")
        result = self.run_line({**PAYLOAD, "cwd": str(repo)})
        self.assertTrue(result.stdout.endswith(f"{DIM}Opus{OFF}"), result.stdout)
        for text in ("Traceback", "stage.py", "spec"):
            self.assertNotIn(text, result.stdout + result.stderr)

    def test_bad_cwd_keeps_line(self):
        result = self.run_line({**PAYLOAD, "cwd": "/nonexistent"})
        self.assertEqual(result.returncode, 0)
        self.assertIn("Opus", result.stdout)
        self.assertEqual(result.stderr, "")

    def test_settings_refresh_interval(self):
        settings = json.loads((REPO / "claude" / "settings.json").read_text())
        self.assertEqual(settings["statusLine"]["refreshInterval"], 10)


if __name__ == "__main__":
    unittest.main()
