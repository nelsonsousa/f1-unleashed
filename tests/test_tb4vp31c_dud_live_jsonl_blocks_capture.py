import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from app.services import livetiming_fetcher as lf
from app.services.livetiming_fetcher import LiveTimingFetcher, Meeting, Session
from app.services.signalr_client import F1SignalRClient


class DudLiveJsonlBlocksCdnRedownloadTest(unittest.IsolatedAsyncioTestCase):

    async def test_incomplete_live_jsonl_triggers_redownload_not_early_return(self):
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
        live_file.write_text(json.dumps({
            "Type": "_SessionEnd",
            "DateTime": "2026-01-01T00:00:00",
            "Json": {"MessageCount": 0},
        }) + "\n")

        with patch.object(lf.LiveTimingFetcher, "_fetch_json_file",
                           new=AsyncMock(return_value={})) as m_json, \
             patch.object(lf.LiveTimingFetcher, "_fetch_topic_data",
                           new=AsyncMock(return_value=[])) as m_topic, \
             patch.object(lf, "SessionPreProcessor", autospec=True) as pre_cls:
            pre_cls.return_value.failed = False
            await fetcher.fetch_session(2026, meeting, session, force=False)

        self.assertTrue(
            m_json.await_count > 0 or m_topic.await_count > 0,
            "fetch_session() skipped re-download of a dud/incomplete live.jsonl "
            "based on bare .exists(), instead of detecting it as incomplete "
            "(cf. the module's own is_jsonl_complete()) and re-fetching",
        )


class RestartedCaptureAppendsOntoDudPredecessorTest(unittest.TestCase):

    def test_run_connection_does_not_append_onto_dud_predecessor(self):
        tmp = Path(tempfile.mkdtemp())
        cache_path = tmp / "2026" / "01_Test" / "11_Race"
        cache_path.mkdir(parents=True)
        live_file = cache_path / "live.jsonl"

        dud_marker = {
            "Type": "_SessionEnd",
            "DateTime": "2026-01-01T00:00:00",
            "Json": {"MessageCount": 0, "provenance": "OLD_FAILED_ATTEMPT"},
        }
        live_file.write_text(json.dumps(dud_marker) + "\n")

        client = F1SignalRClient(cache_path=cache_path)
        client._is_running = True
        client._connect_and_serve = lambda: "stopped"
        client._run_connection()

        contents = live_file.read_text()
        self.assertNotIn(
            "OLD_FAILED_ATTEMPT", contents,
            "a new capture at this deterministic path appended onto a dud "
            "predecessor's corpse instead of starting fresh",
        )


if __name__ == "__main__":
    unittest.main()
