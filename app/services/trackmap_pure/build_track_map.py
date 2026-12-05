"""Build track map."""
from __future__ import annotations

import hashlib
import logging
from pathlib import Path

from app import parse_alerts
from app.services import circuit_geo, page_extractor
from app.services.trackmap.page_object_extractor import extract_full_circuit_map_page
from app.services.trackmap_pure.cut_and_scale_centerline import cut_and_scale_centerline
from app.services.trackmap_pure.extract_centerline import extract_centerline
from app.services.trackmap_pure.extract_corner_labels import extract_corner_labels
from app.services.trackmap_pure.extract_direction import extract_direction
from app.services.trackmap_pure.extract_icons import extract_icons
from app.services.trackmap_pure.extract_info_panel import extract_info_panel
from app.services.trackmap_pure.extract_legend import extract_legend
from app.services.trackmap_pure.extract_markers import extract_markers
from app.services.trackmap_pure.extract_marshall_sectors import extract_marshall_sectors
from app.services.trackmap_pure.extract_overtake_markers import extract_overtake_markers
from app.services.trackmap_pure.extract_straight_mode_zones import extract_straight_mode_zones
from app.services.trackmap_pure.filter_footer import filter_footer
from app.services.trackmap_pure.filter_header import filter_header
from app.services.trackmap_pure.smooth_centerline import DS_GRID_M, TAU
from app.trackmap_core.geometry import _min_bounding_box, _pit_straight_angle_deg
from app.trackmap_core.resample import DS_IN_M
from app.trackmap_core.render import render, track_markers, turning_direction
from app.trackmap_core.triangles import is_black_centerline_triangle

logger = logging.getLogger(__name__)

STAGES = (filter_header, filter_footer, extract_legend, extract_info_panel, extract_centerline,
          extract_icons, extract_direction, extract_markers, extract_overtake_markers,
          extract_straight_mode_zones, extract_marshall_sectors, extract_corner_labels,
          cut_and_scale_centerline)


def _dedupe_strings(strings):
    seen = set()
    out = []
    for s in strings:
        key = (s["text"], tuple(round(v, 3) for v in s["bbox"]), s.get("font"), s.get("size"))
        if key not in seen:
            seen.add(key)
            out.append(s)
    return out


def initial_state(page) -> dict:
    return {"trackObject": {}, "elementsObject": _dedupe_strings(page.strings) + list(page.curves)}


def run_stages(pdf_path: str) -> tuple[dict, object]:
    page = extract_full_circuit_map_page(str(pdf_path))
    state = initial_state(page)
    for stage in STAGES:
        try:
            state = stage(state)
        except Exception as exc:
            exc.pdf_stage = stage.__name__
            raise
        logger.debug("stage %s done", stage.__name__)
    track_object = state["trackObject"]
    if "centerlineTriangles" in track_object:
        track_object["centerlineTriangleIndexes"] = _page_triangle_ranges(
            page.curves, track_object.pop("centerlineTriangles"))
    return track_object, page


def _page_triangle_ranges(curves: list, chosen: list) -> list:
    black = [c for c in curves if is_black_centerline_triangle(c)]
    position = {id(c): i for i, c in enumerate(black)}
    ranges: list = []
    for i in (position[id(c)] for c in chosen):
        if ranges and i == ranges[-1][1] + 1:
            ranges[-1][1] = i
        else:
            ranges.append([i, i])
    return ranges


def read_north_heading(pdf_path: str, page_index: int) -> int | None:
    heading = page_extractor.extract_north_heading(page_extractor.read_page(str(pdf_path), page_index))
    if heading.get("status") != "identified":
        parse_alerts.report("north_heading", f"north heading not identified: {heading.get('reason')}",
                            document=Path(pdf_path).name, log=logger)
        return None
    return heading["north_heading_deg"]


def correct_north_heading(raw: int | None, anchor: dict | None) -> tuple:
    if raw is None or anchor is None:
        return raw, None, None
    gamma = circuit_geo.utm_grid_convergence_deg(anchor["lat"], anchor["lon"])
    return round(raw - gamma) % 360, raw, round(gamma, 4)


def _anchor_for(track_object):
    return circuit_geo.resolve_sf_anchor(track_object.get("trackLocation"))


def build_metadata(track_object, rendered, pdf_path, north_raw):
    mpp = track_object["metersPerPt"]
    cl, features = rendered["centreline"], rendered["features"]
    length_m = float(track_object["trackData"]["trackLength"])
    anchor = _anchor_for(track_object)
    north, north_drawn, gamma = correct_north_heading(north_raw, anchor)
    rotation = rendered["rotation_deg"]
    box = _min_bounding_box(cl.pts)
    mb = rendered["content_bbox"]
    pit_angle = _pit_straight_angle_deg(cl, features["sf_xy"])
    markers, zones = track_markers(cl, features, mpp)
    sectors = track_object["trackData"]["sectorLength"]
    check = track_object["centerlineLengthCheck"]
    info = track_object["centerlineExtraction"]
    metadata = {
        "source": Path(pdf_path).name,
        "sf_geo": {"lat": anchor["lat"], "lon": anchor["lon"]} if anchor else None,
        "length_m": length_m,
        "svg_to_meters": 1.0,
        "centreline_points_pdf": cl.pts.tolist(),
        "track_centreline_point_count": len(cl.pts),
        "cardinality": {"track_centreline": 1, "pit_lane": None, "sf_line": 1,
                        "marshal_lights": len(features["lights"]), "marshal_posts": None,
                        "track_outline": 2},
        "direction": turning_direction(cl.pts),
        "north_heading_deg": north,
        "rotation_deg": round(rotation, 2),
        "pit_straight_angle_deg": round(((pit_angle + rotation + 90.0) % 180.0) - 90.0, 2),
        "sectors_m": {"s1": sectors["S1"]["length"], "s2": sectors["S2"]["length"],
                      "s3": sectors["S3"]["length"]},
        "viewbox": {"x": mb[0], "y": mb[1], "width": mb[2] - mb[0], "height": mb[3] - mb[1]},
        "rotated_bounding_box": {"angle_deg": round(box["angle_deg"], 2),
                                 "width": round(box["width"], 4), "height": round(box["height"], 4)},
        "overtake_markers": {"detection_count": int("detection" in features["overtake"]),
                             "activation_count": int("activation" in features["overtake"])},
        "straight_mode_zones": {
            "normal_grip": {"count": len(zones["normal_grip"]), "zones": zones["normal_grip"]},
            "low_grip": {"count": len(zones["low_grip"]), "zones": zones["low_grip"]}},
        "corner_count": len(features["corners"]),
        "track_markers": markers,
        "extraction": {
            "method": info["method"], "tau": TAU, "ds_in_m": DS_IN_M, "ds_out_m": DS_GRID_M,
            "loop_length_m": check["lengthAfterRefineM"], "published_length_m": length_m,
            "loop_length_error_pct": 100.0 * check["residualM"] / length_m,
            "branch_nodes": info["n_branch"], "cycle_equals_graph": info["n_cycle"] == info["n_graph"],
            "self_crossings": info["selfCrossings"], "contour_h": info["contourH"]},
    }
    if north_drawn is not None:
        metadata["north_heading_deg_as_drawn"] = north_drawn
        metadata["utm_grid_convergence_deg"] = gamma
    return metadata


def assemble(track_object, pdf_path, page_index):
    north_raw = read_north_heading(pdf_path, page_index)
    north, _, _ = correct_north_heading(north_raw, _anchor_for(track_object))
    rendered = render(track_object, north)
    metadata = build_metadata(track_object, rendered, pdf_path, north_raw)
    if "centerlineTriangleIndexes" in track_object:
        metadata["track_source"] = _track_source(track_object, pdf_path, page_index)
    return rendered["svg"], metadata, rendered


def _track_source(track_object, pdf_path, page_index) -> dict:
    sf = track_object["controlLinePosition"]
    return {
        "url": None,
        "sha256": hashlib.sha256(Path(pdf_path).read_bytes()).hexdigest(),
        "page": page_index,
        "triangles": track_object["centerlineTriangleIndexes"],
        "suzuka": track_object["centerlineExtraction"].get("method_variant") == "suzuka-junction",
        "reversed": track_object["centerlineReversed"],
        "first_index": track_object["centerlineFirstIndex"],
        "sf_pt": [sf["x"], sf["y"]],
        "m_per_pt": track_object["metersPerPt"],
    }


def log_parse_summary(track_object, page, metadata) -> None:
    try:
        event, document = parse_alerts.current()
        markers = track_object["trackMarkers"]
        found = {k: (v or {}).get("source") for k, v in markers.items() if k != "controlLine"}
        overtake = track_object.get("overtakeMarkers") or {}
        zones = track_object.get("straightModeZones") or {}
        normal, low = len(zones.get("normalGrip", [])), len(zones.get("lowGrip", []))
        corners = len(track_object.get("cornerLabels") or [])
        marshal = len(track_object.get("marshallSector") or [])
        check = track_object["centerlineLengthCheck"]
        sectors = track_object["trackData"]["sectorLength"]
        empty = [k for k, v in found.items() if not v]
        empty += [name for name, n in (("overtake", len(overtake)), ("sm_zones", normal + low),
                                       ("corners", corners), ("marshal", marshal)) if not n]
        logger.warning(
            "PDF parsed: event=%s document=%s circuit=%r location=%r length_m=%s "
            "sectors_m=%s/%s/%s m_per_pt=%.4f scale_factor=%.5f centreline_points=%s corners=%s marshal=%s "
            "sf_line=%s markers %s overtake=%s sm_zones normal=%s low=%s nothing found: %s",
            event, document, page.circuit_name, track_object.get("trackLocation") or page.circuit_location,
            metadata["length_m"], sectors["S1"]["length"], sectors["S2"]["length"], sectors["S3"]["length"],
            track_object["metersPerPt"], check["scaleFactor"], metadata["track_centreline_point_count"],
            corners, marshal, markers["controlLine"].get("source"),
            " ".join(f"{k}={v or 'missing'}" for k, v in found.items()),
            "+".join(sorted(overtake)) or "none", normal, low, ", ".join(empty) or "none")
    except Exception:
        logger.debug("parse summary unavailable", exc_info=True)


def build_track_map(pdf_path: str, location: str | None = None) -> tuple[str, dict]:
    track_object, page = run_stages(pdf_path)
    if location:
        track_object = {**track_object, "trackLocation": location}
    svg, metadata, _rendered = assemble(track_object, pdf_path, page.page_index)
    log_parse_summary(track_object, page, metadata)
    return svg, metadata
