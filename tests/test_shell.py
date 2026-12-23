from __future__ import annotations

import sys
import unittest

from tests.helpers import HOOKS

sys.path.insert(0, str(HOOKS))

from _shell import (  # noqa: E402
    ParseError,
    command_word,
    expand,
    normalize,
    parse,
    resolve_cwd,
    substitutions,
)


def words(command: str) -> list[list[str]]:
    return [seg.argv for seg in parse(command)]


class ParseTest(unittest.TestCase):
class CommandWordTest(unittest.TestCase):
    def first(self, command: str) -> list[str]:
        return command_word(parse(command)[0])

class NormalizeTest(unittest.TestCase):
class ResolveCwdTest(unittest.TestCase):
class ExpandTest(unittest.TestCase):
class SubstitutionsTest(unittest.TestCase):
if __name__ == "__main__":
    unittest.main()
