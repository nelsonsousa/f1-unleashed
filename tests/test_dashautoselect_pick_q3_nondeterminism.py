import os
import subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

_DRIVER_NUMS = ["4", "1", "5", "2", "3"]

_CT_ISO = "2026-07-17T15:30:00+00:00"

_PICK_Q3_SCRIPT = f"""
import sys
from datetime import datetime
from app.processing.message_bus import SessionMessageBus
from app.processing.processors.dashboard_autoselect_processor import DashboardAutoSelectProcessor

CT = datetime.fromisoformat({_CT_ISO!r})
NUMS = {_DRIVER_NUMS!r}

bus = SessionMessageBus()
proc = DashboardAutoSelectProcessor(bus, "qualifying")
proc.subscribe()

seen = []
bus.on("dashAutoSelect", lambda data, ct: seen.append(list(data)))

for n in NUMS:
    bus.emit(f"livePosition:{{n}}", {{"dp": 42.0}}, CT)
bus.emit("standings", {{"drivers": [{{"num": n, "position": i + 1}} for i, n in enumerate(NUMS)]}}, CT)
bus.emit("qualifyingPart", 3, CT)
bus.emit("ExtrapolatedClock", {{"Remaining": "00:04:00", "Extrapolating": True}}, CT)
bus.emit("sessionInfo", {{"sessionStatus": "Started"}}, CT)

sys.stdout.write(",".join(seen[0]) if seen else "NONE")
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
    if out == "NONE" or not out:
        return []
    return out.split(",")


class DashAutoSelectPickQ3NondeterministicTieBreak(unittest.TestCase):
    SEED_A = "12345"
    SEED_B = "998877"

    def test_pick_q3_tie_break_is_process_dependent(self):
        pick_a = _run_in_subprocess(_PICK_Q3_SCRIPT, self.SEED_A)
        pick_b = _run_in_subprocess(_PICK_Q3_SCRIPT, self.SEED_B)

        self.assertEqual(len(pick_a), 2, f"seed={self.SEED_A} produced {pick_a!r}, expected a 2-driver pick")
        self.assertEqual(len(pick_b), 2, f"seed={self.SEED_B} produced {pick_b!r}, expected a 2-driver pick")
        self.assertTrue(
            set(pick_a) <= set(_DRIVER_NUMS) and set(pick_b) <= set(_DRIVER_NUMS),
            "sanity check failed: pick contained a driver outside the tied "
            f"candidate pool -- seed={self.SEED_A}: {pick_a}, seed={self.SEED_B}: {pick_b}",
        )

        self.assertEqual(
            pick_a, pick_b,
            "dashboard_autoselect_processor.py's _pick_q3 builds `top5` as a "
            "set[str] and feeds it straight into a stable sort keyed on "
            "track %% (self._dp); when drivers tie on track %% (as all five "
            "do here), the winner depends on set iteration order. Identical "
            "input processed in two separate processes with different (but "
            "fixed) PYTHONHASHSEED values produced a different Q3 "
            f"dashAutoSelect pick:\nseed={self.SEED_A}: {pick_a}\n"
            f"seed={self.SEED_B}: {pick_b}",
        )


if __name__ == "__main__":
    unittest.main()
