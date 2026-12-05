"""I8mihjgv mode mismatch."""
import unittest
from pathlib import Path
from unittest import mock

import app.processing.session as session_module
from app.processing.session import SessionEngine

SESSION_PATH = Path("/nonexistent/i8mihjgv-mode-mismatch-session")
SESSION_NAME = "i8mihjgv-mode-mismatch"


class _FakeConn:
    def __init__(self, edge_ms):
        self.edge_ms = edge_ms

    def execute(self, _sql, *_args):
        return self

    def fetchone(self):
        return (self.edge_ms,)


class _FakeDB:
    def __init__(self, edge_ms, start_iso="2026-09-04T12:00:00+00:00"):
        self._db_path = SESSION_PATH / "session.db"
        self._conn = _FakeConn(edge_ms)
        self._start_iso = start_iso
        self.opened = False

    def open(self):
        self.opened = True

    def get_meta(self, key):
        if key == "start_time":
            return self._start_iso
        return None


def _start_engine_with_active_capture(live_kwarg: bool, edge_ms: int) -> tuple[SessionEngine, _FakeDB]:
    engine = SessionEngine(SESSION_PATH, SESSION_NAME, live=live_kwarg)
    db = _FakeDB(edge_ms)

    with mock.patch.object(session_module, "SessionDatabase", return_value=db), \
            mock.patch.object(session_module.live_capture, "is_capturing_path", return_value=True):
        import asyncio
        asyncio.run(engine.start())

    return engine, db


class CallerSuppliedModeIsReconciledAgainstActualCaptureState(unittest.TestCase):

    def test_live_flag_is_corrected_true_when_capture_is_actually_running(self):
        engine, _db = _start_engine_with_active_capture(live_kwarg=False, edge_ms=1000)

        self.assertTrue(
            engine._live,
            "BUG: a session opened with mode != 'live' "
            "(caller-supplied live=False) while live_capture.is_capturing_path() "
            "reports the session's path as actively capturing must have "
            "self._live corrected to True -- the caller-supplied mode is a "
            "trust boundary, not ground truth, and start() already computes "
            "the ground truth (`capturing`) a few lines below where it's "
            "discarded",
        )

    def test_data_edge_ms_is_not_cached_when_capture_is_actually_running(self):
        engine, db = _start_engine_with_active_capture(live_kwarg=False, edge_ms=1000)

        first = engine._data_edge_ms()
        self.assertEqual(first, 1000)

        db._conn.edge_ms = 5000
        second = engine._data_edge_ms()

        self.assertEqual(
            second, 5000,
            "BUG: _data_edge_ms() returned a frozen/cached "
            f"value ({second}) instead of the DB's current MAX(offset_ms) "
            "(5000) -- a session whose live status was corrected to True "
            "must never hit the non-live caching branch",
        )


class GenuinelyNonLiveSessionsAreUnaffected(unittest.TestCase):

    def test_live_flag_stays_false_when_no_capture_is_actually_running(self):
        engine = SessionEngine(SESSION_PATH, SESSION_NAME, live=False)
        db = _FakeDB(edge_ms=1000)

        with mock.patch.object(session_module, "SessionDatabase", return_value=db), \
                mock.patch.object(session_module.live_capture, "is_capturing_path", return_value=False):
            import asyncio
            asyncio.run(engine.start())

        self.assertFalse(engine._live)


if __name__ == "__main__":
    unittest.main()
