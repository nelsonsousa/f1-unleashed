
from __future__ import annotations

import collections
import json
import logging
import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from pdfminer.converter import PDFPageAggregator
from pdfminer.layout import LTChar, LTCurve, LTRect
from pdfminer.pdfinterp import PDFPageInterpreter, PDFResourceManager
from pdfminer.pdfpage import PDFPage

from app.config import TMP_DIR
from app.trackmap_core.hull import convex_hull

logger = logging.getLogger(__name__)


def _to_rgb(color) -> tuple | None:
    if color is None:
        return None
    if isinstance(color, (int, float)):
        g = float(color)
        return (g, g, g)
    if isinstance(color, (list, tuple)):
        try:
            v = [float(x) for x in color]
        except (TypeError, ValueError):
            return None
        if len(v) == 1:
            return (v[0], v[0], v[0])
        if len(v) == 3:
            return tuple(v)
        if len(v) == 4:
            c, m, y, k = v
            return ((1 - c) * (1 - k), (1 - m) * (1 - k), (1 - y) * (1 - k))
    return None


def _q(rgb, nd: int = 3):
    return None if rgb is None else tuple(round(float(x), nd) for x in rgb)


class _Device(PDFPageAggregator):
    def __init__(self, rsrcmgr, **kw):
        super().__init__(rsrcmgr, laparams=None, **kw)
        self.paths: list[dict] = []
        self.chars: list[dict] = []
        self._render_mode = 0

    def paint_path(self, gstate, stroke, fill, evenodd, path):
        container = self.cur_item
        before = len(container._objs)
        super().paint_path(gstate, stroke, fill, evenodd, path)
        for obj in container._objs[before:]:
            if not isinstance(obj, LTCurve):
                continue
            self.paths.append({
                "i": len(self.paths),
                "pts": np.array([(float(p[0]), float(p[1])) for p in obj.pts], float),
                "fill": _q(_to_rgb(obj.non_stroking_color)) if obj.fill else None,
                "stroke": _q(_to_rgb(obj.stroking_color)) if obj.stroke else None,
                "lw": float(obj.linewidth or 0.0),
                "bbox": np.array([float(v) for v in obj.bbox], float),
                "rect": isinstance(obj, LTRect),
            })

    def render_string(self, textstate, seq, ncs, graphicstate):
        self._render_mode = getattr(textstate, "render", 0)
        return super().render_string(textstate, seq, ncs, graphicstate)

    def render_char(self, matrix, font, fontsize, scaling, rise, cid, ncs, graphicstate):
        container = self.cur_item
        before = len(container._objs)
        adv = super().render_char(matrix, font, fontsize, scaling, rise, cid, ncs, graphicstate)
        for obj in container._objs[before:]:
            if not isinstance(obj, LTChar):
                continue
            self.chars.append({
                "i": len(self.chars),
                "text": obj.get_text(),
                "font": obj.fontname,
                "size": float(obj.size),
                "color": _q(_to_rgb(graphicstate.ncolor)) if self._render_mode in (0, 2, 4, 6) else None,
                "bbox": np.array([float(v) for v in obj.bbox], float),
            })
        return adv


@dataclass
class Page:
    index: int
    mediabox: list
    paths: list
    chars: list
    runs: list = field(default_factory=list)


def read_page(pdf_path: str, page_number: int) -> Page:
    with open(pdf_path, "rb") as fh:
        for i, page in enumerate(PDFPage.get_pages(fh)):
            if i != page_number:
                continue
            rm = PDFResourceManager()
            dev = _Device(rm)
            PDFPageInterpreter(rm, dev).process_page(page)
            return Page(i, [float(v) for v in page.mediabox], dev.paths, dev.chars)
    raise ValueError(f"page {page_number} not found in {pdf_path}")


def _colour_close(a, b, tol=0.12) -> bool:
    if a is None or b is None:
        return a is b
    return math.dist(a, b) <= tol


def build_runs(chars: list[dict]) -> list[dict]:
    runs = []
    cur = None
    for c in chars:
        b = c["bbox"]
        if cur is not None:
            prev = cur["glyphs"][-1]
            pad = 0.25 * max(prev["size"], c["size"])
            pb = prev["bbox"]
            near = (pb[0] - pad <= b[2] and b[0] - pad <= pb[2]
                    and pb[1] - pad <= b[3] and b[1] - pad <= pb[3])
            same = (_colour_close(prev["color"], c["color"])
                    and (prev["text"].isspace() or c["text"].isspace()
                         or 0.45 <= c["size"] / max(prev["size"], 1e-6) <= 2.2))
            if near and same:
                cur["text"] += c["text"]
                cb = cur["bbox"]
                cur["bbox"] = np.array([min(cb[0], b[0]), min(cb[1], b[1]),
                                        max(cb[2], b[2]), max(cb[3], b[3])])
                cur["size"] = max(cur["size"], c["size"])
                cur["glyphs"].append(c)
                continue
        if cur is not None:
            runs.append(cur)
        cur = {"text": c["text"], "bbox": b.copy(), "size": c["size"],
               "color": c["color"], "font": c["font"], "glyphs": [c]}
    if cur is not None:
        runs.append(cur)
    for r in runs:
        r["text"] = r["text"].strip()
        r["centre"] = np.array([(r["bbox"][0] + r["bbox"][2]) / 2.0,
                                (r["bbox"][1] + r["bbox"][3]) / 2.0])
        r["bold"] = "bold" in r["font"].lower()
    return [r for r in runs if r["text"]]


def cluster_by_points(paths: list[dict], tol: float) -> list[list[int]]:
    n = len(paths)
    parent = list(range(n))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    def union(a, b):
        a, b = find(a), find(b)
        if a != b:
            parent[a] = b

    cell = max(tol, 1e-6)
    buckets: dict[tuple, list[int]] = collections.defaultdict(list)
    for k, p in enumerate(paths):
        for x, y in p["pts"]:
            buckets[(int(x // cell), int(y // cell))].append(k)
    for (cx, cy), members in list(buckets.items()):
        nearby = []
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                nearby.extend(buckets.get((cx + dx, cy + dy), ()))
        if len(set(nearby)) < 2:
            continue
        uniq = sorted(set(nearby))
        for ii in range(len(uniq)):
            for jj in range(ii + 1, len(uniq)):
                a, b = uniq[ii], uniq[jj]
                if find(a) == find(b):
                    continue
                pa, pb = paths[a]["pts"], paths[b]["pts"]
                d = np.hypot(pa[:, None, 0] - pb[None, :, 0], pa[:, None, 1] - pb[None, :, 1])
                if d.min() <= tol:
                    union(a, b)
    groups = collections.defaultdict(list)
    for k in range(n):
        groups[find(k)].append(k)
    return list(groups.values())


def cluster_by_bbox(items: list[np.ndarray], tol: float) -> list[list[int]]:
    n = len(items)
    if n == 0:
        return []
    parent = list(range(n))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    def union(a, b):
        a, b = find(a), find(b)
        if a != b:
            parent[a] = b

    box = np.array(items, float)
    order = np.argsort(box[:, 0])
    for ii in range(n):
        i = order[ii]
        for jj in range(ii + 1, n):
            j = order[jj]
            if box[j, 0] - box[i, 2] > tol:
                break
            if (box[i, 0] - tol <= box[j, 2] and box[j, 0] - tol <= box[i, 2]
                    and box[i, 1] - tol <= box[j, 3] and box[j, 1] - tol <= box[i, 3]):
                union(i, j)
    groups = collections.defaultdict(list)
    for k in range(n):
        groups[find(k)].append(k)
    return list(groups.values())


GRAYISH_LO, GRAYISH_HI, GRAYISH_TOL = 0.25, 0.97, 0.06
BLACKISH_TOL = 0.06
FEATURE_RUN_MIN_TRIANGLES = 100
FEATURE_RUN_INDEX_GAP = 5


def _is_grayish(c) -> bool:
    r, g, b = c
    return abs(r - g) < GRAYISH_TOL and abs(g - b) < GRAYISH_TOL and GRAYISH_LO <= r <= GRAYISH_HI


def _is_blackish(c) -> bool:
    return all(v < BLACKISH_TOL for v in c)


def _contiguous_index_runs(paths: list[dict], gap: int = FEATURE_RUN_INDEX_GAP) -> list[list[dict]]:
    tris = sorted(paths, key=lambda p: p["i"])
    runs: list[list[dict]] = []
    for p in tris:
        if runs and p["i"] - runs[-1][-1]["i"] > gap:
            runs.append([])
        if not runs:
            runs.append([])
        runs[-1].append(p)
    return runs


def _bbox_diag(tris: list[dict]) -> float:
    pts = np.array([p for t in tris for p in t["pts"]])
    if len(pts) == 0:
        return 0.0
    return float(np.hypot(*(pts.max(axis=0) - pts.min(axis=0))))


def find_track_and_pit_triangles(page: Page, log=None):
    tris3 = [p for p in page.paths if p["fill"] is not None and len(p["pts"]) == 3]
    gray = [p for p in tris3 if _is_grayish(p["fill"])]
    black = [p for p in tris3 if _is_blackish(p["fill"])]

    black_runs = [r for r in _contiguous_index_runs(black) if len(r) >= FEATURE_RUN_MIN_TRIANGLES]
    gray_runs = [r for r in _contiguous_index_runs(gray) if len(r) >= FEATURE_RUN_MIN_TRIANGLES]
    report = {"n_gray_triangles": len(gray), "n_black_triangles": len(black),
              "n_black_runs": len(black_runs), "n_gray_runs": len(gray_runs)}
    if not black_runs or not gray_runs:
        report["note"] = "no qualifying black-outline run and/or grey-fill run found"
        return None, None, report

    biggest_black = max(black_runs, key=len)
    black_end_i = biggest_black[-1]["i"]
    track_run, best_gap = None, None
    for r in gray_runs:
        gap = r[0]["i"] - black_end_i
        if gap >= -FEATURE_RUN_INDEX_GAP and (best_gap is None or gap < best_gap):
            best_gap, track_run = gap, r
    if track_run is None:
        report["note"] = "no grey run sits immediately after the black-outline run"
        return None, None, report

    track_diag = _bbox_diag(track_run)
    pit_candidates = sorted(
        (r for r in gray_runs
         if r is not track_run
         and 0.05 <= len(r) / len(track_run) <= 0.6
         and track_diag > 0 and _bbox_diag(r) / track_diag >= 0.15),
        key=len, reverse=True)

    report["track_n"] = len(track_run)
    report["pit_candidate_n"] = len(pit_candidates)
    if log:
        log(f"track/pit: black-outline run {len(biggest_black)} tri, track run {len(track_run)} tri "
            f"(gap {best_gap}), {len(pit_candidates)} separate pit candidate run(s)")
    return (sorted(track_run, key=lambda p: p["i"]),
            [sorted(r, key=lambda p: p["i"]) for r in pit_candidates], report)


def _trace_consecutive_triangles(tris: list[dict], vertex_tol: float = 0.02,
                                  fill_gap_mult: float = 4.0, hard_break_mult: float = 15.0):
    if len(tris) < 2:
        return [(np.zeros((0, 2)), np.zeros(0))]
    pts, widths, proven = [], [], []
    for a, b in zip(tris, tris[1:]):
        pa, pb = np.array(a["pts"]), np.array(b["pts"])
        shared = [p for p in pa for q in pb if np.hypot(*(p - q)) < vertex_tol]
        if len(shared) >= 2:
            p0, p1 = np.array(shared[0]), np.array(shared[1])
            pts.append((p0 + p1) / 2)
            widths.append(float(np.hypot(*(p0 - p1))))
            proven.append(True)
        else:
            ca, cb = pa.mean(axis=0), pb.mean(axis=0)
            pts.append((ca + cb) / 2)
            widths.append(float(np.hypot(*(ca - cb))))
            proven.append(False)
    pts = np.array(pts)
    widths = np.array(widths)
    if len(pts) < 3:
        return [(pts, widths)]
    seg = np.hypot(*np.diff(pts, axis=0).T)
    med = float(np.median(seg))
    if med <= 0:
        return [(pts, widths)]

    chains = []
    out_pts, out_widths = [pts[0]], [widths[0]]
    for i in range(1, len(pts)):
        d = seg[i - 1]
        if d > hard_break_mult * med:
            chains.append((np.array(out_pts), np.array(out_widths)))
            out_pts, out_widths = [], []
        elif d > fill_gap_mult * med:
            n_extra = min(int(d // (fill_gap_mult * med)), 5)
            for k in range(1, n_extra + 1):
                t = k / (n_extra + 1)
                out_pts.append(pts[i - 1] * (1 - t) + pts[i] * t)
                out_widths.append(widths[i - 1] * (1 - t) + widths[i] * t)
        out_pts.append(pts[i])
        out_widths.append(widths[i])
    chains.append((np.array(out_pts), np.array(out_widths)))
    chains.sort(key=lambda c: len(c[0]), reverse=True)
    return chains


def _close_chain_if_loop(pts, tol_mult=8.0, max_seg_mult=1.5):
    if len(pts) < 4:
        return pts, False
    seg = np.hypot(*np.diff(pts, axis=0).T)
    end_gap = float(np.hypot(*(pts[-1] - pts[0])))
    med = float(np.median(seg))
    if end_gap < 0.1 * med:
        return pts[:-1], True
    scale = max(tol_mult * med, max_seg_mult * float(seg.max()))
    return pts, end_gap <= scale


MIN_PIT_SPLIT_POINTS = 10


def extract_centreline(track_tris, pit_candidates, report, log=None):
    diag = dict(report)
    centre = None
    pit = None
    if track_tris:
        chains = _trace_consecutive_triangles(track_tris)
        diag["track_chain_count"] = len(chains)
        track_idx = None
        for idx, (pts, widths) in enumerate(chains):
            closed_pts, closed = _close_chain_if_loop(pts)
            if closed:
                track_idx = idx
                centre = {
                    "point_count": int(len(closed_pts)),
                    "closed_loop": True,
                    "points_pdf": closed_pts.round(4).tolist(),
                    "ribbon_half_width_pt": {
                        "p99": 0.5 * float(np.percentile(widths, 99)) if len(widths) else 0.0,
                        "median": 0.5 * float(np.median(widths)) if len(widths) else 0.0,
                    },
                    "traced_length_pt": float(np.hypot(*np.diff(
                        np.vstack([closed_pts, closed_pts[:1]]), axis=0).T).sum()),
                }
                break
        if centre is None:
            pts, widths = chains[0]
            end_gap = float(np.hypot(*(pts[-1] - pts[0]))) if len(pts) else 0.0
            diag["note"] = (f"combined run ({len(track_tris)} triangles, "
                             f"{len(chains)} sub-chain(s) after spatial-break splitting) did not "
                             f"close into a loop (largest sub-chain end gap {end_gap:.1f}pt); "
                             f"refusing to treat it as a centreline")

        remaining = [c for i, c in enumerate(chains) if i != track_idx]
        if remaining:
            pit_pts, pit_widths = max(remaining, key=lambda c: len(c[0]))
            if len(pit_pts) >= MIN_PIT_SPLIT_POINTS:
                pit = {
                    "point_count": int(len(pit_pts)),
                    "points_pdf": pit_pts.round(4).tolist(),
                    "widths_pt": pit_widths.round(4).tolist(),
                }

    if pit is None and pit_candidates:
        best = pit_candidates[0]
        pit_pts, pit_widths = _trace_consecutive_triangles(best)[0]
        if len(pit_pts):
            pit = {
                "point_count": int(len(pit_pts)),
                "points_pdf": pit_pts.round(4).tolist(),
                "widths_pt": pit_widths.round(4).tolist(),
            }

    if log:
        log(f"centreline: {'found' if centre else 'not found'}; "
            f"pit lane: {'found' if pit else 'not found'}")
    return centre, pit, diag


def find_legend_box(runs: list[dict], paths: list[dict]):
    head = [r for r in runs if r["text"].upper() == "LEGEND"]
    if not head:
        return None, None
    hb = head[0]["bbox"]
    hc = np.array([(hb[0] + hb[2]) / 2, (hb[1] + hb[3]) / 2])
    harea = max((hb[2] - hb[0]) * (hb[3] - hb[1]), 1e-6)
    stroked = [p for p in paths if p["stroke"] is not None]
    best = None
    for g in cluster_by_points(stroked, 0.25):
        bb = np.array([stroked[i]["bbox"] for i in g])
        box = np.array([bb[:, 0].min(), bb[:, 1].min(), bb[:, 2].max(), bb[:, 3].max()])
        if not (box[0] <= hc[0] <= box[2] and box[1] <= hc[1] <= box[3]):
            continue
        area = (box[2] - box[0]) * (box[3] - box[1])
        if area < 4 * harea:
            continue
        if best is None or area < best[0]:
            best = (area, box)
    if best is None:
        return head[0], None
    return head[0], best[1]


def parse_legend(runs: list[dict], paths: list[dict]) -> dict:
    head, box = find_legend_box(runs, paths)
    if head is None:
        return {"lines": [], "box": None, "note": "no LEGEND heading found", "_lines": []}
    hb = head["bbox"]
    if box is None:
        box = np.array([hb[0] - 60, hb[1] - 200, hb[2] + 60, hb[3]])
    inside = [r for r in runs
              if r["bbox"][0] >= box[0] - 1 and r["bbox"][2] <= box[2] + 1
              and r["bbox"][1] >= box[1] - 1 and r["bbox"][3] <= box[3] + 1
              and r["text"].upper() != "LEGEND"]
    ipaths = [p for p in paths
              if p["bbox"][0] >= box[0] and p["bbox"][2] <= box[2]
              and p["bbox"][1] >= box[1] and p["bbox"][3] <= box[3]]
    lines = []
    for r in sorted(inside, key=lambda r: -(r["bbox"][1] + r["bbox"][3]) / 2):
        placed = False
        for ln in lines:
            if r["bbox"][1] < ln["y1"] and ln["y0"] < r["bbox"][3]:
                ln["runs"].append(r)
                ln["y0"] = min(ln["y0"], r["bbox"][1])
                ln["y1"] = max(ln["y1"], r["bbox"][3])
                placed = True
                break
        if not placed:
            lines.append({"runs": [r], "y0": float(r["bbox"][1]), "y1": float(r["bbox"][3])})
    for ln in lines:
        ln["runs"].sort(key=lambda r: r["bbox"][0])
        ln["text"] = " ".join(r["text"] for r in ln["runs"])
        ln["x0"] = float(min(r["bbox"][0] for r in ln["runs"]))
        ln["colours"] = [list(r["color"]) for r in ln["runs"]
                         if r["color"] and math.dist(r["color"], (0, 0, 0)) > 0.2]
        ln["style_runs"] = [{"colour": list(r["color"]), "size": r["size"], "font": r["font"]}
                            for r in ln["runs"]
                            if r["color"] and math.dist(r["color"], (0, 0, 0)) > 0.2]
        lh = max(ln["y1"] - ln["y0"], 1.0)
        x1 = float(max(r["bbox"][2] for r in ln["runs"]))
        icon = [p for p in ipaths
                if p["fill"] is not None
                and p["bbox"][3] > ln["y0"] - 1.5 and p["bbox"][1] < ln["y1"] + 1.5
                and p["bbox"][0] > ln["x0"] - 45 and p["bbox"][2] < x1 + 2
                and (p["bbox"][2] - p["bbox"][0]) < 5 * lh
                and (p["bbox"][3] - p["bbox"][1]) < 5 * lh]
        ln["icon_path_indices"] = [p["i"] for p in icon]
        ln["icon_fills"] = [list(c) for c in sorted({p["fill"] for p in icon if p["fill"]})]
    return {"box": [float(v) for v in box], "lines": [
        {k: v for k, v in ln.items() if k != "runs"} for ln in lines],
        "_lines": lines}


_LEGEND_COLOUR_FALLBACKS: dict[tuple[str, ...], tuple[float, float, float]] = {
    ("CORNER",): (0.0, 0.0, 1.0),
    ("LIGHT PANEL",): (1.0, 0.0, 0.0),
    ("MARSHAL POST",): (1.0, 0.496, 0.0),
    ("STRAIGHT MODE", "NORMAL GRIP"): (1.0, 0.0, 0.0),
    ("STRAIGHT MODE", "LOW GRIP"): (0.0, 0.496, 1.0),
    ("OVERTAKE DETECTION",): (0.215, 0.867, 0.0),
    ("OVERTAKE ACTIVATION",): (0.215, 0.867, 0.0),
}


def legend_convention(legend: dict, *keywords: str):
    lines = legend.get("_lines") or []
    n = len(lines)
    best = None
    for i in range(n):
        for j in range(i, min(n, i + 4)):
            txt = " ".join(lines[k]["text"] for k in range(i, j + 1)).upper()
            if all(k.upper() in txt for k in keywords):
                if best is None or (j - i) < (best[1] - best[0]):
                    best = (i, j)
                break
    if best is None:
        return None
    i, j = best
    win = lines[i:j + 1]
    cols = [c for ln in win for c in ln["colours"]]
    if not cols and keywords in _LEGEND_COLOUR_FALLBACKS:
        cols = [list(_LEGEND_COLOUR_FALLBACKS[keywords])]
    icons = [p for ln in win for p in ln["icon_path_indices"]]
    fills = [f for ln in win for f in ln["icon_fills"]]
    style_runs = [sr for ln in win for sr in ln.get("style_runs", [])]
    resolved_colour = tuple(cols[0]) if cols else None
    style_exemplar = None
    if resolved_colour is not None:
        matches = [sr for sr in style_runs if _colour_close(tuple(sr["colour"]), resolved_colour)]
        if matches:
            style_exemplar = {"size": matches[0]["size"], "font": matches[0]["font"]}
    return {"lines": [ln["text"] for ln in win],
            "colour": resolved_colour,
            "all_colours": [list(c) for c in cols],
            "icon_path_indices": icons,
            "icon_fills": fills,
            "style": style_exemplar}


_DIST_RE = re.compile(r"(\d+(?:\.\d+)?)\s*m\s+(before|after)\s+T\s*(\d+)", re.I)
_ENTRY_RE = re.compile(r"^\s*(?:-\s*)?Entry\s+T\s*(\d+)\s*$", re.I)


def parse_circuit_data(runs: list[dict]) -> dict:
    out: dict[str, Any] = {"sectors": {}, "specs": {}, "raw": []}
    for r in runs:
        t = r["text"]
        out["raw"].append(t)
        m = re.search(r"CENTRELINE\s+LENGTH\s*-?\s*([\d.]+)\s*km", t, re.I)
        if m:
            out["published_length_m"] = float(m.group(1)) * 1000.0
            out["published_length_text"] = t
    if "published_length_m" not in out:
        label = next((r for r in runs if re.search(r"CENTRELINE\s+LENGTH", r["text"], re.I)), None)
        if label is not None:
            cy = (label["bbox"][1] + label["bbox"][3]) / 2
            candidates = [r for r in runs if r is not label
                          and abs((r["bbox"][1] + r["bbox"][3]) / 2 - cy) < 3.0
                          and r["bbox"][0] >= label["bbox"][2]
                          and re.fullmatch(r"-?\s*([\d.]+)\s*km", r["text"], re.I)]
            if candidates:
                candidates.sort(key=lambda r: r["bbox"][0])
                v = re.search(r"([\d.]+)", candidates[0]["text"])
                out["published_length_m"] = float(v.group(1)) * 1000.0
                out["published_length_text"] = f'{label["text"]} {candidates[0]["text"]}'
    sect = [r for r in runs if re.fullmatch(r"SECTOR\s*\d", r["text"], re.I)]
    kms = [r for r in runs if re.fullmatch(r"-?\s*([\d.]+)\s*km", r["text"], re.I)]
    for s in sect:
        cy = (s["bbox"][1] + s["bbox"][3]) / 2
        same = [k for k in kms if abs((k["bbox"][1] + k["bbox"][3]) / 2 - cy) < 2.0
                and k["bbox"][0] > s["bbox"][2]]
        if same:
            same.sort(key=lambda k: k["bbox"][0])
            v = float(re.search(r"([\d.]+)", same[0]["text"]).group(1))
            out["sectors"][s["text"].upper().replace(" ", "")] = v * 1000.0
    tagged = [r for r in runs if re.search(r"\[\s*[A-Z0-9]+\s*\]", r["text"])]
    for r in tagged:
        m = re.search(r"^(.*?)\[\s*([A-Z0-9]+)\s*\]", r["text"])
        if not m:
            continue
        name, tag = m.group(1).strip(), m.group(2).strip()
        cy = (r["bbox"][1] + r["bbox"][3]) / 2
        spec = None
        row = sorted((o for o in runs
                      if o is not r
                      and abs((o["bbox"][1] + o["bbox"][3]) / 2 - cy) <= 2.0
                      and o["bbox"][0] >= r["bbox"][2]),
                     key=lambda o: o["bbox"][0])
        for o in row:
            dm = _DIST_RE.search(o["text"])
            if dm:
                spec = {"metres": float(dm.group(1)), "sense": dm.group(2).lower(),
                        "corner": int(dm.group(3)), "text": o["text"]}
                break
            em = _ENTRY_RE.match(o["text"])
            if em:
                spec = {"metres": 0.0, "sense": "entry",
                        "corner": int(em.group(1)), "text": o["text"]}
                break
        out["specs"][tag] = {"name": name, "spec": spec}
    return out


def marks_on_surface(paths: list[dict], surface_colour: tuple) -> list[list[int]]:
    surf = [p for p in paths if p["fill"] == surface_colour]
    if not surf:
        return []
    sbox = np.array([p["bbox"] for p in surf])
    sidx = np.array([p["i"] for p in surf])
    on = []
    for p in paths:
        if p["fill"] is None or p["fill"] == surface_colour:
            continue
        b = p["bbox"]
        ov = (sbox[:, 0] <= b[2]) & (sbox[:, 2] >= b[0]) & (sbox[:, 1] <= b[3]) & (sbox[:, 3] >= b[1])
        if not ov.any():
            continue
        if p["i"] > sidx[ov].max():
            on.append(p)
    if not on:
        return []
    out = []
    by_colour: dict[tuple, list] = collections.defaultdict(list)
    for p in on:
        by_colour[p["fill"]].append(p)
    for _, ps in by_colour.items():
        for g in cluster_by_bbox([p["bbox"] for p in ps], 0.5):
            out.append([ps[i] for i in g])
    return out


def shape_descriptor(points: np.ndarray) -> dict | None:
    h = convex_hull(points)
    if len(h) < 3:
        return None
    e = np.roll(h, -1, axis=0) - h
    lens = np.hypot(e[:, 0], e[:, 1])
    if lens.max() <= 0:
        return None
    hn = np.roll(h, -1, axis=0)
    area = 0.5 * abs(float((h[:, 0] * hn[:, 1] - h[:, 1] * hn[:, 0]).sum()))
    return {"n": len(h), "edge_ratios": sorted((lens / lens.max()).tolist()),
            "compactness": area / (lens.sum() ** 2), "hull": h, "scale": float(lens.max())}


def descriptor_distance(a: dict, b: dict) -> float:
    if a is None or b is None or a["n"] != b["n"]:
        return float("inf")
    r = float(np.abs(np.array(a["edge_ratios"]) - np.array(b["edge_ratios"])).mean())
    c = abs(a["compactness"] - b["compactness"]) / max(a["compactness"], 1e-9)
    return r + c


def arrow_head_tail(hull: np.ndarray):
    c = hull.mean(0)
    u, s, vt = np.linalg.svd(hull - c, full_matrices=False)
    axis = vt[1]
    perp = vt[0]
    a = (hull - c) @ axis
    b = (hull - c) @ perp
    out = {}
    for sign in (+1, -1):
        lim = (a * sign).max()
        sel = (a * sign) >= lim - 0.10 * (a.max() - a.min())
        out[sign] = {"extent": float(b[sel].max() - b[sel].min()),
                     "point": c + axis * (sign * lim) + perp * float(b[sel].mean())}
    head_sign = min(out, key=lambda k: out[k]["extent"])
    tail_sign = -head_sign
    head_pt = hull[np.argmax((hull - c) @ (axis * head_sign))]
    return {"head": head_pt, "tail": out[tail_sign]["point"],
            "axis": axis * head_sign,
            "head_perp_extent": out[head_sign]["extent"],
            "tail_perp_extent": out[tail_sign]["extent"]}


def classify_text_boxes(runs: list[dict], mediabox: list) -> list[dict]:
    if not runs:
        return []
    y0, y1 = mediabox[1], mediabox[3]
    height = max(y1 - y0, 1e-6)
    max_size = max(r["size"] for r in runs)
    out = []
    for r in runs:
        yc = (r["bbox"][1] + r["bbox"][3]) / 2.0
        y_frac = (yc - y0) / height
        if y_frac <= 0.05:
            cls = "footer"
        elif y_frac >= 0.95:
            cls = "header"
        elif r["size"] >= 0.9 * max_size:
            cls = "title"
        elif r["size"] >= 0.65 * max_size:
            cls = "subtitle"
        else:
            cls = "other"
        out.append({
            "text": r["text"],
            "classification": cls,
            "bbox": [float(v) for v in r["bbox"]],
            "font": r["font"],
            "size": r["size"],
            "color": None if r["color"] is None else list(r["color"]),
            "bold": r["bold"],
            "glyph_count": len(r["glyphs"]),
            "y_fraction": y_frac,
        })
    return out


def _in_bbox(bbox, box, pad=0.0) -> bool:
    cx = (bbox[0] + bbox[2]) / 2.0
    cy = (bbox[1] + bbox[3]) / 2.0
    return (box[0] - pad <= cx <= box[2] + pad
            and box[1] - pad <= cy <= box[3] + pad)


def extract_numbered_markers(page: Page, legend: dict, keywords: tuple,
                              in_map, in_legend, box_pad: float = 6.0) -> dict:
    """Extract numbered markers."""
    entry = legend_convention(legend, *keywords)
    if entry is None or entry["colour"] is None:
        return {"legend_found": False, "colour": None, "markers": []}
    col = entry["colour"]
    style = entry.get("style")
    box_colour = None
    for f in entry["icon_fills"]:
        if math.dist(f, col) > 0.2:
            box_colour = tuple(f)
    boxes = []
    if box_colour is not None:
        ps = [p for p in page.paths if p["fill"] == box_colour
              and in_map(p["bbox"]) and not in_legend(p["bbox"])]
        for g in cluster_by_bbox([p["bbox"] for p in ps], 0.5):
            bb = np.array([ps[i]["bbox"] for i in g])
            overall = [float(bb[:, 0].min()), float(bb[:, 1].min()),
                       float(bb[:, 2].max()), float(bb[:, 3].max())]
            boxes.append({"centre": np.array([(overall[0] + overall[2]) / 2,
                                              (overall[1] + overall[3]) / 2]),
                          "bbox": overall})

    def style_match(r: dict) -> bool:
        if style is None:
            return True
        if r["font"] != style["font"]:
            return False
        return 0.7 <= r["size"] / max(style["size"], 1e-6) <= 1.3

    def collect(tol: float, require_style: bool) -> list[dict]:
        found = []
        for r in page.runs:
            if not in_map(r["bbox"]) or in_legend(r["bbox"]):
                continue
            if not _colour_close(r["color"], col, tol=tol):
                continue
            if require_style and not style_match(r):
                continue
            label = re.sub(r"\s+", " ", r["text"]).strip()
            if not label:
                continue
            glyph_i = min(g["i"] for g in r["glyphs"]) if r.get("glyphs") else None
            if boxes:
                d = [float(np.hypot(*(b["centre"] - r["centre"]))) for b in boxes]
                k = int(np.argmin(d))
                if d[k] <= box_pad:
                    found.append({"label": label, "pdf_xy": boxes[k]["centre"].tolist(),
                                  "bbox": boxes[k]["bbox"], "source": "icon box", "_i": glyph_i})
                continue
            found.append({"label": label, "pdf_xy": r["centre"].tolist(),
                          "bbox": [float(v) for v in r["bbox"]], "source": "label only", "_i": glyph_i})
        return found

    def _sequence_score(run: list[dict]) -> tuple[int, int]:
        nums = sorted({int(m["label"]) for m in run if m["label"].isdigit()})
        clean = bool(nums) and nums == list(range(1, nums[-1] + 1))
        return (1 if clean else 0, len(run))

    def best_contiguous_run(found: list[dict], gap: int = 5) -> list[dict]:
        indexed = sorted((m for m in found if m["_i"] is not None), key=lambda m: m["_i"])
        unindexed = [m for m in found if m["_i"] is None]
        if not indexed:
            return found
        runs, cur = [], [indexed[0]]
        for m in indexed[1:]:
            if m["_i"] - cur[-1]["_i"] > gap:
                runs.append(cur)
                cur = []
            cur.append(m)
        runs.append(cur)
        return max(runs, key=_sequence_score) + unindexed

    markers = collect(0.12, require_style=True)
    loose_colour_match = False
    if not markers and style is not None:
        markers = collect(0.12, require_style=False)
    if not markers:
        loose = collect(0.3, require_style=False)
        markers = best_contiguous_run(loose)
        loose_colour_match = bool(markers)
    for m in markers:
        m.pop("_i", None)
    return {"legend_found": True, "colour": list(col),
            "box_colour": None if box_colour is None else list(box_colour),
            "loose_colour_match": loose_colour_match,
            "n_shape_boxes": len(boxes),
            "markers": markers}


def _pca_length_width(pts: np.ndarray) -> tuple[float, float]:
    centred = pts - pts.mean(axis=0)
    cov = np.cov(centred.T)
    if not np.all(np.isfinite(cov)):
        return 0.0, 0.0
    evals, evecs = np.linalg.eigh(cov)
    axis = evecs[:, np.argmax(evals)]
    along = centred @ axis
    across = centred @ np.array([-axis[1], axis[0]])
    return float(along.max() - along.min()), float(across.max() - across.min())


def _dist_to_closed_polyline(line_pts: np.ndarray, point: np.ndarray) -> float:
    a = line_pts
    b = np.roll(line_pts, -1, axis=0)
    ab = b - a
    ap = point - a
    denom = np.sum(ab * ab, axis=1)
    denom[denom == 0] = 1e-9
    t = np.clip(np.sum(ap * ab, axis=1) / denom, 0.0, 1.0)
    proj = a + ab * t[:, None]
    return float(np.min(np.hypot(*(proj - point).T)))


def extract_straight_mode_bands(page: Page, legend: dict, in_map, in_legend,
                                 centreline: dict | None = None) -> list[dict]:
    half_w = (centreline["ribbon_half_width_pt"]["median"]
              if centreline and centreline.get("ribbon_half_width_pt") else None)
    bands = []
    for key, tag in (("sm_normal", "normal_grip"), ("sm_low", "low_grip")):
        kws = ("STRAIGHT MODE", "NORMAL GRIP") if tag == "normal_grip" else ("STRAIGHT MODE", "LOW GRIP")
        entry = legend_convention(legend, *kws)
        col = entry["colour"] if entry else None
        if col is None:
            continue
        ps = [p for p in page.paths if p["fill"] is not None
              and _colour_close(p["fill"], col) and in_map(p["bbox"]) and not in_legend(p["bbox"])]
        label_runs = [(mm.group(1).upper(), r) for r in page.runs
                      if in_map(r["bbox"]) and not in_legend(r["bbox"])
                      and _colour_close(r["color"], col)
                      for mm in [re.fullmatch(r"SM\s*([A-Z]?\d+)", re.sub(r"\s+", " ", r["text"]).strip(), re.I)]
                      if mm]
        for g in cluster_by_bbox([p["bbox"] for p in ps], 1.0):
            if len(g) < 5:
                continue
            pts = np.vstack([ps[i]["pts"] for i in g])
            centroid = pts.mean(0)

            length, width = _pca_length_width(pts)
            if width <= 0 or length / width < 2.5:
                continue
            if half_w is not None and length < 3 * half_w * 2:
                continue

            nearest = sorted(((float(np.hypot(*(r["centre"] - centroid))), zn)
                              for zn, r in label_runs), key=lambda x: x[0])
            zone = nearest[0][1] if nearest else None
            bands.append({
                "tag": tag, "zone": zone, "n_paths": len(g),
                "bbox": [float(pts[:, 0].min()), float(pts[:, 1].min()),
                         float(pts[:, 0].max()), float(pts[:, 1].max())],
                "centroid_pdf_xy": centroid.tolist(),
                "points_pdf": pts.tolist(),
                "ghost": zone is None,
            })
    return bands


def extract_overtake_markers(page: Page, legend: dict, in_map, in_legend, search_radius: float = 45.0) -> list[dict]:
    entry = (legend_convention(legend, "OVERTAKE DETECTION")
             or legend_convention(legend, "OVERTAKE ACTIVATION"))
    if entry is None or entry["colour"] is None:
        return []
    col = entry["colour"]
    ps = [p for p in page.paths if p["fill"] is not None
          and _colour_close(p["fill"], col) and in_map(p["bbox"]) and not in_legend(p["bbox"])]
    candidates = [r for r in page.runs if in_map(r["bbox"]) and not in_legend(r["bbox"])
                  and _colour_close(r["color"], col)]
    ot_labels, bare_ot, letters = [], [], []
    for r in candidates:
        t = re.sub(r"\s+", " ", r["text"]).strip()
        mm = re.fullmatch(r"OT\s*([A-Z])", t, re.I) or re.fullmatch(r"([A-Z])\s*TO", t, re.I)
        if mm:
            ot_labels.append((mm.group(1).upper(), r))
        elif re.fullmatch(r"OT|TO", t, re.I):
            bare_ot.append(r)
        elif re.fullmatch(r"[A-Z]", t, re.I):
            letters.append(r)
    for r in bare_ot:
        cands = sorted(letters, key=lambda k: float(np.hypot(*(k["centre"] - r["centre"]))))
        if not cands:
            continue
        dist = float(np.hypot(*(cands[0]["centre"] - r["centre"])))
        if dist > search_radius:
            continue
        ot_labels.append((cands[0]["text"].strip().upper(), r))
    claimed_letter_ids = {id(r) for _, r in ot_labels}
    for r in letters:
        if id(r) not in claimed_letter_ids:
            ot_labels.append((r["text"].strip().upper(), r))
    markers = []
    for g in cluster_by_bbox([p["bbox"] for p in ps], 1.0):
        pts = np.vstack([ps[i]["pts"] for i in g])
        c = pts.mean(0)
        near = sorted(((float(np.hypot(*(r["centre"] - c))), letter)
                       for letter, r in ot_labels), key=lambda x: x[0])
        near = [n for n in near if n[0] <= search_radius]
        markers.append({
            "label_kind": near[0][1] if near else None,
            "label_distance_pt": near[0][0] if near else None,
            "pdf_xy": c.tolist(), "n_paths": len(g),
            "bbox": [float(pts[:, 0].min()), float(pts[:, 1].min()),
                     float(pts[:, 0].max()), float(pts[:, 1].max())],
            "pts": pts.tolist(),
        })
    return markers


def extract_line_marks(page: Page, track_colour, circuit_data: dict, in_map, in_legend,
                        hint_xy=None) -> dict:
    if track_colour is None:
        return {"tagged": {}, "control_line": None, "untagged_count": 0}
    groups = marks_on_surface(page.paths, track_colour)
    marks = []
    for g in groups:
        pts = np.vstack([p["pts"] for p in g])
        marks.append({"centre": pts.mean(0),
                      "bbox": [float(pts[:, 0].min()), float(pts[:, 1].min()),
                               float(pts[:, 0].max()), float(pts[:, 1].max())],
                      "pts": pts.tolist(),
                      "n_paths": len(g)})
    tag_runs = []
    for tag in circuit_data.get("specs", {}):
        cands = [r for r in page.runs
                 if r["text"].strip().upper() == tag.upper()
                 and in_map(r["bbox"]) and not in_legend(r["bbox"])]
        if cands:
            cands.sort(key=lambda r: -r["size"])
            tag_runs.append((tag, cands[0]))
    used = set()
    tagged = {}
    for tag, r in tag_runs:
        best, bd = None, 1e18
        for k, mk in enumerate(marks):
            if k in used:
                continue
            d = float(np.hypot(*(mk["centre"] - r["centre"])))
            if d < bd:
                best, bd = k, d
        if best is not None:
            used.add(best)
            spec_info = circuit_data["specs"][tag]
            tagged[tag] = {
                "pdf_xy": marks[best]["centre"].tolist(), "bbox": marks[best]["bbox"],
                "pts": marks[best]["pts"],
                "name": spec_info["name"], "table_spec": spec_info["spec"],
                "label_pdf_xy": r["centre"].tolist(), "label_distance_pt": bd,
            }
    leftover = [k for k in range(len(marks)) if k not in used]
    control_line = None
    if len(leftover) >= 1:
        if hint_xy is not None and len(leftover) > 1:
            hint = np.array(hint_xy, dtype=float)
            best = min(leftover, key=lambda k: float(np.hypot(*(marks[k]["centre"] - hint))))
        else:
            best = leftover[0]
        control_line = {"pdf_xy": marks[best]["centre"].tolist(), "bbox": marks[best]["bbox"],
                        "pts": marks[best]["pts"],
                        "ambiguous": len(leftover) != 1, "candidate_count": len(leftover)}
    return {"tagged": tagged, "control_line": control_line, "untagged_count": len(leftover)}


def extract_direction_arrow(page: Page, legend: dict, in_map, in_legend) -> dict:
    entry = legend_convention(legend, "START LINE")
    if entry is None or not entry["icon_path_indices"]:
        return {"status": "not identified", "reason": "no START LINE legend entry with an icon"}
    icon_ids = set(entry["icon_path_indices"])
    icon_paths = [p for p in page.paths if p["i"] in icon_ids]
    icon_desc = shape_descriptor(np.vstack([p["pts"] for p in icon_paths]))
    if icon_desc is None:
        return {"status": "not identified", "reason": "legend icon has no usable hull"}
    fills = collections.Counter(p["fill"] for p in icon_paths if p["fill"] is not None)
    if not fills:
        return {"status": "not identified", "reason": "legend icon has no fill"}
    icon_fill = fills.most_common(1)[0][0]
    n_icon = len(icon_paths)
    pool = sorted([p for p in page.paths
                   if p["fill"] == icon_fill and in_map(p["bbox"])
                   and not in_legend(p["bbox"]) and p["i"] not in icon_ids],
                  key=lambda p: p["i"])
    icon_ht = arrow_head_tail(icon_desc["hull"])
    icon_ratio = icon_ht["head_perp_extent"] / max(icon_ht["tail_perp_extent"], 1e-9)
    best = None
    for n in [n_icon] + [x for x in (n_icon - 1, n_icon + 1) if x >= 1]:
        for k in range(len(pool) - n + 1):
            win = pool[k:k + n]
            if win[-1]["i"] - win[0]["i"] > n + 2:
                continue
            d = shape_descriptor(np.vstack([p["pts"] for p in win]))
            if d is None or not (0.2 <= d["scale"] / icon_desc["scale"] <= 20.0):
                continue
            ht = arrow_head_tail(d["hull"])
            ratio = ht["head_perp_extent"] / max(ht["tail_perp_extent"], 1e-9)
            sc = descriptor_distance(icon_desc, d) + abs(ratio - icon_ratio)
            if best is None or sc < best[0]:
                best = (sc, d, [p["i"] for p in win])
        if best is not None and best[0] < 0.10:
            break
    if best is None or best[0] >= 0.10:
        return {"status": "not identified",
                "reason": f"best shape-match score {'n/a' if best is None else round(best[0], 4)} >= 0.10 threshold"}
    sc, desc, ids = best
    ht = arrow_head_tail(desc["hull"])
    return {
        "status": "shape-matched against the legend START LINE icon",
        "shape_match_score": sc,
        "scale_vs_legend_icon": desc["scale"] / icon_desc["scale"],
        "path_indices": ids,
        "tip_pdf_xy": ht["head"].round(4).tolist(),
        "tail_pdf_xy": ht["tail"].round(4).tolist(),
        "axis_heading_deg": float(math.degrees(math.atan2(ht["axis"][1], ht["axis"][0]))),
    }


def extract_control_line(page: Page, legend: dict, in_map, in_legend) -> dict:
    entry = legend_convention(legend, "CONTROL LINE")
    if entry is None or not entry["icon_path_indices"]:
        return {"status": "not identified", "reason": "no CONTROL LINE legend entry with an icon"}
    icon_ids = set(entry["icon_path_indices"])
    icon_paths = [p for p in page.paths if p["i"] in icon_ids]
    icon_desc = shape_descriptor(np.vstack([p["pts"] for p in icon_paths]))
    if icon_desc is None:
        return {"status": "not identified", "reason": "legend icon has no usable hull"}
    fills = collections.Counter(p["fill"] for p in icon_paths if p["fill"] is not None)
    if not fills:
        return {"status": "not identified", "reason": "legend icon has no fill"}
    icon_fill = fills.most_common(1)[0][0]
    n_icon = len(icon_paths)
    pool = sorted([p for p in page.paths
                   if p["fill"] == icon_fill and in_map(p["bbox"])
                   and not in_legend(p["bbox"]) and p["i"] not in icon_ids],
                  key=lambda p: p["i"])
    best = None
    for n in [n_icon] + [x for x in (n_icon - 1, n_icon + 1) if x >= 1]:
        for k in range(len(pool) - n + 1):
            win = pool[k:k + n]
            if win[-1]["i"] - win[0]["i"] > n + 2:
                continue
            d = shape_descriptor(np.vstack([p["pts"] for p in win]))
            if d is None or not (0.2 <= d["scale"] / icon_desc["scale"] <= 20.0):
                continue
            sc = descriptor_distance(icon_desc, d)
            if best is None or sc < best[0]:
                best = (sc, d, [p["i"] for p in win])
        if best is not None and best[0] < 0.10:
            break
    if best is None or best[0] >= 0.20:
        return {"status": "not identified",
                "reason": f"best shape-match score {'n/a' if best is None else round(best[0], 4)} >= 0.20 threshold"}
    sc, desc, ids = best
    centroid = desc["hull"].mean(0)
    return {
        "status": "shape-matched against the legend CONTROL LINE icon",
        "shape_match_score": sc,
        "scale_vs_legend_icon": desc["scale"] / icon_desc["scale"],
        "path_indices": ids,
        "pdf_xy": centroid.round(4).tolist(),
        "bbox": [float(desc["hull"][:, 0].min()), float(desc["hull"][:, 1].min()),
                 float(desc["hull"][:, 0].max()), float(desc["hull"][:, 1].max())],
    }


_SAFETY_CAR_TAG_RE = re.compile(r"^SC\d*$", re.I)


def classify_line_marks(line_marks: dict, circuit_data: dict) -> dict:
    tagged = line_marks.get("tagged", {})
    s1 = tagged.get("S1")
    s2 = tagged.get("S2")
    speed_trap = tagged.get("T")
    safety_car_lines = []
    other = []
    for tag, info in tagged.items():
        if tag in ("S1", "S2", "T"):
            continue
        name = (info.get("name") or "").upper()
        if _SAFETY_CAR_TAG_RE.match(tag) or "SAFETY CAR" in name:
            safety_car_lines.append({"tag": tag, **info})
        else:
            other.append({"tag": tag, **info})
    return {
        "s1_marker": s1, "s2_marker": s2, "speed_trap_marker": speed_trap,
        "safety_car_lines": safety_car_lines, "other_line_marks": other,
        "sf_line": line_marks.get("control_line"),
    }


COMPASS_FILL_COLOUR = (0.625, 0.496, 1.0)
COMPASS_SPIKE_MIN_RADIUS_FACTOR = 1.6
COMPASS_SPIKE_MAX_RADIUS_FACTOR = 4.0


def extract_north_heading(page: Page, log=None) -> dict:
    disc_paths = [p for p in page.paths if p["fill"] is not None
                  and _colour_close(p["fill"], COMPASS_FILL_COLOUR, tol=0.01)]
    if not disc_paths:
        return {"status": "not identified",
                "reason": f"no fill colour matching the compass convention {COMPASS_FILL_COLOUR}"}
    disc_pts = np.vstack([p["pts"] for p in disc_paths])
    bb_min, bb_max = disc_pts.min(0), disc_pts.max(0)
    centre = (bb_min + bb_max) / 2.0
    r_disc = float(max(bb_max - bb_min)) / 2.0
    if r_disc <= 0:
        return {"status": "not identified", "reason": "compass disc has zero extent"}

    lo, hi = COMPASS_SPIKE_MIN_RADIUS_FACTOR * r_disc, COMPASS_SPIKE_MAX_RADIUS_FACTOR * r_disc
    candidates = [p for p in page.paths if not any(p is d for d in disc_paths)]
    tick_pts = []
    for p in candidates:
        bc = np.array([(p["bbox"][0] + p["bbox"][2]) / 2.0, (p["bbox"][1] + p["bbox"][3]) / 2.0])
        d = float(np.hypot(*(bc - centre)))
        if lo <= d <= hi:
            tick_pts.append(p["pts"])
    if not tick_pts:
        return {"status": "not identified",
                "reason": f"compass disc found at {centre.round(2).tolist()} "
                          f"(r={r_disc:.2f} pt) but no tick mark in the "
                          f"[{lo:.2f}, {hi:.2f}] pt search band"}
    pts = np.vstack(tick_pts)
    dist = np.hypot(*(pts - centre).T)
    j = int(np.argmax(dist))
    tip = pts[j]
    dx, dy = tip - centre
    bearing = float(np.degrees(np.arctan2(dx, dy)) % 360.0)
    if log:
        log(f"north heading: compass centre {centre.round(2).tolist()}, "
            f"north tick tip {tip.round(2).tolist()}, bearing {bearing:.1f} deg "
            f"(clockwise from up)")
    return {
        "status": "identified",
        "north_heading_deg": round(bearing) % 360,
        "convention": "clockwise degrees from straight up (page-up = 0, right = 90, "
                      "down = 180, left = 270)",
        "compass_centre_pdf_xy": centre.round(4).tolist(),
        "north_tick_tip_pdf_xy": tip.round(4).tolist(),
    }


def _nearest_point_on_closed_loop(pts: np.ndarray, target: np.ndarray):
    n = len(pts)
    a = pts
    b = np.roll(pts, -1, axis=0)
    ab = b - a
    denom = (ab * ab).sum(1)
    t = np.clip(((target - a) * ab).sum(1) / np.maximum(denom, 1e-12), 0.0, 1.0)
    proj = a + t[:, None] * ab
    d = np.hypot(*(target - proj).T)
    i = int(np.argmin(d))
    return i, float(t[i]), proj[i], float(d[i])


def resolve_direction_and_reorder_centreline(centreline: dict, sf_line: dict,
                                              direction_arrow: dict, log=None) -> dict:
    if centreline is None:
        return {"status": "skipped", "reason": "no centreline extracted"}
    if sf_line is None:
        return {"status": "skipped", "reason": "no S/F line extracted"}
    if direction_arrow.get("status") == "not identified":
        return {"status": "skipped", "reason": "no direction arrow identified"}

    pts = np.array(centreline["points_pdf"], dtype=float)
    n = len(pts)
    target = np.array(sf_line["pdf_xy"], dtype=float)
    i, t, proj, dist = _nearest_point_on_closed_loop(pts, target)

    if t <= 1e-6:
        insert_idx, new_pts = i, pts.copy()
    elif t >= 1.0 - 1e-6:
        insert_idx, new_pts = (i + 1) % n, pts.copy()
    else:
        new_pts = np.insert(pts, i + 1, proj, axis=0)
        insert_idx = i + 1

    rolled = np.roll(new_pts, -insert_idx, axis=0)
    arrow_vec = (np.array(direction_arrow["tip_pdf_xy"], dtype=float)
                 - np.array(direction_arrow["tail_pdf_xy"], dtype=float))
    step_vec = rolled[1] - rolled[0]
    agrees = bool(np.dot(step_vec, arrow_vec) > 0)
    if not agrees:
        rolled = np.concatenate([rolled[:1], rolled[1:][::-1]], axis=0)

    x, y = rolled[:, 0], rolled[:, 1]
    x2, y2 = np.roll(x, -1), np.roll(y, -1)
    signed_area2 = float(np.sum(x * y2 - x2 * y))
    direction = "counterclockwise" if signed_area2 > 0 else "clockwise"

    if log:
        log(f"direction of travel: S/F projected onto centreline segment {i} "
            f"(t={t:.4f}, {dist:.3f} pt from the raw S/F mark); grid-start arrow "
            f"{'agreed' if agrees else 'disagreed'} with the traced point order "
            f"({'reversed' if not agrees else 'kept as traced'}); "
            f"overall direction: {direction}")

    return {
        "status": "resolved",
        "points_pdf": rolled.round(4).tolist(),
        "direction": direction,
        "diagnostics": {
            "sf_segment_index": i, "sf_segment_t": round(t, 6),
            "sf_projection_distance_pt": round(dist, 4),
            "sf_point_inserted": bool(1e-6 < t < 1.0 - 1e-6),
            "arrow_agreed_with_traced_order": agrees,
        },
    }


def extract_page(pdf_path: str, page_number: int) -> dict:
    notes: list[str] = []

    def log(msg):
        logger.info(msg)
        notes.append(str(msg))

    page = read_page(pdf_path, page_number)
    page.runs = build_runs(page.chars)
    log(f"page {page_number}: {len(page.paths)} paint paths, {len(page.chars)} glyphs, "
        f"{len(page.runs)} text runs")

    text_boxes = classify_text_boxes(page.runs, page.mediabox)

    track_tris, pit_candidates, colour_report = find_track_and_pit_triangles(page, log=log)
    track_colour = track_tris[0]["fill"] if track_tris else None
    track_paths = (track_tris or []) + [t for r in (pit_candidates or []) for t in r]
    centreline, pit_lane, centreline_diag = extract_centreline(track_tris, pit_candidates, colour_report, log=log)

    legend = parse_legend(page.runs, page.paths)
    circuit_data = parse_circuit_data(page.runs)
    log(f"legend: {len(legend.get('lines', []))} line(s); "
        f"circuit-data tags: {sorted(circuit_data.get('specs', {}))}")

    map_bbox = ([float(min(p["bbox"][0] for p in track_paths)),
                 float(min(p["bbox"][1] for p in track_paths)),
                 float(max(p["bbox"][2] for p in track_paths)),
                 float(max(p["bbox"][3] for p in track_paths))]
                if track_paths else [float(v) for v in page.mediabox])
    lbox = legend.get("box")

    def in_legend(bbox, pad=2.0):
        return lbox is not None and _in_bbox(bbox, lbox, pad)

    def in_map(bbox, pad=25.0):
        return _in_bbox(bbox, map_bbox, pad)

    corner_labels = extract_numbered_markers(page, legend, ("CORNER",), in_map, in_legend)
    marshal_lights = extract_numbered_markers(page, legend, ("LIGHT PANEL",), in_map, in_legend)
    marshal_posts = extract_numbered_markers(page, legend, ("MARSHAL POST",), in_map, in_legend)
    straight_mode_bands = extract_straight_mode_bands(page, legend, in_map, in_legend, centreline=centreline)
    overtake_markers = extract_overtake_markers(page, legend, in_map, in_legend)
    direction_arrow = extract_direction_arrow(page, legend, in_map, in_legend)
    arrow_tip = direction_arrow.get("tip_pdf_xy")
    line_marks = (extract_line_marks(page, track_colour, circuit_data, in_map, in_legend,
                                      hint_xy=arrow_tip)
                  if track_colour is not None else {"tagged": {}, "control_line": None, "untagged_count": 0})
    classified_lines = classify_line_marks(line_marks, circuit_data)
    control_line_icon = extract_control_line(page, legend, in_map, in_legend)
    on_track_sf = classified_lines["sf_line"]

    if on_track_sf is None and control_line_icon.get("pdf_xy") is not None:
        icon_xy = control_line_icon["pdf_xy"]
        if centreline is not None:
            cl_pts = np.array(centreline["points_pdf"])
            _i, _t, proj, dist = _nearest_point_on_closed_loop(cl_pts, np.array(icon_xy))
            classified_lines["sf_line"] = {
                "pdf_xy": proj.round(4).tolist(),
                "bbox": control_line_icon["bbox"],
                "ambiguous": False, "source": "control_line_icon_projected_to_centreline",
                "icon_pdf_xy": icon_xy, "icon_to_centreline_dist_pt": round(dist, 2),
            }
        else:
            classified_lines["sf_line"] = {
                "pdf_xy": icon_xy, "bbox": control_line_icon["bbox"],
                "ambiguous": False, "source": "control_line_icon_match_fallback",
            }
    north_heading = extract_north_heading(page, log=log)
    reorder = resolve_direction_and_reorder_centreline(
        centreline, classified_lines["sf_line"], direction_arrow, log=log)
    if reorder.get("status") == "resolved" and centreline is not None:
        centreline["points_pdf"] = reorder["points_pdf"]
        centreline["point_count"] = len(reorder["points_pdf"])
        centreline["direction_reorder_diagnostics"] = reorder["diagnostics"]
        direction = reorder["direction"]
    else:
        direction = None
        log(f"direction of travel: not resolved ({reorder.get('reason', reorder.get('status'))})")

    log(f"corner labels: {len(corner_labels['markers'])}, "
        f"marshal lights: {len(marshal_lights['markers'])}, "
        f"marshal posts: {len(marshal_posts['markers'])}, "
        f"straight-mode bands: {len(straight_mode_bands)}, "
        f"overtake markers: {len(overtake_markers)}, "
        f"safety-car lines: {len(classified_lines['safety_car_lines'])}, "
        f"other line marks: {len(classified_lines['other_line_marks'])}, "
        f"S/F line: {'found' if classified_lines['sf_line'] else 'not found'}, "
        f"direction arrow: {direction_arrow['status']}")

    graphical_elements = {
        "track_centreline": centreline,
        "pit_lane": pit_lane,
        "marshal_lights": marshal_lights["markers"],
        "marshal_posts": marshal_posts["markers"],
        "corner_labels": corner_labels["markers"],
        "straight_mode_markers": straight_mode_bands,
        "overtake_markers": overtake_markers,
        "safety_car_lines": classified_lines["safety_car_lines"],
        "sf_line": classified_lines["sf_line"],
        "s1_marker": classified_lines["s1_marker"],
        "s2_marker": classified_lines["s2_marker"],
        "speed_trap_marker": classified_lines["speed_trap_marker"],
        "other_line_marks": classified_lines["other_line_marks"],
        "direction_arrow": direction_arrow,
    }

    text_box_counts = collections.Counter(t["classification"] for t in text_boxes)
    cardinality = {
        "text_boxes_total": len(text_boxes),
        "text_boxes_by_classification": dict(text_box_counts),
        "track_centreline": 1 if centreline else 0,
        "pit_lane": 1 if pit_lane else 0,
        "marshal_lights": len(marshal_lights["markers"]),
        "marshal_posts": len(marshal_posts["markers"]),
        "corner_labels": len(corner_labels["markers"]),
        "straight_mode_markers": len(straight_mode_bands),
        "overtake_markers": len(overtake_markers),
        "safety_car_lines": len(classified_lines["safety_car_lines"]),
        "sf_line": 1 if classified_lines["sf_line"] else 0,
        "s1_marker": 1 if classified_lines["s1_marker"] else 0,
        "s2_marker": 1 if classified_lines["s2_marker"] else 0,
        "speed_trap_marker": 1 if classified_lines["speed_trap_marker"] else 0,
        "other_line_marks": len(classified_lines["other_line_marks"]),
        "direction_arrow": 1 if direction_arrow["status"] != "not identified" else 0,
        "north_heading": 1 if north_heading["status"] == "identified" else 0,
        "direction_resolved": 1 if direction is not None else 0,
    }
    log(f"cardinality: {cardinality}")

    return {
        "source": {"pdf_path": str(pdf_path), "page_number": page_number,
                   "mediabox": page.mediabox},
        "north_heading_deg": north_heading.get("north_heading_deg"),
        "north_heading_convention": north_heading.get("convention"),
        "north_heading_detail": north_heading,
        "direction": direction,
        "text_boxes": text_boxes,
        "legend": {"box": legend.get("box"), "lines": legend.get("lines", [])},
        "circuit_data": {k: v for k, v in circuit_data.items() if k != "raw"},
        "track_colour": None if track_colour is None else list(track_colour),
        "track_colour_report": colour_report,
        "centreline_diagnostics": centreline_diag,
        "graphical_elements": graphical_elements,
        "cardinality": cardinality,
        "notes": notes,
    }


def _safe_stem(pdf_path: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", Path(pdf_path).stem)


_COPYRIGHT_LINE_RE = re.compile(r"^\s*(©|\(c\)|copyright\b)", re.IGNORECASE)


def _find_copyright_line(text_boxes: list[dict]) -> str | None:
    for tb in text_boxes:
        if tb.get("classification") != "footer":
            continue
        text = (tb.get("text") or "").strip()
        if _COPYRIGHT_LINE_RE.match(text):
            return text
    return None


def _notice(generated_at: str, copyright_line: str | None) -> dict:
    if copyright_line:
        source = (
            f'Data in this file was extracted from a circuit map document '
            f'published at fia.com. The source document itself states: '
            f'"{copyright_line}". This notice does not grant any rights in it.'
        )
    else:
        source = ("Data in this file was extracted from a circuit map document "
                   "published at fia.com, copyrighted by its rights holder. This "
                   "notice does not grant any rights in it.")
    return {
        "source": source,
        "usage": "Generated for your own personal, non-commercial use. Do not "
                 "distribute, publish, upload, or share this file or its contents.",
        "scope": "This restriction applies only to this generated data file, not "
                 "to the F1Unleashed software that produced it. F1Unleashed's own "
                 "source code is separately open-source licensed (see LICENSE) and "
                 "remains freely distributable.",
        "generator": "Produced by F1Unleashed (https://github.com/nelsonsousa/f1-unleashed)",
        "generated_at": generated_at,
    }


def extract_and_save(pdf_path: str, page_number: int, output_dir: Path | None = None) -> Path:
    result = extract_page(pdf_path, page_number)
    generated_at = datetime.now(timezone.utc).isoformat()
    copyright_line = _find_copyright_line(result.get("text_boxes", []))
    result = {"_notice": _notice(generated_at, copyright_line), **result}
    out_dir = output_dir or (TMP_DIR / "page_extracts")
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{_safe_stem(pdf_path)}_page{page_number}.json"
    with open(out_path, "w") as f:
        json.dump(result, f, indent=2, sort_keys=False)
    logger.info("FIA page extractor: wrote %s", out_path)
    return out_path


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--pdf", required=True)
    ap.add_argument("--page", type=int, required=True)
    ap.add_argument("--out-dir", default=None)
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    path = extract_and_save(args.pdf, args.page,
                            Path(args.out_dir) if args.out_dir else None)
    print(path)
