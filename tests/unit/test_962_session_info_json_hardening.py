import json
import sys
import tempfile
import unittest
from pathlib import Path

from app.processing.file_reader import SESSION_INFO_SCAN_LIMIT_BYTES, load_session_info_from_live_jsonl

SI = {"Key": 11330, "Type": "Qualifying", "Name": "Qualifying",
      "StartDate": "2026-07-18T14:00:00", "GmtOffset": "01:00:00",
      "Meeting": {"Name": "British Grand Prix", "Location": "Silverstone"}}
LATER = dict(SI, Type="Race", Name="Race")

DEPTH = 100000
HUGE_INT = "1" * 5000
DEEP_ARRAY = "[" * DEPTH + "]" * DEPTH
DEEP_OBJECT = '{"a":' * DEPTH + "1" + "}" * DEPTH
HUGE_VARIANTS = {
    "bare_int": HUGE_INT,
    "object_value": '{"Type": "Heartbeat", "n": ' + HUGE_INT + "}",
}
DEEP_VARIANTS = {"array": DEEP_ARRAY, "object": DEEP_OBJECT}
HOSTILE_VARIANTS = {**HUGE_VARIANTS, **{"deep_" + k: v for k, v in DEEP_VARIANTS.items()}}


def _env(topic, data):
    return json.dumps({"Type": topic, "DateTime": "2026-07-18T10:00:00.000Z", "Json": data})


def _raw_env(topic, json_literal):
    return '{"Type": "%s", "DateTime": "2026-07-18T10:00:00.000Z", "Json": %s}' % (topic, json_literal)


def _dir_with(*lines: str) -> Path:
    d = Path(tempfile.mkdtemp())
    (d / "live.jsonl").write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
    return d


def _per_variant(cls, stem, variants, make):
    for name, payload in variants.items():
        setattr(cls, "%s_%s" % (stem, name), make(name, payload))
    return cls


POISONED = {
    "huge_int_in_payload": _raw_env("SessionInfo", '{"Key": ' + HUGE_INT + "}"),
    "deep_array_in_payload": _raw_env("SessionInfo", DEEP_ARRAY),
    "deep_object_in_payload": _raw_env("SessionInfo", DEEP_OBJECT),
}


class RuntimeLimitsAreInForce(unittest.TestCase):
    def test_int_digit_limit_is_active_and_below_the_hostile_payload(self):
        limit = sys.get_int_max_str_digits()
        self.assertGreater(limit, 0)
        self.assertLess(limit, len(HUGE_INT))

    def test_huge_int_makes_json_loads_raise_plain_value_error(self):
        with self.assertRaises(ValueError) as ctx:
            json.loads(HUGE_INT)
        self.assertNotIsInstance(ctx.exception, json.JSONDecodeError)


def _fits_cap(name, payload):
    def test(self):
        self.assertLess(len(payload), SESSION_INFO_SCAN_LIMIT_BYTES)
    return test


def _raises_recursion(name, payload):
    def test(self):
        with self.assertRaises(RecursionError):
            json.loads(payload)
    return test


_per_variant(RuntimeLimitsAreInForce, "test_hostile_payload_fits_inside_the_scan_cap", HOSTILE_VARIANTS, _fits_cap)
_per_variant(RuntimeLimitsAreInForce, "test_deep_payload_makes_json_loads_raise_recursion_error", DEEP_VARIANTS, _raises_recursion)


class Ac1HugeIntegerLineIsSkipped(unittest.TestCase):
    def test_exactly_4301_digits_is_skipped(self):
        d = _dir_with("1" * 4301, _env("SessionInfo", SI))
        self.assertEqual(load_session_info_from_live_jsonl(d), SI)


def _skipped_before_valid(name, payload):
    def test(self):
        d = _dir_with(payload, _env("SessionInfo", SI))
        self.assertEqual(load_session_info_from_live_jsonl(d), SI)
    return test


_per_variant(Ac1HugeIntegerLineIsSkipped, "test_huge_int_line_before_session_info_is_skipped", HUGE_VARIANTS, _skipped_before_valid)


class Ac2DeepNestingLineIsSkipped(unittest.TestCase):
    pass


_per_variant(Ac2DeepNestingLineIsSkipped, "test_deeply_nested_line_before_session_info_is_skipped", DEEP_VARIANTS, _skipped_before_valid)


def _alone_gives_empty(name, payload):
    def test(self):
        self.assertEqual(load_session_info_from_live_jsonl(_dir_with(payload)), {})
    return test


class Ac3NoSessionInfoGivesEmptyResult(unittest.TestCase):
    def test_all_hostile_lines_together_give_empty_dict(self):
        d = _dir_with(*HOSTILE_VARIANTS.values())
        self.assertEqual(load_session_info_from_live_jsonl(d), {})

    def test_hostile_lines_mixed_with_ordinary_malformed_lines_give_empty_dict(self):
        d = _dir_with("not json", HUGE_INT, "{broken", DEEP_ARRAY, "123", "[]", DEEP_OBJECT)
        self.assertEqual(load_session_info_from_live_jsonl(d), {})

    def test_hostile_line_without_trailing_newline_gives_empty_dict(self):
        d = Path(tempfile.mkdtemp())
        (d / "live.jsonl").write_bytes(DEEP_ARRAY.encode("utf-8"))
        self.assertEqual(load_session_info_from_live_jsonl(d), {})


_per_variant(Ac3NoSessionInfoGivesEmptyResult, "test_single_hostile_line_only_gives_empty_dict", HOSTILE_VARIANTS, _alone_gives_empty)


def _poisoned_then_valid(name, line):
    def test(self):
        d = _dir_with(line, _env("SessionInfo", LATER))
        self.assertEqual(load_session_info_from_live_jsonl(d), LATER)
    return test


def _poisoned_alone(name, line):
    def test(self):
        self.assertEqual(load_session_info_from_live_jsonl(_dir_with(line)), {})
    return test


def _valid_then_poisoned(name, line):
    def test(self):
        d = _dir_with(_env("SessionInfo", SI), line)
        self.assertEqual(load_session_info_from_live_jsonl(d), SI)
    return test


class Ac4PoisonedSessionInfoEnvelopeIsSkipped(unittest.TestCase):
    pass


_per_variant(Ac4PoisonedSessionInfoEnvelopeIsSkipped, "test_poisoned_envelope_then_valid_session_info_returns_the_valid_one", POISONED, _poisoned_then_valid)
_per_variant(Ac4PoisonedSessionInfoEnvelopeIsSkipped, "test_poisoned_envelope_alone_gives_empty_dict", POISONED, _poisoned_alone)
_per_variant(Ac4PoisonedSessionInfoEnvelopeIsSkipped, "test_valid_session_info_before_poisoned_envelope_still_wins", POISONED, _valid_then_poisoned)


class Ac5BoundaryIsAcceptedNotPreRejected(unittest.TestCase):
    def setUp(self):
        limit = sys.get_int_max_str_digits()
        if limit == 0:
            self.skipTest("int digit limit is unlimited on this runtime")
        self.limit = limit

    def test_integer_at_the_limit_is_accepted_by_json_loads(self):
        self.assertEqual(json.loads("1" * self.limit), int("1" * self.limit))

    def test_line_with_digits_at_the_limit_does_not_change_the_result(self):
        at_limit = '{"Type": "Heartbeat", "n": ' + "1" * self.limit + "}"
        d = _dir_with(at_limit, _env("SessionInfo", SI))
        self.assertEqual(load_session_info_from_live_jsonl(d), SI)

    def test_bare_integer_line_at_the_limit_does_not_change_the_result(self):
        d = _dir_with("1" * self.limit, _env("SessionInfo", SI))
        self.assertEqual(load_session_info_from_live_jsonl(d), SI)

    def test_one_digit_over_the_limit_is_also_skipped_with_same_result(self):
        d = _dir_with("1" * (self.limit + 1), _env("SessionInfo", SI))
        self.assertEqual(load_session_info_from_live_jsonl(d), SI)


if __name__ == "__main__":
    unittest.main()
