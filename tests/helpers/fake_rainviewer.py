import asyncio
import io
import re
from datetime import datetime, timezone

import httpx
import numpy as np
from PIL import Image

LAG_S = 300
STEP_S = 600
LISTED = 13
HOST = "https://tilecache.rainviewer.com"
LIST_URL = "https://api.rainviewer.com/public/weather-maps.json"
TILE_RE = re.compile(r"^/v2/radar/f(\d+)/512/7/(-?[\d.]+)/(-?[\d.]+)/2/0_0\.png$")
INTERLAGOS = (-23.7036, -46.6997)
RAIN_RGBA = (0x00, 0x88, 0xBF, 0xFF)


def epoch(y, mo, d, h, mi, s=0):
    return datetime(y, mo, d, h, mi, s, tzinfo=timezone.utc).timestamp()


def tile_png(rain=False, corner=False):
    arr = np.zeros((512, 512, 4), dtype=np.uint8)
    if rain:
        arr[240:272, 240:272] = RAIN_RGBA
    if corner:
        arr[0:8, 0:8] = RAIN_RGBA
    buf = io.BytesIO()
    Image.fromarray(arr, "RGBA").save(buf, format="PNG")
    return buf.getvalue()


class VirtualClock:
    def __init__(self, t):
        self.t = t
        self.real_sleep = asyncio.sleep

    def now(self):
        return datetime.fromtimestamp(self.t, tz=timezone.utc)

    async def sleep(self, seconds):
        self.t += max(0.0, seconds)
        await self.real_sleep(0)


class FakeRainviewer:
    def __init__(self, clock, rain=None, corner=None):
        self.clock = clock
        self.rain = rain or (lambda frame: False)
        self.corner = corner or (lambda frame: False)
        self.requests = []

    def newest(self, t=None):
        t = self.clock.t if t is None else t
        return int((t - LAG_S) // STEP_S * STEP_S)

    def handler(self, request):
        self.requests.append((self.clock.t, str(request.url)))
        if str(request.url) == LIST_URL:
            newest = self.newest()
            past = [{"time": newest - i * STEP_S, "path": f"/v2/radar/f{newest - i * STEP_S}"}
                    for i in range(LISTED - 1, -1, -1)]
            return httpx.Response(200, json={
                "version": "2.0", "generated": int(self.clock.t), "host": HOST,
                "radar": {"past": past, "nowcast": []}})
        m = TILE_RE.match(request.url.path)
        if not m or request.url.host != "tilecache.rainviewer.com":
            return httpx.Response(404)
        frame = int(m.group(1))
        return httpx.Response(200, content=tile_png(self.rain(frame), self.corner(frame)))

    def client(self):
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handler))

    def tile_requests(self):
        out = []
        for t, url in self.requests:
            m = TILE_RE.match(httpx.URL(url).path)
            if m:
                out.append((t, int(m.group(1)), float(m.group(2)), float(m.group(3))))
        return out

    def list_requests(self):
        return [t for t, url in self.requests if url == LIST_URL]
