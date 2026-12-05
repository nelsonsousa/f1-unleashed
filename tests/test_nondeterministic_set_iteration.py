"""Nondeterministic set iteration."""
import os
import subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

_DRIVER_NUMS = [
    "1", "2", "3", "4", "5", "11", "14", "16", "18", "20",
    "22", "23", "24", "27", "31", "44", "55", "63", "77", "81",
]

_CT_ISO = "2026-07-17T15:30:00+00:00"

_LAP_TIMING_ROSTER_SCRIPT = f"""
import sys
from datetime import datetime
from app.processing.message_bus import SessionMessageBus
from app.processing.processors.timing_processor import TimingProcessor

CT = datetime.fromisoformat({_CT_ISO!r})
NUMS = {_DRIVER_NUMS!r}

bus = SessionMessageBus()
proc = TimingProcessor(bus, "race")
proc.subscribe()
seen = []
bus.tap(lambda topic, data, ct: seen.append(topic)
       if topic.startswith("driverLaps:") else None)
bus.emit("driverList", {{n: {{}} for n in NUMS}}, CT)
bus.emit("sessionStatus", {{"Status": "Started"}}, CT)
sys.stdout.write(",".join(seen))
"""

_LAP_TIMING_CHANGED_SCRIPT = f"""
import sys
from datetime import datetime
from app.processing.message_bus import SessionMessageBus
from app.processing.processors.timing_processor import TimingProcessor

CT = datetime.fromisoformat({_CT_ISO!r})
NUMS = {_DRIVER_NUMS!r}

bus = SessionMessageBus()
proc = TimingProcessor(bus, "practice")
proc.subscribe()
bus.emit("sessionStatus", {{"Status": "Started"}}, CT)
seen = []
bus.tap(lambda topic, data, ct: seen.append(topic)
       if topic.startswith("driverLaps:") else None)
lines = {{n: {{"NumberOfLaps": 2,
             "LastLapTime": {{"Value": "1:30.000", "PersonalFastest": True}}}}
         for n in NUMS}}
bus.emit("TimingData", {{"Lines": lines}}, CT)
sys.stdout.write(",".join(seen))
"""

_FIA_STEWARDS_SCRIPT = f"""
import sys
from datetime import datetime, timedelta
from app.processing.message_bus import SessionMessageBus
from app.processing.processors.fia_stewards_processor import FiaStewardsProcessor

CT = datetime.fromisoformat({_CT_ISO!r})
NUMS = {_DRIVER_NUMS!r}

bus = SessionMessageBus()
proc = FiaStewardsProcessor(bus, "race")
proc.subscribe()
bus.emit("SessionInfo", {{}}, CT)
for i, n in enumerate(NUMS):
    bus.emit("RaceControlMessages", {{"Messages": {{str(i): {{
        "Category": "Flag", "Flag": "BLUE",
        "Message": f"BLUE FLAG FOR CAR {{n}} (ABC)"}}}}}}, CT)

seen = []
bus.tap(lambda topic, data, ct: seen.append(topic)
       if topic.startswith("driverPenalties:") else None)
bus.emit("clock", {{}}, CT + timedelta(seconds=11))
sys.stdout.write(",".join(seen))
"""


def _run_in_subprocess(script: str, hash_seed: str) -> list[str]:
    """Run in subprocess."""
    env = dict(os.environ)
    env["PYTHONHASHSEED"] = hash_seed
    env["PYTHONPATH"] = str(REPO_ROOT)
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    if result.returncode != 0:
        raise AssertionError(
            f"subprocess (PYTHONHASHSEED={hash_seed}) failed:\n{result.stderr}"
        )
    out = result.stdout.strip()
    return out.split(",") if out else []


class NondeterministicSetIterationOrder(unittest.TestCase):

    SEED_A = "12345"
    SEED_B = "998877"

    def test_lap_timing_roster_emit_order_is_process_dependent(self):
        order_a = _run_in_subprocess(_LAP_TIMING_ROSTER_SCRIPT, self.SEED_A)
        order_b = _run_in_subprocess(_LAP_TIMING_ROSTER_SCRIPT, self.SEED_B)

        self.assertEqual(
            sorted(order_a), sorted(order_b),
            "sanity check failed: the two runs did not even emit the same "
            "SET of drivers -- this test no longer isolates the ordering bug",
        )
        self.assertEqual(
            order_a, order_b,
            "lap_timing_processor.py:155 iterates self._roster (a set[str]) "
            "directly; identical input processed in two separate processes "
            "with different (but fixed) PYTHONHASHSEED values produced "
            f"different driverLaps emit order:\nseed={self.SEED_A}: {order_a}\n"
            f"seed={self.SEED_B}: {order_b}",
        )

    def test_lap_timing_changed_drivers_emit_order_is_process_dependent(self):
        order_a = _run_in_subprocess(_LAP_TIMING_CHANGED_SCRIPT, self.SEED_A)
        order_b = _run_in_subprocess(_LAP_TIMING_CHANGED_SCRIPT, self.SEED_B)

        self.assertEqual(
            sorted(order_a), sorted(order_b),
            "sanity check failed: the two runs did not even emit the same "
            "SET of drivers -- this test no longer isolates the ordering bug",
        )
        self.assertEqual(
            order_a, order_b,
            "lap_timing_processor.py:219 iterates `changed` (a set[str]) "
            "built during _handle_timing; identical input processed in two "
            "separate processes with different (but fixed) PYTHONHASHSEED "
            f"values produced different driverLaps emit order:\n"
            f"seed={self.SEED_A}: {order_a}\nseed={self.SEED_B}: {order_b}",
        )

    def test_fia_stewards_emit_order_is_process_dependent(self):
        order_a = _run_in_subprocess(_FIA_STEWARDS_SCRIPT, self.SEED_A)
        order_b = _run_in_subprocess(_FIA_STEWARDS_SCRIPT, self.SEED_B)

        self.assertEqual(
            sorted(order_a), sorted(order_b),
            "sanity check failed: the two runs did not even emit the same "
            "SET of drivers -- this test no longer isolates the ordering bug",
        )
        self.assertEqual(
            order_a, order_b,
            "fia_stewards_processor.py:201 iterates "
            "`set(by_driver) | set(self._last_emit)`; identical input "
            "processed in two separate processes with different (but "
            "fixed) PYTHONHASHSEED values produced different "
            f"driverPenalties emit order:\nseed={self.SEED_A}: {order_a}\n"
            f"seed={self.SEED_B}: {order_b}",
        )


if __name__ == "__main__":
    unittest.main()
