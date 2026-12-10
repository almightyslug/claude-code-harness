"""Tests for the start-up context budget tool."""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.helpers import REPO, TOOLS

TOOL = TOOLS / "context-budget.py"
LIMIT_FILE = REPO / "tests" / "context-budget.json"
ERROR_LAST_LINE = (
    "Shorten the text that grew. "
    "Only the owner can raise the limit in tests/context-budget.json."
)


def load_tool():
    spec = importlib.util.spec_from_file_location("context_budget", TOOL)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def make_claude(root: Path, subagent_script: str | None = None) -> Path:
    claude = root / "claude"
    write(claude / "CLAUDE.md", "@RULES.md\nhello\n")
    write(claude / "RULES.md", "rules text\n")
    write(
        claude / "skills" / "one" / "SKILL.md",
        "---\nname: one\ndescription: 'First skill'\n---\nbody\n",
    )
    write(
        claude / "agents" / "a.md",
        "---\nname: a\ndescription: >\n  Agent\n  text\ntools: Read\n---\nbody\n",
    )
    write(claude / "workflow" / "a.md", "aaaa\n")
    write(claude / "workflow" / "b.md", "bb\n")
    write(claude / "workflow" / "c.txt", "ignored text\n")
    write(
        claude / "hooks" / "harness_context.sh",
        "#!/usr/bin/env bash\ncat >/dev/null\nprintf 'session context'\n",
    )
    write(
        claude / "hooks" / "subagent_context.py",
        subagent_script
        if subagent_script is not None
        else "import sys\nsys.stdin.read()\nprint('agent context')\n",
    )
    return claude


def write_limit(path: Path, limit: int, stage_rules: int = 100000, **baseline: int) -> Path:
    base = {
        "rules": 0,
        "skills": 0,
        "agents": 0,
        "session_start": 0,
        "subagent_start": 0,
    }
    base.update(baseline)
    write(path, json.dumps({"limit": limit, "baseline": base, "stage_rules": stage_rules}))
    return path


def run_tool(claude: Path, limit_file: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(TOOL), str(claude), "--limit", str(limit_file)],
        capture_output=True,
        text=True,
    )


def fmt(number: int) -> str:
    return f"{number:,}".replace(",", " ")


def squash(text: str) -> str:
    return " ".join(text.split())


class ContextBudgetTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def test_under_limit(self):
        claude = make_claude(self.tmp)
        limit = write_limit(self.tmp / "limit.json", 10000)
        result = run_tool(claude, limit)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("Startup context:", result.stdout)
        self.assertIn("margin", result.stdout)

    def test_over_limit(self):
        claude = make_claude(self.tmp)
        limit = write_limit(self.tmp / "limit.json", 10)
        result = run_tool(claude, limit)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout.count("after cycle"), 5)
        self.assertEqual(result.stdout.strip().splitlines()[-1], ERROR_LAST_LINE)

    def test_over_limit_totals(self):
        claude = make_claude(self.tmp)
        parts = load_tool().measure(claude)
        total = sum(parts.values())
        limit = write_limit(self.tmp / "limit.json", total - 7)
        result = run_tool(claude, limit)
        self.assertEqual(result.returncode, 1)
        text = squash(result.stdout)
        self.assertIn(fmt(total), text)
        self.assertIn(fmt(total - 7), text)
        self.assertIn("over by 7 bytes", text)

    def test_missing_import_counts_nothing(self):
        claude = make_claude(self.tmp)
        write(claude / "CLAUDE.md", "@GONE.md\n")
        limit = write_limit(self.tmp / "limit.json", 10000)
        result = run_tool(claude, limit)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_missing_limit_file(self):
        claude = make_claude(self.tmp)
        result = run_tool(claude, self.tmp / "nolimit.json")
        self.assertEqual(result.returncode, 1)
        self.assertIn("nolimit.json", result.stdout + result.stderr)

    def test_empty_hook_part_fails(self):
        limit = write_limit(self.tmp / "limit.json", 10000)
        for script in ("pass\n", "import sys\nsys.exit(1)\n"):
            with self.subTest(script=script):
                claude = make_claude(self.tmp / script[:4], script)
                result = run_tool(claude, limit)
                self.assertEqual(result.returncode, 1)
                self.assertIn("subagent_start", result.stdout + result.stderr)

    def test_imports_are_recursive(self):
        claude = make_claude(self.tmp)
        write(claude / "CLAUDE.md", "@A.md\n")
        write(claude / "A.md", "aaaa\n@B.md\n")
        write(claude / "B.md", "bbbbbb\n")
        parts = load_tool().measure(claude)
        self.assertEqual(
            parts["rules"], len("@A.md\n") + len("aaaa\n@B.md\n") + len("bbbbbb\n")
        )

    def test_walk_starts_at_harness_md_without_claude_md(self):
        claude = make_claude(self.tmp)
        (claude / "CLAUDE.md").unlink()
        write(claude / "HARNESS.md", "@RULES.md\n")
        self.assertEqual(load_tool().measure(claude)["rules"], len("@RULES.md\n") + len("rules text\n"))

    def test_import_forms(self):
        cases = {
            "@A.md\n": True,
            "see @A.md here\n": True,
            "see @A.md.\n": True,
            "keep `@A.md` quoted\n": False,
            "```\n@A.md\n```\n": False,
            "mail a@A.md\n": False,
        }
        for index, (body, counted) in enumerate(cases.items()):
            with self.subTest(body=body):
                claude = make_claude(self.tmp / str(index))
                write(claude / "CLAUDE.md", body)
                write(claude / "A.md", "aaaa\n")
                expected = len(body) + (len("aaaa\n") if counted else 0)
                self.assertEqual(load_tool().measure(claude)["rules"], expected)

    def test_description_forms(self):
        claude = make_claude(self.tmp)
        parts = load_tool().measure(claude)
        self.assertEqual(parts["skills"], len("First skill"))
        self.assertEqual(parts["agents"], len("Agent text"))

    def test_stage_rules_size(self):
        claude = make_claude(self.tmp)
        self.assertEqual(load_tool().stage_rules_size(claude), 8)

    def test_stage_rules_under_limit(self):
        claude = make_claude(self.tmp)
        limit = write_limit(self.tmp / "limit.json", 10000, stage_rules=8)
        result = run_tool(claude, limit)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        lines = result.stdout.strip().splitlines()
        self.assertTrue(lines[0].startswith("Startup context:"))
        self.assertEqual(lines[-1], "Stage rules (workflow/): 8 bytes of 8.")

    def test_stage_rules_over_limit(self):
        claude = make_claude(self.tmp)
        limit = write_limit(self.tmp / "limit.json", 10000, stage_rules=5)
        result = run_tool(claude, limit)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(
            result.stdout.strip().splitlines()[-2:],
            [
                "Stage rules (workflow/): 8 bytes, limit 5 bytes, over by 3 bytes.",
                ERROR_LAST_LINE,
            ],
        )

    def test_both_over_limit(self):
        claude = make_claude(self.tmp)
        limit = write_limit(self.tmp / "limit.json", 10, stage_rules=5)
        result = run_tool(claude, limit)
        self.assertEqual(result.returncode, 1)
        lines = result.stdout.strip().splitlines()
        self.assertEqual(lines.count(ERROR_LAST_LINE), 1)
        self.assertEqual(lines[-1], ERROR_LAST_LINE)
        total = next(i for i, line in enumerate(lines) if line.startswith("Total:"))
        stage = next(i for i, line in enumerate(lines) if line.startswith("Stage rules"))
        self.assertGreater(stage, total)

    def test_limit_file_without_stage_rules(self):
        claude = make_claude(self.tmp)
        limit = write_limit(self.tmp / "limit.json", 10000)
        data = json.loads(limit.read_text(encoding="utf-8"))
        del data["stage_rules"]
        limit.write_text(json.dumps(data), encoding="utf-8")
        result = run_tool(claude, limit)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout.strip(), f"Error: missing stage_rules in {limit}")

    def test_repo_claude_dir_within_limit(self):
        result = run_tool(REPO / "claude", LIMIT_FILE)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("Stage rules (workflow/):", result.stdout)
        parts = load_tool().measure(REPO / "claude")
        self.assertGreater(parts["session_start"], 0)
        self.assertGreater(parts["subagent_start"], 0)


if __name__ == "__main__":
    unittest.main()
