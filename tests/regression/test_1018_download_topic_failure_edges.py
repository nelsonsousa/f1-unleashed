"""1018 download topic failure edges."""
import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import aiohttp

from app import settings as settings_store
from app.services import livetiming_fetcher as lf
from app.services.livetiming_fetcher import is_jsonl_complete
from tests.regression.test_1018_download_topic_failure import (
    _Base,
    _entry,
    _http_error,
    _line,
)

ONE_MIB = 1 << 20
NEEDLE = b'"Type": "TimingData"'
INDEX = {"Feeds": {"Heartbeat": {}, "TimingData": {}}}


def _ok(n):
    return _entry("TimingData", {"Lines": {}})


class _EdgeBase(_Base):
    def _override(self, **values):
        cfg = copy.deepcopy(settings_store.load())
        settings_store._cache = cfg
        cfg.setdefault("livetimingFetch", {}).update(values)

    async def _download_cb(self, behaviour, progress_callback=None, force=True):
        self.sleep = AsyncMock()

        async def fake_json(url_prefix, name):
            return INDEX if name == "Index" else {}
        with patch.object(lf.LiveTimingFetcher, "_fetch_json_file",
                          new=AsyncMock(side_effect=fake_json)), \
             patch.object(lf.LiveTimingFetcher, "_fetch_topic_data",
                          new=AsyncMock(side_effect=self._topic_fn(behaviour))), \
             patch("asyncio.sleep", new=self.sleep), \
             patch.object(lf, "SessionPreProcessor", autospec=True) as pre_cls:
            pre_cls.return_value.failed = False
            self.pre_instance = pre_cls.return_value
            await self.fetcher.fetch_session(
                2026, self.meeting, self.session, force=force,
                progress_callback=progress_callback)


class TopicFailureWithoutProgressCallback(_EdgeBase):
    async def test_failure_propagates_when_no_progress_callback_is_given(self):
        def behaviour(n):
            raise aiohttp.ClientConnectionError("cdn down")
        with self.assertRaises(aiohttp.ClientConnectionError):
            await self._download_cb(behaviour, progress_callback=None)
        self.assertEqual(self.calls["TimingData"], 4)
        self.assertFalse(self.live_file.exists())
        self.pre_instance.run.assert_not_awaited()

    async def test_failure_is_still_logged_at_error_without_callback(self):
        def behaviour(n):
            raise aiohttp.ClientConnectionError("cdn down")
        with self.assertLogs(lf.logger, level="ERROR") as cm:
            with self.assertRaises(aiohttp.ClientConnectionError):
                await self._download_cb(behaviour, progress_callback=None)
        self.assertIn("TimingData", "\n".join(cm.output))


class PermanentAndUnexpectedErrorsAreNotRetried(_EdgeBase):
    async def _assert_fails_fast(self, exc, exc_type):
        def behaviour(n):
            raise exc
        with self.assertRaises(exc_type):
            await self._download_cb(behaviour, progress_callback=self._progress_cb)
        self.assertEqual(self.calls["TimingData"], 1)
        self.sleep.assert_not_awaited()
        self.assertFalse(self.live_file.exists())
        self.pre_instance.run.assert_not_awaited()

    async def test_http_403_fails_without_retry_and_without_sleeping(self):
        await self._assert_fails_fast(_http_error(403), aiohttp.ClientResponseError)

    async def test_value_error_fails_without_retry_and_without_sleeping(self):
        await self._assert_fails_fast(ValueError("bad payload"), ValueError)


class HasTimingDataEdges(unittest.TestCase):
    def _file(self, data: bytes) -> Path:
        p = Path(tempfile.mkdtemp()) / "live.jsonl"
        p.write_bytes(data)
        return p

    def test_unreadable_file_is_not_complete(self):
        p = self._file(
            (_line("TimingData", {}) + _line("SessionStatus", {"Status": "Ends"})).encode())
        real_open = Path.open
        opens = []

        def fake_open(self_, mode="r", *a, **k):
            opens.append(mode)
            if len(opens) >= 2:
                raise PermissionError("unreadable")
            return real_open(self_, mode, *a, **k)
        with patch.object(Path, "open", fake_open):
            self.assertFalse(is_jsonl_complete(p))
        self.assertEqual(len(opens), 2)
        self.assertTrue(is_jsonl_complete(p))

    def test_marker_straddling_the_one_mib_chunk_boundary_is_found(self):
        ends = _line("SessionStatus", {"Status": "Ends"}).encode()
        for split in (1, 7, len(NEEDLE) - 1):
            with self.subTest(split=split):
                data = b"x" * (ONE_MIB - split) + NEEDLE + b"\n" + ends
                self.assertNotIn(NEEDLE, data[:ONE_MIB])
                self.assertNotIn(NEEDLE, data[ONE_MIB:])
                self.assertTrue(is_jsonl_complete(self._file(data)))

    def test_file_over_one_mib_without_marker_is_not_complete(self):
        ends = _line("SessionStatus", {"Status": "Ends"}).encode()
        data = b"x" * (ONE_MIB + 100) + b"\n" + ends
        self.assertFalse(is_jsonl_complete(self._file(data)))


class WriteFailureCleanup(_EdgeBase):
    async def test_tmp_removed_and_existing_jsonl_untouched_when_replace_fails(self):
        self.live_file.parent.mkdir(parents=True, exist_ok=True)
        original = _line("Heartbeat", {})
        self.live_file.write_text(original)
        real_replace = Path.replace

        def failing_replace(self_, target):
            if self_.name.endswith(".tmp"):
                raise OSError("disk full")
            return real_replace(self_, target)
        with patch.object(Path, "replace", failing_replace):
            with self.assertRaises(OSError):
                await self._download_cb(_ok, progress_callback=self._progress_cb)
        self.assertEqual(self.live_file.read_text(), original)
        self.assertEqual(
            sorted(p.name for p in self.live_file.parent.glob("live.jsonl*")),
            ["live.jsonl"])

    async def test_tmp_removed_when_writing_the_tmp_file_itself_fails(self):
        self.live_file.parent.mkdir(parents=True, exist_ok=True)
        real_open = open

        def failing_open(path, mode="r", *a, **k):
            fh = real_open(path, mode, *a, **k)
            if str(path).endswith(".tmp") and "w" in mode:
                fh.close()
                raise OSError("cannot write")
            return fh
        with patch("builtins.open", failing_open):
            with self.assertRaises(OSError):
                await self._download_cb(_ok, progress_callback=self._progress_cb)
        self.assertFalse(self.live_file.exists())
        self.assertEqual(list(self.live_file.parent.glob("*.tmp")), [])


class RetrySettingsOverrides(_EdgeBase):
    @staticmethod
    def _always_fail(n):
        raise aiohttp.ClientConnectionError("down")

    async def test_topic_retries_one_gives_two_attempts(self):
        self._override(topicRetries=1)
        with self.assertRaises(aiohttp.ClientConnectionError):
            await self._download_cb(self._always_fail)
        self.assertEqual(self.calls["TimingData"], 2)
        self.assertEqual([c.args[0] for c in self.sleep.await_args_list], [1])

    async def test_topic_retries_zero_gives_single_attempt_and_no_sleep(self):
        self._override(topicRetries=0)
        with self.assertRaises(aiohttp.ClientConnectionError):
            await self._download_cb(self._always_fail)
        self.assertEqual(self.calls["TimingData"], 1)
        self.sleep.assert_not_awaited()

    async def test_topic_retries_five_gives_six_attempts(self):
        self._override(topicRetries=5)
        with self.assertRaises(aiohttp.ClientConnectionError):
            await self._download_cb(self._always_fail)
        self.assertEqual(self.calls["TimingData"], 6)

    async def test_base_seconds_override_scales_the_backoff(self):
        self._override(topicRetryBaseSeconds=0.5)
        with self.assertRaises(aiohttp.ClientConnectionError):
            await self._download_cb(self._always_fail)
        self.assertEqual([c.args[0] for c in self.sleep.await_args_list], [0.5, 1.0, 2.0])


if __name__ == "__main__":
    unittest.main()
