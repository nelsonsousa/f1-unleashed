import json
import tempfile
import unittest
from pathlib import Path

from app.processing.file_reader import (
    load_session_info_from_live_jsonl,
    read_jsonl,
    RawLine,
)


def _session(rows):
    d = Path(tempfile.mkdtemp())
    (d / "live.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    return d


class FileOrderDelivery(unittest.IsolatedAsyncioTestCase):
    async def _drain(self, d, **kw):
        return [m async for m in read_jsonl(d, **kw)]

    async def test_non_z_only_stream_delivered_completely_and_in_file_order(self):
        rows = [
            {"Type": "TrackStatus", "DateTime": "2026-07-18T10:00:00.000Z", "Json": {"s": 1}},
            {"Type": "RaceControlMessages", "DateTime": "2026-07-18T10:00:03.000Z", "Json": {"m": "a"}},
            {"Type": "Heartbeat", "DateTime": "2026-07-18T10:00:05.000Z", "Json": {}},
        ]
        msgs = await self._drain(_session(rows))
        self.assertEqual([m.topic for m in msgs],
                          ["TrackStatus", "RaceControlMessages", "Heartbeat"])
        self.assertEqual([m.envelope_ts.isoformat() for m in msgs],
                          sorted(m.envelope_ts.isoformat() for m in msgs))

    async def test_out_of_timestamp_order_lines_are_still_delivered_in_file_order(self):
        rows = [
            {"Type": "A", "DateTime": "2026-07-18T10:00:00.500Z", "Json": {}},
            {"Type": "B", "DateTime": "2026-07-18T10:00:00.100Z", "Json": {}},
            {"Type": "C", "DateTime": "2026-07-18T10:00:00.300Z", "Json": {}},
        ]
        msgs = await self._drain(_session(rows))
        self.assertEqual([m.topic for m in msgs], ["A", "B", "C"])

    async def test_raw_line_fields_are_passed_through_unmodified(self):
        rows = [{"Type": "Heartbeat", "DateTime": "2026-07-18T10:00:00.000Z", "Json": {"n": 1}}]
        msgs = await self._drain(_session(rows))
        self.assertEqual(len(msgs), 1)
        msg = msgs[0]
        self.assertIsInstance(msg, RawLine)
        self.assertEqual(msg.topic, "Heartbeat")
        self.assertEqual(msg.data, {"n": 1})


class LoadSessionInfoFromLiveJsonl(unittest.TestCase):
    """Load session info from live jsonl."""

    def _dir(self):
        return Path(tempfile.mkdtemp())

    def _write_live_jsonl(self, d, lines):
        (d / "live.jsonl").write_text("\n".join(lines) + ("\n" if lines else ""))
        return d

    def test_returns_empty_dict_when_live_jsonl_is_missing(self):
        d = self._dir()
        self.assertEqual(load_session_info_from_live_jsonl(d), {})

    def test_returns_empty_dict_when_no_session_info_envelope_present(self):
        rows = [
            {"Type": "TrackStatus", "DateTime": "2026-07-18T10:00:00.000Z", "Json": {"s": 1}},
            {"Type": "Heartbeat", "DateTime": "2026-07-18T10:00:01.000Z", "Json": {}},
        ]
        d = self._write_live_jsonl(self._dir(), [json.dumps(r) for r in rows])
        self.assertEqual(load_session_info_from_live_jsonl(d), {})

    def test_finds_session_info_on_first_line(self):
        rows = [
            {"Type": "SessionInfo", "DateTime": "2026-07-18T10:00:00.000Z",
             "Json": {"Type": "Race", "Name": "British Grand Prix"}},
            {"Type": "Heartbeat", "DateTime": "2026-07-18T10:00:01.000Z", "Json": {}},
        ]
        d = self._write_live_jsonl(self._dir(), [json.dumps(r) for r in rows])
        result = load_session_info_from_live_jsonl(d)
        self.assertEqual(result, {"Type": "Race", "Name": "British Grand Prix"})

    def test_skips_blank_line_before_real_session_info_line(self):
        session_info_line = json.dumps(
            {"Type": "SessionInfo", "DateTime": "2026-07-18T10:00:01.000Z",
             "Json": {"Type": "Qualifying", "Name": "Test GP"}}
        )
        d = self._dir()
        (d / "live.jsonl").write_text("\n" + session_info_line + "\n")
        result = load_session_info_from_live_jsonl(d)
        self.assertEqual(result, {"Type": "Qualifying", "Name": "Test GP"})

    def test_skips_malformed_json_line_before_real_session_info_line(self):
        session_info_line = json.dumps(
            {"Type": "SessionInfo", "DateTime": "2026-07-18T10:00:01.000Z",
             "Json": {"Type": "Practice", "Name": "Test GP"}}
        )
        d = self._dir()
        (d / "live.jsonl").write_text("{not valid json\n" + session_info_line + "\n")
        result = load_session_info_from_live_jsonl(d)
        self.assertEqual(result, {"Type": "Practice", "Name": "Test GP"})

    def test_skips_non_session_info_envelope_before_real_session_info_line(self):
        rows = [
            {"Type": "TrackStatus", "DateTime": "2026-07-18T10:00:00.000Z", "Json": {"s": 1}},
            {"Type": "SessionInfo", "DateTime": "2026-07-18T10:00:01.000Z",
             "Json": {"Type": "Race", "Name": "Test GP"}},
        ]
        d = self._write_live_jsonl(self._dir(), [json.dumps(r) for r in rows])
        result = load_session_info_from_live_jsonl(d)
        self.assertEqual(result, {"Type": "Race", "Name": "Test GP"})

    def test_returns_empty_dict_when_session_info_json_field_is_not_a_dict(self):
        rows = [
            {"Type": "SessionInfo", "DateTime": "2026-07-18T10:00:00.000Z", "Json": "not-a-dict"},
        ]
        d = self._write_live_jsonl(self._dir(), [json.dumps(r) for r in rows])
        self.assertEqual(load_session_info_from_live_jsonl(d), {})

    def test_returns_empty_dict_on_oserror_reading_live_jsonl(self):
        d = self._dir()
        (d / "live.jsonl").mkdir()
        self.assertEqual(load_session_info_from_live_jsonl(d), {})


if __name__ == "__main__":
    unittest.main()
