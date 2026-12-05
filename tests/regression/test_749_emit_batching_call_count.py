"""749 emit batching call count."""
import unittest

from tests.unit.live_processors_support import Rig, circle_at

N_CARS = 20
CAR_NUMS = [str(n) for n in range(1, N_CARS + 1)]
T = 10000

EMIT_CALL_MAX = 2


class _Counted(Rig):
    def __init__(self):
        super().__init__(position=True, telemetry=True)
        self.single = {"livePosition": 0, "liveTelemetry": 0}
        self.batches = 0
        real_emit = self.bus.emit
        real_batch = self.bus.emit_batch

        def emit(topic, data, clock_time):
            for prefix in self.single:
                if topic.startswith(prefix):
                    self.single[prefix] += 1
            real_emit(topic, data, clock_time)

        def emit_batch(items, clock_time):
            self.batches += 1
            real_batch(items, clock_time)

        self.bus.emit = emit
        self.bus.emit_batch = emit_batch


class EmitCallCountScalesWithFramesNotCars(unittest.TestCase):
    def rig(self):
        r = _Counted()
        self.addCleanup(r.close)
        return r

    def test_one_position_frame_emits_all_cars_in_one_batch(self):
        r = self.rig()
        entries = {}
        for i, num in enumerate(CAR_NUMS):
            x, y = circle_at(100.0 + 10 * i)
            entries[num] = {"X": round(x * 10, 1), "Y": round(y * 10, 1), "Z": 1}
        r.pos_many(T, entries)
        self.assertEqual(len([t for t in r.topics() if t.startswith("livePosition:")]), N_CARS)
        self.assertEqual(r.single["livePosition"], 0)
        self.assertLessEqual(r.batches, EMIT_CALL_MAX)

    def test_one_car_data_frame_emits_all_cars_in_one_batch(self):
        r = self.rig()
        r.car_many(T, {num: {"Channels": {"2": 200.0 + i, "4": 50, "5": 0}}
                       for i, num in enumerate(CAR_NUMS)})
        self.assertEqual(len([t for t in r.topics() if t.startswith("liveTelemetry:")]), N_CARS)
        self.assertEqual(r.single["liveTelemetry"], 0)
        self.assertLessEqual(r.batches, EMIT_CALL_MAX)

    def test_car_data_frame_with_no_cars_emits_nothing(self):
        r = self.rig()
        r.car_many(T, {})
        self.assertEqual([t for t in r.topics() if t.startswith("liveTelemetry:")], [])
        self.assertEqual(r.batches, 0)


if __name__ == "__main__":
    unittest.main()
