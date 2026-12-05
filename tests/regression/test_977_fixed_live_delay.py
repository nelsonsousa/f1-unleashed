import json
from unittest import mock

from tests.integration.test_RxwUB86b_live_reference_clock import _LiveHarness


class FixedLiveDelay(_LiveHarness):
    def setUp(self):
        super().setUp()
        del self.engine._live_delay_ms

    def setting(self, value):
        p = mock.patch("app.settings.get", side_effect=lambda path, default=None: value if path == "live.delaySeconds" else default)
        p.start()
        self.addCleanup(p.stop)

    def armed(self):
        self.backfill_then_catch_up()
        return self.first_live_row()

    def test_ceiling_is_five_seconds_behind_the_reference_by_default(self):
        r_s = self.armed()
        self.at(700.0)
        self.assertEqual(self.engine._live_edge_ms(), int(round((700.0 - r_s) * 1000)) - 5000)

    def test_configured_delay_of_three_seconds(self):
        self.setting(3)
        r_s = self.armed()
        self.at(700.0)
        self.assertEqual(self.engine._live_edge_ms(), int(round((700.0 - r_s) * 1000)) - 3000)

    def test_zero_delay_means_no_delay(self):
        self.setting(0)
        r_s = self.armed()
        self.at(700.0)
        self.assertEqual(self.engine._live_edge_ms(), int(round((700.0 - r_s) * 1000)))

    def test_invalid_values_fall_back_to_five(self):
        r_s = self.armed()
        self.at(700.0)
        for bad in (-1, float("nan"), "abc", None, True):
            with self.subTest(bad=bad):
                self.setting(bad)
                self.assertEqual(self.engine._live_edge_ms(), int(round((700.0 - r_s) * 1000)) - 5000)

    def test_audio_cap_still_wins_when_lower(self):
        self.armed()
        self.engine._audio_edge_offset = lambda: 600.0
        self.at(700.0)
        self.assertEqual(self.engine._live_edge_ms(), 600_000)

    def test_ended_session_has_no_delay(self):
        self.armed()
        self.at(610.0)
        self.db.save_messages([(605_000, "trackStatus", json.dumps({"message": "SESSION ENDED"}))])
        self.at(700.0)
        self.assertEqual(self.engine._live_edge_ms(), 605_000)

    def test_replay_is_unchanged(self):
        self.engine._live = False
        self.engine._preprocess_done.set()
        self.rows(0, 1000, 2000)
        self.at(700.0)
        self.assertEqual(self.engine._live_edge_ms(), 2000)

    def test_reference_not_armed_is_unchanged(self):
        self.rows(0, 1000, 2000)
        self.at(900.0)
        self.assertEqual(self.engine._live_edge_ms(), 2000)

    def test_worked_example_from_the_spec(self):
        self.backfill_then_catch_up()
        o_ms, w_s = 3_000_000, 606.5
        self.at(w_s)
        self.rows(o_ms)
        self.engine._live_edge_ms()
        self.at(w_s + 10.0)
        self.assertEqual(self.engine._live_edge_ms(), o_ms + 10_000 - 5000)
