import json
import os
import socket
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import pandas as pd

import app.routers.races as races_mod

KEY = "2026-09-06_Monza"


def _frame():
    return pd.DataFrame([{
        "EventName": "Italian Grand Prix", "RoundNumber": 14, "Country": "Italy",
        "Location": "Monza", "EventDate": "2026-09-06", "EventFormat": "conventional",
        "Session1": "Practice 1", "Session1DateUtc": pd.Timestamp("2026-09-04T10:00:00"),
    }])


class ScheduleTrackFlagsTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.cache = Path(self._tmp.name)

    def _event(self, cache_key=KEY):
        keys = {"Italian Grand Prix": {"round_key": "14", "cache_key": cache_key}} if cache_key else {}
        with mock.patch.object(races_mod, "get_event_schedule", return_value=_frame()), \
             mock.patch.object(races_mod, "resolve_round_keys", return_value=keys), \
             mock.patch.object(races_mod, "CACHE_DIR", self.cache, create=True):
            return races_mod.get_schedule(2026)["events"][0]

    def _event_dir(self):
        d = self.cache / "2026" / KEY
        d.mkdir(parents=True)
        return d

    def test_built_and_calibrated(self):
        d = self._event_dir()
        (d / "trackMap.svg").write_text("<svg/>")
        (d / "trackMetadata.json").write_text(json.dumps({"calibration": {"scale": 1.0}}))
        ev = self._event()
        self.assertIs(ev["track_map"], True)
        self.assertIs(ev["calibrated"], True)

    def test_built_and_uncalibrated(self):
        d = self._event_dir()
        (d / "trackMap.svg").write_text("<svg/>")
        (d / "trackMetadata.json").write_text(json.dumps({"length_m": 5793.0}))
        ev = self._event()
        self.assertIs(ev["track_map"], True)
        self.assertIs(ev["calibrated"], False)

    def test_built_without_metadata_file_is_uncalibrated(self):
        (self._event_dir() / "trackMap.svg").write_text("<svg/>")
        ev = self._event()
        self.assertIs(ev["track_map"], True)
        self.assertIs(ev["calibrated"], False)

    def test_corrupt_metadata_is_uncalibrated(self):
        d = self._event_dir()
        (d / "trackMap.svg").write_text("<svg/>")
        (d / "trackMetadata.json").write_text("{not json")
        ev = self._event()
        self.assertIs(ev["track_map"], True)
        self.assertIs(ev["calibrated"], False)

    def test_null_calibration_is_uncalibrated(self):
        d = self._event_dir()
        (d / "trackMap.svg").write_text("<svg/>")
        (d / "trackMetadata.json").write_text(json.dumps({"calibration": None}))
        self.assertIs(self._event()["calibrated"], False)

    def test_missing_map_has_neither_flag(self):
        self._event_dir()
        ev = self._event()
        self.assertIs(ev["track_map"], False)
        self.assertIs(ev["calibrated"], False)

    def test_calibration_without_map_is_not_reported_calibrated(self):
        d = self._event_dir()
        (d / "trackMetadata.json").write_text(json.dumps({"calibration": {"scale": 1.0}}))
        ev = self._event()
        self.assertIs(ev["track_map"], False)
        self.assertIs(ev["calibrated"], False)

    def test_event_without_cache_key_has_neither_flag(self):
        ev = self._event(cache_key=None)
        self.assertIsNone(ev["cache_key"])
        self.assertIs(ev["track_map"], False)
        self.assertIs(ev["calibrated"], False)


OTHER_KEY = "2026-06-14_Barcelona"


def _two_frame():
    row = _frame().iloc[0].to_dict()
    other = dict(row, EventName="Spanish Grand Prix", RoundNumber=9, Location="Barcelona", EventDate="2026-06-14")
    return pd.DataFrame([row, other])


class ScheduleSurvivesUnreadableTrackFilesTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.cache = Path(self._tmp.name)
        self._locked = []
        self.addCleanup(self._unlock)
        healthy = self.cache / "2026" / OTHER_KEY
        healthy.mkdir(parents=True)
        (healthy / "trackMap.svg").write_text("<svg/>")
        (healthy / "trackMetadata.json").write_text(json.dumps({"calibration": {"scale": 1.0}}))

    def _unlock(self):
        for path in self._locked:
            path.chmod(0o755)

    def _lock(self, path):
        self._locked.append(path)
        path.chmod(0)

    def _events(self, key=KEY):
        keys = {
            "Italian Grand Prix": {"round_key": "14", "cache_key": key},
            "Spanish Grand Prix": {"round_key": "9", "cache_key": OTHER_KEY},
        }
        with mock.patch.object(races_mod, "get_event_schedule", return_value=_two_frame()), \
             mock.patch.object(races_mod, "resolve_round_keys", return_value=keys), \
             mock.patch.object(races_mod, "CACHE_DIR", self.cache, create=True):
            return races_mod.get_schedule(2026)["events"]

    def _assert_bad_event_only(self, events):
        self.assertEqual([e["name"] for e in events], ["Italian Grand Prix", "Spanish Grand Prix"])
        self.assertIs(events[0]["track_map"], False)
        self.assertIs(events[0]["calibrated"], False)
        self.assertIs(events[1]["track_map"], True)
        self.assertIs(events[1]["calibrated"], True)

    def test_unreadable_event_folder(self):
        d = self.cache / "2026" / KEY
        d.mkdir(parents=True)
        (d / "trackMap.svg").write_text("<svg/>")
        self._lock(d)
        self._assert_bad_event_only(self._events())

    def test_deeply_nested_metadata_json(self):
        d = self.cache / "2026" / KEY
        d.mkdir(parents=True)
        (d / "trackMap.svg").write_text("<svg/>")
        (d / "trackMetadata.json").write_text("[" * 100000)
        events = self._events()
        self.assertIs(events[0]["track_map"], True)
        self.assertIs(events[0]["calibrated"], False)
        self.assertIs(events[1]["calibrated"], True)

    def test_unreadable_season_folder(self):
        self._lock(self.cache / "2026")
        events = self._events()
        self.assertEqual(len(events), 2)
        for e in events:
            self.assertIs(e["track_map"], False)
            self.assertIs(e["calibrated"], False)

    def test_overlong_cache_key(self):
        self._assert_bad_event_only(self._events(key="x" * 300))


class TrackFlagsCacheTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.folder = Path(self._tmp.name) / "2026" / KEY
        self.folder.mkdir(parents=True)
        (self.folder / "trackMap.svg").write_text("<svg/>")
        self.meta = self.folder / "trackMetadata.json"

    def _flags(self):
        with mock.patch.object(races_mod, "CACHE_DIR", Path(self._tmp.name), create=True):
            return races_mod._track_flags(2026, KEY)

    def _parses(self, calls=1):
        with mock.patch.object(races_mod.json, "loads", side_effect=json.loads) as loads:
            results = [self._flags() for _ in range(calls)]
        return results, loads.call_count

    def test_repeated_calls_parse_the_metadata_once(self):
        self.meta.write_text(json.dumps({"calibration": {"scale": 1.0}}))
        results, parses = self._parses(calls=5)
        self.assertEqual(parses, 1)
        self.assertEqual(results, [{"track_map": True, "calibrated": True}] * 5)

    def test_changed_mtime_invalidates_the_cached_result(self):
        self.meta.write_text('{"calibration":{"a":1}}')
        os.utime(self.meta, ns=(1_000_000_000_000_000_000, 1_000_000_000_000_000_000))
        self.assertTrue(self._flags()["calibrated"])
        self.meta.write_text('{"calibration":[1,2,3]}')
        os.utime(self.meta, ns=(1_100_000_000_000_000_000, 1_100_000_000_000_000_000))
        self.assertEqual(self.meta.stat().st_size, 23)
        results, parses = self._parses()
        self.assertEqual(parses, 1)
        self.assertFalse(results[0]["calibrated"])

    def test_changed_size_invalidates_the_cached_result(self):
        self.meta.write_text('{"calibration":{"a":1}}')
        fixed = 1_000_000_000_000_000_000
        os.utime(self.meta, ns=(fixed, fixed))
        self.assertTrue(self._flags()["calibrated"])
        self.meta.write_text('{"calibration":null}')
        os.utime(self.meta, ns=(fixed, fixed))
        results, parses = self._parses()
        self.assertEqual(parses, 1)
        self.assertFalse(results[0]["calibrated"])

    def test_a_deleted_metadata_file_is_not_served_from_the_cache(self):
        self.meta.write_text(json.dumps({"calibration": {"scale": 1.0}}))
        self.assertTrue(self._flags()["calibrated"])
        self.meta.unlink()
        self.assertEqual(self._flags(), {"track_map": True, "calibrated": False})

    def test_a_deleted_map_is_not_served_from_the_cache(self):
        self.meta.write_text(json.dumps({"calibration": {"scale": 1.0}}))
        self.assertTrue(self._flags()["track_map"])
        (self.folder / "trackMap.svg").unlink()
        self.assertEqual(self._flags(), {"track_map": False, "calibrated": False})

    def test_errors_stay_false_and_are_not_cached_as_success(self):
        self.meta.write_text("[" * 50000)
        self.assertEqual(self._flags(), {"track_map": True, "calibrated": False})
        self.meta.write_text(json.dumps({"calibration": {"scale": 1.0}}))
        self.assertEqual(self._flags(), {"track_map": True, "calibrated": True})

    def test_cache_is_bounded(self):
        self.meta.write_text(json.dumps({"calibration": {"scale": 1.0}}))
        with mock.patch.object(races_mod, "_FLAGS_CACHE_MAX", 3):
            for i in range(10):
                folder = Path(self._tmp.name) / "2026" / f"2026-01-0{i}_Bound"
                folder.mkdir(parents=True)
                (folder / "trackMap.svg").write_text("<svg/>")
                (folder / "trackMetadata.json").write_text(json.dumps({"calibration": {"i": i}}))
                with mock.patch.object(races_mod, "CACHE_DIR", Path(self._tmp.name), create=True):
                    self.assertTrue(races_mod._track_flags(2026, folder.name)["calibrated"])
            self.assertLessEqual(len(races_mod._FLAGS_CACHE), 3)


class TrackFlagsSpecialFilesTest(unittest.TestCase):
    TIMEOUT = 5

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.folder = Path(self._tmp.name) / "2026" / KEY
        self.folder.mkdir(parents=True)
        self._fifos = []
        self.addCleanup(self._release_fifos)

    def _release_fifos(self):
        for path in self._fifos:
            try:
                fd = os.open(path, os.O_RDWR | os.O_NONBLOCK)
                os.close(fd)
            except OSError:
                pass

    def _fifo(self, name):
        path = self.folder / name
        os.mkfifo(path)
        self._fifos.append(path)
        return path

    def _flags_with_timeout(self):
        box = {}

        def run():
            with mock.patch.object(races_mod, "CACHE_DIR", Path(self._tmp.name), create=True):
                box["flags"] = races_mod._track_flags(2026, KEY)

        t = threading.Thread(target=run, daemon=True)
        t.start()
        t.join(self.TIMEOUT)
        self.assertFalse(t.is_alive(), "_track_flags blocked on a special file")
        return box["flags"]

    def test_fifo_named_track_metadata_does_not_hang(self):
        (self.folder / "trackMap.svg").write_text("<svg/>")
        self._fifo("trackMetadata.json")
        self.assertEqual(self._flags_with_timeout(), {"track_map": True, "calibrated": False})

    def test_fifo_named_track_map_does_not_hang(self):
        self._fifo("trackMap.svg")
        self.assertEqual(self._flags_with_timeout(), {"track_map": False, "calibrated": False})

    def test_symlink_to_a_fifo_as_metadata_does_not_hang(self):
        (self.folder / "trackMap.svg").write_text("<svg/>")
        target = self._fifo("pipe")
        (self.folder / "trackMetadata.json").symlink_to(target)
        self.assertEqual(self._flags_with_timeout(), {"track_map": True, "calibrated": False})

    def test_unix_socket_as_metadata_is_refused(self):
        (self.folder / "trackMap.svg").write_text("<svg/>")
        sock = socket.socket(socket.AF_UNIX)
        self.addCleanup(sock.close)
        origin = os.getcwd()
        os.chdir(self.folder)
        try:
            sock.bind("trackMetadata.json")
        except OSError as error:
            self.skipTest(f"cannot bind a unix socket here: {error}")
        finally:
            os.chdir(origin)
        self.assertEqual(self._flags_with_timeout(), {"track_map": True, "calibrated": False})

    def test_directory_as_metadata_is_refused(self):
        (self.folder / "trackMap.svg").write_text("<svg/>")
        (self.folder / "trackMetadata.json").mkdir()
        self.assertEqual(self._flags_with_timeout(), {"track_map": True, "calibrated": False})

    def test_metadata_swapped_for_a_fifo_after_the_stat_does_not_hang(self):
        (self.folder / "trackMap.svg").write_text("<svg/>")
        self._fifo("trackMetadata.json")
        real_stat = races_mod._regular_stat
        regular = os.stat(self.folder / "trackMap.svg")

        def lying(path):
            return regular if Path(path).name == "trackMetadata.json" else real_stat(path)

        with mock.patch.object(races_mod, "_regular_stat", side_effect=lying):
            self.assertEqual(self._flags_with_timeout(), {"track_map": True, "calibrated": False})

    def test_regular_files_still_report_calibrated(self):
        (self.folder / "trackMap.svg").write_text("<svg/>")
        (self.folder / "trackMetadata.json").write_text(json.dumps({"calibration": {"scale": 1.0}}))
        self.assertEqual(self._flags_with_timeout(), {"track_map": True, "calibrated": True})


if __name__ == "__main__":
    unittest.main()
