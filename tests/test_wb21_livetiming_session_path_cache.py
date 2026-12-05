"""Wb21 livetiming session path cache."""
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.services import event_key_service
from app.services.livetiming_fetcher import LiveTimingFetcher, Meeting, Session


def _write_session(cache_dir: Path, year: str, event_dir: str, session_dir: str) -> Path:
    session_path = cache_dir / year / event_dir / session_dir
    session_path.mkdir(parents=True, exist_ok=True)
    (session_path / "live.jsonl").write_text(
        '{"C": "Heartbeat"}\n{"C": "SessionStatus", "Status": "Ends"}\n'
    )
    return session_path


class RepeatedLookupHitsMemoCache(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self._tmp, ignore_errors=True)
        self.fetcher = LiveTimingFetcher(cache_dir=self._tmp)
        self.session_path = _write_session(
            self.fetcher.cache_dir, "2026", "01_Melbourne", "Race"
        )
        self.cache_key = "2026_01_Melbourne_Race"

    def test_repeated_lookup_hits_cache_not_filesystem(self):
        original = LiveTimingFetcher.get_cached_sessions
        with mock.patch.object(
            LiveTimingFetcher, "get_cached_sessions", autospec=True, side_effect=original
        ) as spy:
            first = self.fetcher.find_cached_session_path(self.cache_key)
            second = self.fetcher.find_cached_session_path(self.cache_key)
            third = self.fetcher.find_cached_session_path(self.cache_key)

        self.assertEqual(first, self.session_path)
        self.assertEqual(second, self.session_path)
        self.assertEqual(third, self.session_path)
        self.assertEqual(
            spy.call_count, 1,
            "get_cached_sessions() (the full tree walk) should run once, on "
            "the first lookup, not once per call.",
        )

    def test_unresolved_key_is_not_cached(self):
        missing_key = "2026_02_DoesNotExist_Race"
        self.assertIsNone(self.fetcher.find_cached_session_path(missing_key))

        new_session = _write_session(
            self.fetcher.cache_dir, "2026", "02_DoesNotExist", "Race"
        )
        resolved = self.fetcher.find_cached_session_path(missing_key)
        self.assertEqual(resolved, new_session)


class StaleCachedPathFallsBack(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self._tmp, ignore_errors=True)
        self.fetcher = LiveTimingFetcher(cache_dir=self._tmp)
        self.session_path = _write_session(
            self.fetcher.cache_dir, "2026", "03_Silverstone", "Sprint"
        )
        self.cache_key = "2026_03_Silverstone_Sprint"

    def test_stale_cached_path_falls_back_to_fresh_resolution(self):
        first = self.fetcher.find_cached_session_path(self.cache_key)
        self.assertEqual(first, self.session_path)

        shutil.rmtree(self.session_path)

        original = LiveTimingFetcher.get_cached_sessions
        with mock.patch.object(
            LiveTimingFetcher, "get_cached_sessions", autospec=True, side_effect=original
        ) as spy:
            second = self.fetcher.find_cached_session_path(self.cache_key)

        self.assertIsNone(
            second,
            "a stale memoized Path must not be served once its target no "
            "longer exists on disk",
        )
        self.assertEqual(
            spy.call_count, 1,
            "the stale-path case must fall through to a fresh rescan, not "
            "silently return a dead Path",
        )

        new_session_path = _write_session(
            self.fetcher.cache_dir, "2026", "03_Silverstone", "Sprint"
        )
        third = self.fetcher.find_cached_session_path(self.cache_key)
        self.assertEqual(third, new_session_path)


class GetSessionCacheDirUsesTheCanonicalResolverWhenItResolves(unittest.TestCase):
    """Get session cache dir uses the canonical resolver when it resolves."""

    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self._tmp, ignore_errors=True)
        self.fetcher = LiveTimingFetcher(cache_dir=self._tmp)
        self.meeting = Meeting(
            key=1, name="Bahrain Grand Prix",
            official_name="FORMULA 1 BAHRAIN GRAND PRIX 2026",
            location="Sepang", country="Malaysia", circuit="SIC", number=16,
        )
        self.session = Session(
            key=1, name="Race", type="Race", path="2026/2026-10-04_Bahrain/",
            start_date=None, end_date=None, gmt_offset="+08:00:00")

    def test_resolved_cache_key_is_used_as_the_event_directory(self):
        resolved = {
            "event_name": "Bahrain Grand Prix (Malaysia)",
            "location": "Sepang",
            "cache_key": "2026-10-04_Sepang",
        }
        with mock.patch.object(
                event_key_service, "locate", return_value=resolved):
            result = self.fetcher._get_session_cache_dir(2026, self.meeting, self.session)

        expected = self.fetcher.cache_dir / "2026" / "2026-10-04_Sepang" / "Race"
        self.assertEqual(
            result, expected,
            "when the resolver finds a match, its "
            "cache_key must be used directly")

    def test_unresolved_location_is_keyed_by_the_archive_date_not_a_round_number(self):
        with mock.patch.object(
                event_key_service, "_load_calendar_store", return_value={"events": []}):
            result = self.fetcher._get_session_cache_dir(2026, self.meeting, self.session)

        expected = self.fetcher.cache_dir / "2026" / "Sepang_2026-10-04" / "Race"
        self.assertEqual(result, expected)


if __name__ == "__main__":
    unittest.main()
