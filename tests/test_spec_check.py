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
    "## Added or changed numbers", "",
    "none", "",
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
TEMPLATES = {
    "Was": "<the values before the change> | new",
    "Exact answer": "<what was examined, and why it does not give the answer>",
    "Caused by": "<who or what can cause the state that the number stops> | none - <what the choice decides>",
    "Controls": "<what it protects or controls>",
    "Changed by": "nobody | administrator | user",
    "Value": V, "Default": V, "Minimum": V, "Maximum": V,
    "Shares": "<the other settings that use the same resource, and what happens when all are at their maximum> | none",
}


def with_numbers(body: str) -> str:
    return PASSING.replace(
        "## Added or changed numbers\n\nnone\n", f"## Added or changed numbers\n\n{body}\n")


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

    def test_numbers_section_accepts(self):
        wrapped = SETTING.replace(
            "- Minimum: 1 MB - below it a one-page scan is refused (source: judgement)",
            "- Minimum: 1 MB - below it a one-page scan\n  is refused (source: judgement)")
        fence = "```\n## Added or changed numbers\n### example\n- Was: new\n```\n"
        bodies = [
            SETTING, CONSTANT, SETTING + "\n" + CONSTANT,
            "The change adds one setting.\n\n" + SETTING,
            SETTING.replace("Was: new", "Was: default 8, minimum 1, maximum 64"),
            SETTING.replace("Changed by: administrator", "Changed by: user").replace(
                "Caused by: a user who uploads a file",
                "Caused by: none - a choice: how many rows a person sees"),
            SETTING.replace(
                "Maximum: 200 MB - above it the worker has no free memory"
                " (source: document https://platform.example/sizes)",
                "Maximum: none (owner decision)"),
            SETTING.replace(
                "Minimum: 1 MB - below it a one-page scan is refused (source: judgement)",
                "Minimum: -1 - below it the sort order is undefined (source: judgement)"),
            CONSTANT.replace(
                "Value: 3 - a temporary refusal clears (source: judgement)",
                "Value: x86-64 - the only machine type of the platform"
                " (source: document http://platform.example/cpu)"),
            SETTING.replace("sizes)", "sizes_(2026))"),
            wrapped,
            SETTING + "\n" + fence,
            "An example:\n\n    ### example\n    - Was: new\n\n" + SETTING,
        ]
        for body in bodies:
            with self.subTest(body=body):
                self.assertEqual(run_check(with_numbers(body)), (0, ""))
        numbered = PASSING.replace("## Added or changed numbers", "## 6. Added or changed numbers")
        self.assertEqual(run_check(numbered), (0, ""))

    def test_numbers_section_refuses(self):
        rows = [
            (SETTING.replace("- Was: new\n", ""),
             '### max_upload_size: no line that starts with "- Was:"; write "Was: <the values before the change> | new"'),
            (SETTING.replace("- Was: new", "- Was:"),
             '### max_upload_size: "Was:" has no text; write "Was: <the values before the change> | new"'),
            (SETTING.replace("- Default: 20 MB - the largest usual file is 12 MB (source: measurement)",
                             "- Default: 20 MB (a 12 MB scan)"),
             f'### max_upload_size: "Default: 20 MB (a 12 MB scan)" has no reason; write "Default: {V}"'),
            (SETTING.replace(" (source: measurement)", ""),
             f'### max_upload_size: "Default: 20 MB - the largest usual file is 12 MB" has no source at its end; write "Default: {V}"'),
            (SETTING.replace("(source: measurement)", "(source: measurement)."),
             f'### max_upload_size: "Default: 20 MB - the largest usual file is 12 MB (source: measurement)." has no source at its end; write "Default: {V}"'),
            (SETTING.replace("source: measurement", "source: experience"),
             f'### max_upload_size: "Default: 20 MB - the largest usual file is 12 MB (source: experience)" has an unknown source; write "Default: {V}"'),
            (SETTING.replace("document https://platform.example/sizes", "document"),
             f'### max_upload_size: "Maximum: 200 MB - above it the worker has no free memory (source: document)" has an unknown source; write "Maximum: {V}"'),
            (SETTING.replace("- Caused by: a user who uploads a file", "- Caused by: none"),
             '### max_upload_size: "Caused by: none" does not say what the choice decides; write "Caused by: none - <what the choice decides>"'),
            (SETTING.replace("- Changed by: administrator", "- Changed by: operator"),
             '### max_upload_size: "Changed by: operator" names nobody that the format knows; write "Changed by: nobody | administrator | user"'),
            (CONSTANT.replace("- Shares: none", "- Default: 3 - usual (source: judgement)\n- Shares: none"),
             f'### MAX_SEND_ATTEMPTS: "Default: 3 - usual (source: judgement)" is a line of a setting; a constant (Changed by: nobody) has only "Value: {V}"'),
            (SETTING.replace("- Shares: none", "- Value: 3 - usual (source: judgement)\n- Shares: none"),
             '### max_upload_size: "Value: 3 - usual (source: judgement)" is a line of a constant; a setting has "Default:", "Minimum:" and "Maximum:"'),
            ("The change adds no number.",
             f'the "## Added or changed numbers" section has no ### subsection and its body is not "none" {FORMAT}'),
            (SETTING + "- Maximum: 900 MB - more (source: judgement)\n",
             '### max_upload_size: more than one line that starts with "- Maximum:"; keep one'),
        ]
        for label in ("Exact answer", "Caused by", "Controls", "Changed by", "Default", "Minimum", "Maximum", "Shares"):
            lines = [x for x in SETTING.splitlines(keepends=True) if x.startswith(f"- {label}:")]
            rows.append((SETTING.replace(lines[0], ""),
                         f'### max_upload_size: no line that starts with "- {label}:"; write "{label}: {TEMPLATES[label]}"'))
        rows.append((CONSTANT.replace("- Value: 3 - a temporary refusal clears (source: judgement)\n", ""),
                     f'### MAX_SEND_ATTEMPTS: no line that starts with "- Value:"; write "Value: {V}"'))
        for label, old in (("Exact answer", "the web framework has no upload limit"),
                           ("Caused by", "a user who uploads a file"),
                           ("Default", "20 MB - the largest usual file is 12 MB (source: measurement)")):
            rows.append((SETTING.replace(f"- {label}: {old}", f"- {label}:"),
                         f'### max_upload_size: "{label}:" has no text; write "{label}: {TEMPLATES[label]}"'))
        for value in ("none", "none - big machines exist (source: judgement)"):
            rows.append((SETTING.replace(
                "200 MB - above it the worker has no free memory (source: document https://platform.example/sizes)",
                value),
                f'### max_upload_size: "Maximum: {value}" has no owner decision; write "Maximum: none (owner decision)"'))
        for body, line in rows:
            with self.subTest(line=line):
                self.assertEqual(run_check(with_numbers(body)), (1, line + "\n"))

    def test_numbers_section_fences_nest_and_mix(self):
        bad = CONSTANT.replace(" (source: judgement)", "")
        line = f'### MAX_SEND_ATTEMPTS: "Value: 3 - a temporary refusal clears" has no source at its end; write "Value: {V}"'
        hidden = [
            "````md\n```python\n# comment\n```\n````\n",
            "```\n~~~\n```\n",
            "```\nsome text\n``` text\n```\n",
            "~~~\n```\n~~~\n",
        ]
        for fence in hidden:
            with self.subTest(fence=fence):
                self.assertEqual(run_check(with_numbers(SETTING + "\n" + fence + "\n" + bad)),
                                 (1, line + "\n"))
                self.assertEqual(run_check(with_numbers(SETTING + "\n" + fence)), (0, ""))
        inline = "```x``` is inline code.\n\n"
        self.assertEqual(run_check(with_numbers(SETTING + "\n" + inline + bad)), (1, line + "\n"))
        nested = "````md\n```\n## Added or changed numbers\n```\n````\n"
        self.assertEqual(run_check(with_numbers(SETTING + "\n" + nested)), (0, ""))

    def test_numbers_section_is_required_once(self):
        section = "## Added or changed numbers\n\nnone\n\n"
        missing = 'no "## Added or changed numbers" section; add it with the body "none" when the change adds or changes no number, else with one ### subsection per number ' + FORMAT
        twice = 'more than one "## Added or changed numbers" section; keep one ' + FORMAT
        self.assertEqual(run_check(PASSING.replace(section, "")), (1, missing + "\n"))
        self.assertEqual(run_check(PASSING.replace(section, section * 2)), (1, twice + "\n"))


if __name__ == "__main__":
    unittest.main()
