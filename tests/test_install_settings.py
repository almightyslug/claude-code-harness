"""Merge rules, load, sandbox check and write of settings.json."""
from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

from tests.helpers import REPO

_spec = importlib.util.spec_from_file_location("install_home_settings", REPO / "install_home" / "settings.py")
assert _spec and _spec.loader
settings = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(settings)

H1 = {"matcher": "", "hooks": [{"type": "command", "command": "a"}]}
H2 = {"matcher": "", "hooks": [{"type": "command", "command": "b"}]}


class SettingsTest(unittest.TestCase):
    def test_merge_table(self):
        cases = (
            ("object keys merge", {"a": {"x": 1}}, {"a": {"y": 2}}, {"a": {"x": 1, "y": 2}}),
            ("scalar replaces", {"theme": "light"}, {"theme": "dark"}, {"theme": "dark"}),
            ("array appends", {"l": [1]}, {"l": [2]}, {"l": [1, 2]}),
            ("equal item once", {"l": [1, {"a": 1}]}, {"l": [{"a": 1}, 3]}, {"l": [1, {"a": 1}, 3]}),
            ("hook list", {"hooks": {"SessionStart": [H1]}}, {"hooks": {"SessionStart": [H1, H2]}},
             {"hooks": {"SessionStart": [H1, H2]}}),
            ("new key", {}, {"x": None}, {"x": None}),
        )
        for name, harness, personal, expected in cases:
            with self.subTest(name):
                self.assertEqual(settings.merge(harness, personal), expected)

if __name__ == "__main__":
    unittest.main()
