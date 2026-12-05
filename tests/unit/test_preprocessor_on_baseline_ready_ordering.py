"""Preprocessor on baseline ready ordering."""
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


class BaselineReadyFiresOnlyAfterFlush(_Harness):
    async def test_baseline_ready_fires_after_the_row_is_committed_not_before(self):
        si = {"Key": 11330, "Type": "Qualifying", "Name": "Qualifying"}
        self._write_lines([
            _env("SessionInfo", "2026-07-18T10:00:00.000Z", si),
        ])
        p = self._make()
        rows_visible_in_callback = []

        def _on_baseline_ready():
            rows_visible_in_callback.append(
                len(p._db.get_messages_in_range(-1, 10_000)))

        try:
            await p.run(on_baseline_ready=_on_baseline_ready)
            self.assertEqual(len(rows_visible_in_callback), 1,
                              "on_baseline_ready must fire exactly once")
            rows_after_run = len(p._db.get_messages_in_range(-1, 10_000))
            self.assertGreater(
                rows_visible_in_callback[0], 0,
                "at least the SessionInfo-derived baseline row(s) must "
                "already be committed and queryable at the moment "
                "on_baseline_ready fires -- not merely pending in the "
                "in-memory output buffer",
            )
            self.assertEqual(
                rows_visible_in_callback[0], rows_after_run,
                "every row this single-message session ever produces was "
                "already committed by the time on_baseline_ready fired -- "
                "nothing was still pending in the in-memory buffer",
            )
        finally:
            p._db.close()

    async def test_baseline_ready_fires_exactly_once_even_with_many_post_gate_messages(self):
        si = {"Key": 11330, "Type": "Qualifying", "Name": "Qualifying"}
        lines = [_env("SessionInfo", "2026-07-18T10:00:00.000Z", si)]
        for i in range(5):
            lines.append(_env("Heartbeat", f"2026-07-18T10:00:0{i+1}.000Z", {"n": i}))
        self._write_lines(lines)
        p = self._make()
        call_count = {"n": 0}

        def _on_baseline_ready():
            call_count["n"] += 1

        try:
            await p.run(on_baseline_ready=_on_baseline_ready)
            self.assertEqual(call_count["n"], 1)
            self.assertTrue(p._baseline_ready_fired)
        finally:
            p._db.close()

    async def test_baseline_ready_never_fires_if_no_message_is_ever_emitted(self):
        self._write_lines([])
        p = self._make()
        called = {"n": 0}

        def _on_baseline_ready():
            called["n"] += 1

        try:
            await p.run(on_baseline_ready=_on_baseline_ready)
            self.assertEqual(called["n"], 0)
            self.assertFalse(p._baseline_ready_fired)
        finally:
            p._db.close()


class BaselineReadySurvivesGateWithoutSurvivingFilterMessage(_Harness):

    async def test_first_survivor_dropped_by_filter_message_does_not_fire_early(self):
        rcm = {"Messages": {"1": {"Utc": "2026-07-18T08:00:00.000Z", "Message": "stale"}}}
        lines = [
            _env("RaceControlMessages", "2026-07-18T10:00:00.000Z", rcm),
            _env("Heartbeat", "2026-07-18T10:00:05.000Z", {}),
        ]
        self._write_lines(lines)
        p = self._make()
        fired_at_message_counts = []

        def _on_baseline_ready():
            fired_at_message_counts.append(p._message_count)

        try:
            await p.run(on_baseline_ready=_on_baseline_ready)
            self.assertFalse(p.failed)
            self.assertEqual(p._db.get_meta("start_time"), "2026-07-18T10:00:00+00:00")
            self.assertEqual(
                len(fired_at_message_counts), 1,
                "on_baseline_ready must fire exactly once",
            )
            self.assertGreaterEqual(
                fired_at_message_counts[0], 1,
                "on_baseline_ready must not fire before the first real emit "
                "(the dropped RCM message, at _message_count == 0, must "
                "never be mistaken for baseline-ready)",
            )
            self.assertTrue(p._baseline_ready_fired)
            rows = p._db.get_messages_in_range(-1, 10_000)
            heartbeat_rows = [r for r in rows if r[1] == "heartbeat"]
            self.assertEqual(len(heartbeat_rows), 1)
        finally:
            p._db.close()


class BaselineReadyRequiresRealBaselineNotJustAnyRow(_Harness):

    async def test_baseline_ready_waits_for_sessioninfo_row_when_trackstatus_arrives_first(self):
        track_status = {"Message": "AllClear"}
        si = {
            "Key": 11330, "Type": "Qualifying", "Name": "Sprint Qualifying",
            "Meeting": {"Name": "Chinese Grand Prix",
                        "Circuit": {"ShortName": "Shanghai"}},
        }
        self._write_lines([
            _env("TrackStatus", "2026-03-13T07:17:19.130000Z", track_status),
            _env("SessionInfo", "2026-03-13T07:17:19.130000Z", si),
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
            self.assertGreater(
                len(rows), 0,
                "on_baseline_ready fired while ZERO rows were committed to "
                "the DB -- this is card 77 reopened: a connecting client's "
                "replay restore (session.py:535-545) waits on this exact "
                "callback and would serve get_state_at against an empty "
                "DB, leaving tiles blank until a manual seek.",
            )
            topics = {r[1] for r in rows}
            self.assertIn(
                "sessionInfo", topics,
                "the baseline batch (SessionInfo-derived data) must already "
                "be committed and queryable by the time on_baseline_ready "
                "fires. Firing on the first EMITTED message (here, "
                "TrackStatus, which produces no output row of its own) is "
                "not equivalent to firing once the baseline batch itself "
                "is flushed to DB -- the human's explicit decision.",
            )
        finally:
            p._db.close()


if __name__ == "__main__":
    unittest.main()
