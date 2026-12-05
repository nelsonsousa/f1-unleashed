import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from signalrcore.messages.completion_message import CompletionMessage

from app.services.signalr_client import F1SignalRClient


def _ts() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _make_client(cache_path: Path, **kwargs) -> F1SignalRClient:
    client = F1SignalRClient(cache_path=cache_path, **kwargs)
    client._is_running = True
    return client


def _snapshot_result(session_status: str, extra_topics: int = 12) -> dict:
    result = {
        "SessionStatus": {"Status": session_status, "Started": "Finished"},
        "SessionInfo": {"Key": 99999, "Name": "Test Session"},
    }
    for i in range(extra_topics):
        result[f"Topic{i}"] = {"i": i}
    return result


def _count_subscription_snapshots(live_jsonl_path: Path) -> int:
    lines = [
        json.loads(line) for line in live_jsonl_path.read_text().splitlines() if line
    ]
    groups: list[list[dict]] = []
    for entry in lines:
        dt = entry.get("DateTime")
        if groups and groups[-1][0].get("DateTime") == dt:
            groups[-1].append(entry)
        else:
            groups.append([entry])
    count = 0
    for group in groups:
        types = {e.get("Type") for e in group}
        if len(group) >= 12 and "SessionStatus" in types and "SessionInfo" in types:
            count += 1
    return count


class TerminalLatchSetOnEndsFromAnyDeliveryPath(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.client = _make_client(Path(self.tmp.name))

    def test_latch_set_by_delta_message_without_kf(self):
        self.client._process_message("ArchiveStatus", {"Status": "Complete"}, _ts())
        self.assertTrue(self.client._session_ended_cleanly)

    def test_latch_set_by_delta_message_with_kf(self):
        self.client._process_message(
            "ArchiveStatus", {"Status": "Complete", "_kf": True}, _ts()
        )
        self.assertTrue(
            self.client._session_ended_cleanly,
            "_kf=True must not gate the latch -- it appears on ordinary "
            "deltas too, not only subscription-snapshot copies (SS3.1)",
        )

    def test_latch_set_via_completion_message_subscription_snapshot(self):
        msg = CompletionMessage(
            invocation_id=None,
            result={"ArchiveStatus": {"Status": "Complete"}},
            error=None,
        )
        self.client._on_message(msg)
        self.assertTrue(
            self.client._session_ended_cleanly,
            "Ends delivered inside a CompletionMessage snapshot must latch "
            "the same as a delta -- both delivery paths must set it",
        )


class NonTerminalStatusesNeverSetTheLatch(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.client = _make_client(Path(self.tmp.name))

    def test_session_status_ends_alone_does_not_latch(self):
        self._feed("Ends")
        self.assertFalse(self.client._session_ended_cleanly)

    def test_generating_after_complete_clears_the_latch(self):
        self.client._process_message("ArchiveStatus", {"Status": "Complete"}, _ts())
        self.client._process_message("ArchiveStatus", {"Status": "Generating"}, _ts())
        self.assertFalse(self.client._session_ended_cleanly)

    def test_keeps_reconnecting_after_ends_until_archive_status_complete(self):
        client = _make_client(Path(self.tmp.name) / "ends-then-drop", reconnect_base=0.01,
                              reconnect_max=0.01, max_reconnect_attempts=0)
        calls = {"n": 0}

        def serve():
            calls["n"] += 1
            if calls["n"] == 1:
                client._process_message("SessionStatus", {"Status": "Ends", "Started": "Finished"}, _ts())
                return "dropped"
            if calls["n"] == 2:
                return "dropped"
            client._process_message("ArchiveStatus", {"Status": "Complete"}, _ts())
            return "dropped"

        client._connect_and_serve = serve
        client._run_connection()
        self.assertEqual(calls["n"], 3)

    def _feed(self, status: str, started: str = "Finished"):
        self.client._process_message(
            "SessionStatus", {"Status": status, "Started": started}, _ts()
        )

    def test_each_non_terminal_status_individually_does_not_latch(self):
        for status in ("Inactive", "Started", "Aborted", "Finished", "Finalised"):
            with self.subTest(status=status):
                client = _make_client(Path(tempfile.mkdtemp()))
                client._process_message(
                    "SessionStatus", {"Status": status, "Started": "Finished"}, _ts()
                )
                self.assertFalse(
                    client._session_ended_cleanly,
                    f"SessionStatus={status!r} must never set the latch",
                )

    def test_real_quali_sequence_with_repeated_finished_does_not_latch_early(self):
        sequence = [
            "Inactive", "Started", "Finished", "Inactive", "Started",
            "Finished", "Inactive", "Started", "Aborted", "Inactive",
            "Started", "Finished", "Finalised",
        ]
        for status in sequence:
            self._feed(status)
        self.assertFalse(
            self.client._session_ended_cleanly,
            "latch tripped before the real Ends message arrived, on the "
            "real Spa-Q sequence (3x Finished + 1 Aborted before Finalised)",
        )

    def test_aborted_then_finalised_with_no_finished_at_all_does_not_latch(self):
        for status in ("Inactive", "Started", "Aborted", "Finalised"):
            self._feed(status)
        self.assertFalse(
            self.client._session_ended_cleanly,
            "latch tripped on Aborted->Finalised sequence with no Finished "
            "at all, before the real Ends message arrived",
        )


class NoReconnectAfterTheLatchUnderAnyDropReason(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def _run_scenario(self, max_reconnect_attempts, n_forced_drops=3):
        client = _make_client(
            Path(self.tmp.name) / f"case-{max_reconnect_attempts}",
            reconnect_base=0.01,
            reconnect_max=0.01,
            max_reconnect_attempts=max_reconnect_attempts,
        )
        call_state = {"n": 0}

        def fake_connect_and_serve():
            i = call_state["n"]
            call_state["n"] += 1
            if i == 0:
                client._on_message(
                    CompletionMessage(
                        invocation_id=None,
                        result=_snapshot_result("Started"),
                        error=None,
                    )
                )
                client._process_message(
                    "SessionStatus",
                    {"Status": "Finalised", "Started": "Finished"},
                    _ts(),
                )
                client._process_message(
                    "ArchiveStatus", {"Status": "Complete"}, _ts()
                )
                return "dropped"
            else:
                client._on_message(
                    CompletionMessage(
                        invocation_id=None,
                        result=_snapshot_result("Ends"),
                        error=None,
                    )
                )
                if i >= n_forced_drops:
                    client._is_running = False
                    return "stopped"
                return "dropped"

        client._connect_and_serve = fake_connect_and_serve
        client._run_connection()

        live_file = Path(self.tmp.name) / f"case-{max_reconnect_attempts}" / "live.jsonl"
        return call_state["n"], _count_subscription_snapshots(live_file)

    def test_no_reconnect_after_latch_with_max_reconnect_attempts_0(self):
        calls, snapshots = self._run_scenario(max_reconnect_attempts=0)
        self.assertEqual(
            calls, 1,
            "_connect_and_serve must be called exactly once after Ends "
            "latches, regardless of drop reason (max_reconnect_attempts=0)",
        )
        self.assertEqual(
            snapshots, 1,
            "live.jsonl must contain exactly one subscription snapshot "
            "after Ends (max_reconnect_attempts=0)",
        )

    def test_no_reconnect_after_latch_with_max_reconnect_attempts_1(self):
        calls, snapshots = self._run_scenario(max_reconnect_attempts=1)
        self.assertEqual(
            calls, 1,
            "_connect_and_serve must be called exactly once after Ends "
            "latches (max_reconnect_attempts=1) -- proving the fix does "
            "not depend on this cap (SS5.1: the cap cannot bind because "
            "every post-Ends cycle delivers data and resets the counter)",
        )
        self.assertEqual(snapshots, 1)

    def test_no_reconnect_after_latch_with_max_reconnect_attempts_5(self):
        calls, snapshots = self._run_scenario(max_reconnect_attempts=5)
        self.assertEqual(
            calls, 1,
            "_connect_and_serve must be called exactly once after Ends "
            "latches (max_reconnect_attempts=5)",
        )
        self.assertEqual(snapshots, 1)


class NoDuplicateSnapshotAfterEndsEndToEnd(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cache_path = Path(self.tmp.name) / "e2e"
        self.live_file = self.cache_path / "live.jsonl"

    def test_live_jsonl_has_exactly_one_snapshot_and_stops_growing_after_ends(self):
        client = _make_client(
            self.cache_path, reconnect_base=0.01, reconnect_max=0.01,
            max_reconnect_attempts=0,
        )
        n_forced_drop_retry_cycles = 8
        call_state = {"n": 0}

        def fake_connect_and_serve():
            i = call_state["n"]
            call_state["n"] += 1
            if i == 0:
                client._on_message(
                    CompletionMessage(
                        invocation_id=None,
                        result=_snapshot_result("Started"),
                        error=None,
                    )
                )
                client._process_message(
                    "SessionStatus",
                    {"Status": "Finalised", "Started": "Finished"},
                    _ts(),
                )
                client._process_message(
                    "ArchiveStatus", {"Status": "Complete"}, _ts()
                )
                return "dropped"
            client._on_message(
                CompletionMessage(
                    invocation_id=None, result=_snapshot_result("Ends"), error=None
                )
            )
            if i >= n_forced_drop_retry_cycles:
                client._is_running = False
                return "stopped"
            return "dropped"

        client._connect_and_serve = fake_connect_and_serve
        client._run_connection()

        self.assertEqual(
            _count_subscription_snapshots(self.live_file), 1,
            "live.jsonl must contain exactly one subscription snapshot "
            "after Ends, no matter how many subsequent drop/retry attempts "
            "occur",
        )
        self.assertEqual(
            call_state["n"], 1,
            "no reconnect attempt should have happened after the terminal "
            "latch was set -- the file's snapshot count backs this up "
            "directly above, this pins the call count too",
        )


if __name__ == "__main__":
    unittest.main()
