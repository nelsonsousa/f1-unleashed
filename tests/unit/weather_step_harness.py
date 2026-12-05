import asyncio
import json
import shutil
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from app.processing.preprocessor import SessionPreProcessor

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "weather_ingest"
LAYER = "precipitationIntensity"
T0 = datetime(2026, 10, 24, 17, 0, 0, tzinfo=timezone.utc)
SPAN_S = 30
DATA_END_MS = SPAN_S * 1000
WEATHER_TOPICS = ("weatherForecast", "weatherTiles", "weatherAlert",
                  "weatherRadarUpdated", "weatherRadarExtent")
TILE_TOPICS = ("weatherRadarUpdated", "weatherAlert", "weatherTiles")


def line_ts(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def start_of(first_ms=0):
    return T0 + timedelta(milliseconds=first_ms)


def forecast_template():
    first = (FIXTURES / "weather_forecast.jsonl").read_text().splitlines()[0]
    return json.loads(first)


def forecast_line(second):
    rec = forecast_template()
    rec["captured"] = (T0 + timedelta(seconds=second)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return rec


def stamp_name(second):
    return (T0 + timedelta(seconds=second)).strftime("%Y%m%dT%H%M%SZ")


def add_forecast(sess, second):
    with open(sess / "weather_forecast.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(forecast_line(second)) + "\n")


def add_tile(sess, second):
    folder = sess / "weather"
    folder.mkdir(exist_ok=True)
    src = "20261023T205657Z"
    for ext in ("json", "svg"):
        shutil.copy(FIXTURES / f"{src}_{LAYER}.{ext}",
                    folder / f"{stamp_name(second)}_{LAYER}.{ext}")


def make_session(root, forecasts=(), stamps=(), first_ms=0, span_s=SPAN_S, track=True,
                 name="Practice2"):
    sess = Path(root) / "cache" / "2026" / "Austin" / name
    sess.mkdir(parents=True)
    if track:
        shutil.copy(FIXTURES / "trackMetadata.json", sess.parent / "trackMetadata.json")
    lines = [{"Type": "SessionInfo", "DateTime": line_ts(start_of(first_ms)),
              "Json": {"Key": 11330, "Type": "Practice", "Name": "Practice 2"}}]
    for i in range(1, span_s + 1):
        ts = line_ts(start_of(first_ms) + timedelta(seconds=i))
        lines.append({"Type": "TrackStatus", "DateTime": ts,
                      "Json": {"Status": str(1 if i % 2 else 2), "Message": f"x{i}"}})
        lines.append({"Type": "RaceControlMessages", "DateTime": ts,
                      "Json": {"Messages": {str(i): {"Utc": ts, "Category": "Other",
                                                     "Message": f"m{i}"}}}})
    (sess / "live.jsonl").write_text("\n".join(json.dumps(x) for x in lines) + "\n")
    for s in forecasts:
        add_forecast(sess, s)
    for s in stamps:
        add_tile(sess, s)
    return sess


def offset_of(second, first_ms=0):
    return second * 1000 - first_ms


def expected_rows(forecasts=(), stamps=(), first_ms=0):
    out = [(offset_of(s, first_ms), "weatherForecast") for s in forecasts]
    for s in stamps:
        out += [(offset_of(s, first_ms), t) for t in TILE_TOPICS]
    if stamps:
        out.append((offset_of(min(stamps), first_ms), "weatherRadarExtent"))
    return sorted(out)


def query(db_path, sql="SELECT offset_ms, topic, data FROM messages ORDER BY rowid"):
    con = sqlite3.connect(str(db_path))
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


def weather_pairs(db_path):
    return sorted((o, t) for o, t, _d in query(db_path) if t in WEATHER_TOPICS)


def data_edge(db_path):
    marks = ",".join("?" * len(WEATHER_TOPICS))
    con = sqlite3.connect(str(db_path))
    try:
        return con.execute(
            f"SELECT MAX(offset_ms) FROM messages WHERE topic NOT IN ({marks})",
            WEATHER_TOPICS).fetchone()[0]
    finally:
        con.close()


def meta(db_path, key):
    rows = query(db_path, f"SELECT value FROM processing_meta WHERE key='{key}'")
    return rows[0][0] if rows else None


@dataclass
class Sample:
    index: int
    edge: object
    weather: list = field(default_factory=list)


@dataclass
class Built:
    db_path: Path
    samples: list
    final: list
    proc: object
    error: object = None


def snapshot(db_path, index):
    if not Path(db_path).exists():
        return Sample(index, None, [])
    try:
        rows = query(db_path, "SELECT offset_ms, topic FROM messages")
    except sqlite3.Error:
        return Sample(index, None, [])
    data = [o for o, t in rows if t not in WEATHER_TOPICS]
    return Sample(index, max(data) if data else None,
                  sorted((o, t) for o, t in rows if t in WEATHER_TOPICS))


@contextmanager
def patched_db(db_path):
    with mock.patch("app.processing.database.transient_db_path", return_value=db_path):
        yield


async def build(root, sess, tail_follow=False, hook=None, expect_cancel=False,
                weather_hook=None):
    db_path = Path(root) / "s.db"
    samples = []
    error = None
    with patched_db(db_path):
        p = SessionPreProcessor(sess, "Practice")
        real = p._normalizer.normalize

        async def wrapped(raw):
            index = 0
            async for msg in real(raw):
                samples.append(snapshot(db_path, index))
                if hook is not None:
                    await hook(index, p)
                index += 1
                yield msg

        p._normalizer.normalize = wrapped

        def caught_up():
            p._stop_follow.set()

        kwargs = {"tail_follow": True, "on_caught_up": caught_up} if tail_follow else {}
        with mock.patch.object(p, "_start_track_map_build"), \
                mock.patch("app.processing.preprocessor.run_end_of_session_analysis",
                           new=mock.AsyncMock()):
            try:
                await asyncio.wait_for(p.run(**kwargs), timeout=60)
            except asyncio.CancelledError:
                if not expect_cancel:
                    raise
                error = "cancelled"
            finally:
                p.close()
    samples.append(snapshot(db_path, -1))
    return Built(db_path, samples, query(db_path), p, error)


def run(coro):
    return asyncio.run(coro)


def fetched(second, sub_ms=0):
    return T0 + timedelta(seconds=second, milliseconds=sub_ms)


def tile_alert(sess, second):
    path = sess / "weather" / f"{stamp_name(second)}_{LAYER}.json"
    return json.loads(path.read_text()).get("alert", {})


def emit_forecast(sess, second, sub_ms):
    from app.services import weather_forecast as wf
    rec = forecast_line(second)
    wf._emit_forecast_updated(sess, fetched(second, sub_ms), rec)


def emit_tile_capture(sess, second, sub_ms):
    from app.services import weather_radar as wr
    at = fetched(second, sub_ms)
    alert = tile_alert(sess, second)
    wr._emit_radar_updated(sess, at)
    wr._emit_weather_alert(sess, at, alert)
    wr._emit_weather_tile(sess, at, f"{stamp_name(second)}_{LAYER}.svg", alert)


def emit_extent(sess, second, sub_ms):
    from app.services import weather_radar as wr
    lat, lng = wr.track_coord(sess)
    import json as _json
    geo = _json.loads(sorted(FIXTURES.glob("*_precipitationIntensity.json"))[0].read_text())["geometry"]
    geo["height_m"] = geo["width_m"]
    extent = {"lat": lat, "lng": lng, "tile_zoom": geo["zoom"],
              "composite_tiles": geo["tiles"], "tile_width_m": geo["width_m"],
              "tile_height_m": geo["height_m"], "circuit_frac_x": geo["circuit_frac_x"],
              "circuit_frac_y": geo["circuit_frac_y"]}
    return wr._emit_weather_extent(sess, fetched(second, sub_ms), extent)


def topic_count(db_path, topic):
    return len([1 for _o, t, _d in query(db_path) if t == topic])
