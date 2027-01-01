"""stage.py spec approve: the owner approvals of the spec stage."""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.stage_helpers import (
    CONTRACT_REL,
    NEEDS_PROFILE_LIBS,
    HAS_PROFILE_LIBS,
    SPEC_REL,
    APPROVED_ITEM,
    build_spec_cycle,
    comparison_file,
    fake_node,
    items_hash,
    run_stage,
    stage_repo,
)

NAME = "2026-10-19-x"
FOLDER = f".superpowers/stages/{NAME}"
PASS = "covered 3, missing 0, added 0, errors 0\n"
TIME = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")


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

    def set_jev(self, **counts) -> None:
        record = self.record()
        record["jev"].update(counts)
        (self.folder / "spec.json").write_text(json.dumps(record))

    def test_records_the_coverage_approval(self):
        if not HAS_PROFILE_LIBS:
            self.skipTest(NEEDS_PROFILE_LIBS)
        build_spec_cycle(self.repo, 4)
        self.set_jev(errors=2)
        result = self.approve("coverage")
        self.assertEqual((result.returncode, result.stdout), (0, "recorded: coverage\n"), result.stderr)
        approval = self.record()["approvals"]["coverage"]
        jev = self.record()["jev"]
        self.assertRegex(approval.pop("time"), TIME)
        self.assertEqual(approval, {"spec_sha256": jev["spec_sha256"], "contract_sha256": jev["contract_sha256"]})

    def test_the_coverage_of_an_older_spec_is_refused(self):
        build_spec_cycle(self.repo, 4)
        self.set_jev(errors=2, spec_sha256="0" * 64)
        before = (self.folder / "spec.json").read_bytes()
        result = self.approve("coverage")
        error = "stage.py: the coverage check has no open error\n"
        self.assertEqual((result.returncode, result.stdout, result.stderr), (4, "", error))
        self.assertEqual((self.folder / "spec.json").read_bytes(), before)

    def test_the_spec_is_refused_while_a_step_is_open(self):
        for closed, step in ((5, "step 6 (UX review) is open"), (6, "step 7 (decisions) is open")):
            with self.subTest(step):
                build_spec_cycle(self.repo, closed)
                before = (self.folder / "spec.json").read_bytes()
                result = self.approve("spec")
                self.assertEqual((result.returncode, result.stdout), (4, ""))
                self.assertIn(step, result.stderr)
                self.assertEqual((self.folder / "spec.json").read_bytes(), before)
                self.assertFalse((self.folder / "spec-approved.md").exists())

    def test_the_approval_of_the_spec_also_approves_the_contract(self):
        build_spec_cycle(self.repo, 7)
        result = self.approve("spec")
        self.assertEqual((result.returncode, result.stdout), (0, "recorded: spec\n"), result.stderr)
        contract = self.record()["approvals"]["contract"]
        self.assertRegex(contract.pop("time"), TIME)
        self.assertEqual(contract, {"items_sha256": items_hash([APPROVED_ITEM]), "items": [APPROVED_ITEM]})
        approval = self.record()["approvals"]["spec"]
        self.assertRegex(approval.pop("time"), TIME)
        self.assertEqual(approval, {"spec_sha256": hashlib.sha256(self.spec.read_bytes()).hexdigest()})
        self.assertEqual((self.folder / "spec-approved.md").read_bytes(), self.spec.read_bytes())
        self.assertFalse((self.folder / "spec-of-plan.md").exists())

    def test_the_approval_keeps_the_page_and_the_open_report(self):
        build_spec_cycle(self.repo, 7)
        report = comparison_file(self.folder, self.spec)
        report.write_text("# Comparison\n\nVerdict: Revise\n")
        record = self.record()
        key = report.name.removeprefix("spec-decisions-").removesuffix(".md")
        spec_key = hashlib.sha256(self.spec.read_bytes()).hexdigest()[:12]
        record["decisions"] = {"spec": spec_key, "compared": ["0" * 12, key]}
        (self.folder / "spec.json").write_text(json.dumps(record))
        self.assertEqual(self.approve("spec").returncode, 0)
        self.assertEqual((self.folder / "decision-page-approved.md").read_text(), "# Page\n")
        self.assertEqual((self.folder / "spec-decisions-approved.md").read_bytes(), report.read_bytes())

    def test_an_approved_cycle_without_a_page_approves_a_changed_contract(self):
        build_spec_cycle(self.repo, 8)
        for path in [*self.folder.glob("decision-*"), *self.folder.glob("spec-decisions-*")]:
            path.unlink()
        contract = self.repo / CONTRACT_REL
        contract.write_text(contract.read_text().replace("the tool prints X", "the tool prints Z"))
        # The coverage check runs only in spec next.
        run_stage(["spec", "next", "--spec", SPEC_REL], self.repo, self.home, self.env)
        result = self.approve("spec")
        self.assertEqual((result.returncode, result.stdout), (0, "recorded: spec\n"), result.stderr)
        self.assertFalse((self.folder / "decision-page-approved.md").exists())

    def test_the_first_approval_after_a_finished_plan_keeps_the_spec_of_the_plan(self):
        build_spec_cycle(self.repo, 7)
        (self.folder / "plan.json").write_text(json.dumps({"status": "done"}))
        self.assertEqual(self.approve("spec").returncode, 0)
        self.assertEqual((self.folder / "spec-of-plan.md").read_bytes(), self.spec.read_bytes())
        (self.folder / "plan.json").write_text(json.dumps({"status": "done", "spec_sha256": "0" * 64}))
        (self.folder / "spec-of-plan.md").write_text("# Old\n")
        self.assertEqual(self.approve("spec").returncode, 0)
        self.assertEqual((self.folder / "spec-of-plan.md").read_text(), "# Old\n")


if __name__ == "__main__":
    unittest.main()
