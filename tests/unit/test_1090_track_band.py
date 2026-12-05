import json
import math
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.processing.message_bus import SessionMessageBus
from app.processing.processors.live_position_corrected_processor import (
    LivePositionCorrectedProcessor,
)
from app.processing.processors.live_position_processor import LivePositionProcessor
from app.services.track_calibration import load_band_m
from tests.unit.live_processors_support import CALIBRATION, at, circle

PROCESSORS = (LivePositionProcessor, LivePositionCorrectedProcessor)


def event_dir(meta):
    path = Path(tempfile.mkdtemp(prefix="band-1090-"))
    if meta is not None:
        (path / "trackMetadata.json").write_text(meta if isinstance(meta, str) else json.dumps(meta))
    return path


def track(**extra):
    return {"centreline_points_pdf": circle()[0].tolist(), "svg_to_meters": 1.0, **extra}


def rows_for(cls, directory, fixes):
    bus = SessionMessageBus()
    seen = []
    bus.tap(lambda topic, data, ct: seen.append((topic, data)))
    cls(bus, "practice", directory).subscribe()
    bus.emit("trackCalibration", dict(CALIBRATION), at(0))
    for ms, lateral in fixes:
        r = 300.0 + lateral if lateral is not None else 0.0
        entry = {"X": r * math.cos(1.0) * 10.0, "Y": r * math.sin(1.0) * 10.0, "Z": 1}
        bus.emit("Position.z", {"Position": [{"Entries": {"44": entry}}]}, at(ms))
    return [d for t, d in seen if t == "livePosition:44"]


def row_at(cls, directory, lateral):
    bus = SessionMessageBus()
    seen = []
    bus.tap(lambda topic, data, ct: seen.append((topic, data)))
    cls(bus, "practice", directory).subscribe()
    bus.emit("trackCalibration", dict(CALIBRATION), at(0))
    angle = 1.0
    r = 300.0 + lateral
    entry = {"X": r * math.cos(angle) * 10.0, "Y": r * math.sin(angle) * 10.0, "Z": 1}
    bus.emit("Position.z", {"Position": [{"Entries": {"44": entry}}]}, at(1000))
    return next(d for t, d in seen if t == "livePosition:44")


class LoadBand(unittest.TestCase):
    def test_default_is_twelve_metres(self):
        self.assertEqual(load_band_m(event_dir(track())), 12.0)

    def test_the_track_value_wins(self):
        self.assertEqual(load_band_m(event_dir(track(band_m=19.5))), 19.5)

    def test_unusable_values_give_the_default(self):
        for meta in (None, "not json", "[]", track(band_m="6"), track(band_m=True), track(band_m=0),
                     track(band_m=-3), track(band_m=None), '{"band_m": NaN}'):
            with self.subTest(meta=str(meta)[:40]):
                self.assertEqual(load_band_m(event_dir(meta)), 12.0)


class ProcessorsUseTheTrackBand(unittest.TestCase):
    def test_default_band(self):
        for cls in PROCESSORS:
            with self.subTest(cls.__name__):
                self.assertIsNotNone(row_at(cls, event_dir(track()), 11.0)["dp"])
                row = row_at(cls, event_dir(track()), 13.0)
                self.assertIsNone(row["dp"])
                self.assertIsNotNone(row["mdp"])

    def test_wide_and_narrow_tracks(self):
        for cls in PROCESSORS:
            with self.subTest(cls.__name__):
                self.assertIsNotNone(row_at(cls, event_dir(track(band_m=20)), 15.0)["dp"])
                self.assertIsNone(row_at(cls, event_dir(track(band_m=6)), 8.0)["dp"])


class BeyondTheProjector(unittest.TestCase):
    def test_a_car_over_100_m_out_is_flagged_far(self):
        for cls in PROCESSORS:
            for lateral in (150.0, -150.0):
                with self.subTest(cls.__name__, lateral=lateral):
                    row = row_at(cls, event_dir(track()), lateral)
                    self.assertEqual((row["far"], row["dp"], row["mdp"], row["valid"]), (True, None, None, True))
                    self.assertIsNotNone(row["x"])

    def test_other_rows_are_not_flagged(self):
        for cls in PROCESSORS:
            with self.subTest(cls.__name__):
                rows = rows_for(cls, event_dir(track()), [(2000, 0.0), (2250, 40.0), (1000, 150.0), (2500, None)])
                self.assertEqual([("far" in r) for r in rows], [False] * 4)
                self.assertEqual((rows[2]["dp"], rows[2]["mdp"]), (None, None))
                self.assertFalse(rows[3]["valid"])


class RebuildKeepsTheBand(unittest.TestCase):
    def test_a_track_map_rebuild_keeps_the_track_band_and_calibration(self):
        from app import main
        directory = event_dir(track(band_m=19, calibration={"scale": 1}))
        with mock.patch.object(main, "build_track_map", return_value=("<svg/>", {"length_m": 1})):
            main._build_track_map_sync(2026, "x", "x.pdf", 1, directory)
        meta = json.loads((directory / "trackMetadata.json").read_text())
        self.assertEqual((meta["band_m"], meta["calibration"], meta["length_m"]), (19, {"scale": 1}, 1))

    def test_a_rebuild_without_stored_values_adds_none(self):
        from app import main
        directory = event_dir(None)
        with mock.patch.object(main, "build_track_map", return_value=("<svg/>", {"length_m": 1})):
            main._build_track_map_sync(2026, "x", "x.pdf", 1, directory)
        self.assertEqual(json.loads((directory / "trackMetadata.json").read_text()), {"length_m": 1})


if __name__ == "__main__":
    unittest.main()
