"""Tests start Python files with the interpreter that runs the suite."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
PATH_PYTHON = re.compile(r'"python3"\s*(,|if\b)')


class InterpreterTest(unittest.TestCase):
    def test_no_python3_from_path(self):
        offenders = [
            f"{path.name}:{number}"
            for path in sorted(TESTS.glob("*.py"))
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
            if PATH_PYTHON.search(line)
        ]
        self.assertEqual(offenders, [])


if __name__ == "__main__":
    unittest.main()
