"""Sh overlap chain."""
from __future__ import annotations

from dataclasses import dataclass

Point = tuple[float, float]
Triangle = tuple[Point, Point, Point]

GROW_PT = 0.1


def _polygon_area(poly: list[Point]) -> float:
    if len(poly) < 3:
        return 0.0
    total = 0.0
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        total += x1 * y2 - x2 * y1
    return abs(total) / 2.0


def _ensure_ccw(poly: list[Point]) -> list[Point]:
    total = 0.0
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        total += x1 * y2 - x2 * y1
    return poly if total >= 0 else poly[::-1]


def _inside(p: Point, a: Point, b: Point) -> bool:
    return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0]) >= 0


def _segment_intersect(p1: Point, p2: Point, a: Point, b: Point) -> Point:
    x1, y1 = p1
    x2, y2 = p2
    x3, y3 = a
    x4, y4 = b
    denom = (x2 - x1) * (y4 - y3) - (y2 - y1) * (x4 - x3)
    if abs(denom) < 1e-12:
        return p2
    t = ((x3 - x1) * (y4 - y3) - (y3 - y1) * (x4 - x3)) / denom
    return (x1 + t * (x2 - x1), y1 + t * (y2 - y1))


def _sutherland_hodgman(subject: list[Point], clip: list[Point]) -> list[Point]:
    output = _ensure_ccw(list(subject))
    clip = _ensure_ccw(list(clip))
    for i in range(len(clip)):
        if not output:
            break
        a, b = clip[i], clip[(i + 1) % len(clip)]
        input_list, output = output, []
        for j in range(len(input_list)):
            current, prev = input_list[j], input_list[j - 1]
            current_in, prev_in = _inside(current, a, b), _inside(prev, a, b)
            if current_in:
                if not prev_in:
                    output.append(_segment_intersect(prev, current, a, b))
                output.append(current)
            elif prev_in:
                output.append(_segment_intersect(prev, current, a, b))
    return output


def _overlap_area(t1: Triangle, t2: Triangle) -> float:
    return _polygon_area(_sutherland_hodgman(list(t1), list(t2)))


def _grow_from_centroid(tri: Triangle, d: float) -> Triangle:
    cx = sum(p[0] for p in tri) / 3.0
    cy = sum(p[1] for p in tri) / 3.0
    grown = []
    for x, y in tri:
        dx, dy = x - cx, y - cy
        dist = (dx * dx + dy * dy) ** 0.5
        if dist < 1e-12:
            grown.append((x, y))
            continue
        scale = (dist + d) / dist
        grown.append((cx + dx * scale, cy + dy * scale))
    return tuple(grown)


def _candidate_overlaps_reference(reference: Triangle, candidate: Triangle, grow: float) -> bool:
    """Candidate overlaps reference."""
    return _overlap_area(reference, _grow_from_centroid(candidate, grow)) > 0.0


@dataclass
class ChainResult:
    triangles: list[Triangle]
    start_index: int
    end_index: int
    n_chains: int
    second_longest_size: int
    closing_gap_pt: float


def extract_longest_chain(triangles: list[Triangle], grow: float = GROW_PT) -> ChainResult:
    """Extract longest chain."""
    n = len(triangles)
    if n == 0:
        raise ValueError("extract_longest_chain: no triangles given")

    chains: list[list[int]] = []
    i = 0
    while i < n:
        current = [i]
        j = i
        while j < n - 1:
            candidate = j + 1
            last_idx = current[-1]
            second_last_idx = current[-2] if len(current) >= 2 else None
            joins = _candidate_overlaps_reference(triangles[last_idx], triangles[candidate], grow)
            if not joins and second_last_idx is not None:
                joins = _candidate_overlaps_reference(triangles[second_last_idx], triangles[candidate], grow)
            if not joins:
                break
            current.append(candidate)
            j = candidate
        chains.append(current)
        i = j + 1

    chains.sort(key=len, reverse=True)
    best = chains[0]
    second_longest = len(chains[1]) if len(chains) > 1 else 0

    def centroid(tri: Triangle) -> Point:
        return (sum(p[0] for p in tri) / 3.0, sum(p[1] for p in tri) / 3.0)

    c_first, c_last = centroid(triangles[best[0]]), centroid(triangles[best[-1]])
    closing_gap = ((c_first[0] - c_last[0]) ** 2 + (c_first[1] - c_last[1]) ** 2) ** 0.5

    return ChainResult(
        triangles=[triangles[idx] for idx in best],
        start_index=best[0],
        end_index=best[-1],
        n_chains=len(chains),
        second_longest_size=second_longest,
        closing_gap_pt=closing_gap,
    )
