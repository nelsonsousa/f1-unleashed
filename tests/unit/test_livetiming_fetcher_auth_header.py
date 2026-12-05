import asyncio
import unittest
from unittest import mock

import app.services.livetiming_fetcher as fetcher_mod
from app.services.livetiming_fetcher import LiveTimingFetcher

CDN = "https://livetiming.formula1.com/static"


class _Response:
    def __init__(self, text):
        self.status = 200
        self._text = text

    def raise_for_status(self):
        return None

    async def text(self):
        return self._text


class _Ctx:
    def __init__(self, response):
        self._response = response

    async def __aenter__(self):
        return self._response

    async def __aexit__(self, *exc):
        return False


class _RecordingSession:
    def __init__(self, text):
        self.calls = []
        self._text = text

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return _Ctx(_Response(self._text))


def _fetcher(text):
    f = LiveTimingFetcher.__new__(LiveTimingFetcher)
    rec = _RecordingSession(text)

    async def get_session():
        return rec
    f._get_session = get_session
    return f, rec


def _token(value):
    return mock.patch("app.services.auth_service.auth_service._load_token", return_value=value)


class CdnHeadersTest(unittest.TestCase):

    def test_bearer_header_for_the_livetiming_host_when_a_token_exists(self):
        with _token("T0KEN"):
            self.assertEqual(fetcher_mod._cdn_headers(f"{CDN}/2026/Index.json"), {"Authorization": "Bearer T0KEN"})

    def test_no_header_without_a_token(self):
        with _token(None):
            self.assertEqual(fetcher_mod._cdn_headers(f"{CDN}/2026/Index.json"), {})

    def test_token_never_goes_to_another_host(self):
        with _token("T0KEN"):
            self.assertEqual(fetcher_mod._cdn_headers("https://rdio.formula1.com/rdio-prod/x.m3u8"), {})
            self.assertEqual(fetcher_mod._cdn_headers("https://livetiming.formula1.com.evil.test/static/x"), {})


class RequestsCarryTheTokenTest(unittest.TestCase):

    def _headers_of(self, rec):
        return [kw.get("headers") for _url, kw in rec.calls]

    def test_meetings_index_request_carries_the_header(self):
        f, rec = _fetcher('{"Meetings": []}')
        with _token("T0KEN"):
            asyncio.run(f.get_meetings(2026))
        self.assertEqual(self._headers_of(rec), [{"Authorization": "Bearer T0KEN"}])

    def test_topic_download_carries_the_header(self):
        f, rec = _fetcher("")
        with _token("T0KEN"):
            asyncio.run(f._fetch_topic_data(f"{CDN}/2026/x/y/", "TimingData"))
        self.assertEqual(self._headers_of(rec), [{"Authorization": "Bearer T0KEN"}])

    def test_json_file_download_carries_the_header(self):
        f, rec = _fetcher("{}")
        with _token("T0KEN"):
            asyncio.run(f._fetch_json_file(f"{CDN}/2026/x/y/", "Index"))
        self.assertEqual(self._headers_of(rec), [{"Authorization": "Bearer T0KEN"}])

    def test_requests_without_a_token_send_no_authorization(self):
        f, rec = _fetcher('{"Meetings": []}')
        with _token(None):
            asyncio.run(f.get_meetings(2026))
        self.assertEqual(len(rec.calls), 1)
        self.assertNotIn("Authorization", (rec.calls[0][1].get("headers") or {}))


class UnauthorizedHintTest(unittest.TestCase):

    def test_401_on_the_meetings_index_logs_a_login_hint(self):
        import aiohttp
        f, rec = _fetcher("")

        def boom(url, **kwargs):
            raise aiohttp.ClientResponseError(request_info=mock.Mock(real_url=url), history=(), status=401, message="Unauthorized")
        rec.get = boom
        with _token(None), self.assertLogs("app.services.livetiming_fetcher", "ERROR") as logs:
            with self.assertRaises(aiohttp.ClientResponseError):
                asyncio.run(f.get_meetings(2026))
        self.assertTrue(any("requires a login" in m for m in logs.output))


if __name__ == "__main__":
    unittest.main()
