"""Tests of the copy check tool."""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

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
BODY4 = "    a = 1\n    b = 2\n    c = 3\n    return a\n"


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


if __name__ == "__main__":
    unittest.main()
