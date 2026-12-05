import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

from signalrcore.messages.completion_message import CompletionMessage

from app import settings as settings_store
from app.services import livetiming_fetcher as lf
from app.services.livetiming_fetcher import LiveTimingFetcher, Meeting, Session
from app.services.signalr_client import F1SignalRClient

SI = {"Key": 11330, "Type": "Race", "Name": "Race",
      "StartDate": "2026-07-19T14:00:00", "GmtOffset": "01:00:00",
      "Meeting": {"Name": "British Grand Prix", "Location": "Silverstone"}}


def _snapshot() -> dict:
    result = {"SessionInfo": SI, "SessionStatus": {"Status": "Inactive"}}
    for i in range(12):
        result[f"Topic{i}"] = {"i": i}
    return result


def _client(cache: Path) -> F1SignalRClient:
    client = F1SignalRClient(cache_path=cache)
    client._is_running = True
    client._output_file = (cache / "live.jsonl").open("a", encoding="utf-8")
    return client


def _completion(result: dict) -> CompletionMessage:
    return CompletionMessage(invocation_id=None, result=result, error=None)


def _envelopes(cache: Path) -> list[dict]:
    return [json.loads(x) for x in (cache / "live.jsonl").read_text().splitlines() if x]


class SignalRClientWritesNoSubscribeFile(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cache = Path(self.tmp.name)
        self.client = _client(self.cache)
        self.addCleanup(lambda: self.client._output_file and self.client._output_file.close())

    def _names(self):
        return sorted(p.name for p in self.cache.iterdir())

    def test_ac4_first_completion_message_creates_no_subscribe_file_or_tmp(self):
        self.client._on_message(_completion(_snapshot()))
        self.assertNotIn("subscribe.json", self._names())
        self.assertNotIn("subscribe.json.tmp", self._names())

    def test_ac4_every_result_key_is_still_written_to_live_jsonl_as_an_envelope(self):
        snap = _snapshot()
        self.client._on_message(_completion(snap))
        rows = _envelopes(self.cache)
        self.assertEqual([r["Type"] for r in rows], list(snap))
        for row in rows:
            self.assertEqual(set(row), {"Type", "Json", "DateTime"})
            self.assertEqual(row["Json"], snap[row["Type"]])

    def test_ac4_second_completion_message_after_reconnect_is_also_written(self):
        self.client._on_message(_completion(_snapshot()))
        second = {"SessionInfo": dict(SI, Type="Qualifying"), "Heartbeat": {"Utc": "x"}}
        self.client._on_message(_completion(second))
        rows = _envelopes(self.cache)
        self.assertEqual(len(rows), len(_snapshot()) + 2)
        self.assertEqual([r["Type"] for r in rows[-2:]], ["SessionInfo", "Heartbeat"])
        self.assertNotIn("subscribe.json", self._names())

    def test_ac4_finalize_capture_creates_no_subscribe_file(self):
        self.client._on_message(_completion(_snapshot()))
        self.client._finalize_capture()
        self.assertNotIn("subscribe.json", self._names())
        self.assertNotIn("subscribe.json.tmp", self._names())
        self.assertEqual(_envelopes(self.cache)[-1]["Type"], "_SessionEnd")

    def test_ac4_finalize_without_any_completion_message_creates_no_subscribe_file(self):
        self.client._finalize_capture()
        self.assertEqual(self._names(), ["live.jsonl"])

    def test_ac4_empty_result_completion_message_writes_nothing_and_does_not_raise(self):
        self.client._on_message(_completion({}))
        self.assertEqual(_envelopes(self.cache), [])
        self.assertEqual(self._names(), ["live.jsonl"])

    def test_q7_a_pre_existing_subscribe_json_is_neither_rewritten_nor_deleted(self):
        legacy = self.cache / "subscribe.json"
        legacy.write_text("LEGACY-BYTES")
        self.client._on_message(_completion(_snapshot()))
        self.client._finalize_capture()
        self.assertEqual(legacy.read_text(), "LEGACY-BYTES")
        self.assertFalse((self.cache / "subscribe.json.tmp").exists())

    def test_list_messages_still_flow_to_live_jsonl(self):
        self.client._on_message(["TrackStatus", {"Status": "1"}])
        rows = _envelopes(self.cache)
        self.assertEqual([(r["Type"], r["Json"]) for r in rows], [("TrackStatus", {"Status": "1"})])


class CdnFetchWritesNoSubscribeFile(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        settings_store._cache = None
        self.addCleanup(lambda: setattr(settings_store, "_cache", None))
        self.tmp = Path(tempfile.mkdtemp())
        self.fetcher = LiveTimingFetcher()
        self.fetcher.cache_dir = self.tmp

    async def _fetch(self):
        meeting = Meeting(key=1, name="British Grand Prix", official_name="BGP", location="Silverstone",
                          country="GB", circuit="Silverstone", number=10)
        session = Session(key=11330, name="Race", type="Race", path="2026/2026-05-02_Bgp/race/",
                          start_date=None, end_date=None, gmt_offset=None)
        base = datetime(2026, 7, 19, 13, 0, tzinfo=timezone.utc).replace(tzinfo=None)

        async def fake_json(prefix, name):
            if name == "SessionInfo":
                return SI
            if name == "Index":
                return {"Feeds": {"SessionInfo": {}, "ExtrapolatedClock": {}, "Heartbeat": {}}}
            return {}

        async def fake_topic(prefix, topic, session_start=None):
            if topic == "ExtrapolatedClock":
                return [{"topic": topic, "timestamp": base, "offset": timedelta(0),
                         "data": {"Utc": "2026-07-19T13:00:00Z"}}]
            if topic == "SessionInfo":
                return [{"topic": topic, "timestamp": base, "offset": timedelta(0), "data": SI}]
            if topic == "Heartbeat":
                return [{"topic": topic, "timestamp": base + timedelta(seconds=1),
                         "offset": timedelta(seconds=1), "data": {"Utc": "x"}}]
            return []

        with patch.object(lf.LiveTimingFetcher, "_fetch_json_file", new=AsyncMock(side_effect=fake_json)), \
                patch.object(lf.LiveTimingFetcher, "_fetch_topic_data", new=AsyncMock(side_effect=fake_topic)), \
                patch.object(lf, "SessionPreProcessor", autospec=True) as pre_cls:
            pre_cls.return_value.failed = False
            cache_dir = await self.fetcher.fetch_session(2026, meeting, session, force=True)
        return cache_dir, pre_cls

    async def test_ac5_fetch_writes_live_jsonl_and_no_subscribe_json(self):
        cache_dir, _pre = await self._fetch()
        self.assertTrue((cache_dir / "live.jsonl").exists())
        self.assertFalse((cache_dir / "subscribe.json").exists())
        types = [json.loads(x)["Type"] for x in (cache_dir / "live.jsonl").read_text().splitlines()]
        self.assertIn("SessionInfo", types)

    async def test_ac5_preprocessor_still_receives_scheduled_start_from_in_memory_session_info(self):
        _cache_dir, pre_cls = await self._fetch()
        _args, kwargs = pre_cls.call_args
        self.assertEqual(kwargs["scheduled_start_utc"], datetime(2026, 7, 19, 13, 0, tzinfo=timezone.utc))

    async def test_ac5_fetch_leaves_a_pre_existing_subscribe_json_alone(self):
        cache_dir = self.fetcher._get_session_cache_dir(
            2026,
            Meeting(key=1, name="British Grand Prix", official_name="BGP", location="Silverstone",
                    country="GB", circuit="Silverstone", number=10),
            Session(key=11330, name="Race", type="Race", path="2026/2026-05-02_Bgp/race/",
                    start_date=None, end_date=None, gmt_offset=None))
        cache_dir.mkdir(parents=True)
        (cache_dir / "subscribe.json").write_text("LEGACY-BYTES")
        await self._fetch()
        self.assertEqual((cache_dir / "subscribe.json").read_text(), "LEGACY-BYTES")


if __name__ == "__main__":
    unittest.main()
