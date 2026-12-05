"""Loop."""
from __future__ import annotations

import numpy as np

from app.trackmap_core.medial_axis import (
    H_SAMPLE,
    contour_pair,
    loop_length,
    medial_axis,
)
from app.trackmap_core.resample import DS_IN_M, resample_arc
from app.trackmap_core.ribbon_contours import contour_dict
from app.trackmap_core.suzuka_junction import suzuka_loop


def _simple_loop(cd: dict) -> tuple[np.ndarray, dict, np.ndarray, np.ndarray]:
    outer, inner, stubs = contour_pair(cd)
    r = medial_axis(outer, inner, H_SAMPLE)
    if r["n_cycle"] != r["n_graph"] or r["n_branch"] != 0:
        raise ValueError(
            f"extractCenterline: medial axis is not a single closed cycle "
            f"(cycle {r['n_cycle']}, graph {r['n_graph']}, branch nodes {r['n_branch']})")
    clear = r["clear_A"]
    return r["P"], {"n_graph": r["n_graph"], "n_cycle": r["n_cycle"], "n_branch": r["n_branch"],
                    "clearance_pt": {"median": float(np.median(clear)),
                                     "p1": float(np.percentile(clear, 1)),
                                     "p99": float(np.percentile(clear, 99))},
                    "stub_sites": len(stubs)}, outer, inner


def ribbon_loop(tris: list, width_pt: float, slug: str, suzuka: bool
                ) -> tuple[np.ndarray, dict, np.ndarray, np.ndarray]:
    cd = contour_dict(tris, width_pt, slug)
    if suzuka:
        loop, info, side_a, side_b = suzuka_loop(tris, cd)
        info["method_variant"] = "suzuka-junction"
        return loop, info, side_a, side_b
    return _simple_loop(cd)


def provisional_metres(loop_pt: np.ndarray, track_length_m: float) -> tuple[np.ndarray, float]:
    mpp0 = track_length_m / loop_length(loop_pt)
    resampled = resample_arc(loop_pt, DS_IN_M / mpp0)
    return resampled, track_length_m / loop_length(resampled)
