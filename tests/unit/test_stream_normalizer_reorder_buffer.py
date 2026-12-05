import unittest
from datetime import datetime, timedelta, timezone

from app.processing.file_reader import RawLine
from app.processing.stream_normalizer import StreamNormalizer

import base64
import json
import zlib


def _dt(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def _line(topic: str, data, envelope_ts: str) -> RawLine:
    return RawLine(topic=topic, data=data, envelope_ts=_dt(envelope_ts))


def _compress(payload: dict) -> str:
    raw = json.dumps(payload).encode("utf-8")
    co = zlib.compressobj(level=9, wbits=-zlib.MAX_WBITS)
    compressed = co.compress(raw) + co.flush()
    return base64.b64encode(compressed).decode("ascii")


def _car_data_z(ts: str, num: str = "1", speed: int = 200) -> str:
    return _compress({"Entries": [{"Utc": ts, "Cars": {num: {"Channels": {"2": speed}}}}]})


def _position_z(ts: str, num: str = "1", dp: float = 5.0) -> str:
    return _compress({"Position": [{"Timestamp": ts, "Entries": {num: [0, 0, dp]}}]})


class ReordersWithinTheWindow_AC1(unittest.TestCase):
    def test_out_of_timestamp_order_arrival_is_released_in_timestamp_order_RED_GATE(self):
        norm = StreamNormalizer()
        out = []
        out.extend(norm.process_line(_line(
            "CarData.z", _car_data_z("2026-07-18T10:00:00.900Z"), "2026-07-18T10:00:01.000Z")))
        out.extend(norm.process_line(_line(
            "Position.z", _position_z("2026-07-18T10:00:00.100Z"), "2026-07-18T10:00:01.050Z")))
        out.extend(norm.process_line(_line(
            "CarData.z", _car_data_z("2026-07-18T10:00:02.500Z"), "2026-07-18T10:00:02.600Z")))
        out.extend(norm.flush())

        z_out = [m for m in out if m.topic in ("CarData.z", "Position.z")]
        self.assertEqual(len(z_out), 3, "all three .z entries must eventually be released")
        timestamps = [m.utc_timestamp for m in z_out]
        self.assertEqual(
            timestamps, sorted(timestamps),
            f"released .z entries are not in ascending timestamp order: {timestamps} "
            f"— the reorder buffer does not exist yet, entries are released in "
            f"arrival (file) order instead",
        )


class WallClockBackstop_AC3_AssumedInterface(unittest.TestCase):
    def test_held_entry_is_released_after_wall_clock_backstop_with_no_further_input(self):
        fake_now = [1000.0]

        def _now():
            return fake_now[0]

        try:
            norm = StreamNormalizer(wall_clock_backstop_s=90.0, _now=_now)
        except TypeError:
            self.fail(
                "StreamNormalizer does not accept a wall-clock backstop / "
                "injectable-clock constructor argument yet — AC-3's wall-clock "
                "backstop has not been implemented (assumed interface, see "
                "test-plan.md; the exact parameter names may differ once "
                "implemented — update this test to match)"
            )

        out = norm.process_line(_line(
            "CarData.z", _car_data_z("2026-07-18T10:00:00.000Z"), "2026-07-18T10:00:00.100Z"))
        self.assertEqual(out, [], "entry should be held in the buffer, not released immediately")

        fake_now[0] += 95.0
        released = norm.poll_wall_clock_backstop()
        self.assertTrue(
            len(released) >= 1,
            "the held CarData.z entry must be released by the wall-clock "
            "backstop once wall time exceeds the configured timeout, even "
            "with zero further message input",
        )


class ExplicitFlush_AC3_AssumedInterface(unittest.TestCase):
    def test_flush_releases_everything_still_held_in_the_buffer(self):
        norm = StreamNormalizer()
        norm.process_line(_line(
            "TrackStatus", {"Status": "1"}, "2026-07-18T10:00:00.100Z"))
        norm.process_line(_line(
            "RaceControlMessages", {"Messages": {"0": {"Message": "GREEN"}}},
            "2026-07-18T10:00:00.150Z"))

        self.assertTrue(
            hasattr(norm, "flush"),
            "StreamNormalizer has no flush() method yet — AC-3's end-of-stream "
            "flush (file-impact-map.md §1 AC-3) has not been implemented",
        )
        flushed = norm.flush()
        self.assertEqual(
            len(flushed), 2,
            "flush() must release every .z entry still held in the buffer "
            "at end of stream, not silently drop them",
        )


if __name__ == "__main__":
    unittest.main()
