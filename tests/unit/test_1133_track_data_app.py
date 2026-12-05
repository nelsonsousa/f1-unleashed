import asyncio
import hashlib
import json
import math
import os
import socketserver
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock
from xml.etree import ElementTree

import numpy as np

from app import main, settings
from app.processing import preprocessor
from app.processing.message_bus import SessionMessageBus
from app.processing.processors import track_data_processor as tdp
from app.processing.processors.track_data_processor import TrackDataProcessor
from app.routers import tracks
from app.trackmap_core import build, fetch, geometry

T0 = datetime(2026, 11, 29, 15, 0, 0, tzinfo=timezone.utc)
URL = "https://www.fia.com/system/files/decision-document/x.pdf"
RADIUS = 200.0
WIDTH = 4.0
N = 400
LENGTH_M = 2.0 * math.pi * RADIUS
PDF = b"%PDF-1.4 stand-in"
SHA = hashlib.sha256(PDF).hexdigest()


def ribbon():
    def ring(radius, offset):
        return [(round(radius * math.cos(2 * math.pi * (i + offset) / N), 3),
                 round(radius * math.sin(2 * math.pi * (i + offset) / N), 3)) for i in range(N)]

    outer, inner = ring(RADIUS + WIDTH / 2, 0.0), ring(RADIUS - WIDTH / 2, 0.5)
    tris = []
    for i in range(N):
        j = (i + 1) % N
        tris.append((outer[i], inner[i], outer[j]))
        tris.append((inner[i], outer[j], inner[j]))
    return [{"fill": True, "non_stroking_color": 0.0, "pts": list(t)} for t in tris]


DECOY = {"fill": True, "non_stroking_color": 0.0, "pts": [(0.0, 0.0), (1.0, 0.0), (0.0, 1.0)]}


def page(_path, _index):
    return [DECOY] + ribbon()


def at(angle_deg, radius=RADIUS):
    return [radius * math.cos(math.radians(angle_deg)), radius * math.sin(math.radians(angle_deg))]


def source(**changes):
    from app.trackmap_core.loop import provisional_metres, ribbon_loop
    from app.trackmap_core.triangles import mode_altitude
    tris = [tuple(tuple(p) for p in c["pts"]) for c in ribbon()]
    loop, *_ = ribbon_loop(tris, float(mode_altitude(tris)), "t", False)
    points, _ = provisional_metres(loop, LENGTH_M)
    sf = np.array(at(30.0))
    first = int(np.argmin(np.linalg.norm(points - sf, axis=1)))
    data = {"url": URL, "sha256": SHA, "page": 0, "triangles": [[1, 2 * N]], "suzuka": False,
            "reversed": False, "first_index": first, "sf_pt": points[first].tolist(), "m_per_pt": 1.0,
            "length_m": LENGTH_M, "rotation_deg": 15.0, "north_heading_deg": 90}
    data.update(changes)
    return data


SECTORS = {"marshal": [{"label": "1", "xy": at(100), "label_xy": at(100, 230)},
                       {"label": "2", "xy": at(220), "label_xy": at(220, 230)}],
           "timing": [{"label": "S1", "xy": at(150)}, {"label": "S2", "xy": at(270)}],
           "speed_trap": {"label": "T", "xy": at(60)}}
CORNERS = {"corners": [{"label": "1", "xy": at(90), "label_xy": at(90, 170)}]}


class Build(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(build, "read_page_geometry", page)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_line_starts_at_the_sf_position_and_follows_the_ribbon(self):
        data = source()
        line, _, _ = build.extract_line("x.pdf", data)
        np.testing.assert_allclose(line[0], data["sf_pt"], atol=1e-9)
        self.assertLess(np.abs(np.linalg.norm(line, axis=1) - RADIUS).max(), 0.2)
        self.assertLess(np.linalg.norm(np.diff(np.vstack([line, line[:1]]), axis=0), axis=1).max(), 0.51)

    def test_a_reversed_source_runs_the_other_way_round(self):
        data = source()
        from app.trackmap_core.render import turning_direction
        forward = turning_direction(build.extract_line("x.pdf", data)[0])
        mirrored = source(reversed=True)
        from app.trackmap_core.loop import provisional_metres, ribbon_loop
        tris = [tuple(tuple(p) for p in c["pts"]) for c in ribbon()]
        points, _ = provisional_metres(ribbon_loop(tris, WIDTH, "t", False)[0], LENGTH_M)
        points = points[::-1]
        mirrored["first_index"] = int(np.argmin(np.linalg.norm(points - np.array(data["sf_pt"]), axis=1)))
        self.assertNotEqual(turning_direction(build.extract_line("x.pdf", mirrored)[0]), forward)

    def test_a_first_index_far_from_the_sf_line_is_refused(self):
        data = source()
        with self.assertRaisesRegex(ValueError, "does not match"):
            build.extract_line("x.pdf", {**data, "first_index": (data["first_index"] + 100) % 1200})

    def test_triangle_indexes_outside_the_page_are_refused(self):
        with self.assertRaisesRegex(ValueError, "outside"):
            build.extract_line("x.pdf", source(triangles=[[1, 10 * N]]))

    def test_the_files_carry_what_the_ui_and_processors_read(self):
        svg, meta = build.build_from_track_data("x.pdf", source(), {"marshal": SECTORS["marshal"]}, CORNERS)
        for needle in ('class="track-outline"', 'class="track"', 'class="marshall-sector"',
                       'data-sector="SECTOR 2"', 'data-corner="1"', 'class="track-marker start-finish"',
                       '<g class="track" transform="translate(0, '):
            self.assertIn(needle, svg)
        for needle in ("track-sector-1", "track-sector-2", "speed-trap"):
            self.assertNotIn(needle, svg)
        self.assertEqual({m["kind"] for m in meta["track_markers"]},
                         {"sf", "marshal_sector_boundary", "corner_marker"})
        self.assertEqual(meta["svg_to_meters"], 1.0)
        self.assertAlmostEqual(meta["length_m"], LENGTH_M, delta=2.0)
        self.assertEqual(meta["rotation_deg"], 15.0)
        self.assertEqual(meta["north_heading_deg"], 90)
        marks = {(m["kind"], m["label"]): m["station_m"] for m in meta["track_markers"]}
        self.assertAlmostEqual(marks[("sf", "S/F")], 0.0, delta=0.5)
        for key, angle in ((("corner_marker", "1"), 90), (("marshal_sector_boundary", "2"), 220)):
            self.assertAlmostEqual(marks[key], math.radians(angle - 30) * RADIUS, delta=2.0)
        self.assertEqual(set(meta["viewbox"]), {"x", "y", "width", "height"})


class Fetch(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.calls = []
        self.redirects = {}
        self.body = PDF
        patcher = mock.patch.object(fetch, "_get", self.get)
        patcher.start()
        self.addCleanup(patcher.stop)

    def get(self, url, dest):
        self.calls.append(url)
        Path(dest).write_bytes(self.body)
        return self.redirects.get(url, "")

    def test_only_https_fia_urls_are_requested(self):
        for url in ("http://www.fia.com/a.pdf", "https://fia.com.evil.test/a.pdf", "file:///etc/passwd",
                    "https://user@www.fia.com/a.pdf", "https://www.fia.com:8443/a.pdf",
                    "https://127.0.0.1/a.pdf", "-o/tmp/x"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                fetch.fetch_document(url, SHA, self.dir)
        self.assertEqual(self.calls, [])

    def test_a_download_is_kept_and_reused(self):
        first = fetch.fetch_document(URL, SHA, self.dir)
        self.assertEqual(first.read_bytes(), PDF)
        self.assertEqual(fetch.fetch_document(URL, SHA, self.dir), first)
        self.assertEqual(self.calls, [URL])

    def test_a_redirect_off_fia_is_not_followed(self):
        self.redirects[URL] = "https://example.com/a.pdf"
        with self.assertRaises(ValueError):
            fetch.fetch_document(URL, SHA, self.dir)
        self.assertEqual(self.calls, [URL])
        self.assertEqual(list(self.dir.iterdir()), [])

    def test_a_different_document_is_refused(self):
        self.body = b"other"
        with self.assertRaisesRegex(RuntimeError, "differs"):
            fetch.fetch_document(URL, SHA, self.dir)
        self.assertEqual(list(self.dir.iterdir()), [])


class Untrusted(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(build, "read_page_geometry", page)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_quote_in_a_data_attribute_stays_inside_the_attribute(self):
        value = 'a" onanimationstart="x'
        data = {"data-sector": value}
        elements = (geometry._path_el("M 0 0", "c", data), geometry._marker_el((0, 0), "c", data),
                    geometry._rect_center_el((0, 0), "c", data), geometry._rect_line_el((0, 0), (1, 0), "c", data),
                    geometry._text_el((0, 0), "t", "c", data), geometry._offset_marker_el((0, 0), (1, 1), "c", data),
                    geometry._offset_rect_el((0, 0), (1, 1), "c", data),
                    geometry._offset_text_el((0, 0), (1, 1), "t", "c", data))
        for element in elements:
            with self.subTest(element=element):
                parsed = ElementTree.fromstring(element)
                self.assertEqual(parsed.get("data-sector"), value)
                self.assertIsNone(parsed.get("onanimationstart"))

    def refused(self, source_changes=None, sectors=None, corners=None):
        with self.assertRaises(ValueError):
            build.build_from_track_data("x.pdf", source(**(source_changes or {})), sectors or SECTORS,
                                        corners or CORNERS)

    def test_a_label_that_is_not_a_number_is_refused(self):
        for label in ('1" onload="x', "<img src=x>", "1234", "", 7):
            marker = {"label": label, "xy": at(90), "label_xy": at(90, 170)}
            with self.subTest(label=label):
                self.refused(sectors={**SECTORS, "marshal": [marker]})
                self.refused(corners={"corners": [marker]})

    def test_a_number_with_a_letter_is_a_label(self):
        marker = {"label": "12A", "xy": at(90), "label_xy": at(90, 170)}
        build.build_from_track_data("x.pdf", source(), SECTORS, {"corners": [marker]})

    def test_numbers_and_ranges_outside_the_limits_are_refused(self):
        nan = float("nan")
        for changes in ({"m_per_pt": 100.0}, {"m_per_pt": nan}, {"m_per_pt": 0}, {"length_m": 1e11},
                        {"length_m": 10}, {"rotation_deg": nan}, {"rotation_deg": "15"},
                        {"north_heading_deg": float("inf")}, {"sf_pt": [nan, 0.0]}, {"page": 10 ** 9},
                        {"first_index": -1}, {"triangles": [[1, 2 * N]] * 5000},
                        {"triangles": [[1, 10 ** 9]]}, {"triangles": []}, {"url": URL + "a" * 3000}):
            with self.subTest(changes=str(changes)[:60]):
                self.refused(source_changes=changes)
        far = {"label": "1", "xy": [1e12, 0.0], "label_xy": [0.0, 0.0]}
        self.refused(corners={"corners": [far]})
        self.refused(corners={"corners": CORNERS["corners"] * 500})

    def test_a_scale_that_does_not_give_the_stated_length_is_refused(self):
        data = source()
        with self.assertRaisesRegex(ValueError, "length"):
            build.extract_line("x.pdf", {**data, "m_per_pt": 3.0})

    def test_refused_data_makes_no_request(self):
        with mock.patch.object(tdp, "fetch_document") as fetched, self.assertRaises(ValueError):
            tdp.build_files(Path("/nonexistent"), source(length_m=1e11), SECTORS, CORNERS, "d")
        fetched.assert_not_called()


class Curl(unittest.TestCase):
    def setUp(self):
        requests = self.requests = []

        class Refuse(socketserver.StreamRequestHandler):
            def handle(self):
                requests.append(self.rfile.readline().decode().split()[:2])
                while self.rfile.readline().strip():
                    pass
                self.wfile.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")

        server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Refuse)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        proxy = f"http://127.0.0.1:{server.server_address[1]}"
        env = mock.patch.dict(os.environ, {"https_proxy": proxy, "HTTPS_PROXY": proxy,
                                           "no_proxy": "", "NO_PROXY": ""})
        env.start()
        self.addCleanup(env.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dest = str(Path(tmp.name) / "doc.part")

    def test_one_url_is_one_request(self):
        with self.assertRaisesRegex(RuntimeError, "curl failed"):
            fetch._get("https://track-document.invalid/a[1-5]{b,c}.pdf", self.dest)
        self.assertEqual(self.requests, [["CONNECT", "track-document.invalid:443"]])

    def test_plain_http_is_not_requested(self):
        with self.assertRaisesRegex(RuntimeError, "curl failed"):
            fetch._get("http://track-document.invalid/a.pdf", self.dest)
        self.assertEqual(self.requests, [])


class Processor(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.event_dir = Path(tmp.name) / "2026" / "Doha_2026-11-29"
        self.event_dir.mkdir(parents=True)
        self.data = source()
        self.ds_url = "http://publisher:1995"
        self.fetched = []
        self.failing = False
        self.states = []

        def fetched(url, sha, directory):
            self.fetched.append(url)
            if self.failing:
                raise RuntimeError("curl failed")
            return Path("x.pdf")

        async def state(year, key, value):
            self.states.append(value)

        async def ready(year, key):
            self.states.append("ready")

        for target, name, value in (
                (settings, "get", lambda path, default=None: self.ds_url if path == "ds.url" else default),
                (tdp, "fetch_document", fetched), (build, "read_page_geometry", page),
                (main, "_emit_track_map_build_state", state), (main, "_emit_track_map_ready", ready)):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def processor(self):
        bus = SessionMessageBus()
        proc = TrackDataProcessor(bus, "qualifying", self.event_dir / "Qualifying")
        proc.subscribe()
        return bus, proc

    def send(self, bus, data=None):
        bus.emit("trackSectors", SECTORS, T0)
        bus.emit("trackSource", data or self.data, T0)
        bus.emit("trackCorners", CORNERS, T0)

    def meta(self):
        return json.loads((self.event_dir / "trackMetadata.json").read_text())

    async def test_the_three_topics_build_the_files_and_the_replay_waits(self):
        bus, proc = self.processor()
        bus.emit("trackSource", self.data, T0)
        bus.emit("trackSectors", SECTORS, T0)
        self.assertFalse(proc.pending_work)
        self.assertEqual(list(self.event_dir.iterdir()), [])
        bus.emit("trackCorners", CORNERS, T0)
        self.assertTrue(proc.pending_work)
        await proc.wait_pending()
        self.assertFalse(proc.pending_work)
        self.assertTrue((self.event_dir / "trackMap.svg").exists())
        self.assertGreater(len(self.meta()["centreline_points_pdf"]), 1000)
        self.assertEqual(self.states, ["building", "idle", "ready"])

    async def test_a_repeated_message_does_not_build_again_and_a_new_session_reuses_the_files(self):
        bus, proc = self.processor()
        self.send(bus)
        await proc.wait_pending()
        self.send(bus)
        self.assertFalse(proc.pending_work)
        bus, proc = self.processor()
        self.send(bus)
        self.assertFalse(proc.pending_work)
        self.assertEqual(self.fetched, [URL])

    async def test_changed_data_rebuilds_and_keeps_calibration_and_band(self):
        (self.event_dir / "trackMetadata.json").write_text(json.dumps(
            {"calibration": {"scale": 1.0}, "band_m": 12}))
        (self.event_dir / "trackMap.svg").write_text("<svg/>")
        bus, proc = self.processor()
        self.send(bus)
        await proc.wait_pending()
        self.assertEqual((self.meta()["calibration"], self.meta()["band_m"]), ({"scale": 1.0}, 12))
        self.assertNotEqual((self.event_dir / "trackMap.svg").read_text(), "<svg/>")

    async def test_a_failed_download_writes_nothing(self):
        self.failing = True
        bus, proc = self.processor()
        with self.assertLogs(tdp.logger, "ERROR"):
            self.send(bus)
            await proc.wait_pending()
        self.send(bus)
        self.assertEqual(self.fetched, [URL])
        self.assertEqual(list(self.event_dir.iterdir()), [])
        self.assertEqual(self.states, ["building", "failed"])

    async def test_data_that_changes_during_a_build_is_built_afterwards(self):
        bus, proc = self.processor()
        self.send(bus)
        changed = {"corners": [{"label": "7", "xy": at(90), "label_xy": at(90, 170)}]}
        bus.emit("trackCorners", changed, T0)
        await proc.wait_pending()
        self.assertFalse(proc.pending_work)
        self.assertEqual([m["label"] for m in self.meta()["track_markers"] if m["kind"] == "corner_marker"], ["7"])
        self.assertEqual(len(self.fetched), 2)

    def live_processor(self):
        bus, proc = self.processor()
        proc._live = True
        return bus, proc

    def failing_fetch(self, failures):
        def fetched(url, sha, directory):
            self.fetched.append(url)
            if len(self.fetched) <= failures:
                raise fetch.DownloadError("curl failed")
            return Path("x.pdf")

        for patcher in (mock.patch.object(tdp, "fetch_document", fetched),
                        mock.patch.object(tdp, "RETRY_DELAYS_S", (0, 0, 0), create=True)):
            patcher.start()
            self.addCleanup(patcher.stop)

    async def test_a_live_session_retries_a_failed_download(self):
        self.failing_fetch(2)
        bus, proc = self.live_processor()
        self.send(bus)
        await proc.wait_pending()
        self.assertEqual(len(self.fetched), 3)
        self.assertTrue((self.event_dir / "trackMap.svg").exists())
        self.assertEqual(self.states, ["building", "idle", "ready"])

    async def test_the_live_retries_are_bounded(self):
        self.failing_fetch(100)
        bus, proc = self.live_processor()
        with self.assertLogs(tdp.logger, "ERROR"):
            self.send(bus)
            await proc.wait_pending()
        self.send(bus)
        await proc.wait_pending()
        self.assertEqual(len(self.fetched), 4)
        self.assertEqual(self.states, ["building", "failed"])

    async def test_a_replay_does_not_wait_for_retries(self):
        self.failing_fetch(100)
        bus, proc = self.processor()
        with self.assertLogs(tdp.logger, "ERROR"):
            self.send(bus)
            await proc.wait_pending()
        self.assertEqual(len(self.fetched), 1)

    async def test_a_server_fed_by_a_ds_does_not_log_that_it_requested_a_build(self):
        stub = mock.Mock(_session_path=self.event_dir / "Qualifying")
        with mock.patch.object(preprocessor.event_key_service, "event_for_cache_key",
                               return_value={"event_name": "Qatar Grand Prix"}), \
                self.assertNoLogs(preprocessor.logger, "INFO"):
            preprocessor.SessionPreProcessor._start_track_map_build(stub)

    async def test_without_ds_url_the_processor_does_nothing(self):
        self.ds_url = ""
        bus, proc = self.processor()
        self.send(bus)
        self.assertFalse(proc.pending_work)
        self.assertEqual(self.fetched, [])

    async def test_a_server_fed_by_a_ds_never_starts_its_own_build(self):
        with mock.patch.object(main, "get_or_start_track_map_build") as start, \
                mock.patch.object(tracks.document_service, "catalog_entry", return_value={"url": URL}):
            main.request_track_map_build_on_session_open(2026, "Qatar Grand Prix", "Doha_2026-11-29")
            self.assertFalse(tracks._is_buildable(2026, "Qatar Grand Prix", "Doha_2026-11-29"))
        start.assert_not_called()


class Startup(unittest.IsolatedAsyncioTestCase):
    async def run_lifespan(self, ds_url):
        async def idle(*a, **k):
            await asyncio.sleep(3600)

        names = ("live_session_monitor", "session_poll_loop", "schedule_self_heal", "tmp_sweep_task",
                 "track_map_calendar_poll_task", "track_map_fia_poll_task")
        mocks = {n: mock.Mock(side_effect=idle) for n in names}
        patches = [mock.patch.object(main, n, m) for n, m in mocks.items()]
        patches += [mock.patch.object(main, "kill_orphan_ffmpeg"),
                    mock.patch.object(main, "_sweep_tmp_dir", return_value=0),
                    mock.patch.object(main.event_key_service, "sync_registers_at_startup"),
                    mock.patch.object(settings, "fed_by_ds", return_value=bool(ds_url))]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        async with main.lifespan(main.app):
            pass
        return mocks["track_map_calendar_poll_task"].called, mocks["track_map_fia_poll_task"].called

    async def test_track_map_polling_does_not_start_when_fed_by_a_ds(self):
        self.assertEqual(await self.run_lifespan("http://publisher:1995"), (False, False))


if __name__ == "__main__":
    unittest.main()
