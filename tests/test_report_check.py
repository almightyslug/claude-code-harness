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

    def check(self, report: dict | str, *extra: str, base: str | None = None):
        path = self.work / "report.json"
        path.write_text(report if isinstance(report, str) else json.dumps(report))
        env = {**os.environ, **GIT_ENV, "TMPDIR": str(self.tmp)}
        return subprocess.run(
            [sys.executable, str(TOOLS / "report.py"), "check", str(path), "--agent", AGENT,
             "--agent-type", "implementer", "--base", base or self.base, *extra],
            cwd=self.repo, env=env, capture_output=True, text=True, timeout=60)

    def defects(self, res: subprocess.CompletedProcess) -> list[str]:
        return [line for line in res.stdout.splitlines() if line.startswith("defect:")]

    def test_missing_fix_round_file_exits_2(self) -> None:
        res = self.check(self.report(), "--fix-round", str(self.work / "absent.md"))
        self.assertEqual(res.returncode, 2, res.stdout + res.stderr)
        self.assertIn("report.py: fix-round file", res.stderr)
        self.assertNotIn("Traceback", res.stderr)

    def test_clean_report_passes(self) -> None:
        res = self.check(self.report())
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(self.defects(res), [])

    def test_base_mismatch(self) -> None:
        res = self.check(self.report(base=self.head))
        self.assertEqual(res.returncode, 1)
        self.assertEqual(len(self.defects(res)), 1, res.stdout)

    def test_unknown_commit(self) -> None:
        res = self.check(self.report(commits=["0" * 40]))
        self.assertEqual(len(self.defects(res)), 1, res.stdout)

    def test_commit_outside_range(self) -> None:
        res = self.check(self.report(commits=[self.base]))
        self.assertEqual(len(self.defects(res)), 1, res.stdout)

    def test_files_changed_differs_from_diff(self) -> None:
        res = self.check(self.report(files_changed=["src/a.py"]))
        self.assertEqual(len(self.defects(res)), 1, res.stdout)

    def test_file_outside_task_list(self) -> None:
        (self.repo / "src" / "b.py").write_text("y = 2\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "more")
        head = self.git("rev-parse", "HEAD")
        res = self.check(
            self.report(commits=[self.head, head],
                        files_changed=["src/a.py", "src/b.py", "tests/test_a.py"]),
            "--plan", str(PLAN), "--task", "2")
        found = self.defects(res)
        self.assertEqual(len(found), 1, res.stdout)
        self.assertIn("src/b.py", found[0])

    def test_widened_path_is_in_the_task_file_list(self) -> None:
        for path in ("src/b.py", "tests/a b.py"):
            with self.subTest(path=path):
                self.git("reset", "-q", "--hard", self.head)
                (self.repo / path).write_text("y = 2\n")
                self.git("add", "-A")
                self.git("commit", "-q", "-m", "more")
                report = self.report(commits=[self.head, self.git("rev-parse", "HEAD")],
                                     files_changed=["src/a.py", "tests/test_a.py", path])
                task = ("--plan", str(PLAN), "--task", "2")
                self.assertEqual(self.defects(self.check(report, *task)),
                                 [f"defect: {path} is not in the task file list"])
                self.assertEqual(self.defects(self.check(report, *task, f"--widened={path}")), [])

    def test_folder_entry_permits_files_under_it(self) -> None:
        plan = self.work / "folder-plan.md"
        plan.write_text(PLAN.read_text().replace("- Create: `src/a.py:10-20`",
                                                 "- Create: `src/a.py:10-20`\n- Create: `tests/fixtures/dir/`\n- Create: `tests/fixtures/copy_check/`"))
        table = [
            ("tests/fixtures/dir/a.txt", False),
            ("tests/fixtures/dir/sub/b.txt", False),
            ("tests/fixtures/dir_other.py", True),
            ("src/a.py", False),
            ("tests/fixtures/copy_check/python/same_a.py.txt", False),
        ]
        for path, refused in table:
            with self.subTest(path=path):
                self.git("reset", "-q", "--hard", self.head)
                target = self.repo / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("z\n" if path != "src/a.py" else "x = 2\n")
                self.git("add", "-A")
                self.git("commit", "-q", "-m", "more")
                head = self.git("rev-parse", "HEAD")
                files = sorted({"src/a.py", "tests/test_a.py", path})
                res = self.check(self.report(commits=[self.head, head], files_changed=files),
                                 "--plan", str(plan), "--task", "2")
                found = [line for line in self.defects(res) if "task file list" in line]
                self.assertEqual(bool(found), refused, res.stdout)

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

    def test_test_name_added_passes(self) -> None:
        res = self.check(self.report())
        self.assertNotIn("warning:", res.stdout)

    def test_existing_test_changed_warns(self) -> None:
        tests = [{"id": "tests/test_a.py::test_old", "red": "r", "green": "g"}]
        res = self.check(self.report(tests=tests))
        self.assertEqual(res.returncode, 0, res.stdout)
        self.assertEqual(len([l for l in res.stdout.splitlines() if l.startswith("warning:")]), 1)

    def test_test_name_nowhere_is_defect(self) -> None:
        tests = [{"id": "tests/test_a.py::test_missing", "red": "r", "green": "g"}]
        res = self.check(self.report(tests=tests))
        self.assertEqual(len(self.defects(res)), 1, res.stdout)

    def test_pytest_class_and_param_id(self) -> None:
        with open(self.repo / "tests" / "test_a.py", "a") as handle:
            handle.write("\n\nclass TestA:\n    def test_param(self):\n        pass\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "class")
        head = self.git("rev-parse", "HEAD")
        tests = [{"id": "tests/test_a.py::TestA::test_param[1]", "red": "r", "green": "g"}]
        res = self.check(self.report(commits=[self.head, head], tests=tests))
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    def test_unittest_class_method_id(self) -> None:
        with open(self.repo / "tests" / "test_a.py", "a") as handle:
            handle.write("\n\nclass DocsTest:\n    def test_x(self):\n        pass\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "class")
        head = self.git("rev-parse", "HEAD")
        tests = [{"id": "tests/test_a.py::DocsTest.test_x", "red": "r", "green": "g"}]
        res = self.check(self.report(commits=[self.head, head], tests=tests))
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    def test_gate_defects_file_is_defect(self) -> None:
        gate = self.tmp / "report-gate"
        gate.mkdir()
        (gate / f"{AGENT}.defects").write_text("role must be implementer")
        res = self.check(self.report())
        self.assertEqual(res.returncode, 1)
        self.assertEqual(len(self.defects(res)), 1, res.stdout)

    def test_decisions_printed(self) -> None:
        decisions = [{"question": "Which store?", "topic": "other", "options": ["a", "b"], "where": "x.py:1"}]
        res = self.check(self.report(status="needs_decision", decisions_needed=decisions))
        self.assertIn("Decisions:", res.stdout)
        self.assertIn("Which store?", res.stdout)

    def test_structurally_invalid_report_prints_defects(self) -> None:
        res = self.check(self.report(tests=[{"red": "x"}], commits=None))
        self.assertEqual(res.returncode, 1)
        self.assertNotIn("Traceback", res.stderr)
        self.assertTrue(self.defects(res), res.stdout)

    def test_injection_in_escaped_key_is_defect(self) -> None:
        key = "".join("\\u%04x" % ord(c) for c in "<system-reminder>")
        res = self.check(json.dumps(self.report())[:-1] + ', "' + key + '": ""}')
        self.assertEqual(res.returncode, 1)
        self.assertIn("defect: injection marker: fake system markup", res.stdout)

    def test_deep_nesting_is_defect(self) -> None:
        res = self.check("[" * 200000)
        self.assertEqual(res.returncode, 1)
        self.assertNotIn("Traceback", res.stderr)
        self.assertTrue(self.defects(res), res.stdout)

    def test_deep_dict_nesting_is_defect(self) -> None:
        res = self.check('{"a": ' * 998 + '"<system-reminder>"' + "}" * 998)
        self.assertEqual(res.returncode, 1)
        self.assertNotIn("Traceback", res.stderr)
        self.assertIn("defect: injection marker: fake system markup", res.stdout)

    def test_non_string_items_print_defects(self) -> None:
        decision = [{"question": "q", "topic": "other", "options": [1], "where": "x:1"}]
        cases = {
            "files_changed": {"files_changed": [{"a": 1}]},
            "commit and test id": {"commits": [1],
                                   "tests": [{"id": 1, "red": "r", "green": "g"}]},
            "options": {"status": "needs_decision", "decisions_needed": decision},
            "nul in commit": {"commits": [self.head + "\x00"]},
            "nul in base": {"base": self.base + "\x00"},
        }
        for name, over in cases.items():
            with self.subTest(name=name):
                res = self.check(self.report(**over))
                self.assertEqual(res.returncode, 1, res.stdout)
                self.assertNotIn("Traceback", res.stderr)
                self.assertTrue(self.defects(res), res.stdout)

    def test_non_json_report_is_defect(self) -> None:
        path = self.work / "prose.txt"
        path.write_text("Changed: prose")
        env = {**os.environ, **GIT_ENV, "TMPDIR": str(self.tmp)}
        res = subprocess.run(
            [sys.executable, str(TOOLS / "report.py"), "check", str(path), "--agent", AGENT,
             "--agent-type", "implementer", "--base", self.base],
            cwd=self.repo, env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(res.returncode, 1)
        self.assertIn("defect: report must be one bare JSON object", res.stdout)

    def test_without_task_skips_file_list(self) -> None:
        res = self.check(self.report(), "--plan", str(PLAN), "--task", "1")
        self.assertEqual(len(self.defects(res)), 2, res.stdout)
        res = self.check(self.report())
        self.assertEqual(self.defects(res), [])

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
            ("failed check", "## F1. One\n\n- Class: failed check\n", []),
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

    def task(self, check_text: str = CHECK_A, command: str = "python3 tests/check_a.py",
             plan: str = RED_PLAN, test_path: str = "tests/check_a.py", named: bool = True) -> list[str]:
        """Commit the task, run check --red and return its output lines."""
        (self.repo / "src").mkdir()
        (self.repo / "src" / "a.py").write_text("x = 1\n")
        (self.repo / test_path).parent.mkdir(parents=True, exist_ok=True)
        (self.repo / test_path).write_text(check_text)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "task")
        head = self.git("rev-parse", "HEAD")
        plan_path = self.work / "plan.md"
        plan_path.write_text(plan.replace("{command}", command))
        report = {
            "role": "implementer", "status": "done", "base": self.base, "commits": [head],
            "files_changed": ["src/a.py", test_path],
            "tests": [{"id": test_path, "red": "ImportError", "green": "ok"}] if named else [],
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

    def test_plan_without_a_command_is_a_defect(self) -> None:
        plan = RED_PLAN.replace("Run: `{command}`\n", "")
        self.assertEqual(self.task(plan=plan), [
            "defect: the red check did not run: the task has no Run: line before an Expected: FAIL line"])

    def test_command_reads_only_the_base_code(self) -> None:
        lines = self.task(command="test -f src/a.py")
        self.assertEqual(lines, ["red: test -f src/a.py exited 1 at the base with the new tests"])

    def test_command_that_fails_at_head_too_is_a_defect(self) -> None:
        self.assertEqual(self.task(command="test -d node_modules"), [
            "defect: the red check did not run: test -d node_modules exits 1 at HEAD in a clean tree"])

    def test_test_file_found_by_its_path(self) -> None:
        always = "import sys\nsys.exit(0)\n"
        plan = RED_PLAN.replace("- Test: `tests/check_a.py`", "- Create: `tests/check_a.py`")
        self.assertEqual(self.task(check_text=always, plan=plan, named=False), [
            "defect: the failing-test command passes at the base with the new tests: python3 tests/check_a.py"])

    def test_no_test_file_is_a_defect(self) -> None:
        plan = RED_PLAN.replace("- Test: `tests/check_a.py`", "- Create: `checks/verify_a.py`")
        lines = self.task(plan=plan, test_path="checks/verify_a.py", command="python3 checks/verify_a.py",
                          named=False)
        self.assertEqual(lines, ["defect: the red check did not run: the task changes no test file"])

    def test_second_path_of_a_test_line(self) -> None:
        always = "import sys\nsys.exit(0)\n"
        plan = RED_PLAN.replace("- Test: `tests/check_a.py`", "- Test: `docs/x.md`, `checks/verify_a.py`")
        lines = self.task(check_text=always, plan=plan, test_path="checks/verify_a.py",
                          command="python3 checks/verify_a.py", named=False)
        self.assertEqual(lines, [
            "defect: the failing-test command passes at the base with the new tests: python3 checks/verify_a.py"])

    def test_copy_does_not_follow_a_symlink_of_the_base(self) -> None:
        outside = self.work / "outside.txt"
        outside.write_text("keep\n")
        (self.repo / "tests").mkdir()
        (self.repo / "tests" / "check_a.py").symlink_to(outside)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "link")
        self.base = self.git("rev-parse", "HEAD")
        (self.repo / "tests" / "check_a.py").unlink()
        (self.repo / "tests").rmdir()
        self.assertEqual(self.task(), ["red: python3 tests/check_a.py exited 1 at the base with the new tests"])
        self.assertEqual(outside.read_text(), "keep\n")

    def test_defect_lines_come_before_red_lines(self) -> None:
        plan = RED_PLAN.replace("Expected: FAIL with ImportError\n",
                                "Expected: FAIL with ImportError\n\nRun: `true`\nExpected: FAIL\n")
        lines = self.task(plan=plan)
        self.assertEqual(lines, [
            "defect: the failing-test command passes at the base with the new tests: true",
            "red: python3 tests/check_a.py exited 1 at the base with the new tests",
        ])


if __name__ == "__main__":
    unittest.main()
