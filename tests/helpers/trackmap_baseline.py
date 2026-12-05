"""Trackmap baseline."""
from __future__ import annotations

import argparse
import json
import sys
import traceback
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

REFERENCE_DIR = Path("/workspace/docs/reference/FIA/tracks/2026")

REF15 = (
    "2026-australian-gp-circuit-map-doc5.pdf",
    "2026-austria-gp-circuit-map-doc7.pdf",
    "2026-bahrain-gp-circuit-map-doc5.pdf",
    "2026-barcelona-gp-circuit-map-doc8.pdf",
    "2026-belgium-gp-circuit-map-doc7.pdf",
    "2026-britain-gp-circuit-map-doc6.pdf",
    "2026-canada-gp-circuit-map-doc9-v2.pdf",
    "2026-china-gp-circuit-map-doc7.pdf",
    "2026-hungary-gp-circuit-map-doc5.pdf",
    "2026-italy-gp-circuit-map-doc6.pdf",
    "2026-japan-gp-circuit-map-doc6.pdf",
    "2026-miami-gp-circuit-map-doc5.pdf",
    "2026-monaco-gp-circuit-map-doc7.pdf",
    "2026-netherlands-gp-circuit-map-doc6.pdf",
    "2026-spain-gp-circuit-map.pdf",
)
NEW4 = (
    "2026-azerbaijan-gp-circuit-map-doc8.pdf",
    "2026-singapore-gp-circuit-map-doc7.pdf",
    "2026-united-states-gp-circuit-map-doc7.pdf",
    "2026-mexico-gp-circuit-map-doc7.pdf",
)
SETS = {"ref15": REF15, "new4": NEW4}
DROPPED_MARKER_KEYS = ("SC1", "SC2")


def _jsonable(o):
    if hasattr(o, "tolist"):
        return o.tolist()
    if hasattr(o, "item"):
        return o.item()
    if isinstance(o, tuple):
        return list(o)
    raise TypeError(type(o))


def dumps(obj) -> str:
    return json.dumps(obj, sort_keys=True, indent=1, default=_jsonable)


def build_one(name: str) -> dict:
    from app.services.trackmap_pure import build_track_map as b
    pdf = str(REFERENCE_DIR / name)
    try:
        track_object, page = b.run_stages(pdf)
        svg, metadata, _ = b.assemble(track_object, pdf, page.page_index)
    except Exception:
        return {"name": name, "error": traceback.format_exc().strip().splitlines()[-1]}
    markers = dict(track_object["trackMarkers"])
    return {"name": name, "svg": svg, "metadata": dumps(metadata),
            "markers": dumps(markers), "ambiguity": dumps(track_object.get("trackMarkerAmbiguity"))}


def strip_sc(markers_json: str) -> str:
    data = json.loads(markers_json)
    for key in DROPPED_MARKER_KEYS:
        if data.get(key) is None:
            data.pop(key, None)
    return dumps(data)


def _run_all(names):
    with ProcessPoolExecutor(max_workers=4) as pool:
        return list(pool.map(build_one, names))


def capture(outdir: Path, names) -> int:
    outdir.mkdir(parents=True, exist_ok=True)
    for r in _run_all(names):
        stem = r["name"][:-4]
        if "error" in r:
            (outdir / f"{stem}.error.txt").write_text(r["error"] + "\n")
            print("ERROR", r["name"], r["error"])
            continue
        (outdir / f"{stem}.svg").write_text(r["svg"])
        (outdir / f"{stem}.metadata.json").write_text(r["metadata"])
        (outdir / f"{stem}.markers.json").write_text(r["markers"])
        (outdir / f"{stem}.ambiguity.json").write_text(r["ambiguity"])
        print("OK", r["name"])
    return 0


def compare(outdir: Path, names) -> int:
    bad = 0
    for r in _run_all(names):
        stem = r["name"][:-4]
        if "error" in r:
            print("DIFF", r["name"], "now raises:", r["error"])
            bad += 1
            continue
        diffs = []
        if r["svg"] != (outdir / f"{stem}.svg").read_text():
            diffs.append("svg")
        if r["metadata"] != (outdir / f"{stem}.metadata.json").read_text():
            diffs.append("metadata")
        if strip_sc(r["markers"]) != strip_sc((outdir / f"{stem}.markers.json").read_text()):
            diffs.append("trackMarkers")
        if r["ambiguity"] != (outdir / f"{stem}.ambiguity.json").read_text():
            diffs.append("trackMarkerAmbiguity")
        print("SAME" if not diffs else f"DIFF {','.join(diffs)}", r["name"])
        bad += bool(diffs)
    return 1 if bad else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=("capture", "compare"))
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--set", choices=tuple(SETS), default="ref15")
    args = ap.parse_args(argv)
    names = SETS[args.set]
    return (capture if args.mode == "capture" else compare)(args.outdir, names)


if __name__ == "__main__":
    sys.exit(main())
