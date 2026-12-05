"""Cut and scale centerline."""

from __future__ import annotations

import logging

import numpy as np

from app.services.trackmap.centerline_extractor import Point
from app.services.trackmap.centerline_finalizer import _find_control_line_insertion
from app.services.trackmap_pure.extract_direction import orient_to_travel
from app.services.trackmap_pure.smooth_centerline import (
    DS_GRID_M, TAU, loop_len, smooth_and_refine)
from app.trackmap_core.resample import DS_IN_M

logger = logging.getLogger(__name__)

_MIN_POINTS = 3


def _first_index_after(points: list[Point], control_point: Point) -> int:
    seg_index, _t, _interp = _find_control_line_insertion(points, control_point)
    return (seg_index + 1) % len(points)


def _cut_at_control(points: list[Point], control_point: Point) -> list[Point]:
    k = _first_index_after(points, control_point)
    return points[k:] + points[:k]


def _arc_at(points: np.ndarray) -> np.ndarray:
    seg = np.linalg.norm(np.diff(points, axis=0), axis=1)
    return np.concatenate([[0.0], np.cumsum(seg)])


def _sector_lengths_m(raw_m: np.ndarray, smoothed_m: np.ndarray, smoothed_length_m: float,
                      factor: float, sector_length: dict, track_length_m: float) -> dict:
    raw_s, sm_s = _arc_at(raw_m), _arc_at(smoothed_m)
    s1 = sector_length["S1"]["length"]
    bounds = []
    for bnd in (s1, s1 + sector_length["S2"]["length"]):
        i = min(int(np.searchsorted(raw_s, bnd)), len(raw_s) - 1)
        bounds.append(sm_s[i] + (bnd - raw_s[i]))
    before = {"S1": bounds[0], "S2": bounds[1] - bounds[0], "S3": smoothed_length_m - bounds[1]}
    after = {"S1": factor * bounds[0], "S2": factor * (bounds[1] - bounds[0]),
             "S3": track_length_m - factor * bounds[1]}
    return {"before": before, "after": after}


def cut_and_scale_centerline(state: dict) -> dict:
    track_object = state["trackObject"]
    elements = state["elementsObject"]

    centerline = track_object.get("centerline")
    if not centerline or "points" not in centerline:
        raise ValueError(
            "cutAndScaleCenterline: trackObject.centerline.points missing -- extract_centerline "
            "must run before cut_and_scale_centerline")
    control_line = track_object.get("trackMarkers", {}).get("controlLine")
    if not control_line or "position" not in control_line:
        raise ValueError(
            "cutAndScaleCenterline: trackObject.trackMarkers.controlLine.position missing "
            "-- extract_markers must run before cut_and_scale_centerline")
    track_data = track_object.get("trackData")
    if not track_data or "trackLength" not in track_data:
        raise ValueError(
            "cutAndScaleCenterline: trackObject.trackData.trackLength missing -- "
            "extract_info_panel must run before cut_and_scale_centerline")
    if "metersPerPt" not in track_object or "directionOfTravel" not in track_object:
        raise ValueError(
            "cutAndScaleCenterline: metersPerPt/directionOfTravel missing -- extract_centerline "
            "and extract_direction must run first")

    control_point: Point = (control_line["position"]["x"], control_line["position"]["y"])
    points = [(p["x"], p["y"]) for p in centerline["points"]]
    if len(points) < _MIN_POINTS:
        raise ValueError(f"cutAndScaleCenterline: centerline has {len(points)} point(s), "
                         f"need at least {_MIN_POINTS}")

    heading = track_object["directionOfTravel"]
    if orient_to_travel(points, control_point, heading) is not points:
        raise ValueError("cutAndScaleCenterline: centerline is not oriented to the direction "
                         "of travel")

    cut = _cut_at_control(points, control_point)
    mpp0 = track_object["metersPerPt"]
    track_length_m = float(track_data["trackLength"])
    result = smooth_and_refine(np.array(cut) * mpp0, track_length_m)

    mpp = mpp0 * result["scale_factor"]
    final_pt = result["grid"] / mpp
    raw_m = np.array(cut) * mpp0
    sectors = _sector_lengths_m(raw_m, result["smoothed"], result["length_before_refine"],
                                result["scale_factor"], track_data["sectorLength"], track_length_m)
    check = {
        "tau": TAU, "dsInM": DS_IN_M, "dsGridM": DS_GRID_M,
        "publishedLengthM": track_length_m,
        "lengthBeforeRefineM": result["length_before_refine"],
        "lengthAfterRefineM": result["length_after_refine"],
        "residualM": result["length_after_refine"] - track_length_m,
        "scaleFactor": result["scale_factor"],
        "metersPerPtProvisional": mpp0,
        "sectorLengthsBeforeRefineM": sectors["before"],
        "sectorLengthsAfterRefineM": sectors["after"],
    }
    logger.info("cutAndScaleCenterline: scale factor %.6f, length %.3f m (published %s), "
                "residual %.4f m", result["scale_factor"], loop_len(result["grid"]),
                track_length_m, check["residualM"])

    new_track_object = {
        **track_object,
        "centerline": {"points": [{"x": float(x), "y": float(y)} for x, y in final_pt]},
        "metersPerPt": mpp,
        "centerlineFirstIndex": _first_index_after(points, control_point),
        "centerlineLengthCheck": check,
    }
    return {"trackObject": new_track_object, "elementsObject": list(elements)}
