import asyncio
import unittest

from tests.integration.test_live_processors_1065 import family
from tests.unit.live_processors_support import (
    POSITION_KEYS,
    run_preprocessor,
    session_messages,
)


class PositionRowKeysThroughThePreprocessor(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows, _ = asyncio.run(run_preprocessor(
            session_messages(), record_topics=("livePosition:",)))

    def test_every_stored_position_row_has_the_old_keys_plus_mdp(self):
        rows = family(self.rows, "livePosition:")
        self.assertGreater(len(rows), 100)
        for _o, _t, d in rows:
            self.assertEqual(set(d), POSITION_KEYS)

    def test_mdp_equals_dp_wherever_dp_is_present(self):
        with_dp = [d for _o, _t, d in family(self.rows, "livePosition:") if d["dp"] is not None]
        self.assertGreater(len(with_dp), 50)
        for d in with_dp:
            self.assertEqual(d["mdp"], d["dp"])


if __name__ == "__main__":
    unittest.main()
