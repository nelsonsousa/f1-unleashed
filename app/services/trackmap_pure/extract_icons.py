"""Extract icons."""

from __future__ import annotations

from app.services.trackmap.checkered_flag_matcher import (
    MatchAttempt,
    Triangle,
    compare_icon_to_candidate,
    decide_winner,
    describe_decision_failure,
    split_colour_family_into_components,
)

BLACK_FILL_COLOUR = 0.0
DARK_FILL_MAX = 0.4

_LABELS = ("startLine", "controlLine")


def _is_dark_grey(colour) -> bool:
    return isinstance(colour, (int, float)) and not isinstance(colour, bool) and colour <= DARK_FILL_MAX


def _is_black_candidate_triangle(obj: dict) -> bool:
    return (
        "text" not in obj
        and bool(obj["fill"])
        and _is_dark_grey(obj["non_stroking_color"])
        and len(obj["pts"]) == 3
    )


def _triangle_of(obj: dict) -> Triangle:
    return tuple(tuple(p) for p in obj["pts"])


def _build_triangle_pool(elements: list[dict]) -> tuple[list[dict], dict[Triangle, dict]]:
    candidates = [obj for obj in elements if _is_black_candidate_triangle(obj)]
    tri_to_obj: dict[Triangle, dict] = {}
    for obj in candidates:
        tri = _triangle_of(obj)
        if tri in tri_to_obj:
            raise ValueError(
                "extractIcons: duplicate candidate triangle points found -- cannot "
                "unambiguously map matched triangles back to their source objects"
            )
        tri_to_obj[tri] = obj
    return candidates, tri_to_obj


def _match_label(icon_shapes: list[dict], candidate_tris: list[Triangle], label: str) -> MatchAttempt:
    components = split_colour_family_into_components(list(enumerate(candidate_tris)))
    if not components:
        raise ValueError(f"extractIcons: no candidate triangles remain to match {label!r}")

    attempts: list[MatchAttempt] = []
    for comp in components:
        detail = compare_icon_to_candidate(icon_shapes, comp)
        diff_score = None if detail.rejected_reason is not None else 1.0 - detail.score
        attempts.append(MatchAttempt(
            n_triangles=len(comp),
            bbox=_bbox_of(comp),
            tris=comp,
            score=detail.score,
            diff_score=diff_score,
            rejected_reason=detail.rejected_reason,
            detail=detail,
        ))
    attempts.sort(key=lambda a: (a.diff_score if a.diff_score is not None else 1.0))

    winner = decide_winner(attempts)
    if winner is None:
        reason = describe_decision_failure(attempts, label)
        raise ValueError(f"extractIcons: {reason}")
    return winner


def _bbox_of(tris: list[Triangle]) -> tuple[float, float, float, float]:
    xs = [p[0] for t in tris for p in t]
    ys = [p[1] for t in tris for p in t]
    return (min(xs), min(ys), max(xs), max(ys))


def _icon_result(winner: MatchAttempt) -> dict:
    x0, y0, x1, y1 = winner.bbox
    return {
        "bbox": {"x0": x0, "y0": y0, "x1": x1, "y1": y1},
        "triangles": [[{"x": x, "y": y} for x, y in tri] for tri in winner.tris],
        "diffScore": winner.diff_score,
    }


def extract_icons(state: dict) -> dict:
    track_object = state["trackObject"]
    elements = state["elementsObject"]

    legend = track_object.get("legend")
    if not legend or "startLine" not in legend or "controlLine" not in legend:
        raise ValueError(
            "extractIcons: trackObject.legend.startLine/controlLine missing -- extract_legend "
            "must run before extract_icons"
        )

    candidates, tri_to_obj = _build_triangle_pool(elements)
    if not candidates:
        raise ValueError("extractIcons: no black candidate triangles found in elementsObject")

    pool_tris = [_triangle_of(obj) for obj in candidates]
    black_tris = [_triangle_of(obj) for obj in candidates if obj["non_stroking_color"] == BLACK_FILL_COLOUR]
    claimed: set[Triangle] = set()
    winners: dict[str, MatchAttempt] = {}

    for label in _LABELS:
        icon_shapes = legend[label]["objects"]
        try:
            winner = _match_label(icon_shapes, [t for t in black_tris if t not in claimed], label)
        except ValueError:
            winner = _match_label(icon_shapes, [t for t in pool_tris if t not in claimed], label)
        claimed.update(winner.tris)
        winners[label] = winner

    removed_ids = {id(tri_to_obj[t]) for t in claimed}
    remaining_elements = [obj for obj in elements if id(obj) not in removed_ids]

    new_track_object = {
        **track_object,
        "startLineIcon": _icon_result(winners["startLine"]),
        "controlLineIcon": _icon_result(winners["controlLine"]),
    }

    return {"trackObject": new_track_object, "elementsObject": remaining_elements}
