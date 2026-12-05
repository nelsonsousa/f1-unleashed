"""Track metadata."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from app.config import DATA_DIR
from app.trackmap_core.geometry import (
    Centreline,
    _choose_rotation_deg,
    _content_bbox,
    _corner_label_sort_key,
    _min_bounding_box,
    _pit_straight_angle_deg,
    _rotate_points,
    _straight_mode_zone_bounds,
)


def _direction_label(direction: str | None) -> str | None:
    if direction is None:
        return None
    d = direction.strip().lower()
    if d.startswith("clock"):
        return "CW"
    if d.startswith("counter") or d.startswith("anti"):
        return "CCW"
    return direction


def build_track_metadata(json_path: str | Path, output_path: str | Path | None = None,
                          location: str | None = None) -> dict:
    result = json.loads(Path(json_path).read_text())
    ge = result["graphical_elements"]
    centreline = ge.get("track_centreline")
    if not centreline:
        raise ValueError("no track_centreline in this extract; cannot build track metadata")
    cl = Centreline(centreline["points_pdf"])

    sf = ge.get("sf_line")
    sf_xy = np.array(sf["pdf_xy"], dtype=float) if sf else cl.pts[0]

    circuit_data = result.get("circuit_data") or {}
    published_length_m = circuit_data.get("published_length_m")
    svg_to_meters = (published_length_m / cl.length) if published_length_m and cl.length else None

    def station_m(station_svg: float) -> float | None:
        return station_svg * svg_to_meters if svg_to_meters is not None else None

    def zone_length_m(entry: dict, exit_: dict) -> float | None:
        span = (exit_["station"] - entry["station"]) % cl.length
        return station_m(span)

    dp: list[dict] = []

    def add_dp(kind: str, label, xy) -> dict:
        proj = cl.project(xy)
        dp.append({"kind": kind, "label": label, "station_m": station_m(proj["station"]),
                   "pdf_xy": [round(float(xy[0]), 4), round(float(xy[1]), 4)]})
        return proj

    add_dp("sf", "S/F", sf_xy)

    for key, kind in (("s1_marker", "s1"), ("s2_marker", "s2"), ("speed_trap_marker", "speed_trap")):
        m = ge.get(key)
        if m is not None:
            add_dp(kind, m.get("name", kind), m["pdf_xy"])

    da = ge.get("direction_arrow") or {}
    if da.get("status") != "not identified" and da.get("tip_pdf_xy"):
        add_dp("grid_start", "grid start", da["tip_pdf_xy"])

    for m in ge.get("marshal_lights") or []:
        add_dp("marshal_sector_boundary", m["label"], m["pdf_xy"])

    for m in sorted(ge.get("corner_labels") or [],
                     key=lambda m: _corner_label_sort_key(m["label"])):
        add_dp("corner_marker", m["label"], m["pdf_xy"])

    for ot in ge.get("overtake_markers") or []:
        kind = "overtake_detection" if ot.get("label_kind") == "D" else "overtake_activation"
        add_dp(kind, ot.get("label_kind"), ot["pdf_xy"])

    straight_zones = {"normal_grip": [], "low_grip": []}
    for band in ge.get("straight_mode_markers") or []:
        tag = band.get("tag") or "normal_grip"
        entry, exit_ = _straight_mode_zone_bounds(cl, band)
        add_dp("straight_mode_start", band.get("zone"), entry["xy"])
        add_dp("straight_mode_end", band.get("zone"), exit_["xy"])
        straight_zones.setdefault(tag, []).append(
            {"zone": band.get("zone"), "length_m": zone_length_m(entry, exit_)})

    bbox = _min_bounding_box(cl.pts)
    rotation_deg = _choose_rotation_deg(cl, sf_xy)
    mb = _content_bbox(_rotate_points(cl.pts, rotation_deg))
    pit_straight_angle_deg = _pit_straight_angle_deg(cl, sf_xy)
    rotated_pit_straight_angle_deg = ((pit_straight_angle_deg + rotation_deg + 90.0) % 180.0) - 90.0

    sectors = circuit_data.get("sectors") or {}
    sector_m = {
        "s1": sectors.get("SECTOR1"),
        "s2": sectors.get("SECTOR2"),
        "s3": sectors.get("SECTOR3"),
    }

    raw_cardinality = result.get("cardinality") or {}

    from app.services.circuit_geo import resolve_sf_anchor, utm_grid_convergence_deg
    sf_anchor = resolve_sf_anchor(location)

    raw_heading = result.get("north_heading_deg")
    north_heading_deg = raw_heading
    north_heading_deg_as_drawn = None
    grid_convergence_deg = None
    if sf_anchor is not None and raw_heading is not None:
        grid_convergence_deg = utm_grid_convergence_deg(sf_anchor["lat"], sf_anchor["lon"])
        north_heading_deg_as_drawn = raw_heading
        north_heading_deg = round(raw_heading - grid_convergence_deg) % 360

    metadata = {
        "source": result.get("source"),
        "sf_geo": {"lat": sf_anchor["lat"], "lon": sf_anchor["lon"]} if sf_anchor else None,
        "length_m": published_length_m,
        "svg_to_meters": svg_to_meters,
        "centreline_points_pdf": cl.pts.tolist(),
        "track_centreline_point_count": centreline.get("point_count"),
        "cardinality": {
            "track_centreline": raw_cardinality.get("track_centreline"),
            "pit_lane": raw_cardinality.get("pit_lane"),
            "sf_line": raw_cardinality.get("sf_line"),
            "marshal_lights": raw_cardinality.get("marshal_lights"),
            "marshal_posts": raw_cardinality.get("marshal_posts"),
        },
        "direction": _direction_label(result.get("direction")),
        "north_heading_deg": north_heading_deg,
        "rotation_deg": round(rotation_deg, 2),
        "pit_straight_angle_deg": round(rotated_pit_straight_angle_deg, 2),
        "sectors_m": sector_m,
        "viewbox": {"x": mb[0], "y": mb[1], "width": mb[2] - mb[0], "height": mb[3] - mb[1]},
        "rotated_bounding_box": {
            "angle_deg": round(bbox["angle_deg"], 2),
            "width": round(bbox["width"], 4),
            "height": round(bbox["height"], 4),
        },
        "overtake_markers": {
            "detection_count": sum(1 for o in ge.get("overtake_markers") or [] if o.get("label_kind") == "D"),
            "activation_count": sum(1 for o in ge.get("overtake_markers") or [] if o.get("label_kind") == "A"),
        },
        "straight_mode_zones": {
            "normal_grip": {"count": len(straight_zones["normal_grip"]), "zones": straight_zones["normal_grip"]},
            "low_grip": {"count": len(straight_zones["low_grip"]), "zones": straight_zones["low_grip"]},
        },
        "corner_count": len(ge.get("corner_labels") or []),
        "track_markers": dp,
    }

    if north_heading_deg_as_drawn is not None:
        metadata["north_heading_deg_as_drawn"] = north_heading_deg_as_drawn
        metadata["utm_grid_convergence_deg"] = round(grid_convergence_deg, 4)

    if output_path is None:
        stem = Path(json_path).stem
        out_dir = DATA_DIR / "track_metadata"
        out_dir.mkdir(parents=True, exist_ok=True)
        output_path = out_dir / f"{stem}.json"
    else:
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)

    with open(output_path, "w") as f:
        json.dump(metadata, f, indent=2, sort_keys=False)
    return metadata


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--json", required=True)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    md = build_track_metadata(args.json, args.out)
    print(json.dumps(md, indent=2))
