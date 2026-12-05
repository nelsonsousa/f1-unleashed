"""Weather forecast first emit."""

import asyncio
import json
import logging
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.processing import database as dbmod
from app.services import weather_forecast as wf

FORECAST = {
    "time": ["2026-10-23T20:45", "2026-10-23T21:00", "2026-10-23T21:15",
             "2026-10-23T21:30", "2026-10-23T21:45"],
    "weather_code": [0, 0, 61, 61, 61],
    "precipitation_probability": [0, 0, 70, 80, 90],
    "is_day": [1, 1, 1, 1, 1],
}
START_AGE_S = 100


@pytest.fixture
def env(tmp_path, monkeypatch):
    session_dir = tmp_path / "cache" / "2026" / "Austin" / "Practice2"
    session_dir.mkdir(parents=True)
    monkeypatch.setattr(dbmod, "TRANSIENT_DB_DIR", tmp_path / "tmpdb")
    monkeypatch.setattr(wf, "REFRESH_INTERVAL_S", 3600)
    monkeypatch.setattr(wf, "READY_WAIT_TIMEOUT_S", 10, raising=False)
    monkeypatch.setattr(wf, "READY_POLL_INTERVAL_S", 0.05, raising=False)
    calls = {"n": 0}

    async def fake_fetch(_session_dir):
        calls["n"] += 1
        return dict(FORECAST) if calls["n"] == 1 else None

    monkeypatch.setattr(wf, "fetch_forecast", fake_fetch)
    return session_dir


def _db_path(session_dir):
    return dbmod.transient_db_path(Path(session_dir))


def make_db(session_dir, start_time):
    db = dbmod.SessionDatabase(session_dir, db_path=_db_path(session_dir))
    db.open()
    if start_time is not None:
        db.set_meta("start_time", start_time.isoformat())
    db.close()


def forecast_rows(session_dir):
    p = _db_path(session_dir)
    if not p.exists():
        return []
    con = sqlite3.connect(str(p))
    try:
        return con.execute(
            "SELECT offset_ms, data FROM messages WHERE topic='weatherForecast' "
            "ORDER BY rowid").fetchall()
    except sqlite3.Error:
        return []
    finally:
        con.close()


async def wait_for_rows(session_dir, n, timeout):
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while loop.time() < end:
        if len(forecast_rows(session_dir)) >= n:
            return True
        await asyncio.sleep(0.05)
    return False


async def stop_task(cap):
    task = cap._task
    cap.stop()
    if task is not None:
        try:
            await asyncio.wait_for(task, 2)
        except (asyncio.CancelledError, asyncio.TimeoutError):
            pass


def test_ac1_1_snapshot_captured_before_db_exists_is_emitted_when_db_appears(env):
    async def scenario():
        t0 = datetime.now(timezone.utc)
        cap = wf.ForecastCapture()
        cap.start(env, "Austin")
        await asyncio.sleep(1.5)
        make_db(env, t0 - timedelta(seconds=START_AGE_S))
        got = await wait_for_rows(env, 1, 6)
        await stop_task(cap)
        return got

    assert asyncio.run(scenario()), (
        "no weatherForecast row within 6 s of the DB becoming ready "
        "(the first snapshot was dropped until the next 3600 s refresh)")
    rows = forecast_rows(env)
    assert len(rows) == 1
    payload = json.loads(rows[0][1])
    assert [s["when"] for s in payload["slots"]] == ["Now", "15'", "30'", "60'"]


def test_ac1_1_snapshot_captured_when_db_exists_but_start_time_unset_is_emitted_later(env):
    async def scenario():
        t0 = datetime.now(timezone.utc)
        make_db(env, None)
        cap = wf.ForecastCapture()
        cap.start(env, "Austin")
        await asyncio.sleep(1.5)
        make_db(env, t0 - timedelta(seconds=START_AGE_S))
        got = await wait_for_rows(env, 1, 6)
        await stop_task(cap)
        return got

    assert asyncio.run(scenario()), (
        "no weatherForecast row within 6 s of start_time being set")
    assert len(forecast_rows(env)) == 1


def test_ac1_2_late_emit_offset_uses_capture_time_not_emit_time(env):
    async def scenario():
        t0 = datetime.now(timezone.utc)
        cap = wf.ForecastCapture()
        cap.start(env, "Austin")
        await asyncio.sleep(1.5)
        make_db(env, t0 - timedelta(seconds=START_AGE_S))
        got = await wait_for_rows(env, 1, 6)
        await stop_task(cap)
        return got

    assert asyncio.run(scenario()), "row never emitted"
    offset_ms, data = forecast_rows(env)[0]
    base = START_AGE_S * 1000
    assert base - 1000 <= offset_ms < base + 1000, (
        f"offset {offset_ms} ms is not the capture-time offset (~{base} ms); "
        f"an emit-time offset would be ~{base + 1500} ms or more")
    payload = json.loads(data)
    assert set(payload) == {"captured", "slots"}
    assert payload["captured"].endswith("Z")
    assert payload["slots"][0]["when"] == "Now"
    s30 = payload["slots"][2]
    assert (s30["when"], s30["wet"], s30["prob"]) == ("30'", True, 70)


def test_ac1_3_db_ready_at_first_attempt_emits_exactly_one_row_without_delay(env):
    async def scenario():
        t0 = datetime.now(timezone.utc)
        make_db(env, t0 - timedelta(seconds=START_AGE_S))
        cap = wf.ForecastCapture()
        cap.start(env, "Austin")
        got = await wait_for_rows(env, 1, 2)
        await asyncio.sleep(0.7)
        await stop_task(cap)
        return got

    assert asyncio.run(scenario()), "row not emitted within 2 s with DB ready"
    rows = forecast_rows(env)
    assert len(rows) == 1, f"expected exactly one row, got {len(rows)}"
    base = START_AGE_S * 1000
    assert base - 1000 <= rows[0][0] < base + 1000


def test_ac1_4_db_never_ready_snapshot_still_appended_and_single_warning(env, monkeypatch, caplog):
    monkeypatch.setattr(wf, "READY_WAIT_TIMEOUT_S", 0.5, raising=False)

    async def scenario():
        ticks = {"n": 0}

        async def ticker():
            while True:
                ticks["n"] += 1
                await asyncio.sleep(0.01)

        tk = asyncio.create_task(ticker())
        cap = wf.ForecastCapture()
        with caplog.at_level(logging.WARNING, logger=wf.logger.name):
            cap.start(env, "Austin")
            await asyncio.sleep(2.0)
            await stop_task(cap)
        tk.cancel()
        return ticks["n"]

    ticks = asyncio.run(scenario())
    lines = (env / wf.FORECAST_FILE).read_text().splitlines()
    assert len(lines) == 1 and json.loads(lines[0])["weather_code"] == FORECAST["weather_code"]
    warns = [r for r in caplog.records
             if r.name == wf.logger.name and r.levelno >= logging.WARNING]
    assert len(warns) == 1, (
        f"expected exactly one warning when the DB never becomes ready, got {len(warns)}")
    assert forecast_rows(env) == []
    assert ticks > 50, f"event loop starved: only {ticks} ticks of 10 ms in 2 s"


def test_ac1_4_wait_is_bounded_loop_continues_to_next_refresh(env, monkeypatch):
    monkeypatch.setattr(wf, "READY_WAIT_TIMEOUT_S", 0.3, raising=False)
    monkeypatch.setattr(wf, "REFRESH_INTERVAL_S", 0.5)
    calls = {"n": 0}

    async def fetch(_d):
        calls["n"] += 1
        return dict(FORECAST)

    monkeypatch.setattr(wf, "fetch_forecast", fetch)

    async def scenario():
        cap = wf.ForecastCapture()
        cap.start(env, "Austin")
        await asyncio.sleep(2.5)
        await stop_task(cap)

    asyncio.run(scenario())
    assert calls["n"] >= 2, (
        f"loop did not move on after the bounded wait: {calls['n']} fetch(es) in 2.5 s")
    assert len((env / wf.FORECAST_FILE).read_text().splitlines()) == calls["n"]


def test_ac1_5_cancel_during_wait_ends_cleanly_and_emits_nothing(env):
    async def scenario():
        t0 = datetime.now(timezone.utc)
        cap = wf.ForecastCapture()
        cap.start(env, "Austin")
        task = cap._task
        await asyncio.sleep(0.5)
        cap.stop()
        await asyncio.sleep(0.3)
        done, cancelled = task.done(), task.cancelled()
        make_db(env, t0 - timedelta(seconds=START_AGE_S))
        await asyncio.sleep(0.5)
        return done, cancelled

    done, cancelled = asyncio.run(scenario())
    assert done and cancelled, "capture task did not end cleanly on stop during the wait"
    assert forecast_rows(env) == [], "a row was emitted after the capture was stopped"


def test_ac1_5_cancel_during_wait_leaves_no_pending_task_or_exception(env):
    async def scenario():
        cap = wf.ForecastCapture()
        cap.start(env, "Austin")
        task = cap._task
        await asyncio.sleep(0.4)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 1)
        return task

    task = asyncio.run(scenario())
    assert task.cancelled()
