"""The plan stage starts only when every step of the spec stage is closed."""
from __future__ import annotations

import json
import shutil
import sys
import unittest

from tests.helpers import TOOLS, temp_home
from tests.stage_helpers import (
    APPROVED_ITEM,
    CONTRACT_REL,
    HAS_PROFILE_LIBS,
    NEEDS_PROFILE_LIBS,
    SPEC_REL,
    build_spec_cycle,
    fake_claude,
    fake_node,
    run_stage,
    stage_repo,
)
from tests.test_stage_start import STAGE_DIR, result_file, tmp_dir, writes

sys.path.insert(0, str(TOOLS))
from spec_steps import STEP_NAMES  # noqa: E402

PLAN_RESULT = writes("plan", "result", result_file("plan"))


class SpecGateCase(unittest.TestCase):
    def setUp(self):
        self.repo = stage_repo(tmp_dir(self))
        self.home = temp_home()
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        self.work = tmp_dir(self)
        self.env = {**fake_claude(self.work, [{"write": PLAN_RESULT}]), **fake_node(self.work, "")}

    def start_plan(self, *extra: str):
        return run_stage(["start", "plan", "--spec", SPEC_REL, *extra], self.repo, self.home, self.env)

    def refusal(self, closed: int) -> str:
        return (
            "stage.py: the spec stage is not done: "
            f"step {closed + 1} ({STEP_NAMES[closed]}) is open; run stage.py spec next\n"
        )


class TestSpecGate(SpecGateCase):
    def test_refused_for_each_open_step(self):
        for closed in range(8):
            with self.subTest(closed=closed):
                if closed == 1 and not HAS_PROFILE_LIBS:
                    self.skipTest(NEEDS_PROFILE_LIBS)
                build_spec_cycle(self.repo, closed)
                proc = self.start_plan()
                self.assertEqual((proc.returncode, proc.stdout, proc.stderr), (4, "", self.refusal(closed)))
                self.assertFalse((self.repo / STAGE_DIR / "plan.json").exists())
                self.assertFalse((self.work / "calls.jsonl").exists())
                self.assertFalse((self.work / "jev-calls.jsonl").exists())

    def test_changed_file_is_named(self):
        build_spec_cycle(self.repo, 8)
        contract = self.repo / CONTRACT_REL
        data = json.loads(contract.read_text())
        original = contract.read_text()
        data["items"][0] = {**APPROVED_ITEM, "check": "the tool prints Z"}
        contract.write_text(json.dumps(data, indent=2))
        proc = self.start_plan()
        self.assertEqual(proc.returncode, 4)
        self.assertTrue(
            proc.stderr.endswith("; 2026-10-19-x-contract.json changed after the contract approval\n"), proc.stderr
        )
        contract.write_text(original)
        spec = self.repo / SPEC_REL
        spec.write_text(spec.read_text() + "\nMore text.\n")
        proc = self.start_plan()
        self.assertEqual(proc.returncode, 4)
        self.assertTrue(
            proc.stderr.endswith("; 2026-10-19-x-design.md changed after the coverage check\n"), proc.stderr
        )

    def test_restart_runs_the_check(self):
        build_spec_cycle(self.repo, 8)
        self.assertEqual(self.start_plan().returncode, 0)
        spec = self.repo / SPEC_REL
        spec.write_text(spec.read_text() + "\nMore text.\n")
        proc = self.start_plan("--restart")
        self.assertEqual(proc.returncode, 4)
        self.assertIn("step 6 (", proc.stderr)

    def test_started_when_all_steps_closed(self):
        build_spec_cycle(self.repo, 8)
        proc = self.start_plan()
        self.assertEqual((proc.returncode, proc.stderr), (0, ""))
        self.assertTrue((self.work / "calls.jsonl").exists())


if __name__ == "__main__":
    unittest.main()
