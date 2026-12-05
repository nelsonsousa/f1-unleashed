import tempfile
import unittest
from pathlib import Path
from unittest import mock

from signalrcore.messages.completion_message import CompletionMessage

from app import settings as settings_store
import app.services.livetiming_fetcher as fetcher_mod
import app.services.signalr_client as signalr_mod
from app.services.livetiming_fetcher import (
    get_common_topics,
    get_race_only_topics,
    get_topics_for_session,
)
from app.services.signalr_client import F1SignalRClient


def _reset_settings_cache():
    """Reset settings cache."""
    settings_store._cache = None


class CanonicalSplitMatchesGroundTruth(unittest.TestCase):

    def setUp(self):
        _reset_settings_cache()
        self.addCleanup(_reset_settings_cache)

    def test_pitstop_and_pitstopseries_are_race_only_not_common(self):
        common = get_common_topics()
        race_only = get_race_only_topics()
        self.assertNotIn("PitStop", common)
        self.assertNotIn("PitStopSeries", common)
        self.assertIn("PitStop", race_only)
        self.assertIn("PitStopSeries", race_only)

    def test_rcmseries_is_absent_from_both_lists(self):
        common = get_common_topics()
        race_only = get_race_only_topics()
        self.assertNotIn("RcmSeries", common)
        self.assertNotIn("RcmSeries", race_only)

    def test_weatherdataseries_is_present_in_common(self):
        self.assertIn("WeatherDataSeries", get_common_topics())

    def test_common_topic_count_matches_real_practice_qualifying_feed_manifest(self):
        self.assertEqual(len(get_common_topics()), 27)

    def test_race_only_topic_count_matches_real_race_feed_manifest_delta(self):
        self.assertEqual(len(get_race_only_topics()), 6)
        self.assertEqual(len(get_topics_for_session(is_race=True)), 33)

    def test_no_topic_appears_in_both_lists(self):
        common = set(get_common_topics())
        race_only = set(get_race_only_topics())
        self.assertEqual(common & race_only, set())


class GetTopicsForSessionDerivesTheEffectiveList(unittest.TestCase):

    def setUp(self):
        _reset_settings_cache()
        self.addCleanup(_reset_settings_cache)

    def test_non_race_session_gets_common_topics_only(self):
        topics = get_topics_for_session(is_race=False)
        self.assertEqual(topics, get_common_topics())
        self.assertNotIn("LapCount", topics)
        self.assertNotIn("PitStop", topics)

    def test_race_session_gets_common_plus_race_only_topics(self):
        topics = get_topics_for_session(is_race=True)
        common = get_common_topics()
        race_only = get_race_only_topics()
        self.assertEqual(set(topics), set(common) | set(race_only))
        for t in race_only:
            self.assertIn(t, topics)

    def test_race_session_topics_have_no_duplicates_even_with_overlapping_settings(self):
        with mock.patch.object(fetcher_mod, "get_common_topics", return_value=["Heartbeat", "TimingData"]), \
             mock.patch.object(fetcher_mod, "get_race_only_topics", return_value=["TimingData", "LapCount"]):
            topics = get_topics_for_session(is_race=True)
        self.assertEqual(topics.count("TimingData"), 1)
        self.assertEqual(topics, ["Heartbeat", "TimingData", "LapCount"])


class DownloadPathUsesTheCanonicalListsForRaceVsNonRace(unittest.TestCase):

    def setUp(self):
        _reset_settings_cache()
        self.addCleanup(_reset_settings_cache)

    def test_no_hardcoded_module_level_topic_lists_remain(self):
        import inspect
        src = inspect.getsource(fetcher_mod)
        self.assertNotIn("RACE_TOPICS = _COMMON_TOPICS", src)
        self.assertNotIn("NON_RACE_TOPICS = _COMMON_TOPICS", src)

    def test_session_type_race_gate_still_binary_and_uses_get_topics_for_session(self):
        import inspect
        src = inspect.getsource(fetcher_mod)
        self.assertIn('get_topics_for_session(session.type == "Race")', src)


class LiveSubscribePathUsesTheSameCanonicalLists(unittest.TestCase):

    def setUp(self):
        _reset_settings_cache()
        self.addCleanup(_reset_settings_cache)

    def test_no_hardcoded_live_topics_module_constant_remains(self):
        import inspect
        src = inspect.getsource(signalr_mod)
        self.assertNotIn('LIVE_TOPICS = [', src)

    def test_live_subscribe_topics_excludes_rcmseries(self):
        topics = signalr_mod._live_subscribe_topics()
        self.assertNotIn("RcmSeries", topics)

    def test_live_subscribe_topics_includes_corrected_pitstop_placement(self):
        topics = signalr_mod._live_subscribe_topics()
        self.assertIn("PitStop", topics)
        self.assertIn("PitStopSeries", topics)

    def test_live_subscribe_topics_equals_common_plus_race_only(self):
        self.assertEqual(
            set(signalr_mod._live_subscribe_topics()),
            set(get_common_topics()) | set(get_race_only_topics()),
        )

    def test_live_subscribe_topics_is_33_not_the_old_34(self):
        self.assertEqual(len(signalr_mod._live_subscribe_topics()), 33)

    def test_live_subscribe_topics_follow_the_configured_order(self):
        topics = signalr_mod._live_subscribe_topics()
        self.assertEqual(topics[:3], ["ArchiveStatus", "ExtrapolatedClock", "SessionInfo"])
        self.assertEqual(topics[-3:], ["CarData.z", "Position.z", "Heartbeat"])


class ConnectAndServeSubscribesToTheCanonicalTopics(unittest.TestCase):

    def setUp(self):
        _reset_settings_cache()
        self.addCleanup(_reset_settings_cache)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def _run_connect_and_serve(self, is_race=True):
        client = F1SignalRClient(cache_path=Path(self.tmp.name), is_race=is_race)

        fake_connection = mock.MagicMock()

        def fake_start():
            client._is_connected = True
        fake_connection.start.side_effect = fake_start

        def fake_send(method, args, on_invocation=None):
            result = {"ArchiveStatus": {"Status": "Generating"}, "SessionInfo": {}}
            client._is_running = False
            on_invocation(CompletionMessage("1", result, None))
        fake_connection.send.side_effect = fake_send

        builder = mock.MagicMock()
        builder.with_url.return_value = builder
        builder.configure_logging.return_value = builder
        builder.build.return_value = fake_connection

        with mock.patch.object(signalr_mod, "HubConnectionBuilder", return_value=builder), \
             mock.patch.object(signalr_mod.requests, "options", side_effect=Exception("no real network in tests")), \
             mock.patch.object(signalr_mod.time, "sleep", return_value=None):
            client._is_running = True
            outcome = client._connect_and_serve()

        return client, fake_connection, outcome

    def test_outcome_is_stopped_after_subscribing(self):
        _, _, outcome = self._run_connect_and_serve()
        self.assertEqual(outcome, "stopped")

    def test_one_subscribe_carries_the_canonical_topic_list_in_order(self):
        _, fake_connection, _ = self._run_connect_and_serve()
        calls = fake_connection.send.call_args_list
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].args[0], "Subscribe")
        sent = calls[0].args[1][0]
        self.assertEqual(sent, signalr_mod._live_subscribe_topics())
        self.assertEqual(
            set(sent),
            set(get_common_topics()) | set(get_race_only_topics()) | {"Heartbeat"},
        )

    def test_subscribed_topics_exclude_rcmseries(self):
        _, fake_connection, _ = self._run_connect_and_serve()
        topics_sent = fake_connection.send.call_args.args[1][0]
        self.assertNotIn("RcmSeries", topics_sent)

    def test_subscribed_topics_include_corrected_pitstop_placement(self):
        _, fake_connection, _ = self._run_connect_and_serve()
        topics_sent = fake_connection.send.call_args.args[1][0]
        self.assertIn("PitStop", topics_sent)
        self.assertIn("PitStopSeries", topics_sent)
