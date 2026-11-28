"""Tests for .githooks/commit-msg, which requires a Conventional Commits type in the subject."""
from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.helpers import REPO

HOOK = REPO / ".githooks" / "commit-msg"

ACCEPTED = [
    "feat: print the longest chain of plan tasks",
    "fix(plan-check): stop on a self reference",
    "chore!: drop the old install path",
    "docs: state the Depends on rule\n\nBody text.\n",
    "refactor: split describeTask",
    "test: cover the tie rule",
    "perf: read the plan once",
    "build: pin node",
    "ci: run the suite on macOS",
    "style: wrap long lines",
    "revert: undo the graph line",
    "# Please enter the commit message\nfeat: skip comment lines\n",
    "\n\nfix: skip leading blank lines\n",
    "Merge branch 'main' into plan-task-graph",
    'Revert "feat: print the longest chain"',
    "fixup! feat: print the longest chain",
    "squash! fix: stop on a self reference",
]

REFUSED = [
    "Add the plan task graph",
    "feat add the plan task graph",
    "Feat: add the plan task graph",
    "feature: add the plan task graph",
    "feat:add the plan task graph",
    "feat: ",
    "fix(): empty scope",
    "",
    "# only a comment\n",
]


def run_hook(message: str) -> subprocess.CompletedProcess[str]:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "COMMIT_EDITMSG"
        path.write_text(message, encoding="utf-8")
        return subprocess.run([str(HOOK), str(path)], capture_output=True, text=True)


class CommitMsgHookTest(unittest.TestCase):
    def test_accepts_typed_subjects(self) -> None:
        for message in ACCEPTED:
            with self.subTest(message=message):
                res = run_hook(message)
                self.assertEqual(res.returncode, 0, res.stderr)

    def test_refuses_untyped_subjects(self) -> None:
        for message in REFUSED:
            with self.subTest(message=message):
                res = run_hook(message)
                self.assertEqual(res.returncode, 1)
                self.assertIn("feat, fix, docs", res.stderr)


if __name__ == "__main__":
    unittest.main()
