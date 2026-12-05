import asyncio
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from app.processing.preprocessor import SessionPreProcessor
from tests.unit.live_processors_support import (
    POSITION_KEYS, TELEMETRY_KEYS, run_preprocessor, session_messages)

NEW_TOPICS = ("livePosition:", "liveTelemetry:", "positionStatus:")
APP = Path(__file__).resolve().parents[2] / "app"


def family(rows, prefix):
    return [(o, t, d) for o, t, d in rows if t.startswith(prefix)]


def new_rows(rows):
    return [(o, t, d) for o, t, d in rows if t.startswith(NEW_TOPICS)]


def processor_list(session_type, **kw):
    root = Path(tempfile.mkdtemp(prefix="wiring-1065-"))
    sess = root / "2026" / "1290_Test" / "11330_Practice"
    sess.mkdir(parents=True)
    (sess / "live.jsonl").write_text("")
    with mock.patch("app.processing.database.transient_db_path", return_value=root / "session.db"):
        p = SessionPreProcessor(sess, session_type, **kw)
    try:
        p._init_processors()
        return p, list(p._processors), sess
    except Exception:
        p.close()
        raise


class Wiring(unittest.TestCase):
    def kinds(self, procs):
        return [type(x).__name__ for x in procs]

    def test_both_new_processors_are_registered_for_every_session_type(self):
        for session_type in ("Practice", "Qualifying", "Race", "Sprint", ""):
            with self.subTest(session_type):
                p, procs, _s = processor_list(session_type)
                self.addCleanup(p.close)
                kinds = self.kinds(procs)
                self.assertEqual(kinds.count("LivePositionProcessor"), 1)
                self.assertEqual(kinds.count("LiveTelemetryProcessor"), 1)

    def test_replay_style_and_live_style_construction_give_the_same_processor_list(self):
        start = datetime(2026, 10, 28, 10, 0, 0, tzinfo=timezone.utc)
        for session_type in ("Practice", "Race", ""):
            with self.subTest(session_type):
                a, procs_a, _s = processor_list(session_type)
                b, procs_b, _s = processor_list(session_type, scheduled_start_utc=start)
                self.addCleanup(a.close)
                self.addCleanup(b.close)
                self.assertEqual(self.kinds(procs_a), self.kinds(procs_b))
                for x, y in zip(procs_a, procs_b):
                    self.assertEqual(x._session_type, y._session_type)

    def test_new_processors_are_registered_with_the_other_live_processors(self):
        p, procs, _s = processor_list("Practice")
        self.addCleanup(p.close)
        kinds = self.kinds(procs)
        self.assertEqual(kinds.count("UnifiedTelemetryProcessor"), 0)
        self.assertEqual(kinds.count("LivePositionProcessor"), 1)
        self.assertEqual(kinds.count("LiveTelemetryProcessor"), 1)

    def test_the_processor_list_is_built_in_one_place_only(self):
        offenders = []
        for path in APP.rglob("*.py"):
            if path.name in ("preprocessor.py", "live_position_processor.py", "live_telemetry_processor.py"):
                continue
            text = path.read_text()
            if "LivePositionProcessor" in text or "LiveTelemetryProcessor" in text:
                offenders.append(str(path))
        self.assertEqual(offenders, [])

    def test_processor_modules_are_picked_up_by_the_glob_the_code_version_uses(self):
        names = {p.name for p in (APP / "processing" / "processors").glob("*.py")}
        self.assertIn("live_position_processor.py", names)
        self.assertIn("live_telemetry_processor.py", names)


class RealPreprocessor(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows, cls.recorded = asyncio.run(run_preprocessor(
            session_messages(), record_topics=("~liveTelemetry:", "livePosition:", "liveTelemetry:",
                                               "positionStatus:")))

    def test_new_topics_are_persisted_for_both_cars(self):
        for topic in ("livePosition:1", "livePosition:2", "liveTelemetry:1", "liveTelemetry:2"):
            self.assertTrue([r for r in self.rows if r[1] == topic], topic)

    def test_stored_offset_equals_the_payload_offset_for_every_new_row(self):
        checked = 0
        for offset, topic, data in new_rows(self.rows):
            self.assertEqual(data["offsetMs"], offset, topic)
            checked += 1
        self.assertGreater(checked, 500)

    def test_position_and_telemetry_payload_keys_are_the_specified_sets(self):
        for _o, _t, d in family(self.rows, "livePosition:"):
            self.assertEqual(set(d), POSITION_KEYS)
        for _o, _t, d in family(self.rows, "liveTelemetry:"):
            self.assertEqual(set(d), TELEMETRY_KEYS)

    def test_one_stored_row_per_input_entry_for_each_car(self):
        msgs = session_messages()
        pos_in = {"1": 0, "2": 0}
        car_in = {"1": 0, "2": 0}
        for m in msgs:
            if m.topic == "Position.z":
                for num in m.data["Position"][0]["Entries"]:
                    pos_in[num] += 1
            elif m.topic == "CarData.z":
                for num in m.data["Entries"][0]["Cars"]:
                    car_in[num] += 1
        for num in ("1", "2"):
            self.assertEqual(len([r for r in self.rows if r[1] == f"liveTelemetry:{num}"]), car_in[num])
            self.assertEqual(len([r for r in self.rows if r[1] == f"livePosition:{num}"]), pos_in[num])

    def test_invalid_inputs_are_stored_as_null_rows(self):
        pos = {d["offsetMs"]: d for _o, t, d in self.rows if t == "livePosition:1"}
        self.assertFalse(pos[6000]["valid"])
        self.assertIsNone(pos[6000]["dp"])
        bad = [d for _o, t, d in self.rows if t == "liveTelemetry:1" and 8000 <= d["offsetMs"] <= 8600]
        self.assertGreaterEqual(len(bad), 2)
        for d in bad:
            self.assertFalse(d["valid"])
            self.assertIsNone(d["speed"])
            self.assertIsNone(d["throttle"])

    def test_outage_and_resumption_are_stored_once_each_for_the_gap(self):
        states = [d for _o, t, d in self.rows if t == "positionStatus:1"]
        self.assertEqual([s["state"] for s in states], ["OUTAGE", "RESUMED"])
        self.assertEqual(states[0]["lastGoodMs"], 14750)
        self.assertEqual(states[1]["outageMs"], 22500 - 14750)
        self.assertEqual([t for _o, t, _d in self.rows if t == "positionStatus:2"], [])

    def test_the_retired_internal_topic_is_neither_on_the_bus_nor_stored(self):
        internal = [t for t, _d, _c in self.recorded if t.startswith("~liveTelemetry:")]
        self.assertEqual(internal, [])
        self.assertEqual([r for r in self.rows if r[1].startswith("~")], [])

    def test_stored_live_telemetry_rows_carry_no_position_fields(self):
        for _o, _t, d in family(self.rows, "liveTelemetry:"):
            for banned in ("x", "y", "dp", "lap", "lapElapsedMs"):
                self.assertNotIn(banned, d)


class ReplayAndLiveIdentity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.replay, _ = asyncio.run(run_preprocessor(
            session_messages(), session_type="Practice",
            scheduled_start=datetime(2026, 10, 28, 10, 0, 0, tzinfo=timezone.utc)))
        cls.live, _ = asyncio.run(run_preprocessor(session_messages(), session_type=""))
        cls.late, _ = asyncio.run(run_preprocessor(session_messages(delay_car_ms=1000)))

    def test_same_messages_in_same_order_give_identical_new_topic_output(self):
        a = json.dumps(new_rows(self.replay), sort_keys=True)
        b = json.dumps(new_rows(self.live), sort_keys=True)
        self.assertEqual(a, b)
        self.assertGreater(len(new_rows(self.replay)), 500)

    def test_late_car_data_changes_only_dp_of_position_rows(self):
        ref = {(t, d["offsetMs"]): d for _o, t, d in family(self.replay, "livePosition:")}
        got = {(t, d["offsetMs"]): d for _o, t, d in family(self.late, "livePosition:")}
        self.assertEqual(set(ref), set(got))
        for key, row in ref.items():
            other = got[key]
            for field in ("x", "y", "valid", "lastGoodMs", "freshnessMs"):
                self.assertEqual(row[field], other[field], (key, field))

    def test_late_car_data_changes_nothing_in_telemetry_rows(self):
        ref = sorted(json.dumps([t, d], sort_keys=True) for _o, t, d in family(self.replay, "liveTelemetry:"))
        got = sorted(json.dumps([t, d], sort_keys=True) for _o, t, d in family(self.late, "liveTelemetry:"))
        self.assertEqual(ref, got)

    def test_late_car_data_keeps_the_outage_signals(self):
        def signals(rows):
            out = []
            for _o, t, d in family(rows, "positionStatus:"):
                out.append((t, d["state"], d.get("lastGoodMs"), d.get("outageMs")))
            return out
        self.assertEqual(signals(self.replay), signals(self.late))
        self.assertEqual(len(signals(self.replay)), 2)


if __name__ == "__main__":
    unittest.main()
