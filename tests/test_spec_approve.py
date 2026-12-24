"""stage.py spec approve: the owner approvals of the spec stage."""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.helpers import TOOLS
from tests.stage_helpers import (
    NEEDS_PROFILE_LIBS,
    HAS_PROFILE_LIBS,
    SPEC_REL,
    APPROVED_ITEM,
    build_spec_cycle,
    fake_node,
    items_hash,
    run_stage,
    stage_repo,
)

sys.path.insert(0, str(TOOLS))
from spec_steps import STEP_NAMES  # noqa: E402

NAME = "2026-10-19-x"
FOLDER = f".superpowers/stages/{NAME}"
PASS = "covered 3, missing 0, added 0, errors 0\n"
TIME = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
NO_COVERAGE_ERROR = "stage.py: the coverage check has no open error\n"
REVISE = "# Review\n\nFindings.\n\nVerdict: Revise\n"
APPROVE = "# Review\n\nVerdict: Approve\n"


def tmp_dir(test: unittest.TestCase) -> Path:
    path = Path(tempfile.mkdtemp()).resolve()
    test.addCleanup(shutil.rmtree, path, ignore_errors=True)
    return path


class SpecApproveTest(unittest.TestCase):
    def setUp(self):
        self.repo = stage_repo(tmp_dir(self))
        self.home = tmp_dir(self)
        self.fake = tmp_dir(self)
        self.env = fake_node(self.fake, PASS)
        self.folder = self.repo / FOLDER
        self.spec = self.repo / SPEC_REL

    def approve(self, kind: str) -> subprocess.CompletedProcess:
        result = run_stage(["spec", "approve", kind, "--spec", SPEC_REL], self.repo, self.home, self.env)
        self.assertNotIn("Traceback", result.stderr)
        return result

    def record(self) -> dict:
        return json.loads((self.folder / "spec.json").read_text())

    def update_record(self, **entries) -> None:
        record = self.record()
        record.update(entries)
        (self.folder / "spec.json").write_text(json.dumps(record))

    def set_jev(self, **counts) -> None:
        jev = {**self.record()["jev"], **counts}
        self.update_record(jev=jev)

    def test_records_each_kind(self):
        if not HAS_PROFILE_LIBS:
            self.skipTest(NEEDS_PROFILE_LIBS)
        build_spec_cycle(self.repo, 2)
        result = self.approve("contract")
        self.assertEqual((result.returncode, result.stdout), (0, "recorded: contract\n"), result.stderr)
        approval = self.record()["approvals"]["contract"]
        self.assertRegex(approval.pop("time"), TIME)
        self.assertEqual(approval, {"items_sha256": items_hash([APPROVED_ITEM]), "items": [APPROVED_ITEM]})
        nxt = run_stage(["spec", "next", "--spec", SPEC_REL], self.repo, self.home, self.env)
        self.assertNotIn("spec step 3 of 8", nxt.stdout)
        self.assertGreaterEqual(self.record()["step"], 4)

        build_spec_cycle(self.repo, 5)
        self.set_jev(errors=2)
        result = self.approve("coverage")
        self.assertEqual((result.returncode, result.stdout), (0, "recorded: coverage\n"), result.stderr)
        approval = self.record()["approvals"]["coverage"]
        jev = self.record()["jev"]
        self.assertRegex(approval.pop("time"), TIME)
        self.assertEqual(approval, {"spec_sha256": jev["spec_sha256"], "contract_sha256": jev["contract_sha256"]})

        build_spec_cycle(self.repo, 5)
        (self.folder / "spec-logic-review-1.md").write_text(REVISE)
        (self.folder / "spec-logic-review-2.md").write_text(REVISE)
        result = self.approve("logic-review")
        self.assertEqual((result.returncode, result.stdout), (0, "recorded: logic-review\n"), result.stderr)
        self.assertRegex(self.record()["approvals"]["logic-review"].pop("time"), TIME)

    def test_refusals(self):
        def stale_spec():
            self.set_jev(errors=2, spec_sha256="0" * 64)

        def review_2(text):
            return lambda: (self.folder / "spec-logic-review-2.md").write_text(text)

        rows = [
            ("no contract", 1, None, "contract", "stage.py: no contract to approve\n"),
            ("errors 0", 5, None, "coverage", NO_COVERAGE_ERROR),
            ("older spec hash", 5, stale_spec, "coverage", NO_COVERAGE_ERROR),
            ("missing 1", 5, lambda: self.set_jev(missing=1, errors=2), "coverage", NO_COVERAGE_ERROR),
            ("no round 2", 6, None, "logic-review", "stage.py: round 2 of the logic review has no open verdict\n"),
            ("round 2 approve", 6, review_2(APPROVE), "logic-review",
             "stage.py: round 2 of the logic review has no open verdict\n"),
        ]
        for label, closed, setup, kind, error in rows:
            with self.subTest(label):
                build_spec_cycle(self.repo, closed)
                if setup:
                    setup()
                before = (self.folder / "spec.json").read_bytes()
                result = self.approve(kind)
                self.assertEqual((result.returncode, result.stdout, result.stderr), (4, "", error))
                self.assertEqual((self.folder / "spec.json").read_bytes(), before)

    def test_the_spec_is_refused_while_a_step_is_open(self):
        for closed in range(7):
            with self.subTest(closed=closed):
                build_spec_cycle(self.repo, closed)
                before = (self.folder / "spec.json").read_bytes()
                result = self.approve("spec")
                error = (f"stage.py: the spec stage is not done: step {closed + 1} ({STEP_NAMES[closed]}) is open; "
                         "run stage.py spec next\n")
                self.assertEqual((result.returncode, result.stdout, result.stderr), (4, "", error))
                self.assertEqual((self.folder / "spec.json").read_bytes(), before)
                self.assertFalse((self.folder / "spec-approved.md").exists())

    def test_the_approval_of_the_spec(self):
        build_spec_cycle(self.repo, 7)
        for run in ("first", "nothing changed"):
            with self.subTest(run):
                result = self.approve("spec")
                self.assertEqual((result.returncode, result.stdout), (0, "recorded: spec\n"), result.stderr)
                approval = self.record()["approvals"]["spec"]
                self.assertRegex(approval.pop("time"), TIME)
                self.assertEqual(approval, {"spec_sha256": hashlib.sha256(self.spec.read_bytes()).hexdigest()})
                self.assertEqual((self.folder / "spec-approved.md").read_bytes(), self.spec.read_bytes())
                self.assertFalse((self.folder / "spec-of-plan.md").exists())

    def test_the_first_approval_after_a_finished_plan_keeps_the_spec_of_the_plan(self):
        rows = [
            ("done", {"status": "done"}, None, False, True),
            ("done with a version", {"status": "done", "spec_sha256": "0" * 64}, None, False, False),
            ("failed", {"status": "failed"}, None, False, False),
            ("a copy exists", {"status": "done"}, "# Old\n", False, False),
            ("a later approval", {"status": "done"}, None, True, False),
        ]
        target = self.folder / "spec-of-plan.md"
        for label, plan, copy, approved_before, written in rows:
            with self.subTest(label):
                build_spec_cycle(self.repo, 7)
                (self.folder / "plan.json").write_text(json.dumps(plan))
                if copy is not None:
                    target.write_text(copy)
                if approved_before:
                    approvals = self.record()["approvals"]
                    self.update_record(approvals={**approvals, "spec": {"spec_sha256": "0" * 64}})
                self.assertEqual(self.approve("spec").returncode, 0)
                found = target.read_text() if target.exists() else None
                self.assertEqual(found, self.spec.read_text() if written else copy)

    def test_unknown_kinds(self):
        build_spec_cycle(self.repo, 7)
        for kind in ("no-ux", "no-analyzers"):
            with self.subTest(kind):
                self.assertEqual(self.approve(kind).returncode, 64)


if __name__ == "__main__":
    unittest.main()
