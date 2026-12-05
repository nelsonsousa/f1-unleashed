import asyncio
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import app.processing.preprocessor as preprocessor_module
import app.processing.session as session_module
from app.processing.preprocessor import SessionPreProcessor
from app.processing.session import SessionEngine


def _env(topic, data, dt="2026-07-18T10:00:00.000Z"):
    return json.dumps({"Type": topic, "DateTime": dt, "Json": data})


def _si(type_, name=None, **extra):
    si = {"Key": 11330, "Type": type_, "Name": name or type_,
          "StartDate": "2026-07-18T14:00:00", "GmtOffset": "01:00:00",
          "Meeting": {"Name": "British Grand Prix", "Location": "Silverstone"}}
    si.update(extra)
    return si


EXPECTED_START = datetime(2026, 7, 18, 13, 0, tzinfo=timezone.utc)


class _FakeDB:
    def __init__(self, path):
        self._db_path = path / "session.db"

    def open(self):
        pass

    def get_meta(self, key):
        return None


async def _noop(*_a, **_kw):
    return None


def _start_engine(sess: Path, **engine_kwargs):
    engine = SessionEngine(sess, "wq8ttgby", **engine_kwargs)
    captured = {}

    def fake_pre(path, session_type, **kw):
        captured["session_type"] = session_type
        captured["scheduled_start_utc"] = kw.get("scheduled_start_utc")
        return mock.MagicMock()

    with mock.patch.object(session_module, "SessionDatabase", side_effect=lambda p: _FakeDB(p)), \
            mock.patch.object(session_module.live_capture, "is_capturing_path", return_value=False), \
            mock.patch.object(session_module, "SessionPreProcessor", side_effect=fake_pre), \
            mock.patch.object(SessionEngine, "_run_preprocess", _noop), \
            mock.patch.object(SessionEngine, "_track_duration", _noop):
        asyncio.run(engine.start())
    return engine, captured


def _session(root: Path, rows, name="11330_Session") -> Path:
    sess = root / "2026" / "1290_Test" / name
    sess.mkdir(parents=True)
    if rows is not None:
        (sess / "live.jsonl").write_text("\n".join(rows) + ("\n" if rows else ""))
    return sess


class EngineDerivesSessionInfoFromLiveJsonlOnly(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())

    def test_ac1_scheduled_start_and_type_come_from_live_jsonl_without_subscribe_json(self):
        sess = _session(self.root, [_env("Heartbeat", {}), _env("SessionInfo", _si("Qualifying"))])
        self.assertFalse((sess / "subscribe.json").exists())
        engine, captured = _start_engine(sess)
        self.assertEqual(captured["scheduled_start_utc"], EXPECTED_START)
        self.assertEqual(engine._session_type, "qualifying")
        self.assertEqual(captured["session_type"], "qualifying")

    def test_ac1_race_type_is_derived_from_live_jsonl(self):
        sess = _session(self.root, [_env("SessionInfo", _si("Race"))])
        engine, _captured = _start_engine(sess)
        self.assertEqual(engine._session_type, "race")

    def test_ac1_sprint_shootout_is_qualifying_and_sprint_is_race(self):
        s1 = _session(self.root, [_env("SessionInfo", _si("Qualifying", "Sprint Shootout"))], "a")
        s2 = _session(self.root, [_env("SessionInfo", _si("Race", "Sprint"))], "b")
        self.assertEqual(_start_engine(s1)[0]._session_type, "qualifying")
        self.assertEqual(_start_engine(s2)[0]._session_type, "race")

    def test_ac1_caller_supplied_session_type_is_kept(self):
        sess = _session(self.root, [_env("SessionInfo", _si("Race"))])
        engine, captured = _start_engine(sess, session_type="qualifying")
        self.assertEqual(engine._session_type, "qualifying")
        self.assertEqual(captured["scheduled_start_utc"], EXPECTED_START)

    def test_ac2_stale_subscribe_json_with_different_type_and_start_is_ignored(self):
        sess = _session(self.root, [_env("SessionInfo", _si("Qualifying"))])
        stale = _si("Race", StartDate="2026-01-01T09:00:00", GmtOffset="05:00:00")
        (sess / "subscribe.json").write_text(json.dumps({"SessionInfo": stale}))
        engine, captured = _start_engine(sess)
        self.assertEqual(engine._session_type, "qualifying")
        self.assertEqual(captured["scheduled_start_utc"], EXPECTED_START)

    def test_ac2_subscribe_json_alone_gives_no_session_info(self):
        sess = _session(self.root, None)
        (sess / "subscribe.json").write_text(json.dumps({"SessionInfo": _si("Qualifying")}))
        engine, captured = _start_engine(sess)
        self.assertEqual(engine._session_type, "practice")
        self.assertIsNone(captured["scheduled_start_utc"])

    def test_ac2_engine_never_creates_or_deletes_subscribe_json(self):
        sess = _session(self.root, [_env("SessionInfo", _si("Race"))])
        (sess / "subscribe.json").write_text("LEGACY-BYTES")
        _start_engine(sess)
        self.assertEqual((sess / "subscribe.json").read_text(), "LEGACY-BYTES")

    def test_ac3_absent_live_jsonl_gives_practice_and_no_gate(self):
        sess = _session(self.root, None)
        engine, captured = _start_engine(sess)
        self.assertEqual(engine._session_type, "practice")
        self.assertIsNone(captured["scheduled_start_utc"])

    def test_ac3_empty_live_jsonl_gives_practice_and_no_gate(self):
        sess = _session(self.root, [])
        engine, captured = _start_engine(sess)
        self.assertEqual(engine._session_type, "practice")
        self.assertIsNone(captured["scheduled_start_utc"])

    def test_ac3_live_jsonl_without_session_info_gives_practice_and_no_gate(self):
        sess = _session(self.root, [_env("Heartbeat", {}), _env("TrackStatus", {"Status": "1"})])
        engine, captured = _start_engine(sess)
        self.assertEqual(engine._session_type, "practice")
        self.assertIsNone(captured["scheduled_start_utc"])

    def test_ac3_junk_lines_in_live_jsonl_do_not_raise(self):
        sess = _session(self.root, ["123", "[]", "{not json", _env("SessionInfo", _si("Race"))])
        engine, captured = _start_engine(sess)
        self.assertEqual(engine._session_type, "race")
        self.assertEqual(captured["scheduled_start_utc"], EXPECTED_START)

    def test_ac3_session_info_without_start_fields_gives_no_gate_but_keeps_type(self):
        si = _si("Qualifying")
        del si["StartDate"], si["GmtOffset"]
        sess = _session(self.root, [_env("SessionInfo", si)])
        engine, captured = _start_engine(sess)
        self.assertEqual(engine._session_type, "qualifying")
        self.assertIsNone(captured["scheduled_start_utc"])


class Ac7DerivationOnRepresentativeSessionShapes(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())

    def test_cdn_style_session_info_plus_extrapolated_clock_only(self):
        rows = [
            _env("SessionInfo", _si("Race", SessionStatus="Finalised", ArchiveStatus={"Status": "Complete"})),
            _env("ExtrapolatedClock", {"Utc": "2026-07-19T14:00:00Z", "Remaining": "01:30:00", "Extrapolating": False}),
            _env("Heartbeat", {"Utc": "2026-07-19T14:00:01Z"}),
        ]
        engine, captured = _start_engine(_session(self.root, rows))
        self.assertEqual(engine._session_type, "race")
        self.assertEqual(captured["scheduled_start_utc"], EXPECTED_START)

    def test_signalr_style_snapshot_with_many_keys_before_session_info(self):
        rows = [_env(f"Topic{i}", {"i": i}) for i in range(24)]
        rows.insert(7, _env("SessionInfo", _si("Qualifying")))
        engine, captured = _start_engine(_session(self.root, rows))
        self.assertEqual(engine._session_type, "qualifying")
        self.assertEqual(captured["scheduled_start_utc"], EXPECTED_START)

    def test_mid_session_resubscribe_capture_uses_the_first_session_info_envelope(self):
        initial = _si("Qualifying")
        resub = _si("Race", StartDate="2026-07-19T15:00:00", GmtOffset="02:00:00")
        rows = [
            _env("SessionInfo", initial, "2026-07-18T13:00:00.000Z"),
            _env("TimingData", {"x": 1}, "2026-07-18T13:00:01.000Z"),
            _env("SessionInfo", resub, "2026-07-18T13:30:00.000Z"),
        ]
        engine, captured = _start_engine(_session(self.root, rows))
        self.assertEqual(engine._session_type, "qualifying")
        self.assertEqual(captured["scheduled_start_utc"], EXPECTED_START)

    def test_negative_gmt_offset_is_applied(self):
        si = _si("Race", StartDate="2026-07-18T14:00:00", GmtOffset="-05:00:00")
        _engine, captured = _start_engine(_session(self.root, [_env("SessionInfo", si)]))
        self.assertEqual(captured["scheduled_start_utc"], datetime(2026, 7, 18, 19, 0, tzinfo=timezone.utc))


class PreprocessorDerivesTypeFromLiveJsonlOnly(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())

    async def _run(self, sess: Path, session_type: str = "") -> SessionPreProcessor:
        with mock.patch("app.processing.database.transient_db_path",
                        return_value=self.root / "session.db"):
            p = SessionPreProcessor(sess, session_type)
        self.addCleanup(p._db.close)
        await p.run()
        return p

    async def test_ac1_qualifying_detected_from_live_jsonl_without_subscribe_json(self):
        sess = _session(self.root, [_env("SessionInfo", _si("Qualifying")), _env("Heartbeat", {})])
        p = await self._run(sess)
        self.assertFalse(p.failed)
        self.assertEqual(p._session_type, "qualifying")

    async def test_ac1_race_detected_from_live_jsonl_without_subscribe_json(self):
        sess = _session(self.root, [_env("SessionInfo", _si("Race")), _env("Heartbeat", {})])
        self.assertEqual((await self._run(sess))._session_type, "race")

    async def test_ac1_shootout_type_is_qualifying(self):
        si = _si("Sprint Shootout", "Sprint Shootout")
        sess = _session(self.root, [_env("SessionInfo", si)])
        self.assertEqual((await self._run(sess))._session_type, "qualifying")

    async def test_ac1_practice_type_is_practice(self):
        sess = _session(self.root, [_env("SessionInfo", _si("Practice"))])
        self.assertEqual((await self._run(sess))._session_type, "practice")

    async def test_ac2_stale_subscribe_json_does_not_override_live_jsonl(self):
        sess = _session(self.root, [_env("SessionInfo", _si("Qualifying")), _env("Heartbeat", {})])
        (sess / "subscribe.json").write_text(json.dumps({"SessionInfo": _si("Race")}))
        p = await self._run(sess)
        self.assertEqual(p._session_type, "qualifying")

    async def test_ac2_subscribe_json_alone_does_not_supply_type(self):
        sess = _session(self.root, [_env("Heartbeat", {})])
        (sess / "subscribe.json").write_text(json.dumps({"SessionInfo": _si("Race")}))
        p = await self._run(sess)
        self.assertEqual(p._session_type, "practice")

    async def test_ac2_malformed_subscribe_json_has_no_effect(self):
        sess = _session(self.root, [_env("SessionInfo", _si("Race")), _env("Heartbeat", {})])
        (sess / "subscribe.json").write_text('{"SessionInfo": {"Type": "Qual')
        self.assertEqual((await self._run(sess))._session_type, "race")

    async def test_ac3_no_session_info_in_live_jsonl_gives_practice(self):
        sess = _session(self.root, [_env("Heartbeat", {})])
        p = await self._run(sess)
        self.assertFalse(p.failed)
        self.assertEqual(p._session_type, "practice")

    async def test_ac3_malformed_and_blank_lines_before_session_info_do_not_fail_the_run(self):
        sess = _session(self.root, ["{not json", "", _env("SessionInfo", _si("Race")), _env("Heartbeat", {})])
        p = await self._run(sess)
        self.assertFalse(p.failed)
        self.assertEqual(p._session_type, "race")

    async def test_supplied_session_type_does_not_scan_live_jsonl_for_session_info(self):
        sess = _session(self.root, [_env("SessionInfo", _si("Race")), _env("Heartbeat", {})])
        with mock.patch.object(preprocessor_module, "load_session_info_from_live_jsonl") as helper:
            p = await self._run(sess, "Qualifying")
        helper.assert_not_called()
        self.assertEqual(p._session_type, "Qualifying")

    async def test_empty_session_type_scans_live_jsonl_exactly_once(self):
        sess = _session(self.root, [_env("SessionInfo", _si("Race")), _env("Heartbeat", {})])
        with mock.patch.object(preprocessor_module, "load_session_info_from_live_jsonl",
                               return_value=_si("Race")) as helper:
            p = await self._run(sess)
        self.assertEqual(helper.call_count, 1)
        self.assertEqual(p._session_type, "race")


if __name__ == "__main__":
    unittest.main()
