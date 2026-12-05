import json
import tempfile
import unittest
from pathlib import Path

from app.processing.file_reader import read_jsonl

GOOD_BEFORE = json.dumps({"Type": "A", "DateTime": "2026-07-18T10:00:00.000Z", "Json": {}})
GOOD_AFTER = json.dumps({"Type": "B", "DateTime": "2026-07-18T10:00:01.000Z", "Json": {}})


def _session(hostile):
    d = Path(tempfile.mkdtemp())
    (d / "live.jsonl").write_text("\n".join([GOOD_BEFORE, hostile, GOOD_AFTER]) + "\n")
    return d


class ReadJsonlSkipsHostileLines(unittest.IsolatedAsyncioTestCase):
    async def _topics(self, hostile):
        return [m.topic async for m in read_jsonl(_session(hostile))]

    async def test_oversized_integer_line_is_skipped(self):
        self.assertEqual(await self._topics("9" * 5000), ["A", "B"])

    async def test_deeply_nested_line_is_skipped(self):
        self.assertEqual(await self._topics("[" * 100000), ["A", "B"])

    async def test_valid_json_that_is_not_an_object_is_skipped(self):
        self.assertEqual(await self._topics("[1]"), ["A", "B"])
        self.assertEqual(await self._topics("42"), ["A", "B"])
        self.assertEqual(await self._topics("null"), ["A", "B"])

    async def test_malformed_json_still_skipped(self):
        self.assertEqual(await self._topics("{not json"), ["A", "B"])
