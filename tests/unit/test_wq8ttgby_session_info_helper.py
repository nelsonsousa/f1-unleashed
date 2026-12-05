import json
import tempfile
import tracemalloc
import unittest
from pathlib import Path

from app.processing.file_reader import load_session_info_from_live_jsonl

MIB = 1024 * 1024
SI = {"Key": 11330, "Type": "Qualifying", "Name": "Qualifying",
      "StartDate": "2026-07-18T14:00:00", "GmtOffset": "01:00:00",
      "Meeting": {"Name": "British Grand Prix", "Location": "Silverstone"}}


def _env(topic, data, dt="2026-07-18T10:00:00.000Z"):
    return json.dumps({"Type": topic, "DateTime": dt, "Json": data})


def _dir_with(raw: bytes) -> Path:
    d = Path(tempfile.mkdtemp())
    (d / "live.jsonl").write_bytes(raw)
    return d


def _lines(*lines: str) -> bytes:
    return ("\n".join(lines) + "\n").encode("utf-8")


class NonDictEnvelopeLinesAreSkipped(unittest.TestCase):
    def _assert_skipped(self, junk: str):
        d = _dir_with(_lines(junk, _env("SessionInfo", SI)))
        self.assertEqual(load_session_info_from_live_jsonl(d), SI, f"junk line {junk!r}")

    def test_integer_line_is_skipped(self):
        self._assert_skipped("123")

    def test_empty_list_line_is_skipped(self):
        self._assert_skipped("[]")

    def test_list_of_envelopes_line_is_skipped(self):
        self._assert_skipped(json.dumps([{"Type": "SessionInfo", "Json": {"Type": "Race"}}]))

    def test_string_line_is_skipped(self):
        self._assert_skipped('"SessionInfo"')

    def test_null_line_is_skipped(self):
        self._assert_skipped("null")

    def test_boolean_line_is_skipped(self):
        self._assert_skipped("true")

    def test_only_non_dict_lines_give_empty_dict(self):
        d = _dir_with(_lines("123", "[]", "null"))
        self.assertEqual(load_session_info_from_live_jsonl(d), {})


class UndecodableBytes(unittest.TestCase):
    def test_non_utf8_bytes_without_session_info_give_empty_dict_not_exception(self):
        raw = b'{"Type": "Heartbeat", "Json": "\xff\xfe\xfa"}\n'
        self.assertEqual(load_session_info_from_live_jsonl(_dir_with(raw)), {})

    def test_non_utf8_bytes_before_session_info_do_not_raise(self):
        raw = b'\xff\xfe\xfa\xfb\n' + _lines(_env("SessionInfo", SI))
        result = load_session_info_from_live_jsonl(_dir_with(raw))
        self.assertIsInstance(result, dict)
        self.assertIn(result, ({}, SI))

    def test_non_utf8_bytes_after_session_info_do_not_raise(self):
        raw = _lines(_env("SessionInfo", SI)) + b'\xff\xfe\xfa\xfb\n'
        result = load_session_info_from_live_jsonl(_dir_with(raw))
        self.assertIsInstance(result, dict)
        self.assertIn(result, ({}, SI))


class FirstEnvelopeSemantics(unittest.TestCase):
    def test_first_of_several_session_info_envelopes_wins(self):
        later = dict(SI, Type="Race", Name="Race")
        d = _dir_with(_lines(_env("Heartbeat", {}), _env("SessionInfo", SI), _env("SessionInfo", later)))
        self.assertEqual(load_session_info_from_live_jsonl(d), SI)

    def test_session_info_after_many_other_topics_is_found(self):
        rows = [_env("TimingData", {"i": i}) for i in range(500)] + [_env("SessionInfo", SI)]
        self.assertEqual(load_session_info_from_live_jsonl(_dir_with(_lines(*rows))), SI)

    def test_crlf_line_endings_are_handled(self):
        raw = (_env("Heartbeat", {}) + "\r\n" + _env("SessionInfo", SI) + "\r\n").encode("utf-8")
        self.assertEqual(load_session_info_from_live_jsonl(_dir_with(raw)), SI)

    def test_non_ascii_session_info_is_decoded(self):
        si = dict(SI, Meeting={"Name": "Gran Premio de Espana Sao Paulo", "Location": "Sao Paulo éç"})
        raw = _lines(json.dumps({"Type": "SessionInfo", "Json": si}, ensure_ascii=False))
        self.assertEqual(load_session_info_from_live_jsonl(_dir_with(raw)), si)

    def test_envelope_without_json_key_gives_empty_dict(self):
        d = _dir_with(_lines(json.dumps({"Type": "SessionInfo", "DateTime": "x"})))
        self.assertEqual(load_session_info_from_live_jsonl(d), {})

    def test_session_info_json_list_gives_empty_dict(self):
        self.assertEqual(load_session_info_from_live_jsonl(_dir_with(_lines(_env("SessionInfo", [1, 2])))), {})

    def test_zero_byte_file_gives_empty_dict(self):
        self.assertEqual(load_session_info_from_live_jsonl(_dir_with(b"")), {})

    def test_truncated_session_info_last_line_without_newline_gives_empty_dict(self):
        raw = _lines(_env("Heartbeat", {})) + _env("SessionInfo", SI).encode("utf-8")[:40]
        self.assertEqual(load_session_info_from_live_jsonl(_dir_with(raw)), {})

    def test_complete_session_info_last_line_without_trailing_newline_is_found(self):
        raw = _lines(_env("Heartbeat", {})) + _env("SessionInfo", SI).encode("utf-8")
        self.assertEqual(load_session_info_from_live_jsonl(_dir_with(raw)), SI)

    def test_stale_subscribe_json_next_to_live_jsonl_is_ignored(self):
        d = _dir_with(_lines(_env("SessionInfo", SI)))
        (d / "subscribe.json").write_text(json.dumps({"SessionInfo": dict(SI, Type="Race")}))
        self.assertEqual(load_session_info_from_live_jsonl(d), SI)

    def test_missing_live_jsonl_with_subscribe_json_gives_empty_dict(self):
        d = Path(tempfile.mkdtemp())
        (d / "subscribe.json").write_text(json.dumps({"SessionInfo": SI}))
        self.assertEqual(load_session_info_from_live_jsonl(d), {})


class ReadIsBounded(unittest.TestCase):
    def _filler(self, total_bytes: int) -> list[str]:
        row = _env("TimingData", {"pad": "x" * 900})
        return [row] * (total_bytes // (len(row) + 1) + 1)

    def test_session_info_within_first_few_hundred_kib_is_found(self):
        rows = self._filler(200 * 1024) + [_env("SessionInfo", SI)]
        self.assertEqual(load_session_info_from_live_jsonl(_dir_with(_lines(*rows))), SI)

    def test_session_info_beyond_two_mib_is_not_found(self):
        rows = self._filler(2 * MIB + 64 * 1024) + [_env("SessionInfo", SI)]
        self.assertEqual(load_session_info_from_live_jsonl(_dir_with(_lines(*rows))), {})

    def test_single_over_long_first_line_holding_the_session_info_is_not_returned(self):
        big = dict(SI, Pad="x" * (3 * MIB))
        self.assertEqual(load_session_info_from_live_jsonl(_dir_with(_lines(_env("SessionInfo", big)))), {})

    def test_over_long_line_before_session_info_hides_it(self):
        raw = _lines("x" * (3 * MIB), _env("SessionInfo", SI))
        self.assertEqual(load_session_info_from_live_jsonl(_dir_with(raw)), {})

    def test_peak_memory_stays_bounded_on_a_single_eight_mib_line(self):
        d = _dir_with(b"x" * (8 * MIB))
        tracemalloc.start()
        try:
            self.assertEqual(load_session_info_from_live_jsonl(d), {})
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        self.assertLess(peak, 4 * MIB, f"peak {peak} bytes: an unbounded line read")


if __name__ == "__main__":
    unittest.main()
