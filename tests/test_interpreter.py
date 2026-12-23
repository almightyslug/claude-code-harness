"""Tests start Python files with the interpreter that runs the suite."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
PATH_PYTHON = re.compile(r'"python3"\s*(,|if\b)')


class InterpreterTest(unittest.TestCase):
if __name__ == "__main__":
    unittest.main()
