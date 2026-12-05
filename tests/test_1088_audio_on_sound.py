import asyncio
import json
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from app import settings as settings_store
from app.services import live_capture
from app.services.audio_pdt_tracker import PdtTracker
from app.services.live_capture import LiveCaptureService

URL = "https://rdio.formula1.com/rdio-prod/livetimingts/hls.m3u8"
RATE = 48000
FRAME_S = 1024 / RATE


def aac(seconds, *spans):
    gate = "+".join(f"between(t,{a},{b})" for a, b in spans) or "0"
    return subprocess.run(
        ["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i",
         f"aevalsrc=exprs='0.2*sin(2*PI*440*t)*gt({gate},0)':s={RATE}:d={seconds}",
         "-ac", "2", "-c:a", "aac", "-b:a", "64k", "-f", "adts", "pipe:1"],
        capture_output=True, check=True).stdout


def duration(path):
    data = path.read_bytes()
    i = frames = 0
    while i + 7 <= len(data):
        n = ((data[i + 3] & 3) << 11) | (data[i + 4] << 3) | (data[i + 5] >> 5)
        i += n
        frames += 1
    return frames * FRAME_S


class GateBase(unittest.TestCase):
    def setUp(self):
        from app.services.audio_gate import AudioGate
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = Path(tmp.name)
        self.out = self.cache / "commentary.aac"
        self.finalised = False
        self.onsets = []
        self.AudioGate = AudioGate
        self.gate = self.make()

    def make(self, heard=False):
        return self.AudioGate(
            self.out, finalised_fn=lambda: self.finalised,
            on_onset=self.onsets.append, heard_before=heard)

    def feed(self, data, gate=None):
        gate = gate or self.gate
        for i in range(0, len(data), 5000):
            gate.feed(data[i:i + 5000])


class StartOnSound(GateBase):
    def test_silence_records_nothing(self):
        self.feed(aac(30))
        self.gate.close()
        self.assertFalse(self.out.exists())
        self.assertIsNone(self.gate.onset_s)
        self.assertEqual(self.onsets, [])

    def test_beeps_followed_by_silence_record_nothing(self):
        self.feed(aac(60, (5, 5.3), (6, 8), (20, 22), (40, 41)))
        self.gate.close()
        self.assertFalse(self.out.exists())
        self.assertIsNone(self.gate.onset_s)

    def test_recording_starts_where_sustained_sound_starts(self):
        self.feed(aac(60, (5, 6), (25, 60)))
        self.gate.close()
        self.assertAlmostEqual(self.gate.onset_s, 25, delta=0.2)
        self.assertAlmostEqual(duration(self.out), 35, delta=0.3)
        self.assertEqual(len(self.onsets), 1)

    def test_whoosh_with_short_gap_before_credits_is_kept(self):
        self.feed(aac(50, (10, 12), (14, 50)))
        self.gate.close()
        self.assertAlmostEqual(self.gate.onset_s, 10, delta=0.2)

    def test_restart_after_sound_was_heard_records_at_once(self):
        gate = self.make(heard=True)
        self.feed(aac(5), gate)
        gate.close()
        self.assertEqual(gate.onset_s, 0)
        self.assertAlmostEqual(duration(self.out), 5, delta=0.1)


class EndOnSilence(GateBase):
    def test_silence_before_finalised_is_recorded_and_ends_nothing(self):
        self.feed(aac(100, (0, 15), (95, 100)))
        self.assertFalse(self.gate.ended)
        self.gate.close()
        self.assertAlmostEqual(duration(self.out), 100, delta=0.1)

    def test_a_full_minute_of_silence_after_finalised_ends_audio(self):
        self.feed(aac(20, (0, 20)))
        self.finalised = True
        self.feed(aac(80, (0, 10)))
        self.assertTrue(self.gate.ended)
        self.assertAlmostEqual(self.gate.end_s, 30, delta=0.3)
        size = self.out.stat().st_size
        self.feed(aac(5, (0, 5)))
        self.assertEqual(self.out.stat().st_size, size)
        self.assertAlmostEqual(duration(self.out), 90, delta=1.5)

    def test_sound_within_the_minute_restarts_the_count(self):
        self.feed(aac(20, (0, 20)))
        self.finalised = True
        self.feed(aac(110, (50, 51)))
        self.assertFalse(self.gate.ended)

    def test_silence_before_finalised_does_not_count_towards_the_minute(self):
        self.feed(aac(80, (0, 15)))
        self.finalised = True
        self.feed(aac(30))
        self.assertFalse(self.gate.ended)

    def test_never_heard_and_silent_after_finalised_ends_with_no_file(self):
        self.finalised = True
        self.feed(aac(65))
        self.assertTrue(self.gate.ended)
        self.assertFalse(self.out.exists())


class FakeGate:
    def __init__(self):
        self.onset_s = None
        self.recorded_s = 0.0


class PdtFaithfulToDisk(unittest.TestCase):
    T0 = datetime(2026, 10, 10, 13, 0, 0)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = Path(tmp.name)
        self.gate = FakeGate()
        self.tracker = PdtTracker(URL, self.cache, stream_lag_fn=lambda: 2.0, gate=self.gate)
        self.segs = [{"seq": 100 + i, "uri": f"s{i}.aac", "dur": 2.56, "disc": False,
                      "pdt": self.T0 + timedelta(seconds=2.56 * i)} for i in range(10)]
        self.tracker._start_seq = 100
        self.tracker._anchored = True
        self.tracker._write_anchor(self.T0, method="ffmpeg-first-segment")

    def poll(self):
        self.tracker._write_edge(self.segs)
        self.tracker._extend_ledger(self.segs)
        self.tracker._publish()

    def test_nothing_is_written_before_sound_is_heard(self):
        self.poll()
        self.assertEqual(list(self.cache.iterdir()), [])

    def test_ledger_map_and_start_describe_only_the_recorded_audio(self):
        self.poll()
        recorded = aac(8, (0, 8))
        (self.cache / "commentary.aac").write_bytes(recorded)
        self.gate.onset_s = 6.0
        self.gate.recorded_s = duration(self.cache / "commentary.aac")
        self.poll()
        self.poll()
        byte0 = self.T0 + timedelta(seconds=6)
        info = json.loads((self.cache / "audio_info.json").read_text())
        self.assertEqual(info["start_utc"], "2026-10-10T13:00:04.000Z")
        ledger = json.loads((self.cache / "pdt_ledger.json").read_text())
        self.assertEqual(ledger["start_utc"], "2026-10-10T13:00:06.000Z")
        self.assertEqual([s["seq"] for s in ledger["segments"]], [102, 103, 104, 105])
        self.assertAlmostEqual(ledger["segments"][0]["dur"], 3 * 2.56 - 6.0, places=3)
        last = json.loads((self.cache / "pdt_map.jsonl").read_text().splitlines()[-1])
        edge = datetime.fromisoformat(last["edge_pdt_utc"].replace("Z", ""))
        self.assertAlmostEqual(
            (edge - byte0).total_seconds(), self.gate.recorded_s - 2.0, delta=0.01)


class ServiceBehaviour(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = Path(tmp.name)
        self.svc = LiveCaptureService(cache_dir=tmp.name)
        self.svc._audio_scheduled = False
        self.svc._capture_session_type = "race"

    async def test_listening_starts_at_once_however_far_the_session_is(self):
        self.svc._audio_stream_url = URL
        with mock.patch.object(self.svc, "_start_audio") as start:
            self.svc._schedule_audio_start(
                {"StartDate": "2999-01-01T10:00:00", "GmtOffset": "00:00:00"}, self.cache)
        start.assert_called_once_with(URL, self.cache)

    async def test_ffmpeg_pipes_to_the_gate_and_writes_no_file_itself(self):
        with mock.patch.object(live_capture.subprocess, "Popen") as popen, \
                mock.patch("app.services.audio_pdt_tracker.PdtTracker"):
            popen.return_value.stdout.read1.return_value = b""
            self.svc._start_audio(URL, self.cache)
        cmd = popen.call_args.args[0]
        self.assertEqual(cmd[-1], "pipe:1")
        self.assertEqual(popen.call_args.kwargs["stdout"], subprocess.PIPE)
        self.assertIn(f"comment={self.cache / 'commentary.aac'}", cmd)
        self.assertFalse((self.cache / "audio_info.json").exists())

    async def test_end_of_audio_is_marked(self):
        (self.cache / "audio_info.json").write_text(
            json.dumps({"start_utc": "2026-10-10T13:00:00.000Z"}))
        self.svc._audio_gate = mock.Mock(ended=True, end_s=90.5, onset_s=0.0)
        self.svc._stop_audio(self.cache)
        info = json.loads((self.cache / "audio_info.json").read_text())
        self.assertEqual(info["end_utc"], "2026-10-10T13:01:30.500Z")
        self.assertTrue(info["ended"])
        with mock.patch.object(live_capture.subprocess, "Popen") as popen:
            self.svc._start_audio(URL, self.cache)
        popen.assert_not_called()

    async def test_audio_holds_the_capture_only_after_finalised_and_until_ended(self):
        self.svc._audio_process = mock.Mock(poll=lambda: None)
        self.svc._audio_gate = mock.Mock(ended=False)
        self.assertFalse(self.svc.audio_holding())
        self.svc._finalised_seen = True
        self.assertTrue(self.svc.audio_holding())
        self.svc._audio_gate.ended = True
        self.assertFalse(self.svc.audio_holding())


class GraceSettingRemoved(unittest.TestCase):
    def test_setting_is_gone_from_defaults_and_the_settings_api(self):
        from app.routers import settings as settings_router
        self.assertNotIn("postFinalisedGraceMinutes", settings_store.DEFAULTS["scheduler"])
        self.assertNotIn("scheduler.postFinalisedGraceMinutes", settings_router.WRITABLE_SETTINGS)

    def test_an_existing_settings_file_carrying_it_still_loads(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            path.write_text(json.dumps(
                {"scheduler": {"postFinalisedGraceMinutes": 7, "pollNearSeconds": 11}}))
            with mock.patch.object(settings_store, "SETTINGS_FILE", path), \
                    mock.patch.object(settings_store, "_cache", None):
                self.assertEqual(settings_store.get("scheduler.pollNearSeconds"), 11)
                self.assertEqual(settings_store.get("scheduler.pollImminentSeconds"), 60)


if __name__ == "__main__":
    unittest.main()
