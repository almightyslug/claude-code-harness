"""stage.py spec approve: the four owner approvals of the spec stage."""
from __future__ import annotations

import fcntl
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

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
        build_spec_cycle(self.repo, 3)
        result = self.approve("contract")
        self.assertEqual((result.returncode, result.stdout), (0, "recorded: contract\n"), result.stderr)
        approval = self.record()["approvals"]["contract"]
        self.assertRegex(approval.pop("time"), TIME)
        self.assertEqual(approval, {"items_sha256": items_hash([APPROVED_ITEM]), "items": [APPROVED_ITEM]})
        nxt = run_stage(["spec", "next", "--spec", SPEC_REL], self.repo, self.home, self.env)
        self.assertNotIn("spec step 4 of 8", nxt.stdout)
        self.assertGreaterEqual(self.record()["step"], 5)

        build_spec_cycle(self.repo, 6)
        self.set_jev(errors=2)
        result = self.approve("coverage")
        self.assertEqual((result.returncode, result.stdout), (0, "recorded: coverage\n"), result.stderr)
        approval = self.record()["approvals"]["coverage"]
        jev = self.record()["jev"]
        self.assertRegex(approval.pop("time"), TIME)
        self.assertEqual(approval, {"spec_sha256": jev["spec_sha256"], "contract_sha256": jev["contract_sha256"]})

        build_spec_cycle(self.repo, 7)
        result = self.approve("no-ux")
        self.assertEqual((result.returncode, result.stdout), (0, "recorded: no-ux\n"), result.stderr)
        self.assertRegex(self.record()["approvals"]["no-ux"].pop("time"), TIME)
        self.assertIn("contract", self.record()["approvals"])

        build_spec_cycle(self.repo, 6)
        (self.folder / "spec-logic-review-1.md").write_text(REVISE)
        (self.folder / "spec-logic-review-2.md").write_text(REVISE)
        result = self.approve("logic-review")
        self.assertEqual((result.returncode, result.stdout), (0, "recorded: logic-review\n"), result.stderr)
        self.assertRegex(self.record()["approvals"]["logic-review"].pop("time"), TIME)

    def test_refusals(self):
        def stale_spec():
            self.set_jev(errors=2, spec_sha256="0" * 64)

        def yes_line():
            self.spec.write_text(self.spec.read_text().replace("change: no", "change: yes"))

        def review_2(text):
            return lambda: (self.folder / "spec-logic-review-2.md").write_text(text)

        rows = [
            ("no contract", 2, None, "contract", "stage.py: no contract to approve\n"),
            ("errors 0", 6, None, "coverage", NO_COVERAGE_ERROR),
            ("older spec hash", 6, stale_spec, "coverage", NO_COVERAGE_ERROR),
            ("missing 1", 6, lambda: self.set_jev(missing=1, errors=2), "coverage", NO_COVERAGE_ERROR),
            ("ux yes", 7, yes_line, "no-ux", "stage.py: the spec says User-visible change: yes\n"),
            ("no round 2", 7, None, "logic-review", "stage.py: round 2 of the logic review has no open verdict\n"),
            ("round 2 approve", 7, review_2(APPROVE), "logic-review",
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

    def test_no_analyzers_records_approval(self):
        if not HAS_PROFILE_LIBS:
            self.skipTest(NEEDS_PROFILE_LIBS)
        build_spec_cycle(self.repo, 7)
        contract = self.record()["approvals"]["contract"]
        result = self.approve("no-analyzers")
        self.assertEqual((result.returncode, result.stdout), (0, "recorded: no-analyzers\n"), result.stderr)
        approvals = self.record()["approvals"]
        self.assertRegex(approvals.pop("no-analyzers").pop("time"), TIME)
        self.assertEqual(approvals["contract"], contract)

    def test_no_analyzers_needs_contract(self):
        build_spec_cycle(self.repo, 2)
        before = (self.folder / "spec.json").read_bytes()
        result = self.approve("no-analyzers")
        self.assertEqual(
            (result.returncode, result.stdout, result.stderr),
            (4, "", "stage.py: the cycle has no approved contract\n"),
        )
        self.assertEqual((self.folder / "spec.json").read_bytes(), before)
        self.assertNotIn("no-analyzers", self.record().get("approvals", {}))

    def test_approve_waits_for_no_one(self):
        build_spec_cycle(self.repo, 7)
        fd = os.open(self.folder / "spec.lock", os.O_CREAT | os.O_RDWR, 0o600)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX)
        before = (self.folder / "spec.json").read_bytes()
        result = self.approve("no-ux")
        self.assertEqual((result.returncode, result.stderr), (4, "stage.py: the spec step check already runs\n"))
        self.assertEqual((self.folder / "spec.json").read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
