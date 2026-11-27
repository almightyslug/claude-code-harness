"""edge-questions.py: the validate and stale commands on a profile."""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.helpers import TOOLS, git_repo

TOOL = TOOLS / "edge-questions.py"
PROFILE_NAME = "project-profile.yaml"
OLD_FORMAT_LINE = ("project-profile.yaml: format 1 is not supported; rewrite the profile in "
                   "format 2 (see ~/.claude/skills/edge-cases/profile-format.md)")


def missing_library_line(package):
    return f"profile check needs the Python package {package}; run: python3 -m pip install {package}"


def load_tool():
    spec = importlib.util.spec_from_file_location("edge_questions", TOOL)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class CliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def run_tool(self, *args, env=None):
        return subprocess.run([sys.executable, str(TOOL), *args],
                              capture_output=True, text=True, env=env)

    def write_text(self, text):
        path = self.dir / PROFILE_NAME
        path.write_text(text, encoding="utf-8")
        return path

    def test_cli_validate_exit_codes(self):
        from tests.test_edge_freshness import PROFILE_TEXT, write_schema_copy
        write_schema_copy(self.dir)
        text = PROFILE_TEXT.replace("zones: {}", "zones: {office: {access: local}}")
        ok = self.run_tool("validate", str(self.write_text(text)))
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
        bad = self.run_tool("validate", str(self.write_text(text.replace("schema: 2", "schema: 3"))))
        self.assertEqual(bad.returncode, 1)
        self.assertIn("schema: 3 is not supported, use 2", bad.stdout)

    def run_without_module(self, module, package):
        fake = self.dir / "fake"
        fake.mkdir()
        (fake / f"{module}.py").write_text(f'raise ImportError("no {module}")\n')
        env = {**os.environ, "PYTHONPATH": str(fake)}
        r = self.run_tool("validate", "x.yaml", env=env)
        self.assertEqual(r.returncode, 2)
        self.assertEqual(r.stderr.strip(), missing_library_line(package))

    def test_missing_pyyaml_message(self):
        self.run_without_module("yaml", "pyyaml")

    def test_missing_jsonschema_message(self):
        self.run_without_module("jsonschema", "jsonschema")

    def test_old_format_line(self):
        from tests.test_edge_freshness import commit_file
        git_repo(self.dir)
        for name, text in (("schema 1", "schema: 1\nlanguages: [en]\n"),
                           ("inputs key", "schema: 2\ninputs: []\n")):
            with self.subTest(name):
                commit_file(self.dir, PROFILE_NAME, text)
                for args in (("validate", str(self.dir / PROFILE_NAME)), ("stale", str(self.dir))):
                    r = self.run_tool(*args)
                    self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                    self.assertEqual(r.stdout.strip(), OLD_FORMAT_LINE)

    def test_stale_checks_the_profile(self):
        from tests.test_edge_freshness import PROFILE_TEXT, commit_file, write_schema_copy
        git_repo(self.dir)
        write_schema_copy(self.dir)
        commit_file(self.dir, PROFILE_NAME, PROFILE_TEXT + "owner: me\n")
        self.run_tool("stamp", str(self.dir))
        commit_file(self.dir, "src/a.py", "x = 1\n")
        r = self.run_tool("stale", str(self.dir))
        self.assertEqual(r.returncode, 1)
        self.assertEqual(r.stdout.strip(), "profile: unknown key owner")


if __name__ == "__main__":
    unittest.main()
