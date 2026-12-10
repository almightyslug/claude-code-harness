from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from tests.helpers import REPO

sys.path.insert(0, str(REPO / "claude" / "tools"))
import _transcripts  # noqa: E402

NOON_UTC = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc).timestamp()


class ParseTimeTest(unittest.TestCase):
    def test_values(self):
        rows = [
            ("Z suffix", "2026-12-01T12:00:00Z", NOON_UTC),
            ("offset", "2026-12-01T14:00:00+02:00", NOON_UTC),
            ("fraction and Z", "2026-12-01T12:00:00.000Z", NOON_UTC),
            ("not a time", "yesterday", None),
            ("empty", "", None),
            ("number", 1764590400, None),
            ("none", None, None),
        ]
        for name, value, expected in rows:
            with self.subTest(name):
                self.assertEqual(_transcripts.parse_time(value), expected)


class MessageBlocksTest(unittest.TestCase):
    def test_events(self):
        block = {"type": "text", "text": "a"}
        rows = [
            ("blocks", {"message": {"content": [block, "loose", 3]}}, [block]),
            ("string content", {"message": {"content": "plain"}}, []),
            ("no message", {"type": "summary"}, []),
            ("message not a dict", {"message": "x"}, []),
        ]
        for name, event, expected in rows:
            with self.subTest(name):
                self.assertEqual(_transcripts.message_blocks(event), expected)


class ResultTextTest(unittest.TestCase):
    def test_contents(self):
        rows = [
            ("string", "denied", "denied"),
            ("text blocks", [{"type": "text", "text": "a"}, {"type": "image"}, {"text": "b"}], "a\nb"),
            ("empty list", [], ""),
            ("none", None, ""),
        ]
        for name, content, expected in rows:
            with self.subTest(name):
                self.assertEqual(_transcripts.result_text(content), expected)


def used(msg_id, output, cache_read=0):
    message = {"usage": {"input_tokens": 1, "cache_creation_input_tokens": 2,
                         "cache_read_input_tokens": cache_read, "output_tokens": output}}
    if msg_id is not None:
        message["id"] = msg_id
    return {"type": "assistant", "message": message}


class MessageTokensTest(unittest.TestCase):
    def test_events(self):
        rows = [
            ("one message", [used("a", 10, 100)], 113),
            ("lines of one message count once, the largest output wins", [used("a", 4), used("a", 10)], 13),
            ("two messages", [used("a", 10), used("b", 20)], 36),
            ("a message with no id counts each line", [used(None, 10), used(None, 10)], 26),
            ("no usage", [{"type": "user", "message": {"content": "x"}}, {"type": "summary"}], 0),
            ("no events", [], 0),
        ]
        for name, events, expected in rows:
            with self.subTest(name):
                self.assertEqual(_transcripts.message_tokens(events), expected)


class AgentTypeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.path = str(self.tmp / "agent-a1.jsonl")

    def meta(self, text: str) -> None:
        (self.tmp / "agent-a1.meta.json").write_text(text)

    def test_meta_files(self):
        rows = [
            ("type", json.dumps({"agentType": "task-reviewer"}), "task-reviewer"),
            ("no type", json.dumps({"other": 1}), None),
            ("type not a string", json.dumps({"agentType": 7}), None),
            ("not json", "{", None),
            ("json list", "[]", None),
        ]
        for name, text, expected in rows:
            with self.subTest(name):
                self.meta(text)
                self.assertEqual(_transcripts.agent_type(self.path), expected)

    def test_missing_meta(self):
        self.assertIsNone(_transcripts.agent_type(self.path))


if __name__ == "__main__":
    unittest.main()
