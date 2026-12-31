"""Tests for the spec format validator."""
from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.helpers import TOOLS

ANSWER = "- Unknown input: refused - the command exits 1."
PASSING = "\n".join([
    "# X", "",
    "User-visible change: no", "",
    "## 1. Intent", "",
    "Today the owner sees X. After this change the owner sees Y.", "",
    "## Added or changed numbers", "",
    "none", "",
    "## 2. Changes", "",
    "### 2.1 One", "",
    "- Class: c.",
    "- Point of control: p.",
    "- Residual: r.",
    ANSWER, "",
    "## 3. Out of scope", "",
    "- a.",
]) + "\n"

CHANGE = "User-visible change: no"
INTENT = "Today the owner sees X. After this change the owner sees Y."
V = "<value> - <reason> (source: measurement | judgement | document <URL>)"
FORMAT = '(format: "Numbers" in ~/.claude/practices/common.md)'
SETTING = """### max_upload_size
- Was: new
- Exact answer: the web framework has no upload limit
- Caused by: a user who uploads a file
- Controls: the size of one uploaded file
- Changed by: administrator
- Default: 20 MB - the largest usual file is 12 MB (source: measurement)
- Minimum: 1 MB - below it a one-page scan is refused (source: judgement)
- Maximum: 200 MB - above it the worker has no free memory (source: document https://platform.example/sizes)
- Shares: none
"""
CONSTANT = """### MAX_SEND_ATTEMPTS
- Was: new
- Exact answer: the mail client has no retry
- Caused by: an outside mail server that does not answer
- Controls: how many times one message is sent
- Changed by: nobody
- Value: 3 - a temporary refusal clears (source: judgement)
- Shares: none
"""
FORMS = (
    'write one of "- Unknown input: refused - <what the person sees>", '
    '"- Unknown input: limited - <the other place that limits the consequences, and what it still permits>", '
    '"- Unknown input: passes - <what this costs>", '
    '"- Unknown input: not applicable - <why the change reads and checks no input>"'
)


def with_numbers(body: str) -> str:
    return PASSING.replace(
        "## Added or changed numbers\n\nnone\n", f"## Added or changed numbers\n\n{body}\n")


def run_check(content):
    """Run the tool on a file with this content."""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "spec.md"
        path.write_text(content, encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, str(TOOLS / "spec-check.py"), str(path)],
            capture_output=True, text=True,
        )
    return proc.returncode, proc.stdout


class SpecCheckTest(unittest.TestCase):
    def test_one_failing_input_per_rule(self):
        rows = [
            (PASSING.replace(CHANGE + "\n", ""),
             'no line "User-visible change: yes" or "User-visible change: no"'),
            (PASSING.replace(INTENT, "Today the owner sees X, After this change the owner sees Y."),
             'the Intent section has no sentence that starts with "After this change"'),
            (PASSING.replace("### 2.1 One", "#### 2.1 One"), "the Changes section has no ### subsection"),
            (PASSING.replace("- Residual: r.\n", ""), '### 2.1 One: no line that starts with "- Residual:"'),
            (PASSING.replace("## Added or changed numbers\n\nnone\n\n", ""),
             'no "## Added or changed numbers" section; add it with the body "none" when the change adds or changes '
             'no number, else with one ### subsection per number ' + FORMAT),
            (PASSING.replace(ANSWER + "\n", ""),
             '### 2.1 One: no line that starts with "- Unknown input:"; ' + FORMS),
            (PASSING.replace(ANSWER, ANSWER + "\n" + ANSWER),
             '### 2.1 One: more than one line that starts with "- Unknown input:"; ' + FORMS),
            (PASSING.replace(ANSWER, "- Unknown input: refused, the command exits 2"),
             '### 2.1 One: "Unknown input: refused, the command exits 2" has none of the four forms; ' + FORMS),
            (PASSING.replace(ANSWER, "- Unknown input: passes - "),
             '### 2.1 One: "Unknown input: passes -" has none of the four forms; ' + FORMS),
        ]
        for content, line in rows:
            with self.subTest(line):
                self.assertEqual(run_check(content), (1, line + "\n"))

    def test_correct_specs_pass(self):
        maximum = ("Maximum: 200 MB - above it the worker has no free memory"
                   " (source: document https://platform.example/sizes)")
        nested_fence = "````md\n```\n## Added or changed numbers\n```\n````\n"
        rows = [
            ("no number", PASSING),
            ("a setting and a constant", with_numbers(SETTING + "\n" + CONSTANT)),
            ("no maximum by owner decision", with_numbers(SETTING.replace(maximum, "Maximum: none (owner decision)"))),
            ("a wrapped line", with_numbers(SETTING.replace("a one-page scan is", "a one-page scan\n  is"))),
            ("an example of the section in nested fences", with_numbers(SETTING + "\n" + nested_fence)),
            ("limited", PASSING.replace(ANSWER, "- Unknown input: limited - the sandbox stops the write;\n"
                                                "  a read stays possible.")),
            ("passes", PASSING.replace(ANSWER, "- Unknown input: passes - an unknown level is shown as text.")),
            ("not applicable", PASSING.replace(ANSWER, "- Unknown input: not applicable - the change is a text.")),
            ("an example of the line in a fence",
             PASSING.replace(ANSWER, ANSWER + "\n\n```\n- Unknown input: passes - x\n```")),
        ]
        for name, content in rows:
            with self.subTest(name):
                self.assertEqual(run_check(content), (0, ""))

    def test_numbers_section_refuses(self):
        maximum = "200 MB - above it the worker has no free memory (source: document https://platform.example/sizes)"
        rows = [
            (SETTING.replace("- Was: new\n", ""),
             '### max_upload_size: no line that starts with "- Was:"; '
             'write "Was: <the values before the change> | new"'),
            (SETTING.replace(" (source: measurement)", ""),
             '### max_upload_size: "Default: 20 MB - the largest usual file is 12 MB" has no source at its end; '
             f'write "Default: {V}"'),
            (CONSTANT.replace("- Shares: none", "- Default: 3 - usual (source: judgement)\n- Shares: none"),
             '### MAX_SEND_ATTEMPTS: "Default: 3 - usual (source: judgement)" is a line of a setting; '
             f'a constant (Changed by: nobody) has only "Value: {V}"'),
            (SETTING.replace(maximum, "none"),
             '### max_upload_size: "Maximum: none" has no owner decision; write "Maximum: none (owner decision)"'),
            ("The change adds no number.",
             f'the "## Added or changed numbers" section has no ### subsection and its body is not "none" {FORMAT}'),
        ]
        for body, line in rows:
            with self.subTest(line):
                self.assertEqual(run_check(with_numbers(body)), (1, line + "\n"))


if __name__ == "__main__":
    unittest.main()
