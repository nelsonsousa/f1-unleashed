import json
import logging
import os
import time
from pathlib import Path
from unittest import mock

from app.services import event_key_service as eks
from tests.unit.test_816_cache_register import RegisterTestBase, YEAR, _baku


class BackfillSkipsNonSessionFolders(RegisterTestBase):
    def test_dot_folders_are_not_sessions(self):
        self.mkfolder("Zandvoort_2026-08-23", "Practice1", "Race", ".claude", ".pre-reharvest-backup-2026-08-23")
        reg = eks.refresh_register(self.root, YEAR)
        self.assertEqual(sorted(reg["events"]["Zandvoort_2026-08-23"]["sessions"]), ["Practice1", "Race"])

    def test_unknown_plain_folders_are_not_sessions(self):
        self.mkfolder("Zandvoort_2026-08-23", "Practice1", "scratch", "backup")
        reg = eks.refresh_register(self.root, YEAR)
        self.assertEqual(sorted(reg["events"]["Zandvoort_2026-08-23"]["sessions"]), ["Practice1"])

    def test_refresh_removes_previously_recorded_bogus_sessions_but_keeps_real_ones(self):
        self.mkfolder("Zandvoort_2026-08-23", "Practice1", "Race", ".claude")
        reg = eks.load_register(self.root, YEAR)
        eks.record_event(reg, "Zandvoort_2026-08-23")
        reg["events"]["Zandvoort_2026-08-23"]["sessions"][".claude"] = {"names": [".claude"], "folder_present": True}
        reg["events"]["Zandvoort_2026-08-23"]["sessions"]["Qualifying"] = {"names": ["Qualifying"], "folder_present": True}
        eks.save_register(self.root, YEAR, reg)
        after = eks.refresh_register(self.root, YEAR)
        sessions = after["events"]["Zandvoort_2026-08-23"]["sessions"]
        self.assertNotIn(".claude", sessions)
        self.assertIn("Qualifying", sessions)
        self.assertFalse(sessions["Qualifying"]["folder_present"])


class BackfillMarksGoneFolders(RegisterTestBase):
    def test_entry_whose_folder_is_gone_is_kept_and_flagged(self):
        folder = self.mkfolder("Baku_2026-09-26", "Practice1", "Race")
        eks.refresh_register(self.root, YEAR)
        for child in folder.iterdir():
            child.rmdir()
        folder.rmdir()
        after = eks.refresh_register(self.root, YEAR)
        entry = after["events"]["Baku_2026-09-26"]
        self.assertIs(entry["folder_present"], False)
        self.assertFalse(entry["sessions"]["Race"]["folder_present"])

    def test_present_entry_carries_no_folder_present_key(self):
        self.mkfolder("Baku_2026-09-26", "Race")
        after = eks.refresh_register(self.root, YEAR)
        self.assertNotIn("folder_present", after["events"]["Baku_2026-09-26"])


class StartupSync(RegisterTestBase):
    def reg_file(self, year=YEAR):
        return eks.register_path(self.root, year)

    def test_missing_register_is_built(self):
        self.mkfolder("Baku_2026-09-26", "Race")
        eks.sync_registers_at_startup(self.root)
        self.assertIn("Baku_2026-09-26", json.loads(self.reg_file().read_text())["events"])

    def test_folder_without_entry_is_added(self):
        self.mkfolder("Baku_2026-09-26", "Race")
        eks.sync_registers_at_startup(self.root)
        self.mkfolder("Monza_2026-09-06", "Race")
        eks.sync_registers_at_startup(self.root)
        self.assertEqual(sorted(json.loads(self.reg_file().read_text())["events"]),
                         ["Baku_2026-09-26", "Monza_2026-09-06"])

    def test_corrupt_register_is_rebuilt(self):
        self.mkfolder("Baku_2026-09-26", "Race")
        self.reg_file().write_text("{not json")
        eks.sync_registers_at_startup(self.root)
        self.assertIn("Baku_2026-09-26", json.loads(self.reg_file().read_text())["events"])

    def test_entry_without_folder_is_kept_and_flagged(self):
        self.mkfolder("Baku_2026-09-26", "Race")
        eks.sync_registers_at_startup(self.root)
        self.mkfolder("Monza_2026-09-06", "Race")
        eks.sync_registers_at_startup(self.root)
        (self.root / str(YEAR) / "Baku_2026-09-26" / "Race").rmdir()
        (self.root / str(YEAR) / "Baku_2026-09-26").rmdir()
        eks.sync_registers_at_startup(self.root)
        entry = json.loads(self.reg_file().read_text())["events"]["Baku_2026-09-26"]
        self.assertIs(entry["folder_present"], False)

    def test_second_startup_writes_nothing(self):
        self.events = [_baku()]
        self.mkfolder("Baku_2026-09-26", "Practice1", "Race", ".claude")
        self.mkfolder("2026-08-23_Zandvoort", "Race")
        eks.sync_registers_at_startup(self.root)
        before_bytes, before_mtime = self.reg_file().read_bytes(), self.reg_file().stat().st_mtime_ns
        time.sleep(0.02)
        eks.sync_registers_at_startup(self.root)
        self.assertEqual(self.reg_file().read_bytes(), before_bytes)
        self.assertEqual(self.reg_file().stat().st_mtime_ns, before_mtime)

    def test_season_without_dated_folders_gets_no_register(self):
        (self.root / "2025" / "0_Testing").mkdir(parents=True)
        (self.root / "2025" / "schedule.json").write_text("{}")
        (self.root / "notes").mkdir()
        eks.sync_registers_at_startup(self.root)
        self.assertFalse(eks.register_path(self.root, 2025).exists())
        self.assertFalse((self.root / "notes" / eks.REGISTER_FILE).exists())

    def test_non_year_directories_are_ignored(self):
        self.mkfolder("Baku_2026-09-26", "Race", year="backup")
        eks.sync_registers_at_startup(self.root)
        self.assertFalse((self.root / "backup" / eks.REGISTER_FILE).exists())

    def test_missing_cache_root_is_harmless(self):
        eks.sync_registers_at_startup(self.root / "absent")

    def test_one_failing_season_is_logged_and_does_not_stop_the_others(self):
        self.mkfolder("Baku_2026-09-26", "Race", year=2025)
        self.mkfolder("Monza_2026-09-06", "Race", year=2026)
        real = eks.refresh_register

        def flaky(root, year, events=None):
            if int(year) == 2025:
                raise OSError("disk says no")
            return real(root, year, events=events)

        with mock.patch.object(eks, "refresh_register", side_effect=flaky), \
                self.assertLogs(eks.logger, level=logging.ERROR) as logs:
            eks.sync_registers_at_startup(self.root)
        self.assertTrue(any("2025" in line for line in logs.output))
        self.assertTrue(eks.register_path(self.root, 2026).exists())

    def test_uses_config_cache_dir_by_default(self):
        self.mkfolder("Baku_2026-09-26", "Race")
        with mock.patch("app.config.CACHE_DIR", self.root):
            eks.sync_registers_at_startup()
        self.assertTrue(self.reg_file().exists())

    def test_no_network(self):
        self.mkfolder("Baku_2026-09-26", "Race")
        import socket
        with mock.patch.object(socket.socket, "connect", side_effect=AssertionError("network")):
            eks.sync_registers_at_startup(self.root)


class LifespanWiring(RegisterTestBase):
    def test_lifespan_runs_the_sync_once(self):
        import asyncio
        from app import main
        with mock.patch.object(main.event_key_service, "sync_registers_at_startup") as sync, \
                mock.patch.object(main, "kill_orphan_ffmpeg"), \
                mock.patch.object(main, "_sweep_tmp_dir", return_value=0), \
                mock.patch.object(main, "live_session_monitor", new=mock.AsyncMock()), \
                mock.patch.object(main, "schedule_self_heal", new=mock.AsyncMock()), \
                mock.patch.object(main, "track_map_calendar_poll_task", new=mock.AsyncMock()), \
                mock.patch.object(main, "track_map_fia_poll_task", new=mock.AsyncMock()), \
                mock.patch.object(main, "tmp_sweep_task", new=mock.AsyncMock()):
            async def run():
                async with main.lifespan(main.app):
                    pass
            asyncio.run(run())
        sync.assert_called_once_with()
