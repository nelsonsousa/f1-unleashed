"""Run extraction."""
from __future__ import annotations

import argparse
import glob
import json
import logging
import sys
import time
from pathlib import Path

import numpy as np

from app.services.trackmap.centerline_extractor import extract_black_triangle_family
from app.services.trackmap.centerline_extractor_v4 import (
    centerline_point, extract_v4_from_black_triangles)
from app.services.trackmap_pure.build_track_map import assemble, run_stages
from app.services.trackmap_pure.cut_and_scale_centerline import _cut_at_control
from app.services.trackmap_pure.extract_centerline import _is_black_centerline_triangle
from app.services.trackmap_pure.extract_direction import orient_to_travel
from app.trackmap_core.medial_axis import loop_length as loop_length_pt
from app.services.trackmap_pure.smooth_centerline import DS_GRID_M, curvature, loop_len

logger = logging.getLogger("trackmap_pure.run_extraction")

TRACKS = ("australian", "austria", "barcelona", "belgium", "britain", "canada", "china",
          "hungary", "italy", "japan", "miami", "monaco", "netherlands", "spain")
REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_PDF_DIR = REPO_ROOT.parent.parent / "docs" / "reference" / "FIA" / "tracks" / "2026"
STRAIGHT_CHORD_ARC = 0.99995
STRAIGHT_MIN_ARC_M = 150.0
STRAIGHT_TRIM_M = 60.0


def pdf_for(slug: str, pdf_dir: Path) -> str:
    matches = sorted(glob.glob(str(pdf_dir / f"*{slug}*.pdf")))
    if len(matches) != 1:
        raise FileNotFoundError(f"{slug}: expected exactly 1 PDF in {pdf_dir}, found {matches}")
    return matches[0]


def _v4_sides(track_object: dict, pdf_path: str, page_elements: list) -> tuple:
    black_elements = [o for o in page_elements if _is_black_centerline_triangle(o)]
    black = extract_black_triangle_family(black_elements)
    v4 = extract_v4_from_black_triangles(black, "check")
    lo, hi = v4.track_index_span
    even_all, odd_all = black[0::2], black[1::2]
    sides = {}
    for name, all_t, kept_t in (("even", even_all, v4.even_triangles), ("odd", odd_all, v4.odd_triangles)):
        kept = {id(t) for t in kept_t}
        sides[name] = [centerline_point(all_t[k]) for k in range(lo // 2, hi // 2 + 1)
                       if k < len(all_t) and id(all_t[k]) in kept]
    return sides


def _straight_runs(pts_m: np.ndarray) -> list:
    seg = np.linalg.norm(np.diff(pts_m, axis=0), axis=1)
    ds_prev = np.concatenate([[0.0], seg])
    runs, n, i = [], len(pts_m), 0
    while i < n:
        j, best = i + 2, None
        while j < n:
            a = ds_prev[i + 1:j + 1].sum()
            c = np.linalg.norm(pts_m[j] - pts_m[i])
            if a > 0 and c / a >= STRAIGHT_CHORD_ARC:
                if a >= STRAIGHT_MIN_ARC_M:
                    best = (i, j)
                j += 1
            else:
                break
        if best:
            runs.append(best)
            i = best[1]
        else:
            i += 1
    return runs


def _sigma_kappa(track_object: dict, v4_even_m: np.ndarray) -> float | None:
    grid = np.array([[p["x"], p["y"]] for p in track_object["centerline"]["points"]]) \
        * track_object["metersPerPt"]
    k = curvature(grid, loop_len(grid) / len(grid))
    L = loop_len(grid)
    s = np.arange(len(grid)) * (L / len(grid))
    seg = np.linalg.norm(np.diff(v4_even_m, axis=0), axis=1)
    arc = np.concatenate([[0.0], np.cumsum(seg)])
    Lv = loop_len(v4_even_m)
    vals = []
    for i, j in _straight_runs(v4_even_m):
        a, b = arc[i] / Lv * L + STRAIGHT_TRIM_M, arc[min(j, len(arc) - 1)] / Lv * L - STRAIGHT_TRIM_M
        if b - a < STRAIGHT_TRIM_M:
            continue
        m = (s >= a) & (s <= b)
        if m.sum() >= 10:
            vals.append(float(np.sqrt(np.mean(k[m] ** 2))))
    return float(np.median(vals)) if vals else None


def check_row(slug: str, track_object: dict, pdf_path: str, page_elements: list) -> dict:
    info = track_object["centerlineExtraction"]
    check = track_object["centerlineLengthCheck"]
    tm = track_object["trackMarkers"]
    td = track_object["trackData"]
    sec = td["sectorLength"]
    tl = float(td["trackLength"])
    targets = {"S1": sec["S1"]["length"], "S2": sec["S1"]["length"] + sec["S2"]["length"]}
    mk_err = {m: tm[m]["arcLengthM"] - targets[m] for m in ("S1", "S2") if tm.get(m)}

    sides = _v4_sides(track_object, pdf_path, page_elements)
    even_pt = np.array(sides["even"])
    odd_pt = np.array(sides["odd"])
    l_prod_pt = (loop_length_pt(even_pt) + loop_length_pt(odd_pt)) / 2.0
    mpp_prod = tl / l_prod_pt
    control = (tm["controlLine"]["position"]["x"], tm["controlLine"]["position"]["y"])
    even_pts = [tuple(p) for p in even_pt]
    even_o = orient_to_travel(even_pts, control, track_object["directionOfTravel"])
    even_cut = np.array(_cut_at_control(even_o, control)) * mpp_prod

    pub = {"S1": sec["S1"]["length"], "S2": sec["S2"]["length"], "S3": sec["S3"]["length"]}

    def sector_err(lengths):
        return {k: 100.0 * (lengths[k] - pub[k]) / pub[k] for k in pub}

    err_before = sector_err(check["sectorLengthsBeforeRefineM"])
    err_after = sector_err(check["sectorLengthsAfterRefineM"])
    return {
        "track": slug,
        "cycle_equals_graph": info["n_cycle"] == info["n_graph"],
        "cycle": info["n_cycle"], "branch_nodes": info["n_branch"],
        "self_crossings": info["selfCrossings"],
        "loop_raw_vs_v4_production_pct": 100.0 * (info["loopLengthRawPt"] / l_prod_pt - 1.0),
        "loop_final_m": check["lengthAfterRefineM"], "published_m": tl,
        "residual_m": check["residualM"], "scale_factor": check["scaleFactor"],
        "dL_pct_before_refine": 100.0 * (check["lengthBeforeRefineM"] - tl) / tl,
        "marker_arc_minus_published_m": mk_err,
        "sector_err_pct_before_refine": err_before,
        "sector_spread_pp_before_refine": max(err_before.values()) - min(err_before.values()),
        "sector_err_pct_after_refine": err_after,
        "sector_spread_pp_after_refine": max(err_after.values()) - min(err_after.values()),
        "sigma_kappa_tau6": _sigma_kappa(track_object, even_cut),
        "clearance_pt": info.get("clearance_pt"),
        "points": len(track_object["centerline"]["points"]),
    }


def run_track(slug: str, pdf_dir: Path, out_dir: Path) -> dict:
    pdf = pdf_for(slug, pdf_dir)
    t0 = time.time()
    track_object, page = run_stages(pdf)
    svg, metadata, rendered = assemble(track_object, pdf, page.page_index)
    target = out_dir / slug
    target.mkdir(parents=True, exist_ok=True)
    (target / "trackMap.svg").write_text(svg)
    (target / "trackMetadata.json").write_text(json.dumps(metadata, indent=2))
    row = check_row(slug, track_object, pdf, list(page.strings) + list(page.curves))
    row["svg_bytes"] = len(svg.encode())
    row["svg_stats"] = rendered["svg_stats"]
    row["sf_geo_matched"] = metadata["sf_geo"] is not None
    row["track_location"] = track_object.get("trackLocation")
    row["seconds"] = round(time.time() - t0, 1)
    return row


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="Extract trackMap.svg and trackMetadata.json from FIA 2026 circuit-map PDFs.",
        epilog="examples: --track italy --out /tmp/maps    |    --track all --out /tmp/maps")
    ap.add_argument("--track", required=True, help="one of: " + ", ".join(TRACKS) + ", or all")
    ap.add_argument("--out", required=True, type=Path, help="output directory")
    ap.add_argument("--pdf-dir", type=Path, default=DEFAULT_PDF_DIR, help="directory of FIA PDFs")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    slugs = TRACKS if args.track == "all" else (args.track,)
    if args.track != "all" and args.track not in TRACKS:
        print(f"unknown track '{args.track}'; expected one of {', '.join(TRACKS)} or all", file=sys.stderr)
        return 2
    failures = 0
    for slug in slugs:
        try:
            print(json.dumps(run_track(slug, args.pdf_dir, args.out), default=float), flush=True)
        except Exception as exc:
            failures += 1
            logger.error("%s: invariant failed: %s: %s", slug, type(exc).__name__, exc)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
