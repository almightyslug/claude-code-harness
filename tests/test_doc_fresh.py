"""Tests of doc-fresh.py, the freshness check of living documents."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.helpers import GIT_ENV, TOOLS, git_repo

TOOL = TOOLS / "doc-fresh.py"
ENV = {**os.environ, **GIT_ENV}


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, env=ENV, check=True, capture_output=True, text=True).stdout


def commit(repo: Path, files: dict[str, str], message: str = "change") -> str:
    for rel, text in files.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        git(repo, "add", rel)
    git(repo, "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "--short", "HEAD").strip()


def run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(TOOL), *args], capture_output=True, text=True, env=ENV, timeout=60)


class DocFreshTest(unittest.TestCase):
    def setUp(self):
        self.repo = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)
        git_repo(self.repo)
        self.base = commit(self.repo, {"services/server/main.rs": "fn main() {}\n", "README.md": "# R\n"})

    def doc(self, folders: str = "services/server/", verified_at: str | None = None) -> str:
        return f"<!-- describes: {folders} | verified_at: {verified_at or self.base} -->\n# Architecture\n"

    def stale(self) -> subprocess.CompletedProcess:
        return run("stale", str(self.repo))

    def test_no_living_document_is_fresh(self):
        result = self.stale()
        self.assertEqual((result.returncode, result.stdout), (0, ""))

    def test_a_document_with_no_change_in_its_folders_is_fresh(self):
        commit(self.repo, {"services/server/ARCHITECTURE.md": self.doc(), "README.md": "# R2\n"})
        result = self.stale()
        self.assertEqual((result.returncode, result.stdout), (0, ""))

    def test_a_change_in_a_described_folder_makes_the_document_stale(self):
        commit(self.repo, {"docs/ARCHITECTURE.md": self.doc("services/ libs/")})
        commit(self.repo, {"services/server/main.rs": "fn main() { run() }\n", "libs/a/lib.rs": "\n"})
        result = self.stale()
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout.splitlines(), [
            f"docs/ARCHITECTURE.md is stale; changed since verified_at {self.base}:",
            "  libs/a/lib.rs",
            "  services/server/main.rs",
        ])

    def test_a_change_of_the_document_itself_keeps_it_fresh(self):
        commit(self.repo, {"services/server/ARCHITECTURE.md": self.doc()})
        commit(self.repo, {"services/server/ARCHITECTURE.md": self.doc() + "More.\n"})
        self.assertEqual(self.stale().returncode, 0)

    def test_a_change_of_another_living_document_keeps_it_fresh(self):
        commit(self.repo, {"docs/ARCHITECTURE.md": self.doc("services/")})
        commit(self.repo, {"services/server/ARCHITECTURE.md": self.doc()})
        result = self.stale()
        self.assertEqual((result.returncode, result.stdout), (0, ""))

    def test_bad_headers(self):
        rows = [
            ("<!-- describes: services/server/ -->\n", "the first line is not"),
            ("<!-- describes: services/server | verified_at: {base} -->\n", "each ending with /"),
            ("<!-- describes:  | verified_at: {base} -->\n", "each ending with /"),
            ("<!-- describes: services/ | verified_at: 0000000 -->\n", "is not a commit of this repository"),
            ("<!-- describes: services/ | verified_at:  -->\n", "verified_at: <empty> is not a commit"),
            ("<!-- describes: services/ | verified_at: main -->\n", "is not a commit of this repository"),
        ]
        for text, cause in rows:
            with self.subTest(text=text):
                commit(self.repo, {"docs/A.md": text.format(base=self.base)})
                result = self.stale()
                self.assertEqual(result.returncode, 1)
                self.assertTrue(result.stdout.startswith("docs/A.md: "), result.stdout)
                self.assertIn(cause, result.stdout)

    def test_an_untracked_document_and_a_header_after_line_one_are_ignored(self):
        (self.repo / "NOTES.md").write_text(self.doc("services/", "0000000"))
        commit(self.repo, {"docs/B.md": "# B\n" + self.doc("services/", "0000000")})
        self.assertEqual(self.stale().returncode, 0)

    def test_stamp_writes_the_head_commit_and_makes_the_document_fresh(self):
        commit(self.repo, {"docs/ARCHITECTURE.md": self.doc("services/")})
        head = commit(self.repo, {"services/server/main.rs": "changed\n"})
        self.assertEqual(self.stale().returncode, 1)
        result = run("stamp", str(self.repo), "docs/ARCHITECTURE.md")
        self.assertEqual((result.returncode, result.stdout.strip()), (0, head))
        text = (self.repo / "docs/ARCHITECTURE.md").read_text()
        self.assertEqual(text, f"<!-- describes: services/ | verified_at: {head} -->\n# Architecture\n")
        commit(self.repo, {"docs/ARCHITECTURE.md": text}, "stamp")
        self.assertEqual(self.stale().returncode, 0)

    def test_stamp_refuses_a_document_without_a_header(self):
        result = run("stamp", str(self.repo), "README.md")
        self.assertEqual(result.returncode, 1)
        self.assertIn("README.md: no header line", result.stdout)

    def test_usage(self):
        result = run("check")
        self.assertEqual(result.returncode, 2)
        self.assertIn("usage: doc-fresh.py", result.stderr)


if __name__ == "__main__":
    unittest.main()
