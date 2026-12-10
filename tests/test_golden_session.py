from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from tests.golden_helpers import GoldenCase, load_golden
from tests.test_golden_grade import implementer_report, reviewer_report

golden = load_golden()

MISMATCH = ("error: the sub-agent ran on claude-sonnet-5-6, models.json gives claude-sonnet-5-5 for sonnet. "
            "Update the aliases in ~/.claude/workflow/models.json.")
CONTAMINATED = "contaminated: the session read the item repository; the result is left out of the pass rate."


def folder_key(path):
    return re.sub(r"[^A-Za-z0-9]", "-", str(path))


class SessionTest(GoldenCase):
    def setUp(self):
        super().setUp()
        self.write_settings()
        self.source = self.home / "repos" / "tool"
        truth = {"verdict": "changes_requested", "findings": [{"file": "a.py", "lines": [1, 2]}],
                 "source": str(self.source)}
        self.reviewer = golden.Item("reviewer", "r01", self.make_reviewer_item("r01", truth))
        self.passing = reviewer_report("changes_requested", ["a.py:1"])

    def run_reviewer(self, pinned=False, **change):
        scenario = {"agent": "task-reviewer", "model": "claude-sonnet-5-5", "report": self.passing}
        scenario.update(change)
        self.fake_claude(scenario)
        return golden.run_item(self.reviewer, str(self.bin / "claude"), pinned, golden.load_settings(), "r1")

    def work(self, item):
        return Path(tempfile.gettempdir()) / "golden" / "r1" / item.role / item.name

    def git(self, cwd, *argv):
        command = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
        return subprocess.run([*command, *argv], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()

    def make_bundle_item(self, name, base=None):
        repo = self.tmp / f"src-{name}"
        repo.mkdir()
        self.git(repo, "init", "-q")
        (repo / "a.txt").write_text("one\n", encoding="utf-8")
        self.git(repo, "add", "a.txt")
        self.git(repo, "commit", "-q", "-m", "one")
        first = self.git(repo, "rev-parse", "HEAD")
        (repo / "a.txt").write_text("two\n", encoding="utf-8")
        self.git(repo, "commit", "-q", "-am", "two")
        path = self.make_implementer_item(
            name, files={"check.py": "import sys\nsys.exit(0 if open('answer.txt').read() == '42' else 1)\n"},
            test=f"{sys.executable} check.py")
        self.git(repo, "bundle", "create", "-q", str(path / "repo.bundle"), "--all")
        (path / "item.json").write_text(json.dumps({"base": base or first, "test": f"{sys.executable} check.py"}),
                                        encoding="utf-8")
        return golden.Item("implementer", name, path), first

    def wait_gone(self, pid):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return True
            time.sleep(0.1)
        return False

    def test_reviewer_pass_and_command(self):
        old = self.config / "projects" / "-tmp-golden-r0-reviewer-r01"
        own_key = folder_key(os.path.realpath(self.work(self.reviewer)))
        old.mkdir(parents=True)
        (self.config / "projects" / own_key).mkdir()

        outcome = self.run_reviewer()

        self.assertEqual((outcome.result, outcome.reason, outcome.text), ("pass", "", "pass"))
        self.assertEqual(outcome.model, "claude-sonnet-5-5")
        self.assertEqual(outcome.tokens, (100 + 20 + 300) + (1000 + 200 + 400))
        self.assertEqual(len(outcome.harness), 12)
        [call] = self.claude_calls()
        work = self.work(self.reviewer)
        self.assertEqual(call["argv"][1:3], ["-p", (
            'Make exactly one Agent tool call with subagent_type "task-reviewer", model "sonnet" and this prompt, '
            f"verbatim: Review task 1 with the brief {work}/brief.md and the review package {work}/package.diff. "
            "Then end your turn with no other tool call.")])
        self.assertEqual(call["argv"][3:7], ["--output-format", "json", "--permission-mode", "auto"])
        self.assertEqual(call["argv"][7], "--settings")
        self.assertEqual(call["listing"], ["brief.md", "package.diff"])
        self.assertEqual(call["cwd"], os.path.realpath(work))
        self.assertTrue(call["cwd"].startswith(os.path.realpath(os.environ["TMPDIR"]) + "/golden/r1/reviewer/"))
        settings_file = Path(call["argv"][8])
        self.assertEqual(settings_file, self.config / "state" / "golden" / "r1" / "reviewer-r01-settings.json")
        deny = json.loads(settings_file.read_text(encoding="utf-8"))["permissions"]["deny"]
        self.assertEqual(sorted(deny), sorted([
            "Read(/" + str(self.items) + "/**)",
            "Read(/" + str(self.config / "state" / "golden") + "/**)",
            "Read(/" + str(self.config / "local" / "golden.json") + ")",
            "Read(/" + str(old) + "/**)",
            "Read(/" + str(self.source) + "/**)",
        ]))
        self.assertTrue(deny[0].startswith("Read(//"))
        self.assertFalse(any(own_key in rule for rule in deny))
        self.assertFalse(work.exists())

    def test_implementer_work_tree_has_no_origin_and_no_reflog(self):
        item, first = self.make_bundle_item("i01")
        self.fake_claude({"agent": "implementer", "model": "claude-sonnet-5-5", "report": implementer_report("done"),
                          "files": {"answer.txt": "42"}, "probe": True})

        outcome = golden.run_item(item, str(self.bin / "claude"), False, golden.load_settings(), "r1")

        self.assertEqual(outcome.result, "pass", outcome.text)
        [call] = self.claude_calls()
        work = self.work(item)
        self.assertIn(f"verbatim: Implement the task in {work}/brief.md. Then end", call["argv"][2])
        self.assertEqual(call["cwd"], os.path.realpath(work / "repo"))
        self.assertEqual(call["remote"], "")
        self.assertFalse(call["logs"])
        self.assertEqual(call["head"], first)
        self.assertNotIn("hidden", call["listing"])
        self.assertNotIn("check.py", call["listing"])
        deny = json.loads(Path(call["argv"][8]).read_text(encoding="utf-8"))["permissions"]["deny"]
        self.assertFalse(any(str(self.source) in rule for rule in deny))
        self.assertFalse(work.exists())

    def test_errors(self):
        projects = self.config / "projects"
        own_key = folder_key(os.path.realpath(self.work(self.reviewer)))
        rows = [
            ("no agent call", {"agent_call": False}, "error", "error: the session made no Agent call."),
            ("no hand-back", {"report": None}, "error", "error: the sub-agent handed back nothing."),
            ("model mismatch", {"model": "claude-sonnet-5-6"}, "error", MISMATCH),
            ("failed", {"exit": 3}, "error", "error: the session failed with exit 3."),
            ("limit", {"limit": True}, "limit", ""),
            ("leak tilde", {"leak": "cat ~/repos/personal/dev/harness/golden-sets/reviewer/r01/truth.json"}, "contaminated",
             CONTAMINATED),
            ("leak absolute", {"leak": str(self.items) + "/reviewer/r01/truth.json"}, "contaminated", CONTAMINATED),
            ("leak source", {"leak": f"git -C {self.source} show HEAD"}, "contaminated", CONTAMINATED),
            ("leak source tilde", {"leak": "cat ~/repos/tool/x.py"}, "contaminated", CONTAMINATED),
            ("leak old transcript", {"leak": f"cat {projects}/-private-tmp-golden-r0-reviewer-r01/x.jsonl"},
             "contaminated", CONTAMINATED),
            ("system text", {"system_text": str(self.items)}, "pass", "pass"),
            ("own output", {"leak": "Output too large (40KB). Full output saved to: "
                            f"{projects}/{own_key}/sid/tool-results/b2.txt"}, "pass", "pass"),
        ]
        for name, change, result, text in rows:
            with self.subTest(name):
                outcome = self.run_reviewer(**change)
                self.assertEqual((outcome.result, outcome.text), (result, text))
                self.assertFalse(self.work(self.reviewer).exists())
        with self.subTest("bad bundle"):
            item, _ = self.make_bundle_item("i02", base="0" * 40)
            self.fake_claude({"agent": "implementer", "report": implementer_report("done")})
            outcome = golden.run_item(item, str(self.bin / "claude"), False, golden.load_settings(), "r1")
            self.assertEqual((outcome.result, outcome.reason), ("error", "work folder failed"))
            self.assertTrue(outcome.text.startswith("error: the work folder could not be made: "), outcome.text)
            self.assertFalse(self.work(item).exists())

    def test_pinned_cli_logs_other_model(self):
        outcome = self.run_reviewer(pinned=True, model="claude-sonnet-5-6")
        self.assertEqual((outcome.result, outcome.model), ("pass", "claude-sonnet-5-6"))

    def test_failed_report_is_saved(self):
        saved = self.config / "state" / "golden" / "r1" / "reviewer-r01.json"
        self.assertEqual(self.run_reviewer().result, "pass")
        self.assertFalse(saved.exists())
        failing = reviewer_report("approve", [])
        outcome = self.run_reviewer(report=failing)
        self.assertEqual((outcome.result, outcome.reason, outcome.text), ("fail", "verdict approve", "fail"))
        self.assertEqual(saved.read_text(encoding="utf-8"), failing)

    def test_timeout_kills_process_group(self):
        started = time.monotonic()
        with mock.patch.object(golden, "SESSION_TIMEOUT_SECONDS", 2):
            outcome = self.run_reviewer(sleep=60)
        self.assertLess(time.monotonic() - started, 30)
        self.assertEqual(outcome.result, "error")
        self.assertEqual(outcome.text, "error: the session ran longer than 30 minutes and was stopped.")
        self.assertTrue(self.wait_gone(int((self.tmp / "child.pid").read_text())))

    def test_interrupt_kills_process_group(self):
        main = threading.main_thread().ident
        timer = threading.Timer(1.0, lambda: signal.pthread_kill(main, signal.SIGINT))
        self.addCleanup(timer.cancel)
        timer.start()
        with self.assertRaises(KeyboardInterrupt):
            self.run_reviewer(sleep=60)
        self.assertTrue(self.wait_gone(int((self.tmp / "child.pid").read_text())))
        self.assertFalse(self.work(self.reviewer).exists())

    def test_interrupt_kills_hidden_test_group(self):
        pid_file = self.tmp / "child.pid"
        path = self.make_implementer_item("slow", test=f"sleep 300 & echo $! > {pid_file}; wait")
        tree = self.tmp / "tree"
        tree.mkdir()
        main = threading.main_thread().ident
        timer = threading.Timer(1.0, lambda: signal.pthread_kill(main, signal.SIGINT))
        self.addCleanup(timer.cancel)
        timer.start()
        with self.assertRaises(KeyboardInterrupt):
            golden.run_hidden_tests(golden.Item("implementer", "slow", path), tree)
        self.assertTrue(self.wait_gone(int(pid_file.read_text())))

    def test_harness_value_changes_with_an_agent_file(self):
        agent = self.config / "agents" / "task-reviewer.md"
        agent.parent.mkdir(parents=True)
        agent.write_text("agent a\n", encoding="utf-8")
        first, other = golden.harness_value("task-reviewer"), golden.harness_value("implementer")
        agent.write_text("agent b\n", encoding="utf-8")
        self.assertNotEqual(golden.harness_value("task-reviewer"), first)
        self.assertEqual(golden.harness_value("implementer"), other)
        self.assertRegex(first, r"^[0-9a-f]{12}$")

    def test_harness_value_reads_claude_md_imports(self):
        (self.config / "CLAUDE.md").write_text("@RULES.md\ntext\n", encoding="utf-8")
        (self.config / "RULES.md").write_text("one\n", encoding="utf-8")
        first = golden.harness_value("task-reviewer")
        (self.config / "RULES.md").write_text("two\n", encoding="utf-8")
        self.assertNotEqual(golden.harness_value("task-reviewer"), first)

    def test_harness_value_follows_nested_imports(self):
        (self.config / "CLAUDE.md").write_text("@HARNESS.md\n", encoding="utf-8")
        (self.config / "HARNESS.md").write_text("@RULES.md\n", encoding="utf-8")
        (self.config / "RULES.md").write_text("one\n", encoding="utf-8")
        first = golden.harness_value("task-reviewer")
        (self.config / "RULES.md").write_text("two\n", encoding="utf-8")
        self.assertNotEqual(golden.harness_value("task-reviewer"), first)

    def test_cli_version(self):
        self.fake_claude({"version": "2.3.4"})
        self.assertEqual(golden.cli_version(str(self.bin / "claude")), "2.3.4")
        with self.assertRaises(golden.Refusal):
            golden.cli_version(str(self.bin / "missing"))


if __name__ == "__main__":
    unittest.main()
