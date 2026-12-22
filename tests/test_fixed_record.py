"""report.py route and fixed: the record of each fixed dangerous finding."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import unittest

from tests.helpers import TOOLS, git, write
from tests.test_report_route import finding, head_commit
from tests.test_report_security import PATH, SecurityCase, security

sys.path.insert(0, str(TOOLS))
from _findings_log import entry_values, log_entry, split_entry  # noqa: E402

CHANGED = "The import now checks the sender."
STOP = {"class": "a-b"}
RUNNER = {"component": "runner", "entry": "test-request"}


def addressed(fid: str = "S1", **over: object) -> dict:
    """Return a security finding that a re-review calls fixed; it has no assessment."""
    item = security(fid, state="addressed", **{"changed": CHANGED, **over})
    del item["assessment"]
    return item


class FixedCase(SecurityCase):
    def commit(self, files: dict[str, str | bytes]) -> str:
        """Write and commit the files, and return the commit."""
        for path, text in files.items():
            write(self.repo, path, "")
            (self.repo / path).write_bytes(text if isinstance(text, bytes) else text.encode())
            git(self.repo, "add", path)
        git(self.repo, "commit", "-q", "-m", "change")
        return head_commit(self.repo)

    def fixed(self) -> list[dict[str, str]]:
        """Return the values of each entry of the log with the Status fixed."""
        return [values for values in map(entry_values, self.entries()) if values["Status"] == "fixed"]

    def stop(self, *findings: dict) -> None:
        """Route the findings in round 0 and again as not addressed, then rule that their class is closed."""
        self.route(*findings, task=3)
        self.route(*({**item, "state": "not_addressed"} for item in findings), rnd=1, task=3)
        self.rule("r")

    def rule(self, ruling: str) -> None:
        path = self.repo / ".superpowers" / "sdd" / "plan-x" / "task-3-fix-round-2.md"
        code, out, err = self.run_tool("rule", str(path), "--class", "a-b", "--option", "close", "--ruling", ruling,
                                       "--cost", ruling, "--task", "3")
        self.assertEqual((code, err), (0, ""), out)


class RouteFixedTest(FixedCase):
    def test_which_addressed_finding_is_logged(self):
        quality = finding("S1", where="src/a.py:2")
        rows = [
            ("critical", security(), addressed(), True),
            ("high", security(severity="important", fields={"damage": "high"}), addressed(severity="important"), True),
            ("medium", security(severity="minor", fields={"damage": "medium"}), addressed(severity="minor"), False),
            ("quality", quality, {**quality, "state": "addressed"}, False),
            ("not addressed", security(), security(state="not_addressed"), False),
        ]
        for name, first, second, is_logged in rows:
            with self.subTest(name):
                self.log.unlink(missing_ok=True)
                self.route(first, finding("Q1"))
                self.assertEqual(self.entries(), [])
                self.route(second, finding("Q1", state="addressed"), rnd=1)
                self.assertEqual(len(self.fixed()), int(is_logged))
                self.assertEqual(len(self.entries()), int(is_logged or name == "not addressed"))

    def test_form_of_the_entry(self):
        self.route(security("S1"), security("S2", where="src/a.py:3"), task=3)
        self.commit({"src/a.py": "one\n" + "new\n" * 12})
        self.assertIn("logged: 2\n", self.route(addressed("S1"), addressed("S2", where="src/a.py:3"), rnd=1, task=3))
        entries = self.entries()
        for number, (fid, place) in enumerate((("S1", "src/a.py:2"), ("S2", "src/a.py:3")), 1):
            line = json.dumps({**PATH, "class": f"class-{fid.lower()}", "level": "critical"}, sort_keys=True)
            self.assertIn(f"- Assessment: {line}\n", self.fix_text(task=3))
            entry = entries[number - 1].rstrip("\n") + "\n"
            self.assertEqual(entry, (
                f"## F{number}. Title {fid}\n\n- Where: {place}\n- What is wrong: what {fid}\n- Risk: why {fid}\n"
                f"- Cost: small\n- Source: Task 3 (critical)\n- Class: class-{fid.lower()}\n- Status: fixed\n"
                f"- Assessment: {line}\n- Changed: {CHANGED}\n- Lines: 14\n- Fix round: 1\n"))
            self.assertEqual(split_entry(entry), (entry, ""))

    def test_lines_without_tests(self):
        old = [f"line {number}\n" for number in range(20)]
        text = "".join(old)
        self.fix_base = self.commit({"src/a.py": text, "src/old name.py": text, "image.png": b"\0one"})
        self.route(security())
        git(self.repo, "mv", "src/old name.py", "src/new\tname.py")
        self.commit({
            "src/a.py": "".join(old[4:]) + "new\n" * 10,
            "src/new\tname.py": text.replace("line 7\n", "other\n"),
            "image.png": b"\0two\n",
            "tests/test_a.py": "x\n" * 30,
            "src/b.test.ts": "x\n" * 5,
        })
        self.route(addressed(), rnd=1)
        self.assertEqual(self.fixed()[0]["Lines"], "16")

    def test_a_file_name_that_is_not_utf_8(self):
        self.route(security())
        blob = subprocess.run(["git", "hash-object", "-w", "src/a.py"], cwd=self.repo, check=True, capture_output=True,
                              text=True).stdout.strip()
        git(self.repo, "update-index", "--add", "--cacheinfo", f"100644,{blob}," + os.fsdecode(b"src/\xff.py"))
        git(self.repo, "commit", "-q", "-m", "change")
        self.route(addressed(), rnd=1)
        self.assertEqual(self.fixed()[0]["Lines"], "3")

    def test_after_a_class_stop(self):
        self.stop(security(**STOP))
        before = self.log.read_text()
        rows = [("another title and place", addressed("N1", where="src/a.py:3", **STOP)),
                ("the same title and place", addressed("N2", title="Title S1", **STOP))]
        for name, item in rows:
            with self.subTest(name):
                self.log.write_text(before)
                self.route(item, rnd=2, task=3)
                self.assertEqual(len(self.fixed()), 1)
                values = self.fixed()[0]
                self.assertEqual((values["Title"], values["Fix round"]), (item["title"], "2"))
                self.assertEqual(json.loads(values["Assessment"]), {**PATH, **STOP, "level": "critical"})

    def test_the_stop_of_another_task_gives_no_assessment(self):
        self.stop(security(**STOP))
        self.route(addressed("N1", **STOP), rnd=2, task=4)
        self.assertEqual(self.fixed(), [])

    def test_two_components_in_one_class_stop(self):
        self.stop(security("S1", **STOP),
                  security("S2", where="src/a.py:3", severity="important", fields={**RUNNER, "damage": "high"}, **STOP))
        before = self.log.read_text()
        first = addressed("N1", title="Title S1", **STOP)
        second = addressed("N2", title="Title S2", where="src/a.py:3", severity="important", **STOP)
        lacks = 'defect: re-review lacks the finding "Title S2" of the class stop a-b\n'
        unclear = "defect: finding 2 of class a-b needs the title and the place of the class stop\n"
        rows = [
            ("another title", [first, {**second, "title": "Other"}], lacks + unclear),
            ("another place", [first, {**second, "where": "src/a.py:1"}], lacks + unclear),
            ("another class", [first, {**second, "class": "c-d"}], lacks),
            ("one returned", [first], lacks),
        ]
        for name, findings, defects in rows:
            with self.subTest(name):
                self.assertEqual(self.try_route(*findings, rnd=2, task=3), (1, defects, ""))
                self.assertEqual(self.log.read_text(), before)
        self.route(first, second, rnd=2, task=3)
        self.assertEqual([(values["Title"], json.loads(values["Assessment"])["component"]) for values in self.fixed()],
                         [("Title S1", "publisher"), ("Title S2", "runner")])

    def test_two_stopped_findings_with_one_title_and_place(self):
        self.stop(security("S1", title="Same", **STOP), security("S2", title="Same", fields=RUNNER, **STOP))
        self.assertEqual(self.try_route(addressed("N1", title="Same", **STOP), rnd=2, task=3),
                         (1, 'defect: re-review lacks the finding "Same" of the class stop a-b\n', ""))

    def test_a_stopped_quality_finding_asks_for_no_title(self):
        self.stop(security("S1", **STOP), finding("Q1", **STOP))
        self.route(addressed("N1", title="Other", **STOP), rnd=2, task=3)
        self.assertEqual(len(self.fixed()), 1)

    def test_only_a_re_review_records_a_fix(self):
        self.stop(security(**STOP))
        self.route(addressed("N1", **STOP), task=3)
        self.assertEqual(self.fixed(), [])

    def test_runs_twice(self):
        self.route(security())
        for _ in range(2):
            self.route(addressed(), rnd=1)
            self.assertEqual(len(self.fixed()), 1)
            self.assertEqual(len(self.entries()), 1)

    def test_line_break_in_changed(self):
        self.route(security())
        self.route(addressed(changed="x\n- Status: closed: gone"), rnd=1)
        self.assertEqual([line for line in self.entry() if line.startswith("- Status:")], ["- Status: fixed"])
        self.assertIn("- Changed: x - Status: closed: gone", self.entry())

    def test_forged_block_in_what(self):
        forged = "x\n## S9. x\n- Assessment: {}"
        texts = {"what": forged, "why": forged, "where": f"{forged}\nsrc/a.py:1"}
        block = re.compile(r"(?m)^(## S9|- Assessment: \{\})")
        with self.subTest("an earlier finding"):
            self.route(*(finding(f"Q{number}", **{key: text}) for number, (key, text) in enumerate(texts.items())))
            self.assertNotRegex(self.fix_text(), block)
        with self.subTest("a stopped finding"):
            item = finding("Q1", **texts, **STOP)
            self.route(item, task=3)
            self.route({**item, "state": "not_addressed"}, rnd=1, task=3)
            self.assertNotRegex(self.fix_text(2, task=3), block)
        with self.subTest("a ruling"):
            self.rule(forged)
            self.assertNotRegex(self.fix_text(2, task=3), block)

    def test_fix_base_is_checked(self):
        self.route(security(), security("S2", in_task=False))
        before = self.log.read_bytes()
        git(self.repo, "switch", "-q", "--orphan", "other")
        other = self.commit({"b.md": "x\n"})
        git(self.repo, "switch", "-q", "feature")
        args = self.route_args([addressed()], 1, 1)
        with self.subTest("absent"):
            self.assertEqual(self.run_tool(*args[:-2]),
                             (2, "", "report.py: --agent-type re-reviewer needs --fix-base <commit>\n"))
        for name, base in (("unknown", "0" * 40), ("empty", ""), ("no ancestor", other)):
            with self.subTest(name):
                code, out, err = self.run_tool(*args[:-1], base)
                self.assertEqual((code, out), (2, ""))
                self.assertRegex(err, rf"\Areport\.py: {base} [^\n]+; [^\n]+\n\Z")
        self.assertEqual(self.log.read_bytes(), before)
        self.assertFalse((self.work / "report-gate").exists())


class FixedCommandTest(FixedCase):
    def write_log(self, status: str, answer: str = "") -> str:
        """Write a log whose second of three entries has the status and the answer, and return its text."""
        item = finding("S1", where="src/a.py:2")
        entries = [log_entry(number, item, "Task 1", text, options=["a", "b"], extra={"Assessment": json.dumps(PATH)})
                   for number, text in ((1, "class stop"), (2, status), (3, "security question"))]
        entries[1] += f"- Owner answer: {answer}\n" if answer else ""
        text = "# Findings log: plan-x\n\n" + "\n".join([*entries[:2], "A note by hand.\n", entries[2]])
        self.log.parent.mkdir(parents=True, exist_ok=True)
        self.log.write_text(text)
        return text

    def run_fixed(self, entry: str = "F2", changed: str = CHANGED, base: str | None = None) -> tuple[int, str, str]:
        return self.run_tool("fixed", "--entry", entry, "--base", base or self.fix_base, "--changed", changed)

    def test_fixed_command(self):
        self.commit({"src/a.py": "one\ntwo\n", "tests/test_a.py": "x\n"})
        rows = [("security question", "Fix it now"), ("open after cap", "Fix it now"), ("technical debt", "")]
        for status, answer in rows:
            with self.subTest(status):
                text = self.write_log(status, answer)
                self.assertEqual(self.run_fixed(changed="x\n- Status: y"), (0, "", ""))
                head, heading, tail = text.partition("## F2. Title S1\n")
                tail = tail.replace(f"\n- Status: {status}\n",
                                    "\n- Status: fixed\n- Changed: x - Status: y\n- Lines: 1\n", 1)
                self.assertEqual(self.log.read_text(), head + heading + tail)

    def test_fixed_command_refuses(self):
        rows = [
            ("no entry", "technical debt", "", {"entry": "F9"}),
            ("question with no answer", "security question", "", {}),
            ("open after cap with no answer", "open after cap", "", {}),
            ("closed", "closed: gone", "Fix it now", {}),
            ("fixed before", "fixed", "Fix it now", {}),
            ("empty text", "technical debt", "", {"changed": " \n"}),
            ("unknown base", "technical debt", "", {"base": "0" * 40}),
        ]
        for name, status, answer, options in rows:
            with self.subTest(name):
                text = self.write_log(status, answer)
                self.assert_refused(self.run_fixed(**options))
                self.assertEqual(self.log.read_text(), text)
        with self.subTest("a log that is no text"):
            self.log.write_bytes(b"\xff")
            self.assert_refused(self.run_fixed())

    def assert_refused(self, result: tuple[int, str, str]) -> None:
        code, out, err = result
        self.assertEqual((code, out), (1, ""))
        self.assertRegex(err, r"\Areport\.py: [^\n]+; [^\n]+\n\Z")


if __name__ == "__main__":
    unittest.main()
