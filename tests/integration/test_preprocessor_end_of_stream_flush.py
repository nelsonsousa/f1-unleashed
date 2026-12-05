"""Preprocessor end of stream flush."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.processing.preprocessor import SessionPreProcessor
from app.processing.stream_normalizer import StreamNormalizer, NormalizedMessage
from datetime import datetime, timezone


class FlushIsCalledBeforeFinalizeSession_AssumedInterface(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.sess = self.root / "2026" / "1290_Test" / "11330_Practice"
        self.sess.mkdir(parents=True)
        si = {"Key": 11330, "Type": "Practice", "Name": "Practice 1"}
        lines = [
            json.dumps({"Type": "SessionInfo", "DateTime": "2026-07-18T10:00:00.000Z", "Json": si}),
            json.dumps({"Type": "Heartbeat", "DateTime": "2026-07-18T10:00:01.000Z", "Json": {}}),
        ]
        (self.sess / "live.jsonl").write_text("\n".join(lines) + "\n")

    async def test_normalizer_flush_is_invoked_before_finalize_session_RED_GATE(self):
        call_order = []

        def _flush_side_effect(self_norm):
            call_order.append("flush")
            return []

        with mock.patch("app.processing.database.transient_db_path",
                        return_value=self.root / "session.db"):
            p = SessionPreProcessor(self.sess, "Practice")
        try:
            with mock.patch.object(StreamNormalizer, "flush",
                                    side_effect=_flush_side_effect, autospec=True):
                await p.run()

            self.assertIn(
                "flush", call_order,
                "preprocessor.py's main loop never calls StreamNormalizer.flush() "
                "(assumed interface) — AC-3's end-of-stream flush, hooked to "
                "async-iterator exhaustion, has not been implemented yet",
            )
            if "flush" in call_order and "finalize_session" in call_order:
                self.assertLess(
                    call_order.index("flush"), call_order.index("finalize_session"),
                    "flush() must run BEFORE finalize_session — finalize_session "
                    "closes the open lap using whatever is in drv.samples at "
                    "that moment (file-impact-map.md §1 AC-3)",
                )
        finally:
            p._db.close()


if __name__ == "__main__":
    unittest.main()
