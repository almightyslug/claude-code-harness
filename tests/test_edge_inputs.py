"""edge-questions.py: a bad or missing input file ends in a defect line, never a traceback."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.helpers import TOOLS, git_repo
from tests.test_edge_freshness import COPY_NAME, PROFILE_TEXT, commit_file, git, write_schema_copy

TOOL = TOOLS / "edge-questions.py"


def run_tool(*args, env=None):
    return subprocess.run([sys.executable, str(TOOL), *args], capture_output=True, text=True,
                          env=env)


class BadInputFileTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)

    def write(self, name, text):
        path = self.dir / name
        path.write_text(text, encoding="utf-8")
        return path

    def assertDefectLine(self, cp, code=1):
        self.assertEqual(cp.returncode, code, cp.stdout + cp.stderr)
        self.assertNotIn("Traceback", cp.stderr)
        self.assertTrue(cp.stdout.strip(), "a defect line is expected")
        for line in cp.stdout.splitlines():
            self.assertFalse(line.startswith(COPY_NAME), line)

    def test_validate_missing_file(self):
        self.assertDefectLine(run_tool("validate", str(self.dir / "none.yaml")))

    def test_validate_malformed_yaml(self):
        path = self.write("p.yaml", "a: [unclosed\n")
        self.assertDefectLine(run_tool("validate", str(path)))

    def test_validate_unhashable_values(self):
        variants = {
            "list flow start": PROFILE_TEXT.replace("flows: {}", "flows: {a: {from: [x], to: b}}"),
            "list written name": PROFILE_TEXT.replace(
                "flows: {}", "flows: {a: {from: b, to: c, writes: [[x]]}}"),
            "list kept name": PROFILE_TEXT.replace(
                "components: {}",
                "components: {a: {kind: datastore, zone: z, transactional: true, keeps: [[x]]}}"),
        }
        write_schema_copy(self.dir)
        for name, text in variants.items():
            with self.subTest(name):
                path = self.write("p.yaml", text)
                self.assertDefectLine(run_tool("validate", str(path)))

    def test_stale_without_profile(self):
        repo = self.dir / "repo"
        repo.mkdir()
        git_repo(repo)
        self.assertDefectLine(run_tool("stale", str(repo)))

    def test_stale_with_non_mapping_profile(self):
        repo = self.dir / "repo"
        repo.mkdir()
        git_repo(repo)
        commit_file(repo, "project-profile.yaml", "- a\n- b\n")
        self.assertDefectLine(run_tool("stale", str(repo)))

    def test_select_missing_files(self):
        repo = self.dir / "repo"
        repo.mkdir()
        git_repo(repo)
        inputs = self.write("inputs.yaml", "flows: {}\n")
        out = self.dir / "q.json"
        cp = run_tool("select", str(repo), "--inputs", str(inputs), "--out", str(out))
        self.assertDefectLine(cp)
        commit_file(repo, "project-profile.yaml", PROFILE_TEXT)
        write_schema_copy(repo)
        cp = run_tool("select", str(repo), "--inputs", str(self.dir / "none.yaml"),
                      "--out", str(out))
        self.assertDefectLine(cp)
        bad = self.write("bad.yaml", "a: [unclosed\n")
        cp = run_tool("select", str(repo), "--inputs", str(bad), "--out", str(out))
        self.assertDefectLine(cp)
        self.assertFalse(out.exists())

    def test_cyrillic_file_under_c_locale(self):
        text = PROFILE_TEXT.replace("zones: {}", "zones: {office: {access: local, description: café staff}}")
        path = self.write("p.yaml", text)
        write_schema_copy(self.dir)
        env = {**os.environ, "LC_ALL": "C", "LANG": "C", "PYTHONUTF8": "0",
               "PYTHONCOERCECLOCALE": "0"}
        cp = run_tool("validate", str(path), env=env)
        self.assertEqual(cp.returncode, 0, cp.stdout + cp.stderr)

    def test_upper_case_verified_at_is_one_verdict(self):
        repo = self.dir / "repo"
        repo.mkdir()
        git_repo(repo)
        commit_file(repo, "a.txt", "a\n")
        head = git(repo, "rev-parse", "--short", "HEAD").upper()
        commit_file(repo, "project-profile.yaml", PROFILE_TEXT.replace("abcdef0", head))
        write_schema_copy(repo)
        profile = repo / "project-profile.yaml"
        self.assertEqual(run_tool("validate", str(profile)).returncode, 0)
        cp = run_tool("stale", str(repo))
        self.assertEqual(cp.returncode, 0, cp.stdout + cp.stderr)
