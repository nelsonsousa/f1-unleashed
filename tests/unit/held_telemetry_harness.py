import asyncio
import json
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import numpy as np

from app.processing.preprocessor import SessionPreProcessor
from app.processing.stream_normalizer import NormalizedMessage

T0 = datetime(2026, 9, 4, 10, 30, 0, tzinfo=timezone.utc)
CALIBRATION = {"rotation_deg": 0.0, "scale": 1.0, "tx": 0.0, "ty": 0.0}
CENTRELINE_M = np.array([[0.0, 0.0], [100.0, 0.0], [100.0, 100.0], [0.0, 100.0]])
LIVE_PREFIXES = ("livePosition:", "liveTelemetry:")


def at(ms):
    return T0 + timedelta(milliseconds=ms)


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def pos_ms(i):
    return 1000 * i


def car_ms(i):
    return 1000 * i + 400


def message(topic, data, ms):
    return NormalizedMessage(topic=topic, data=data, envelope_ts=at(ms), utc_timestamp=at(ms),
                             offset_ms=ms)


def position_message(i, cars):
    entries = {}
    for num, spec in cars.items():
        x_m, y_m = spec["xy"](i)
        entries[num] = {"X": round(x_m * 10.0, 1), "Y": round(y_m * 10.0, 1), "Z": 0}
    data = {"Position": [{"Timestamp": iso(at(pos_ms(i))), "Entries": entries}]}
    return message("Position.z", data, pos_ms(i))


def car_data_message(i, cars):
    out = {}
    for num, spec in cars.items():
        speed, rpm, gear, thr, brk = spec["channels"](i)
        out[num] = {"Channels": {"0": rpm, "2": speed, "3": gear, "4": thr, "5": brk}}
    data = {"Entries": [{"Utc": iso(at(car_ms(i))), "Cars": out}]}
    return message("CarData.z", data, car_ms(i))


def small_cars():
    return {
        "1": {"xy": lambda i: (5.0 + 2.0 * i, 0.0),
              "channels": lambda i: (100.0 + 3 * i, 9000 + 100 * i, 4, 50 + i, 0)},
        "2": {"xy": lambda i: (30.0 + 3.0 * i, 0.0),
              "channels": lambda i: (150.0 - 2 * i, 10000 - 50 * i, 5, 80 - i, 10 + i)},
        "5": {"xy": lambda i: (60.0, 0.0),
              "channels": lambda i: (0.0, 4000, 1, 0, 0)},
    }


def large_cars():
    return {
        "1": {"xy": lambda i: (5.0 + 0.01 * i, 0.0),
              "channels": lambda i: (100.0 + (i % 97), 9000 + (i % 61), 4, 50 + (i % 40), i % 7)},
        "2": {"xy": lambda i: (10.0 + 0.01 * i, 0.0),
              "channels": lambda i: (120.0 + (i % 89), 9500 + (i % 53), 5, 40 + (i % 50), i % 11)},
        "5": {"xy": lambda i: (15.0 + 0.01 * i, 0.0),
              "channels": lambda i: (90.0 + (i % 83), 8800 + (i % 47), 3, 30 + (i % 60), i % 13)},
    }


def stream(n, cars, lock_after=None, lock_ms=None, with_car_data=True):
    msgs = [message("trackStatus", {"status": "green"}, 0)]
    if lock_after == 0:
        msgs.append(message("trackCalibration", dict(CALIBRATION), 500))
    for i in range(1, n + 1):
        msgs.append(position_message(i, cars))
        if with_car_data:
            msgs.append(car_data_message(i, cars))
        if lock_after is not None and lock_after > 0 and i == lock_after:
            msgs.append(message("trackCalibration", dict(CALIBRATION),
                                lock_ms if lock_ms is not None else car_ms(i) + 300))
    return msgs


class Heartbeat:
    def __init__(self):
        self.max_gap = 0.0
        self.max_cpu_gap = 0.0
        self.cpu_total = 0.0
        self._stop = False
        self._task = None

    async def _run(self):
        last = time.perf_counter()
        last_cpu = started_cpu = time.thread_time()
        while not self._stop:
            await asyncio.sleep(0.005)
            now = time.perf_counter()
            now_cpu = time.thread_time()
            self.max_gap = max(self.max_gap, now - last)
            self.max_cpu_gap = max(self.max_cpu_gap, now_cpu - last_cpu)
            self.cpu_total = now_cpu - started_cpu
            last = now
            last_cpu = now_cpu

    def start(self):
        self._task = asyncio.ensure_future(self._run())

    async def stop(self):
        self._stop = True
        await self._task


class RunResult:
    def __init__(self):
        self.rows = []
        self.commits = []
        self.bus = None
        self.recorded = []
        self.max_heartbeat_gap = 0.0
        self.max_heartbeat_cpu_gap = 0.0
        self.heartbeat_cpu_total = 0.0
        self.last_emitted = {}

    def live_rows(self):
        return [(o, t, d) for o, t, d in self.rows if t.startswith(LIVE_PREFIXES)]

    def other_rows(self):
        return [(o, t, d) for o, t, d in self.rows if not t.startswith(LIVE_PREFIXES)]

    def topic_rows(self, topic):
        return [(o, d) for o, t, d in self.rows if t == topic]


async def run_session(messages, record_topics=(), handlers=None, heartbeat=False, commit_delay=0.0):
    result = RunResult()
    root = Path(tempfile.mkdtemp(prefix="held-telemetry-"))
    sess = root / "2026" / "1290_Test" / "11330_Practice"
    sess.mkdir(parents=True)
    (sess / "live.jsonl").write_text("")
    with mock.patch("app.processing.database.transient_db_path", return_value=root / "session.db"):
        p = SessionPreProcessor(sess, "Practice")

    async def fake_normalize(_raw):
        original = p._db.save_messages

        def recording_save(rows):
            result.commits.append({"size": len(rows), "draining": False})
            if commit_delay and len(rows) >= 1000:
                time.sleep(commit_delay)
            original(rows)

        p._db.save_messages = recording_save
        result.bus = p._bus
        p._bus.tap(lambda topic, data, ct: result.recorded.append(
            (topic, json.dumps(data, sort_keys=True, default=str), ct))
            if topic.startswith(tuple(record_topics)) else None)
        for topic, handler in (handlers or {}).items():
            p._bus.on(topic, handler)
        for m in messages:
            yield m

    p._normalizer.normalize = fake_normalize
    beat = Heartbeat()
    with mock.patch.object(p, "_start_track_map_build"), \
            mock.patch("app.processing.preprocessor.run_end_of_session_analysis",
                       new=mock.AsyncMock()), \
            mock.patch("app.processing.processors.live_position_processor.load_centreline_points_m",
                       return_value=CENTRELINE_M):
        try:
            if heartbeat:
                beat.start()
            await p.run()
            if heartbeat:
                await beat.stop()
                result.max_heartbeat_gap = beat.max_gap
                result.max_heartbeat_cpu_gap = beat.max_cpu_gap
                result.heartbeat_cpu_total = beat.cpu_total
            result.rows = [(o, t, d) for o, t, d in p._db.get_messages_in_range(-1, 10 ** 13)]
            result.last_emitted = dict(p._last_emitted)
        finally:
            p.close()
    return result


def run_sync(messages, **kwargs):
    return asyncio.run(run_session(messages, **kwargs))
