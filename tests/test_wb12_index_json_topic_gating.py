import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from app import settings as settings_store
from app.services import livetiming_fetcher as lf
from app.services.livetiming_fetcher import (
    LiveTimingFetcher,
    Meeting,
    Session,
    get_common_topics,
    get_race_only_topics,
    get_topics_for_session,
)


def _reset_settings_cache():
    settings_store._cache = None


def _make_meeting_and_session(session_type="Practice"):
    meeting = Meeting(
        key=1, name="Test GP", official_name="Test GP", location="Testville",
        country="Testland", circuit="Test Circuit", number=1,
    )
    session = Session(
        key=11, name=f"Test {session_type}", type=session_type,
        path="2026/2026-03-14_Test/", start_date=None, end_date=None, gmt_offset=None,
    )
    return meeting, session


class FetchSessionBase(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        _reset_settings_cache()
        self.addCleanup(_reset_settings_cache)
        self.tmp = Path(tempfile.mkdtemp())
        self.fetcher = LiveTimingFetcher()
        self.fetcher.cache_dir = self.tmp

    async def _run_fetch(self, index_json, session_type="Practice", extra_patches=None):
        meeting, session = _make_meeting_and_session(session_type)
        requested_topics = []

        async def fake_fetch_json_file(url_prefix, name):
            if name == "Index":
                return index_json
            return {}

        async def fake_fetch_topic_data(url_prefix, topic, session_start=None):
            requested_topics.append(topic)
            if topic == "ExtrapolatedClock":
                import datetime as _dt
                return [{
                    "topic": topic,
                    "timestamp": _dt.datetime(2026, 1, 1),
                    "offset": _dt.timedelta(0),
                    "data": {"Utc": "2026-01-01T00:00:00Z"},
                }]
            return []

        patches = [
            patch.object(lf.LiveTimingFetcher, "_fetch_json_file", new=AsyncMock(side_effect=fake_fetch_json_file)),
            patch.object(lf.LiveTimingFetcher, "_fetch_topic_data", new=AsyncMock(side_effect=fake_fetch_topic_data)),
            patch.object(lf, "SessionPreProcessor", autospec=True),
        ]
        for p in (extra_patches or []):
            patches.append(p)

        with patches[0], patches[1], patches[2] as pre_cls:
            pre_cls.return_value.failed = False
            for p in patches[3:]:
                p.start()
                self.addCleanup(p.stop)
            await self.fetcher.fetch_session(2026, meeting, session, force=True)

        requested_topics.remove("ExtrapolatedClock")
        return set(requested_topics)


class Card1GatingBySessionIndexJson(FetchSessionBase):
    async def test_index_json_present_subset_of_canonical_skips_missing_topics(self):
        index_json = {"Feeds": {"Heartbeat": {}, "TrackStatus": {}, "TimingData": {}}}
        requested = await self._run_fetch(index_json, session_type="Practice")
        self.assertEqual(requested, {"Heartbeat", "TrackStatus", "TimingData"})
        self.assertNotIn("WeatherData", requested)

    async def test_race_only_topics_not_in_index_json_are_skipped_for_non_race_session(self):
        common = get_common_topics()
        index_json = {"Feeds": {t: {} for t in common}}
        requested = await self._run_fetch(index_json, session_type="Practice")
        self.assertEqual(requested, set(common))
        for t in get_race_only_topics():
            self.assertNotIn(t, requested)

    async def test_index_json_superset_of_canonical_still_only_requests_canonical_plus_new(self):
        common = get_common_topics()
        index_json = {"Feeds": {t: {} for t in common} | {"BrandNewFeed": {}}}
        requested = await self._run_fetch(index_json, session_type="Practice")
        self.assertEqual(requested, set(common) | {"BrandNewFeed"})

    async def test_index_json_absent_falls_back_to_full_canonical_list_ungated(self):
        requested = await self._run_fetch(index_json=None, session_type="Practice")
        self.assertEqual(requested, set(get_common_topics()))

    async def test_index_json_present_but_missing_feeds_key_falls_back_to_full_canonical_list(self):
        requested = await self._run_fetch(index_json={"SomeOtherKey": True}, session_type="Practice")
        self.assertEqual(requested, set(get_common_topics()))

    async def test_race_session_with_index_json_present_gates_to_full_33(self):
        all_topics = get_topics_for_session(is_race=True)
        index_json = {"Feeds": {t: {} for t in all_topics}}
        requested = await self._run_fetch(index_json, session_type="Race")
        self.assertEqual(requested, set(all_topics))


class Card2NewTopicDiscovery(FetchSessionBase):
    async def test_new_feed_is_logged_at_warning(self):
        common = get_common_topics()
        index_json = {"Feeds": {t: {} for t in common} | {"SomeGenuinelyNewFeed": {}}}
        with patch.object(lf, "send_notification") as mock_notify, \
             self.assertLogs(lf.logger, level="WARNING") as cm:
            requested = await self._run_fetch(index_json, session_type="Practice")
        self.assertIn("SomeGenuinelyNewFeed", requested)
        self.assertTrue(any("SomeGenuinelyNewFeed" in msg for msg in cm.output))
        mock_notify.assert_called_once()

    async def test_new_feed_notification_respects_ntfy_setting_disabled(self):
        with patch.object(settings_store, "_cache", {"ntfy": {"newTopicDetected": False}}):
            common = get_common_topics()
            index_json = {"Feeds": {t: {} for t in common} | {"AnotherNewFeed": {}}}
            with patch.object(lf, "send_notification") as mock_notify:
                await self._run_fetch(index_json, session_type="Practice")
            mock_notify.assert_not_called()

    async def test_no_new_feeds_does_not_notify(self):
        common = get_common_topics()
        index_json = {"Feeds": {t: {} for t in common}}
        with patch.object(lf, "send_notification") as mock_notify:
            await self._run_fetch(index_json, session_type="Practice")
        mock_notify.assert_not_called()

    async def test_notification_failure_does_not_abort_the_download(self):
        common = get_common_topics()
        index_json = {"Feeds": {t: {} for t in common} | {"FlakyWebhookFeed": {}}}
        with patch.object(lf, "send_notification", side_effect=RuntimeError("webhook down")):
            requested = await self._run_fetch(index_json, session_type="Practice")
        self.assertIn("FlakyWebhookFeed", requested)

    async def test_new_feed_is_still_fetched_not_just_logged(self):
        common = get_common_topics()
        index_json = {"Feeds": {t: {} for t in common} | {"YetAnotherNewFeed": {}}}
        with patch.object(lf, "send_notification"):
            requested = await self._run_fetch(index_json, session_type="Practice")
        self.assertIn("YetAnotherNewFeed", requested)


if __name__ == "__main__":
    unittest.main()
