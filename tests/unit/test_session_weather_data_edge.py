"""Session weather data edge."""

import json
import time
from datetime import datetime, timedelta, timezone
from unittest import mock

import pytest

from app.processing.database import SessionDatabase
from app.processing.session import SessionEngine
from tests.unit.weather_step_harness import (
    DATA_END_MS, WEATHER_TOPICS, build, make_session, run)

START = datetime(2026, 10, 24, 17, 0, 0, tzinfo=timezone.utc)
DATA_END = 5_000_000
WEATHER_AT = 9_000_000


def make_engine(tmp_path, live=False, db_path=None):
    sess = tmp_path / "cache" / "2026" / "2026-10-23_Austin" / "Practice3"
    sess.mkdir(parents=True, exist_ok=True)
    db = SessionDatabase(sess, db_path=db_path or tmp_path / "e.db")
    db.open()
    engine = SessionEngine(sess, "2026_2026-10-23_Austin_Practice3",
                           session_type="practice", live=live)
    engine._db = db
    engine._running = True
    engine._start_time = START
    return engine, db


def fill(db, weather_topic="weatherForecast"):
    db.set_meta("start_time", START.isoformat())
    db.save_messages([(ms, "heartbeat", json.dumps({"ms": ms}))
                      for ms in range(0, DATA_END + 1, 1_000_000)])
    db.save_messages([(WEATHER_AT, weather_topic, json.dumps({"x": 1}))])


@pytest.mark.parametrize("topic", WEATHER_TOPICS)
@pytest.mark.parametrize("live", [False, True], ids=["replay", "live"])
def test_ac_c1_data_edge_ignores_every_weather_topic(tmp_path, live, topic):
    engine, db = make_engine(tmp_path, live=live)
    fill(db, topic)
    assert engine._data_edge_ms() == DATA_END
    db.close()


def test_ac_c1_cached_data_edge_ignores_weather_rows(tmp_path):
    engine, db = make_engine(tmp_path)
    fill(db)
    engine._preprocess_done.set()
    assert engine._data_edge_ms() == DATA_END
    db.save_messages([(WEATHER_AT + 1, "weatherAlert", "{}")])
    assert engine._data_edge_ms() == DATA_END
    engine._cached_data_edge_ms = None
    assert engine._data_edge_ms() == DATA_END
    db.close()


def test_ac_c1_a_database_holding_only_weather_rows_has_no_data_edge(tmp_path):
    engine, db = make_engine(tmp_path)
    db.set_meta("start_time", START.isoformat())
    db.save_messages([(WEATHER_AT, "weatherForecast", "{}")])
    assert not engine._data_edge_ms()
    db.close()


def test_ac_c2_duration_end_time_and_data_edge_reported_to_the_client_are_the_data_span(tmp_path):
    engine, db = make_engine(tmp_path)
    fill(db)
    engine._preprocess_done.set()
    engine._update_duration()
    payload = engine._state_full_payload([], None)
    assert payload["duration"] == DATA_END / 1000.0
    assert payload["dataEdge"] == DATA_END / 1000.0
    assert payload["endTime"] == (START + timedelta(seconds=DATA_END / 1000.0)).isoformat()
    db.close()


def test_ac_c2_duration_is_the_data_span_while_the_build_is_still_running(tmp_path):
    engine, db = make_engine(tmp_path)
    fill(db)
    engine._update_duration()
    assert engine._duration == DATA_END / 1000.0
    db.close()


def test_ac_c6_live_written_weather_row_past_the_data_end_does_not_stretch_a_live_duration(tmp_path):
    engine, db = make_engine(tmp_path, live=True)
    fill(db)
    engine._audio_edge_offset = lambda: None
    engine._live_ended = lambda: True
    with mock.patch("app.processing.session.live_capture") as cap:
        cap.caught_up_generation.return_value = engine._ref_generation
        engine._update_duration()
    assert engine._duration == DATA_END / 1000.0
    db.close()


def test_ac_c7_the_live_reference_ignores_a_weather_row_that_is_the_newest_row(tmp_path):
    engine, db = make_engine(tmp_path, live=True)
    db.set_meta("start_time", START.isoformat())
    db.save_messages([(0, "heartbeat", "{}")])
    engine._ref_arm_rowid = db.get_max_rowid()
    db.save_messages([(4_000, "heartbeat", "{}"), (WEATHER_AT, "weatherForecast", "{}")])
    with mock.patch("app.processing.session.live_capture") as cap:
        cap.caught_up_generation.return_value = engine._ref_generation
        before = time.monotonic()
        engine._observe_live_reference()
    assert engine._live_ref_mono is not None
    assert engine._live_ref_mono >= before - 4.5
    assert engine._ref_arm_rowid is None
    db.close()


def test_ac_c7_a_weather_only_batch_after_arming_does_not_arm_the_reference(tmp_path):
    engine, db = make_engine(tmp_path, live=True)
    db.set_meta("start_time", START.isoformat())
    db.save_messages([(0, "heartbeat", "{}")])
    engine._ref_arm_rowid = db.get_max_rowid()
    db.save_messages([(WEATHER_AT, "weatherForecast", "{}")])
    with mock.patch("app.processing.session.live_capture") as cap:
        cap.caught_up_generation.return_value = engine._ref_generation
        engine._observe_live_reference()
    assert engine._live_ref_mono is None
    assert engine._ref_arm_rowid is not None
    db.close()


SHAPES = {
    "p2": ((5, 12, 20, 430, 428), (8, 16, 420)),
    "p3": ((5, 12, 20, 500, 4100), (8, 16, 480, 4107)),
    "qualifying": ((5, 12, 20, 160, 3150), (0, 8, 16, 156, 3154)),
}


@pytest.mark.parametrize("name", sorted(SHAPES))
def test_ac_c5_a_built_session_reports_the_data_span_not_the_weather_span(tmp_path, name):
    forecasts, stamps = SHAPES[name]
    first_ms = 395 if name == "qualifying" else 0
    sess = make_session(tmp_path, forecasts, stamps, first_ms=first_ms)
    built = run(build(tmp_path, sess))
    engine, db = make_engine(tmp_path, db_path=built.db_path)
    engine._preprocess_done.set()
    engine._update_duration()
    payload = engine._state_full_payload([], None)
    assert payload["dataEdge"] == DATA_END_MS / 1000.0
    assert payload["duration"] == DATA_END_MS / 1000.0
    db.close()
