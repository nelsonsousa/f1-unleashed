"""Message bus handler exception propagation."""
import unittest
from datetime import datetime, timezone

from app.processing.message_bus import SessionMessageBus


class EmitPropagatesHandlerExceptions(unittest.TestCase):
    def setUp(self):
        self.bus = SessionMessageBus()
        self.t0 = datetime(2026, 7, 18, 10, 0, 0, tzinfo=timezone.utc)

    def test_handler_exception_propagates_out_of_emit(self):
        def _boom(data, clock_time):
            raise RuntimeError("simulated processor bug")

        self.bus.on("TrackStatus", _boom)

        with self.assertRaises(RuntimeError) as ctx:
            self.bus.emit("TrackStatus", {"Status": "1"}, self.t0)
        self.assertIn("simulated processor bug", str(ctx.exception))

    def test_fail_fast_second_handler_for_same_topic_does_not_run(self):
        second_handler_called = []

        def _boom(data, clock_time):
            raise RuntimeError("first handler bug")

        def _second(data, clock_time):
            second_handler_called.append(True)

        self.bus.on("TrackStatus", _boom)
        self.bus.on("TrackStatus", _second)

        with self.assertRaises(RuntimeError):
            self.bus.emit("TrackStatus", {"Status": "1"}, self.t0)

        self.assertEqual(
            second_handler_called, [],
            "a later handler for the same topic ran after an earlier one "
            "raised -- fail-fast was not honoured"
        )

    def test_persist_sink_does_not_run_when_a_handler_raises(self):
        persisted = []

        def _boom(data, clock_time):
            raise RuntimeError("processor bug")

        self.bus.on("TrackStatus", _boom)
        self.bus.set_persist_sink(
            lambda topic, data, clock_time: persisted.append((topic, data))
        )

        with self.assertRaises(RuntimeError):
            self.bus.emit("TrackStatus", {"Status": "1"}, self.t0)

        self.assertEqual(persisted, [], "persist sink ran despite a handler exception")

    def test_wildcard_handler_exception_also_propagates(self):
        def _boom(topic, data, clock_time):
            raise RuntimeError("wildcard handler bug")

        self.bus.tap(_boom)

        with self.assertRaises(RuntimeError):
            self.bus.emit("AnyTopic", {"x": 1}, self.t0)

    def test_handler_exception_is_logged_with_topic_context_before_propagating(self):
        def _boom(data, clock_time):
            raise RuntimeError("simulated processor bug")

        self.bus.on("TrackStatus", _boom)

        with self.assertLogs("app.processing.message_bus", level="ERROR") as log:
            with self.assertRaises(RuntimeError):
                self.bus.emit("TrackStatus", {"Status": "1"}, self.t0)
        self.assertTrue(
            any("TrackStatus" in m for m in log.output),
            f"expected the topic name in the logged error, got: {log.output}"
        )

    def test_handler_for_unrelated_topic_is_unaffected(self):
        received = []
        self.bus.on("Heartbeat", lambda data, ct: received.append(data))
        self.bus.emit("Heartbeat", {"beat": 1}, self.t0)
        self.assertEqual(received, [{"beat": 1}])


if __name__ == "__main__":
    unittest.main()
