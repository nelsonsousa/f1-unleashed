import unittest
from datetime import datetime, timedelta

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


class CardataReleasesOnlyOnceBothOtherFamiliesRepresented(unittest.TestCase):

    def test_cardata_head_stalls_despite_position_already_represented_and_no_nonz_traffic(self):
        norm = StreamNormalizer()
        out = []
        out.extend(norm.process_line(_line(
            "CarData.z", _car_data_z("2026-07-18T10:00:00.000Z"),
            "2026-07-18T10:00:00.050Z")))
        self.assertEqual(
            out, [],
            "CarData.z head alone in the buffer should not release yet -- "
            "no sibling family is represented",
        )

        out.extend(norm.process_line(_line(
            "Position.z", _position_z("2026-07-18T10:00:00.010Z"),
            "2026-07-18T10:00:00.060Z")))

        cardata_released = [m for m in out if m.topic == "CarData.z"]
        self.assertGreaterEqual(
            len(cardata_released), 1,
            "cardata head should release on the fast path as soon as "
            "Position.z is represented in the buffer -- it must not need "
            "`nonz` to also be represented (AC-3: asymmetric family "
            "dependency). It currently stalls because `_releasable()` "
            "requires BOTH other families, and this session has zero "
            "`nonz` traffic -- reproducing the B4 coupling defect "
            "(requirement-spec.md Background).",
        )


class PositionReleasesOnlyOnceBothOtherFamiliesRepresented(unittest.TestCase):

    def test_position_head_stalls_despite_cardata_already_represented_and_no_nonz_traffic(self):
        norm = StreamNormalizer()
        out = []
        out.extend(norm.process_line(_line(
            "Position.z", _position_z("2026-07-18T10:00:00.000Z"),
            "2026-07-18T10:00:00.050Z")))
        self.assertEqual(
            out, [],
            "Position.z head alone in the buffer should not release yet -- "
            "no sibling family is represented",
        )

        out.extend(norm.process_line(_line(
            "CarData.z", _car_data_z("2026-07-18T10:00:00.010Z"),
            "2026-07-18T10:00:00.060Z")))

        position_released = [m for m in out if m.topic == "Position.z"]
        self.assertGreaterEqual(
            len(position_released), 1,
            "position head should release on the fast path as soon as "
            "CarData.z is represented in the buffer -- it must not need "
            "`nonz` to also be represented (AC-3: asymmetric family "
            "dependency). It currently stalls for the same reason as the "
            "cardata case: `_releasable()` requires BOTH other families.",
        )


class SteadyZSupplyMustNotWaitTheFullFallbackWindowWhenNonzIsAbsent(unittest.TestCase):

    def test_backlog_must_start_releasing_well_before_the_old_3s_same_family_fallback(self):
        norm = StreamNormalizer()
        base = _dt("2026-07-18T10:00:00.000Z")
        released = []
        for i in range(29):
            t = base + timedelta(milliseconds=100 * i)
            ts_str = t.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
            if i % 2 == 0:
                released.extend(norm.process_line(_line(
                    "CarData.z", _car_data_z(ts_str), ts_str)))
            else:
                released.extend(norm.process_line(_line(
                    "Position.z", _position_z(ts_str), ts_str)))

        self.assertGreater(
            len(released), 0,
            "with steady cardata/position supply (2.8s of alternating "
            "entries) but zero nonz traffic, at least some of the backlog "
            "should have released well before the old 3.0s same-family "
            "fallback -- every entry here has its sibling `.z` family "
            "represented almost immediately. That NOTHING released proves "
            "the current code is gating release on `nonz`, which this "
            "session never produces -- the whole backlog, not just one "
            "head entry, is held hostage by the coupling bug.",
        )


class QuietSessionStartHeartbeatCorruptsReference(unittest.TestCase):

    def test_heartbeat_bypass_sets_reference_from_its_own_ts_instead_of_the_earlier_buffered_entry(self):
        norm = StreamNormalizer()

        out = norm.process_line(_line(
            "ExtrapolatedClock", {"Utc": "2026-07-18T09:59:48.000Z"},
            "2026-07-18T09:59:50.000Z"))
        self.assertEqual(
            out, [],
            "ExtrapolatedClock should be buffered (nonz), not released "
            "immediately -- no cardata/position traffic exists yet in this "
            "quiet-start session",
        )
        self.assertIsNone(
            norm.reference_utc,
            "_reference_utc must not be set by anything before the FIRST "
            "entry actually releases",
        )

        norm.process_line(_line("Heartbeat", {}, "2026-07-18T09:59:55.000Z"))

        self.assertEqual(
            norm.reference_utc, _dt("2026-07-18T09:59:48.000Z"),
            f"_reference_utc was set to {norm.reference_utc!r} (Heartbeat's "
            f"own envelope-derived timestamp, 09:59:53) instead of the "
            f"earlier-arriving ExtrapolatedClock entry's timestamp "
            f"(09:59:48), which was still sitting un-released in the "
            f"buffer when Heartbeat bypassed it and stamped the session "
            f"anchor first. This is the exact root cause (bisected to "
            f"035f172) behind test_preprocessor_normalizer_wiring.py's two "
            f"currently-failing integration tests -- start_time/STREAM_LAG "
            f"anchoring gets corrupted whenever a quiet buffered entry is "
            f"outraced by a bypass-path Heartbeat.",
        )


class PerEntryWallClockFallbackIsNotProactivelyPolled(unittest.TestCase):

    def test_stalled_entry_survives_past_1_5s_with_zero_traffic_then_releases_on_next_cascade(self):
        fake_now = [0.0]

        def _now():
            return fake_now[0]

        norm = StreamNormalizer(wall_clock_backstop_s=180.0, _now=_now)
        norm.process_line(_line(
            "CarData.z", _car_data_z("2026-07-18T10:00:00.000Z"),
            "2026-07-18T10:00:00.100Z"))

        fake_now[0] = 20.0

        backstop_released = norm.poll_wall_clock_backstop()
        self.assertEqual(
            backstop_released, [],
            "the separate 180s whole-session backstop must not have fired "
            "yet at 20s -- this is not the mechanism this test is probing",
        )

        out = norm.process_line(_line(
            "TrackStatus", {"Status": "1"}, "2026-07-18T10:00:00.500Z"))
        released = [m for m in out if m.topic == "CarData.z"]
        self.assertEqual(
            len(released), 1,
            "AC-5's per-entry wall-clock fallback is sound -- it releases "
            "the stalled entry the moment ANY subsequent cascade check "
            "occurs -- but confirms the flagged gap: nothing released it "
            "proactively at the 1.5s mark itself, only opportunistically "
            "at the next arbitrary later event",
        )
        self.assertEqual(released[0].utc_timestamp, _dt("2026-07-18T10:00:00.000Z"))


if __name__ == "__main__":
    unittest.main()
