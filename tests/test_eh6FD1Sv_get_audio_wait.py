"""Eh6 fd1 sv get audio wait."""
import asyncio
import unittest
from pathlib import Path
from unittest import mock

from app.routers import livetiming


class _Req:
    def __init__(self, query=None, range_header=None):
        self.query_params = dict(query or {})
        self.headers = {"range": range_header} if range_header else {}

    async def is_disconnected(self):
        return False


class GetAudioWaitTests(unittest.TestCase):

    def setUp(self):
        self.session_path = mock.MagicMock(spec=Path)
        self.session_path.exists.return_value = True
        self.segs = [mock.sentinel.seg_a]
        self.held_segs = [mock.sentinel.seg_a, mock.sentinel.seg_b]
        self.cfg = {"livetimingFetch.audioLongPollMaxSeconds": 30.0}
        self.hold_calls = []
        self.served = []

        async def fake_hold(request, session_path, segments, start, wait):
            self.hold_calls.append({"start": start, "wait": wait, "segments": segments})
            return self.held_segs

        def serve_one(seg, request):
            self.served.append(("one", seg))
            return "one-response"

        def serve_concat(segs, request):
            self.served.append(("concat", list(segs)))
            return "concat-response"

        self.live = True
        patches = [
            mock.patch.object(livetiming.session_manager, "_find_session_path", return_value=self.session_path),
            mock.patch.object(livetiming, "_ordered_audio_segments", side_effect=lambda p: list(self.segs)),
            mock.patch.object(livetiming.live_capture, "is_capturing_path", side_effect=lambda p: self.live),
            mock.patch.object(livetiming.settings, "get", side_effect=lambda k, d=None: self.cfg.get(k, d)),
            mock.patch.object(livetiming, "_hold_until_bytes", side_effect=fake_hold),
            mock.patch.object(livetiming, "_serve_audio_range", side_effect=serve_one),
            mock.patch.object(livetiming, "_serve_concat_range", side_effect=serve_concat),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def call(self, query=None, range_header="bytes=1000-"):
        return asyncio.run(livetiming.get_audio("2026/s", _Req(query, range_header)))

    def test_live_seekable_range_with_wait_holds_for_that_many_seconds(self):
        out = self.call({"seekable": "1", "wait": "15"})
        self.assertEqual(len(self.hold_calls), 1)
        self.assertEqual(self.hold_calls[0]["wait"], 15.0)
        self.assertEqual(self.hold_calls[0]["start"], 1000)
        self.assertEqual(out, "concat-response")

    def test_response_is_served_from_the_segments_after_the_hold(self):
        self.call({"seekable": "1", "wait": "5"})
        self.assertEqual(self.served, [("concat", self.held_segs)])

    def test_single_segment_after_hold_uses_the_single_file_range_server(self):
        async def hold_to_one(request, session_path, segments, start, wait):
            return [mock.sentinel.only]
        with mock.patch.object(livetiming, "_hold_until_bytes", side_effect=hold_to_one):
            out = self.call({"seekable": "1", "wait": "5"})
        self.assertEqual(out, "one-response")
        self.assertEqual(self.served, [("one", mock.sentinel.only)])

    def test_wait_is_capped_by_the_configured_maximum(self):
        self.cfg["livetimingFetch.audioLongPollMaxSeconds"] = 4.0
        self.call({"seekable": "1", "wait": "999"})
        self.assertEqual(self.hold_calls[0]["wait"], 4.0)

    def test_default_cap_is_thirty_seconds_when_unconfigured(self):
        self.cfg.clear()
        self.call({"seekable": "1", "wait": "999"})
        self.assertEqual(self.hold_calls[0]["wait"], 30.0)

    def test_wait_just_under_the_cap_is_not_altered(self):
        self.call({"seekable": "1", "wait": "29.5"})
        self.assertEqual(self.hold_calls[0]["wait"], 29.5)

    def test_wait_is_ignored_when_the_session_is_not_live(self):
        self.live = False
        out = self.call({"seekable": "1", "wait": "15"})
        self.assertEqual(self.hold_calls, [])
        self.assertEqual(out, "one-response")

    def test_wait_is_ignored_without_a_range_header(self):
        self.call({"seekable": "1", "wait": "15"}, range_header=None)
        self.assertEqual(self.hold_calls, [])

    def test_wait_is_ignored_when_range_header_is_not_a_byte_range(self):
        self.call({"seekable": "1", "wait": "15"}, range_header="items=1-2")
        self.assertEqual(self.hold_calls, [])

    def test_no_hold_when_wait_is_absent(self):
        self.call({"seekable": "1"})
        self.assertEqual(self.hold_calls, [])

    def test_no_hold_when_wait_is_zero_empty_or_negative(self):
        for value in ("0", "", "-5", "-0.1"):
            with self.subTest(wait=value):
                self.call({"seekable": "1", "wait": value})
                self.assertEqual(self.hold_calls, [])

    def test_unparseable_wait_means_no_hold_and_no_error(self):
        for value in ("abc", "nan-ish", "1,5"):
            with self.subTest(wait=value):
                self.call({"seekable": "1", "wait": value})
                self.assertEqual(self.hold_calls, [])
        self.assertTrue(self.served)

    def test_wait_without_the_seekable_flag_never_holds(self):
        self.live = False
        self.call({"wait": "15"})
        self.assertEqual(self.hold_calls, [])
        self.assertEqual(self.served, [])

    def test_unknown_session_is_404_before_any_hold(self):
        with mock.patch.object(livetiming.session_manager, "_find_session_path", return_value=None), \
                self.assertRaises(livetiming.HTTPException) as ctx:
            self.call({"seekable": "1", "wait": "15"})
        self.assertEqual(ctx.exception.status_code, 404)
        self.assertEqual(self.hold_calls, [])

    def test_session_without_audio_is_404_before_any_hold(self):
        self.segs = []
        with self.assertRaises(livetiming.HTTPException) as ctx:
            self.call({"seekable": "1", "wait": "15"})
        self.assertEqual(ctx.exception.status_code, 404)
        self.assertEqual(self.hold_calls, [])


class SegmentsTotalTests(unittest.TestCase):
    def test_total_is_the_sum_of_segment_sizes(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            a, b = Path(tmp) / "a.aac", Path(tmp) / "b.aac"
            a.write_bytes(b"x" * 10)
            b.write_bytes(b"y" * 5)
            self.assertEqual(livetiming._segments_total([a, b]), 15)

    def test_a_segment_that_vanished_counts_as_zero_instead_of_raising(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            a, gone = Path(tmp) / "a.aac", Path(tmp) / "gone.aac"
            a.write_bytes(b"x" * 10)
            self.assertEqual(livetiming._segments_total([a, gone]), 10)

    def test_no_segments_is_zero(self):
        self.assertEqual(livetiming._segments_total([]), 0)


class HoldRescansSegmentsTests(unittest.TestCase):
    def test_a_new_rotated_file_releases_the_hold_even_if_the_known_files_did_not_grow(self):
        import tempfile
        import time

        async def scenario(root):
            current = root / "commentary.aac"
            current.write_bytes(b"x" * 100)

            async def rotate():
                await asyncio.sleep(0.2)
                (root / "commentary.001.aac").write_bytes(b"z" * 10)

            task = asyncio.create_task(rotate())
            t = time.monotonic()
            out = await livetiming._hold_until_bytes(_Req(range_header="bytes=100-"), root, [current], 100, 3)
            took = time.monotonic() - t
            await task
            return out, took

        with tempfile.TemporaryDirectory() as tmp:
            out, took = asyncio.run(scenario(Path(tmp)))
            self.assertLess(took, 1.5)
            self.assertEqual(sorted(p.name for p in out), ["commentary.001.aac", "commentary.aac"])


if __name__ == "__main__":
    unittest.main()
