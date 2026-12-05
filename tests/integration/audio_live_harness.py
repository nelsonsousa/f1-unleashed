"""Audio live harness."""
import json
import os
import random
import re
import shutil
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "tests" / "fixtures" / "audio" / "tone_2p56.aac"
T0_ISO = "2026-10-04T13:00:00.000Z"


def chromium_path():
    return os.environ.get("CHROMIUM_PATH") or shutil.which("chromium") or shutil.which("chromium-browser")


def adts_frames(data):
    frames, o = [], 0
    while o + 7 <= len(data):
        n = ((data[o + 3] & 3) << 11) | (data[o + 4] << 3) | (data[o + 5] >> 5)
        frames.append(data[o:o + n])
        o += n
    return frames


def segment_bytes(frames_per_segment=120):
    frames = adts_frames(FIXTURE.read_bytes())
    return b"".join(frames[:frames_per_segment])


def steady_profile(seconds, seed, jitter=0.3, seg=2.56):
    rnd = random.Random(seed)
    return [k * seg + seg + rnd.uniform(0, jitter) for k in range(int(seconds / seg) + 2)]


def burst_profile(seconds, seed, jitter=0.3, seg=2.56, every=30.0, delay=(1.0, 2.0), first=None):
    rnd = random.Random(seed)
    rel = []
    next_burst = first if first is not None else every + rnd.uniform(-5, 5)
    bursts = []
    for k in range(int(seconds / seg) + 2):
        nominal = k * seg + seg
        t = nominal + rnd.uniform(0, jitter)
        if nominal >= next_burst:
            d = rnd.uniform(*delay)
            t = nominal + d
            bursts.append((nominal, d))
            next_burst = nominal + every + rnd.uniform(-5, 5)
        rel.append(t)
    for i in range(1, len(rel)):
        rel[i] = max(rel[i], rel[i - 1])
    return rel, bursts


class Feed:
    def __init__(self, release_offsets, initial_segments=12, seg_bytes=None, seg_seconds=2.56):
        self.seg = seg_bytes or segment_bytes()
        self.seg_seconds = seg_seconds
        self.k0 = initial_segments
        self.rel = list(release_offsets)
        self.wall_start = None

    def start(self, wall_start):
        self.wall_start = wall_start

    def released(self, now):
        if self.wall_start is None:
            return self.k0
        return self.k0 + sum(1 for r in self.rel if self.wall_start + r <= now)

    def release_epochs(self):
        return [self.wall_start + r for r in self.rel]

    def available(self, now):
        return self.released(now) * len(self.seg)

    def read(self, start, end):
        n = len(self.seg)
        out = bytearray()
        pos = start
        while pos <= end:
            i = pos % n
            take = min(n - i, end - pos + 1)
            out += self.seg[i:i + take]
            pos += take
        return bytes(out)


PAGE = """<!doctype html><html><head><meta charset="utf-8"></head><body>
<div id="audioControls"></div><input id="audioDelayInput"><div id="audioStatusLight"></div>
<script>
(function () {
  performance.setResourceTimingBufferSize(100000);
  const cfg = %(cfg)s;
  const L = cfg.segSeconds;
  let started = null;
  const whenStarted = new Promise((r) => { started = r; });
  window.__startFeed = (patch) => { Object.assign(cfg, patch); started(); return Date.now(); };
  const _Audio = window.Audio;
  window.Audio = function () { const a = new _Audio(); window.__audioEl = a; return a; };
  window.__rec = {samples: [], events: [], seeks: [], rates: []};
  function released(now) { let n = cfg.k0; for (const r of cfg.releaseEpochMs) if (r <= now) n++; return n * L; }
  function liveEdge(now) {
    const edge = Math.min(cfg.k0 * L + (now - cfg.wallStartMs) / 1000 - cfg.clockLag, released(now));
    return cfg.clockEnd === null || cfg.clockEnd === undefined ? edge : Math.min(edge, cfg.clockEnd);
  }
  class FakeWS {
    constructor() {
      this.readyState = 0; this.pos = null; this.playing = false; this.last = Date.now();
      whenStarted.then(() => {
        this.readyState = 1; if (this.onopen) this.onopen();
        const now = Date.now(); this.pos = liveEdge(now); this.last = now;
        this.msg({topic: 'state:full', data: {isLive: cfg.isLive !== false, startTime: cfg.t0, endTime: null,
          audioInfo: {file: 'commentary.aac', start_utc: cfg.t0, offset_seconds: 0,
                      segments: [{start_utc: cfg.t0, duration: 1}]},
          duration: this.pos, isPlaying: false, speed: 1, offset: this.pos}});
        this.timer = setInterval(() => this.tick(), 250);
      });
    }
    msg(m) { if (this.onmessage) this.onmessage({data: JSON.stringify(m)}); }
    tick() {
      const now = Date.now();
      if (this.playing) this.pos = Math.min(this.pos + (now - this.last) / 1000, liveEdge(now));
      this.last = now;
      this.msg({topic: 'state:clock', data: {offset: this.pos, duration: liveEdge(now)}});
    }
    send(raw) {
      const c = JSON.parse(raw);
      const now = Date.now();
      if (c.cmd === 'play' || c.cmd === 'pause') {
        this.tick(); this.playing = c.cmd === 'play';
        this.msg({topic: 'state:status', data: {isPlaying: this.playing, speed: 1}});
      } else if (c.cmd === 'seek') {
        this.pos = Math.max(0, Math.min(c.offset, liveEdge(now))); this.last = now;
        this.msg({topic: 'state:restore', data: [], offset_ms: Math.round(this.pos * 1000)});
        this.tick();
      }
    }
    close() { clearInterval(this.timer); }
  }
  FakeWS.OPEN = 1;
  window.WebSocket = FakeWS;
  function stat() {
    const a = window.__audioEl;
    if (!a) return null;
    let h = null;
    for (let i = 0; i < a.buffered.length; i++) {
      if (a.currentTime >= a.buffered.start(i) - 0.01 && a.currentTime <= a.buffered.end(i) + 0.01) h = a.buffered.end(i) - a.currentTime;
    }
    return h;
  }
  window.__headroom = stat;
  let hooked = false;
  setInterval(() => {
    const a = window.__audioEl;
    if (!a) return;
    if (!hooked) {
      hooked = true;
      ['waiting', 'stalled', 'playing', 'seeking', 'seeked', 'pause', 'play'].forEach((e) => a.addEventListener(e, () => {
        window.__rec.events.push([e, Date.now(), stat()]);
        if (e === 'seeking') window.__rec.seeks.push([Date.now(), a.currentTime]);
      }));
    }
    window.__rec.samples.push([Date.now(), stat(), a.paused, a.playbackRate, null,
                               null, null, null,
                               a.currentTime, F1Unleashed.messageBus.clockTime ? (F1Unleashed.messageBus.clockTime - Date.parse(cfg.t0)) / 1000 : null]);
  }, 100);
})();
</script>
<script src="/static/js/utils/namespace.js"></script>
<script>
F1Unleashed.config = {sessionId: %(sid)s, sessionType: 'race'};
F1Unleashed.settings = %(settings)s;
</script>
<script src="/static/js/utils/html_escape.js"></script>
<script src="/static/js/base.js"></script>
<script src="/static/js/lib/aac_fmp4.js"></script>
<script src="/static/js/components/header.js"></script>
</body></html>"""


class HarnessServer:
    def __init__(self):
        self.feeds = {}
        self.pages = {}
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def _send(self, status, body=b"", ctype="text/plain", headers=None):
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                if body:
                    self.wfile.write(body)

            def do_GET(self):
                path, _, _query = self.path.partition("?")
                if path.startswith("/page/"):
                    html = outer.pages.get(path[len("/page/"):])
                    return self._send(200 if html else 404, (html or "").encode(), "text/html")
                if path.startswith("/static/js/"):
                    f = (ROOT / path.lstrip("/")).resolve()
                    if ROOT in f.parents and f.is_file():
                        return self._send(200, f.read_bytes(), "text/javascript")
                    return self._send(404)
                if path == "/api/v1/team-colors":
                    return self._send(200, b"{}", "application/json")
                m = re.match(r"^/api/v1/livetiming/audio/([^/]+)$", path)
                if m and m.group(1) in outer.feeds:
                    return self._audio(outer.feeds[m.group(1)])
                return self._send(404)

            def _audio(self, feed):
                size = feed.available(time.time())
                rng = re.match(r"bytes=(\d+)-(\d*)", self.headers.get("Range", ""))
                if not rng:
                    return self._send(200, feed.read(0, size - 1), "audio/aac")
                start = int(rng.group(1))
                end = int(rng.group(2)) if rng.group(2) else size - 1
                if start >= size:
                    return self._send(416, b"", "audio/aac", {"Content-Range": f"bytes */{size}"})
                end = min(end, size - 1)
                return self._send(206, feed.read(start, end), "audio/aac",
                                  {"Content-Range": f"bytes {start}-{end}/{size}", "Accept-Ranges": "bytes"})

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.origin = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def add(self, sid, feed, settings=None, clock_lag=3.0,
            clock_end=None, live=True):
        self.feeds[sid] = feed
        self._settings = settings
        self.pages[sid] = (feed, settings or {}, clock_lag, clock_end, live)
        return f"{self.origin}/page/{sid}"

    def render(self, sid):
        feed, settings, clock_lag, clock_end, live = self.pages[sid]
        cfg = {"releaseEpochMs": [], "k0": feed.k0, "segSeconds": feed.seg_seconds, "wallStartMs": None,
               "clockLag": clock_lag, "t0": T0_ISO, "clockEnd": clock_end, "isLive": live}
        self.pages[sid] = PAGE % {"sid": json.dumps(sid), "settings": json.dumps(settings),
                                  "cfg": json.dumps(cfg)}

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class Scenario:
    def __init__(self, sid, feed, duration, settings=None, actions=(), latency_ms=0, clock_lag=3.0,
                 clock_end=None, live=True):
        self.sid = sid
        self.feed = feed
        self.duration = duration
        self.settings = settings or {}
        self.actions = sorted(actions)
        self.latency_ms = latency_ms
        self.clock_lag = clock_lag
        self.clock_end = clock_end
        self.live = live
        self.page = None
        self.result = None
        self.action_log = []


def run_scenarios(browser, scenarios, server):
    for sc in scenarios:
        server.add(sc.sid, sc.feed, sc.settings, sc.clock_lag, clock_end=sc.clock_end, live=sc.live)
        server.render(sc.sid)
        sc.page = browser.new_page()
        if sc.latency_ms:
            cdp = sc.page.context.new_cdp_session(sc.page)
            cdp.send("Network.enable")
            cdp.send("Network.emulateNetworkConditions", {"offline": False, "latency": sc.latency_ms,
                                                          "downloadThroughput": -1, "uploadThroughput": -1})
        sc.page.goto(f"{server.origin}/page/{sc.sid}", wait_until="load")
    t_start = time.time() + 0.5
    for sc in scenarios:
        sc.feed.start(t_start)
        sc.page.evaluate("(p) => window.__startFeed(p)", {
            "wallStartMs": t_start * 1000, "releaseEpochMs": [e * 1000 for e in sc.feed.release_epochs()]})
    pending = {sc.sid: list(sc.actions) for sc in scenarios}
    end = t_start + max(sc.duration for sc in scenarios)
    while time.time() < end:
        now = time.time()
        for sc in scenarios:
            acts = pending[sc.sid]
            while acts and t_start + acts[0][0] <= now:
                _at, js = acts.pop(0)
                sc.action_log.append((time.time(), js, sc.page.evaluate(js)))
            if sc.result is None and now >= t_start + sc.duration:
                sc.result = collect(sc)
        time.sleep(0.05)
    for sc in scenarios:
        if sc.result is None:
            sc.result = collect(sc)
        sc.result["t_start"] = t_start
    return t_start


def collect(sc):
    rec = sc.page.evaluate("window.__rec")
    fetch_ms = sc.page.evaluate("performance.getEntriesByType('resource')"
                                ".filter((e) => e.name.includes('seekable=1')).map((e) => e.duration)")
    return {"rec": rec, "actions": sc.action_log, "release": sc.feed.release_epochs(),
            "fetch_ms": fetch_ms}


def launch(pw):
    return pw.chromium.launch(executable_path=chromium_path(),
                              args=["--no-sandbox", "--disable-dev-shm-usage", "--no-proxy-server",
                                    "--autoplay-policy=no-user-gesture-required",
                                    "--disable-background-timer-throttling",
                                    "--disable-renderer-backgrounding",
                                    "--disable-backgrounding-occluded-windows"])


def playing_samples(rec, after=None):
    out = []
    for t, h, paused, rate, hic, target, jit, sh, *_ in rec["samples"]:
        if h is None or paused:
            continue
        if after is not None and t < after:
            continue
        out.append((t, h, rate, hic, target))
    return out


def first_playing(rec):
    for e, t, h in rec["events"]:
        if e == "playing":
            return t
    return None
