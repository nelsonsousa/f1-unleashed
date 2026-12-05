import asyncio
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from app import main, settings as settings_store
from app.routers import tracks as tracks_router
from app.services import document_service, event_key_service
from app.services.track_map_validator import ValidationResult

YEAR = 2026
EVENT = "Italian Grand Prix"
CACHE_KEY = "2026-09-06_Monza"
URL = "https://www.fia.com/system/files/decision-document/2026_italian_gp_-_circuit_map.pdf"


def _record(url=URL, seen="2026-09-05T10:00:00+00:00", downloaded="2026-09-05T10:00:05+00:00",
            local_path="/tmp/x.pdf"):
    return {"url": url, "title": "Circuit Map", "seen_utc": seen,
            "downloaded_utc": downloaded, "local_path": local_path, "track_map_page": 2}


class _TmpCacheMixin:
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.cache = Path(self._tmp.name) / "cache"
        self.tmpdir = Path(self._tmp.name) / "tmp"
        self.tmpdir.mkdir()
        for target in (document_service, main):
            p = mock.patch.object(target, "CACHE_DIR", self.cache)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(document_service, "TMP_DIR", self.tmpdir)
        p.start()
        self.addCleanup(p.stop)

    @property
    def catalog_file(self):
        return self.cache / str(YEAR) / "document_catalog.json"


class CatalogLocationAndShapeTest(_TmpCacheMixin, unittest.TestCase):
    def test_catalog_lives_in_the_season_folder_under_the_new_name(self):
        document_service.record_document(YEAR, EVENT, _record(), True)
        self.assertTrue(self.catalog_file.exists())
        self.assertEqual(document_service._catalog_path(YEAR),
                         event_key_service.season_path(self.cache, YEAR) / "document_catalog.json")

    def test_successful_document_records_only_the_agreed_fields(self):
        document_service.record_document(YEAR, EVENT, _record(), True)
        entry = json.loads(self.catalog_file.read_text())["events"][EVENT]
        self.assertEqual(entry, {
            "event_name": EVENT,
            "url": URL,
            "seen_utc": "2026-09-05T10:00:00+00:00",
            "downloaded_utc": "2026-09-05T10:00:05+00:00",
            "track_map": "success",
        })

    def test_failed_generation_is_recorded_with_its_failure(self):
        document_service.record_document(YEAR, EVENT, _record(), False, "RuntimeError: not a pdf")
        entry = document_service.catalog_entry(YEAR, EVENT)
        self.assertEqual(entry["track_map"], "failed")
        self.assertEqual(entry["failure"], "RuntimeError: not a pdf")

    def test_failed_generation_without_detail_still_records_a_failure_text(self):
        document_service.record_document(YEAR, EVENT, _record(), False)
        self.assertTrue(document_service.catalog_entry(YEAR, EVENT)["failure"])

    def test_seen_date_is_kept_when_the_same_document_is_recorded_again(self):
        document_service.record_document(YEAR, EVENT, _record(), False, "boom")
        document_service.record_document(
            YEAR, EVENT, _record(seen="2026-09-06T08:00:00+00:00", downloaded="2026-09-06T08:00:05+00:00"), True)
        entry = document_service.catalog_entry(YEAR, EVENT)
        self.assertEqual(entry["seen_utc"], "2026-09-05T10:00:00+00:00")
        self.assertEqual(entry["downloaded_utc"], "2026-09-06T08:00:05+00:00")
        self.assertEqual(entry["track_map"], "success")
        self.assertNotIn("failure", entry)

    def test_seen_date_resets_when_a_different_document_is_recorded(self):
        document_service.record_document(YEAR, EVENT, _record(), True)
        document_service.record_document(
            YEAR, EVENT, _record(url=URL + "?v=2", seen="2026-09-06T08:00:00+00:00"), True)
        self.assertEqual(document_service.catalog_entry(YEAR, EVENT)["seen_utc"], "2026-09-06T08:00:00+00:00")

    def test_events_are_kept_per_event_and_per_season(self):
        document_service.record_document(YEAR, EVENT, _record(), True)
        document_service.record_document(YEAR, "Dutch Grand Prix", _record(url=URL + "2"), True)
        document_service.record_document(2025, EVENT, _record(url=URL + "3"), True)
        self.assertEqual(sorted(document_service._load_catalog(YEAR)["events"]), ["Dutch Grand Prix", EVENT])
        self.assertEqual(list(document_service._load_catalog(2025)["events"]), [EVENT])

    def test_unknown_event_has_no_catalog_entry(self):
        self.assertIsNone(document_service.catalog_entry(YEAR, EVENT))

    def test_corrupt_catalog_file_reads_as_empty(self):
        self.catalog_file.parent.mkdir(parents=True)
        self.catalog_file.write_text("{not json")
        self.assertEqual(document_service._load_catalog(YEAR), {"events": {}})

    def test_old_root_level_files_are_never_read_or_written(self):
        data_home = Path(self._tmp.name) / "datahome"
        data_home.mkdir()
        (data_home / "track_map_document_catalog.json").write_text(
            json.dumps({"events": {f"{YEAR}|{EVENT}": {"versions": [{"x": 1}]}}}))
        (data_home / "track_map_document_discovery.json").write_text("{}")
        before = {p.name: p.read_text() for p in data_home.iterdir()}
        document_service.record_document(YEAR, EVENT, _record(), True)
        self.assertIsNone(document_service.catalog_entry(2025, EVENT))
        self.assertEqual({p.name: p.read_text() for p in data_home.iterdir()}, before)

    def test_removed_discovery_surface_is_gone(self):
        for name in ("_load_discovery", "_save_discovery", "discover_one_event", "discovered_pending",
                     "should_poll_sync", "sync_event_document", "sync_year", "merge_catalog_event",
                     "_DISCOVERY_FILE"):
            with self.subTest(name=name):
                self.assertFalse(hasattr(document_service, name))
        self.assertFalse(hasattr(main, "document_sync_task"))
        self.assertEqual(document_service._CATALOG_FILE, "document_catalog.json")

    def test_fifteen_minute_sync_setting_is_gone_from_defaults(self):
        defaults = json.loads((Path(main.__file__).parent / "defaults.json").read_text())
        self.assertNotIn("fiaDocumentSyncIntervalSeconds", defaults["scheduler"])
        self.assertNotIn("fiaDocumentSyncIntervalSeconds", settings_store.get("scheduler"))


class _FetchHarness(_TmpCacheMixin):
    def _candidates(self, *names):
        return {"found": True, "event_url": "u", "candidates": [
            {"title": n, "href": f"https://www.fia.com/system/files/decision-document/{n}.pdf",
             "published_utc": "2026-09-05T08:00:00+00:00"} for n in names]}

    def _run(self, found, validations):
        downloads = []

        def fake_fetch(url, dest):
            downloads.append(url)
            Path(dest).write_bytes(b"%PDF-1.4 fake")

        with mock.patch.object(document_service, "find_circuit_map_documents", return_value=found), \
             mock.patch.object(document_service, "_fetch_binary", side_effect=fake_fetch), \
             mock.patch.object(document_service, "validate_track_map_pdf", side_effect=validations):
            return document_service.fetch_event_document(YEAR, EVENT), downloads


class FetchEventDocumentTest(_FetchHarness, unittest.TestCase):
    def test_document_is_downloaded_immediately_and_returned(self):
        record, downloads = self._run(self._candidates("a"), [ValidationResult(ok=True, page=3)])
        self.assertEqual(downloads, ["https://www.fia.com/system/files/decision-document/a.pdf"])
        self.assertEqual(record["url"], downloads[0])
        self.assertEqual(record["track_map_page"], 3)
        self.assertTrue(Path(record["local_path"]).exists())
        self.assertTrue(record["seen_utc"] <= record["downloaded_utc"])
        self.assertEqual(Path(record["local_path"]).parent, self.tmpdir)

    def test_nothing_published_yet_returns_none_without_downloading(self):
        record, downloads = self._run({"found": False, "reason": "none"}, [])
        self.assertIsNone(record)
        self.assertEqual(downloads, [])

    def test_rejected_candidate_is_deleted_and_the_next_one_is_tried(self):
        record, downloads = self._run(
            self._candidates("old", "new"),
            [ValidationResult(ok=False, reason="wrong_event", detail="x"), ValidationResult(ok=True, page=1)])
        self.assertEqual(len(downloads), 2)
        self.assertTrue(record["url"].endswith("/new.pdf"))
        self.assertFalse((self.tmpdir / "fia_doc_2026_Italian_Grand_Prix_old.pdf").exists())

    def test_every_candidate_rejected_returns_none_and_leaves_no_file(self):
        record, _downloads = self._run(
            self._candidates("old"), [ValidationResult(ok=False, reason="wrong_event", detail="x")])
        self.assertIsNone(record)
        self.assertEqual(list(self.tmpdir.iterdir()), [])

    def test_validation_receives_only_the_downloaded_file_and_ignores_the_calendar(self):
        with mock.patch.object(document_service, "_load_calendar_store",
                               side_effect=AssertionError("calendar must not be read")), \
             mock.patch.object(document_service, "find_circuit_map_documents",
                              return_value=self._candidates("a")), \
             mock.patch.object(document_service, "_fetch_binary",
                              side_effect=lambda url, dest: Path(dest).write_bytes(b"%PDF-1.4 fake")), \
             mock.patch.object(document_service, "validate_track_map_pdf",
                              return_value=ValidationResult(ok=True, page=5)) as validate:
            record = document_service.fetch_event_document(YEAR, EVENT)
        self.assertEqual(record["track_map_page"], 5)
        validate.assert_called_once_with(Path(record["local_path"]))


class RejectedAtValidationIsRecordedTest(_FetchHarness, unittest.TestCase):
    def test_every_candidate_rejected_is_recorded_as_a_failure_with_the_card_fields_only(self):
        record, downloads = self._run(
            self._candidates("old"), [ValidationResult(ok=False, reason="wrong_event", detail="Dutch")])
        self.assertIsNone(record)
        entry = document_service.catalog_entry(YEAR, EVENT)
        self.assertEqual(set(entry), {"event_name", "url", "seen_utc", "downloaded_utc", "track_map",
                                      "failure", "failure_kind"})
        self.assertEqual(entry["track_map"], "failed")
        self.assertEqual(entry["failure_kind"], "rejected")
        self.assertEqual(entry["url"], downloads[0])
        self.assertIn("wrong_event", entry["failure"])
        self.assertIn("Dutch", entry["failure"])

    def test_the_newest_rejected_candidate_is_the_one_recorded_and_all_reasons_are_kept(self):
        _record_none, downloads = self._run(
            self._candidates("new", "old"),
            [ValidationResult(ok=False, reason="wrong_year", detail="2025"),
             ValidationResult(ok=False, reason="wrong_track", detail="Spa")])
        entry = document_service.catalog_entry(YEAR, EVENT)
        self.assertEqual(entry["url"], downloads[0])
        self.assertIn("wrong_year", entry["failure"])
        self.assertIn("wrong_track", entry["failure"])

    def test_a_later_valid_candidate_replaces_the_recorded_rejection_on_success(self):
        self._run(self._candidates("old"), [ValidationResult(ok=False, reason="wrong_event", detail="x")])
        record, _downloads = self._run(self._candidates("new"), [ValidationResult(ok=True, page=2)])
        document_service.record_document(YEAR, EVENT, record, True)
        self.assertEqual(document_service.catalog_entry(YEAR, EVENT)["track_map"], "success")

    def test_a_rejection_never_overwrites_a_recorded_success(self):
        document_service.record_document(YEAR, EVENT, _record(), True)
        self._run(self._candidates("other"), [ValidationResult(ok=False, reason="wrong_event", detail="x")])
        entry = document_service.catalog_entry(YEAR, EVENT)
        self.assertEqual((entry["track_map"], entry["url"]), ("success", URL))

    def test_nothing_published_records_nothing(self):
        self._run({"found": False, "reason": "none"}, [])
        self.assertFalse(self.catalog_file.exists())


class FetchReuseOnRetryTest(_FetchHarness, unittest.TestCase):
    def _url(self, name):
        return f"https://www.fia.com/system/files/decision-document/{name}.pdf"

    def _catalogued_with_pdf(self, name, pdf=True):
        path = document_service._local_pdf_path(YEAR, EVENT, self._url(name))
        if pdf:
            path.write_bytes(b"%PDF-1.4 fake")
        document_service.record_document(YEAR, EVENT, _record(url=self._url(name), local_path=str(path)),
                                         False, "boom")
        return path

    def test_newest_valid_document_with_the_catalogued_url_reuses_the_local_pdf(self):
        path = self._catalogued_with_pdf("a")
        record, downloads = self._run(self._candidates("a"), [ValidationResult(ok=True, page=4)])
        self.assertEqual(downloads, [])
        self.assertEqual(record["local_path"], str(path))
        self.assertEqual(record["track_map_page"], 4)
        self.assertEqual(record["url"], self._url("a"))
        self.assertEqual(record["seen_utc"], "2026-09-05T10:00:00+00:00")
        self.assertEqual(record["downloaded_utc"], "2026-09-05T10:00:05+00:00")

    def test_the_fia_document_list_is_always_asked(self):
        self._catalogued_with_pdf("a")
        found = self._candidates("a")
        with mock.patch.object(document_service, "find_circuit_map_documents", return_value=found) as find, \
             mock.patch.object(document_service, "_fetch_binary"), \
             mock.patch.object(document_service, "validate_track_map_pdf",
                               return_value=ValidationResult(ok=True, page=1)):
            document_service.fetch_event_document(YEAR, EVENT)
        find.assert_called_once_with(YEAR, EVENT)

    def test_a_newer_document_than_the_catalogued_one_is_downloaded(self):
        self._catalogued_with_pdf("a")
        record, downloads = self._run(self._candidates("b", "a"), [ValidationResult(ok=True, page=2)])
        self.assertEqual(downloads, [self._url("b")])
        self.assertEqual(record["url"], self._url("b"))

    def test_a_newer_rejected_document_does_not_stop_the_catalogued_one_being_reused(self):
        path = self._catalogued_with_pdf("a")
        record, downloads = self._run(
            self._candidates("b", "a"),
            [ValidationResult(ok=False, reason="wrong_event", detail="x"), ValidationResult(ok=True, page=2)])
        self.assertEqual(downloads, [self._url("b")])
        self.assertEqual(record["local_path"], str(path))

    def test_catalogued_url_whose_pdf_is_gone_is_downloaded_again(self):
        self._catalogued_with_pdf("a", pdf=False)
        record, downloads = self._run(self._candidates("a"), [ValidationResult(ok=True, page=2)])
        self.assertEqual(downloads, [self._url("a")])
        self.assertTrue(Path(record["local_path"]).exists())

    def test_catalogued_pdf_that_no_longer_validates_is_downloaded_again(self):
        self._catalogued_with_pdf("a")
        record, downloads = self._run(
            self._candidates("a"),
            [ValidationResult(ok=False, reason="wrong_event", detail="x"), ValidationResult(ok=True, page=3)])
        self.assertEqual(downloads, [self._url("a")])
        self.assertEqual(record["track_map_page"], 3)

    def test_other_catalogued_url_with_a_pdf_on_disk_is_not_reused_for_a_different_url(self):
        self._catalogued_with_pdf("a")
        record, downloads = self._run(self._candidates("c"), [ValidationResult(ok=True, page=2)])
        self.assertEqual(downloads, [self._url("c")])

    def test_nothing_published_any_more_returns_none_even_with_a_local_pdf(self):
        self._catalogued_with_pdf("a")
        record, downloads = self._run({"found": False, "reason": "none"}, [])
        self.assertIsNone(record)
        self.assertEqual(downloads, [])


class RunTrackMapBuildTest(_TmpCacheMixin, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        _TmpCacheMixin.setUp(self)
        p = mock.patch.object(event_key_service, "resolve_event",
                              return_value={"cache_key": CACHE_KEY, "round_key": "14", "location": "Monza"})
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(event_key_service, "ensure_event_folder",
                              side_effect=lambda *a, **k: {"cache_key": CACHE_KEY, "location": "Monza",
                                                           "event_name": EVENT, "folder": self._event_dir()})
        p.start()
        self.addCleanup(p.stop)

    def _event_dir(self):
        return self.cache / str(YEAR) / CACHE_KEY

    def _fake_build(self, event_dir_arg_index=5):
        def build(year, event_name, pdf_path, page, event_dir, location=None):
            event_dir.mkdir(parents=True, exist_ok=True)
            (event_dir / "trackMap.svg").write_text("<svg/>")
            (event_dir / "trackMetadata.json").write_text("{}")
        return build

    async def test_no_document_yet_records_nothing(self):
        with mock.patch.object(document_service, "fetch_event_document", return_value=None):
            outcome = await main._run_track_map_build(YEAR, EVENT)
        self.assertEqual(outcome, "no_document")
        self.assertFalse(self.catalog_file.exists())

    async def test_document_found_downloaded_built_and_recorded_in_one_event(self):
        record = _record()
        with mock.patch.object(document_service, "fetch_event_document", return_value=record) as fetch, \
             mock.patch.object(main, "_build_track_map_sync", side_effect=self._fake_build()) as build:
            outcome = await main._run_track_map_build(YEAR, EVENT)
        self.assertEqual(outcome, "built")
        fetch.assert_called_once_with(YEAR, EVENT)
        self.assertEqual(build.call_args.args[2], record["local_path"])
        entry = document_service.catalog_entry(YEAR, EVENT)
        self.assertEqual((entry["url"], entry["track_map"]), (URL, "success"))
        self.assertEqual(entry["seen_utc"], record["seen_utc"])
        self.assertEqual(entry["downloaded_utc"], record["downloaded_utc"])

    async def test_invalid_pdf_breaks_generation_and_the_failure_is_recorded(self):
        bad_pdf = self.tmpdir / "bad.pdf"
        bad_pdf.write_bytes(b"this is not a pdf")
        with mock.patch.object(document_service, "fetch_event_document",
                               return_value=_record(local_path=str(bad_pdf))):
            with self.assertRaises(RuntimeError):
                await main._run_track_map_build(YEAR, EVENT)
        entry = document_service.catalog_entry(YEAR, EVENT)
        self.assertEqual(entry["track_map"], "failed")
        self.assertIn("RuntimeError", entry["failure"])
        self.assertEqual(entry["url"], URL)
        self.assertFalse((self._event_dir() / "trackMap.svg").exists())

    async def test_build_that_writes_no_files_is_recorded_as_failed(self):
        with mock.patch.object(document_service, "fetch_event_document", return_value=_record()), \
             mock.patch.object(main, "_build_track_map_sync"):
            outcome = await main._run_track_map_build(YEAR, EVENT)
        self.assertEqual(outcome, "build_failed")
        entry = document_service.catalog_entry(YEAR, EVENT)
        self.assertEqual(entry["track_map"], "failed")
        self.assertIn("not written", entry["failure"])

    async def test_event_missing_from_calendar_is_recorded_as_failed(self):
        with mock.patch.object(document_service, "fetch_event_document", return_value=_record()), \
             mock.patch.object(event_key_service, "resolve_event", return_value=None), \
             mock.patch.object(event_key_service, "ensure_event_folder", return_value=None):
            outcome = await main._run_track_map_build(YEAR, EVENT)
        self.assertEqual(outcome, "build_failed")
        self.assertEqual(document_service.catalog_entry(YEAR, EVENT)["track_map"], "failed")

    async def test_retry_asks_the_fia_then_reuses_the_pdf_when_the_newest_document_is_the_same(self):
        pdf = document_service._local_pdf_path(YEAR, EVENT, URL)
        pdf.write_bytes(b"%PDF-1.4 fake")
        document_service.record_document(YEAR, EVENT, _record(local_path=str(pdf)), False, "boom")
        found = {"found": True, "event_url": "u", "candidates": [
            {"title": "Circuit Map", "href": URL, "published_utc": "2026-09-05T08:00:00+00:00"}]}
        with mock.patch.object(document_service, "_validate_document",
                               return_value=ValidationResult(ok=True, page=2)), \
             mock.patch.object(document_service, "_fetch_binary") as download, \
             mock.patch.object(document_service, "find_circuit_map_documents", return_value=found) as find, \
             mock.patch.object(main, "_build_track_map_sync", side_effect=self._fake_build()) as build:
            outcome = await main._run_track_map_build(YEAR, EVENT)
        self.assertEqual(outcome, "built")
        download.assert_not_called()
        find.assert_called_once_with(YEAR, EVENT)
        self.assertEqual(build.call_args.args[2], str(pdf))
        entry = document_service.catalog_entry(YEAR, EVENT)
        self.assertEqual(entry["track_map"], "success")
        self.assertEqual(entry["downloaded_utc"], "2026-09-05T10:00:05+00:00")

    async def test_retry_downloads_again_when_the_pdf_is_gone(self):
        document_service.record_document(YEAR, EVENT, _record(), False, "boom")
        with mock.patch.object(document_service, "fetch_event_document", return_value=_record()) as fetch, \
             mock.patch.object(main, "_build_track_map_sync", side_effect=self._fake_build()):
            outcome = await main._run_track_map_build(YEAR, EVENT)
        self.assertEqual(outcome, "built")
        fetch.assert_called_once_with(YEAR, EVENT)

    async def test_started_build_goes_through_the_single_event_and_announces_the_map(self):
        with mock.patch.object(document_service, "fetch_event_document", return_value=_record()), \
             mock.patch.object(main, "_build_track_map_sync", side_effect=self._fake_build()), \
             mock.patch.object(main, "_emit_track_map_ready", new=mock.AsyncMock()) as emit:
            outcome = await main.get_or_start_track_map_build(YEAR, EVENT, CACHE_KEY)
        self.assertEqual(outcome, "built")
        emit.assert_awaited_once_with(YEAR, CACHE_KEY)


class EnsureTrackMapOnDemandTest(_TmpCacheMixin, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        _TmpCacheMixin.setUp(self)
        main._track_map_on_demand_attempted.clear()
        self.addCleanup(main._track_map_on_demand_attempted.clear)

    async def test_existing_map_is_announced_and_nothing_is_started(self):
        event_dir = self.cache / str(YEAR) / CACHE_KEY
        event_dir.mkdir(parents=True)
        (event_dir / "trackMap.svg").write_text("<svg/>")
        (event_dir / "trackMetadata.json").write_text("{}")
        with mock.patch.object(main, "_emit_track_map_ready", new=mock.AsyncMock()) as emit, \
             mock.patch.object(main, "get_or_start_track_map_build") as start:
            await main._ensure_track_map_on_demand(YEAR, EVENT, CACHE_KEY)
        emit.assert_awaited_once_with(YEAR, CACHE_KEY)
        start.assert_not_called()

    async def test_missing_map_starts_the_single_event_once_within_the_cooldown(self):
        with mock.patch.object(main, "get_or_start_track_map_build") as start:
            await main._ensure_track_map_on_demand(YEAR, EVENT, CACHE_KEY)
            await main._ensure_track_map_on_demand(YEAR, EVENT, CACHE_KEY)
        start.assert_called_once_with(YEAR, EVENT, CACHE_KEY)

    async def test_missing_map_is_retried_after_the_cooldown(self):
        stale = datetime.now(timezone.utc) - main.TRACK_MAP_ON_DEMAND_COOLDOWN - timedelta(seconds=1)
        main._track_map_on_demand_attempted[f"{YEAR}|{CACHE_KEY}"] = stale
        with mock.patch.object(main, "get_or_start_track_map_build") as start:
            await main._ensure_track_map_on_demand(YEAR, EVENT, CACHE_KEY)
        start.assert_called_once_with(YEAR, EVENT, CACHE_KEY)


class BuildableTest(_TmpCacheMixin, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        _TmpCacheMixin.setUp(self)
        main._track_map_builds.clear()
        self.addCleanup(main._track_map_builds.clear)

    def test_event_with_a_catalogued_document_is_buildable(self):
        document_service.record_document(YEAR, EVENT, _record(), False, "boom")
        self.assertTrue(tracks_router._is_buildable(YEAR, EVENT, CACHE_KEY))

    def test_event_with_no_document_and_no_build_is_not_buildable(self):
        self.assertFalse(tracks_router._is_buildable(YEAR, EVENT, CACHE_KEY))
        self.assertFalse(tracks_router._is_buildable(YEAR, EVENT))

    async def test_event_with_a_build_in_flight_is_buildable(self):
        gate = asyncio.Event()
        task = asyncio.create_task(gate.wait())
        main._track_map_builds[f"{YEAR}|{CACHE_KEY}"] = task
        try:
            self.assertTrue(tracks_router._is_buildable(YEAR, EVENT, CACHE_KEY))
        finally:
            gate.set()
            await task

    async def test_finished_build_without_a_document_is_not_buildable(self):
        task = asyncio.create_task(asyncio.sleep(0))
        await task
        main._track_map_builds[f"{YEAR}|{CACHE_KEY}"] = task
        self.assertFalse(tracks_router._is_buildable(YEAR, EVENT, CACHE_KEY))


class TrackRoutesUseCatalogTest(_TmpCacheMixin, unittest.TestCase):
    def setUp(self):
        _TmpCacheMixin.setUp(self)
        main._track_map_builds.clear()
        self.addCleanup(main._track_map_builds.clear)
        p = mock.patch.object(tracks_router, "CACHE_DIR", self.cache)
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(tracks_router, "_resolve_event_name", return_value=EVENT)
        p.start()
        self.addCleanup(p.stop)
        self.client = TestClient(main.app)

    def test_map_not_built_and_no_document_is_not_buildable(self):
        r = self.client.get(f"/api/v1/tracks/{YEAR}/{CACHE_KEY}/map")
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.json()["buildable"], False)

    def test_map_not_built_but_document_catalogued_is_buildable(self):
        document_service.record_document(YEAR, EVENT, _record(), False, "boom")
        r = self.client.get(f"/api/v1/tracks/{YEAR}/{CACHE_KEY}/map")
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.json(), {"detail": "not built", "buildable": True})

    def test_map_is_served_from_the_event_folder_once_built(self):
        event_dir = self.cache / str(YEAR) / CACHE_KEY
        event_dir.mkdir(parents=True)
        (event_dir / "trackMap.svg").write_text("<svg/>")
        r = self.client.get(f"/api/v1/tracks/{YEAR}/{CACHE_KEY}/map")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.text, "<svg/>")

    def test_build_request_without_any_document_is_refused(self):
        r = self.client.post(f"/api/v1/tracks/{YEAR}/{CACHE_KEY}/build")
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.json()["buildable"], False)

    def test_cache_key_with_path_separator_is_rejected(self):
        r = self.client.get(f"/api/v1/tracks/{YEAR}/..%2Fx/map")
        self.assertIn(r.status_code, (400, 404))


if __name__ == "__main__":
    unittest.main()
