import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from app.processing.database import SessionDatabase
from app.processing.preprocessor import SessionPreProcessor

T0 = datetime(2026, 7, 18, 10, 0, 10)
DRIVERS = {"44": {"Tla": "HAM", "TeamName": "Ferrari", "TeamColour": "ED1131", "LastName": "Hamilton"}}


def _env(topic: str, seconds: float, data) -> str:
    dt = (T0 + timedelta(seconds=seconds)).isoformat() + "Z"
    return json.dumps({"Type": topic, "DateTime": dt, "Json": data})


class DriverListInOpeningRestore(unittest.IsolatedAsyncioTestCase):

    async def test_restore_at_zero_has_driver_list_when_baseline_is_ready(self):
        root = Path(tempfile.mkdtemp())
        sess = root / "2026" / "1290_Test" / "11330_Qualifying"
        sess.mkdir(parents=True)
        lines = [
            _env("DriverList", 0, DRIVERS),
            _env("ExtrapolatedClock", 0, {"Utc": (T0 - timedelta(seconds=3)).isoformat() + "Z",
                                          "Remaining": "01:00:00"}),
            _env("SessionInfo", 0, {"Key": 11330, "Type": "Qualifying", "Name": "Qualifying"}),
        ]
        lines += [_env("Heartbeat", i, {"n": i}) for i in range(1, 30)]
        (sess / "live.jsonl").write_text("\n".join(lines) + "\n")
        with mock.patch("app.processing.database.transient_db_path",
                        return_value=root / "session.db"):
            p = SessionPreProcessor(sess, "Qualifying")
        restores = []

        try:
            await p.run(on_baseline_ready=lambda: restores.append(p._db.get_state_at(0)))
            self.assertEqual(len(restores), 1)
            self.assertIn("driverList", restores[0])
            self.assertEqual(restores[0]["driverList"]["data"]["44"]["tla"], "HAM")
        finally:
            p._db.close()


class BaselineDoesNotWaitForeverForARoster(unittest.IsolatedAsyncioTestCase):

    async def test_baseline_fires_during_the_build_when_there_is_no_driver_list(self):
        root = Path(tempfile.mkdtemp())
        sess = root / "2026" / "1290_Test" / "11330_Qualifying"
        sess.mkdir(parents=True)
        lines = [_env("SessionInfo", 0, {"Key": 11330, "Type": "Qualifying", "Name": "Qualifying"})]
        lines += [_env("Heartbeat", i, {"n": i}) for i in range(1, 120)]
        (sess / "live.jsonl").write_text("\n".join(lines) + "\n")
        with mock.patch("app.processing.database.transient_db_path",
                        return_value=root / "session.db"):
            p = SessionPreProcessor(sess, "Qualifying")
        counts = []

        try:
            await p.run(on_baseline_ready=lambda: counts.append(p._message_count))
            self.assertEqual(len(counts), 1)
            self.assertLess(counts[0], p._message_count)
        finally:
            p._db.close()


class RosterRestoredBeforeItsOffset(unittest.TestCase):

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.db = SessionDatabase(self.dir, db_path=self.dir / "r.db")
        self.db.open()
        self.db.save_messages([
            (5000, "driverList", json.dumps({"44": {"tla": "HAM"}})),
            (9000, "driverList", json.dumps({"44": {"tla": "LEC"}})),
            (5000, "trackStatus", json.dumps({"status": "1"})),
        ])

    def tearDown(self):
        self.db.close()

    def test_restore_before_first_roster_row_returns_the_first_roster(self):
        state = self.db.get_state_at(0)
        self.assertEqual(state["driverList"]["data"], {"44": {"tla": "HAM"}})
        self.assertNotIn("trackStatus", state)

    def test_restore_after_roster_rows_returns_the_latest_at_or_before(self):
        self.assertEqual(self.db.get_state_at(6000)["driverList"]["data"], {"44": {"tla": "HAM"}})
        self.assertEqual(self.db.get_state_at(9000)["driverList"]["data"], {"44": {"tla": "LEC"}})


if __name__ == "__main__":
    unittest.main()
