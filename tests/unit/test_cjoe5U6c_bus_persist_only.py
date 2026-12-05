import unittest
from datetime import datetime, timezone

from app.processing.message_bus import SessionMessageBus

CT = datetime(2026, 9, 4, 10, 30, 0, tzinfo=timezone.utc)


class PersistOnlyEmit(unittest.TestCase):

    def setUp(self):
        self.bus = SessionMessageBus()
        self.sink = []
        self.topic_calls = []
        self.wild_calls = []
        self.bus.set_persist_sink(lambda t, d, ct: self.sink.append((t, d, ct)))
        self.bus.on("livePosition:1", lambda d, ct: self.topic_calls.append((d, ct)))
        self.bus.tap(lambda t, d, ct: self.wild_calls.append((t, d, ct)))

    def test_ac5_the_sink_receives_topic_data_and_clock_time(self):
        self.bus.emit_persist_only("livePosition:1", {"x": 1}, CT)
        self.assertEqual(self.sink, [("livePosition:1", {"x": 1}, CT)])

    def test_ac5_topic_and_wildcard_handlers_are_not_called(self):
        self.bus.emit_persist_only("livePosition:1", {"x": 1}, CT)
        self.assertEqual(self.topic_calls, [])
        self.assertEqual(self.wild_calls, [])

    def test_ac5_current_input_and_io_outputs_are_untouched(self):
        self.bus._cur_input = "Position.z"
        self.bus.emit_persist_only("livePosition:1", {"x": 1}, CT)
        self.assertEqual(self.bus._cur_input, "Position.z")
        self.assertEqual(self.bus._io_outputs, {})

    def test_ac5_without_a_sink_it_is_a_no_op(self):
        bus = SessionMessageBus()
        bus.emit_persist_only("livePosition:1", {"x": 1}, CT)

    def test_ac5_a_failing_sink_propagates_like_a_normal_emit(self):
        def boom(t, d, ct):
            raise RuntimeError("disk full")

        self.bus.set_persist_sink(boom)
        with self.assertRaises(RuntimeError):
            self.bus.emit_persist_only("livePosition:1", {"x": 1}, CT)
        with self.assertRaises(RuntimeError):
            self.bus.emit("other", {}, CT)

    def test_ac5_ordinary_emit_still_reaches_handlers_and_sink(self):
        self.bus.emit("livePosition:1", {"x": 2}, CT)
        self.assertEqual(len(self.topic_calls), 1)
        self.assertEqual(len(self.wild_calls), 1)
        self.assertEqual(len(self.sink), 1)


if __name__ == "__main__":
    unittest.main()
