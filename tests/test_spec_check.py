"""Tests for the spec format validator."""
from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.helpers import TOOLS

PASSING = "\n".join([
    "# X", "",
    "User-visible change: no", "",
    "## 1. Intent", "",
    "Today the owner sees X. After this change the owner sees Y.", "",
    "## 2. Changes", "",
    "### 2.1 One", "",
    "- Class: c.",
    "- Point of control: p.",
    "- Residual: r.", "",
    "## 3. Out of scope", "",
    "- a.",
]) + "\n"

CHANGE = "User-visible change: no"
NO_CHANGE_LINE = 'no line "User-visible change: yes" or "User-visible change: no"'
INTENT = "Today the owner sees X. After this change the owner sees Y."


def run_check(content):
    """Run the tool on a file with this content; None names an absent file."""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "spec.md"
        if content is not None:
            path.write_text(content, encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, str(TOOLS / "spec-check.py"), str(path)],
            capture_output=True, text=True,
        )
    return proc.returncode, proc.stdout


class SpecCheckTest(unittest.TestCase):
    def test_passing_spec(self):
        self.assertEqual(run_check(PASSING), (0, ""))

    def test_one_failing_input_per_rule(self):
        rows = [
            ("", "the file is empty"),
            (None, "the file does not exist"),
            (PASSING.replace(CHANGE + "\n", ""), NO_CHANGE_LINE),
            (PASSING.replace(CHANGE, CHANGE + "\nUser-visible change: yes"),
             "more than one User-visible change line"),
            (PASSING.replace(CHANGE, "User-visible change: maybe"), NO_CHANGE_LINE),
            (PASSING.replace("## 1. Intent", "## 1. Aim"),
             "no ## section with Intent in its heading"),
            (PASSING.replace(INTENT, "The owner today sees X. After this change the owner sees Y."),
             'the Intent section has no sentence that starts with "Today"'),
            (PASSING.replace(INTENT, "Today the owner sees X, After this change the owner sees Y."),
             'the Intent section has no sentence that starts with "After this change"'),
            (PASSING.replace("## 2. Changes", "## 2. Work"),
             "no ## section with Changes in its heading"),
            (PASSING.replace("### 2.1 One", "#### 2.1 One"),
             "the Changes section has no ### subsection"),
            (PASSING.replace("- Class: c.\n", ""),
             '### 2.1 One: no line that starts with "- Class:"'),
            (PASSING.replace("- Point of control: p.\n", ""),
             '### 2.1 One: no line that starts with "- Point of control:"'),
            (PASSING.replace("- Residual: r.\n", ""),
             '### 2.1 One: no line that starts with "- Residual:"'),
            (PASSING + "\n### Out of scope\n",
             "more than one Out of scope heading"),
        ]
        for content, line in rows:
            with self.subTest(line=line):
                self.assertEqual(run_check(content), (1, line + "\n"))

    def test_sentence_start_forms(self):
        later = PASSING.replace(
            INTENT, "The owner waits.\n\nToday the owner sees X.\n\nAfter this change the owner sees Y.")
        self.assertEqual(run_check(later), (0, ""))
        broken = PASSING.replace(
            INTENT, "Today the owner sees X.\nAfter this change the owner sees Y.")
        self.assertEqual(run_check(broken), (0, ""))
        single = PASSING.replace("## 3. Out of scope", "#### Out of scope")
        self.assertEqual(run_check(single), (0, ""))


if __name__ == "__main__":
    unittest.main()
