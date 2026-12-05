"""Cjoe5 u6c tail follow and rerun."""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.processing.preprocessor import SessionPreProcessor
from tests.unit.held_telemetry_harness import (
    CENTRELINE_M,
    LIVE_PREFIXES,
    car_ms,
    run_sync,
    small_cars,
    stream,
)

N = 10
LOCK_AFTER = N
ENVELOPE = {"Type": "placeholder", "DateTime": "2026-09-04T10:30:00.000Z", "Json": {}}


def make_session():
    root = Path(tempfile.mkdtemp(prefix="held-tail-"))
    sess = root / "2026" / "1290_Test" / "11330_Practice"
    sess.mkdir(parents=True)
    return root, sess


def write_lines(sess, count):
    with open(sess / "live.jsonl", "w", encoding="utf-8") as f:
        f.writelines(json.dumps(ENVELOPE) + "\n" for _ in range(count))


async def run_on(root, sess, messages, **run_kwargs):
    """Run on."""
    with mock.patch("app.processing.database.transient_db_path",
                    return_value=root / "session.db"):
        p = SessionPreProcessor(sess, "Practice")
    caught_up = []

    async def fake_normalize(raw):
        it = iter(messages)
        async for _line in raw:
            yield next(it)

    p._normalizer.normalize = fake_normalize
    user_cb = run_kwargs.pop("on_caught_up", None)

    def on_caught_up():
        caught_up.append(True)
        p._stop_follow.set()
        if user_cb:
            user_cb()

    if run_kwargs.get("tail_follow"):
        run_kwargs["on_caught_up"] = on_caught_up
    with mock.patch.object(p, "_start_track_map_build"), \
            mock.patch("app.processing.preprocessor.run_end_of_session_analysis",
                       new=mock.AsyncMock()), \
            mock.patch("app.processing.processors.live_position_processor.load_centreline_points_m",
                       return_value=CENTRELINE_M):
        try:
            await asyncio.wait_for(p.run(**run_kwargs), timeout=60)
            rows = [(o, t, d) for o, t, d in p._db.get_messages_in_range(-1, 10 ** 13)]
        finally:
            p.close()
    return rows, caught_up


NEW_PREFIXES = LIVE_PREFIXES + ("positionStatus:",)


def live(rows):
    return [(o, t, json.dumps(d, sort_keys=True)) for o, t, d in rows if t.startswith(NEW_PREFIXES)]


def topics_of(rows, prefix):
    return [r for r in live(rows) if r[1].startswith(prefix)]


def stream_with_position_outage():
    msgs = stream(16, small_cars(), lock_after=3)
    for m in msgs:
        if m.topic == "Position.z" and 5000 <= m.offset_ms <= 11000:
            m.data["Position"][0]["Entries"].pop("5", None)
    return msgs


class TailFollowRun(unittest.TestCase):


    def test_ac13a_tail_follow_without_a_lock_writes_no_position_rows_but_telemetry_rows(self):
        msgs = stream(N, small_cars(), lock_after=None)
        root, sess = make_session()
        write_lines(sess, len(msgs))
        rows, _ = asyncio.run(run_on(root, sess, msgs, tail_follow=True))
        self.assertEqual([r for r in live(rows) if r[1].startswith("livePosition:")], [])
        self.assertTrue([r for r in live(rows) if r[1].startswith("liveTelemetry:")])

    def test_ac13a_tail_follow_with_a_lock_writes_the_same_position_rows_as_replay(self):
        msgs = stream_with_position_outage()
        root, sess = make_session()
        write_lines(sess, len(msgs))
        replay, _ = asyncio.run(run_on(root, sess, msgs))
        root2, sess2 = make_session()
        write_lines(sess2, len(msgs))
        followed, _ = asyncio.run(run_on(root2, sess2, msgs, tail_follow=True))
        self.assertTrue(topics_of(replay, "livePosition:"))
        self.assertTrue(topics_of(replay, "positionStatus:"))
        self.assertEqual(sorted(live(followed)), sorted(live(replay)))


class SecondRunOverAnExistingDatabase(unittest.TestCase):

    def setUp(self):
        self.msgs = stream_with_position_outage()
        self.root, self.sess = make_session()
        write_lines(self.sess, len(self.msgs))
        self.first, _ = asyncio.run(run_on(self.root, self.sess, self.msgs))
        self.first_live = sorted(live(self.first))

    def assert_new_topics_are_present(self, rows):
        self.assertTrue(topics_of(rows, "livePosition:"))
        self.assertTrue(topics_of(rows, "liveTelemetry:"))
        self.assertTrue(topics_of(rows, "positionStatus:"))

    def test_ac12_first_run_has_backfill_rows_to_duplicate(self):
        self.assertTrue(self.first_live)
        self.assert_new_topics_are_present(self.first)
        self.assertEqual(len(self.first_live), len(set(self.first_live)))

    def test_ac12_second_run_of_a_complete_session_is_a_no_op_that_keeps_the_rows(self):
        again, _ = asyncio.run(run_on(self.root, self.sess, self.msgs))
        self.assert_new_topics_are_present(again)
        self.assertEqual(sorted(live(again)), self.first_live)

    def test_ac12_forced_second_run_has_identical_rows_without_duplicates(self):
        again, _ = asyncio.run(run_on(self.root, self.sess, self.msgs, force=True))
        self.assert_new_topics_are_present(again)
        self.assertEqual(sorted(live(again)), self.first_live)
        self.assertEqual(len(live(again)), len(set(live(again))))

    def test_ac12_reset_on_reentry_does_not_double_the_backfill_rows(self):
        again, _ = asyncio.run(run_on(self.root, self.sess, self.msgs, tail_follow=True))
        self.assert_new_topics_are_present(again)
        self.assertEqual(sorted(live(again)), self.first_live)
        self.assertEqual(len(live(again)), len(set(live(again))))


if __name__ == "__main__":
    unittest.main()
