"""stage.py spec next: the step machine of the spec stage."""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path

from tests.stage_helpers import (
    CONTRACT_REL,
    SPEC_REL,
    build_spec_cycle,
    comparison_file,
    fake_node,
    run_stage,
    stage_repo,
)

NAME = "2026-10-19-x"
FOLDER = f".superpowers/stages/{NAME}"
PASS = "covered 3, missing 0, added 0, errors 0\n"
MISSING = "covered 2, missing 1, added 0, errors 0\n"
STEP_NAMES = (
    "profile", "contract", "spec format", "coverage", "logic review", "UX review", "decisions",
    "contract approval",
)


def tmp_dir(case: unittest.TestCase) -> Path:
    path = Path(tempfile.mkdtemp()).resolve()
    case.addCleanup(shutil.rmtree, path, ignore_errors=True)
    return path


def out(result: subprocess.CompletedProcess) -> list[str]:
    return result.stdout.splitlines()


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def header(step: int) -> str:
    return f"spec step {step} of 8: {STEP_NAMES[step - 1]}"


class SpecNextTest(unittest.TestCase):
    def setUp(self):
        self.repo = stage_repo(tmp_dir(self))
        self.home = tmp_dir(self)
        self.fake = tmp_dir(self)
        self.env = fake_node(self.fake, PASS)
        self.folder = self.repo / FOLDER
        self.spec = self.repo / SPEC_REL
        self.contract = self.repo / CONTRACT_REL

    def next(self) -> subprocess.CompletedProcess:
        result = run_stage(["spec", "next", "--spec", SPEC_REL], self.repo, self.home, self.env)
        self.assertNotIn("Traceback", result.stderr)
        return result

    def record(self) -> dict:
        return json.loads((self.folder / "spec.json").read_text())

    def approve(self, kind: str, **hashes: str) -> None:
        record = self.record()
        record["approvals"][kind] = {"time": "2026-10-19T11:00:00Z", **hashes}
        (self.folder / "spec.json").write_text(json.dumps(record))

    def set_jev(self, stdout: str, stderr: str = "", code: int = 0) -> None:
        fake_node(self.fake, stdout, stderr, code)

    def test_each_step_open_alone(self):
        self.set_jev(MISSING)
        for closed in range(8):
            with self.subTest(closed=closed):
                build_spec_cycle(self.repo, closed)
                if closed == 2:  # The spec is written after the contract.
                    self.spec.unlink()
                step = closed + 1
                result = self.next()
                self.assertEqual(result.returncode, 0, result.stderr)
                lines = out(result)
                self.assertEqual(lines[0], header(step))
                self.assertTrue(lines[-1].startswith("action: "), lines[-1])
                if step == 8:
                    self.assertIn(f"stage.py spec approve spec --spec {SPEC_REL} ", lines[-1])
                self.assertEqual(self.record()["step"], step)

    def test_all_closed(self):
        build_spec_cycle(self.repo, 8)
        result = self.next()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, (
            "spec stage: all 8 steps are closed\n"
            "action: read ~/.claude/workflow/stages.md, then run: "
            "python3 ~/.claude/tools/stage.py start plan --spec docs/superpowers/specs/2026-10-19-x-design.md\n"
        ))
        self.assertEqual(self.record()["step"], 9)
        self.assertFalse((self.fake / "jev-calls.jsonl").exists())

    def test_malformed_files(self):
        rows = [
            (1, CONTRACT_REL, "{"),
            (4, f"{FOLDER}/spec-logic-review-1.md", "# Review\n\nNo issues.\n"),
            (5, f"{FOLDER}/spec-ux-review.md", "# UX review\n"),
        ]
        for closed, rel, content in rows:
            with self.subTest(file=rel):
                build_spec_cycle(self.repo, closed)
                (self.repo / rel).write_text(content)
                lines = out(self.next())
                self.assertEqual(lines[0], header(closed + 1))
                self.assertTrue(lines[1].startswith(f"defect: {Path(rel).name}: "), lines[1])

    def test_the_contract_waits_for_the_approved_design(self):
        build_spec_cycle(self.repo, 2)
        (self.folder / "design-approved.md").unlink()
        self.assertEqual(out(self.next())[0], header(2))

    def test_an_approved_cycle_of_an_earlier_version_needs_no_design_file(self):
        build_spec_cycle(self.repo, 8)
        (self.folder / "design-approved.md").unlink()
        self.assertEqual(out(self.next())[0], "spec stage: all 8 steps are closed")

    def test_a_changed_contract_item_waits_for_the_one_approval(self):
        build_spec_cycle(self.repo, 8)
        contract = json.loads(self.contract.read_text())
        contract["items"][0]["check"] = "the tool prints Z"
        self.contract.write_text(json.dumps(contract))
        self.assertEqual(out(self.next())[:2], [header(8), "item: R1 changed"])
        approved = run_stage(["spec", "approve", "spec", "--spec", SPEC_REL], self.repo, self.home, self.env)
        self.assertEqual(approved.returncode, 0, approved.stderr)
        self.assertEqual(out(self.next())[0], "spec stage: all 8 steps are closed")

    def test_the_approval_message_follows_what_changed(self):
        def changed_contract():
            build_spec_cycle(self.repo, 8)
            self.contract.write_text(self.contract.read_text().replace("prints X", "prints Z"))

        def changed_spec():
            build_spec_cycle(self.repo, 7)
            record = self.record()
            record["approvals"]["spec"] = {"spec_sha256": "0" * 64}
            (self.folder / "spec.json").write_text(json.dumps(record))

        rows = [
            ("first approval", lambda: build_spec_cycle(self.repo, 7),
             f"Show {FOLDER}/decision-page.md to the owner as written"),
            ("changed contract", changed_contract, "Only the contract changed"),
            ("changed spec", changed_spec, 'Start the message with "Changed since your last approval:"'),
        ]
        for label, prepare, text in rows:
            with self.subTest(label):
                prepare()
                lines = out(self.next())
                self.assertEqual(lines[0], header(8))
                self.assertIn(text, lines[-1])

    def test_coverage_outputs(self):
        flag = "R9 added 0.91 the tool logs Y"
        rows = [
            ("added", f"{flag}\ncovered 3, missing 0, added 2, errors 0\n", "", 0, False, 5, flag, (0, 2, 0)),
            ("missing", MISSING, "", 0, False, 4, MISSING.strip(), (1, 0, 0)),
            ("errors approved", "covered 1, missing 0, added 0, errors 2\n", "", 0, True, 5, None, (0, 0, 2)),
            ("skip", "jev-check skipped: no key\n", "", 0, False, 4, None, None),
            ("exit 64", "", "jev-check: item R1 has no check\n", 64, False, 4,
             "defect: jev-check.mjs: item R1 has no check", None),
        ]
        for label, stdout, stderr, code, approved, step, shown, counts in rows:
            with self.subTest(label):
                build_spec_cycle(self.repo, 3)
                self.set_jev(stdout, stderr, code)
                hashes = {"spec_sha256": sha256(self.spec), "contract_sha256": sha256(self.contract)}
                if approved:
                    self.approve("coverage", **hashes)
                lines = out(self.next())
                self.assertEqual(lines[0], header(step))
                if shown:
                    self.assertIn(shown, lines)
                stored = {**hashes, **dict(zip(("missing", "added", "errors"), counts))} if counts else None
                self.assertEqual(self.record().get("jev"), stored)

    def test_a_changed_byte_opens_the_coverage_and_then_the_decisions(self):
        build_spec_cycle(self.repo, 8)
        self.set_jev(MISSING)
        self.spec.write_bytes(self.spec.read_bytes() + b"x")
        self.assertEqual(out(self.next())[0], header(4))
        self.set_jev(PASS)
        self.assertEqual(out(self.next())[0], header(7))

    def test_logic_review_rounds(self):
        minor = "## Minor\n\n- N1. A name.\n\nVerdict: Approve with fixes"
        rows = [
            ("round 1 approves", "Verdict: Approve", None, 6),
            ("round 2 needed", "Verdict: Revise", None, 5),
            ("round 2 approves", "Verdict: Revise", "Verdict: Approve", 6),
            ("minor findings only", "Verdict: Revise", minor, 6),
        ]
        for label, first, second, step in rows:
            with self.subTest(label):
                build_spec_cycle(self.repo, 4)
                self.write_reviews(first, second)
                self.assertEqual(out(self.next())[0], header(step))

    def test_a_finding_open_after_round_2_waits_for_the_owner_at_the_approval(self):
        build_spec_cycle(self.repo, 7)
        for second in ("## Important\n\nI1. A gap.\n\nVerdict: Approve with fixes",
                       "## Important\n\n### I1 - A gap\n\nVerdict: Revise"):
            with self.subTest(second):
                self.write_reviews("Verdict: Revise", second)
                lines = out(self.next())
                self.assertEqual(lines[0], header(8))
                self.assertIn(f"open: {FOLDER}/spec-logic-review-2.md", lines)

    def write_reviews(self, first: str, second: str | None) -> None:
        for number, text in ((1, first), (2, second)):
            if text is not None:
                (self.folder / f"spec-logic-review-{number}.md").write_text(f"# Review\n\n{text}\n")

    def decisions_action(self) -> str:
        lines = out(self.next())
        self.assertEqual(lines[0], header(7))
        return lines[-1]

    def compare(self, verdict: str) -> str:
        report = comparison_file(self.folder, self.spec)
        report.write_text(f"# Comparison\n\n{verdict}\n")
        return report.name

    def test_the_decisions_step_goes_through_its_states(self):
        build_spec_cycle(self.repo, 6)
        key = sha256(self.spec)[:12]
        own = f"spec-decisions-own-{key}.md"
        self.assertIn(f"Save its report as {FOLDER}/{own}", self.decisions_action())
        self.assertEqual((self.folder / f"spec-read-{key}.md").read_bytes(), self.spec.read_bytes())
        (self.folder / own).write_text("# Own choice\n")
        self.assertIn(f"Write {FOLDER}/decision-page.md and {FOLDER}/decision-list.md", self.decisions_action())
        (self.folder / "decision-page.md").write_text("# Page\n")
        (self.folder / "decision-list.md").write_text("# List\n")
        first = comparison_file(self.folder, self.spec).name
        self.assertIn(f"Save its report as {FOLDER}/{first}", self.decisions_action())
        self.compare("Verdict: Approve with fixes")
        self.assertTrue(out(self.next())[1].startswith(f"defect: {first}: "))
        self.compare("Verdict: Revise")
        self.assertIn(f"Put each named decision, difference and finding of {FOLDER}/{first}", self.decisions_action())
        (self.folder / "decision-page.md").write_text("# Page with one more decision\n")
        second = comparison_file(self.folder, self.spec).name
        self.assertIn(f"Save its report as {FOLDER}/{second}", self.decisions_action())
        self.compare("Verdict: Revise")
        lines = out(self.next())
        self.assertEqual(lines[0], header(8))
        self.assertIn(f"open: {FOLDER}/{second}", lines)
        (self.folder / "decision-list.md").write_text("# List with one more entry\n")
        third = comparison_file(self.folder, self.spec).name
        self.assertIn(f"Save its report as {FOLDER}/{third}", self.decisions_action())

    def test_a_changed_spec_needs_new_decisions_and_counts_from_one(self):
        build_spec_cycle(self.repo, 7)
        old = sha256(self.spec)[:12]
        self.compare("Verdict: Revise")
        self.next()
        self.spec.write_bytes(self.spec.read_bytes() + b"\nOne more rule.\n")
        new = sha256(self.spec)[:12]
        action = self.decisions_action()
        for name in (f"spec-decisions-own-{old}.md", f"spec-read-{old}.md", f"spec-decisions-own-{new}.md"):
            self.assertIn(f"{FOLDER}/{name}", action)
        (self.folder / f"spec-decisions-own-{new}.md").write_text("# Own choice\n")
        self.compare("Verdict: Revise")
        self.assertIn("Put each named decision", self.decisions_action())

    def test_an_approved_spec_needs_no_decision_files(self):
        build_spec_cycle(self.repo, 8)
        for pattern in ("spec-decisions-*", "spec-read-*", "decision-*"):
            for path in self.folder.glob(pattern):
                path.unlink()
        self.assertEqual(out(self.next())[0], "spec stage: all 8 steps are closed")

    def test_an_approval_waits_for_a_run_that_holds_the_record(self):
        build_spec_cycle(self.repo, 7)
        fd = os.open(self.folder / "spec.lock", os.O_CREAT | os.O_RDWR, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        holder = threading.Timer(1, os.close, [fd])
        began = time.monotonic()
        holder.start()
        result = run_stage(["spec", "approve", "spec", "--spec", SPEC_REL], self.repo, self.home, self.env)
        holder.join()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertGreaterEqual(time.monotonic() - began, 1)
        self.assertEqual(self.record()["approvals"]["spec"]["spec_sha256"], sha256(self.spec))


if __name__ == "__main__":
    unittest.main()
