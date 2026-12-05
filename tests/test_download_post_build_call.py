import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from app.services import livetiming_fetcher as lf
from app.services.livetiming_fetcher import LiveTimingFetcher, Meeting, Session


class DownloadPostBuildCall(unittest.IsolatedAsyncioTestCase):
    async def test_post_download_db_build_is_called_correctly(self):
        tmp = Path(tempfile.mkdtemp())
        fetcher = LiveTimingFetcher()
        fetcher.cache_dir = tmp

        meeting = Meeting(key=1, name="Test GP", official_name="Test GP",
                          location="Testville", country="Testland",
                          circuit="Test Circuit", number=1)
        session = Session(key=11, name="Practice 1", type="Practice",
                          path="2026/2026-03-14_Test/", start_date=None, end_date=None,
                          gmt_offset=None)

        with patch.object(lf.LiveTimingFetcher, "_fetch_json_file",
                          new=AsyncMock(return_value={})), \
             patch.object(lf.LiveTimingFetcher, "_fetch_topic_data",
                          new=AsyncMock(return_value=[])), \
             patch.object(lf, "SessionPreProcessor", autospec=True) as pre_cls:
            pre_cls.return_value.failed = False
            await fetcher.fetch_session(2026, meeting, session, force=True)

        pre_cls.return_value.run.assert_awaited_once_with(force=True)


if __name__ == "__main__":
    unittest.main()
