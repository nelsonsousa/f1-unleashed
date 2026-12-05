import socket
import unittest
from unittest import mock

import aiohttp
from aiohttp import web

from app import settings as settings_store
from app.services import weather_forecast, weather_radar

OLD_FORECAST = "https://api.open-meteo.com/v1/forecast"
OLD_ARCHIVE = "https://archive-api.open-meteo.com/v1/archive"
LOCAL = {"127.0.0.1", "localhost", "::1"}


def fake_settings(overrides):
    def get(path, default=None):
        return overrides.get(path, default)
    return get


class Containment:
    def __init__(self):
        self.refused = []
        self.attempts = []

    def __enter__(self):
        real_getaddrinfo = socket.getaddrinfo
        real_connect = socket.socket.connect

        def getaddrinfo(host, *a, **kw):
            h = host.decode() if isinstance(host, bytes) else host
            self.attempts.append(h)
            if h not in LOCAL:
                self.refused.append(h)
                raise socket.gaierror(socket.EAI_NONAME, f"containment: {h}")
            return real_getaddrinfo(host, *a, **kw)

        def connect(sock, address):
            h = address[0] if isinstance(address, tuple) else address
            if isinstance(h, str) and h not in LOCAL:
                self.refused.append(h)
                raise OSError(f"containment: {h}")
            return real_connect(sock, address)

        self._patches = [
            mock.patch.object(socket, "getaddrinfo", getaddrinfo),
            mock.patch.object(socket.socket, "connect", connect),
        ]
        for p in self._patches:
            p.start()
        return self

    def __exit__(self, *exc):
        for p in self._patches:
            p.stop()


class LocalServer:
    def __init__(self):
        self.paths = []

    async def __aenter__(self):
        async def forecast(request):
            self.paths.append(request.path_qs)
            return web.json_response({"minutely_15": {
                "time": ["2026-10-06T10:00"], "weather_code": [1],
                "precipitation_probability": [5], "is_day": [1]}})

        app = web.Application()
        app.router.add_get("/mirror/forecast", forecast)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", 0)
        await site.start()
        self.port = site._server.sockets[0].getsockname()[1]
        self.base = f"http://127.0.0.1:{self.port}"
        return self

    async def __aexit__(self, *exc):
        await self.runner.cleanup()


class ForecastEndpoint(unittest.IsolatedAsyncioTestCase):
    async def test_forecast_requests_the_configured_url_and_nothing_real(self):
        async with LocalServer() as srv:
            ov = {"weather.forecastUrl": srv.base + "/mirror/forecast"}
            with Containment() as guard, \
                    mock.patch.object(settings_store, "get", fake_settings(ov)), \
                    mock.patch.object(weather_forecast, "track_coord", return_value=(1.0, 2.0)):
                result = await weather_forecast.fetch_forecast("sess")
        self.assertIsNotNone(result)
        self.assertEqual(len(srv.paths), 1)
        self.assertTrue(srv.paths[0].startswith("/mirror/forecast?"))
        self.assertEqual(guard.refused, [])

    async def test_forecast_default_url_is_exactly_the_old_one(self):
        seen = []

        async def fake_request(self_, method, url, **kw):
            seen.append((method, str(url)))
            raise aiohttp.ClientConnectionError("stop")

        with mock.patch.object(settings_store, "get", fake_settings({})), \
                mock.patch.object(weather_forecast, "track_coord", return_value=(1.0, 2.0)), \
                mock.patch.object(aiohttp.ClientSession, "_request", fake_request):
            self.assertIsNone(await weather_forecast.fetch_forecast("sess"))
        self.assertEqual(seen, [("GET", OLD_FORECAST)])

    async def test_empty_override_falls_back_to_default(self):
        seen = []

        async def fake_request(self_, method, url, **kw):
            seen.append(str(url))
            raise aiohttp.ClientConnectionError("stop")

        with mock.patch.object(settings_store, "get",
                               fake_settings({"weather.forecastUrl": ""})), \
                mock.patch.object(weather_forecast, "track_coord", return_value=(1.0, 2.0)), \
                mock.patch.object(aiohttp.ClientSession, "_request", fake_request):
            await weather_forecast.fetch_forecast("sess")
        self.assertEqual(seen, [OLD_FORECAST])

    async def test_non_string_override_falls_back_to_default(self):
        seen = []

        async def fake_request(self_, method, url, **kw):
            seen.append(str(url))
            raise aiohttp.ClientConnectionError("stop")

        with mock.patch.object(settings_store, "get",
                               fake_settings({"weather.forecastUrl": 5})), \
                mock.patch.object(weather_forecast, "track_coord", return_value=(1.0, 2.0)), \
                mock.patch.object(aiohttp.ClientSession, "_request", fake_request):
            await weather_forecast.fetch_forecast("sess")
        self.assertEqual(seen, [OLD_FORECAST])


class OverrideNormalisation(unittest.TestCase):
    def test_forecast_override_is_stripped_of_whitespace(self):
        ov = {"weather.forecastUrl": "  http://127.0.0.1:9/f\t"}
        with mock.patch.object(settings_store, "get", fake_settings(ov)):
            self.assertEqual(weather_forecast._forecast_url(), "http://127.0.0.1:9/f")


class DefaultsFile(unittest.TestCase):
    def test_shipped_defaults_are_the_old_urls(self):
        d = settings_store.DEFAULTS
        self.assertNotIn("rainbowBase", d["endpoints"])
        self.assertEqual(d["weather"]["forecastUrl"], OLD_FORECAST)
        self.assertEqual(d["weather"]["archiveUrl"], OLD_ARCHIVE)


if __name__ == "__main__":
    unittest.main()
