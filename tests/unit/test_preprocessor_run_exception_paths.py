import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.processing.preprocessor import SessionPreProcessor


def _make_session(root: Path) -> Path:
    sess = root / "2026" / "1290_Test" / "11330_Qualifying"
    sess.mkdir(parents=True)
    (sess / "live.jsonl").write_text("")
    return sess


def _env(topic: str, dt: str, data) -> str:
    return json.dumps({"Type": topic, "DateTime": dt, "Json": data})


class RunExceptionPaths(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.sess = _make_session(self.root)

    def _proc(self) -> SessionPreProcessor:
        with mock.patch("app.processing.database.transient_db_path",
                        return_value=self.root / "session.db"):
            return SessionPreProcessor(self.sess, "Qualifying")

    async def test_cancelled_error_is_logged_and_reraised(self):
        p = self._proc()
        try:
            async def _boom(*a, **kw):
                raise asyncio.CancelledError()
                yield

            with mock.patch("app.processing.preprocessor.read_jsonl", _boom):
                with self.assertLogs("app.processing.preprocessor", level="INFO") as log:
                    with self.assertRaises(asyncio.CancelledError):
                        await p.run()
                self.assertTrue(any("cancelled" in m.lower() for m in log.output))
        finally:
            p._db.close()

    async def test_generic_exception_is_caught_surfaced_and_reraised(self):
        p = self._proc()
        try:
            async def _boom(*a, **kw):
                raise RuntimeError("kaboom")
                yield

            with mock.patch("app.processing.preprocessor.read_jsonl", _boom):
                with self.assertRaises(RuntimeError):
                    await p.run()
            self.assertTrue(p.failed)
            self.assertEqual(p._db.get_meta("status"), "error")
        finally:
            p._db.close()


if __name__ == "__main__":
    unittest.main()
