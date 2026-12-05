"""1086 followup folder date."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app import config
from app.services import event_key_service as eks
from tests.test_1086_poller_lifecycle import load_fresh_poller

YEAR = 2026


def _s(session_type, start, location):
    return {"session_type": session_type, "start_utc": start, "end_utc": start, "location": location}


def sao_paulo_event(location="São Paulo", name="São Paulo Grand Prix", race_type="Grand Prix"):
    return {"event_name": name, "year": YEAR, "status": "active", "sessions": [
        _s("FP1", "2026-11-06T14:30:00Z", location),
        _s("FP2", "2026-11-06T18:00:00Z", location),
        _s("FP3", "2026-11-07T14:30:00Z", location),
        _s("Qualifying", "2026-11-07T18:00:00Z", location),
        _s(race_type, "2026-11-08T17:00:00Z", location),
    ]}


def las_vegas_event(race_type="Grand Prix"):
    return {"event_name": "Las Vegas Grand Prix", "year": YEAR, "status": "active", "sessions": [
        _s("FP1", "2026-11-20T00:30:00Z", "Las Vegas"),
        _s("FP2", "2026-11-20T04:00:00Z", "Las Vegas"),
        _s("FP3", "2026-11-21T00:30:00Z", "Las Vegas"),
        _s("Qualifying", "2026-11-21T04:00:00Z", "Las Vegas"),
        _s(race_type, "2026-11-22T06:00:00Z", "Las Vegas"),
    ]}


def sao_paulo_info(session, start_local, path_date, name="Qualifying"):
    return {
        "Meeting": {"Key": 1300, "Name": "São Paulo Grand Prix", "Location": "São Paulo",
                    "Country": {"Key": 12, "Code": "BRA", "Name": "Brazil"},
                    "Circuit": {"Key": 14, "ShortName": "Interlagos"}},
        "ArchiveStatus": {"Status": "Generating"},
        "Key": 9000, "Type": session, "Name": name,
        "StartDate": start_local, "EndDate": start_local, "GmtOffset": "-03:00:00",
        "Path": f"2026/2026-11-08_São_Paulo_Grand_Prix/{path_date}_{name}/",
    }


def las_vegas_info(session, start_local, name=None):
    return {
        "Meeting": {"Key": 1301, "Name": "Las Vegas Grand Prix", "Location": "Las Vegas",
                    "Country": {"Key": 20, "Code": "USA", "Name": "United States"},
                    "Circuit": {"Key": 80, "ShortName": "Las Vegas"}},
        "ArchiveStatus": {"Status": "Generating"},
        "Key": 9100, "Type": session, "Name": name or session,
        "StartDate": start_local, "EndDate": start_local, "GmtOffset": "-08:00:00",
        "Path": "2026/2026-11-21_Las_Vegas_Grand_Prix/2026-11-21_Race/",
    }


class FolderDateBase(unittest.IsolatedAsyncioTestCase):
    events = []

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cache = Path(self.tmp.name) / "cache"
        self.cache.mkdir()
        self.sp = load_fresh_poller()
        for target, name, new in [
            (config, "CACHE_DIR", self.cache),
            (eks, "_load_calendar_store",
             lambda year: {"events": [e for e in type(self).events if e["year"] == year]}),
            (self.sp.live_capture, "start_live", mock.AsyncMock(return_value=("abc12345", True))),
            (self.sp.live_capture, "signalr_state",
             mock.Mock(return_value={"connected": False, "session_live": False})),
            (self.sp, "CONNECT_WAIT_S", 0),
        ]:
            p = mock.patch.object(target, name, new)
            p.start()
            self.addCleanup(p.stop)
        self.start_live = self.sp.live_capture.start_live

    async def record(self, session_info):
        self.sp.clear_active()
        self.start_live.reset_mock()
        with mock.patch.object(self.sp, "probe_archive", mock.AsyncMock(
                return_value={"status": "Generating", "session_info": session_info})):
            await self.sp.check_now()
        self.start_live.assert_awaited_once()
        kwargs = self.start_live.await_args.kwargs
        return kwargs["cache_key"], kwargs["session_name"]

    def assert_on_disk(self, cache_key, session):
        self.assertTrue((self.cache / str(YEAR) / cache_key / session).is_dir(),
                        f"{cache_key}/{session} was not created under the cache root")


class SaoPauloWeekend(FolderDateBase):
    events = [sao_paulo_event()]

    async def test_f4_qualifying_of_7_november_goes_to_the_folder_of_the_race_day(self):
        info = sao_paulo_info("Qualifying", "2026-11-07T15:00:00", "2026-11-07")
        self.assertEqual(await self.record(info), ("Sao-Paulo_2026-11-08", "Qualifying"))
        self.assert_on_disk("Sao-Paulo_2026-11-08", "Qualifying")

    async def test_f4_race_of_8_november_goes_to_the_same_folder(self):
        info = sao_paulo_info("Race", "2026-11-08T14:00:00", "2026-11-08", name="Race")
        self.assertEqual(await self.record(info), ("Sao-Paulo_2026-11-08", "Race"))
        self.assert_on_disk("Sao-Paulo_2026-11-08", "Race")

    async def test_f3_qualifying_then_race_share_one_event_folder_and_no_other_is_created(self):
        await self.record(sao_paulo_info("Qualifying", "2026-11-07T15:00:00", "2026-11-07"))
        await self.record(sao_paulo_info("Race", "2026-11-08T14:00:00", "2026-11-08", name="Race"))
        folders = sorted(p.name for p in (self.cache / str(YEAR)).iterdir() if p.is_dir())
        self.assertEqual(folders, ["Sao-Paulo_2026-11-08"])
        sessions = sorted(p.name for p in (self.cache / str(YEAR) / "Sao-Paulo_2026-11-08").iterdir()
                          if p.is_dir())
        self.assertEqual(sessions, ["Qualifying", "Race"])

    async def test_f3_every_session_of_the_weekend_lands_in_the_one_folder(self):
        starts = {"Practice 1": ("Practice", "2026-11-06T11:30:00", "2026-11-06"),
                  "Practice 2": ("Practice", "2026-11-06T15:00:00", "2026-11-06"),
                  "Practice 3": ("Practice", "2026-11-07T11:30:00", "2026-11-07"),
                  "Qualifying": ("Qualifying", "2026-11-07T15:00:00", "2026-11-07"),
                  "Race": ("Race", "2026-11-08T14:00:00", "2026-11-08")}
        for name, (kind, start, path_date) in starts.items():
            info = sao_paulo_info(kind, start, path_date, name=name)
            key, session = await self.record(info)
            self.assertEqual(key, "Sao-Paulo_2026-11-08", name)
            self.assertEqual(session, name.replace(" ", ""))

    async def test_f3_accents_are_stripped_from_the_folder_name(self):
        key, _ = await self.record(sao_paulo_info("Qualifying", "2026-11-07T15:00:00", "2026-11-07"))
        self.assertTrue(key.isascii(), key)
        self.assertNotIn("ã", key)


class SaoPauloCalendarSpellings(FolderDateBase):
    """Sao paulo calendar spellings."""

    async def check(self, event):
        type(self).events = [event]
        key, _ = await self.record(sao_paulo_info("Qualifying", "2026-11-07T15:00:00", "2026-11-07"))
        self.assertEqual(key, "Sao-Paulo_2026-11-08")

    async def test_f3_calendar_location_without_accent(self):
        await self.check(sao_paulo_event(location="Sao Paulo", name="Sao Paulo Grand Prix"))

    async def test_f3_calendar_event_named_brazilian_grand_prix_matched_by_location(self):
        await self.check(sao_paulo_event(location="São Paulo", name="Brazilian Grand Prix"))

    async def test_f3_calendar_race_session_not_typed_grand_prix_uses_the_last_session(self):
        await self.check(sao_paulo_event(race_type="Race"))

    def tearDown(self):
        type(self).events = []


class LastSessionAfterUtcMidnight(FolderDateBase):
    """Last session after utc midnight."""
    events = [las_vegas_event()]

    async def test_f4_race_resolves_to_the_later_utc_date(self):
        info = las_vegas_info("Race", "2026-11-21T22:00:00", name="Race")
        self.assertEqual(await self.record(info), ("Las-Vegas_2026-11-22", "Race"))
        self.assert_on_disk("Las-Vegas_2026-11-22", "Race")

    async def test_f4_first_practice_resolves_to_the_same_later_utc_date(self):
        info = las_vegas_info("Practice", "2026-11-19T16:30:00", name="Practice1")
        self.assertEqual(await self.record(info), ("Las-Vegas_2026-11-22", "Practice1"))

    async def test_f4_folder_is_not_the_session_path_local_date(self):
        key, _ = await self.record(las_vegas_info("Race", "2026-11-21T22:00:00", name="Race"))
        self.assertNotEqual(key, "Las-Vegas_2026-11-21")
        self.assertNotEqual(key, "Las-Vegas_2026-11-19")


class LastSessionAfterUtcMidnightWithoutGrandPrixType(FolderDateBase):
    events = [las_vegas_event(race_type="Race")]

    async def test_f4_last_session_decides_when_no_session_is_typed_grand_prix(self):
        info = las_vegas_info("Race", "2026-11-21T22:00:00", name="Race")
        self.assertEqual(await self.record(info), ("Las-Vegas_2026-11-22", "Race"))


if __name__ == "__main__":
    unittest.main()
