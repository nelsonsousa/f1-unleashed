import argparse
import copy
import json
import re
import sys

ABSENT = "<absent>"


def _drop(obj, parts):
    if not parts:
        return
    head, rest = parts[0], parts[1:]
    if isinstance(obj, dict):
        keys = list(obj.keys()) if head == "*" else ([head] if head in obj else [])
        for k in keys:
            if rest:
                _drop(obj[k], rest)
            else:
                del obj[k]
    elif isinstance(obj, list):
        if head == "*":
            for item in obj:
                _drop(item, rest)


def _sort(obj, parts):
    if not parts:
        if isinstance(obj, list):
            obj.sort(key=lambda v: json.dumps(v, sort_keys=True))
        return
    head, rest = parts[0], parts[1:]
    if isinstance(obj, dict):
        for k in (list(obj.keys()) if head == "*" else ([head] if head in obj else [])):
            _sort(obj[k], rest)
    elif isinstance(obj, list) and head == "*":
        for item in obj:
            _sort(item, rest)


def _regex(obj, rules):
    if isinstance(obj, dict):
        return {k: _regex(v, rules) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_regex(v, rules) for v in obj]
    if isinstance(obj, str):
        for rule in rules:
            obj = re.sub(rule["pattern"], rule["replace"], obj)
    return obj


def normalise(obj, spec=None):
    spec = spec or {}
    out = copy.deepcopy(obj)
    for path in spec.get("drop", []):
        _drop(out, path.split("."))
    for path in spec.get("sort", []):
        _sort(out, path.split("."))
    if spec.get("regex"):
        out = _regex(out, spec["regex"])
    return out


def _walk(path, exp, act, diffs):
    if isinstance(exp, dict) and isinstance(act, dict):
        for k in sorted(set(exp) | set(act)):
            child = "%s.%s" % (path, k) if path else str(k)
            if k not in act:
                diffs.append((child, exp[k], ABSENT))
            elif k not in exp:
                diffs.append((child, ABSENT, act[k]))
            else:
                _walk(child, exp[k], act[k], diffs)
    elif isinstance(exp, list) and isinstance(act, list):
        for i in range(max(len(exp), len(act))):
            child = "%s[%d]" % (path, i)
            if i >= len(act):
                diffs.append((child, exp[i], ABSENT))
            elif i >= len(exp):
                diffs.append((child, ABSENT, act[i]))
            else:
                _walk(child, exp[i], act[i], diffs)
    elif exp != act or type(exp) is not type(act):
        diffs.append((path or "<root>", exp, act))


def compare(expected, actual, spec=None):
    diffs = []
    _walk("", normalise(expected, spec), normalise(actual, spec), diffs)
    return diffs


def format_diffs(diffs):
    return "\n".join("%s: expected %s, actual %s" % (p, json.dumps(e, sort_keys=True),
                                                      json.dumps(a, sort_keys=True))
                     for p, e, a in diffs)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Compare an actual results file to an expectation")
    ap.add_argument("expected")
    ap.add_argument("actual")
    ap.add_argument("--normalisers", help="JSON file with drop/sort/regex rules")
    args = ap.parse_args(argv)
    with open(args.expected) as f:
        expected = json.load(f)
    with open(args.actual) as f:
        actual = json.load(f)
    spec = None
    if args.normalisers:
        with open(args.normalisers) as f:
            spec = json.load(f)
    diffs = compare(expected, actual, spec)
    if diffs:
        print(format_diffs(diffs))
        print("MISMATCH: %d difference(s)" % len(diffs))
        return 1
    print("MATCH")
    return 0


if __name__ == "__main__":
    sys.exit(main())
