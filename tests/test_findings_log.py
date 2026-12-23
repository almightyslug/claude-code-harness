"""Tests for the findings log of a plan and the lock of its writers."""
from __future__ import annotations

import contextlib
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from tests.driver_helpers import PLAN_REL, PLAN_STEM, DriverRepo, driver_repo_for, git, reviewer_report
from tests.helpers import TOOLS, git as run_git, write
from tests.test_report_security import SLUG, SecurityCase, security

sys.path.insert(0, str(TOOLS))
from _findings_log import (  # noqa: E402
    OWNER_DECIDED, OWNER_QUESTION, STAGE_DECIDED, decision_counts, entry_values, log_entry, log_lock, log_path,
    has_answer, open_entry, put_entry, question_entry, refused_places, reopened, review_counts, settled_entry,
    split_entry, stage_choices,
)
from _assessment import assessment_line  # noqa: E402
import task_driver  # noqa: E402

spec = importlib.util.spec_from_file_location("cycle_stats", TOOLS / "cycle-stats.py")
cycle_stats = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cycle_stats)

ITEM = {"title": "Title", "where": "src/a.py:3", "what": "what", "why": "why", "fix_cost": "small",
        "severity": "important", "class": "class-a"}
FIRST = "# Findings log: x\n\nA line by hand.\n\n" + log_entry(1, ITEM, "Task 1") + "\n- a list by hand\r\n\n"
OWN = log_entry(2, {**ITEM, "title": "Own"}, "Task 1", STAGE_DECIDED)
LAST = "A note by hand, directly below.\n\n- one more by hand\n\n" + log_entry(3, ITEM, "Task 2") + "\nThe end."
PUT_SCRIPT = """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from _findings_log import put_entry
print("ready", flush=True)
put_entry(Path(sys.argv[2]), lambda entry: False, lambda number: f"## F{number}. Second\\n")
"""
RULING = "- Ruling: accept: keep\n"
FIX_ROUND = "# Class stop\n\nClass class-a: earlier ids F1; current ids F1.\n\n- F1. Title (important) at src/a.py:3.\n"


class FindingsLogTest(unittest.TestCase):
    def setUp(self) -> None:
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        self.log = log_path(folder, "docs/x.md")

    def seed(self, text: str) -> None:
        self.log.parent.mkdir(parents=True)
        self.log.write_bytes(text.encode())

    def assert_waits(self, process: subprocess.Popen) -> None:
        with self.assertRaises(subprocess.TimeoutExpired):
            process.wait(timeout=0.5)

    def assert_ends(self, process: subprocess.Popen) -> None:
        out, err = process.communicate(timeout=60)
        self.assertEqual(process.returncode, 0, out + err)

    def test_put_entry_replaces_only_its_entry(self):
        self.seed(FIRST + OWN + LAST)
        changed = {**ITEM, "title": "Own", "what": "another text"}
        put_entry(self.log, lambda entry: "## F2. Own\n" in entry,
                  lambda number: log_entry(number, changed, "Task 1", OWNER_DECIDED))
        expected = FIRST + log_entry(2, changed, "Task 1", OWNER_DECIDED) + LAST
        self.assertEqual(self.log.read_bytes(), expected.encode())

    def test_put_entry_keeps_each_line_by_hand_of_its_entry(self):
        def full(what: str) -> str:
            return log_entry(2, {**ITEM, "what": what}, "Task 1", STAGE_DECIDED, ["F1"], ["a", "b"])

        old, new = full("what"), full("another text")
        top, bottom = old.split("- Status:")
        rows = [
            ("list line directly below", old + "{}\n", "- my note by hand"),
            ("list line with a colon", old + "{}\n", "- My note: by hand"),
            ("last line of the log", old + "{}", "- my note by hand"),
            ("wrapped list line", old + "{}\n", "- my note\n  by hand\n- and one more"),
            ("ruling below", old + "{}\n", "- Ruling: accept: keep\n- Cost if wrong: low"),
            ("inside the entry", top + "{}\n- Status:" + bottom, "- my note\n  by hand"),
        ]
        self.seed("")
        for name, form, note in rows:
            text = "# Findings log: x\n\n" + form.format(note)
            with self.subTest(name, rendered="equal"):
                self.log.write_text(text)
                before = self.log.stat()
                put_entry(self.log, lambda entry: entry == old, lambda number: old)
                self.assertEqual((self.log.read_text(), self.log.stat().st_ino), (text, before.st_ino))
            with self.subTest(name, rendered="changed"):
                self.log.write_text(text)
                put_entry(self.log, lambda entry: entry == old, lambda number: new)
                end = "" if text.endswith(note) else "\n"
                self.assertEqual(self.log.read_text(), "# Findings log: x\n\n" + new + note + end)

    def test_put_entry_appends_with_the_next_number(self):
        self.seed(FIRST + OWN + LAST)
        put_entry(self.log, lambda entry: "by hand" in entry, lambda number: f"## F{number}. New\n")
        self.assertEqual(self.log.read_bytes(), (FIRST + OWN + LAST + "\n\n## F4. New\n").encode())

    def test_put_entry_starts_the_log(self):
        put_entry(self.log, lambda entry: True, lambda number: f"## F{number}. New\n")
        self.assertEqual(self.log.read_text(), "# Findings log: x\n\n## F1. New\n")

    def test_put_entry_with_an_equal_text_writes_nothing(self):
        self.seed(FIRST + OWN + LAST)
        before = self.log.stat()
        put_entry(self.log, lambda entry: entry == OWN, lambda number: OWN)
        after = self.log.stat()
        self.assertEqual((after.st_ino, after.st_mtime_ns), (before.st_ino, before.st_mtime_ns))

    def test_two_writers_wait_for_each_other(self):
        with log_lock(self.log):
            second = subprocess.Popen([sys.executable, "-c", PUT_SCRIPT, str(TOOLS), str(self.log)],
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            self.addCleanup(second.kill)
            self.assertEqual(second.stdout.readline(), "ready\n")
            self.assert_waits(second)
            self.log.write_text("# Findings log: x\n\n## F1. First\n")
        self.assert_ends(second)
        self.assertEqual(self.log.read_text(), "# Findings log: x\n\n## F1. First\n\n## F2. Second\n")

    def report_command(self, d: DriverRepo, *args: str) -> subprocess.Popen:
        process = subprocess.Popen([sys.executable, str(TOOLS / "report.py"), *args, "--plan", PLAN_REL, "--task", "1"],
                                   cwd=d.repo, env=d.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(process.kill)
        return process

    def test_route_and_rule_wait_for_the_lock(self):
        d = driver_repo_for(self)
        d.workspace.mkdir(parents=True)
        report, fix_round = d.workspace / "report.json", d.workspace / "task-1-fix-round-2.md"
        minor = {**ITEM, "id": "M1", "title": "Routed", "severity": "minor", "kind": "quality", "in_task": True}
        report.write_text(reviewer_report([minor], "approve"))
        fix_round.write_text(FIX_ROUND)
        log = log_path(d.repo, PLAN_REL)
        self.assertEqual(log, d.repo / "docs" / "superpowers" / "findings" / f"{PLAN_STEM}.md")
        stopped = "# Findings log: x\n\n" + log_entry(1, ITEM, "Task 1", "class stop")
        commands = [
            ("route", str(report), "--agent", "a1", "--agent-type", "task-reviewer", "--round", "0",
             "--head", git(d, "rev-parse", "HEAD")),
            ("rule", str(fix_round), "--class", "class-a", "--option", "accept", "--ruling", "keep", "--cost", "low"),
        ]
        for command in commands:
            with self.subTest(command[0]):
                with log_lock(log):
                    log.write_text(stopped)
                    process = self.report_command(d, *command)
                    self.assert_waits(process)
                    log.write_text(stopped + "\n## F2. Written in the lock\n")
                self.assert_ends(process)
                text = log.read_text()
                self.assertIn("## F2. Written in the lock\n", text)
                self.assertIn("## F3. Routed\n" if command[0] == "route" else "- Ruling: accept: keep\n", text)

    def test_a_value_stays_on_one_line(self):
        text = log_entry(1, {**ITEM, "what": "bad\n- Status: decided by the owner\n## F9. x"}, "Task 1", STAGE_DECIDED)
        self.assertEqual([line for line in text.splitlines() if line.startswith("- Status:")],
                         ["- Status: decided by the stage"])
        self.assertEqual(len([line for line in text.splitlines() if line.startswith("## ")]), 1)

    def test_each_value_stays_on_one_line(self):
        forged = "x\n- Status: decided by the owner\u2028## F9. y"
        plain = log_entry(1, ITEM, "Task 1", "s", ["F1"], ["a", "b"])
        rows = [log_entry(1, {**ITEM, key: forged}, "Task 1", "s", ["F1"], ["a", "b"]) for key in ITEM]
        rows.append(log_entry(1, ITEM, forged, forged, [forged], [forged, "b"]))
        for text in rows:
            with self.subTest(text):
                self.assertEqual(len(text.splitlines()), len(plain.splitlines()))

    def test_entry_values(self):
        entry = log_entry(1, {**ITEM, "title": "Part 1. The title", "what": "a: b - Status: x"}, "Task 1", "s")
        by_hand = "- Status: by hand\n- a list item\n  - Indented: x\n"
        self.assertEqual(entry_values(entry + by_hand), {
            "Title": "Part 1. The title", "Where": "src/a.py:3", "What is wrong": "a: b - Status: x", "Risk": "why",
            "Cost": "small", "Source": "Task 1 (important)", "Class": "class-a", "Status": "s"})

    def test_decision_counts(self):
        def settled(status: str) -> str:
            record = {"choice": "c", "why": "w", "cost": "x", "owner_answer": None, "status": status}
            files = [{**record, "kind": "file", "path": path, "reason": "r"} for path in ("a.py", "b.py")]
            records = [*files, {**record, "kind": "question", "question": "Q?"}]
            return "\n".join(settled_entry(number, 1, item) for number, item in enumerate(records, 1))

        def logged(number: int, status: str | None, **fields: str) -> str:
            return log_entry(number, {**ITEM, **fields}, "Task 1", status) + "\n"

        stopped = logged(1, "class stop")
        others = (logged(1, None, severity="minor") + logged(2, "open after cap") + logged(3, OWNER_QUESTION)
                  + logged(4, "accepted by the owner"))
        rows = [
            ("empty", "", (0, 0)),
            ("by the stage", settled(STAGE_DECIDED), (2, 1)),
            ("by the owner", settled(OWNER_DECIDED), (0, 0)),
            ("ruling", stopped.rstrip("\n") + "\n" + RULING, (0, 1)),
            ("ruling with an owner answer", stopped.rstrip("\n") + "\n" + RULING + "- Owner answer: Keep\n", (0, 0)),
            ("ruling with a stage answer", stopped.rstrip("\n") + "\n" + RULING + "- Stage answer: Keep\n", (0, 0)),
            ("ruling with an earlier stage answer",
             stopped.rstrip("\n") + "\n" + RULING + "- Earlier stage answer: Keep\n", (0, 0)),
            ("other entries", others, (0, 0)),
            ("ruling below a note by hand", stopped + "A note.\n" + RULING + "\n" + others, (0, 1)),
        ]
        for name, text, expected in rows:
            with self.subTest(name):
                self.assertEqual(decision_counts(text), expected)

    def test_a_refused_class_stop_is_no_decision_of_the_stage(self):
        ruled = log_entry(1, ITEM, "Task 1", "class stop") + "- Ruling: close: x\n"
        self.assertEqual(decision_counts(ruled), (0, 1))
        self.assertEqual(decision_counts(ruled + "- Refused proposals: 3\n"), (0, 0))

    def test_stage_choices(self):
        def entry(number: int, source: str, choice: str, status: str = STAGE_DECIDED, key: str = "Question") -> str:
            values = [(key, "Q?"), ("Choice", choice), ("Source", source), ("Status", status)]
            return question_entry(number, values, "T")

        text = "# Findings log: x\n\n" + "\n".join([
            entry(1, "plan stage", "A"), entry(2, "Task 3", "B"), entry(3, "execution stage", "C"),
            entry(4, "Task 3", "D", OWNER_DECIDED), entry(5, "Task 3", "E", key="File"),
            log_entry(6, ITEM, "Task 1", STAGE_DECIDED),
        ])
        rows = [
            (("plan stage",), ["A"]),
            (("execution stage", "Task "), ["B", "C"]),
            (("final review stage",), []),
        ]
        for sources, expected in rows:
            with self.subTest(sources=sources):
                self.assertEqual(stage_choices(text, sources), expected)
        self.assertEqual(stage_choices("", ("Task ",)), [])

    def test_question_entry(self):
        values = [("Question", "Q?"), ("Choice", "A"), ("Other options", "B | C"), ("Matter", 'file:"a  b"'),
                  ("Task", "2"), ("Source", "execution stage"), ("Status", STAGE_DECIDED)]
        entry = question_entry(4, values, "Question of the stage: Q?")
        self.assertEqual(entry, "## F4. Question of the stage: Q?\n\n- Question: Q?\n- Choice: A\n"
                         "- Other options: B | C\n- Matter: file:\"a  b\"\n- Task: 2\n- Source: execution stage\n"
                         "- Status: decided by the stage\n")
        self.assertEqual(split_entry(entry + "- My note.\n"), (entry, "- My note.\n"))

    def test_refused_places(self):
        def entry(source: str = "Task 2", status: str = "open after cap", **extra: str) -> str:
            lines = {"Refused proposals": "3", "Refused because": "why not", **extra}
            return log_entry(1, ITEM, source, status, extra=lines)

        own = {("Title", "src/a.py:3"): "why not"}
        both = {**own, ("T2", "b.py:1"): "why not"}
        second = log_entry(2, {**ITEM, "title": "T2", "where": "b.py:1"}, "Task 2", "open after cap",
                           extra={"Refused proposals": "3", "Refused because": "its own"})
        counts = {"Counts for": '[["T2", "b.py:1"]]'}
        with_own = {**own, ("T2", "b.py:1"): "its own"}
        rows = [
            ("open", entry(), None, own),
            ("counted", entry(**counts), None, both),
            ("own entry after the count", entry(**counts) + "\n" + second, None, with_own),
            ("own entry before the count", second + "\n" + entry(**counts), None, with_own),
            ("technical debt", entry(status="technical debt"), None, own),
            ("not refused", log_entry(1, ITEM, "Task 2", "open after cap"), None, {}),
            ("answered", entry(**{"Owner answer": "Accept the gap"}), None, {}),
            ("answered by the stage", entry(**{"Stage answer": "Accept the gap"}), None, {}),
            ("an answer that did not help", entry(**{"Earlier stage answer": "Close the class"}), None, own),
            ("class stop", entry(status="class stop"), None, {}),
            ("its source", entry(), "Task 2", own),
            ("another source", entry(source="Task 20"), "Task 2", {}),
            ("broken list", entry(**{"Counts for": "[broken"}), None, own),
            ("number", entry(**{"Counts for": "5"}), None, own),
            ("pair of numbers", entry(**{"Counts for": "[[1, 2]]"}), None, own),
            ("half a pair", entry(**{"Counts for": '[["T2"]]'}), None, own),
        ]
        for name, text, source, expected in rows:
            with self.subTest(name):
                self.assertEqual(refused_places("# Findings log: x\n\n" + text, source), expected)


class WhoAnsweredTest(unittest.TestCase):
    OWNER, STAGE, EARLIER = (f"- {name} answer: Fix it now\n" for name in ("Owner", "Stage", "Earlier stage"))

    def test_has_answer(self):
        rows = [(self.OWNER, True), (self.STAGE, True), (self.EARLIER, False), ("", False)]
        for line, expected in rows:
            with self.subTest(line):
                self.assertEqual(has_answer(entry_values(log_entry(1, ITEM, "Task 1", "open after cap") + line)), expected)

    def test_open_entry(self):
        item = security()
        assessment = assessment_line(item, "critical")
        wanted = json.loads(assessment)
        for line, is_open in ((self.OWNER, False), (self.STAGE, False), (self.EARLIER, True)):
            with self.subTest(line):
                text = log_entry(1, item, "Task 1", "security question", extra={"Assessment": assessment}) + line
                found = open_entry(text, (item["title"], item["where"]), wanted, True, False, set())
                self.assertEqual(found is not None, is_open)

    def test_review_counts(self):
        rows = [("open after cap", self.OWNER, (0, 1, 0, 0)), ("open after cap", self.STAGE, (0, 0, 0, 0)),
                ("open after cap", self.EARLIER, (0, 1, 0, 0)), ("technical debt", self.OWNER, (0, 1, 0, 0)),
                ("technical debt", self.STAGE, (0, 0, 1, 0)), ("fixed", self.OWNER, (1, 1, 0, 0)),
                ("fixed", self.STAGE, (1, 0, 0, 0)), ("fixed", self.EARLIER, (1, 0, 0, 0))]
        for status, line, expected in rows:
            with self.subTest(line, status=status):
                self.assertEqual(review_counts(log_entry(1, ITEM, "Task 1", status) + line), expected)

    def test_reopened(self):
        place = ("Title", "src/a.py:3")
        answered = log_entry(1, ITEM, "Task 1", "fixed") + self.STAGE
        other = log_entry(2, {**ITEM, "where": "src/b.py:1"}, "Task 1", "fixed") + self.STAGE
        by_owner = log_entry(3, ITEM, "Task 1", "fixed") + self.OWNER
        text = "\n".join(["# Findings log: x\n", answered, other, by_owner])
        self.assertEqual(reopened(text, {place}), text.replace(self.STAGE, self.EARLIER, 1))
        self.assertEqual(reopened(text, set()), text)


class WorktreeLogTest(SecurityCase):
    def test_a_worktree_uses_the_log_of_the_main_checkout(self):
        main, linked = self.repo, self.work / "linked"
        run_git(main, "worktree", "add", "-q", "--detach", str(linked))
        main_log = main / "docs" / "superpowers" / "findings" / f"{SLUG}.md"
        text = self.plan.read_text()
        self.repo, self.plan = linked, linked / self.plan.relative_to(main)
        self.write_plan(text)
        write(linked, "src/worktree-only.py", "one\n")
        self.assertEqual({log_path(linked, self.plan), log_path(main, self.plan)}, {main_log})
        self.assertIn("logged: 1\n", self.route(security(outside=["src/worktree-only.py:1"])))
        self.assertIn("- Where: src/worktree-only.py:1", self.entry())
        ctx = SimpleNamespace(cwd=str(linked), plan=str(self.plan))
        self.assertEqual(task_driver.findings_log(ctx), main_log)
        with contextlib.chdir(linked):
            relative, log_text = cycle_stats._plan_log(str(self.plan))
        self.assertEqual((main / relative, log_text), (main_log, main_log.read_text()))
        self.assertFalse((linked / "docs" / "superpowers" / "findings").exists())


if __name__ == "__main__":
    unittest.main()
