"""Wo qsz2l l audio end of stream browser."""
import unittest

try:
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import sync_playwright
except ImportError:
    PlaywrightError = None
    sync_playwright = None

from tests.integration.audio_live_harness import (
    Feed,
    HarnessServer,
    Scenario,
    chromium_path,
    launch,
    run_scenarios,
    steady_profile,
)

CLOCK_END_S = 34.0
STOPPED_BY_S = 14.0
PAUSE_AT_S = 18.0
PLAY_AT_S = 19.0
SEEK_AT_S = 23.0
DURATION_S = 32.0


def _scenario(sid, live):
    return Scenario(
        sid,
        Feed(steady_profile(6, seed=21), initial_segments=12),
        DURATION_S,
        clock_end=CLOCK_END_S,
        live=live,
        actions=[
            (PAUSE_AT_S, "F1Unleashed.playback.togglePlayPause(), Date.now()"),
            (PLAY_AT_S, "F1Unleashed.playback.togglePlayPause(), Date.now()"),
            (SEEK_AT_S, "F1Unleashed.playback.seekToOffset(Math.max(0, F1Unleashed.messageBus.getCurrentOffset() - 8)), Date.now()"),
        ],
    )


@unittest.skipIf(sync_playwright is None, "playwright not installed")
@unittest.skipIf(chromium_path() is None, "no chromium executable (set CHROMIUM_PATH)")
class AudioEndOfStreamBrowserTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pw = sync_playwright().start()
        cls.addClassCleanup(cls.pw.stop)
        try:
            cls.browser = launch(cls.pw)
        except PlaywrightError as error:
            raise unittest.SkipTest(f"chromium failed to launch: {str(error).splitlines()[0]}")
        cls.addClassCleanup(cls.browser.close)
        cls.server = HarnessServer()
        cls.addClassCleanup(cls.server.close)
        cls.sc = {"live": _scenario("end-live", True)}
        run_scenarios(cls.browser, list(cls.sc.values()), cls.server)
        for sc in cls.sc.values():
            sc.page.close()

    def _rel(self, res, t_ms):
        return t_ms / 1000 - res["t_start"]

    def _window(self, name, lo, hi):
        res = self.sc[name].result
        samples = [s for s in res["rec"]["samples"] if lo <= self._rel(res, s[0]) < hi]
        events = [e for e in res["rec"]["events"] if lo <= self._rel(res, e[1]) < hi]
        return samples, events

    def test_audio_played_before_the_end(self):
        samples, _ = self._window("live", 2.0, 6.0)
        self.assertTrue(any(not s[2] for s in samples), "audio never played before the end")

    def test_audio_is_paused_and_does_not_loop_once_the_stream_has_ended(self):
        samples, events = self._window("live", STOPPED_BY_S, PAUSE_AT_S)
        self.assertGreater(len(samples), 20)
        self.assertTrue(all(s[2] for s in samples), "audio not paused at the end of the stream")
        self.assertEqual([e for e in events if e[0] in ("seeking", "play", "playing")], [])
        times = [s[8] for s in samples]
        self.assertLess(max(times) - min(times), 0.5, f"currentTime moved: {min(times)}..{max(times)}")

    def test_pressing_play_at_the_end_does_not_restart_the_audio(self):
        samples, events = self._window("live", PAUSE_AT_S + 0.2, SEEK_AT_S - 0.2)
        self.assertGreater(len(samples), 20)
        self.assertTrue(all(s[2] for s in samples), "audio restarted after play at the end")
        self.assertEqual([e for e in events if e[0] in ("seeking", "play", "playing")], [])
        res = self.sc["live"].result
        self.assertEqual(len(res["actions"]), 3, "scripted actions did not all run")

    def test_a_seek_away_from_the_end_resumes_the_audio(self):
        samples, events = self._window("live", SEEK_AT_S, SEEK_AT_S + 5.0)
        playing = [s for s in samples if not s[2]]
        self.assertTrue(playing, "audio did not resume after seeking away from the end")
        times = [s[8] for s in playing]
        self.assertGreater(max(times) - min(times), 1.0, f"currentTime not advancing {times[:3]}")
        self.assertLessEqual(len([e for e in events if e[0] == "seeking"]), 3)


if __name__ == "__main__":
    unittest.main()
