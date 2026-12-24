"""Tests for report.py check."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.helpers import GIT_ENV, REPO, TOOLS, git_repo

PLAN = REPO / "tests" / "fixtures" / "plans" / "files-plan.md"
AGENT = "a1b2c3"


class ReportCheckTest(unittest.TestCase):
    def setUp(self) -> None:
        self.work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.work, ignore_errors=True)
        self.repo = self.work / "repo"
        self.repo.mkdir()
        git_repo(self.repo)
        self.tmp = self.work / "tmp"
        self.tmp.mkdir()
        (self.repo / "tests").mkdir()
        (self.repo / "tests" / "test_a.py").write_text("def test_old():\n    pass\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "base")
        self.base = self.git("rev-parse", "HEAD")
        (self.repo / "src").mkdir()
        (self.repo / "src" / "a.py").write_text("x = 1\n")
        with open(self.repo / "tests" / "test_a.py", "a") as handle:
            handle.write("\n\ndef test_new():\n    pass\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "task")
        self.head = self.git("rev-parse", "HEAD")

    def git(self, *args: str) -> str:
        env = {**os.environ, **GIT_ENV}
        res = subprocess.run(["git", *args], cwd=self.repo, env=env, capture_output=True,
                             text=True, check=True)
        return res.stdout.strip()

    def report(self, **over: object) -> dict:
        report = {
            "role": "implementer", "status": "done", "base": self.base, "commits": [self.head],
            "files_changed": ["src/a.py", "tests/test_a.py"],
            "tests": [{"id": "tests/test_a.py::test_new", "red": "FAILED", "green": "ok"}],
            "decisions_needed": [], "parked": [], "fixes": [], "report_file": "r.md", "notes": "",
        }
        report.update(over)
        return report

    def check(self, report: dict, *extra: str, base: str | None = None):
        path = self.work / "report.json"
        path.write_text(json.dumps(report))
        env = {**os.environ, **GIT_ENV, "TMPDIR": str(self.tmp)}
        return subprocess.run(
            [sys.executable, str(TOOLS / "report.py"), "check", str(path), "--agent", AGENT,
             "--agent-type", "implementer", "--base", base or self.base, *extra],
            cwd=self.repo, env=env, capture_output=True, text=True, timeout=60)

    def defects(self, res: subprocess.CompletedProcess) -> list[str]:
        return [line for line in res.stdout.splitlines() if line.startswith("defect:")]

    def test_commit_outside_range(self) -> None:
        res = self.check(self.report(commits=[self.base]))
        self.assertEqual(len(self.defects(res)), 1, res.stdout)

    def test_files_changed_differs_from_diff(self) -> None:
        res = self.check(self.report(files_changed=["src/a.py"]))
        self.assertEqual(len(self.defects(res)), 1, res.stdout)

    def test_widened_path_is_in_the_task_file_list(self) -> None:
        (self.repo / "src" / "b.py").write_text("y = 2\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "more")
        report = self.report(commits=[self.head, self.git("rev-parse", "HEAD")],
                             files_changed=["src/a.py", "src/b.py", "tests/test_a.py"])
        task = ("--plan", str(PLAN), "--task", "2")
        self.assertEqual(self.defects(self.check(report, *task)), ["defect: src/b.py is not in the task file list"])
        self.assertEqual(self.defects(self.check(report, *task, "--widened=src/b.py")), [])

    def test_home_claude_path_matches_export(self) -> None:
        (self.repo / "claude" / "hooks").mkdir(parents=True)
        (self.repo / "claude" / "hooks" / "x.py").write_text("z = 3\n")
        (self.repo / "tests" / "test_x.py").write_text("def test_x():\n    pass\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "hook")
        head = self.git("rev-parse", "HEAD")
        res = self.check(
            self.report(base=self.head, commits=[head],
                        files_changed=["claude/hooks/x.py", "tests/test_x.py"],
                        tests=[{"id": "tests/test_x.py::test_x", "red": "r", "green": "g"}]),
            "--plan", str(PLAN), "--task", "3", base=self.head)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    def test_test_name_nowhere_is_defect(self) -> None:
        tests = [{"id": "tests/test_a.py::test_missing", "red": "r", "green": "g"}]
        res = self.check(self.report(tests=tests))
        self.assertEqual(len(self.defects(res)), 1, res.stdout)

    def test_gate_defects_file_is_defect(self) -> None:
        gate = self.tmp / "report-gate"
        gate.mkdir()
        (gate / f"{AGENT}.defects").write_text("role must be implementer")
        res = self.check(self.report())
        self.assertEqual(res.returncode, 1)
        self.assertEqual(len(self.defects(res)), 1, res.stdout)

    def test_structurally_invalid_report_prints_defects(self) -> None:
        res = self.check(self.report(tests=[{"red": "x"}], commits=None))
        self.assertEqual(res.returncode, 1)
        self.assertNotIn("Traceback", res.stderr)
        self.assertTrue(self.defects(res), res.stdout)

    def accepted_round(self, **blocks: str) -> Path:
        """Write a fix-round file whose blocks all have an accepted proposal, and return its path."""
        answers = [{"finding": label, "answer": "accept", "reason": ""} for label in blocks]
        (self.work / "task-2-answers-1-1.json").write_text(json.dumps({"answers": answers}))
        path = self.work / "task-2-fix-round-1.md"
        path.write_text("\n".join(f"## {label}. {text}\n- Accepted proposal: try 1\n" for label, text in blocks.items()))
        return path

    def test_fix_round_needs_accepted_proposals(self) -> None:
        fix_round = self.accepted_round(F1="One\n\n- Class: x-y")
        accepted = fix_round.read_text()
        rows = [
            ("accepted", accepted, []),
            ("no line", accepted.replace("- Accepted proposal: try 1\n", ""),
             ["defect: F1 has no accepted proposal"]),
        ]
        fix = {"finding": "F1", "class": "x-y", "level": "class", "residual": ""}
        for name, text, defects in rows:
            with self.subTest(name):
                fix_round.write_text(text)
                res = self.check(self.report(fixes=[fix]), "--fix-round", str(fix_round))
                self.assertEqual((res.returncode, self.defects(res)), (len(defects), defects), res.stdout)

    def test_fix_round_needs_fixes_item(self) -> None:
        fix_round = self.accepted_round(**{"F1": "One\n\n- Class: x-y", "a-b": "Class a-b\n\n- Ruling: close: r"})
        item = {"finding": "F1", "class": "x-y", "level": "class", "residual": ""}
        res = self.check(self.report(fixes=[item]), "--fix-round", str(fix_round))
        self.assertEqual(res.returncode, 1, res.stdout)
        self.assertEqual(self.defects(res), ["defect: fixes lacks finding a-b of the fix round"])
        both = [item, {**item, "finding": "a-b", "class": "a-b"}]
        res = self.check(self.report(fixes=both), "--fix-round", str(fix_round))
        self.assertEqual(res.returncode, 0, res.stdout)


RED_PLAN = "\n".join([
    "# P",
    "",
    "### Task 1: Set x",
    "",
    "**Files:**",
    "- Modify: `src/a.py`",
    "- Test: `tests/check_a.py`",
    "",
    "- [ ] **Step 1: Write the failing test**",
    "",
    "Run: `{command}`",
    "Expected: FAIL with ImportError",
    "",
    "- [ ] **Step 2: Implement**",
]) + "\n"
CHECK_A = "import sys\nsys.path.insert(0, 'src')\nimport a\nsys.exit(0 if a.x == 1 else 1)\n"


class RedCheckTest(unittest.TestCase):
    """report.py check --red runs the failing-test command at the base with the test files of HEAD."""

    def setUp(self) -> None:
        self.work = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.work, ignore_errors=True)
        self.repo = self.work / "repo"
        self.repo.mkdir()
        git_repo(self.repo)
        (self.repo / "README.md").write_text("r\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "base")
        self.base = self.git("rev-parse", "HEAD")

    def git(self, *args: str) -> str:
        res = subprocess.run(["git", *args], cwd=self.repo, env={**os.environ, **GIT_ENV}, capture_output=True,
                             text=True, check=True)
        return res.stdout.strip()

    def task(self, check_text: str = CHECK_A, command: str = "python3 tests/check_a.py") -> list[str]:
        """Commit the task, run check --red and return its output lines."""
        (self.repo / "src").mkdir()
        (self.repo / "src" / "a.py").write_text("x = 1\n")
        (self.repo / "tests").mkdir()
        (self.repo / "tests" / "check_a.py").write_text(check_text)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "task")
        head = self.git("rev-parse", "HEAD")
        plan_path = self.work / "plan.md"
        plan_path.write_text(RED_PLAN.replace("{command}", command))
        report = {
            "role": "implementer", "status": "done", "base": self.base, "commits": [head],
            "files_changed": ["src/a.py", "tests/check_a.py"],
            "tests": [{"id": "tests/check_a.py", "red": "ImportError", "green": "ok"}],
            "decisions_needed": [], "parked": [], "fixes": [], "report_file": "r.md", "notes": "",
        }
        path = self.work / "report.json"
        path.write_text(json.dumps(report))
        res = subprocess.run(
            [sys.executable, str(TOOLS / "report.py"), "check", str(path), "--agent", AGENT, "--agent-type",
             "implementer", "--base", self.base, "--plan", str(plan_path), "--task", "1", "--red"],
            cwd=self.repo, env={**os.environ, **GIT_ENV}, capture_output=True, text=True, timeout=120)
        self.assertEqual(self.git("worktree", "list").count("\n"), 0, "the red check left a worktree")
        return res.stdout.splitlines()

    def test_failing_test_at_the_base_passes_the_red_check(self) -> None:
        self.assertEqual(self.task(), ["red: python3 tests/check_a.py exited 1 at the base with the new tests"])

    def test_test_that_always_passes_is_a_defect(self) -> None:
        self.assertEqual(self.task(check_text="import sys\nsys.exit(0)\n"), [
            "defect: the failing-test command passes at the base with the new tests: python3 tests/check_a.py"])

    def test_command_that_fails_at_head_too_is_a_defect(self) -> None:
        self.assertEqual(self.task(command="test -d node_modules"), [
            "defect: the red check did not run: test -d node_modules exits 1 at HEAD in a clean tree"])


if __name__ == "__main__":
    unittest.main()
