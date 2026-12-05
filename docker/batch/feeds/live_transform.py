import json

MALFORMED = {
    "truncated_json": b'{"Type": "CarData.z", "DateTime": "2026-07-18T14:09:59.000Z", "Json": "eJyr',
    "not_json": b"this line is not json at all",
    "nul_byte": b'{"Type": "WeatherData", "DateTime": "2026-07-18T14:09:59.500Z"\x00, "Json": {}}',
}


def _split(data):
    lines = data.split(b"\n")
    trailing = False
    if lines and lines[-1] == b"":
        lines.pop()
        trailing = True
    return lines, trailing


def _join(lines, trailing):
    out = b"\n".join(lines)
    if lines and trailing:
        out += b"\n"
    return out


def _topic_of(line):
    try:
        obj = json.loads(line)
    except (ValueError, UnicodeDecodeError):
        return None
    return obj.get("Type") if isinstance(obj, dict) else None


def truncate(lines, trailing, lines_to_keep):
    return lines[:lines_to_keep], trailing


def drop_topic(lines, trailing, topic, match_z=False):
    wanted = {topic, topic + ".z"} if match_z else {topic}
    return [l for l in lines if _topic_of(l) not in wanted], trailing


def append_malformed(lines, trailing, kind, trailing_newline=True):
    if kind not in MALFORMED:
        raise ValueError("unknown malformed kind: %s" % kind)
    return lines + [MALFORMED[kind]], trailing_newline


def corrupt_line(lines, trailing, index):
    if not 0 <= index < len(lines):
        raise ValueError("corrupt_line index %d out of range (%d lines)" % (index, len(lines)))
    out = list(lines)
    out[index] = out[index][: max(1, len(out[index]) // 2)]
    return out, trailing


OPS = {
    "truncate": lambda l, t, a: truncate(l, t, a["lines"]),
    "drop_topic": lambda l, t, a: drop_topic(l, t, a["topic"], a.get("match_z", False)),
    "append_malformed": lambda l, t, a: append_malformed(l, t, a["kind"], a.get("trailing_newline", True)),
    "corrupt_line": lambda l, t, a: corrupt_line(l, t, a["index"]),
}


def apply_transforms(data, transforms):
    lines, trailing = _split(data)
    for spec in transforms:
        op = spec.get("op")
        if op not in OPS:
            raise ValueError("unknown live transform: %s" % op)
        lines, trailing = OPS[op](lines, trailing, spec)
    return _join(lines, trailing)
