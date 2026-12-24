"""Tests of the copy check tool."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from tests.helpers import REPO, TOOLS, git_repo

sys.path.insert(0, str(TOOLS))
import copy_check  # noqa: E402

FIXTURES = REPO / "tests" / "fixtures" / "copy_check"
LANGUAGES = {
    "python": "py",
    "rust": "rs",
    "javascript": "js",
    "typescript": "ts",
    "shell": "sh",
}
JSCPD_PATH = {"PATH": f"{REPO / 'node_modules' / '.bin'}{os.pathsep}{os.environ['PATH']}"}
REPORT_ERROR = (
    "jscpd report is empty or not valid JSON: {}; "
    "run the check again, and report the error if it repeats"
)
WRITE_REPORT = "while [ \"$1\" != --output ]; do shift; done; printf '%s' '{}' > \"$2/jscpd-report.json\""
BODY4 = "    a = 1\n    b = 2\n    c = 3\n    return a\n"
NO_COPIES = "copy check: 0 new copies, 0 stale entries, 0 map findings (0 files, 0 known copies)"


def entry(kind, files, name=None, status="found", reason=""):
    """Return a list entry as a dict, with the id of its key."""
    key = copy_check.key_of(kind, tuple(files), name)
    result = {"id": copy_check.id_of(key), "kind": kind, "files": list(files)}
    if name is not None:
        result["name"] = name
    result.update(status=status, reason=reason)
    return result


def write_list(repo, entries):
    (repo / "known-copies.json").write_text(json.dumps({"version": 1, "entries": entries}))


def run_command(repo, *args, env=JSCPD_PATH):
    """Run a copy_check.py command in a subprocess; return exit code, stdout and stderr."""
    done = subprocess.run(
        [sys.executable, str(TOOLS / "copy_check.py"), *args, "--repo", str(repo)],
        capture_output=True,
        text=True,
        env={**os.environ, **env},
        timeout=60,
    )
    return done.returncode, done.stdout, done.stderr


def run_check(repo, env=JSCPD_PATH):
    """Run the check command in a subprocess; return exit code, stdout and stderr."""
    return run_command(repo, "check", env=env)


def read_list(repo):
    return json.loads((repo / "known-copies.json").read_text())["entries"]


LOCK_TEXT = (
    "known-copies.json is being written by another run (lock file known-copies.json.lock); "
    "run the command again when it ends, or delete the lock file when no other run is active"
)
SAME_FILES = ("src/same_a.py", "src/same_b.py")
BLOCK_FILES = ("src/block_a.py", "src/block_b.py")


class CopyCheckTest(unittest.TestCase):
    def fixture_repo(self, pairs: dict[str, str]) -> Path:
        """Return a git repository with each fixture copied to its target path."""
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        git_repo(folder)
        for source, target in pairs.items():
            path = folder / target
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(FIXTURES / source, path)
        return folder

    def test_list_files_variants(self):
        repo = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, repo, ignore_errors=True)
        git_repo(repo)
        (repo / ".gitignore").write_text("c.py\n")
        for name in ("a.py", "d.py"):
            (repo / name).write_text("x = 1\n")
        subprocess.run(["git", "add", "a.py", "d.py"], cwd=repo, check=True)
        (repo / "d.py").unlink()
        for name in ("b.rs", "c.py", "e.txt"):
            (repo / name).write_text("x\n")
        files = copy_check.list_files(repo)
        self.assertEqual(files.code, ("a.py", "b.rs"))
        self.assertIn("e.txt", files.listed)
        self.assertNotIn("c.py", files.listed)
        self.assertNotIn("d.py", files.listed)

    def test_read_source_too_large(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        (folder / "big.py").write_bytes(b"x" * (copy_check.MAX_FILE_BYTES + 1))
        (folder / "ok.py").write_bytes(b"x" * copy_check.MAX_FILE_BYTES)
        with self.assertRaises(copy_check.CopyCheckError) as caught:
            copy_check.read_source(folder, "big.py")
        self.assertEqual(
            str(caught.exception),
            "big.py is larger than 1 MB; add it to .gitignore when it is generated or "
            "third-party code, or split it",
        )
        self.assertEqual(len(copy_check.read_source(folder, "ok.py")), copy_check.MAX_FILE_BYTES)

    def test_functions_of_kinds(self):
        js = (
            "function f() {\n  a();\n  b();\n  c();\n}\n"
            "function* g() {\n  a();\n  b();\n  c();\n}\n"
            "class K {\n  m() {\n    a();\n    b();\n    c();\n  }\n}\n"
            "const o = {\n  n() {\n    a();\n    b();\n    c();\n  },\n};\n"
            "const a = () => {\n  a();\n  b();\n  c();\n};\n"
            "let b = function () {\n  a();\n  b();\n  c();\n};\n"
            "var c = () => {\n  a();\n  b();\n  c();\n};\n"
        )
        ts = (
            "function f(x: number): number {\n  a();\n  b();\n  c();\n  return x;\n}\n"
            "const g = async (x: number) => {\n  a();\n  b();\n  c();\n};\n"
            "interface I {\n  m(x: number): void;\n}\n"
            "abstract class A {\n  abstract n(): void;\n"
            "  p(): void {\n    a();\n    b();\n    c();\n  }\n}\n"
        )
        cases = {
            "a.py": (
                "@deco\ndef a():\n" + BODY4 + "class C:\n    def m(self):\n"
                "        a = 1\n        b = 2\n        c = 3\n        return a\n"
                "def short():\n    a = 1\n    b = 2\n    return a\n",
                [("a", 2), ("m", 8)],
            ),
            "a.rs": (
                "fn free() {\n    a();\n    b();\n    c();\n}\n"
                "impl S {\n    fn inner() {\n        a();\n        b();\n        c();\n    }\n}\n"
                "trait T {\n    fn sig(&self);\n}\n",
                [("free", 1), ("inner", 7)],
            ),
            "a.js": (js, [("f", 1), ("g", 6), ("m", 12), ("n", 19), ("a", 25), ("b", 30)]),
            "a.ts": (ts, [("f", 1), ("g", 7), ("p", 17)]),
            "a.tsx": (
                "const g = (x: number) => {\n  a();\n  b();\n  return <div>{x}</div>;\n};\n",
                [("g", 1)],
            ),
        }
        for rel, (source, expected) in cases.items():
            with self.subTest(rel):
                found = copy_check.functions_of(rel, source.encode())
                self.assertEqual([(f.name, f.line) for f in found], expected)

    def test_syntax_error_line(self):
        with self.assertRaises(copy_check.CopyCheckError) as caught:
            copy_check.functions_of("x.py", b"def f():\n    return 1\nx = (\n")
        self.assertEqual(
            str(caught.exception),
            "cannot parse x.py: syntax error at line 3; fix the syntax and run the check again",
        )

    def test_same_name_best_pair(self):
        equal = "def combine(x):\n    a = x + 1\n    b = a * 2\n    c = b - 3\n    return c\n"
        other = "def combine(x):\n    if x:\n        return [x]\n    for i in x:\n        print(i)\n"
        first = copy_check.functions_of("a.py", (other + equal + equal).encode())
        second = copy_check.functions_of("b.py", equal.encode())
        findings = copy_check.same_name_findings(first + second)
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].lines, (6, 1))

    def fake_jscpd(self, body: str) -> dict[str, str]:
        """Return an environment whose PATH starts with a folder that holds a fake jscpd."""
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        script = folder / "jscpd"
        script.write_text("#!/bin/sh\n" + body + "\n")
        script.chmod(0o755)
        return {"PATH": f"{folder}{os.pathsep}{os.environ['PATH']}"}

    def test_jscpd_timeout(self):
        repo = self.fixture_repo({"python/block_a.py.txt": "a.py"})
        env = self.fake_jscpd("sleep 30")
        start = time.monotonic()
        with (
            mock.patch.dict(os.environ, env),
            mock.patch.object(copy_check, "JSCPD_TIMEOUT_SECONDS", 1),
            self.assertRaises(copy_check.CopyCheckError) as caught,
        ):
            copy_check.jscpd_findings(repo, ["a.py"])
        self.assertLess(time.monotonic() - start, 10)
        self.assertEqual(
            str(caught.exception),
            "jscpd ran longer than 1 seconds; check that node_modules/ and other generated "
            "folders are in .gitignore, then run the check again",
        )

    def test_jscpd_bad_reports(self):
        cases = {
            "the report file does not exist": ":",
            "no duplicates list": WRITE_REPORT.format('{"statistics": {}}'),
            "jscpd exit 3: boom": "echo boom >&2; exit 3",
        }
        repo = self.fixture_repo({"python/block_a.py.txt": "a.py"})
        for problem, body in cases.items():
            with self.subTest(problem), mock.patch.dict(os.environ, self.fake_jscpd(body)):
                with self.assertRaises(copy_check.CopyCheckError) as caught:
                    copy_check.jscpd_findings(repo, ["a.py"])
                self.assertEqual(str(caught.exception), REPORT_ERROR.format(problem))

    def test_parse_report_orders_the_pair(self):
        repo = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, repo, ignore_errors=True)
        real = repo.resolve()
        report = {
            "duplicates": [
                {
                    "firstFile": {"name": f"{real}/z.py", "start": 10, "end": 16},
                    "secondFile": {"name": f"{real}/a.py", "start": 1, "end": 7},
                },
                {
                    "firstFile": {"name": f"{real}/a.py", "start": 1, "end": 7},
                    "secondFile": {"name": f"{real}/a.py", "start": 20, "end": 26},
                },
            ]
        }
        found = copy_check.parse_report(repo, json.dumps(report))
        place = copy_check.Place
        self.assertEqual(
            found,
            [copy_check.JscpdFinding(("a.py", "z.py"), ((place("a.py", 1, 7), place("z.py", 10, 16)),))],
        )

    def lang_repo(self, lang, first, second, entries=(), ext=None):
        """Return a repository with two fixtures of a language, stored with the suffix ext or the usual one."""
        source, target = LANGUAGES[lang], ext or LANGUAGES[lang]
        repo = self.fixture_repo(
            {f"{lang}/{name}.{source}.txt": f"src/{name}.{target}" for name in (first, second)}
        )
        write_list(repo, list(entries))
        return repo

    def test_check_table(self):
        same, block = "(same-name, 100% similar): combine", "(jscpd, 100% similar)"
        known = entry("jscpd", BLOCK_FILES)
        rows = [
            ("python low", "python", None, "low_a", "low_b", [], ""),
            ("python short", "python", None, "short_a", "short_b", [], ""),
            ("python known", "python", None, "block_a", "block_b", [known], ""),
            ("tsx block", "typescript", "tsx", "block_a", "block_b", [], block),
        ]
        for lang in LANGUAGES:
            rows.append((f"{lang} same-name", lang, None, "same_a", "same_b", [], same))
            rows.append((f"{lang} block", lang, None, "block_a", "block_b", [], block))
        for label, lang, ext, first, second, entries, text in rows:
            with self.subTest(label):
                status, out, _ = run_check(self.lang_repo(lang, first, second, entries, ext))
                self.assertEqual(status, 1 if text else 0, out)
                self.assertEqual(out.count("new copy "), 1 if text else 0, out)
                self.assertIn(text, out)
        with self.subTest("python stale"):
            repo = self.lang_repo("python", "same_a", "same_b", [entry("same-name", SAME_FILES, "combine")])
            (repo / SAME_FILES[1]).unlink()
            status, out, _ = run_check(repo)
            self.assertEqual(status, 1, out)
            self.assertEqual(out.count("stale entry "), 1, out)
            self.assertEqual(out.count("new copy "), 0, out)
        with self.subTest("python lines move"):
            repo = self.lang_repo("python", "block_a", "block_b", [known])
            second = repo / BLOCK_FILES[1]
            second.write_text("\n" * 5 + second.read_text())
            self.assertEqual(run_check(repo)[0], 0)

    def test_check_rename_hint(self):
        old = entry("jscpd", ("src/block_a.py", "src/block_b.py"))
        repo = self.lang_repo("python", "block_a", "block_b", [old])
        os.rename(repo / "src" / "block_b.py", repo / "src" / "renamed_b.py")
        new_key = copy_check.key_of("jscpd", ("src/block_a.py", "src/renamed_b.py"), None)
        status, out, _ = run_check(repo)
        lines = out.splitlines()
        self.assertEqual(status, 1)
        self.assertTrue(lines[0].startswith(f"new copy {copy_check.id_of(new_key)} (jscpd, 100% similar)"))
        stale = next(i for i, line in enumerate(lines) if line.startswith("stale entry "))
        self.assertEqual(
            lines[stale - 2 : stale],
            [
                f"  This looks like known copy {old['id']} after a rename of src/block_b.py:",
                "  copy_check.py move src/block_b.py src/renamed_b.py",
            ],
        )
        self.assertNotIn("or keep both copies", out)

    def test_kept_same_name_stays_below_threshold(self):
        differing = "def combine(x):\n    if x:\n        return [x]\n    for i in x:\n        print(i)\n"
        files = ("a.py", "b.py")
        for status, code, stale in (("kept", 0, 0), ("found", 1, 1)):
            with self.subTest(status):
                repo = self.fixture_repo({"python/same_a.py.txt": "a.py"})
                (repo / "b.py").write_text(differing)
                reason = "apart" if status == "kept" else ""
                write_list(repo, [entry("same-name", files, "combine", status, reason)])
                result, out, _ = run_check(repo)
                self.assertEqual(result, code, out)
                self.assertEqual(out.count("stale entry "), stale, out)

    def test_list_errors(self):
        no_reason = {**entry("jscpd", ("a.py", "b.py")), "status": "kept"}
        cases = {
            "known-copies.json does not exist": None,
            "known-copies.json is not valid JSON": "{",
            "known-copies.json has version 2": json.dumps({"version": 2, "entries": []}),
            "a kept entry needs a reason": json.dumps({"version": 1, "entries": [no_reason]}),
        }
        for expected, text in cases.items():
            with self.subTest(expected):
                repo = self.fixture_repo({})
                if text is not None:
                    (repo / "known-copies.json").write_text(text)
                status, out, _ = run_check(repo)
                self.assertEqual(status, 2, out)
                self.assertIn(expected, out)

    def test_map_findings(self):
        repo = self.fixture_repo({})
        (repo / ".gitignore").write_text("build/\n")
        (repo / "pkg").mkdir()
        (repo / "build").mkdir()
        (repo / "pkg" / "a.py").write_text("x = 1\n")
        (repo / "build" / "out.py").write_text("x = 1\n")
        (repo / "pkg" / "KNOWLEDGE.md").write_text(
            "<!-- describes: pkg/ -->\n"
            "- owner: `pkg/a.py`\n"
            "- gone: `pkg/none.py`\n"
            "- ignored: `build/out.py`\n"
            "- outside: `../x.py`\n"
            "- absolute: `/etc/hosts`\n"
            "- no path here\n"
            "A prose line.\n"
        )
        write_list(repo, [])
        status, out, _ = run_check(repo)
        fix = "; fix the path or remove the line"
        self.assertEqual(status, 1)
        self.assertEqual(
            out.splitlines()[:-1],
            [
                f"map line names a missing file: pkg/KNOWLEDGE.md:3: pkg/none.py{fix}",
                "map line names an ignored file: pkg/KNOWLEDGE.md:4: build/out.py"
                "; name a file that git does not ignore",
                f"map line names a missing file: pkg/KNOWLEDGE.md:5: ../x.py{fix}",
                f"map line names a missing file: pkg/KNOWLEDGE.md:6: /etc/hosts{fix}",
                'map line has no valid shape: pkg/KNOWLEDGE.md:7; write "- <knowledge>: `<path>`"',
            ],
        )

    def test_empty_repository(self):
        repo = self.fixture_repo({})
        (repo / "README.md").write_text("text\n")
        write_list(repo, [])
        done = subprocess.run(
            [sys.executable, str(TOOLS / "copy_check.py"), "--repo", str(repo), "check"],
            capture_output=True,
            text=True,
            cwd=repo.parent,
            env={**os.environ, **self.fake_jscpd("exit 7")},
            timeout=60,
        )
        self.assertEqual((done.returncode, done.stdout), (0, NO_COPIES + "\n"))

    def write_repo(self, entries, *names):
        pairs = {f"python/{n}.py.txt": f"src/{n}.py" for n in names}
        repo = self.fixture_repo(pairs)
        if entries is not None:
            write_list(repo, entries)
        return repo

    def test_init(self):
        repo = self.write_repo(None, "same_a", "same_b", "block_a", "block_b")
        status, out, _ = run_command(repo, "init")
        self.assertEqual(status, 0, out)
        self.assertEqual(out, "known-copies.json written: 2 copies (1 jscpd, 1 same-name)\n")
        entries = read_list(repo)
        self.assertEqual([(e["status"], e["reason"]) for e in entries], [("found", "")] * 2)
        self.assertEqual(run_check(repo)[0], 0)
        before = (repo / "known-copies.json").read_bytes()
        status, out, _ = run_command(repo, "init")
        self.assertEqual(status, 1)
        self.assertEqual(
            out,
            "known-copies.json exists; init runs once per project; use keep, prune or move\n",
        )
        self.assertEqual((repo / "known-copies.json").read_bytes(), before)

    def test_keep(self):
        same = entry("same-name", SAME_FILES, "combine")
        kept = entry("same-name", SAME_FILES, "combine", "kept", "Two formats")
        for label, entries in (("new copy", []), ("found entry", [same])):
            with self.subTest(label):
                repo = self.write_repo(entries, "same_a", "same_b")
                status, out, _ = run_command(repo, "keep", same["id"], "--reason", "Two formats")
                self.assertEqual(status, 0, out)
                self.assertEqual(read_list(repo), [kept])
                self.assertEqual(run_check(repo)[0], 0)
        with self.subTest("empty reason"):
            repo = self.write_repo([same], "same_a", "same_b")
            self.assertEqual(run_command(repo, "keep", same["id"], "--reason", "")[0], 1)
            self.assertEqual(read_list(repo), [same])

    def test_prune(self):
        live = entry("same-name", SAME_FILES, "combine")
        stale = entry("jscpd", SAME_FILES)
        repo = self.write_repo([stale, live], "same_a", "same_b")
        status, out, _ = run_command(repo, "prune")
        self.assertEqual((status, out), (0, f"removed 1 stale entries: {stale['id']}\n"))
        self.assertEqual(read_list(repo), [live])
        status, out, _ = run_command(repo, "prune")
        self.assertEqual((status, out), (0, "no stale entry\n"))

    def test_move(self):
        def moved_repo(entries):
            repo = self.write_repo(entries, "block_a", "block_b")
            (repo / "src" / "block_b.py").rename(repo / "src" / "renamed_b.py")
            return repo

        renamed_files = ("src/block_a.py", "src/renamed_b.py")
        kept = entry("jscpd", BLOCK_FILES, status="kept", reason="Two formats")
        with self.subTest("rename"):
            repo = moved_repo([kept])
            status, out, _ = run_command(repo, "move", "src/block_b.py", "src/renamed_b.py")
            self.assertEqual(status, 0, out)
            expected = entry("jscpd", renamed_files, status="kept", reason="Two formats")
            self.assertEqual(read_list(repo), [expected])
            self.assertEqual(run_check(repo)[0], 0)
        with self.subTest("same key"):
            entries = [kept, entry("jscpd", renamed_files)]
            repo = moved_repo(entries)
            status, out, _ = run_command(repo, "move", "src/block_b.py", "src/renamed_b.py")
            self.assertEqual(status, 1, out)
            self.assertEqual(read_list(repo), entries)

    def test_lock_refusal(self):
        same = entry("same-name", SAME_FILES, "combine")
        repo = self.write_repo([same], "same_a", "same_b")
        (repo / "known-copies.json.lock").write_text("")
        status, out, _ = run_command(repo, "keep", same["id"], "--reason", "x")
        self.assertEqual((status, out), (1, LOCK_TEXT + "\n"))
        self.assertTrue((repo / "known-copies.json.lock").exists())
        self.assertEqual(read_list(repo), [same])


if __name__ == "__main__":
    unittest.main()
