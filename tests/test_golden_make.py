from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

from tests.golden_helpers import GOLDEN, ITEMS_TEXT, GoldenCase, load_golden

golden = load_golden()

PLAN = "docs/superpowers/plans/plan.md"
FIX_SUBJECT = "Fix the off-by-one in line 4 and drop the stray line 8"
HOST_SUBJECT = "Add other.py and its test"
TEST_COMMAND = "python3 -m unittest tests.test_tool -v"
MADE = ("Made {} in " + ITEMS_TEXT + ". Check its files, then run golden.py calibrate; "
        "the item is inactive until a calibration includes it.")
FILES = "- Create: `other.py`\n- Test: `tests/test_tool.py`\n"
STEP = f"Run: `{TEST_COMMAND}`\nExpected: FAIL with ImportError.\n"

REVIEW_PACKAGE = r'''#!/usr/bin/env bash
set -euo pipefail
dir=.
if [ "$1" = "-C" ]; then dir=$2; cd "$2"; shift 2; fi
plan=$1 base=$2 head=$3 out=$4
[ -f "$plan" ] || { echo "no such plan file: $plan" >&2; exit 2; }
{
  echo "## Commits"
  git -C "$dir" log --format='%h %s' "$base..$head"
  echo
  git -C "$dir" diff -U10 "$base" "$head"
} > "$out"
'''

TOOL = [f"line {n}" for n in range(1, 11)]
TOOL[3] = "line 4 off by one"
TOOL[7] = "stray line 8"


def plan_text(files=FILES, step=STEP):
    return (f"# Plan\n\n### Task 1: Add other.py\n\n**Model:** opus\n\n**Files:**\n{files}\n"
            f"- [ ] **Step 1: Write the failing test**\n\n{step}\n### Task 2: Something else\n\nText.\n")


class MakeTest(GoldenCase):
    def setUp(self):
        super().setUp()
        self.write_settings()
        self.repo = Path(os.path.realpath(self.tmp)) / "repo"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        for key, value in (("user.name", "t"), ("user.email", "t@example.com"), ("commit.gpgsign", "false")):
            self.git("config", key, value)
        self.c0 = self.commit({"tool.py": "\n".join(TOOL) + "\n"}, "Add tool.py")
        fixed = list(TOOL)
        fixed[3] = "line 4"
        del fixed[7]
        self.f = self.commit({"tool.py": "\n".join(fixed) + "\n"}, FIX_SUBJECT)
        self.t = self.commit({"other.py": "VALUE = 1\n", "tests/test_tool.py": "import other\n"}, HOST_SUBJECT)
        self.final_test = "import other\nassert other.VALUE == 1\n"
        self.l = self.commit({"tests/test_tool.py": self.final_test}, "Check the value of other.py")
        self.write_plan(plan_text())
        scripts = self.tmp / "sdd"
        scripts.mkdir()
        (scripts / "sdd-workspace").write_text("#!/usr/bin/env bash\n", encoding="utf-8")
        (scripts / "review-package").write_text(REVIEW_PACKAGE, encoding="utf-8")
        os.environ["SDD_WORKSPACE_SCRIPT"] = str(scripts / "sdd-workspace")

    def git(self, *argv, cwd=None):
        return subprocess.run(["git", *argv], cwd=cwd or self.repo, check=True, capture_output=True,
                              text=True).stdout.strip()

    def commit(self, files, subject):
        for relative, text in files.items():
            path = self.repo / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        self.git("add", *files)
        self.git("commit", "-q", "-m", subject)
        return self.git("rev-parse", "HEAD")

    def side_commit(self, files, subject):
        self.git("checkout", "-q", "--detach", self.t)
        sha = self.commit(files, subject)
        self.git("checkout", "-q", "main")
        return sha

    def write_plan(self, text):
        path = self.repo / PLAN
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def write_reports(self, reports):
        folder = self.repo / ".superpowers" / "sdd" / "plan"
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True)
        for name, data in reports.items():
            (folder / name).write_text(json.dumps(data), encoding="utf-8")

    def make(self, *argv):
        return subprocess.run([sys.executable, str(GOLDEN), "make", *argv], cwd=self.repo, capture_output=True,
                              text=True, env=dict(os.environ), timeout=120)

    def worktrees(self):
        return [line for line in self.git("worktree", "list", "--porcelain").splitlines()
                if line.startswith("worktree ")]

    def assert_refused(self, result, reason, folder):
        self.assertEqual(result.stdout, f"Not made: {reason}. Pick another task.\n", result.stderr)
        self.assertEqual(result.returncode, 1)
        self.assertFalse(folder.exists())

    def test_truth_ranges(self):
        diff = ("diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n"
                "@@ -4 +4 @@\n-a\n+b\n@@ -7,0 +8,2 @@\n+c\n+d\n@@ -10,2 +11,0 @@\n-e\n-f\n")
        self.assertEqual(golden.truth_ranges(diff), [
            {"file": "x.py", "lines": [4, 4]}, {"file": "x.py", "lines": [8, 9]},
            {"file": "x.py", "lines": [11, 11]}])

    def test_make_seeded_reviewer(self):
        head_before = self.git("rev-parse", "HEAD")
        result = self.make("reviewer", "--fix", self.f, "--host", f"{self.f}..{self.t}", "--plan", PLAN,
                           "--task", "1")
        self.assertEqual(result.stdout.strip(), MADE.format("reviewer/r01"), result.stderr)
        self.assertEqual(result.returncode, 0)
        item = self.items / "reviewer" / "r01"
        truth = json.loads((item / "truth.json").read_text(encoding="utf-8"))
        self.assertEqual(truth, {"verdict": "changes_requested", "source": str(self.repo), "findings": [
            {"file": "tool.py", "lines": [4, 4]}, {"file": "tool.py", "lines": [8, 8]}]})
        package = (item / "package.diff").read_text(encoding="utf-8")
        self.assertIn("+line 4 off by one", package)
        self.assertIn("+stray line 8", package)
        commits = package.split("## Commits\n")[1].split("\n\n")[0].splitlines()
        self.assertEqual(len(commits), 1)
        self.assertTrue(commits[0].endswith(HOST_SUBJECT))
        self.assertNotIn("Revert", package)
        self.assertNotIn(FIX_SUBJECT, package)
        plan = (self.repo / PLAN).read_text(encoding="utf-8")
        self.assertEqual((item / "brief.md").read_text(encoding="utf-8"), golden.task_driver.task_block(plan, 1))
        self.assertEqual(len(self.worktrees()), 1)
        self.assertEqual(self.git("rev-parse", "HEAD"), head_before)
        self.assertEqual(self.git("symbolic-ref", "HEAD"), "refs/heads/main")
        self.assertEqual(list((self.tmp / "tmpdir").iterdir()), [])

    def test_make_seeded_refusals(self):
        conflict = self.side_commit({"tool.py": "\n".join(TOOL[:3] + ["line 4 rewritten"] + TOOL[4:]) + "\n"},
                                    "Rewrite line 4")
        undone = self.side_commit({"tool.py": "\n".join(TOOL) + "\n"}, "Restore tool.py")
        rows = [
            ("conflict", self.f, f"{self.t}..{conflict}", f"the revert of {self.f} conflicts with {conflict}"),
            ("fix in range", self.f, f"{self.c0}..{self.t}", f"{self.f} is inside {self.c0}..{self.t}"),
            ("empty revert", self.f, f"{self.t}..{undone}", f"the revert of {self.f} changes nothing on {undone}"),
        ]
        for name, fix, host, reason in rows:
            with self.subTest(name):
                result = self.make("reviewer", "--fix", fix, "--host", host, "--plan", PLAN, "--task", "1")
                self.assert_refused(result, reason, self.items / "reviewer" / "r01")
                self.assertEqual(len(self.worktrees()), 1)
                self.assertFalse(Path(self.git("rev-parse", "--git-path", "REVERT_HEAD")).exists())
                self.assertFalse(Path(self.git("rev-parse", "--git-path", "sequencer")).exists())
                self.assertEqual(list((self.tmp / "tmpdir").iterdir()), [])

    def test_make_clean_reviewer(self):
        for name in ("r01", "r02"):
            result = self.make("reviewer", "--clean", f"{self.f}..{self.t}", "--plan", PLAN, "--task", "1")
            self.assertEqual(result.stdout.strip(), MADE.format(f"reviewer/{name}"), result.stderr)
        truth = json.loads((self.items / "reviewer" / "r01" / "truth.json").read_text(encoding="utf-8"))
        self.assertEqual(truth, {"verdict": "approve", "findings": [], "source": str(self.repo)})
        package = (self.items / "reviewer" / "r01" / "package.diff").read_text(encoding="utf-8")
        self.assertIn("+VALUE = 1", package)

    def test_make_implementer(self):
        self.write_reports({"task-1-report.json": {"base": self.f[:7], "commits": [self.t]},
                            "task-1-fix-1-report.json": {"commits": [self.l]}})
        result = self.make("implementer", "--plan", PLAN, "--task", "1", "--repo", str(self.repo))
        self.assertEqual(result.stdout.strip(), MADE.format("implementer/i01"), result.stderr)
        item = self.items / "implementer" / "i01"
        self.assertEqual(json.loads((item / "item.json").read_text(encoding="utf-8")),
                         {"base": self.f, "test": TEST_COMMAND, "source": str(self.repo)})
        self.assertEqual((item / "hidden" / "tests" / "test_tool.py").read_text(encoding="utf-8"), self.final_test)
        plan = (self.repo / PLAN).read_text(encoding="utf-8")
        self.assertEqual((item / "brief.md").read_text(encoding="utf-8"), golden.task_driver.task_block(plan, 1))
        heads = self.git("bundle", "list-heads", str(item / "repo.bundle")).splitlines()
        self.assertEqual([line.split()[0] for line in heads], [self.f])
        clone = self.tmp / "clone"
        self.git("clone", "-q", str(item / "repo.bundle"), str(clone), cwd=self.tmp)
        self.git("checkout", "-q", "--detach", self.f, cwd=clone)
        self.assertEqual(self.git("branch", "--list", "golden-base-*"), "")
        self.assertIsNone(golden.item_defect(golden.Item("implementer", "i01", item)))

    def test_make_implementer_refusals(self):
        reports = {"task-1-report.json": {"base": self.f, "commits": [self.t]}}
        claude_md = self.side_commit({"docs/CLAUDE.md": "rules\n"}, "Add rules")
        rows = [  # (name, plan, reports, task, reason)
            ("no task", plan_text(), reports, "9", "plan has no task 9"),
            ("no failing step", plan_text(step=f"Run: `{TEST_COMMAND}`\nExpected: PASS\n"), reports, "1",
             "task 1 has no failing test step"),
            ("no report", plan_text(), {}, "1", "no task report for task 1 in .superpowers/sdd/plan/"),
            ("live config path", plan_text(files=FILES + "- Modify: `~/.claude/tools/x.py`\n"), reports, "1",
             "task 1 changes CLAUDE.md or a path under .claude/"),
            ("claude md", plan_text(), {"task-1-report.json": {"base": self.f, "commits": [claude_md]}}, "1",
             "task 1 changes CLAUDE.md or a path under .claude/"),
        ]
        for name, plan, row_reports, task, reason in rows:
            with self.subTest(name):
                self.write_plan(plan)
                self.write_reports(row_reports)
                result = self.make("implementer", "--plan", PLAN, "--task", task, "--repo", str(self.repo))
                self.assert_refused(result, reason, self.items / "implementer" / "i01")


if __name__ == "__main__":
    unittest.main()
