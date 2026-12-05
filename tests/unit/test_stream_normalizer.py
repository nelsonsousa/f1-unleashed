"""Stream normalizer."""
import unittest
from datetime import datetime, timedelta, timezone

from app.processing.file_reader import RawLine
from app.processing.stream_normalizer import StreamNormalizer, SYNTHETIC_TOPICS


def _dt(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def _line(topic: str, data, envelope_ts: str) -> RawLine:
    return RawLine(topic=topic, data=data, envelope_ts=_dt(envelope_ts))


class GenericTimestampRule(unittest.TestCase):

    def test_heartbeat_uses_generic_rule_no_exception(self):
        norm = StreamNormalizer()
        norm.process_line(_line("ExtrapolatedClock", {"Utc": "2026-07-18T10:00:00.000Z"},
                                 "2026-07-18T10:00:02.000Z"))
        out = norm.process_line(_line("Heartbeat", {"n": 1}, "2026-07-18T10:00:05.000Z"))
        self.assertEqual(len(out), 2)
        self.assertEqual(out[0].topic, "ExtrapolatedClock")
        self.assertEqual(out[0].utc_timestamp, _dt("2026-07-18T10:00:00.000Z"))
        heartbeat_out = [m for m in out if m.topic == "Heartbeat"]
        self.assertEqual(len(heartbeat_out), 1)
        self.assertEqual(heartbeat_out[0].utc_timestamp, _dt("2026-07-18T10:00:03.000Z"))

    def test_generic_topic_uses_generic_rule(self):
        norm = StreamNormalizer()
        norm.process_line(_line("ExtrapolatedClock", {"Utc": "2026-07-18T10:00:00.000Z"},
                                 "2026-07-18T10:00:02.000Z"))
        norm.process_line(_line("TrackStatus", {"Status": "1"}, "2026-07-18T10:00:10.000Z"))
        out = [m for m in norm.flush() if m.topic == "TrackStatus"]
        self.assertEqual(out[0].utc_timestamp, _dt("2026-07-18T10:00:08.000Z"))

    def test_extrapolated_clock_bypasses_stream_lag_for_its_own_timestamp(self):
        norm = StreamNormalizer()
        norm.process_line(_line("ExtrapolatedClock", {"Utc": "2026-07-18T10:00:00.000Z"},
                                 "2026-07-18T10:00:02.000Z"))
        out = norm.flush()
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0].utc_timestamp, _dt("2026-07-18T10:00:00.000Z"))

    def test_car_data_z_bypasses_stream_lag_uses_own_payload_ts(self):
        norm = StreamNormalizer()
        norm.process_line(_line("ExtrapolatedClock", {"Utc": "2026-07-18T10:00:00.000Z"},
                                 "2026-07-18T10:00:02.000Z"))
        z_line = _line("CarData.z", _compress_car_data([
            {"Utc": "2026-07-18T10:00:20.000Z", "Cars": {"1": {"Channels": {"2": 300}}}},
        ]), "2026-07-18T10:00:22.500Z")
        out = norm.process_line(z_line)
        self.assertEqual([m.topic for m in out], ["ExtrapolatedClock"])
        self.assertEqual(out[0].utc_timestamp, _dt("2026-07-18T10:00:00.000Z"))
        out = [m for m in norm.flush() if m.topic == "CarData.z"]
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0].utc_timestamp, _dt("2026-07-18T10:00:20.000Z"))

    def test_position_z_bypasses_stream_lag_uses_own_payload_ts(self):
        norm = StreamNormalizer()
        norm.process_line(_line("ExtrapolatedClock", {"Utc": "2026-07-18T10:00:00.000Z"},
                                 "2026-07-18T10:00:02.000Z"))
        z_line = _line("Position.z", _compress_position([
            {"Timestamp": "2026-07-18T10:00:30.000Z", "Entries": {"1": [0, 0, 5.0]}},
        ]), "2026-07-18T10:00:32.700Z")
        out = norm.process_line(z_line)
        self.assertEqual([m.topic for m in out], ["ExtrapolatedClock"])
        self.assertEqual(out[0].utc_timestamp, _dt("2026-07-18T10:00:00.000Z"))
        out = [m for m in norm.flush() if m.topic == "Position.z"]
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0].utc_timestamp, _dt("2026-07-18T10:00:30.000Z"))


class CausalSinglePass(unittest.TestCase):

    def test_stream_lag_only_reflects_lines_seen_so_far(self):
        norm = StreamNormalizer()
        before = norm.process_line(_line("Heartbeat", {"n": 1}, "2026-07-18T10:00:00.000Z"))
        self.assertEqual(before[0].utc_timestamp, _dt("2026-07-18T10:00:00.000Z"))
        norm.process_line(_line("ExtrapolatedClock", {"Utc": "2026-07-18T10:01:00.000Z"},
                                 "2026-07-18T10:01:03.000Z"))
        after = norm.process_line(_line("Heartbeat", {"n": 2}, "2026-07-18T10:02:00.000Z"))
        heartbeat_after = [m for m in after if m.topic == "Heartbeat"]
        self.assertEqual(len(heartbeat_after), 1)
        self.assertEqual(heartbeat_after[0].utc_timestamp, _dt("2026-07-18T10:01:57.000Z"))

    def test_replaying_same_lines_twice_is_byte_identical(self):
        lines = [
            _line("ExtrapolatedClock", {"Utc": "2026-07-18T10:00:00.000Z"}, "2026-07-18T10:00:01.000Z"),
            _line("Heartbeat", {"n": 1}, "2026-07-18T10:00:05.000Z"),
            _line("Heartbeat", {"n": 2}, "2026-07-18T10:00:10.000Z"),
        ]

        def run():
            n = StreamNormalizer()
            out = []
            for ln in lines:
                out.extend(n.process_line(ln))
            return [(m.topic, m.utc_timestamp, m.offset_ms) for m in out]

        self.assertEqual(run(), run())


class DedupEnabledToggle(unittest.TestCase):

    def test_message_processed_with_dedup_disabled_is_never_suppressed(self):
        norm = StreamNormalizer()
        norm.set_dedup_enabled(False)
        out = list(norm.process_line(_line("TrackStatus", {"Status": "1"}, "2026-07-18T09:59:50.000Z")))
        out += norm.process_line(_line("TrackStatus", {"Status": "1"}, "2026-07-18T09:59:55.000Z"))
        out += norm.flush()
        out = [m for m in out if m.topic == "TrackStatus"]
        self.assertEqual(len(out), 2)

    def test_message_processed_with_dedup_disabled_does_not_poison_state_for_later(self):
        norm = StreamNormalizer()
        norm.set_dedup_enabled(False)
        norm.process_line(_line("TrackStatus", {"Status": "1"}, "2026-07-18T09:59:50.000Z"))

        norm.set_dedup_enabled(True)
        real = norm.process_line(_line("TrackStatus", {"Status": "1"}, "2026-07-18T10:00:02.000Z"))
        self.assertEqual(len(real), 1)

    def test_dedup_enabled_by_default(self):
        norm = StreamNormalizer()
        norm.process_line(_line("TrackStatus", {"Status": "1"}, "2026-07-18T09:59:50.000Z"))
        repeat = norm.process_line(_line("TrackStatus", {"Status": "1"}, "2026-07-18T10:00:02.000Z"))
        self.assertEqual(repeat, [])


class ContinuousDedup(unittest.TestCase):

    def test_byte_identical_singleton_repeat_is_suppressed(self):
        norm = StreamNormalizer()
        norm.process_line(_line("TrackStatus", {"Status": "1"}, "2026-07-18T10:00:00.000Z"))
        repeat = norm.process_line(_line("TrackStatus", {"Status": "1"}, "2026-07-18T10:05:00.000Z"))
        self.assertEqual(repeat, [])
        self.assertEqual(norm.counters["TrackStatus"]["dedup_suppressed"], 1)
        out = [m for m in norm.flush() if m.topic == "TrackStatus"]
        self.assertEqual(len(out), 1)

    def test_changed_singleton_payload_is_forwarded(self):
        norm = StreamNormalizer()
        norm.process_line(_line("TrackStatus", {"Status": "1"}, "2026-07-18T10:00:00.000Z"))
        changed = norm.process_line(_line("TrackStatus", {"Status": "2"}, "2026-07-18T10:05:00.000Z"))
        self.assertEqual(len(changed), 1)

    def test_rcm_resent_array_only_forwards_genuinely_new_entries(self):
        norm = StreamNormalizer()
        out = list(norm.process_line(_line(
            "RaceControlMessages",
            {"Messages": {"0": {"Message": "GREEN"}, "1": {"Message": "YELLOW"}}},
            "2026-07-18T10:00:00.000Z",
        )))

        out += norm.process_line(_line(
            "RaceControlMessages",
            {"Messages": {
                "0": {"Message": "GREEN"},
                "1": {"Message": "YELLOW"},
                "2": {"Message": "SAFETY CAR"},
            }},
            "2026-07-18T10:10:00.000Z",
        ))
        out += norm.flush()
        out = [m for m in out if m.topic == "RaceControlMessages"]
        self.assertEqual(len(out), 2)
        self.assertEqual(out[0].data, {"Messages": {"0": {"Message": "GREEN"}, "1": {"Message": "YELLOW"}}})
        self.assertEqual(out[1].data, {"Messages": {"2": {"Message": "SAFETY CAR"}}})

    def test_rcm_exact_resend_with_nothing_new_is_fully_suppressed(self):
        norm = StreamNormalizer()
        norm.process_line(_line(
            "RaceControlMessages", {"Messages": {"0": {"Message": "GREEN"}}},
            "2026-07-18T10:00:00.000Z",
        ))
        resent = norm.process_line(_line(
            "RaceControlMessages", {"Messages": {"0": {"Message": "GREEN"}}},
            "2026-07-18T10:10:00.000Z",
        ))
        self.assertEqual(resent, [])
        self.assertEqual(norm.counters["RaceControlMessages"]["dedup_suppressed"], 1)

    def test_session_data_status_series_high_water_mark(self):
        norm = StreamNormalizer()
        out = list(norm.process_line(_line(
            "SessionData", {"StatusSeries": {"0": {"SessionStatus": "Inactive"}}},
            "2026-07-18T10:00:00.000Z",
        )))
        out += norm.process_line(_line(
            "SessionData",
            {"StatusSeries": {"0": {"SessionStatus": "Inactive"}, "3": {"SessionStatus": "Started"}}},
            "2026-07-18T10:10:00.000Z",
        ))
        out += norm.flush()
        out = [m for m in out if m.topic == "SessionData"]
        self.assertEqual(out[1].data, {"StatusSeries": {"3": {"SessionStatus": "Started"}}})

    def test_z_topic_resent_burst_only_forwards_new_entries(self):
        norm = StreamNormalizer()
        first = norm.process_line(_line("CarData.z", _compress_car_data([
            {"Utc": "2026-07-18T10:00:00.000Z", "Cars": {"1": {"Channels": {"2": 100}}}},
            {"Utc": "2026-07-18T10:00:01.000Z", "Cars": {"1": {"Channels": {"2": 110}}}},
        ]), "2026-07-18T10:00:02.000Z"))

        resent = norm.process_line(_line("CarData.z", _compress_car_data([
            {"Utc": "2026-07-18T10:00:00.000Z", "Cars": {"1": {"Channels": {"2": 100}}}},
            {"Utc": "2026-07-18T10:00:01.000Z", "Cars": {"1": {"Channels": {"2": 110}}}},
            {"Utc": "2026-07-18T10:00:02.000Z", "Cars": {"1": {"Channels": {"2": 120}}}},
        ]), "2026-07-18T10:00:05.000Z"))

        released = first + resent + norm.flush()
        timestamps = [m.utc_timestamp for m in released]
        self.assertEqual(
            timestamps,
            [_dt("2026-07-18T10:00:00.000Z"), _dt("2026-07-18T10:00:01.000Z"),
             _dt("2026-07-18T10:00:02.000Z")],
            "the resent burst's two already-seen entries must not be forwarded "
            "twice, and the genuinely new entry (t=2) must still get through",
        )


class DefensiveFallbackBranches(unittest.TestCase):

    def test_split_z_entries_unknown_z_topic_falls_back_to_whole_payload(self):
        from app.processing.stream_normalizer import split_z_entries
        out = split_z_entries("Other.z", {"anything": True})
        self.assertEqual(out, [(None, {"anything": True})])

    def test_z_entry_with_no_own_timestamp_falls_back_to_envelope_ts(self):
        norm = StreamNormalizer()
        z_line = _line("CarData.z", _compress_car_data([
            {"Cars": {"1": {"Channels": {"2": 300}}}},
        ]), "2026-07-18T10:00:22.500Z")
        out = norm.process_line(z_line)
        self.assertEqual(out, [])
        out = norm.flush()
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0].utc_timestamp, _dt("2026-07-18T10:00:22.500Z"))

    def test_session_data_with_neither_series_nor_status_series_has_no_index_keys(self):
        from app.processing.stream_normalizer import _entry_index_keys
        self.assertIsNone(_entry_index_keys("SessionData", {"SomethingElse": {}}))

    def test_entry_index_keys_unrecognized_topic_returns_none(self):
        from app.processing.stream_normalizer import _entry_index_keys
        self.assertIsNone(_entry_index_keys("SomeOtherTopic", {"Messages": {"0": {}}}))

    def test_position_z_entry_with_no_own_timestamp_falls_back_to_whole_payload(self):
        norm = StreamNormalizer()
        z_line = _line("Position.z", _compress_position([
            {"Entries": {"1": [0, 0, 5.0]}},
        ]), "2026-07-18T10:00:22.500Z")
        out = norm.process_line(z_line)
        self.assertEqual(out, [])
        out = norm.flush()
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0].utc_timestamp, _dt("2026-07-18T10:00:22.500Z"))

    def test_cumulative_dedup_second_message_advances_watermark_across_two_calls(self):
        norm = StreamNormalizer()
        out = list(norm.process_line(_line(
            "RaceControlMessages", {"Messages": {"0": {"Message": "GREEN"}}},
            "2026-07-18T10:00:00.000Z",
        )))
        out += norm.process_line(_line(
            "RaceControlMessages",
            {"Messages": {"0": {"Message": "GREEN"}, "1": {"Message": "YELLOW"},
                           "2": {"Message": "SAFETY CAR"}}},
            "2026-07-18T10:05:00.000Z",
        ))
        out += norm.flush()
        out = [m for m in out if m.topic == "RaceControlMessages"]
        self.assertEqual(len(out), 2)
        self.assertEqual(out[1].data, {"Messages": {
            "1": {"Message": "YELLOW"}, "2": {"Message": "SAFETY CAR"},
        }})

    def test_rebuild_cumulative_payload_unknown_topic_returns_original(self):
        from app.processing.stream_normalizer import _rebuild_cumulative_payload
        original = {"whatever": "shape"}
        self.assertIs(_rebuild_cumulative_payload("SomeOtherTopic", original, {"0": {}}), original)

    def test_sort_key_falls_back_to_lexicographic_for_non_numeric_key(self):
        from app.processing.stream_normalizer import _sort_key
        self.assertEqual(_sort_key("not-a-number"), (1, "not-a-number"))
        self.assertEqual(_sort_key("3"), (0, 3))


class SyntheticTopics(unittest.TestCase):
    def test_session_end_marker_never_forwarded(self):
        norm = StreamNormalizer()
        self.assertIn("_SessionEnd", SYNTHETIC_TOPICS)
        out = norm.process_line(_line("_SessionEnd", {}, "2026-07-18T10:00:00.000Z"))
        self.assertEqual(out, [])


class MalformedInputIsHandledDefensively(unittest.TestCase):
    def test_ec_with_non_dict_payload_leaves_stream_lag_unchanged(self):
        norm = StreamNormalizer()
        norm.process_line(_line("ExtrapolatedClock", "not-a-dict", "2026-07-18T10:00:00.000Z"))
        self.assertEqual(norm.stream_lag_s, 0.0)

    def test_ec_with_missing_utc_leaves_stream_lag_unchanged(self):
        norm = StreamNormalizer()
        norm.process_line(_line("ExtrapolatedClock", {"Remaining": "01:00:00"}, "2026-07-18T10:00:00.000Z"))
        self.assertEqual(norm.stream_lag_s, 0.0)

    def test_z_topic_non_string_payload_is_ignored(self):
        norm = StreamNormalizer()
        out = norm.process_line(_line("CarData.z", {"already": "decoded"}, "2026-07-18T10:00:00.000Z"))
        self.assertEqual(out, [])

    def test_z_topic_corrupt_base64_is_ignored_not_raised(self):
        norm = StreamNormalizer()
        out = norm.process_line(_line("CarData.z", "not-valid-base64-zlib!!", "2026-07-18T10:00:00.000Z"))
        self.assertEqual(out, [])

    def test_cumulative_topic_non_dict_payload_falls_back_to_singleton_dedup(self):
        norm = StreamNormalizer()
        norm.process_line(_line("RaceControlMessages", "not-a-dict", "2026-07-18T10:00:00.000Z"))
        repeat = norm.process_line(_line("RaceControlMessages", "not-a-dict", "2026-07-18T10:05:00.000Z"))
        self.assertEqual(repeat, [])
        out = [m for m in norm.flush() if m.topic == "RaceControlMessages"]
        self.assertEqual(len(out), 1)


class CumulativeListEdgeCases(unittest.TestCase):
    def test_rcm_messages_as_a_list_is_normalized_to_keyed_dict(self):
        norm = StreamNormalizer()
        out = list(norm.process_line(_line(
            "RaceControlMessages", {"Messages": [{"Message": "GREEN"}, {"Message": "YELLOW"}]},
            "2026-07-18T10:00:00.000Z",
        )))
        out += norm.process_line(_line(
            "RaceControlMessages",
            {"Messages": [{"Message": "GREEN"}, {"Message": "YELLOW"}, {"Message": "SC"}]},
            "2026-07-18T10:10:00.000Z",
        ))
        out += norm.flush()
        out = [m for m in out if m.topic == "RaceControlMessages"]
        self.assertEqual(len(out), 2)
        self.assertEqual(out[1].data, {"Messages": {"2": {"Message": "SC"}}})

    def test_session_data_falls_back_to_series_when_no_status_series(self):
        norm = StreamNormalizer()
        out = list(norm.process_line(_line("SessionData", {"Series": {"0": {"a": 1}}}, "2026-07-18T10:00:00.000Z")))
        out += norm.process_line(_line(
            "SessionData", {"Series": {"0": {"a": 1}, "1": {"a": 2}}}, "2026-07-18T10:10:00.000Z"))
        out += norm.flush()
        out = [m for m in out if m.topic == "SessionData"]
        self.assertEqual(out[1].data, {"Series": {"1": {"a": 2}}})

    def test_watermark_entry_changed_on_resend_logs_but_does_not_raise(self):
        norm = StreamNormalizer()
        out = list(norm.process_line(_line(
            "RaceControlMessages", {"Messages": {"0": {"Message": "GREEN"}}},
            "2026-07-18T10:00:00.000Z",
        )))
        with self.assertLogs("app.processing.stream_normalizer", level="WARNING") as log:
            out += norm.process_line(_line(
                "RaceControlMessages",
                {"Messages": {"0": {"Message": "CHANGED"}, "1": {"Message": "NEW"}}},
                "2026-07-18T10:10:00.000Z",
            ))
        self.assertTrue(any("watermark entry" in m for m in log.output))
        out += norm.flush()
        out = [m for m in out if m.topic == "RaceControlMessages"]
        self.assertEqual(out[1].data, {"Messages": {"1": {"Message": "NEW"}}})


class AcceptedRiskNoClamp(unittest.TestCase):

    def test_second_ec_update_does_not_change_locked_stream_lag(self):
        norm = StreamNormalizer()
        norm.process_line(_line("ExtrapolatedClock", {"Utc": "2026-07-18T10:00:00.000Z"},
                                 "2026-07-18T10:00:01.000Z"))
        self.assertEqual(norm.stream_lag_s, 1.0)
        norm.process_line(_line("ExtrapolatedClock", {"Utc": "2026-07-18T08:00:00.000Z"},
                                 "2026-07-18T10:05:00.000Z"))
        self.assertEqual(norm.stream_lag_s, 1.0)

    def test_stream_lag_stays_locked_to_first_ec_across_many_updates(self):
        norm = StreamNormalizer()
        norm.process_line(_line("ExtrapolatedClock", {"Utc": "2026-07-18T10:00:00.000Z"},
                                 "2026-07-18T10:00:03.000Z"))
        self.assertEqual(norm.stream_lag_s, 3.0)
        norm.process_line(_line("ExtrapolatedClock", {"Utc": "2026-07-18T10:01:00.000Z"},
                                 "2026-07-18T10:01:50.000Z"))
        self.assertEqual(norm.stream_lag_s, 3.0)
        norm.process_line(_line("ExtrapolatedClock", {"Utc": "2026-07-18T09:00:00.000Z"},
                                 "2026-07-18T10:02:00.000Z"))
        self.assertEqual(norm.stream_lag_s, 3.0)


import base64
import json
import zlib


def _compress(payload: dict) -> str:
    raw = json.dumps(payload).encode("utf-8")
    co = zlib.compressobj(level=9, wbits=-zlib.MAX_WBITS)
    compressed = co.compress(raw) + co.flush()
    return base64.b64encode(compressed).decode("ascii")


def _compress_car_data(entries: list[dict]) -> str:
    return _compress({"Entries": entries})


def _compress_position(entries: list[dict]) -> str:
    return _compress({"Position": entries})


if __name__ == "__main__":
    unittest.main()
