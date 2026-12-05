import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.processing.preprocessor import SessionPreProcessor

FIXTURE_DIR = Path(__file__).parent.parent / "fixtures" / "malformed_live_jsonl"

_EXPECTED_KEY = 11330


def _make_session(root: Path, fixture_name: str) -> Path:
    """Make session."""
    sess = root / "2026" / "1290_Test_GP" / f"{_EXPECTED_KEY}_Race"
    sess.mkdir(parents=True)

    fixture_bytes = (FIXTURE_DIR / fixture_name).read_bytes()
    with open(sess / "live.jsonl", "wb") as f:
        f.write(fixture_bytes)
    return sess


class Wb4MalformedJsonlFixtures(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())

    async def _run(self, fixture_name: str):
        """Run."""
        sess = _make_session(self.root, fixture_name)
        with mock.patch("app.processing.database.transient_db_path",
                        return_value=self.root / f"{fixture_name}.db"):
            p = SessionPreProcessor(sess, "Race")
            raised = None
            try:
                await p.run()
            except Exception as e:
                raised = e
            return p, raised


    async def test_non_utf8_bytes_raises_and_marks_build_failed(self):
        p, raised = await self._run("non_utf8_bytes.jsonl")

        self.assertIsNotNone(
            raised,
            "non_utf8_bytes.jsonl must propagate an exception out of run() -- "
            "it is the one fixture that reaches WB-4's own catch/raise path"
        )
        self.assertIsInstance(raised, UnicodeDecodeError)
        self.assertTrue(
            p.failed,
            "run() must set self.failed=True before re-raising (WB-4 contract)"
        )
        self.assertEqual(
            p._db.get_meta("status"), "error",
            "run() must persist status=error before re-raising (WB-4 contract)"
        )
        p._db.close()


    async def test_truncated_final_line_is_dropped_not_fatal(self):
        p, raised = await self._run("truncated_final_line.jsonl")
        self.assertIsNone(raised)
        self.assertFalse(p.failed)
        self.assertEqual(p._db.get_meta("status"), "complete")
        self.assertEqual(p._db.get_meta("message_count"), "2")
        p._db.close()

    async def test_missing_type_field_is_processed_as_unrouted_topic_not_fatal(self):
        p, raised = await self._run("missing_type_field.jsonl")
        self.assertIsNone(raised)
        self.assertFalse(p.failed)
        self.assertEqual(p._db.get_meta("status"), "complete")
        self.assertEqual(p._db.get_meta("message_count"), "4")
        p._db.close()

    async def test_invalid_base64_z_payload_entry_is_dropped_not_fatal(self):
        p, raised = await self._run("invalid_base64_z_payload.jsonl")
        self.assertIsNone(raised)
        self.assertFalse(p.failed)
        self.assertEqual(p._db.get_meta("status"), "complete")
        self.assertEqual(p._db.get_meta("message_count"), "1")
        p._db.close()

    async def test_invalid_zlib_z_payload_entry_is_dropped_not_fatal(self):
        p, raised = await self._run("invalid_zlib_z_payload.jsonl")
        self.assertIsNone(raised)
        self.assertFalse(p.failed)
        self.assertEqual(p._db.get_meta("status"), "complete")
        self.assertEqual(p._db.get_meta("message_count"), "1")
        p._db.close()

    async def test_z_payload_decompresses_to_non_json_entry_is_dropped_not_fatal(self):
        p, raised = await self._run("z_payload_decompresses_to_non_json.jsonl")
        self.assertIsNone(raised)
        self.assertFalse(p.failed)
        self.assertEqual(p._db.get_meta("status"), "complete")
        self.assertEqual(p._db.get_meta("message_count"), "1")
        p._db.close()

    async def test_unparseable_datetime_entries_are_dropped_not_fatal(self):
        p, raised = await self._run("unparseable_datetime.jsonl")
        self.assertIsNone(raised)
        self.assertFalse(p.failed)
        self.assertEqual(p._db.get_meta("status"), "complete")
        self.assertEqual(p._db.get_meta("message_count"), "3")
        p._db.close()

    async def test_embedded_null_byte_line_is_dropped_not_fatal(self):
        p, raised = await self._run("embedded_null_byte.jsonl")
        self.assertIsNone(raised)
        self.assertFalse(p.failed)
        self.assertEqual(p._db.get_meta("status"), "complete")
        self.assertEqual(p._db.get_meta("message_count"), "3")
        p._db.close()

    async def test_empty_file_builds_degenerate_but_valid(self):
        p, raised = await self._run("empty_file.jsonl")
        self.assertIsNone(raised)
        self.assertFalse(p.failed)
        self.assertEqual(p._db.get_meta("status"), "complete")
        self.assertEqual(p._db.get_meta("message_count"), "0")
        p._db.close()

    async def test_single_truncated_line_builds_degenerate_but_valid(self):
        p, raised = await self._run("single_truncated_line.jsonl")
        self.assertIsNone(raised)
        self.assertFalse(p.failed)
        self.assertEqual(p._db.get_meta("status"), "complete")
        self.assertEqual(p._db.get_meta("message_count"), "0")
        p._db.close()

    async def test_corrupted_line_in_middle_is_dropped_not_fatal(self):
        p, raised = await self._run("corrupted_line_in_middle.jsonl")
        self.assertIsNone(raised)
        self.assertFalse(p.failed)
        self.assertEqual(p._db.get_meta("status"), "complete")
        self.assertEqual(p._db.get_meta("message_count"), "4")
        p._db.close()

    async def test_mixed_line_endings_all_lines_processed_not_fatal(self):
        p, raised = await self._run("mixed_line_endings.jsonl")
        self.assertIsNone(raised)
        self.assertFalse(p.failed)
        self.assertEqual(p._db.get_meta("status"), "complete")
        self.assertEqual(p._db.get_meta("message_count"), "5")
        p._db.close()


    async def test_fixture_as_provided_now_processes_normally_no_workaround_needed(self):
        p, raised = await self._run("corrupted_line_in_middle.jsonl")
        self.assertIsNone(raised)
        self.assertFalse(p.failed)
        self.assertEqual(p._db.get_meta("status"), "complete")
        self.assertEqual(
            p._db.get_meta("message_count"), "4",
            "as-provided (no synthetic prefix, no Key on the fixture's own "
            "SessionInfo line), every well-formed line is now processed -- "
            "the universal gate has no Key requirement at all, closing the "
            "fixture-generation gap the old Key-matching gate created"
        )
        p._db.close()


if __name__ == "__main__":
    unittest.main()
