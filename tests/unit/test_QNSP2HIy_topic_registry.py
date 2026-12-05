import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PROC = ROOT / "app" / "processing" / "processors"


def _topics():
    from app.processing import topics
    return topics


def test_registry_exposes_the_replay_topics():
    t = _topics()
    assert t.RACE_CONTROL_MESSAGE == "raceControlMessage"
    assert t.TEAM_RADIO == "teamRadio"
    assert t.TRACK_STATUS == "trackStatus"
    assert t.DRIVER_LAPS_PREFIX == "driverLaps:"
    assert t.TELEMETRY_LAP_PREFIX == "telemetryLap:"


def test_registry_helpers_build_per_driver_topics():
    t = _topics()
    assert t.driver_laps("44") == "driverLaps:44"
    assert t.telemetry_lap("44", 7) == "telemetryLap:44:7"


@pytest.mark.parametrize("const,producer", [
    ("RACE_CONTROL_MESSAGE", "race_control_processor.py"),
    ("TEAM_RADIO", "team_radio_processor.py"),
    ("TRACK_STATUS", "track_status_processor.py"),
])
def test_every_registry_topic_is_still_emitted_by_its_producer(const, producer):
    value = getattr(_topics(), const)
    src = (PROC / producer).read_text()
    assert re.search(r'emit\(\s*"%s"' % re.escape(value), src), (const, producer)


def test_driver_laps_and_telemetry_lap_emitters_match_prefixes():
    t = _topics()
    assert 'emit(f"%s{num}"' % t.DRIVER_LAPS_PREFIX in (ROOT / "app" / "processing" / "timing" / "laps.py").read_text()
    assert 'emit(f"%s{car.num}:{number}"' % t.TELEMETRY_LAP_PREFIX in (PROC / "telemetry_lap_processor.py").read_text()


def test_replay_readers_use_the_registry_not_literals():
    for rel in ("app/processing/session.py", "app/processing/database.py"):
        src = (ROOT / rel).read_text()
        for lit in ('"raceControlMessage"', '"teamRadio"', '"trackStatus"', '"driverLaps:"'):
            assert lit not in src, (rel, lit)
