"""The plan stage starts only when every step of the spec stage is closed."""
from __future__ import annotations

import json
import shutil
import unittest

from tests.helpers import temp_home
from tests.stage_helpers import (
    APPROVED_ITEM,
    CONTRACT_REL,
    HAS_PROFILE_LIBS,
    NEEDS_PROFILE_LIBS,
    QUESTION_ITEM,
    SPEC_REL,
    approve_spec,
    build_spec_cycle,
    fake_claude,
    fake_node,
    run_stage,
    stage_repo,
)
from tests.test_stage_start import STAGE_DIR, result_file, tmp_dir, writes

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

    def assert_unapproved(self, document: str, *extra: str) -> None:
        proc = self.start_plan(*extra)
        refusal = (f"stage.py: the owner has not approved the present version of {document}; "
                   f"run stage.py spec next --spec {SPEC_REL}\n")
        self.assertEqual((proc.returncode, proc.stdout, proc.stderr), (4, "", refusal))


class TestSpecGate(SpecGateCase):
    def test_refused_for_each_open_step(self):
        for closed in range(9):
            with self.subTest(closed=closed):
                if closed == 1 and not HAS_PROFILE_LIBS:
                    self.skipTest(NEEDS_PROFILE_LIBS)
                build_spec_cycle(self.repo, closed)
                self.assert_unapproved(CONTRACT_REL if closed < 4 else SPEC_REL)
                self.assertFalse((self.repo / STAGE_DIR / "plan.json").exists())
                self.assertFalse((self.work / "calls.jsonl").exists())
                self.assertFalse((self.work / "jev-calls.jsonl").exists())

    def test_changed_file_is_named(self):
        build_spec_cycle(self.repo, 9)
        contract = self.repo / CONTRACT_REL
        original = contract.read_text()
        data = json.loads(original)
        contract.write_text(json.dumps({**data, "items": [{**APPROVED_ITEM, "check": "the tool prints Z"}, QUESTION_ITEM]}))
        self.assert_unapproved(CONTRACT_REL)
        contract.write_text(json.dumps({**data, "items": [APPROVED_ITEM, {**QUESTION_ITEM, "check": "the tool keeps Z"}]}))
        proc = self.start_plan()
        self.assertEqual((proc.returncode, proc.stderr), (4, (
            "stage.py: the spec stage is not done: step 6 (coverage) is open; run stage.py spec next; "
            "2026-10-19-x-contract.json changed after the coverage check\n")))
        contract.write_text(original)
        spec = self.repo / SPEC_REL
        spec.write_text(spec.read_text() + "\nMore text.\n")
        self.assert_unapproved(SPEC_REL)

    def test_open_step_of_an_approved_spec_is_named(self):
        build_spec_cycle(self.repo, 9)
        (self.repo / SPEC_REL).write_text("# Spec with a format defect\n")
        approve_spec(self.repo)
        proc = self.start_plan()
        self.assertEqual((proc.returncode, proc.stdout, proc.stderr), (4, "", (
            "stage.py: the spec stage is not done: step 5 (spec format) is open; run stage.py spec next\n")))

    def test_restart_runs_the_check(self):
        build_spec_cycle(self.repo, 9)
        self.assertEqual(self.start_plan().returncode, 0)
        spec = self.repo / SPEC_REL
        spec.write_text(spec.read_text() + "\nMore text.\n")
        self.assert_unapproved(SPEC_REL, "--restart")

    def test_started_when_all_steps_closed(self):
        build_spec_cycle(self.repo, 9)
        proc = self.start_plan()
        self.assertEqual((proc.returncode, proc.stderr), (0, ""))
        self.assertTrue((self.work / "calls.jsonl").exists())


if __name__ == "__main__":
    unittest.main()
