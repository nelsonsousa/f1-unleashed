"""Extract centerline."""

from __future__ import annotations

import logging

from app.services.trackmap.centerline_extractor import extract_black_triangle_family, mode_altitude
from app.services.trackmap.sh_overlap_chain import extract_longest_chain
from app.trackmap_core.loop import provisional_metres, ribbon_loop
from app.trackmap_core.medial_axis import H_SAMPLE, loop_length, resample_n, self_intersections
from app.trackmap_core.suzuka_junction import is_suzuka
from app.trackmap_core.triangles import is_black_centerline_triangle as _is_black_centerline_triangle

logger = logging.getLogger(__name__)

CROSSING_CHECK_SPACING_M = 5.0


def _point_dict(p) -> dict:
    return {"x": float(p[0]), "y": float(p[1])}


def extract_centerline(state: dict) -> dict:
    track_object = state["trackObject"]
    elements = state["elementsObject"]

    track_data = track_object.get("trackData")
    if not track_data or "trackLength" not in track_data:
        raise ValueError("extractCenterline: trackObject.trackData.trackLength missing -- "
                         "extract_info_panel must run before extract_centerline")
    track_length_m = float(track_data["trackLength"])

    black_elements = [obj for obj in elements if _is_black_centerline_triangle(obj)]
    if not black_elements:
        raise ValueError("extractCenterline: no black centerline-family triangles found")

    black = extract_black_triangle_family(black_elements)
    black_f = [tuple(tuple(map(float, v)) for v in t) for t in black]
    slug = track_object.get("eventOfficialName", "unknown")
    chain = extract_longest_chain(black_f)
    min_idx, max_idx = chain.start_index, chain.end_index
    tris = chain.triangles
    width_pt = float(mode_altitude(tris))

    loop_pt, info, outer, inner = ribbon_loop(tris, width_pt, slug, is_suzuka(track_object))
    points, mpp = provisional_metres(loop_pt, track_length_m)

    n_cross = len(self_intersections(resample_n(
        points, max(200, int(track_length_m / CROSSING_CHECK_SPACING_M)))))
    expected_cross = 1 if is_suzuka(track_object) else 0
    if n_cross != expected_cross:
        raise ValueError(f"extractCenterline: {n_cross} self-crossing(s) on the centreline, "
                         f"expected {expected_cross}")

    info.update({"method": "candidate-c", "contourH": H_SAMPLE, "ribbonWidthPt": width_pt,
                 "selfCrossings": n_cross, "nTriangles": len(tris),
                 "loopLengthRawPt": loop_length(loop_pt),
                 "nChains": chain.n_chains, "secondLongestChainSize": chain.second_longest_size,
                 "closingGapPt": chain.closing_gap_pt})
    logger.info("extractCenterline: %s points, cycle %s, branch nodes %s, self-crossings %s",
                len(points), info["n_cycle"], info["n_branch"], n_cross)

    new_track_object = {
        **track_object,
        "centerline": {"points": [_point_dict(p) for p in points]},
        "metersPerPt": mpp,
        "centerlineExtraction": info,
        "centerlineTriangles": black_elements[min_idx:max_idx + 1],
        "trackOutline": {"outer": [_point_dict(p) for p in outer],
                         "inner": [_point_dict(p) for p in inner]},
    }

    removed_ids = {id(obj) for obj in black_elements[min_idx:max_idx + 1]}
    remaining_elements = [obj for obj in elements if id(obj) not in removed_ids]
    return {"trackObject": new_track_object, "elementsObject": remaining_elements}
