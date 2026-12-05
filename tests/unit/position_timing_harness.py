import base64
import json
import math
import random
import zlib
from datetime import datetime, timedelta, timezone

import numpy as np

R = 300.0
BASE = datetime(2026, 6, 12, 11, 30, 0, tzinfo=timezone.utc)
LAG = 2.2


def iso(t):
    return (BASE + timedelta(seconds=t)).strftime("%Y-%m-%dT%H:%M:%S.%f") + "Z"


def z(obj):
    c = zlib.compressobj(wbits=-15)
    return base64.b64encode(c.compress(json.dumps(obj).encode()) + c.flush()).decode()


def write_event(event_dir, with_calibration=True):
    th = np.arange(2000) * 2 * math.pi / 2000
    pts = np.column_stack([R * np.cos(th), R * np.sin(th)])
    meta = {"centreline_points_pdf": pts.tolist(), "svg_to_meters": 1.0,
            "track_markers": [{"kind": "sf", "station_m": 0.0}, {"kind": "s1", "station_m": 600.0},
                              {"kind": "s2", "station_m": 1200.0}]}
    if with_calibration:
        meta["calibration"] = {"rotation_deg": 0.0, "tx": 0.0, "ty": 0.0, "scale": 1.0}
    event_dir.mkdir(parents=True, exist_ok=True)
    (event_dir / "trackMetadata.json").write_text(json.dumps(meta))


def write_session(session_dir, n_cars=6, duration=150.0, seed=1):
    rnd = random.Random(seed)
    length = 2 * math.pi * R
    session_dir.mkdir(parents=True, exist_ok=True)
    lines = []

    def env(t):
        return iso(t + LAG)

    lines.append({"Type": "ExtrapolatedClock", "Json": {"Utc": iso(0.0), "Remaining": "01:00:00",
                                                         "Extrapolating": False}, "DateTime": env(0.0)})
    cars = {str(10 + i): (58.0 + 1.5 * i, rnd.random() * 400.0) for i in range(n_cars)}
    for num in cars:
        lines.append({"Type": "TimingData", "Json": {"Lines": {num: {
            "InPit": False, "PitOut": False, "Stopped": False, "Retired": False, "NumberOfLaps": 1}}},
            "DateTime": env(0.1)})
    t = 1.0
    while t < duration:
        err = rnd.gauss(0, 0.03)
        ents = {}
        for num, (v, s0) in cars.items():
            a = (s0 + v * (t - err)) / R
            ents[num] = {"Status": "OnTrack", "X": int(round(R * math.cos(a) * 10)),
                         "Y": int(round(R * math.sin(a) * 10)), "Z": 0}
        lines.append({"Type": "Position.z", "Json": z({"Position": [{"Timestamp": iso(t), "Entries": ents}]}),
                      "DateTime": env(t)})
        cents = {num: {"Channels": {"0": 9000, "2": v * 3.6, "3": 8, "4": 100, "5": 0}}
                 for num, (v, _s0) in cars.items()}
        lines.append({"Type": "CarData.z", "Json": z({"Entries": [{"Utc": iso(t + 0.05), "Cars": cents}]}),
                      "DateTime": env(t + 0.05)})
        t += 0.24
    for num, (v, s0) in cars.items():
        base = int(s0 // length)
        m = base + 1
        while (m * length - s0) / v < duration:
            tc = (m * length - s0) / v
            lines.append({"Type": "TimingData", "Json": {"Lines": {num: {
                "NumberOfLaps": 1 + (m - base),
                "LastLapTime": {"Value": "%d:%06.3f" % (int(length / v // 60), (length / v) % 60)},
                "Sectors": {"2": {"Value": "%.3f" % ((length - 1200.0) / v)}}}}}, "DateTime": env(tc)})
            for st, idx in ((600.0, "0"), (1200.0, "1")):
                ts = (m * length + st - s0) / v
                if 0 < ts < duration:
                    lines.append({"Type": "TimingData", "Json": {"Lines": {num: {"Sectors": {idx: {
                        "Value": "%.3f" % ((st if idx == "0" else st - 600.0) / v)}}}}}, "DateTime": env(ts)})
            m += 1
    lines.sort(key=lambda d: d["DateTime"])
    with open(session_dir / "live.jsonl", "w") as fh:
        for d in lines:
            fh.write(json.dumps(d) + "\n")
    return cars
