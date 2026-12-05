from datetime import datetime, timezone
from unittest import mock

from app.routers import races
from app.services import event_key_service as eks
from app.services.livetiming_fetcher import LiveTimingFetcher, Meeting, Session
from tests.unit.test_816_event_resolver import YEAR, ResolverBase

LOCATION = "Port Nowhere"
NAME = "Nowhere Grand Prix"
LOGGER = "app.services.event_key_service"


class FallbackCacheKey(ResolverBase):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(eks, "_default_cache_root", return_value=self.root)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _live(self):
        return eks.ensure_live_event_folder(
            YEAR, LOCATION, NAME, now=datetime(2026, 11, 27, 13, 30, tzinfo=timezone.utc),
            cache_root=self.root)["cache_key"]

    def _download(self):
        fp1 = Session(key=1, name="Practice 1", type="Practice",
                      start_date=datetime(2026, 11, 27, 13, 30), end_date=None,
                      gmt_offset="00:00:00", path="")
        race = Session(key=2, name="Race", type="Race",
                       start_date=datetime(2026, 11, 29, 13, 0), end_date=None,
                       gmt_offset="00:00:00", path="")
        meeting = Meeting(key=1, name=NAME, official_name="", location=LOCATION,
                          country="", circuit="", sessions=[fp1, race])
        fetcher = LiveTimingFetcher.__new__(LiveTimingFetcher)
        fetcher.cache_dir = self.root
        return fetcher._get_session_cache_dir(YEAR, meeting, fp1, ensure=True).parent.name

    def _schedule(self):
        with mock.patch.object(races, "datetime") as clock:
            clock.now.return_value = datetime(YEAR, 11, 28, 9, 0, tzinfo=timezone.utc)
            return races._event_key_for_location(LOCATION)

    def test_live_first_gives_one_folder(self):
        first = self._live()
        self.assertEqual([self._download(), self._schedule()], [first, first])

    def test_download_first_gives_one_folder(self):
        first = self._download()
        self.assertEqual([self._live(), self._schedule()], [first, first])

    def test_computing_a_fallback_key_warns(self):
        with self.assertLogs(LOGGER, level="WARNING") as logs:
            key = self._live()
        self.assertIn(LOCATION, logs.output[0])
        self.assertIn(key, logs.output[0])

    def test_reusing_a_fallback_folder_warns(self):
        key = self._live()
        with self.assertLogs(LOGGER, level="WARNING") as logs:
            self._download()
        self.assertIn(key, logs.output[0])

    def test_calendar_match_does_not_warn(self):
        with self.assertNoLogs(LOGGER, level="WARNING"):
            eks.ensure_live_event_folder(
                YEAR, "Zandvoort", "Dutch Grand Prix",
                now=datetime(2026, 8, 21, 10, 30, tzinfo=timezone.utc), cache_root=self.root)
