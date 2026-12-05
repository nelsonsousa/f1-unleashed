"""1018 download topic failure."""
import datetime as _dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import aiohttp

from app import settings as settings_store
from app.services import livetiming_fetcher as lf
from app.services.livetiming_fetcher import (
    LiveTimingFetcher,
    Meeting,
    Session,
    is_jsonl_complete,
)

INDEX = {"Feeds": {"Heartbeat": {}, "TimingData": {}}}


def _http_error(status):
    return aiohttp.ClientResponseError(
        request_info=unittest.mock.Mock(), history=(), status=status)


def _entry(topic, data=None):
    return [{
        "topic": topic,
        "timestamp": _dt.datetime(2026, 1, 1),
        "offset": _dt.timedelta(0),
        "data": data if data is not None else {"Utc": "2026-01-01T00:00:00Z"},
    }]


class _Done:
    def __await__(self):
        return iter(())


class _Base(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        settings_store._cache = None
        self.addCleanup(setattr, settings_store, "_cache", None)
        self.tmp = Path(tempfile.mkdtemp())
        self.fetcher = LiveTimingFetcher()
        self.fetcher.cache_dir = self.tmp
        self.meeting = Meeting(
            key=1, name="Test GP", official_name="Test GP", location="Testville",
            country="Testland", circuit="Test Circuit", number=1)
        self.session = Session(
            key=11, name="Test Practice", type="Practice",
            path="2026/2026-03-14_Test/", start_date=None, end_date=None,
            gmt_offset=None)
        self.live_file = (
            self.fetcher._get_session_cache_dir(2026, self.meeting, self.session)
            / "live.jsonl")
        self.calls = {}
        self.progress = []

    def _topic_fn(self, timing_behaviour):
        """Topic fn."""
        async def fake(url_prefix, topic, session_start=None):
            self.calls[topic] = self.calls.get(topic, 0) + 1
            if topic == "TimingData":
                return timing_behaviour(self.calls[topic])
            if topic == "ExtrapolatedClock":
                return _entry(topic)
            return []
        return fake

    def _progress_cb(self, *a, **k):
        self.progress.append((a, k))
        return _Done()

    async def _download(self, timing_behaviour, force=True):
        self.sleep = AsyncMock()
        async def fake_json(url_prefix, name):
            return INDEX if name == "Index" else {}
        with patch.object(lf.LiveTimingFetcher, "_fetch_json_file",
                          new=AsyncMock(side_effect=fake_json)), \
             patch.object(lf.LiveTimingFetcher, "_fetch_topic_data",
                          new=AsyncMock(side_effect=self._topic_fn(timing_behaviour))), \
             patch("asyncio.sleep", new=self.sleep), \
             patch.object(lf, "SessionPreProcessor", autospec=True) as pre_cls:
            pre_cls.return_value.failed = False
            self.pre_cls = pre_cls
            try:
                await self.fetcher.fetch_session(
                    2026, self.meeting, self.session, force=force,
                    progress_callback=self._progress_cb)
            finally:
                self.pre_instance = pre_cls.return_value


class AC1RetryOnTransientErrors(_Base):
    async def _assert_recovers(self, exc):
        def behaviour(n):
            if n <= 2:
                raise exc
            return _entry("TimingData", {"Lines": {}})
        await self._download(behaviour)
        self.assertEqual(self.calls["TimingData"], 3)
        self.assertTrue(self.live_file.exists())
        self.assertIn('"TimingData"', self.live_file.read_text())
        self.pre_instance.run.assert_awaited_once()

    async def test_connection_error_is_retried_then_download_succeeds(self):
        await self._assert_recovers(aiohttp.ClientConnectionError("reset"))

    async def test_http_500_is_retried_then_download_succeeds(self):
        await self._assert_recovers(_http_error(500))

    async def test_http_429_is_retried_then_download_succeeds(self):
        await self._assert_recovers(_http_error(429))

    async def test_timeout_is_retried_then_download_succeeds(self):
        await self._assert_recovers(TimeoutError("slow"))

    async def test_retries_are_bounded_at_three_retries_four_attempts(self):
        def behaviour(n):
            raise aiohttp.ClientConnectionError("down")
        with self.assertRaises(Exception):
            await self._download(behaviour)
        self.assertEqual(self.calls["TimingData"], 4)

    async def test_backoff_doubles_from_one_second_between_attempts(self):
        def behaviour(n):
            raise aiohttp.ClientConnectionError("down")
        with self.assertRaises(Exception):
            await self._download(behaviour)
        delays = [c.args[0] for c in self.sleep.await_args_list]
        self.assertEqual(delays, [1, 2, 4])

    async def test_404_is_not_retried_and_means_topic_absent(self):
        def behaviour(n):
            raise _http_error(404)
        await self._download(behaviour)
        self.assertEqual(self.calls["TimingData"], 1)
        self.sleep.assert_not_awaited()

    async def test_empty_result_is_not_retried(self):
        await self._download(lambda n: [])
        self.assertEqual(self.calls["TimingData"], 1)
        self.sleep.assert_not_awaited()


class AC2FailedTopicAbortsDownload(_Base):
    @staticmethod
    def _always_fail(n):
        raise aiohttp.ClientConnectionError("cdn down")

    async def test_exhausted_topic_raises_out_of_the_download(self):
        with self.assertRaises(Exception):
            await self._download(self._always_fail)

    async def test_no_jsonl_written_when_a_topic_fails(self):
        with self.assertRaises(Exception):
            await self._download(self._always_fail)
        self.assertFalse(self.live_file.exists())

    async def test_no_db_build_when_a_topic_fails(self):
        with self.assertRaises(Exception):
            await self._download(self._always_fail)
        self.pre_instance.run.assert_not_awaited()

    async def test_failure_logged_at_error_with_topic_and_cause(self):
        with self.assertLogs(lf.logger, level="ERROR") as cm:
            with self.assertRaises(Exception):
                await self._download(self._always_fail)
        text = "\n".join(cm.output)
        self.assertIn("TimingData", text)
        self.assertIn("cdn down", text)

    async def test_progress_callback_receives_failed_for_the_topic(self):
        with self.assertRaises(Exception):
            await self._download(self._always_fail)
        flat = " ".join(repr(p) for p in self.progress)
        self.assertIn("failed", flat)
        self.assertIn("TimingData", flat)


class AC3PartialJsonlNotOverwritten(_Base):
    async def _failed_download_keeps_partial(self, force):
        self.live_file.parent.mkdir(parents=True, exist_ok=True)
        original = json.dumps({"Type": "Heartbeat", "Json": {}, "DateTime":
                               "2026-01-01T00:00:00+00:00"}) + "\n"
        self.live_file.write_text(original)

        def behaviour(n):
            raise aiohttp.ClientConnectionError("cdn down")
        with self.assertRaises(Exception):
            await self._download(behaviour, force=force)
        self.assertEqual(self.live_file.read_text(), original)

    async def test_failed_forced_download_keeps_existing_partial_jsonl(self):
        await self._failed_download_keeps_partial(force=True)

    async def test_failed_unforced_download_keeps_existing_partial_jsonl(self):
        await self._failed_download_keeps_partial(force=False)

    async def test_no_temp_file_left_behind_after_failed_download(self):
        def behaviour(n):
            raise aiohttp.ClientConnectionError("cdn down")
        with self.assertRaises(Exception):
            await self._download(behaviour)
        leftovers = [p for p in self.live_file.parent.glob("*")
                     if p.name != "live.jsonl"] if self.live_file.parent.exists() else []
        self.assertEqual([p.name for p in leftovers if p.suffix in (".tmp", ".part")], [])


def _line(type_, json_):
    return json.dumps({"Type": type_, "Json": json_,
                       "DateTime": "2026-01-01T00:00:00+00:00"}) + "\n"


class AC4IsJsonlCompleteRequiresTimingData(unittest.TestCase):
    def _file(self, *lines):
        p = Path(tempfile.mkdtemp()) / "live.jsonl"
        p.write_text("".join(lines))
        return p

    def test_ends_without_timingdata_is_not_complete(self):
        p = self._file(_line("Heartbeat", {}),
                       _line("SessionStatus", {"Status": "Ends"}))
        self.assertFalse(is_jsonl_complete(p))

    def test_timingdata_and_ends_is_complete(self):
        p = self._file(_line("TimingData", {"Lines": {}}),
                       _line("SessionStatus", {"Status": "Ends"}))
        self.assertTrue(is_jsonl_complete(p))

    def test_timingdata_without_ends_is_not_complete(self):
        p = self._file(_line("TimingData", {"Lines": {}}),
                       _line("Heartbeat", {}))
        self.assertFalse(is_jsonl_complete(p))

    def test_missing_file_is_not_complete(self):
        self.assertFalse(is_jsonl_complete(Path(tempfile.mkdtemp()) / "nope.jsonl"))

    def test_timingdata_far_from_the_tail_still_counts(self):
        filler = [_line("Heartbeat", {"pad": "x" * 200}) for _ in range(2000)]
        p = self._file(_line("TimingData", {"Lines": {}}), *filler,
                       _line("SessionStatus", {"Status": "Ends"}))
        self.assertTrue(is_jsonl_complete(p))


class AC5UnchangedBehaviour(_Base):
    async def test_only_topics_listed_in_index_json_are_fetched(self):
        await self._download(lambda n: _entry("TimingData", {"Lines": {}}))
        self.assertEqual(set(self.calls),
                         {"Heartbeat", "TimingData", "ExtrapolatedClock"})

    async def test_successful_download_writes_jsonl_and_builds_db_once(self):
        await self._download(lambda n: _entry("TimingData", {"Lines": {}}))
        self.assertEqual(self.calls["TimingData"], 1)
        self.assertTrue(self.live_file.exists())
        self.pre_instance.run.assert_awaited_once_with(force=True)


if __name__ == "__main__":
    unittest.main()
