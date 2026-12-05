"""Stream normalizer arrival listener."""
import base64
import json
import unittest
import zlib
from datetime import datetime

from app.processing.file_reader import RawLine
from app.processing.stream_normalizer import StreamNormalizer, _z_entry_driver_nums


def _dt(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def _compress(payload: dict) -> str:
    raw = json.dumps(payload).encode("utf-8")
    co = zlib.compressobj(level=9, wbits=-zlib.MAX_WBITS)
    compressed = co.compress(raw) + co.flush()
    return base64.b64encode(compressed).decode("ascii")


class ZEntryDriverNumsCarData(unittest.TestCase):

    def test_single_driver_entry_returns_that_driver(self):
        entry_data = {"Entries": [{"Utc": "x", "Cars": {"44": {"Channels": {}}}}]}
        self.assertEqual(_z_entry_driver_nums("CarData.z", entry_data), ["44"])

    def test_multiple_drivers_in_one_entry_returns_all(self):
        entry_data = {"Entries": [{"Utc": "x", "Cars": {"44": {}, "1": {}}}]}
        self.assertEqual(sorted(_z_entry_driver_nums("CarData.z", entry_data)), ["1", "44"])

    def test_entries_not_a_list_returns_empty(self):
        self.assertEqual(_z_entry_driver_nums("CarData.z", {"Entries": "not-a-list"}), [])

    def test_entry_without_cars_dict_is_skipped(self):
        entry_data = {"Entries": [{"Utc": "x"}, {"Utc": "y", "Cars": {"7": {}}}]}
        self.assertEqual(_z_entry_driver_nums("CarData.z", entry_data), ["7"])

    def test_non_dict_entry_in_list_is_skipped(self):
        entry_data = {"Entries": ["not-a-dict", {"Cars": {"7": {}}}]}
        self.assertEqual(_z_entry_driver_nums("CarData.z", entry_data), ["7"])


class ZEntryDriverNumsPosition(unittest.TestCase):

    def test_single_driver_entry_returns_that_driver(self):
        entry_data = {"Position": [{"Timestamp": "x", "Entries": {"44": {"X": 1, "Y": 2}}}]}
        self.assertEqual(_z_entry_driver_nums("Position.z", entry_data), ["44"])

    def test_multiple_drivers_in_one_snapshot_returns_all(self):
        entry_data = {"Position": [{"Entries": {"44": {}, "1": {}}}]}
        self.assertEqual(sorted(_z_entry_driver_nums("Position.z", entry_data)), ["1", "44"])

    def test_position_not_a_list_returns_empty(self):
        self.assertEqual(_z_entry_driver_nums("Position.z", {"Position": "not-a-list"}), [])

    def test_snapshot_without_entries_dict_is_skipped(self):
        entry_data = {"Position": [{"Timestamp": "x"}, {"Entries": {"9": {}}}]}
        self.assertEqual(_z_entry_driver_nums("Position.z", entry_data), ["9"])

    def test_non_dict_snapshot_in_list_is_skipped(self):
        entry_data = {"Position": ["not-a-dict", {"Entries": {"9": {}}}]}
        self.assertEqual(_z_entry_driver_nums("Position.z", entry_data), ["9"])


class ZEntryDriverNumsOtherTopicsAndMalformedInput(unittest.TestCase):

    def test_non_dict_entry_data_returns_empty(self):
        self.assertEqual(_z_entry_driver_nums("CarData.z", "not-a-dict"), [])
        self.assertEqual(_z_entry_driver_nums("Position.z", None), [])

    def test_unrelated_topic_returns_empty(self):
        self.assertEqual(_z_entry_driver_nums("Heartbeat", {"Entries": [{"Cars": {"1": {}}}]}), [])


class SetArrivalListenerWiring(unittest.TestCase):
    """Set arrival listener wiring."""

    def _car_data_z(self, ts: str, num: str = "44") -> str:
        return _compress({"Entries": [{"Utc": ts, "Cars": {num: {"Channels": {"2": 200}}}}]})

    def _position_z(self, ts: str, num: str = "44") -> str:
        return _compress({"Position": [{"Timestamp": ts, "Entries": {num: {"X": 1, "Y": 2}}}]})

    def test_listener_is_invoked_with_topic_num_and_wall_for_cardata(self):
        calls = []
        norm = StreamNormalizer(_now=lambda: 42.0)
        norm.set_arrival_listener(lambda topic, num, wall: calls.append((topic, num, wall)))
        line = RawLine(
            topic="CarData.z", data=self._car_data_z("2026-10-01T10:00:00.000Z"),
            envelope_ts=_dt("2026-10-01T10:00:00.000Z"),
        )
        norm.process_line(line)
        self.assertEqual(calls, [("CarData.z", "44", 42.0)])

    def test_listener_is_invoked_for_position(self):
        calls = []
        norm = StreamNormalizer(_now=lambda: 7.5)
        norm.set_arrival_listener(lambda topic, num, wall: calls.append((topic, num, wall)))
        line = RawLine(
            topic="Position.z", data=self._position_z("2026-10-01T10:00:00.000Z"),
            envelope_ts=_dt("2026-10-01T10:00:00.000Z"),
        )
        norm.process_line(line)
        self.assertEqual(calls, [("Position.z", "44", 7.5)])

    def test_no_listener_set_does_not_raise_and_releases_normally(self):
        norm = StreamNormalizer()
        line = RawLine(
            topic="CarData.z", data=self._car_data_z("2026-10-01T10:00:00.000Z"),
            envelope_ts=_dt("2026-10-01T10:00:00.000Z"),
        )
        norm.process_line(line)

    def test_set_arrival_listener_can_be_cleared_with_none(self):
        calls = []
        norm = StreamNormalizer(_now=lambda: 1.0)
        norm.set_arrival_listener(lambda topic, num, wall: calls.append((topic, num, wall)))
        norm.set_arrival_listener(None)
        line = RawLine(
            topic="CarData.z", data=self._car_data_z("2026-10-01T10:00:00.000Z"),
            envelope_ts=_dt("2026-10-01T10:00:00.000Z"),
        )
        norm.process_line(line)
        self.assertEqual(calls, [])


class HeartbeatArrivalListener(unittest.TestCase):

    def _heartbeat(self) -> RawLine:
        return RawLine(
            topic="Heartbeat", data={"Utc": "2026-10-01T10:00:00.000Z"},
            envelope_ts=_dt("2026-10-01T10:00:00.000Z"),
        )

    def test_heartbeat_invokes_listener_with_empty_num_and_wall(self):
        calls = []
        norm = StreamNormalizer(_now=lambda: 9.0)
        norm.set_arrival_listener(lambda topic, num, wall: calls.append((topic, num, wall)))
        out = norm.process_line(self._heartbeat())
        self.assertEqual(calls, [("Heartbeat", "", 9.0)])
        self.assertTrue(any(m.topic == "Heartbeat" for m in out))

    def test_heartbeat_without_listener_still_forwards(self):
        norm = StreamNormalizer()
        out = norm.process_line(self._heartbeat())
        self.assertTrue(any(m.topic == "Heartbeat" for m in out))


if __name__ == "__main__":
    unittest.main()
