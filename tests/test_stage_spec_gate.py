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
if __name__ == "__main__":
    unittest.main()
