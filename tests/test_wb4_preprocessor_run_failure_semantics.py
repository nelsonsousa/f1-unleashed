import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from app.processing.message_bus import SessionMessageBus
from app.processing.preprocessor import SessionPreProcessor as RealSessionPreProcessor
from app.services import livetiming_fetcher as lf
from app.services.livetiming_fetcher import LiveTimingFetcher, Meeting, Session

_ORIG_EMIT = SessionMessageBus.emit


def _emit_that_fails_on_track_status(self, topic, data, clock_time):
    if topic == "TrackStatus":
        raise RuntimeError("simulated processor failure mid-run (WB-4 injection)")
    return _ORIG_EMIT(self, topic, data, clock_time)


class Wb4LivetimingFetcherRunFailureSemantics(unittest.IsolatedAsyncioTestCase):
    async def test_fetch_session_reports_success_for_a_build_that_actually_failed(self):
        tmp = Path(tempfile.mkdtemp())
        fetcher = LiveTimingFetcher()
        fetcher.cache_dir = tmp

        meeting = Meeting(key=1290, name="Test GP", official_name="Test GP",
                          location="Testville", country="Testland",
                          circuit="Test Circuit", number=1)
        session = Session(key=11330, name="Qualifying", type="Qualifying",
                          path="2026/2026-03-14_Test/", start_date=None, end_date=None,
                          gmt_offset=None)

        t0 = datetime(2026, 7, 18, 10, 0, 0, tzinfo=timezone.utc)
        si = {"Key": 11330, "Type": "Qualifying", "Name": "Qualifying"}

        async def _fetch_json_file(self, url_prefix, name):
            if name == "SessionInfo":
                return si
            return {}

        async def _fetch_topic_data(self, url_prefix, topic, session_start=None):
            if topic == "SessionInfo":
                return [{"topic": "SessionInfo", "timestamp": t0,
                         "offset": timedelta(0), "data": si}]
            if topic == "TrackStatus":
                return [{"topic": "TrackStatus", "timestamp": t0 + timedelta(milliseconds=500),
                         "offset": timedelta(milliseconds=500),
                         "data": {"Status": "1", "Message": "AllClear"}}]
            return []

        captured: dict[str, RealSessionPreProcessor] = {}

        def _tracking_preprocessor(*args, **kwargs):
            inst = RealSessionPreProcessor(*args, **kwargs)
            captured["pre"] = inst
            return inst

        with mock.patch.object(lf.LiveTimingFetcher, "_fetch_json_file", new=_fetch_json_file), \
             mock.patch.object(lf.LiveTimingFetcher, "_fetch_topic_data", new=_fetch_topic_data), \
             mock.patch.object(lf, "SessionPreProcessor", new=_tracking_preprocessor), \
             mock.patch.object(SessionMessageBus, "emit", new=_emit_that_fails_on_track_status), \
             mock.patch("app.processing.database.transient_db_path",
                         return_value=tmp / "_scratch" / "session.db"):

            with self.assertRaises(
                Exception,
                msg="fetch_session() must not return normally when the "
                    "underlying build failed partway through run() -- it did "
                    "today, silently reporting the session as usable"
            ):
                await fetcher.fetch_session(2026, meeting, session, force=True)

        self.assertIn("pre", captured, "SessionPreProcessor was never constructed")
        self.assertTrue(
            captured["pre"].failed,
            "the injected exception did not reach run()'s except path -- "
            "this test is not exercising the bug it claims to"
        )


if __name__ == "__main__":
    unittest.main()
