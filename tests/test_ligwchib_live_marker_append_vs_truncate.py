import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock
from unittest.mock import AsyncMock, patch

from app.services import livetiming_fetcher as lf
from app.services.livetiming_fetcher import (
    LIVE_MARKER_FILENAME,
    LiveTimingFetcher,
    Meeting,
    Session,
)
from app.services.signalr_client import F1SignalRClient


def _make_client(cache_path: Path) -> F1SignalRClient:
    client = F1SignalRClient(cache_path=cache_path)
    client._is_running = True
    return client


class MidSessionStopDoesNotTruncateNextOpen(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cache_path = Path(self.tmp.name) / "2026" / "01_Test" / "11_Race"
        self.cache_path.mkdir(parents=True)
        self.live_file = self.cache_path / "live.jsonl"

    def test_data_survives_a_mid_session_stop_and_reopen(self):
        client1 = _make_client(self.cache_path)

        def fake_serve_1():
            client1._process_message(
                "CarData.z", {"provenance": "PRE_RESTART_DATA"},
                datetime.now(timezone.utc).replace(tzinfo=None),
            )
            return "stopped"

        client1._connect_and_serve = fake_serve_1
        client1._run_connection()

        contents_after_first = self.live_file.read_text()
        self.assertIn(
            "PRE_RESTART_DATA", contents_after_first,
            "sanity check: the first process's data was not even written",
        )

        client2 = _make_client(self.cache_path)
        client2._connect_and_serve = lambda: "stopped"
        client2._run_connection()

        contents_after_second = self.live_file.read_text()
        self.assertIn(
            "PRE_RESTART_DATA", contents_after_second,
            "a mid-session stop's data was truncated by the next process's "
            "file open -- this is exactly the lIGWChiB bug",
        )


class OtherIsJsonlCompleteCallSitesUnaffected(unittest.TestCase):

    def test_livetiming_fetcher_still_calls_is_jsonl_complete_for_has_jsonl_and_force_gate(self):
        import inspect

        from app.services import livetiming_fetcher as lf

        src = inspect.getsource(lf)
        self.assertIn('info["has_jsonl"] = live_file.exists() and is_jsonl_complete(live_file)', src)
        self.assertIn("if not force and is_jsonl_complete(live_file):", src)


class CdnDownloadPathDoesNotCreateOrGetConfusedByTheMarker(unittest.IsolatedAsyncioTestCase):

    async def test_fetch_session_removes_a_stale_marker_when_it_overwrites_live_jsonl(self):
        tmp = Path(tempfile.mkdtemp())
        fetcher = LiveTimingFetcher()
        fetcher.cache_dir = tmp

        meeting = Meeting(key=1, name="Test GP", official_name="Test GP",
                           location="Testville", country="Testland",
                           circuit="Test Circuit", number=1)
        session = Session(key=11, name="Race", type="Race",
                           path="2026/2026-03-14_Test/", start_date=None, end_date=None,
                           gmt_offset=None)

        cache_dir = fetcher._get_session_cache_dir(2026, meeting, session)
        cache_dir.mkdir(parents=True, exist_ok=True)
        live_file = cache_dir / "live.jsonl"
        marker_file = cache_dir / LIVE_MARKER_FILENAME

        marker_file.touch()
        live_file.write_text(json.dumps({
            "Type": "PRE_RESTART_LIVE_DATA", "Json": {}, "DateTime": "2026-01-01T00:00:00",
        }) + "\n")

        with patch.object(lf.LiveTimingFetcher, "_fetch_json_file",
                           new=AsyncMock(return_value={})), \
             patch.object(lf.LiveTimingFetcher, "_fetch_topic_data",
                           new=AsyncMock(return_value=[])), \
             patch.object(lf, "SessionPreProcessor", autospec=True) as pre_cls:
            pre_cls.return_value.failed = False
            await fetcher.fetch_session(2026, meeting, session, force=True)

        self.assertFalse(
            marker_file.exists(),
            "a stale .live marker survived a CDN download overwriting "
            "live.jsonl at the same path",
        )
        self.assertNotIn("PRE_RESTART_LIVE_DATA", live_file.read_text())

    def test_fetch_session_source_never_references_the_live_marker_for_gating(self):
        import inspect

        src = inspect.getsource(lf)
        self.assertEqual(src.count("LIVE_MARKER_FILENAME"), 2)


if __name__ == "__main__":
    unittest.main()
