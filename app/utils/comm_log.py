import json
import os
import re
import time

_TOPIC = re.compile(r'"topic":\s*"([^"]*)"')
_files: dict = {}


def _families(text: str) -> dict:
    counts: dict = {}
    try:
        for item in json.loads(text).get("data", []):
            family = str(item.get("topic", "")).split(":", 1)[0]
            counts[family] = counts.get(family, 0) + 1
    except Exception:
        pass
    return counts


def log(direction: str, peer, text, component: str | None = None, size: int | None = None) -> None:
    path = os.environ.get("F1U_COMM_LOG")
    if not path:
        return
    try:
        if isinstance(text, bytes):
            text = text.decode("utf-8", "replace")
        match = _TOPIC.search(text[:400])
        fh = _files.get(path)
        if fh is None:
            fh = _files[path] = open(path, "a", buffering=1, encoding="utf-8")
        topic = match.group(1) if match else None
        record = {
            "time": time.time(),
            "component": component or os.environ.get("F1U_COMM_COMPONENT", "app"),
            "direction": direction,
            "peer": str(peer),
            "topic": topic,
            "bytes": size if size is not None else len(text.encode("utf-8")),
            "payload": text[:200],
        }
        if topic == "batch":
            record["families"] = _families(text)
        fh.write(json.dumps(record) + "\n")
    except Exception:
        pass
