import asyncio
import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from app import settings as settings_store
from app import main


class SchedNumFallback(unittest.TestCase):

    def test_missing_key_returns_default(self):
        with mock.patch.object(settings_store, "get", return_value=15):
            self.assertEqual(main._sched_num("pollImminentSeconds", 10), 15)

    def test_default_type_is_preserved(self):
        with mock.patch.object(settings_store, "get", return_value=30):
            val = main._sched_num("pollImminentSeconds", 10)
            self.assertIsInstance(val, int)
            self.assertEqual(val, 30)

    def test_none_value_falls_back_to_default(self):
        with mock.patch.object(settings_store, "get", return_value=None):
            self.assertEqual(main._sched_num("pollDefaultSeconds", 3600), 3600)

    def test_malformed_value_falls_back_to_default(self):
        with mock.patch.object(settings_store, "get", return_value="not-a-number"):
            self.assertEqual(main._sched_num("pollDefaultSeconds", 3600), 3600)


class AdaptivePollSeconds(unittest.TestCase):
    """Adaptive poll seconds."""

    def _defaults(self, key, default):
        return {
            "scheduler.pollDefaultSeconds": 3600,
            "scheduler.pollNearSeconds": 300,
            "scheduler.pollImminentSeconds": 60,
        }.get(f"scheduler.{key}", default)

    def setUp(self):
        patcher = mock.patch.object(
            settings_store, "get",
            side_effect=lambda path, default=None: self._defaults(
                path.split(".", 1)[1], default))
        self.addCleanup(patcher.stop)
        patcher.start()

    def test_no_cached_session_uses_default_interval(self):
        self.assertEqual(main._adaptive_poll_seconds(None), 3600)

    def test_more_than_2h_away_uses_default_interval(self):
        self.assertEqual(main._adaptive_poll_seconds(2.5), 3600)
        self.assertEqual(main._adaptive_poll_seconds(10), 3600)

    def test_exactly_2h_away_uses_near_interval(self):
        self.assertEqual(main._adaptive_poll_seconds(2.0), 300)

    def test_between_1h_and_2h_away_uses_near_interval(self):
        self.assertEqual(main._adaptive_poll_seconds(1.5), 300)

    def test_exactly_1h_away_uses_imminent_interval(self):
        self.assertEqual(main._adaptive_poll_seconds(1.0), 60)

    def test_less_than_1h_away_uses_imminent_interval(self):
        self.assertEqual(main._adaptive_poll_seconds(0.1), 60)

    def test_session_already_started_uses_imminent_interval(self):
        self.assertEqual(main._adaptive_poll_seconds(-0.5), 60)


class AdaptivePollSecondsSettingsOverride(unittest.TestCase):

    def test_custom_near_interval_is_honoured(self):
        with mock.patch.object(settings_store, "get",
                                side_effect=lambda path, default=None: (
                                    120 if path == "scheduler.pollNearSeconds" else default)):
            self.assertEqual(main._adaptive_poll_seconds(1.5), 120)

    def test_default_and_custom_calls_both_read_current_settings(self):
        with mock.patch.object(settings_store, "get",
                                side_effect=lambda path, default=None: (
                                    999 if path == "scheduler.pollImminentSeconds" else default)):
            self.assertEqual(main._adaptive_poll_seconds(0.5), 999)
        with mock.patch.object(settings_store, "get",
                                side_effect=lambda path, default=None: default):
            self.assertEqual(main._adaptive_poll_seconds(0.5), 60)


class LoginMilestonesHours(unittest.TestCase):
    def test_default_matches_old_hardcoded_list(self):
        with mock.patch.object(settings_store, "get",
                                return_value=[24, 12, 6, 3, 2, 1]):
            self.assertEqual(main._login_milestones_hours(), [24.0, 12.0, 6.0, 3.0, 2.0, 1.0])

    def test_missing_key_falls_back_to_default(self):
        def fake_get(path, default=None):
            return default
        with mock.patch.object(settings_store, "get", side_effect=fake_get):
            self.assertEqual(main._login_milestones_hours(), [24, 12, 6, 3, 2, 1])

    def test_empty_list_falls_back_to_default(self):
        with mock.patch.object(settings_store, "get", return_value=[]):
            self.assertEqual(main._login_milestones_hours(), [24, 12, 6, 3, 2, 1])

    def test_non_list_value_falls_back_to_default(self):
        with mock.patch.object(settings_store, "get", return_value="not-a-list"):
            self.assertEqual(main._login_milestones_hours(), [24, 12, 6, 3, 2, 1])

    def test_malformed_entries_fall_back_to_default(self):
        with mock.patch.object(settings_store, "get", return_value=[24, "twelve", 6]):
            self.assertEqual(main._login_milestones_hours(), [24, 12, 6, 3, 2, 1])

    def test_hand_edited_unsorted_list_is_returned_descending(self):
        with mock.patch.object(settings_store, "get", return_value=[1, 6, 24, 3, 12, 2]):
            self.assertEqual(main._login_milestones_hours(), [24.0, 12.0, 6.0, 3.0, 2.0, 1.0])

    def _select_milestone(self, hours_until, milestones):
        milestone = None
        for m in milestones:
            if hours_until <= m:
                milestone = m
        return milestone

    def test_milestone_selection_matches_pre_change_behavior_for_representative_inputs(self):
        milestones = main._login_milestones_hours()
        cases = [
            (23.9, 24), (20, 24), (12.0, 12), (10, 12),
            (6.0, 6), (4, 6), (3.0, 3), (2.5, 3),
            (2.0, 2), (1.5, 2), (1.0, 1), (0.5, 1),
        ]
        for hours_until, expected in cases:
            with self.subTest(hours_until=hours_until):
                self.assertEqual(self._select_milestone(hours_until, milestones), expected)

    def test_milestone_selection_would_break_on_ascending_order_demonstrating_why_sort_matters(self):
        ascending = [1, 2, 3, 6, 12, 24]
        self.assertEqual(self._select_milestone(10, ascending), 24)
        self.assertEqual(self._select_milestone(10, main._login_milestones_hours()), 12)


class DefaultsJsonSchedulerBlock(unittest.TestCase):

    def setUp(self):
        settings_store._cache = None

    def tearDown(self):
        settings_store._cache = None

    def test_scheduler_defaults_match_old_hardcoded_constants(self):
        expected = {
            "scheduleRefreshIntervalSeconds": 3600,
            "scheduleSelfHealIntervalSeconds": 3600,
            "serverReadyGraceSeconds": 5,
            "loginMilestonesHours": [24, 12, 6, 3, 2, 1],
            "pollDefaultSeconds": 3600,
            "pollNearSeconds": 300,
            "pollImminentSeconds": 60,
            "pollErrorRecoverySeconds": 60,
            "trackMapDiscoveryDailyIntervalSeconds": 86400,
            "trackMapDiscoveryHourlyIntervalSeconds": 3600,
        }
        with mock.patch.object(settings_store, "SETTINGS_FILE", mock.MagicMock(
                exists=mock.MagicMock(return_value=False))):
            scheduler = settings_store.get("scheduler")
        self.assertEqual(scheduler, expected)


if __name__ == "__main__":
    unittest.main()
