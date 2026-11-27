from __future__ import annotations

import json
import os
import stat
import sys
import unittest
import unittest.mock
from pathlib import Path

from tests.stage_helpers import load_stage_module
from tests.test_stage_start import StartCase, questions_file, result_file, tmp_dir, writes

FAKE_HERDR = """#!{python}
import json, os, sys

with open(os.path.join({folder!r}, "herdr-calls.jsonl"), "a") as handle:
    handle.write(json.dumps(sys.argv[1:]) + "\\n")
sys.exit({code})
"""
LABEL = "claude · plan"


def fake_herdr(folder: Path, code: int = 0) -> str:
    """Install a fake herdr in folder and return its path; each call appends its arguments to herdr-calls.jsonl."""
    script = folder / "herdr"
    script.write_text(FAKE_HERDR.format(python=sys.executable, folder=str(folder), code=code))
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return str(script)


def herdr_calls(folder: Path) -> list[list[str]]:
    path = folder / "herdr-calls.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def shown(pane: str, label: str) -> list[str]:
    return ["pane", "report-metadata", pane, "--source", "harness:stage", "--agent", "claude", "--display-agent", label]


def cleared(pane: str) -> list[str]:
    return ["pane", "report-metadata", pane, "--source", "harness:stage", "--clear-display-agent"]


class TestStageLabel(StartCase):
    def in_herdr(self, binary: str) -> None:
        self.env.update(HERDR_ENV="1", HERDR_PANE_ID="w1:p1", HERDR_BIN_PATH=binary)

    def test_label_while_the_stage_runs(self):
        outcomes = [
            ("done", writes("plan", "result", result_file("plan"))),
            ("questions", writes("plan", "questions", questions_file("plan"))),
        ]
        for status, files in outcomes:
            with self.subTest(status):
                herdr_dir = tmp_dir(self)
                self.install({"write": files})
                self.in_herdr(fake_herdr(herdr_dir))
                ended = self.start("plan", "--restart")
                self.assertEqual(ended.returncode, 0, ended.stderr)
                self.assertEqual(herdr_calls(herdr_dir), [shown("w1:p1", LABEL), cleared("w1:p1")])
                self.assertEqual(self.state("plan")["status"], status)
                self.assertNotIn("herdr_pane", self.state("plan"))

    def test_no_report_outside_herdr(self):
        herdr_dir = tmp_dir(self)
        self.install({"write": writes("plan", "result", result_file("plan"))})
        self.env.update(HERDR_PANE_ID="w1:p1", HERDR_BIN_PATH=fake_herdr(herdr_dir))
        self.assertEqual(self.start("plan").returncode, 0)
        self.assertEqual(herdr_calls(herdr_dir), [])

    def test_herdr_failure_does_not_stop_the_stage(self):
        herdr_dir = tmp_dir(self)
        for name, binary in (("exit 1", fake_herdr(herdr_dir, code=1)), ("missing", str(herdr_dir / "absent"))):
            with self.subTest(name):
                self.install({"write": writes("plan", "result", result_file("plan"))})
                self.in_herdr(binary)
                ended = self.start("plan", "--restart")
                self.assertEqual(ended.returncode, 0, ended.stderr)
                self.assertEqual(self.state("plan")["status"], "done")


class TestLabelSync(unittest.TestCase):
    def test_sync(self):
        stage = load_stage_module()
        herdr_dir = tmp_dir(self)
        env = {"HERDR_ENV": "1", "HERDR_PANE_ID": "w1:p1", "HERDR_BIN_PATH": fake_herdr(herdr_dir)}
        rows = [
            ("running, label not shown", "running", None, [shown("w1:p1", LABEL)], "w1:p1"),
            ("running, label shown", "running", "w1:p1", [], "w1:p1"),
            ("running, label shown in another pane", "running", "w9:p9", [cleared("w9:p9"), shown("w1:p1", LABEL)], "w1:p1"),
            ("stopped, label shown", "failed", "w1:p1", [cleared("w1:p1")], None),
            ("stopped, label shown in another pane", "failed", "w9:p9", [cleared("w9:p9")], None),
            ("done, label not shown", "done", None, [], None),
        ]
        for name, status, stored, calls, stored_after in rows:
            with self.subTest(name):
                (herdr_dir / "herdr-calls.jsonl").unlink(missing_ok=True)
                state = {"status": status, **({"herdr_pane": stored} if stored else {})}
                with unittest.mock.patch.dict(os.environ, env):
                    stage.sync_herdr_label("plan", state)
                self.assertEqual(herdr_calls(herdr_dir), calls)
                self.assertEqual(state.get("herdr_pane"), stored_after)


if __name__ == "__main__":
    unittest.main()
