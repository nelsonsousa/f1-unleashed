import base64
import json
import unittest
import zlib
from datetime import datetime, timedelta

from app.processing.file_reader import RawLine
from app.processing.stream_normalizer import StreamNormalizer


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


class AsymmetricFastPath(unittest.TestCase):
    """Asymmetric fast path."""

    def test_cardata_head_releases_once_only_position_represented_no_nonz_needed(self):
        norm = StreamNormalizer()
        out = list(norm.process_line(_line(
            "CarData.z", _car_data_z("2026-07-18T10:00:00.000Z"), "2026-07-18T10:00:00.100Z")))
        self.assertEqual(out, [], "no sibling family represented yet -- must stay held")
        out += norm.process_line(_line(
            "Position.z", _position_z("2026-07-18T10:00:00.050Z"), "2026-07-18T10:00:00.150Z"))
        released_topics = [m.topic for m in out]
        self.assertIn(
            "CarData.z", released_topics,
            "cardata's fast path needs only the position family represented "
            "-- nonz is no longer required at all",
        )

    def test_nonz_head_still_requires_both_z_families_represented(self):
        norm = StreamNormalizer()
        out = list(norm.process_line(_line(
            "TrackStatus", {"Status": "1"}, "2026-07-18T10:00:00.000Z")))
        self.assertEqual(out, [], "nonz head with no z families represented must stay held")
        out += norm.process_line(_line(
            "CarData.z", _car_data_z("2026-07-18T10:00:00.050Z"), "2026-07-18T10:00:00.150Z"))
        released_topics = [m.topic for m in out]
        self.assertNotIn(
            "TrackStatus", released_topics,
            "nonz's AND-condition is unchanged -- only ONE z-family "
            "represented (cardata) must not release the nonz head",
        )
        out = norm.process_line(_line(
            "Position.z", _position_z("2026-07-18T10:00:00.100Z"), "2026-07-18T10:00:00.200Z"))
        released_topics = [m.topic for m in out]
        self.assertIn(
            "TrackStatus", released_topics,
            "once BOTH z-families (cardata, position) are represented, the "
            "nonz head must release",
        )


class AnyFamilyDataFallback(unittest.TestCase):
    """Any family data fallback."""

    def test_any_family_entry_under_1_5s_ahead_does_not_release_the_head(self):
        norm = StreamNormalizer()
        norm.process_line(_line(
            "TrackStatus", {"Status": "1"}, "2026-07-18T10:00:00.000Z"))
        out = norm.process_line(_line(
            "CarData.z", _car_data_z("2026-07-18T10:00:01.000Z"), "2026-07-18T10:00:01.100Z"))
        released_topics = [m.topic for m in out]
        self.assertNotIn(
            "TrackStatus", released_topics,
            "1.0s < 1.5s fallback window, and only ONE z-family represented "
            "-- head must stay held",
        )

    def test_any_family_entry_at_or_past_1_5s_ahead_releases_the_head(self):
        norm = StreamNormalizer()
        norm.process_line(_line(
            "TrackStatus", {"Status": "1"}, "2026-07-18T10:00:00.000Z"))
        out = norm.process_line(_line(
            "CarData.z", _car_data_z("2026-07-18T10:00:01.600Z"), "2026-07-18T10:00:01.700Z"))
        released = [m for m in out if m.topic == "TrackStatus"]
        self.assertEqual(
            len(released), 1,
            "a CarData.z entry >= 1.5s ahead must release the held nonz "
            "head via the any-family data fallback, even though CarData.z "
            "alone can never satisfy nonz's own both-z-families fast path",
        )
        self.assertEqual(released[0].utc_timestamp, _dt("2026-07-18T10:00:00.000Z"))


class CascadingFrontRelease(unittest.TestCase):

    def test_multiple_ready_entries_release_together_in_sorted_order(self):
        norm = StreamNormalizer()
        norm.process_line(_line(
            "TrackStatus", {"Status": "1"}, "2026-07-18T10:00:00.000Z"))
        norm.process_line(_line(
            "CarData.z", _car_data_z("2026-07-18T10:00:00.100Z"), "2026-07-18T10:00:00.200Z"))
        norm.process_line(_line(
            "CarData.z", _car_data_z("2026-07-18T10:00:00.150Z"), "2026-07-18T10:00:00.250Z"))
        out = norm.process_line(_line(
            "Position.z", _position_z("2026-07-18T10:00:00.200Z"), "2026-07-18T10:00:00.300Z"))
        topics = [m.topic for m in out]
        self.assertEqual(
            len(out), 3, "the front-of-queue cascade must release several entries together")
        timestamps = [m.utc_timestamp for m in out]
        self.assertEqual(timestamps, sorted(timestamps), "released entries must be in ascending ts order")
        self.assertEqual(
            timestamps,
            [_dt("2026-07-18T10:00:00.000Z"), _dt("2026-07-18T10:00:00.100Z"), _dt("2026-07-18T10:00:00.150Z")],
        )
        self.assertEqual(topics, ["TrackStatus", "CarData.z", "CarData.z"])


class QualifyingStyleQuietPeriod(unittest.TestCase):
    """Qualifying style quiet period."""

    def test_heartbeat_ticks_release_a_stalled_head_via_the_any_family_fallback(self):
        norm = StreamNormalizer()
        heartbeat_out = []
        base = _dt("2026-07-18T10:00:00.000Z")
        for i in range(50):
            heartbeat_out += norm.process_line(_line(
                "Heartbeat", {"n": i}, (base + timedelta(seconds=i)).isoformat().replace("+00:00", "Z")))
        self.assertEqual(len(heartbeat_out), 50)

        norm.process_line(_line(
            "CarData.z", _car_data_z("2026-07-18T10:01:00.000Z"), "2026-07-18T10:01:00.100Z"))

        out = norm.process_line(_line(
            "Heartbeat", {"n": 101}, "2026-07-18T10:01:01.000Z"))
        self.assertEqual(
            [m.topic for m in out if m.topic == "CarData.z"], [],
            "1.0s < 1.5s fallback window -- head must stay held",
        )

        out = norm.process_line(_line(
            "Heartbeat", {"n": 102}, "2026-07-18T10:01:02.000Z"))
        released = [m for m in out if m.topic == "CarData.z"]
        self.assertEqual(
            len(released), 1,
            "a Heartbeat tick >= 1.5s past the held head's own timestamp "
            "must release it via the any-family data fallback, even though "
            "Heartbeat never enters the buffer and no second real message "
            "of any kind ever arrives",
        )
        self.assertEqual(released[0].utc_timestamp, _dt("2026-07-18T10:01:00.000Z"))
        self.assertEqual([m.topic for m in out], ["CarData.z", "Heartbeat"])


class EndOfStreamFlushRegression(unittest.TestCase):

    def test_short_sparse_session_flush_releases_every_buffered_family(self):
        norm = StreamNormalizer()
        out = list(norm.process_line(_line(
            "CarData.z", _car_data_z("2026-07-18T10:00:00.000Z"), "2026-07-18T10:00:00.100Z")))
        out += norm.process_line(_line(
            "Position.z", _position_z("2026-07-18T10:00:00.050Z"), "2026-07-18T10:00:00.150Z"))
        out += norm.process_line(_line(
            "TrackStatus", {"Status": "1"}, "2026-07-18T10:00:00.200Z"))
        out += norm.flush()
        topics = sorted(m.topic for m in out)
        self.assertEqual(topics, ["CarData.z", "Position.z", "TrackStatus"])
        timestamps = [m.utc_timestamp for m in out]
        self.assertEqual(timestamps, sorted(timestamps), "release must be in ascending ts order")

    def test_flush_does_not_lose_a_single_lone_entry_with_no_siblings_ever(self):
        norm = StreamNormalizer()
        norm.process_line(_line(
            "RaceControlMessages", {"Messages": {"0": {"Message": "GREEN"}}},
            "2026-07-18T10:00:00.000Z"))
        out = norm.flush()
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0].topic, "RaceControlMessages")


if __name__ == "__main__":
    unittest.main()
