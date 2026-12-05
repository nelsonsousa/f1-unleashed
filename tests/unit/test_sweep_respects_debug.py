import asyncio
import logging
import os
import time
from unittest import mock

import pytest

from app import config, main

H = 3600
LONG_AGO = 400 * H


def _make(path, age_s, is_dir=False):
    if is_dir:
        path.mkdir()
        (path / "inner.txt").write_text("x")
    else:
        path.write_text("x")
    t = time.time() - age_s
    os.utime(path, (t, t))
    return path


@pytest.fixture
def tmpdir_env(tmp_path, monkeypatch):
    d = tmp_path / "f1unleashed-test"
    d.mkdir()
    monkeypatch.setattr(config, "TMP_DIR", d)
    monkeypatch.setattr(main, "_active_session_db_paths", lambda: set())
    return d


def _debug(monkeypatch, value):
    monkeypatch.setattr(config, "REPLAY_DEBUG", value)


def _db_files(d, age_s):
    return [
        _make(d / "a.db", age_s),
        _make(d / "a.db-wal", age_s),
        _make(d / "a.db-shm", age_s),
    ]


def _lifespan_with_real_log(sweep_return, caplog):
    with mock.patch.object(main.event_key_service, "sync_registers_at_startup"), \
            mock.patch.object(main, "kill_orphan_ffmpeg"), \
            mock.patch.object(main, "_sweep_tmp_dir", return_value=sweep_return) as sweep, \
            mock.patch.object(main, "live_session_monitor", new=mock.AsyncMock()), \
            mock.patch.object(main, "schedule_self_heal", new=mock.AsyncMock()), \
            mock.patch.object(main, "track_map_calendar_poll_task", new=mock.AsyncMock()), \
            mock.patch.object(main, "track_map_fia_poll_task", new=mock.AsyncMock()), \
            mock.patch.object(main, "tmp_sweep_task", new=mock.AsyncMock()):
        async def run():
            async with main.lifespan(main.app):
                pass
        with caplog.at_level(logging.INFO):
            asyncio.run(run())
    return sweep



def test_ac1_daily_sweep_debug_true_keeps_old_databases_of_any_age(tmpdir_env, monkeypatch):
    _debug(monkeypatch, True)
    files = _db_files(tmpdir_env, LONG_AGO)
    assert main._sweep_tmp_dir(False) == 0
    assert all(f.exists() for f in files)


def test_ac1_daily_sweep_debug_true_keeps_databases_younger_than_six_hours(tmpdir_env, monkeypatch):
    _debug(monkeypatch, True)
    files = _db_files(tmpdir_env, 1 * H)
    main._sweep_tmp_dir(False)
    assert all(f.exists() for f in files)



def test_ac2_daily_sweep_debug_true_deletes_old_artifacts_and_keeps_young_ones(tmpdir_env, monkeypatch):
    _debug(monkeypatch, True)
    old_tb = _make(tmpdir_env / "trackmap_build_old", 2 * H, is_dir=True)
    young_tb = _make(tmpdir_env / "trackmap_build_young", H // 2, is_dir=True)
    old_fia = _make(tmpdir_env / "fia_doc_old.pdf", 25 * H)
    young_fia = _make(tmpdir_env / "fia_doc_young.pdf", 23 * H)
    swept = main._sweep_tmp_dir(False)
    assert not old_tb.exists()
    assert not old_fia.exists()
    assert young_tb.exists()
    assert young_fia.exists()
    assert swept == 2


def test_ac2_daily_sweep_debug_true_leaves_other_files_untouched(tmpdir_env, monkeypatch):
    _debug(monkeypatch, True)
    other = _make(tmpdir_env / "notes.txt", LONG_AGO)
    main._sweep_tmp_dir(False)
    assert other.exists()



def test_ac3_startup_sweep_debug_true_deletes_only_artifacts(tmpdir_env, monkeypatch):
    _debug(monkeypatch, True)
    dbs = _db_files(tmpdir_env, 60)
    other = _make(tmpdir_env / "notes.txt", 60)
    other_dir = _make(tmpdir_env / "somedir", 60, is_dir=True)
    tb = _make(tmpdir_env / "trackmap_build_x", 5, is_dir=True)
    fia = _make(tmpdir_env / "fia_doc_x.pdf", 5)
    swept = main._sweep_tmp_dir(True)
    assert not tb.exists()
    assert not fia.exists()
    assert all(f.exists() for f in dbs)
    assert other.exists()
    assert other_dir.exists()
    assert swept == 2


def test_ac3_lifespan_startup_runs_the_sweep_under_debug_true(monkeypatch, caplog):
    _debug(monkeypatch, True)
    sweep = _lifespan_with_real_log(0, caplog)
    sweep.assert_called_once_with(True)



def test_ac4_startup_sweep_debug_false_clears_everything_guard(tmpdir_env, monkeypatch):
    _debug(monkeypatch, False)
    made = _db_files(tmpdir_env, 60) + [
        _make(tmpdir_env / "notes.txt", 60),
        _make(tmpdir_env / "somedir", 60, is_dir=True),
        _make(tmpdir_env / "trackmap_build_x", 5, is_dir=True),
        _make(tmpdir_env / "fia_doc_x.pdf", 5),
    ]
    swept = main._sweep_tmp_dir(True)
    assert swept == len(made)
    assert list(tmpdir_env.iterdir()) == []


def test_ac4_daily_sweep_debug_false_deletes_old_inactive_databases_and_aged_artifacts_guard(tmpdir_env, monkeypatch):
    _debug(monkeypatch, False)
    old_dbs = _db_files(tmpdir_env, 7 * H)
    young_dbs = [_make(tmpdir_env / "b.db", 1 * H)]
    old_tb = _make(tmpdir_env / "trackmap_build_old", 2 * H, is_dir=True)
    young_tb = _make(tmpdir_env / "trackmap_build_young", H // 2, is_dir=True)
    old_fia = _make(tmpdir_env / "fia_doc_old.pdf", 25 * H)
    young_fia = _make(tmpdir_env / "fia_doc_young.pdf", 23 * H)
    other = _make(tmpdir_env / "notes.txt", LONG_AGO)
    swept = main._sweep_tmp_dir(False)
    assert not any(f.exists() for f in old_dbs)
    assert not old_tb.exists() and not old_fia.exists()
    assert all(f.exists() for f in young_dbs)
    assert young_tb.exists() and young_fia.exists() and other.exists()
    assert swept == 5


def test_ac4_daily_sweep_debug_false_keeps_active_databases_guard(tmpdir_env, monkeypatch):
    _debug(monkeypatch, False)
    files = _db_files(tmpdir_env, LONG_AGO)
    monkeypatch.setattr(main, "_active_session_db_paths", lambda: {tmpdir_env / "a.db"})
    assert main._sweep_tmp_dir(False) == 0
    assert all(f.exists() for f in files)


def test_ac4_lifespan_startup_runs_the_sweep_under_debug_false_guard(monkeypatch, caplog):
    _debug(monkeypatch, False)
    sweep = _lifespan_with_real_log(0, caplog)
    sweep.assert_called_once_with(True)



def test_ac5_daily_sweep_follows_the_config_debug_value_in_both_directions(tmpdir_env, monkeypatch):
    f = _make(tmpdir_env / "a.db", LONG_AGO)
    _debug(monkeypatch, True)
    main._sweep_tmp_dir(False)
    assert f.exists()
    _debug(monkeypatch, False)
    main._sweep_tmp_dir(False)
    assert not f.exists()


def test_ac5_startup_sweep_follows_the_config_debug_value_in_both_directions(tmpdir_env, monkeypatch):
    f = _make(tmpdir_env / "a.db", 60)
    _debug(monkeypatch, True)
    main._sweep_tmp_dir(True)
    assert f.exists()
    _debug(monkeypatch, False)
    main._sweep_tmp_dir(True)
    assert not f.exists()


def test_ac5_no_new_debug_setting_is_introduced():
    from app import settings
    names = [n for n in dir(settings) if "SWEEP" in n.upper() or "KEEP_TMP" in n.upper()]
    assert names == []



def test_ac6_startup_log_line_reports_the_count_cleared_guard(monkeypatch, caplog):
    _debug(monkeypatch, False)
    _lifespan_with_real_log(3, caplog)
    assert "Startup sweep: cleared 3 orphan item(s) from TMP_DIR" in caplog.text


def test_ac6_startup_log_line_reports_the_count_cleared_under_debug_true(monkeypatch, caplog):
    _debug(monkeypatch, True)
    _lifespan_with_real_log(2, caplog)
    assert "Startup sweep: cleared 2 orphan item(s) from TMP_DIR" in caplog.text


def test_ac6_daily_log_line_form_is_unchanged_guard(monkeypatch, caplog):
    calls = {"n": 0}

    async def fake_sleep(_):
        calls["n"] += 1
        if calls["n"] > 1:
            raise asyncio.CancelledError

    monkeypatch.setattr(main.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(main, "_sweep_tmp_dir", lambda startup: 4)

    async def run():
        try:
            await main.tmp_sweep_task()
        except asyncio.CancelledError:
            pass

    with caplog.at_level(logging.INFO):
        asyncio.run(run())
    assert "Daily tmp sweep: cleared 4 stale item(s) from TMP_DIR" in caplog.text
