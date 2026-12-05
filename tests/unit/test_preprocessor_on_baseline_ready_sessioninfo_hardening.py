import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.processing.preprocessor import SessionPreProcessor


def _env(topic: str, dt: str, data) -> str:
    return json.dumps({"Type": topic, "DateTime": dt, "Json": data})


class _Harness(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.sess = self.root / "2026" / "1290_Test" / "11330_Qualifying"
        self.sess.mkdir(parents=True)

    def _write_lines(self, lines: list[str]) -> None:
        (self.sess / "live.jsonl").write_text("\n".join(lines) + "\n")

    def _make(self) -> SessionPreProcessor:
        with mock.patch("app.processing.database.transient_db_path",
                        return_value=self.root / "session.db"):
            return SessionPreProcessor(self.sess, "Qualifying")


class BaselineReadyRequiresSessionInfoEvenOutsideOpeningGroup(_Harness):

    async def test_baseline_ready_waits_for_sessioninfo_when_it_is_two_groups_later(self):
        track_status = {"Message": "AllClear"}
        si = {
            "Key": 11330, "Type": "Qualifying", "Name": "Sprint Qualifying",
            "Meeting": {"Name": "Chinese Grand Prix",
                        "Circuit": {"ShortName": "Shanghai"}},
        }
        self._write_lines([
            _env("TrackStatus", "2026-03-13T07:17:19.130000Z", track_status),
            _env("Heartbeat", "2026-03-13T07:17:20.130000Z", {"n": 0}),
            _env("SessionInfo", "2026-03-13T07:17:21.130000Z", si),
        ])
        p = self._make()
        rows_visible_in_callback = []

        def _on_baseline_ready():
            rows_visible_in_callback.append(
                p._db.get_messages_in_range(-1, 10_000))

        try:
            await p.run(on_baseline_ready=_on_baseline_ready)
            self.assertEqual(len(rows_visible_in_callback), 1,
                              "on_baseline_ready must fire exactly once")
            rows = rows_visible_in_callback[0]
            topics = {r[1] for r in rows}
            self.assertIn(
                "sessionInfo", topics,
                "on_baseline_ready fired before SessionInfo (2 timestamp "
                "groups later than the opening group) had been processed "
                "and flushed -- this is card 77 reopened: a connecting "
                "client's replay restore (session.py:535-545) waits on "
                "this exact callback and would serve get_state_at against "
                "a DB with no sessionInfo-derived baseline row, leaving "
                "tiles blank until a manual seek. The current trigger "
                "(fire on timestamp-group-close) assumes SessionInfo is in "
                "the OPENING group, which is true for all 21 golden "
                "fixtures but enforced nowhere in the code (N9, "
                "review-findings.md addendum).",
            )
        finally:
            p._db.close()


if __name__ == "__main__":
    unittest.main()
