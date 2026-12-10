"""short-path.py tells whether the uncommitted change of a repository may skip the development cycle."""
from __future__ import annotations

import importlib.util
import io
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from tests.helpers import GIT_ENV, TOOLS, git_repo, write

TOOL = TOOLS / "short-path.py"
CONFIG = TOOLS / "short-path.toml"
ENV = {**os.environ, **GIT_ENV}

sys.path.insert(0, str(TOOLS))
_spec = importlib.util.spec_from_file_location("short_path", TOOL)
assert _spec and _spec.loader
sp = importlib.util.module_from_spec(_spec)
sys.modules["short_path"] = sp
_spec.loader.exec_module(sp)


def lines_of(path: str, count: int) -> str:
    """Return count lines that no other file of a test repository holds; -M pairs files of equal content."""
    return "".join(f"{path} {i}\n" for i in range(count))


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, env=ENV, check=True, capture_output=True, text=True).stdout


class ShortPathTest(unittest.TestCase):
    def temp_dir(self) -> Path:
        folder = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        return folder

    def repo(
        self,
        change: dict[str, str] | None = None,
        *,
        base: dict[str, str] | None = None,
        attributes: str | None = None,
        delete: tuple[str, ...] = (),
        git_mv: tuple[tuple[str, str], ...] = (),
        mv: tuple[tuple[str, str], ...] = (),
        stage: tuple[str, ...] = (),
    ) -> Path:
        """Build a repository with a base commit, then apply the change; text values give a line count only."""
        repo = git_repo(self.temp_dir())
        committed = dict(base or {})
        for path, text in committed.items():
            write(repo, path, lines_of(path, text.count("\n")))
        if attributes is not None:
            write(repo, ".gitattributes", attributes)
            committed[".gitattributes"] = attributes
        if committed:
            git(repo, "add", "--", *committed)
            git(repo, "commit", "-q", "-m", "base")
        for path in delete:
            (repo / path).unlink()
        for old, new in git_mv:
            (repo / new).parent.mkdir(parents=True, exist_ok=True)
            git(repo, "mv", old, new)
        for old, new in mv:
            (repo / new).parent.mkdir(parents=True, exist_ok=True)
            (repo / old).rename(repo / new)
        for path, text in (change or {}).items():
            write(repo, path, lines_of(path, text.count("\n")))
        if stage:
            git(repo, "add", "--", *stage)
        return repo

    def run_tool(self, repo: Path, tool: Path = TOOL, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(tool), "--repo", str(repo)],
            capture_output=True, text=True, env=env or ENV, timeout=60,
        )

    def run_args(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(TOOL), *args], capture_output=True, text=True, env=ENV, timeout=60)

    def assert_open(self, cp: subprocess.CompletedProcess, stdout: str) -> None:
        self.assertEqual((cp.returncode, cp.stderr, cp.stdout), (0, "", stdout + "\n"))

    def test_kind_table(self):
        config = sp.load_config(CONFIG)
        rows = [
            ("tests/test_a.py", "test"), ("pkg/tests/data.json", "test"), ("lib/a.test.mjs", "test"),
            ("web/a.spec.ts", "test"), ("pkg/a_test.go", "test"), ("tests/fixtures/x.md", "test"),
            ("package-lock.json", "generated"), ("web/pnpm-lock.yaml", "generated"), ("Cargo.lock", "generated"),
            ("SKILL.md", "instructions"), ("claude/agents/implementer.md", "instructions"),
            ("claude/skills/a/b/SKILL.md", "instructions"), ("claude/skills/a/ref/notes.md", "instructions"),
            ("claude/workflow/plan.md", "instructions"), ("docs/CLAUDE.md", "instructions"),
            ("claude/HARNESS.md", "instructions"),
            ("claude/STYLE.md", "instructions"), ("claude/practices/python.md", "instructions"),
            ("requirements-dev.txt", "markup"), ("site/index.html", "markup"), ("site/a.astro", "markup"),
            ("claude/settings.json", "markup"), ("config.toml", "markup"), ("logo.svg", "markup"),
            ("README.md", "content"), ("docs/notes.txt", "content"), ("img/a.webp", "content"),
            ("src/a.py", "code"), ("Makefile", "code"), ("claude/hooks/x.py", "code"), ("lib.rs", "code"),
        ]
        for path, expected in rows:
            with self.subTest(path):
                self.assertEqual(sp.base_kind(path, config, set()), expected)

    def test_generated_by_attribute_of_head(self):
        line = "gen/** linguist-generated\n"
        cp = self.run_tool(self.repo({"gen/a.py": "x\n" * 300}, attributes=line))
        self.assertEqual((cp.returncode, cp.stderr), (0, ""), cp.stdout)
        self.assertTrue(cp.stdout.startswith("short path: ok: generated 1 file"), cp.stdout)

        repo = self.repo({"gen/a.py": "x\n" * 300})
        write(repo, ".gitattributes", line)
        cp = self.run_tool(repo)
        self.assertEqual((cp.returncode, cp.stdout), (1, ""), cp.stderr)
        self.assertIn("short path refused: 301 changed lines in code, markup and instruction files "
                      "(code 301, markup 0, instructions 0); the limit is 150", cp.stderr.splitlines())

    def test_generated_only_from_head(self):
        line = "big.py linguist-generated\n"

        def info_attributes() -> tuple[Path, dict[str, str]]:
            repo = self.repo({"big.py": "x\n" * 300}, base={"README.md": "x\n"})
            write(repo, git(repo, "rev-parse", "--git-path", "info/attributes").strip(), line)
            return repo, ENV

        def global_attributes_file() -> tuple[Path, dict[str, str]]:
            folder = self.temp_dir()
            write(folder, "attributes", line)
            write(folder, "gitconfig", f"[core]\n\tattributesFile = {folder / 'attributes'}\n")
            repo = self.repo({"big.py": "x\n" * 300}, base={"README.md": "x\n"})
            return repo, {**ENV, "GIT_CONFIG_GLOBAL": str(folder / "gitconfig")}

        refused = ["short path refused: 300 changed lines in code, markup and instruction files "
                   "(code 300, markup 0, instructions 0); the limit is 150",
                   "short path refused: no test file is in the change; these code files need one: big.py"]
        for name, build in (("info/attributes", info_attributes), ("core.attributesFile", global_attributes_file)):
            with self.subTest(name):
                repo, env = build()
                cp = self.run_tool(repo, env=env)
                self.assertEqual((cp.returncode, cp.stdout, cp.stderr.splitlines()), (1, "", refused))

    def test_move_kinds(self):
        config = sp.load_config(CONFIG)
        rows = [
            ("README.md", "src/a.py", 0, ("code", 0)), ("src/a.py", "docs/a.md", 0, ("code", 0)),
            ("tests/t.py", "tests/u.py", 0, ("test", 0)), ("src/a.py", "src/b.py", 2, ("code", 2)),
            ("src/a.py", "claude/hooks/a.py", 0, ("guard", 0)), ("claude/hooks/a.py", "src/a.py", 0, ("guard", 0)),
        ]
        for old, new, edit, expected in rows:
            with self.subTest(f"{old} -> {new}"):
                repo = self.repo(base={old: "x\n" * 20}, mv=((old, new),))
                with (repo / new).open("a") as handle:
                    handle.write(lines_of(f"edit {new}", edit))
                with sp.temp_index(repo) as env:
                    stats = sp.numstat(repo, env)
                self.assertEqual(stats, [((old, new), edit)])
                generated = sp.generated_paths(repo, [old, new], config.attribute)
                entry = sp.classify(stats[0][0], stats[0][1], config, generated)
                self.assertEqual((entry.kind, entry.lines), expected)
                self.assertEqual(entry.path, new)

    def test_open_changes(self):
        writing = {f"src/content/writing/p{i}.md": "x\n" * 40 for i in range(12)}
        rows = [
            ("asnt.me writing section", lambda: self.repo({
                **writing, "src/pages/writing/index.astro": "x\n" * 60, "src/styles/writing.css": "x\n" * 50,
                "src/components/Card.astro": "x\n" * 30}),
             "short path: ok: markup 3 files 140 lines, content 12 files; 140 of 150 code lines"),
            ("code with a test", lambda: self.repo({"src/a.py": "x\n" * 40, "src/b.py": "x\n",
                                                    "tests/test_a.py": "x\n" * 30}),
             "short path: ok: code 2 files 41 lines, test 1 file 30 lines; 41 of 150 code lines"),
            ("many test files", lambda: self.repo({f"tests/test_{i}.py": "x\n" * 100 for i in range(15)}),
             "short path: ok: test 15 files 1500 lines; 0 of 150 code lines"),
            ("exactly the limit", lambda: self.repo({"src/a.py": "x\n" * 150, "tests/test_a.py": "x\n"}),
             "short path: ok: code 1 file 150 lines, test 1 file 1 line; 150 of 150 code lines"),
            ("instructions need no test", lambda: self.repo({"claude/agents/a.md": "x\n" * 10}),
             "short path: ok: instructions 1 file 10 lines; 10 of 150 code lines"),
            ("lock file of any size", lambda: self.repo({"package-lock.json": "x\n" * 5000}),
             "short path: ok: generated 1 file; 0 of 150 code lines"),
            ("pure move of code", lambda: self.repo(base={"src/a.py": "x\n" * 20}, mv=(("src/a.py", "src/b.py"),)),
             "short path: ok: code 1 file 0 lines; 0 of 150 code lines"),
            ("deleted test only", lambda: self.repo(base={"tests/test_a.py": "x\n" * 5}, delete=("tests/test_a.py",)),
             "short path: ok: test 1 file 5 lines; 0 of 150 code lines"),
            ("space and non-ASCII", lambda: self.repo({"src/my file.py": "x\n", "tests/test_my.py": "x\n",
                                                       "docs/заметка.md": "x\n"}),
             "short path: ok: code 1 file 1 line, test 1 file 1 line, content 1 file; 1 of 150 code lines"),
            ("move by git mv", lambda: self.repo(base={"src/a.py": "x\n" * 20}, git_mv=(("src/a.py", "src/b.py"),)),
             "short path: ok: code 1 file 0 lines; 0 of 150 code lines"),
        ]
        for name, build, expected in rows:
            with self.subTest(name):
                self.assert_open(self.run_tool(build()), expected)

    def test_change_types(self):
        feat = "short path refused: a feat change adds new behavior; it needs the full cycle"
        no_test = "short path refused: no test file is in the change; these code files need one: src/a.py"
        ok_code = "short path: ok: code 1 file 1 line; 1 of 150 code lines"
        rows = [
            ("feat with a test", "feat", {"src/a.py": "x\n", "tests/test_a.py": "x\n"}, {}, 1, [], [feat]),
            ("feat of text only", "feat", {"docs/a.md": "x\n"}, {}, 1, [], [feat]),
            ("fix without a test", "fix", {"src/a.py": "x\n"}, {}, 1, [], [no_test]),
            ("no type is fix", None, {"src/a.py": "x\n"}, {}, 1, [], [no_test]),
            ("refactor without a test", "refactor", {"src/a.py": "x\n"}, {}, 0, [ok_code], []),
            ("perf without a test", "perf", {"src/a.py": "x\n"}, {}, 0, [ok_code], []),
            ("refactor with a new test", "refactor", {"src/a.py": "x\n", "tests/test_b.py": "x\n"}, {}, 0,
             ["short path: ok: code 1 file 1 line, test 1 file 1 line; 1 of 150 code lines"], []),
            ("refactor edits an existing test", "refactor", {"src/a.py": "x\n", "tests/test_a.py": "x\n" * 6},
             {"tests/test_a.py": "x\n" * 5}, 1, [],
             ["short path refused: a refactor change keeps the existing tests; it changes tests/test_a.py"]),
            ("revert without a test", "revert", {"src/a.py": "x\n"}, {}, 0, [ok_code], []),
            ("fix edits an existing test", "fix", {"src/a.py": "x\n", "tests/test_a.py": "x\n" * 6},
             {"tests/test_a.py": "x\n" * 5}, 0,
             ["short path: ok: code 1 file 1 line, test 1 file 1 line; 1 of 150 code lines"], []),
            ("test edits an existing test", "test", {"tests/test_a.py": "x\n" * 6}, {"tests/test_a.py": "x\n" * 5}, 0,
             ["short path: ok: test 1 file 1 line; 0 of 150 code lines"], []),
        ]
        for name, change_type, change, base, code, out, err in rows:
            with self.subTest(name):
                repo = self.repo(change, base=base)
                args = [sys.executable, str(TOOL), "--repo", str(repo)] + (["--type", change_type] if change_type else [])
                cp = subprocess.run(args, capture_output=True, text=True, env=ENV, timeout=60)
                self.assertEqual((cp.returncode, cp.stdout.splitlines(), cp.stderr.splitlines()), (code, out, err))

    def test_refactor_moves_tests(self):
        refused = "short path refused: a refactor change keeps the existing tests; it changes tests/test_b.py"
        rows = [("moved and edited", 1, 1, [], [refused]),
                ("moved only", 0, 0, ["short path: ok: test 1 file 0 lines; 0 of 150 code lines"], [])]
        for name, edit, code, out, err in rows:
            with self.subTest(name):
                repo = self.repo(base={"tests/test_a.py": "x\n" * 20}, git_mv=(("tests/test_a.py", "tests/test_b.py"),))
                with (repo / "tests/test_b.py").open("a") as handle:
                    handle.write(lines_of("edit", edit))
                cp = self.run_args("--repo", str(repo), "--type", "refactor")
                self.assertEqual((cp.returncode, cp.stdout.splitlines(), cp.stderr.splitlines()), (code, out, err))

    def test_unknown_change_type(self):
        cp = self.run_args("--type", "feature")
        self.assertEqual(cp.returncode, 2)
        self.assertIn("invalid choice", cp.stderr)

    def test_refused_changes(self):
        rows = [
            ("no change", lambda: self.repo({}), ["short path refused: there is no uncommitted change"]),
            ("one line over", lambda: self.repo({"src/a.py": "x\n" * 100, "site/a.css": "x\n" * 40,
                                                 "claude/agents/a.md": "x\n" * 11, "tests/test_a.py": "x\n"}),
             ["short path refused: 151 changed lines in code, markup and instruction files "
              "(code 100, markup 40, instructions 11); the limit is 150"]),
            ("code without a test", lambda: self.repo({"src/b.py": "x\n", "src/a.py": "x\n", "README.md": "x\n"}),
             ["short path refused: no test file is in the change; these code files need one: src/a.py, src/b.py"]),
            ("a moved test does not count", lambda: self.repo({"src/a.py": "x\n"}, base={"tests/t.py": "x\n" * 5},
                                                              mv=(("tests/t.py", "tests/u.py"),)),
             ["short path refused: no test file is in the change; these code files need one: src/a.py"]),
            ("a large file", lambda: self.repo({"src/a.py": "x\n" * 10000, "tests/test_a.py": "x\n"}),
             ["short path refused: 10000 changed lines in code, markup and instruction files "
              "(code 10000, markup 0, instructions 0); the limit is 150"]),
        ]
        for name, build, expected in rows:
            with self.subTest(name):
                cp = self.run_tool(build())
                self.assertEqual((cp.returncode, cp.stdout), (1, ""), cp.stderr)
                self.assertEqual(cp.stderr.splitlines(), expected)

    def test_guarded_entry(self):
        def stage_fix() -> Path:
            repo = self.repo({"tests/test_fix.py": "x\n"}, base={"claude/tools/stage.py": "x\n" * 10})
            old = lines_of("claude/tools/stage.py", 10).splitlines(keepends=True)
            write(repo, "claude/tools/stage.py", "".join(old[:8]) + "new 1\nnew 2\n")
            return repo

        open3 = ["short path: open through the guarded entry; send the full diff to the reviewer sub-agent, "
                 "then run short-path.py approve for the owner's approval"]
        rows = [
            ("stage.py fix", stage_fix, 3, ["guard claude/tools/stage.py 4", "other 1 1"], open3),
            ("settings needs no test", lambda: self.repo({"claude/settings.json": "x\n" * 3}), 3,
             ["guard claude/settings.json 3", "other 0 0"], open3),
            ("CI workflow", lambda: self.repo({".github/workflows/t.yml": "x\n" * 5, "README.md": "x\n"}), 3,
             ["guard .github/workflows/t.yml 5", "other 1 1"], open3),
            ("three guard files, 20 lines", lambda: self.repo({
                "claude/hooks/a.py": "x\n" * 10, "claude/hooks/b.py": "x\n" * 5,
                "claude/tools/stage.py": "x\n" * 5, "tests/test_a.py": "x\n"}), 3,
             ["guard claude/hooks/a.py 10", "guard claude/hooks/b.py 5", "guard claude/tools/stage.py 5",
              "other 1 1"], open3),
            ("four guard files", lambda: self.repo({
                **{f"claude/hooks/h{i}.py": "x\n" for i in range(4)}, "tests/test_a.py": "x\n"}), 1,
             [], ["short path refused: 4 guard files; the limit of the guarded entry is 3"]),
            ("21 guard lines", lambda: self.repo({"claude/hooks/a.py": "x\n" * 21, "tests/test_a.py": "x\n"}), 1,
             [], ["short path refused: 21 changed lines in guard files; the limit of the guarded entry is 20"]),
            ("guard code without a test", lambda: self.repo({"claude/hooks/bash_guard.py": "x\n", "src/a.py": "x\n"}),
             1, [], ["short path refused: no test file is in the change; these code files need one: "
                     "claude/hooks/bash_guard.py, src/a.py"]),
            ("the config itself", lambda: self.repo({"claude/tools/short-path.toml": "x\n" * 2}), 3,
             ["guard claude/tools/short-path.toml 2", "other 0 0"], open3),
            ("a deleted hook", lambda: self.repo({"tests/test_x.py": "x\n"}, base={"hooks/gone.py": "x\n"},
                                                 delete=("hooks/gone.py",)), 3,
             ["guard hooks/gone.py 1", "other 1 1"], open3),
            ("pure move of a hook", lambda: self.repo(base={"claude/hooks/a.py": "x\n" * 5},
                                                      mv=(("claude/hooks/a.py", "claude/hooks/b.py"),)), 3,
             ["guard claude/hooks/b.py 0", "other 0 0"], open3),
            ("a lock file next to a guard change", lambda: self.repo({
                "claude/settings.json": "x\n", "package-lock.json": "x\n" * 500, "README.md": "x\n" * 4}), 3,
             ["guard claude/settings.json 1", "other 2 4"], open3),
        ]
        for name, build, code, out, err in rows:
            with self.subTest(name):
                cp = self.run_tool(build())
                self.assertEqual((cp.returncode, cp.stdout.splitlines(), cp.stderr.splitlines()), (code, out, err))

    def test_approve(self):
        ok = "short path: ok: guarded entry; commit the change now\n"
        no_longer = "short path refused: the change no longer goes through the guarded entry; run short-path.py again"
        guarded = self.repo({"claude/settings.json": "x\n" * 3})
        for name, args in (("action last", ("--repo", str(guarded), "approve")),
                           ("action first", ("approve", "--repo", str(guarded)))):
            with self.subTest(name):
                cp = self.run_args(*args)
                self.assertEqual((cp.returncode, cp.stdout, cp.stderr), (0, ok, ""))

        with self.subTest("no guard file"):
            repo = self.repo({"src/a.py": "x\n", "tests/test_a.py": "x\n"})
            normal = self.run_tool(repo)
            cp = self.run_args("approve", "--repo", str(repo))
            self.assertEqual((cp.returncode, cp.stdout, cp.stderr.splitlines()), (1, normal.stdout, [no_longer]))

        with self.subTest("21 guard lines"):
            repo = self.repo({"claude/hooks/a.py": "x\n" * 21, "tests/test_a.py": "x\n"})
            cp = self.run_args("approve", "--repo", str(repo))
            self.assertEqual((cp.returncode, cp.stdout, cp.stderr.splitlines()), (1, "", [
                no_longer,
                "short path refused: 21 changed lines in guard files; the limit of the guarded entry is 20"]))

        with self.subTest("outside a repository"):
            cp = self.run_args("approve", "--repo", str(self.temp_dir()))
            self.assertEqual((cp.returncode, cp.stdout), (2, ""))
            self.assertTrue(cp.stderr.startswith("short-path.py:"), cp.stderr)

    def test_git_states(self):
        with self.subTest("subfolder"):
            repo = self.repo({"src/a.py": "x\n", "tests/test_a.py": "x\n"})
            top = self.run_tool(repo)
            self.assert_open(top, "short path: ok: code 1 file 1 line, test 1 file 1 line; 1 of 150 code lines")
            self.assertEqual(self.run_tool(repo / "src").stdout, top.stdout)

        with self.subTest("worktree"):
            repo = self.repo({"src/a.py": "x\n" * 7}, base={"README.md": "x\n"})
            worktree = self.temp_dir() / "wt"
            git(repo, "worktree", "add", "-q", "-b", "wt", str(worktree))
            write(worktree, "claude/agents/a.md", lines_of("claude/agents/a.md", 4))
            self.assert_open(self.run_tool(worktree),
                             "short path: ok: instructions 1 file 4 lines; 4 of 150 code lines")

        with self.subTest("staged then edited"):
            repo = self.repo({"src/a.py": "x\n" * 5, "tests/test_a.py": "x\n"}, stage=("src/a.py",))
            with (repo / "src/a.py").open("a") as handle:
                handle.write(lines_of("edit", 3))
            self.assert_open(self.run_tool(repo),
                             "short path: ok: code 1 file 8 lines, test 1 file 1 line; 8 of 150 code lines")

        with self.subTest("a name that looks like a pathspec"):
            repo = self.repo({":weird.py": "x\n", "tests/test_w.py": "x\n"})
            self.assert_open(self.run_tool(repo),
                             "short path: ok: code 1 file 1 line, test 1 file 1 line; 1 of 150 code lines")

        with self.subTest("index unchanged"):
            repo = self.repo({"src/a.py": "x\n", "tests/test_a.py": "x\n", "src/new.py": "x\n"},
                             base={"src/old.py": "x\n"}, stage=("src/a.py",))
            index = repo / git(repo, "rev-parse", "--git-path", "index").strip()

            def state() -> tuple[str, str, bytes, int]:
                # Without --no-optional-locks, git status of the test itself can rewrite the index.
                return (git(repo, "--no-optional-locks", "status", "--porcelain"),
                        git(repo, "--no-optional-locks", "diff", "--cached", "--name-only"),
                        index.read_bytes(), index.stat().st_mtime_ns)

            before = state()
            self.assertEqual(self.run_tool(repo).returncode, 0)
            after = state()
            self.assertEqual(after, before)
            self.assertIn("?? src/new.py", after[0].splitlines())

        with self.subTest("no commit"):
            folder = self.temp_dir()
            git(folder, "init", "-q", "-b", "main")
            cp = self.run_tool(folder)
            self.assertEqual((cp.returncode, cp.stdout), (2, ""))
            self.assertEqual(cp.stderr, "short-path.py: the repository has no commit; "
                                        "commit once, then run short-path.py again\n")

    def test_config_errors(self):
        valid = CONFIG.read_text()
        no_markup_patterns = valid.split("[kinds.markup]\n")
        rest = no_markup_patterns[1].split("\n\n", 1)
        empty_patterns = f"{no_markup_patterns[0]}[kinds.markup]\npatterns = []\n\n{rest[1]}"
        limits_end = valid.index("\n\n")
        limits_scalar = "limits = 3" + valid[limits_end:]
        rows = [
            ("empty", "  \n", "the file is empty"),
            ("syntax", "[limits\n", "not valid TOML: "),
            ("unknown top key", valid + "\n[extra]\n", "unknown key extra"),
            ("unknown kind", valid + '\n[kinds.docs]\npatterns = ["*.rst"]\n', "unknown kind docs"),
            ("kind guard", valid + '\n[kinds.guard]\npatterns = ["x"]\n', "unknown kind guard"),
            ("kind code", valid + '\n[kinds.code]\npatterns = ["x"]\n', "unknown kind code"),
            ("unknown kind key", valid.replace("[kinds.content]", "[kinds.content]\nlimit = 3"),
             "unknown key kinds.content.limit"),
            ("missing limit", valid.replace("guard_lines = 20\n", ""), "missing key limits.guard_lines"),
            ("bool limit", valid.replace("guard_files = 3", "guard_files = true"),
             "limits.guard_files must be a whole number of 0 or more"),
            ("negative limit", valid.replace("code_lines = 150", "code_lines = -1"),
             "limits.code_lines must be a whole number of 0 or more"),
            ("empty patterns", empty_patterns, "kinds.markup.patterns must be a list of patterns"),
            ("limits not a table", limits_scalar, "limits must be a table"),
            ("unknown limit", valid.replace("guard_lines = 20", "guard_lines = 20\nfile_limit = 5"),
             "unknown key limits.file_limit"),
            ("missing kind", valid.split("[kinds.content]")[0], "missing key kinds.content"),
            ("attribute not a string", valid.replace('attribute = "linguist-generated"', "attribute = 1"),
             "kinds.generated.attribute must be a string"),
        ]
        repo = self.repo({})
        for name, text, problem in rows:
            with self.subTest(name):
                copy = self.temp_dir()
                for tool in ("short-path.py", "guard_paths.py"):
                    shutil.copyfile(TOOLS / tool, copy / tool)
                (copy / "short-path.toml").write_text(text)
                cp = self.run_tool(repo, copy / "short-path.py")
                self.assertEqual((cp.returncode, cp.stdout), (2, ""), cp.stderr)
                self.assertIn(f"short-path.py: {copy}/short-path.toml: {problem}", cp.stderr)
                self.assertTrue(cp.stderr.endswith(". Fix the file, then run short-path.py again.\n"), cp.stderr)
                self.assertEqual(len(cp.stderr.splitlines()), 1, cp.stderr)

        with self.subTest("missing file"):
            with self.assertRaisesRegex(sp.ConfigError, "short-path.toml: the file does not exist"):
                sp.load_config(self.temp_dir() / "short-path.toml")

    def test_old_git(self):
        bin_dir = self.temp_dir()
        fake = bin_dir / "git"
        fake.write_text(
            "#!/bin/sh\n"
            'case "$1" in --version|version) echo "git version 2.39.0"; exit 0;; esac\n'
            f'exec {shutil.which("git")} "$@"\n'
        )
        fake.chmod(0o755)
        env = {**ENV, "PATH": f"{bin_dir}{os.pathsep}{ENV['PATH']}"}
        cp = self.run_tool(self.repo({"src/a.py": "x\n"}), env=env)
        self.assertEqual((cp.returncode, cp.stdout), (2, ""))
        self.assertEqual(cp.stderr, "short-path.py: Git 2.40 or later is needed (found 2.39.0)\n")

    def test_progress_line(self):
        buf = io.StringIO()
        self.assertEqual(sp.with_progress(lambda: time.sleep(0.3) or 7, 0.05, buf, 12), 7)
        self.assertEqual(buf.getvalue(), "short-path.py: counting the lines of 12 files\n")

        buf = io.StringIO()
        self.assertEqual(sp.with_progress(lambda: 7, 1.0, buf, 12), 7)
        self.assertEqual(buf.getvalue(), "")

        def fail() -> int:
            raise ValueError("work failed")

        buf = io.StringIO()
        with self.assertRaises(ValueError):
            sp.with_progress(fail, 0.1, buf, 12)
        time.sleep(0.2)
        self.assertEqual(buf.getvalue(), "")

    def reverted(self, added: dict[str, int], *, base: dict[str, str] | None = None) -> tuple[Path, str]:
        """Commit the added files (path -> line count) on top of a base, then revert that commit without a commit."""
        repo = self.repo(base=base)
        for path, count in added.items():
            write(repo, path, lines_of(path, count))
        git(repo, "add", "--", *added)
        git(repo, "commit", "-q", "-m", "change")
        short = git(repo, "rev-parse", "--short", "HEAD").strip()
        git(repo, "revert", "--no-commit", "HEAD")
        return repo, short

    def test_revert(self):
        open3 = ["short path: open through the guarded entry; send the full diff to the reviewer sub-agent, "
                 "then run short-path.py approve for the owner's approval"]
        big = {"src/big.py": 300, "tests/test_big.py": 20}
        colour = self.temp_dir() / "gitconfig"
        colour.write_text("[color]\n\tui = always\n[diff]\n\tmnemonicPrefix = true\n")
        colour_env = {**ENV, "GIT_CONFIG_GLOBAL": str(colour)}

        def plain() -> tuple[Path, str]:
            return self.reverted(big)

        def plus_untracked() -> tuple[Path, str]:
            repo, short = self.reverted(big)
            write(repo, "notes/x.py", lines_of("notes/x.py", 1))
            return repo, short

        def small_plus_edit() -> tuple[Path, str]:
            repo, short = self.reverted({"notes/a.md": 5}, base={"README.md": "x\n" * 3})
            with (repo / "README.md").open("a") as handle:
                handle.write(lines_of("edit", 1))
            return repo, short

        def plus_indent_edit() -> tuple[Path, str]:
            repo = self.repo(base={"src/a.py": "x\n" * 200})
            write(repo, "src/a.py", lines_of("new", 200))
            git(repo, "commit", "-q", "-am", "change")
            short = git(repo, "rev-parse", "--short", "HEAD").strip()
            git(repo, "revert", "--no-commit", "HEAD")
            restored = (repo / "src/a.py").read_text()
            write(repo, "src/a.py", restored.replace("src/a.py 5\n", "    src/a.py 5\n"))
            return repo, short

        def root_commit() -> tuple[Path, str]:
            repo = self.temp_dir()
            git(repo, "init", "-q", "-b", "main")
            write(repo, "src/a.py", lines_of("src/a.py", 200))
            git(repo, "add", "--", "src/a.py")
            git(repo, "commit", "-q", "-m", "root")
            short = git(repo, "rev-parse", "--short", "HEAD").strip()
            (repo / "src/a.py").unlink()
            (repo / git(repo, "rev-parse", "--git-path", "REVERT_HEAD").strip()).write_text(
                git(repo, "rev-parse", "HEAD"))
            return repo, short

        def outside_history() -> tuple[Path, str]:
            repo = self.repo(base={"README.md": "x\n"})
            for path, count in big.items():
                write(repo, path, lines_of(path, count))
            tree_env = {**ENV, "GIT_INDEX_FILE": str(self.temp_dir() / "index")}

            def tree_git(*args: str) -> str:
                return subprocess.run(["git", *args], cwd=repo, env=tree_env, check=True,
                                      capture_output=True, text=True).stdout.strip()

            head_tree = git(repo, "rev-parse", "HEAD^{tree}").strip()
            tree_git("read-tree", "HEAD")
            tree_git("add", "--", *big)
            with_files = tree_git("write-tree")
            parent = git(repo, "commit-tree", with_files, "-p", "HEAD", "-m", "p").strip()
            outside = git(repo, "commit-tree", head_tree, "-p", parent, "-m", "x").strip()
            (repo / git(repo, "rev-parse", "--git-path", "REVERT_HEAD").strip()).write_text(outside + "\n")
            return repo, outside

        two_lines = ["short path refused: the change is not a plain revert of {short}; it also changes notes/x.py",
                     "short path refused: 301 changed lines in code, markup and instruction files "
                     "(code 301, markup 0, instructions 0); the limit is 150"]
        plain_out = ["short path: ok, revert of {short}: code 1 file 300 lines, test 1 file 20 lines"]
        rows = [
            ("plain revert", plain, ENV, 0, plain_out, []),
            ("revert plus an untracked file", plus_untracked, ENV, 1, [], two_lines),
            ("small revert plus an edit", small_plus_edit, ENV, 0,
             ["short path: ok: content 2 files; 0 of 150 code lines"], []),
            ("revert plus an indentation edit", plus_indent_edit, ENV, 1, [],
             ["short path refused: the change is not a plain revert of {short}; it also changes src/a.py",
              "short path refused: 400 changed lines in code, markup and instruction files "
              "(code 400, markup 0, instructions 0); the limit is 150",
              "short path refused: no test file is in the change; these code files need one: src/a.py"]),
            ("revert of a guard change", lambda: self.reverted({"claude/hooks/a.py": 10}), ENV, 3,
             ["guard claude/hooks/a.py 10", "other 0 0"], open3),
            ("revert of a large guard change", lambda: self.reverted({"claude/hooks/a.py": 30}), ENV, 1, [],
             ["short path refused: 30 changed lines in guard files; the limit of the guarded entry is 20"]),
            ("REVERT_HEAD of a root commit", root_commit, ENV, 0,
             ["short path: ok, revert of {short}: code 1 file 200 lines"], []),
            ("colour and mnemonic prefixes on", plain, colour_env, 0, plain_out, []),
            ("colour on, revert plus an untracked file", plus_untracked, colour_env, 1, [], two_lines),
            ("REVERT_HEAD names a commit outside the history", outside_history, ENV, 1, [],
             ["short path refused: 300 changed lines in code, markup and instruction files "
              "(code 300, markup 0, instructions 0); the limit is 150"]),
        ]
        for name, build, env, code, out, err in rows:
            with self.subTest(name):
                repo, short = build()
                cp = self.run_tool(repo, env=env)
                self.assertEqual(
                    (cp.returncode, cp.stdout.splitlines(), cp.stderr.splitlines()),
                    (code, [line.format(short=short) for line in out], [line.format(short=short) for line in err]),
                )

    def test_differing_paths(self):
        same = "diff --git a/z b/z\nindex 111..222 100644\n--- a/z\n+++ b/z\n@@ -1 +1 @@\n-a\n+b\n"
        change = (same + "diff --git a/x b/x\nnew file mode 100644\nindex 0..1\n@@ -0,0 +1 @@\n+x\n"
                  "diff --git a/y b/y\nindex 3..4 100644\n@@ -1 +1 @@\n-p\n+q\n")
        reverse = same + "diff --git a/y b/y\nindex 3..4 100644\n@@ -1 +1 @@\n-p\n+r\n"
        self.assertEqual(sp.differing_paths(change, reverse), ["x", "y"])
        index_only = same.replace("111..222", "aaa..bbb")
        self.assertEqual(sp.differing_paths(same, index_only), [])

    def test_rule_lives_in_guard_paths(self):
        text = TOOL.read_text()
        self.assertIn("from guard_paths import is_guard", text)
        self.assertNotIn("GUARD_NAMES", text)

    def test_outside_a_repository(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        cp = self.run_tool(folder)
        self.assertEqual(cp.returncode, 2)
        self.assertIn("short-path.py:", cp.stderr)


if __name__ == "__main__":
    unittest.main()
