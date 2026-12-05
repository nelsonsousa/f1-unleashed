import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import numpy as np

from app.processing.message_bus import SessionMessageBus
from app.processing.normal_projection import NormalProjector

T0 = datetime(2026, 10, 28, 10, 0, 0, tzinfo=timezone.utc)
CALIBRATION = {"rotation_deg": 0.0, "scale": 1.0, "tx": 0.0, "ty": 0.0}
EVENT_DIR = Path("/nonexistent/event-dir")
POSITION_MODULE = "app.processing.processors.live_position_processor"
TELEMETRY_MODULE = "app.processing.processors.live_telemetry_processor"
OUTAGE_MS = 5000

POSITION_KEYS = {"offsetMs", "x", "y", "dp", "mdp", "lastGoodMs", "freshnessMs", "valid"}
TELEMETRY_KEYS = {"offsetMs", "speed", "rpm", "gear", "throttle", "brake", "valid", "lastGoodMs",
                  "freshnessMs"}
POSITION_NULLABLE = ("x", "y", "dp", "mdp")
CHANNELS = ("speed", "rpm", "gear", "throttle", "brake")

ABSENT = object()

_CACHE = {}


def at(ms):
    return T0 + timedelta(milliseconds=ms)


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def circle():
    if "circle" not in _CACHE:
        r = 300.0
        n = 360
        ang = np.arange(n) * 2.0 * math.pi / n
        pts = np.column_stack([r * np.cos(ang), r * np.sin(ang)])
        _CACHE["circle"] = (pts, NormalProjector(pts))
    return _CACHE["circle"]


def circle_at(station, lateral=0.0):
    pts, proj = circle()
    i, u = proj.locate(station)
    q = proj.point_at_segment(i, u)
    t = proj.tangent_at_segment(i, u)
    n = np.array([t[1], -t[0]])
    xy = q + lateral * n
    return float(xy[0]), float(xy[1])


def circle_dp(station):
    return 100.0 * station / circle()[1].length


def eight():
    if "eight" not in _CACHE:
        from tests.unit.test_projection_speed_integration_987 import figure_eight
        pts = figure_eight()
        proj = NormalProjector(pts)
        d = np.hypot(pts[:, 0], pts[:, 1])
        i1 = int(d.argmin())
        far = np.abs(np.arange(len(d)) - i1) > 400
        i2 = int(np.where(far, d, np.inf).argmin())
        crossings = (float(proj.station[i1]), float(proj.station[i2]))
        _CACHE["eight"] = (pts, proj, crossings)
    return _CACHE["eight"]


def eight_at(station, lateral=0.0):
    _pts, proj, _c = eight()
    i, u = proj.locate(station % proj.length)
    q = proj.point_at_segment(i, u)
    t = proj.tangent_at_segment(i, u)
    n = np.array([-t[1], t[0]])
    xy = q + lateral * n
    return float(xy[0]), float(xy[1])


def station_of(row, centreline="circle"):
    proj = circle()[1] if centreline == "circle" else eight()[1]
    return row["dp"] * proj.length / 100.0


def circ_dist(a, b, length):
    d = (a - b) % length
    return min(d, length - d)


class Rig:
    def __init__(self, position=True, telemetry=True, calibrate=True, centreline="circle",
                 position_args=None):
        self.bus = SessionMessageBus()
        self.recorded = []
        self.bus.tap(lambda topic, data, ct: self.recorded.append((topic, data, ct)))
        self._patches = []
        self.position = None
        self.telemetry = None
        if position:
            from app.processing.processors.live_position_processor import LivePositionProcessor
            pts = circle()[0] if centreline == "circle" else eight()[0]
            patch = mock.patch(POSITION_MODULE + ".load_centreline_points_m", return_value=pts)
            patch.start()
            self._patches.append(patch)
            self.position = LivePositionProcessor(self.bus, "practice", EVENT_DIR, *(position_args or ()))
            self.position.subscribe()
        if telemetry:
            from app.processing.processors.live_telemetry_processor import LiveTelemetryProcessor
            self.telemetry = LiveTelemetryProcessor(self.bus, "practice")
            self.telemetry.subscribe()
        self.tick(0)
        if position and calibrate:
            self.emit("trackCalibration", dict(CALIBRATION), 100)

    def close(self):
        for patch in self._patches:
            patch.stop()
        self._patches = []

    def emit(self, topic, data, ms):
        self.bus.emit(topic, data, at(ms))

    def tick(self, ms):
        self.emit("trackStatus", {"status": "green"}, ms)

    def status(self, num, value, ms):
        self.emit(f"driverStatus:{num}", value, ms)

    def pos_raw(self, num, x, y, ms, z=0):
        entry = {"X": x, "Y": y}
        if z is not ABSENT:
            entry["Z"] = z
        self.emit("Position.z", {"Position": [{"Timestamp": iso(at(ms)), "Entries": {str(num): entry}}]}, ms)

    def pos_many(self, ms, entries):
        self.emit("Position.z", {"Position": [{"Timestamp": iso(at(ms)), "Entries": entries}]}, ms)

    def pos(self, num, ms, xy, z=0):
        x_m, y_m = xy
        self.pos_raw(num, round(x_m * 10.0, 1), round(y_m * 10.0, 1), ms, z=z)

    def car_raw(self, num, ms, channels):
        self.emit("CarData.z", {"Entries": [{"Utc": iso(at(ms)), "Cars": {str(num): {"Channels": channels}}}]}, ms)

    def car_many(self, ms, cars):
        self.emit("CarData.z", {"Entries": [{"Utc": iso(at(ms)), "Cars": cars}]}, ms)

    def car(self, num, ms, speed=180.0, rpm=9000, gear=5, thr=50, brk=0):
        ch = {}
        for key, value in (("2", speed), ("0", rpm), ("3", gear), ("4", thr), ("5", brk)):
            if value is not ABSENT:
                ch[key] = value
        self.car_raw(num, ms, ch)

    def car_run(self, num, t0, t1, step=250, speed=180.0, **kw):
        t = t0
        k = 0
        while t <= t1:
            self.car(num, t, speed=speed, rpm=9000 + 7 * k, **kw)
            t += step
            k += 1

    def rows(self, prefix, num=None):
        out = []
        for topic, data, _ct in self.recorded:
            if num is None:
                if topic.startswith(prefix + ":"):
                    out.append(data)
            elif topic == f"{prefix}:{num}":
                out.append(data)
        return out

    def topics(self):
        return [t for t, _d, _c in self.recorded]

    def status_rows(self, num):
        return self.rows("positionStatus", num)

    def outputs(self):
        return [(t, json.dumps(d, sort_keys=True), ct) for t, d, ct in self.recorded
                if t.startswith(("livePosition:", "liveTelemetry:", "positionStatus:"))]


_EDGE = np.arange(0.0, 100.0, 5.0)
SQUARE_M = np.vstack([np.column_stack([_EDGE, np.zeros(20)]), np.column_stack([np.full(20, 100.0), _EDGE]),
                      np.column_stack([100.0 - _EDGE, np.full(20, 100.0)]),
                      np.column_stack([np.zeros(20), 100.0 - _EDGE])])


def square_xy(s):
    s %= 400.0
    if s < 100:
        return s, 0.0
    if s < 200:
        return 100.0, s - 100.0
    if s < 300:
        return 300.0 - s, 100.0
    return 0.0, 400.0 - s


def session_messages(delay_car_ms=0):
    from app.processing.stream_normalizer import NormalizedMessage

    def message(topic, data, ms):
        return NormalizedMessage(topic=topic, data=data, envelope_ts=at(ms), utc_timestamp=at(ms),
                                 offset_ms=ms)

    timed = [(0, message("trackStatus", {"status": "green"}, 0))]
    timed.append((500, message("trackCalibration", dict(CALIBRATION), 500)))
    for ms in range(1000, 40001, 250):
        entries = {}
        for num, base in (("1", 0.0), ("2", 200.0)):
            x, y = square_xy(base + 10.0 * (ms / 1000.0))
            entry = {"X": round(x * 10, 1), "Y": round(y * 10, 1), "Z": 7}
            if num == "1" and ms in (6000, 6250):
                entry = {"X": 0, "Y": 0, "Z": 7}
            if num == "1" and 14750 < ms < 22500:
                continue
            if num == "2" and ms in (30000, 30250):
                entry = {"X": None, "Y": None, "Z": 7}
            entries[num] = entry
        if entries:
            timed.append((ms, message("Position.z", {"Position": [{"Timestamp": iso(at(ms)),
                                                                   "Entries": entries}]}, ms)))
        cars = {}
        for num in ("1", "2"):
            thr = 104 if num == "1" and 8000 <= ms <= 8500 else 50
            ch = {"0": 9000 + ms // 250, "2": 36.0, "3": 4, "4": thr, "5": 0}
            if num == "2" and ms == 26000:
                del ch["2"]
            cars[num] = {"Channels": ch}
        timed.append((ms + 40 + delay_car_ms, message("CarData.z", {"Entries": [
            {"Utc": iso(at(ms + 40)), "Cars": cars}]}, ms + 40)))
    timed.sort(key=lambda item: item[0])
    return [m for _k, m in timed]


async def run_preprocessor(messages, session_type="Practice", record_topics=(), scheduled_start=None):
    import tempfile
    from app.processing.preprocessor import SessionPreProcessor
    recorded = []
    root = Path(tempfile.mkdtemp(prefix="live-processors-1065-"))
    sess = root / "2026" / "1290_Test" / "11330_Practice"
    sess.mkdir(parents=True)
    (sess / "live.jsonl").write_text("")
    kwargs = {} if scheduled_start is None else {"scheduled_start_utc": scheduled_start}
    with mock.patch("app.processing.database.transient_db_path", return_value=root / "session.db"):
        p = SessionPreProcessor(sess, session_type, **kwargs)

    async def fake_normalize(_raw):
        p._bus.tap(lambda topic, data, ct: recorded.append((topic, data, ct))
                  if topic.startswith(tuple(record_topics)) else None)
        for m in messages:
            yield m

    p._normalizer.normalize = fake_normalize
    with mock.patch.object(p, "_start_track_map_build"), \
            mock.patch("app.processing.preprocessor.run_end_of_session_analysis", new=mock.AsyncMock()), \
            mock.patch(POSITION_MODULE + ".load_centreline_points_m", return_value=SQUARE_M):
        try:
            await p.run()
            rows = []
            for offset, topic, data in p._db.get_messages_in_range(-1, 10 ** 13):
                rows.append((offset, topic, json.loads(data) if isinstance(data, str) else data))
        finally:
            p.close()
    return rows, recorded
