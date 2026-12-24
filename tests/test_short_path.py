"""short-path.py tells whether the uncommitted change of a repository may skip the development cycle."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.helpers import GIT_ENV, TOOLS, git_repo, write

TOOL = TOOLS / "short-path.py"
ENV = {**os.environ, **GIT_ENV}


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
        for old, new in mv:
            (repo / new).parent.mkdir(parents=True, exist_ok=True)
            (repo / old).rename(repo / new)
        for path, text in (change or {}).items():
            write(repo, path, lines_of(path, text.count("\n")))
        if stage:
            git(repo, "add", "--", *stage)
        return repo

    def run_tool(self, repo: Path, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(TOOL), "--repo", str(repo), *args],
                              capture_output=True, text=True, env=ENV, timeout=60)

    def assert_open(self, cp: subprocess.CompletedProcess, stdout: str) -> None:
        self.assertEqual((cp.returncode, cp.stderr, cp.stdout), (0, "", stdout + "\n"))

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
            ("instructions need no test", lambda: self.repo({"claude/agents/a.md": "x\n" * 10}),
             "short path: ok: instructions 1 file 10 lines; 10 of 150 code lines"),
            ("lock file of any size", lambda: self.repo({"package-lock.json": "x\n" * 5000}),
             "short path: ok: generated 1 file; 0 of 150 code lines"),
            ("pure move of code", lambda: self.repo(base={"src/a.py": "x\n" * 20}, mv=(("src/a.py", "src/b.py"),)),
             "short path: ok: code 1 file 0 lines; 0 of 150 code lines"),
            ("space and non-ASCII", lambda: self.repo({"src/my file.py": "x\n", "tests/test_my.py": "x\n",
                                                       "docs/заметка.md": "x\n"}),
             "short path: ok: code 1 file 1 line, test 1 file 1 line, content 1 file; 1 of 150 code lines"),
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
            ("fix without a test", "fix", {"src/a.py": "x\n"}, {}, 1, [], [no_test]),
            ("refactor without a test", "refactor", {"src/a.py": "x\n"}, {}, 0, [ok_code], []),
            ("refactor edits an existing test", "refactor", {"src/a.py": "x\n", "tests/test_a.py": "x\n" * 6},
             {"tests/test_a.py": "x\n" * 5}, 1, [],
             ["short path refused: a refactor change keeps the existing tests; it changes tests/test_a.py"]),
            ("fix edits an existing test", "fix", {"src/a.py": "x\n", "tests/test_a.py": "x\n" * 6},
             {"tests/test_a.py": "x\n" * 5}, 0,
             ["short path: ok: code 1 file 1 line, test 1 file 1 line; 1 of 150 code lines"], []),
        ]
        for name, change_type, change, base, code, out, err in rows:
            with self.subTest(name):
                cp = self.run_tool(self.repo(change, base=base), "--type", change_type)
                self.assertEqual((cp.returncode, cp.stdout.splitlines(), cp.stderr.splitlines()), (code, out, err))

    def test_151_code_lines_are_refused(self):
        cp = self.run_tool(self.repo({"src/a.py": "x\n" * 100, "site/a.css": "x\n" * 40,
                                      "claude/agents/a.md": "x\n" * 11, "tests/test_a.py": "x\n"}))
        self.assertEqual((cp.returncode, cp.stdout, cp.stderr.splitlines()), (1, "", [
            "short path refused: 151 changed lines in code, markup and instruction files "
            "(code 100, markup 40, instructions 11); the limit is 150"]))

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
            ("four guard files", lambda: self.repo({
                **{f"claude/hooks/h{i}.py": "x\n" for i in range(4)}, "tests/test_a.py": "x\n"}), 1,
             [], ["short path refused: 4 guard files; the limit of the guarded entry is 3"]),
            ("21 guard lines", lambda: self.repo({"claude/hooks/a.py": "x\n" * 21, "tests/test_a.py": "x\n"}), 1,
             [], ["short path refused: 21 changed lines in guard files; the limit of the guarded entry is 20"]),
            ("guard code without a test", lambda: self.repo({"claude/hooks/bash_guard.py": "x\n", "src/a.py": "x\n"}),
             1, [], ["short path refused: no test file is in the change; these code files need one: "
                     "claude/hooks/bash_guard.py, src/a.py"]),
            ("a hook that leaves its folder", lambda: self.repo(base={"claude/hooks/a.py": "x\n" * 5},
                                                                mv=(("claude/hooks/a.py", "src/a.py"),)), 3,
             ["guard src/a.py 0", "other 0 0"], open3),
        ]
        for name, build, code, out, err in rows:
            with self.subTest(name):
                cp = self.run_tool(build())
                self.assertEqual((cp.returncode, cp.stdout.splitlines(), cp.stderr.splitlines()), (code, out, err))

    def test_approve(self):
        with self.subTest("guarded entry"):
            cp = self.run_tool(self.repo({"claude/settings.json": "x\n" * 3}), "approve")
            self.assertEqual((cp.returncode, cp.stdout, cp.stderr),
                             (0, "short path: ok: guarded entry; commit the change now\n", ""))

        with self.subTest("21 guard lines"):
            cp = self.run_tool(self.repo({"claude/hooks/a.py": "x\n" * 21, "tests/test_a.py": "x\n"}), "approve")
            self.assertEqual((cp.returncode, cp.stdout, cp.stderr.splitlines()), (1, "", [
                "short path refused: the change no longer goes through the guarded entry; run short-path.py again",
                "short path refused: 21 changed lines in guard files; the limit of the guarded entry is 20"]))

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

    def reverted(self, added: dict[str, int]) -> tuple[Path, str]:
        """Commit the added files (path -> line count) then revert that commit without a commit."""
        repo = self.repo()
        for path, count in added.items():
            write(repo, path, lines_of(path, count))
        git(repo, "add", "--", *added)
        git(repo, "commit", "-q", "-m", "change")
        short = git(repo, "rev-parse", "--short", "HEAD").strip()
        git(repo, "revert", "--no-commit", "HEAD")
        return repo, short

    def test_revert(self):
        big = {"src/big.py": 300, "tests/test_big.py": 20}
        def plus_untracked() -> tuple[Path, str]:
            repo, short = self.reverted(big)
            write(repo, "notes/x.py", lines_of("notes/x.py", 1))
            return repo, short

        rows = [
            ("plain revert", lambda: self.reverted(big), 0,
             ["short path: ok, revert of {short}: code 1 file 300 lines, test 1 file 20 lines"], []),
            ("revert plus an untracked file", plus_untracked, 1, [],
             ["short path refused: the change is not a plain revert of {short}; it also changes notes/x.py",
              "short path refused: 301 changed lines in code, markup and instruction files "
              "(code 301, markup 0, instructions 0); the limit is 150"]),
            ("revert of a large guard change", lambda: self.reverted({"claude/hooks/a.py": 30}), 1, [],
             ["short path refused: 30 changed lines in guard files; the limit of the guarded entry is 20"]),
        ]
        for name, build, code, out, err in rows:
            with self.subTest(name):
                repo, short = build()
                cp = self.run_tool(repo)
                self.assertEqual(
                    (cp.returncode, cp.stdout.splitlines(), cp.stderr.splitlines()),
                    (code, [line.format(short=short) for line in out], [line.format(short=short) for line in err]),
                )


if __name__ == "__main__":
    unittest.main()
