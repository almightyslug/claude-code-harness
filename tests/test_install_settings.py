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

    def test_merge_leaves_the_inputs_unchanged(self):
        harness = {"a": {"l": [1]}}
        personal = {"a": {"l": [2]}, "b": [3]}
        merged = settings.merge(harness, personal)
        merged["a"]["l"].append(9)
        merged["b"].append(9)
        self.assertEqual(harness, {"a": {"l": [1]}})
        self.assertEqual(personal, {"a": {"l": [2]}, "b": [3]})

    def test_type_mismatch_table(self):
        cases = (
            ({"hooks": {}}, {"hooks": []}, "hooks", "the harness value is an object, the personal value is an array"),
            ({"a": {"b": [1]}}, {"a": {"b": "x"}}, "a.b",
             "the harness value is an array, the personal value is a string"),
            ({"a": 1}, {"a": {"b": 1}}, "a", "the harness value is a number, the personal value is an object"),
        )
        for harness, personal, key_path, defect in cases:
            with self.subTest(key_path):
                with self.assertRaises(settings.SettingsError) as ctx:
                    settings.merge(harness, personal)
                self.assertEqual(ctx.exception.key_path, key_path)
                self.assertEqual(ctx.exception.defect, defect)

    def test_load_table(self):
        cases = (
            ("empty", "", "top level", "the file is empty"),
            ("blank", "  \n", "top level", "the file is empty"),
            ("syntax", '{\n  "a": \n}', "line 3", "not valid JSON ("),
            ("array", "[]", "top level", "the value is not an object"),
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            self.assertIsNone(settings.load(path, "/h"))
            for name, text, key_path, defect in cases:
                with self.subTest(name):
                    path.write_text(text)
                    with self.assertRaises(settings.SettingsError) as ctx:
                        settings.load(path, "/h")
                    self.assertEqual(ctx.exception.key_path, key_path)
                    self.assertTrue(ctx.exception.defect.startswith(defect), ctx.exception.defect)

    def test_home_with_quote_and_backslash(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            path.write_text('{"p": "__HOME__/x"}')
            self.assertEqual(settings.load(path, '/Users/a"b\\c'), {"p": '/Users/a"b\\c/x'})

    def test_widening_table(self):
        cases = (
            ({"sandbox": {}}, "sandbox"),
            ({"permissions": {"additionalDirectories": ["/x"]}}, "permissions.additionalDirectories"),
            ({"permissions": {"allow": ["Edit(/x/**)"]}}, "permissions.allow: Edit(/x/**)"),
            ({"permissions": {"allow": ["Write(/x)"]}}, "permissions.allow: Write(/x)"),
            ({"permissions": {"allow": ["Bash(ls:*)", "Read(/x)"]}}, None),
        )
        for data, key in cases:
            with self.subTest(key):
                self.assertEqual(settings.widening(data), key)

    def test_auto_mode_environment(self):
        harness = {"autoMode": {"environment": ["h"]}}
        live = {"autoMode": {"environment": ["l"]}}
        personal = {"autoMode": {"environment": ["p"]}}
        self.assertEqual(settings.final(harness, personal, live)["autoMode"]["environment"], ["p"])
        self.assertEqual(settings.final(harness, {}, live)["autoMode"]["environment"], ["l"])
        self.assertNotIn("environment", settings.final({"autoMode": {}}, None, None)["autoMode"])

    def test_write_is_atomic_and_formatted(self):
        value = {"a": ["é", {"b": 1}]}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            settings.write(path, value)
            self.assertEqual([p.name for p in Path(tmp).iterdir()], ["settings.json"])
            self.assertEqual(path.read_text(), json.dumps(value, indent=2, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    unittest.main()
