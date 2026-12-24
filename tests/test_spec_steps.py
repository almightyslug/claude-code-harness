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
    fake_node,
    run_stage,
    stage_repo,
)

NAME = "2026-10-19-x"
FOLDER = f".superpowers/stages/{NAME}"
PASS = "covered 3, missing 0, added 0, errors 0\n"
MISSING = "covered 2, missing 1, added 0, errors 0\n"
STEP_NAMES = (
    "profile", "contract", "contract approval", "spec format", "coverage", "logic review", "UX review", "spec approval",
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
        approvals = {3: "contract", 8: "spec"}
        for closed in range(8):
            with self.subTest(closed=closed):
                build_spec_cycle(self.repo, closed)
                if closed == 3:  # The spec is written after the approval of the contract.
                    self.spec.unlink()
                step = closed + 1
                result = self.next()
                self.assertEqual(result.returncode, 0, result.stderr)
                lines = out(result)
                self.assertEqual(lines[0], header(step))
                self.assertTrue(lines[-1].startswith("action: "), lines[-1])
                if step in approvals:
                    self.assertIn(f"stage.py spec approve {approvals[step]} --spec {SPEC_REL} ", lines[-1])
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
            (5, f"{FOLDER}/spec-logic-review-1.md", "# Review\n\nNo issues.\n"),
            (6, f"{FOLDER}/spec-ux-review.md", "# UX review\n"),
        ]
        for closed, rel, content in rows:
            with self.subTest(file=rel):
                build_spec_cycle(self.repo, closed)
                (self.repo / rel).write_text(content)
                lines = out(self.next())
                self.assertEqual(lines[0], header(closed + 1))
                self.assertTrue(lines[1].startswith(f"defect: {Path(rel).name}: "), lines[1])

    def test_approved_item_change(self):
        build_spec_cycle(self.repo, 8)
        contract = json.loads(self.contract.read_text())
        contract["items"][0]["check"] = "the tool prints Z"
        self.contract.write_text(json.dumps(contract))
        self.assertEqual(out(self.next())[:2], [header(3), "item: R1 changed"])

    def test_coverage_outputs(self):
        flag = "R9 added 0.91 the tool logs Y"
        rows = [
            ("added", f"{flag}\ncovered 3, missing 0, added 2, errors 0\n", "", 0, False, 6, flag, (0, 2, 0)),
            ("missing", MISSING, "", 0, False, 5, MISSING.strip(), (1, 0, 0)),
            ("errors approved", "covered 1, missing 0, added 0, errors 2\n", "", 0, True, 6, None, (0, 0, 2)),
            ("skip", "jev-check skipped: no key\n", "", 0, False, 5, None, None),
            ("exit 64", "", "jev-check: item R1 has no check\n", 64, False, 5,
             "defect: jev-check.mjs: item R1 has no check", None),
        ]
        for label, stdout, stderr, code, approved, step, shown, counts in rows:
            with self.subTest(label):
                build_spec_cycle(self.repo, 4)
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

    def test_a_changed_byte_opens_the_coverage_and_then_the_approval(self):
        build_spec_cycle(self.repo, 8)
        self.set_jev(MISSING)
        self.spec.write_bytes(self.spec.read_bytes() + b"x")
        self.assertEqual(out(self.next())[0], header(5))
        self.set_jev(PASS)
        self.assertEqual(out(self.next())[0], header(8))

    def test_logic_review_rounds(self):
        minor = "## Minor\n\n- N1. A name.\n\nVerdict: Approve with fixes"
        rows = [
            ("round 1 approves", "Verdict: Approve", None, False, 7),
            ("round 2 needed", "Verdict: Revise", None, False, 6),
            ("round 2 revises", "Verdict: Approve with fixes", "Verdict: Revise", False, 6),
            ("round 2 decided", "Verdict: Revise", "Verdict: Revise", True, 7),
            ("minor findings only", "Verdict: Revise", minor, False, 7),
            ("an Important finding", "Verdict: Revise", f"## Important\n\nI1. A gap.\n\n{minor}", False, 6),
        ]
        for label, first, second, approved, step in rows:
            with self.subTest(label):
                build_spec_cycle(self.repo, 5)
                for number, text in ((1, first), (2, second)):
                    if text is not None:
                        (self.folder / f"spec-logic-review-{number}.md").write_text(f"# Review\n\n{text}\n")
                if approved:
                    self.approve("logic-review")
                self.assertEqual(out(self.next())[0], header(step))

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
