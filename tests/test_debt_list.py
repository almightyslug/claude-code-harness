"""report.py record-debt: the local list of technical debt."""
from __future__ import annotations

import re
import subprocess
import sys
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from tests.helpers import TOOLS, git, write
from tests.test_report_route import finding
from tests.test_report_security import CONTROL, DEBT, SecurityCase, security

sys.path.insert(0, str(TOOLS))
import report as report_tool  # noqa: E402
from _assessment import assessment_line  # noqa: E402
from _findings_log import log_entry, log_lock  # noqa: E402

LIST = "docs/superpowers/tech-debt.md"
LOCK = "docs/superpowers/state.lock"
DEBT_STATUS = "technical debt"
QUESTION = "security question"
CAP = "open after cap"
WAITS = "- Waits for an answer of the owner since 2026-12-21."


def logged(number: int, status: str, item: dict | None = None, answer: str = "", level: str = "medium") -> str:
    """Return the entry number of a log; its default finding has a class of its own."""
    item = item or security(f"S{number}")
    extra = {"Assessment": assessment_line(item, level)} if "assessment" in item else {}
    if answer:
        extra["Owner answer"] = answer
    return log_entry(number, item, "Task 1", status, extra=extra)


class DebtCase(SecurityCase):
    """A repository in which git status shows only what the commands leave."""

    def setUp(self) -> None:
        super().setUp()
        with open(self.repo / ".git" / "info" / "exclude", "a") as handle:
            handle.writelines(f"docs/superpowers/{name}/\n" for name in ("findings", "plans", "specs"))
            handle.write(".superpowers/\n")
        self.list = self.repo / LIST
        today = mock.patch.object(report_tool, "date", **{"today.return_value": date(2026, 12, 21)})
        today.start()
        self.addCleanup(today.stop)

    def env(self) -> dict[str, str]:
        # Git reads the ignore file in this folder also with GIT_CONFIG_GLOBAL=/dev/null.
        return {**super().env(), "XDG_CONFIG_HOME": str(self.work / "no-config")}

    def write_log(self, *entries: str) -> str:
        text = "# Findings log: plan-x\n\n" + "\n".join(entries)
        self.log.parent.mkdir(parents=True, exist_ok=True)
        self.log.write_text(text)
        return text

    def record(self, *options: str) -> int:
        """Run record-debt and return the number that it prints."""
        code, out, err = self.run_tool("record-debt", *options)
        self.assertEqual((code, err), (0, ""), out)
        printed = re.fullmatch(r"recorded: (\d+)\nlist: (.+)\n", out)
        self.assertIsNotNone(printed, out)
        self.assertEqual(printed.group(2), str(self.list))
        return int(printed.group(1))

    def answer(self, option: str, *more: str, entry: str = "F1", answer: str = "My answer") -> tuple[int, str, str]:
        return self.run_tool("answer", "--entry", entry, "--option", option, "--owner-answer", answer, *more)

    def titles(self) -> list[str]:
        return re.findall(r"(?m)^## (.*)$", self.list.read_text())

    def status(self, folder: Path | None = None) -> str:
        return self.git_output("status", "--porcelain", folder=folder)

    def git_output(self, *args: str, folder: Path | None = None) -> str:
        return subprocess.run(["git", *args], cwd=folder or self.repo, env=self.env(), check=True, capture_output=True,
                              text=True).stdout


class RecordDebtTest(DebtCase):
    def test_form_of_an_entry(self):
        second = {"what": "the size limit", "proof": "src/a.py:3"}
        rows = [("small", "easy", [], "nothing was found"),
                ("medium", "medium", [CONTROL], "the check of the sender"),
                ("large", "hard", [CONTROL, second], "the check of the sender; the size limit")]
        for cost, shown, controls, limits in rows:
            with self.subTest(cost):
                self.list.unlink(missing_ok=True)
                item = security("S1", fix_cost=cost, fields={"controls": controls})
                self.write_log(logged(1, DEBT_STATUS, item))
                self.assertEqual(self.record(), 1)
                introduction, entry = self.list.read_text().split("## ", 1)
                self.assertTrue(introduction.startswith("# Local technical debt\n\n"))
                self.assertEqual(entry, (
                    "Title S1\n\n- Recorded: 2026-12-21, cycle plan-x\n- What is wrong: what S1\n- Where: src/a.py:2\n"
                    "- What it risks: the author of a change can the key of the release through release-request. "
                    f"What limits it: {limits}.\n- Fix: {shown} - closes the class at src/a.py:1\n"
                    f"- Assessment: {assessment_line(item, 'medium')}\n"))

    def test_an_entry_with_no_assessment(self):
        self.write_log(logged(1, DEBT_STATUS, finding("Q1"), answer="Record it"))
        self.record()
        self.assertTrue(self.list.read_text().endswith(
            "- Where: src/Q1.py:1\n- What it risks: why Q1\n- Fix: easy\n"), self.list.read_text())

    def test_an_unexpected_value_does_not_stop_the_list(self):
        plain = logged(1, CAP, finding("Q1", fix_cost="unknown"))
        rated = logged(1, DEBT_STATUS)
        absent = "not in the findings log"
        rows = [
            ("unknown cost", plain, "- Fix: unknown"),
            ("cost in words", plain.replace("Cost: unknown", "Cost: small to medium (one path)"),
             "- Fix: small to medium (one path)"),
            ("rated finding with an unknown cost", rated.replace("Cost: small", "Cost: unknown"),
             "- Fix: unknown - closes the class at src/a.py:1"),
            ("no cost", plain.replace("- Cost: unknown\n", ""), f"- Fix: {absent}"),
            ("no risk", plain.replace("- Risk: why Q1\n", ""), f"- What it risks: {absent}"),
            ("no defect text", plain.replace("- What is wrong: what Q1\n", ""), f"- What is wrong: {absent}"),
            ("no place", plain.replace("- Where: src/Q1.py:1\n", ""), f"- Where: {absent}"),
            ("assessment with no controls", rated.replace('"controls"', '"other"'), "- What it risks: why S1"),
            ("assessment with controls in words", rated.replace('"controls": []', '"controls": ["a check"]'),
             "- What it risks: why S1"),
            ("assessment that is no JSON", rated.replace('Assessment: {', 'Assessment: '), "- What it risks: why S1"),
        ]
        for name, entry, line in rows:
            with self.subTest(name):
                self.list.unlink(missing_ok=True)
                self.write_log(entry, logged(2, DEBT_STATUS))
                if CAP in entry:
                    self.assertEqual(self.answer("record"), (0, "", ""))
                self.assertEqual(self.record(), 2)
                self.assertIn(line, self.list.read_text().splitlines())
                self.assertEqual(self.titles()[1], "Title S2")
                self.assertEqual(self.record(), 0)

    def test_a_line_break_makes_no_line_of_its_own(self):
        forged = "x\n## Other\n- Where: src/b.py:1"
        fields = {key: forged for key in ("who", "entry", "reaches", "class_point")}
        fields["controls"] = [{**CONTROL, "what": forged}]
        self.write_log(logged(1, DEBT_STATUS, security("S1", fields=fields)))
        self.record()
        self.assertEqual(self.titles(), ["Title S1"])
        self.assertEqual(len(re.findall(r"(?m)^- Where: ", self.list.read_text())), 1)

    def test_only_technical_debt_is_written(self):
        self.write_log(logged(1, DEBT_STATUS), logged(2, DEBT_STATUS, answer="Record it"), logged(3, QUESTION),
                       logged(4, "closed: gone"))
        self.assertEqual(self.record(), 2)
        self.assertEqual(self.titles(), ["Title S1", "Title S2"])
        self.assertNotIn("Waits", self.list.read_text())

    def test_unanswered(self):
        self.write_log(
            logged(1, DEBT_STATUS), logged(2, DEBT_STATUS, answer="Record it"), logged(3, QUESTION), logged(4, CAP),
            logged(5, QUESTION, answer="Fix it now"), logged(6, CAP, answer="Reject it"), logged(7, CAP, finding("S7")),
            logged(8, "fixed"), logged(9, "closed: gone"))
        self.assertEqual(self.record("--unanswered"), 4)
        entries = re.split(r"(?m)^## ", self.list.read_text())[1:]
        self.assertEqual([(entry.splitlines()[0], WAITS in entry.splitlines()) for entry in entries],
                         [("Title S1", False), ("Title S2", False), ("Title S3", True), ("Title S4", True)])

    def test_who_answered(self):
        rows = [("- Owner answer: Fix it now\n", 0, 0), ("- Stage answer: Fix it now\n", 0, 0),
                ("- Earlier stage answer: Fix it now\n", 1, 1)]
        for line, recorded, code in rows:
            for status in (QUESTION, CAP):
                with self.subTest(line, status=status):
                    self.list.unlink(missing_ok=True)
                    self.write_log(logged(1, status) + line)
                    self.assertEqual(self.record("--unanswered"), recorded)
                    done = self.run_tool("fixed", "--entry", "F1", "--base", self.fix_base, "--changed", "It checks.")
                    self.assertEqual(done[0], code, done)

    def test_twice_and_from_two_cycles(self):
        shared = security("S9", where="src/old.py:1")
        self.write_log(*(logged(number, DEBT_STATUS) for number in range(1, 4)), logged(9, DEBT_STATUS, shared))
        other = self.log.with_name("plan-y.md")
        items = [security(f"T{number}") for number in range(1, 4)]
        others = [logged(number, DEBT_STATUS, item) for number, item in enumerate([*items, shared], 1)]
        other.write_text("\n".join(others))
        with log_lock(self.list):
            runs = [subprocess.Popen(
                [sys.executable, str(TOOLS / "report.py"), "record-debt", "--plan", f"{name}.md"], cwd=self.repo,
                env=self.env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                for name in ("plan-x", "plan-y")]
            for run in runs:
                with self.assertRaises(subprocess.TimeoutExpired):
                    run.wait(timeout=1)
            self.assertFalse(self.list.exists())
        for run in runs:
            _, err = run.communicate(timeout=60)
            self.assertEqual((run.returncode, err), (0, ""))
        wanted = [f"Title {fid}" for fid in ("S1", "S2", "S3", "S9", "T1", "T2", "T3")]
        self.assertEqual(sorted(self.titles()), wanted)
        before = self.list.read_bytes()
        self.assertEqual(self.record(), 0)
        self.assertEqual(self.list.read_bytes(), before)

    def test_fixed_after_a_reply(self):
        self.write_log(logged(1, DEBT_STATUS))
        self.assertEqual(self.record(), 1)
        self.assertEqual(self.run_tool("fixed", "--entry", "F1", "--base", self.fix_base, "--changed", "It checks."),
                         (0, "", ""))
        self.list.write_text(self.list.read_text().split("## ", 1)[0])
        self.assertEqual(self.record("--unanswered"), 0)
        self.assertEqual(self.titles(), [])

    def test_text_of_a_person_stays(self):
        by_hand = ("# My list  \n\n\nA note.\r\n\n## By hand\n\n- Recorded: 2026-12-01, final review of `x`.\n"
                   "- Where: src/a.py, the function\n  that reads.\n- What it risks: little\n\n\n- Assessment: {\n")
        for end in ("", "\n"):
            with self.subTest(end=end):
                write(self.repo, LIST, "")
                self.list.write_bytes((by_hand + end).encode())
                self.write_log(logged(1, DEBT_STATUS))
                self.assertEqual(self.record(), 1)
                self.assertTrue(self.list.read_bytes().startswith(f"{by_hand}\n## Title S1\n".encode()))

    def test_known_defect_gets_no_second_entry(self):
        item = security("S1")
        rows = [
            ("the same", item, 0),
            ("another title and line", {**item, "title": "Other", "where": "src/a.py:3"}, 0),
            ("another class", {**item, "class": "other"}, 1),
            ("another component", security("S1", fields={"component": "runner"}), 1),
            ("another file", {**item, "where": "src/old.py:1"}, 1),
            ("no file", {**item, "where": "Task 2"}, 1),
        ]
        for name, found, count in rows:
            with self.subTest(name):
                write(self.repo, LIST, DEBT)
                self.write_log(logged(1, DEBT_STATUS, found))
                self.assertEqual(self.record(), count)

    def test_two_defects_of_one_class_in_one_cycle(self):
        same = {"class": "a-b"}
        entries = [logged(1, DEBT_STATUS, security("S1", **same)), logged(2, DEBT_STATUS, security("S2", **same)),
                   logged(3, DEBT_STATUS, security("S1", fields={"component": "runner"}, **same))]
        self.write_log(*entries)
        self.assertEqual(self.record(), 2)
        self.write_log(*entries, logged(4, DEBT_STATUS, security("S4", **same)))
        self.assertEqual(self.record(), 1)
        self.assertEqual(self.titles(), ["Title S1", "Title S2", "Title S4"])

    def test_a_worse_finding_gets_its_own_entry(self):
        listed = DEBT.replace('"critical"', '"medium"')
        other = security("S1", title="Other", where="src/a.py:3")
        same = logged(1, DEBT_STATUS)
        rows = [
            ("the same cycle", None, [same, logged(2, QUESTION, security("S1"), level="critical")], 1),
            ("an earlier cycle", listed, [logged(1, QUESTION, other, level="critical")], 1),
            ("a milder finding of the same cycle", None,
             [logged(1, QUESTION, level="critical"), logged(2, DEBT_STATUS, security("S1"))], 0),
            ("a milder finding of an earlier cycle", listed, [logged(1, DEBT_STATUS, other, level="low")], 0),
            ("the same cycle, first with no assessment", None,
             [logged(1, DEBT_STATUS, finding("Q1", title="Title S1", where="src/a.py:2")), logged(2, DEBT_STATUS, security("S1"))],
             1),
        ]
        for name, before, entries, count in rows:
            with self.subTest(name):
                self.list.unlink(missing_ok=True)
                if before:
                    write(self.repo, LIST, before)
                else:
                    self.write_log(entries[0])
                    self.assertEqual(self.record("--unanswered"), 1)
                self.write_log(*entries)
                self.assertEqual(self.record("--unanswered"), count)
                text = self.list.read_bytes()
                self.assertEqual(self.record("--unanswered"), 0)
                self.assertEqual(self.list.read_bytes(), text)

    def test_linked_worktree(self):
        main = self.repo
        self.repo = self.work / "linked"
        git(main, "worktree", "add", "-q", "-b", "other", str(self.repo))
        self.write_log(logged(1, DEBT_STATUS))
        self.assertEqual(self.record(), 1)
        self.assertEqual(self.titles(), ["Title S1"])
        self.assertFalse((self.repo / LIST).exists())
        self.assertFalse((self.repo / "docs" / "superpowers" / "findings").exists())
        self.assertEqual((self.status(), self.status(main)), ("", ""))

    def test_ignored_without_a_global_rule(self):
        for name, rule in (("no rule", ""), ("a rule for the list only", f"{LIST}\n")):
            with self.subTest(name):
                exclude = self.repo / ".git" / "info" / "exclude"
                exclude.write_text(exclude.read_text().split(LIST)[0].split(LOCK)[0] + rule)
                self.write_log(logged(1, DEBT_STATUS))
                self.list.unlink(missing_ok=True)
                self.assertEqual(self.record(), 1)
                self.assertTrue((self.repo / LOCK).exists())
                self.assertEqual(self.git_output("check-ignore", LIST, LOCK).split(), [LIST, LOCK])
                self.assertEqual(self.status(), "")
                lines = exclude.read_text().splitlines()
                self.record()
                self.assertEqual(exclude.read_text().splitlines(), lines)

    def test_no_findings_log(self):
        self.assertEqual(self.record(), 0)
        self.assertFalse(self.list.exists())
        self.assertFalse((self.repo / LOCK).exists())

    def test_failures(self):
        folder = self.list.parent
        ignore = self.repo / ".gitignore"

        def track() -> None:
            git(self.repo, "add", "-f", LIST)

        def read_only() -> None:
            folder.chmod(0o555)
            self.addCleanup(folder.chmod, 0o755)

        def show_in_git() -> None:
            ignore.write_text(f"!/{LIST}\n")

        def no_text() -> None:
            self.list.write_bytes(b"\xff")

        rows = [("git tracks the file", track, "git tracks"), ("the folder is read-only", read_only, "cannot write"),
                ("a rule of the project shows the file", show_in_git, "git does not ignore"),
                ("the list is no text", no_text, "cannot write")]
        for name, prepare, cause in rows:
            with self.subTest(name):
                write(self.repo, LIST, DEBT)
                self.write_log(logged(1, DEBT_STATUS))
                prepare()
                before = self.list.read_bytes()
                code, out, err = self.run_tool("record-debt")
                folder.chmod(0o755)
                self.assertEqual((code, out), (1, ""))
                self.assertRegex(err, rf"\Areport\.py: the local list was not written: [^\n]*{cause}[^\n]*\. "
                                      rf"The findings are only in {re.escape(str(self.log))}\.\n\Z")
                self.assertEqual(self.list.read_bytes(), before)
                self.assertEqual([path.name for path in folder.iterdir() if path.name.startswith(".")], [])
                git(self.repo, "rm", "-q", "--cached", "--ignore-unmatch", LIST)
                ignore.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
