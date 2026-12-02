"""Tests of the copy check tool."""
from __future__ import annotations

import contextlib
import io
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
SUFFIX_FOLDERS = {
    ".py": "python",
    ".rs": "rust",
    ".js": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".ts": "typescript",
    ".mts": "typescript",
    ".cts": "typescript",
    ".tsx": "typescript",
    ".sh": "shell",
    ".bash": "shell",
}
REPORT_ERROR = (
    "jscpd report is empty or not valid JSON: {}; "
    "run the check again, and report the error if it repeats"
)
WRITE_REPORT = "while [ \"$1\" != --output ]; do shift; done; printf '%s' '{}' > \"$2/jscpd-report.json\""
BODY4 = "    a = 1\n    b = 2\n    c = 3\n    return a\n"
SHAPE_TAIL = "; fix the entry or restore the file from git"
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
SETUP_STEPS = (
    "Setup of a new project:",
    "1. Copy `~/.claude/tools/copy_check.py` into the project, and copy\n"
    "   `requirements-copy-check.txt` of the harness repository into the project\n"
    "   root.",
    "2. Install the Python packages with the command above.",
    "3. Add `package.json` with jscpd at the pinned version as the only\n"
    "   development dependency, run `npm ci`, and add `node_modules/` to\n"
    "   `.gitignore`.",
    "4. Add `python3 <path>/copy_check.py check` to the check command.",
    "5. Run `copy_check.py init` once, and commit `known-copies.json`.",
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

    def fixture_functions(self, lang: str, name: str) -> list[copy_check.Function]:
        ext = LANGUAGES[lang]
        text = (FIXTURES / lang / f"{name}.{ext}.txt").read_bytes()
        return copy_check.functions_of(f"src/{name}.{ext}", text)

    def test_list_files_variants(self):
        repo = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, repo, ignore_errors=True)
        git_repo(repo)
        (repo / ".gitignore").write_text("c.py\n")
        for name in ("a.py", "d.py"):
            (repo / name).write_text("x = 1\n")
        subprocess.run(["git", "add", "a.py", "d.py"], cwd=repo, check=True)
        (repo / "d.py").unlink()
        for name in ("b.rs", "c.py", "e.txt", "f.mjs", "g.cts", "h.tsx", "i.bash"):
            (repo / name).write_text("x\n")
        files = copy_check.list_files(repo)
        self.assertEqual(files.code, ("a.py", "b.rs", "f.mjs", "g.cts", "h.tsx", "i.bash"))
        self.assertIn("e.txt", files.listed)
        self.assertNotIn("c.py", files.listed)
        self.assertNotIn("d.py", files.listed)

    def test_list_files_outside_git(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        with self.assertRaises(copy_check.CopyCheckError) as caught:
            copy_check.list_files(folder)
        text = str(caught.exception)
        self.assertTrue(text.startswith("git ls-files failed in "))
        self.assertTrue(text.endswith("; run the command in a git repository or pass --repo"))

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
            "a.mjs": (js, [("f", 1), ("g", 6), ("m", 12), ("n", 19), ("a", 25), ("b", 30)]),
            "a.cjs": (js, [("f", 1), ("g", 6), ("m", 12), ("n", 19), ("a", 25), ("b", 30)]),
            "a.ts": (ts, [("f", 1), ("g", 7), ("p", 17)]),
            "a.mts": (ts, [("f", 1), ("g", 7), ("p", 17)]),
            "a.cts": (ts, [("f", 1), ("g", 7), ("p", 17)]),
            "a.tsx": (
                "const g = (x: number) => {\n  a();\n  b();\n  return <div>{x}</div>;\n};\n",
                [("g", 1)],
            ),
            "a.sh": (
                "f() {\n  a\n  b\n  c\n}\nfunction g {\n  a\n  b\n  c\n}\n",
                [("f", 1), ("g", 6)],
            ),
            "a.bash": (
                "f() {\n  a\n  b\n  c\n}\nfunction g {\n  a\n  b\n  c\n}\n",
                [("f", 1), ("g", 6)],
            ),
        }
        for rel, (source, expected) in cases.items():
            with self.subTest(rel):
                found = copy_check.functions_of(rel, source.encode())
                self.assertEqual([(f.name, f.line) for f in found], expected)

    def test_tokens_normalize_names_literals_and_comments(self):
        first = b'def f(a):\n    x = a + 1\n    y = "one"\n    z = x * y\n    return z\n'
        second = b"def f(a):\n    q = a + 22  # note\n    r = 'two'\n    s = q * r\n    return s\n"
        tokens_a = copy_check.functions_of("a.py", first)[0].tokens
        tokens_b = copy_check.functions_of("b.py", second)[0].tokens
        self.assertEqual(tokens_a, tokens_b)
        self.assertIn("ID", tokens_a)
        self.assertIn("LIT", tokens_a)
        self.assertFalse([t for t in tokens_b if "#" in t])

    def test_syntax_error_line(self):
        with self.assertRaises(copy_check.CopyCheckError) as caught:
            copy_check.functions_of("x.py", b"def f():\n    return 1\nx = (\n")
        self.assertEqual(
            str(caught.exception),
            "cannot parse x.py: syntax error at line 3; fix the syntax and run the check again",
        )

    def test_same_name_table(self):
        for lang, ext in LANGUAGES.items():
            with self.subTest(lang):
                same_a = self.fixture_functions(lang, "same_a")
                findings = copy_check.same_name_findings(
                    same_a + self.fixture_functions(lang, "same_b")
                )
                self.assertEqual([f.name for f in findings], ["combine"])
                self.assertEqual(findings[0].similarity, 1.0)
                self.assertEqual(findings[0].files, (f"src/same_a.{ext}", f"src/same_b.{ext}"))
                low_a = self.fixture_functions(lang, "low_a")
                low_b = self.fixture_functions(lang, "low_b")
                self.assertEqual(copy_check.same_name_findings(low_a + low_b), [])
                self.assertLess(copy_check.similarity(low_a[0].tokens, low_b[0].tokens), 0.80)
                self.assertEqual(self.fixture_functions(lang, "short_a"), [])
                self.assertEqual(self.fixture_functions(lang, "short_b"), [])

    def test_same_name_best_pair(self):
        equal = "def combine(x):\n    a = x + 1\n    b = a * 2\n    c = b - 3\n    return c\n"
        other = "def combine(x):\n    if x:\n        return [x]\n    for i in x:\n        print(i)\n"
        first = copy_check.functions_of("a.py", (other + equal).encode())
        second = copy_check.functions_of("b.py", equal.encode())
        findings = copy_check.same_name_findings(first + second)
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].lines, (6, 1))

    def test_same_name_same_file_ignored(self):
        body = "def combine(x):\n    a = x + 1\n    b = a * 2\n    c = b - 3\n    return c\n"
        found = copy_check.functions_of("a.py", (body + body).encode())
        self.assertEqual(len(found), 2)
        self.assertEqual(copy_check.same_name_findings(found), [])

    def test_reported_example(self):
        old = FIXTURES / "dead_weight"
        found = copy_check.functions_of(
            "claude/tools/_dead_weight.py", (old / "_dead_weight.py.txt").read_bytes()
        ) + copy_check.functions_of(
            "claude/tools/cycle-stats.py", (old / "cycle-stats.py.txt").read_bytes()
        )
        pair = ("claude/tools/_dead_weight.py", "claude/tools/cycle-stats.py")
        names = [f.name for f in copy_check.same_name_findings(found) if f.files == pair]
        self.assertEqual(names, ["_agent_type", "_result_text"])

    def test_missing_tree_sitter(self):
        code = (
            f"import sys; sys.path.insert(0, {str(TOOLS)!r})\n"
            "import copy_check\n"
            "try:\n"
            "    copy_check.functions_of('a.py', b'x = 1\\n')\n"
            "except copy_check.CopyCheckError as err:\n"
            "    print(err)\n"
        )
        done = subprocess.run(
            [sys.executable, "-S", "-c", code], capture_output=True, text=True, check=True, timeout=60
        )
        self.assertEqual(
            done.stdout.strip(),
            f"tree-sitter is not installed; run: {sys.executable} -m pip install "
            "--require-hashes -r requirements-copy-check.txt",
        )

    def fake_jscpd(self, body: str) -> dict[str, str]:
        """Return an environment whose PATH starts with a folder that holds a fake jscpd."""
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        script = folder / "jscpd"
        script.write_text("#!/bin/sh\n" + body + "\n")
        script.chmod(0o755)
        return {"PATH": f"{folder}{os.pathsep}{os.environ['PATH']}"}

    def block_repo(self, suffix: str, first: str, second: str) -> Path:
        lang = SUFFIX_FOLDERS[suffix]
        ext = LANGUAGES[lang]
        return self.fixture_repo(
            {
                f"{lang}/{first}.{ext}.txt": f"src/{first}{suffix}",
                f"{lang}/{second}.{ext}.txt": f"src/{second}{suffix}",
            }
        )

    def test_jscpd_table(self):
        for suffix in copy_check.CODE_SUFFIXES:
            with self.subTest(suffix), mock.patch.dict(os.environ, JSCPD_PATH):
                repo = self.block_repo(suffix, "block_a", "block_b")
                code = (f"src/block_a{suffix}", f"src/block_b{suffix}")
                found = copy_check.jscpd_findings(repo, code)
                self.assertEqual([f.files for f in found], [code])
                self.assertTrue(any(a.last - a.first + 1 >= 6 for a, _ in found[0].blocks))
        for lang, ext in LANGUAGES.items():
            with self.subTest(lang), mock.patch.dict(os.environ, JSCPD_PATH):
                repo = self.block_repo(f".{ext}", "same_a", "same_b")
                code = (f"src/same_a.{ext}", f"src/same_b.{ext}")
                self.assertEqual(copy_check.jscpd_findings(repo, code), [])

    def test_jscpd_path_with_space(self):
        repo = self.fixture_repo(
            {
                "python/block_a.py.txt": "src/my file.py",
                "python/block_b.py.txt": "src/b.py",
            }
        )
        with mock.patch.dict(os.environ, JSCPD_PATH):
            found = copy_check.jscpd_findings(repo, ("src/my file.py", "src/b.py"))
        self.assertEqual([f.files for f in found], [("src/b.py", "src/my file.py")])

    def test_jscpd_edit_and_move_keep_the_pair(self):
        original = (FIXTURES / "python" / "block_b.py.txt").read_text()
        lines = original.splitlines(keepends=True)
        edited = "".join(lines[:1] + [lines[1].replace("* 1", "* 99")] + lines[2:])
        moved = "".join(f"# n{i}\n" for i in range(5)) + original
        for label, text in (("edit", edited), ("move", moved)):
            with self.subTest(label), mock.patch.dict(os.environ, JSCPD_PATH):
                repo = self.block_repo(".py", "block_a", "block_b")
                (repo / "src" / "block_b.py").write_text(text)
                found = copy_check.jscpd_findings(repo, ("src/block_a.py", "src/block_b.py"))
                self.assertEqual([f.files for f in found], [("src/block_a.py", "src/block_b.py")])

    def test_jscpd_no_files(self):
        repo = self.fixture_repo({})
        with mock.patch.dict(os.environ, self.fake_jscpd("exit 7")):
            self.assertEqual(copy_check.jscpd_findings(repo, []), [])

    def test_jscpd_missing(self):
        repo = self.fixture_repo({"python/block_a.py.txt": "a.py"})
        with mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}):
            with self.assertRaises(copy_check.CopyCheckError) as caught:
                copy_check.jscpd_findings(repo, ["a.py"])
        self.assertEqual(str(caught.exception), "jscpd is not installed; run: npm ci")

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
            "the report file is empty": WRITE_REPORT.format(""),
            "not valid JSON at line 1": WRITE_REPORT.format('{"duplicates": ['),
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

    def lang_repo(self, ext, first, second, entries=()):
        repo = self.block_repo(f".{ext}", first, second)
        write_list(repo, list(entries))
        return repo

    def test_check_table(self):
        for lang, ext in LANGUAGES.items():
            files = (f"src/same_a.{ext}", f"src/same_b.{ext}")
            blocks = (f"src/block_a.{ext}", f"src/block_b.{ext}")
            block_entry = entry("jscpd", blocks)
            cases = {
                "same-name": ("same_a", "same_b", [], 1, 1, "(same-name, 100% similar): combine"),
                "low": ("low_a", "low_b", [], 0, 0, ""),
                "block": ("block_a", "block_b", [], 1, 1, "(jscpd, 100% similar)"),
                "short": ("short_a", "short_b", [], 0, 0, ""),
                "known": ("block_a", "block_b", [block_entry], 0, 0, ""),
            }
            for label, (first, second, entries, code, count, text) in cases.items():
                with self.subTest(f"{lang} {label}"):
                    repo = self.lang_repo(ext, first, second, entries)
                    status, out, _ = run_check(repo)
                    self.assertEqual(status, code, out)
                    self.assertEqual(out.count("new copy "), count, out)
                    self.assertIn(text, out)
            with self.subTest(f"{lang} stale"):
                repo = self.lang_repo(ext, "same_a", "same_b")
                (repo / files[1]).unlink()
                write_list(repo, [entry("same-name", files, "combine")])
                status, out, _ = run_check(repo)
                self.assertEqual(status, 1, out)
                self.assertEqual(out.count("stale entry "), 1, out)
                self.assertEqual(out.count("new copy "), 0, out)
            with self.subTest(f"{lang} lines move"):
                repo = self.lang_repo(ext, "block_a", "block_b", [block_entry])
                second = repo / blocks[1]
                second.write_text("\n" * 5 + second.read_text())
                self.assertEqual(run_check(repo)[0], 0)
            with self.subTest(f"{lang} literal change"):
                repo = self.lang_repo(ext, "block_a", "block_b", [block_entry])
                first = repo / blocks[0]
                lines = first.read_text().splitlines(keepends=True)
                head, _, tail = lines[1].rpartition("1")
                lines[1] = head + "7" + tail
                first.write_text("".join(lines))
                self.assertEqual(run_check(repo)[0], 0)
            with self.subTest(f"{lang} untracked"):
                repo = self.lang_repo(ext, "same_a", "same_b")
                subprocess.run(["git", "add", files[0]], cwd=repo, check=True)
                status, out, _ = run_check(repo)
                self.assertEqual(status, 1, out)
                self.assertEqual(out.count("new copy "), 1, out)

    def test_check_same_name_text(self):
        repo = self.lang_repo("py", "same_a", "same_b")
        key = copy_check.key_of("same-name", ("src/same_a.py", "src/same_b.py"), "combine")
        copy_id = copy_check.id_of(key)
        status, out, _ = run_check(repo)
        self.assertEqual(status, 1)
        self.assertEqual(
            out,
            f"new copy {copy_id} (same-name, 100% similar): combine\n"
            "  src/same_a.py:1 (no KNOWLEDGE.md covers this file)\n"
            "  src/same_b.py:1 (no KNOWLEDGE.md covers this file)\n"
            "  Move the code to the owner module of this knowledge (see the map),\n"
            f'  or keep both copies: copy_check.py keep {copy_id} --reason "<why the copies stay apart>"\n'
            "copy check: 1 new copies, 0 stale entries, 0 map findings (2 files, 0 known copies)\n",
        )

    def test_check_jscpd_text(self):
        repo = self.lang_repo("py", "block_a", "block_b")
        (repo / "src" / "KNOWLEDGE.md").write_text(
            "<!-- describes: src/ | verified_at: abc -->\n\n- the block: `src/block_a.py`\n"
        )
        with mock.patch.dict(os.environ, JSCPD_PATH):
            found = copy_check.jscpd_findings(repo, ("src/block_a.py", "src/block_b.py"))
        copy_id = copy_check.id_of(copy_check.key_of("jscpd", found[0].files, None))
        expected = [f"new copy {copy_id} (jscpd, 100% similar)"]
        for first, second in found[0].blocks:
            for place in (first, second):
                count = place.last - place.first + 1
                expected.append(
                    f"  {place.path}:{place.first}-{place.last} ({count} lines) (map: src/KNOWLEDGE.md)"
                )
        expected += [
            "  Move the code to the owner module of this knowledge (see the map),",
            f'  or keep both copies: copy_check.py keep {copy_id} --reason "<why the copies stay apart>"',
            "copy check: 1 new copies, 0 stale entries, 0 map findings (2 files, 0 known copies)",
        ]
        status, out, _ = run_check(repo)
        self.assertEqual(status, 1)
        self.assertEqual(out.splitlines(), expected)

    def test_check_stale_text(self):
        repo = self.fixture_repo({})
        (repo / "a.py").write_text("x = 1\n")
        same = entry("same-name", ("a.py", "gone.py"), "_parse_time")
        block = entry("jscpd", ("a.py", "gone.py"))
        write_list(repo, [same, block])
        status, out, _ = run_check(repo)
        tail = (
            "  If a file was renamed: copy_check.py move <old-path> <new-path>\n"
            "  If the copy is gone: copy_check.py prune\n"
        )
        self.assertEqual(status, 1)
        self.assertEqual(
            out,
            f"stale entry {same['id']} (same-name: _parse_time): the copy no longer exists\n"
            "  a.py\n  gone.py (not found)\n"
            + tail
            + f"stale entry {block['id']} (jscpd): the copy no longer exists\n"
            "  a.py\n  gone.py (not found)\n"
            + tail
            + "copy check: 0 new copies, 2 stale entries, 0 map findings (1 files, 2 known copies)\n",
        )

    def test_check_rename_hint(self):
        old = entry("jscpd", ("src/block_a.py", "src/block_b.py"))
        repo = self.lang_repo("py", "block_a", "block_b", [old])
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
        base = entry("jscpd", ("a.py", "b.py"))
        same = entry("same-name", ("a.py", "b.py"), "n")
        shapes = {
            "not an object": "x",
            "missing field reason": {k: v for k, v in base.items() if k != "reason"},
            "unknown field extra": {**base, "extra": 1},
            "kind must be jscpd or same-name": {**base, "kind": "other"},
            "files must be two different paths in sorted order": {**base, "files": ["b.py", "a.py"]},
            "a same-name entry needs a name": {k: v for k, v in same.items() if k != "name"},
            "a jscpd entry has no name": {**base, "name": "n"},
            "status must be found or kept": {**base, "status": "other"},
            "a kept entry needs a reason": {**base, "status": "kept", "reason": ""},
            "a found entry has an empty reason": {**base, "reason": "why"},
            f"id does not match the key; expected {base['id']}": {**base, "id": "00000000"},
        }
        shape = "known-copies.json has no valid shape: "
        tail = "; fix the file or restore it from git"
        cases = {
            "known-copies.json does not exist; run copy_check.py init once for this project": None,
            "known-copies.json is not valid JSON at line 1" + tail: "{",
            shape + "not an object" + tail: "[]",
            shape + "entries is not a list" + tail: json.dumps({"version": 1, "entries": {}}),
            "known-copies.json has version 2; this copy_check.py reads versions 1 to 1; "
            "copy the current copy_check.py from the harness": json.dumps({"version": 2, "entries": []}),
        }
        for problem, raw in shapes.items():
            text = json.dumps({"version": 1, "entries": [raw]})
            cases[f"known-copies.json: entry 1 has no valid shape: {problem}{SHAPE_TAIL}"] = text
        duplicate = json.dumps({"version": 1, "entries": [base, base]})
        cases[f"known-copies.json: entry 2 has no valid shape: the key is the key of entry 1{SHAPE_TAIL}"] = duplicate
        for expected, text in cases.items():
            with self.subTest(expected):
                repo = self.fixture_repo({})
                if text is not None:
                    (repo / "known-copies.json").write_text(text)
                status, out, _ = run_check(repo)
                self.assertEqual((status, out), (2, expected + "\n"))

    def test_map_findings(self):
        repo = self.fixture_repo({})
        (repo / ".gitignore").write_text("build/\n")
        (repo / "pkg").mkdir()
        (repo / "build").mkdir()
        (repo / "pkg" / "a.py").write_text("x = 1\n")
        (repo / "build" / "out.py").write_text("x = 1\n")
        (repo / "pkg" / "KNOWLEDGE.md").write_text(
            "<!-- describes: pkg/ | verified_at: abc -->\n"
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

    def test_map_of(self):
        maps = frozenset({"KNOWLEDGE.md", "a/KNOWLEDGE.md"})
        self.assertEqual(copy_check.map_of("a/b/c.py", maps), "a/KNOWLEDGE.md")
        self.assertIsNone(copy_check.map_of("x.py", frozenset()))
        self.assertEqual(copy_check.map_of("a/b/c.py", frozenset({"KNOWLEDGE.md"})), "KNOWLEDGE.md")

    def test_repo_before_the_subcommand(self):
        repo = self.lang_repo("py", "same_a", "same_b")
        elsewhere = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, elsewhere, ignore_errors=True)
        done = subprocess.run(
            [sys.executable, str(TOOLS / "copy_check.py"), "--repo", str(repo), "check"],
            capture_output=True,
            text=True,
            cwd=elsewhere,
            env={**os.environ, **JSCPD_PATH},
            timeout=60,
        )
        status, out, _ = run_check(repo)
        self.assertEqual(done.returncode, status)
        self.assertEqual(done.stdout, out)

    def test_empty_repository(self):
        repo = self.fixture_repo({})
        (repo / "README.md").write_text("text\n")
        write_list(repo, [])
        status, out, _ = run_check(repo, self.fake_jscpd("exit 7"))
        self.assertEqual((status, out), (0, NO_COPIES + "\n"))

    def test_progress_line(self):
        repo = self.lang_repo("py", "block_a", "block_b")
        env = self.fake_jscpd(
            "sleep 0.3; while [ \"$1\" != --output ]; do shift; done; "
            "printf '%s' '{\"duplicates\": [], \"statistics\": {}}' > \"$2/jscpd-report.json\""
        )
        err = io.StringIO()
        with (
            mock.patch.dict(os.environ, env),
            mock.patch.object(copy_check, "PROGRESS_SECONDS", 0.05),
            contextlib.redirect_stderr(err),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            status = copy_check.main(["check", "--repo", str(repo)])
        self.assertEqual(status, 0)
        self.assertIn("copy check: 2 of 2 files read", err.getvalue())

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
        repo = self.write_repo([], "same_a", "same_b")
        status, out, _ = run_command(repo, "keep", same["id"], "--reason", "Two formats")
        self.assertEqual((status, out), (0, f"copy {same['id']} kept: Two formats\n"))
        kept = entry("same-name", SAME_FILES, "combine", "kept", "Two formats")
        self.assertEqual(read_list(repo), [kept])
        self.assertEqual(run_check(repo)[0], 0)
        refused = (1, f"no new copy and no found entry has the id {same['id']}; "
                   "run copy_check.py check for the ids\n")
        self.assertEqual(run_command(repo, "keep", same["id"], "--reason", "x")[:2], refused)
        repo = self.write_repo([same], "same_a", "same_b")
        status, _, _ = run_command(repo, "keep", same["id"], "--reason", "Two formats")
        self.assertEqual(status, 0)
        self.assertEqual(read_list(repo), [kept])
        before = (repo / "known-copies.json").read_bytes()
        status, out, _ = run_command(repo, "keep", "deadbeef", "--reason", "x")
        self.assertEqual(status, 1)
        self.assertEqual(
            out,
            "no new copy and no found entry has the id deadbeef; "
            "run copy_check.py check for the ids\n",
        )
        for reason in ("", "   "):
            with self.subTest(reason=reason):
                status, out, _ = run_command(repo, "keep", same["id"], "--reason", reason)
                self.assertEqual(status, 1)
                self.assertEqual(out, "--reason is empty; write why the copies stay apart\n")
        self.assertEqual((repo / "known-copies.json").read_bytes(), before)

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
        block = entry("jscpd", BLOCK_FILES)
        renamed_files = ("src/block_a.py", "src/renamed_b.py")

        def moved_repo(entries):
            repo = self.write_repo(entries, "block_a", "block_b")
            (repo / "src" / "block_b.py").rename(repo / "src" / "renamed_b.py")
            (repo / "src" / "notes.txt").write_text("notes\n")
            return repo

        with self.subTest("rename"):
            kept = entry("jscpd", BLOCK_FILES, status="kept", reason="Two formats")
            repo = moved_repo([kept])
            status, out, _ = run_command(repo, "move", "src/block_b.py", "src/renamed_b.py")
            self.assertEqual(
                (status, out),
                (0, "moved src/block_b.py to src/renamed_b.py in 1 entries\n"),
            )
            expected = entry("jscpd", renamed_files, status="kept", reason="Two formats")
            self.assertEqual(read_list(repo), [expected])
            self.assertEqual(run_check(repo)[0], 0)
        other = entry("jscpd", renamed_files)
        refusals = {
            "no entry": (
                [block],
                ("src/none.py", "src/renamed_b.py"),
                "no entry names src/none.py",
            ),
            "not in list": (
                [block],
                ("src/block_b.py", "src/notes.txt"),
                "src/notes.txt is not in the file list (missing, ignored or not a code file)",
            ),
            "same key": (
                [block, other],
                ("src/block_b.py", "src/renamed_b.py"),
                f"moving src/block_b.py to src/renamed_b.py gives entry {block['id']} "
                f"the key of entry {other['id']}; "
                "run copy_check.py prune or edit the two entries",
            ),
            "one file twice": (
                [block],
                ("src/block_b.py", "src/block_a.py"),
                f"moving src/block_b.py to src/block_a.py gives entry {block['id']} "
                "one file twice",
            ),
        }
        for label, (entries, paths, text) in refusals.items():
            with self.subTest(label):
                repo = moved_repo(entries)
                before = (repo / "known-copies.json").read_bytes()
                status, out, _ = run_command(repo, "move", *paths)
                self.assertEqual((status, out), (1, text + "\n"))
                self.assertEqual((repo / "known-copies.json").read_bytes(), before)

    def test_lock_refusal(self):
        repo = self.write_repo([entry("same-name", SAME_FILES, "combine")], "same_a", "same_b")
        (repo / "known-copies.json.lock").write_text("")
        commands = (
            ("init",),
            ("keep", "deadbeef", "--reason", "x"),
            ("prune",),
            ("move", "src/same_a.py", "src/same_b.py"),
        )
        for command in commands:
            with self.subTest(command[0]):
                status, out, _ = run_command(repo, *command)
                self.assertEqual((status, out), (1, LOCK_TEXT + "\n"))
                self.assertTrue((repo / "known-copies.json.lock").exists())
        self.assertEqual(run_check(repo)[0], 0)

    def test_files_changed_during_run(self):
        repo = self.write_repo([], "same_a", "same_b")
        before = (repo / "known-copies.json").read_bytes()
        report = "printf '%s' '{\"duplicates\": []}' > \"$2/jscpd-report.json\""
        env = self.fake_jscpd(
            'echo "# more" >> src/same_a.py; '
            f'while [ "$1" != --output ]; do shift; done; {report}'
        )
        status, out, _ = run_command(repo, "prune", env=env)
        self.assertEqual((status, out), (1, "files changed during the run; run the command again\n"))
        self.assertEqual((repo / "known-copies.json").read_bytes(), before)
        self.assertFalse((repo / "known-copies.json.lock").exists())

    def test_write_stops_halfway(self):
        repo = self.write_repo([entry("jscpd", SAME_FILES)], "same_a", "same_b")
        before = (repo / "known-copies.json").read_bytes()
        out = io.StringIO()
        with (
            mock.patch.dict(os.environ, JSCPD_PATH),
            mock.patch.object(copy_check.os, "replace", side_effect=OSError("disk full")),
            contextlib.redirect_stdout(out),
        ):
            status = copy_check.main(["prune", "--repo", str(repo)])
        self.assertEqual(status, 2)
        self.assertIn("copy check: unexpected error: OSError: disk full", out.getvalue())
        self.assertEqual((repo / "known-copies.json").read_bytes(), before)
        left = sorted(p.name for p in repo.glob("known-copies.*"))
        self.assertEqual(left, ["known-copies.json"])

    def test_harness_has_its_maps(self):
        for folder in ("claude/tools", "claude/hooks"):
            with self.subTest(folder=folder):
                lines = (REPO / folder / "KNOWLEDGE.md").read_text().splitlines()
                self.assertRegex(
                    lines[0], rf"<!-- describes: {folder}/ \| verified_at: [0-9a-f]{{7,}} -->"
                )
                for module in sorted((REPO / folder).glob("_*.py")):
                    named = [line for line in lines if line.endswith(f"`{folder}/{module.name}`")]
                    self.assertEqual(len(named), 1, module.name)
        self.assertEqual(copy_check.map_findings(REPO, copy_check.list_files(REPO)), [])

    def test_help_has_the_setup_steps(self):
        done = subprocess.run(
            [sys.executable, str(TOOLS / "copy_check.py"), "--help"],
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(done.returncode, 0)
        for step in SETUP_STEPS:
            self.assertIn(step, done.stdout)


if __name__ == "__main__":
    unittest.main()
