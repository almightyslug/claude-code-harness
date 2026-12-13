"""Content of the practice files under claude/practices."""
from __future__ import annotations

import re
import unittest

from tests.helpers import REPO

PRACTICES = REPO / "claude" / "practices"
LIMITS = {"common.md": 380, "llm.md": 150, "python.md": 150, "typescript.md": 150, "rust.md": 150, "shell.md": 150}
COMMON_GROUPS = [
    "Blocking calls",
    "Concurrency",
    "Types and validation at the boundary",
    "Security (OWASP Top 10:2025)",
    "Data integrity",
    "Tenant isolation",
    "Resources and errors",
    "Memory",
    "Numbers",
    "Analyzer exceptions",
]
EXCEPTION_MARKERS = [
    "# noqa", "type: ignore[", "@ts-expect-error", "#[allow(",
    "shellcheck disable=", "audit-ci.jsonc", "[advisories] ignore",
]
OWASP_2025 = [
    "A01 Broken Access Control",
    "A02 Security Misconfiguration",
    "A03 Software Supply Chain Failures",
    "A04 Cryptographic Failures",
    "A05 Injection",
    "A06 Insecure Design",
    "A07 Authentication Failures",
    "A08 Software or Data Integrity Failures",
    "A09 Security Logging and Alerting Failures",
    "A10 Mishandling of Exceptional Conditions",
]
LANGUAGE_TERMS = {
    "python.md": ["PEP 8", "ruff", "mypy", "asyncio.to_thread"],
    "typescript.md": ["prettier", "typescript-eslint", "strict-type-checked", "tsc"],
    "rust.md": ["Rust Style Guide", "rustfmt", "clippy", "tokio::task::spawn_blocking"],
    "shell.md": ["Google Shell Style Guide", "shellcheck"],
}


def read(name: str) -> str:
    return (PRACTICES / name).read_text()


def prose_lines(text: str) -> list[str]:
    """The lines outside fenced code blocks."""
    out, fenced = [], False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
        elif not fenced:
            out.append(line)
    return out


def sections(text: str) -> dict[str, str]:
    found: dict[str, list[str]] = {}
    current = None
    fenced = False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
        if not fenced and line.startswith("## "):
            current = line[3:].strip()
            found[current] = []
        elif current is not None:
            found[current].append(line)
    return {k: "\n".join(v) for k, v in found.items()}


def headings(text: str) -> list[str]:
    return [l[3:].strip() for l in prose_lines(text) if l.startswith("## ")]


def example_pairs(text: str) -> tuple[int, int]:
    """Return the count of Bad: lines and of those that the next Bad:/Good: line pairs with Good:."""
    marks = [l.lstrip() for l in prose_lines(text) if l.lstrip().startswith(("Bad:", "Good:"))]
    bad = [i for i, m in enumerate(marks) if m.startswith("Bad:")]
    paired = [i for i in bad if i + 1 < len(marks) and marks[i + 1].startswith("Good:")]
    return len(bad), len(paired)


def numbered(body: str) -> list[int]:
    return [int(m.group(1)) for l in prose_lines(body) if (m := re.match(r"(\d+)\. ", l))]


class PracticesTest(unittest.TestCase):
    def test_files_fit_their_limits(self):
        for name, limit in LIMITS.items():
            with self.subTest(name=name):
                self.assertLessEqual(len(read(name).splitlines()), limit)

    def test_common_groups_in_order(self):
        common = read("common.md")
        self.assertEqual(headings(common), COMMON_GROUPS)
        exceptions = sections(common)["Analyzer exceptions"]
        for marker in EXCEPTION_MARKERS:
            with self.subTest(marker=marker):
                self.assertIn(marker, exceptions)

    def test_owasp_categories(self):
        common = read("common.md")
        for name in OWASP_2025:
            with self.subTest(name=name):
                self.assertIn(name, common)

    def test_numbered_rule_counts(self):
        groups = sections(read("common.md"))
        self.assertEqual(numbered(groups["Data integrity"]), [1, 2, 3, 4, 5, 6])
        self.assertEqual(numbered(groups["Tenant isolation"]), [1, 2, 3, 4, 5])

    def test_group_examples(self):
        common = read("common.md")
        groups = sections(common)
        for name, least in (("Data integrity", 6), ("Tenant isolation", 5)):
            with self.subTest(group=name):
                bad, paired = example_pairs(groups[name])
                self.assertGreaterEqual(bad, least)
                self.assertEqual(bad, paired)
        others = "\n".join(body for name, body in groups.items() if name not in ("Data integrity", "Tenant isolation"))
        bad, paired = example_pairs(others)
        self.assertGreaterEqual(paired, 4)
        self.assertEqual(bad, paired)

    def test_llm_categories(self):
        llm = read("llm.md")
        for n in range(1, 11):
            with self.subTest(n=n):
                self.assertIn(f"LLM{n:02d}:2026", llm)
                self.assertIn(f"ASI{n:02d}", llm)
        bad, paired = example_pairs(llm)
        self.assertGreaterEqual(paired, 1)
        self.assertEqual(bad, paired)

    def test_language_files(self):
        for name, terms in LANGUAGE_TERMS.items():
            text = read(name)
            with self.subTest(name=name):
                for term in terms:
                    self.assertIn(term, text)
                bad, paired = example_pairs(text)
                self.assertGreaterEqual(paired, 1)
                self.assertEqual(bad, paired)


if __name__ == "__main__":
    unittest.main()
