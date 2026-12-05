"""Suzuka junction."""
from __future__ import annotations

from collections import Counter, defaultdict

import numpy as np
import shapely
from scipy.spatial import Voronoi
from shapely.geometry import Polygon
from shapely.strtree import STRtree

from app.trackmap_core.medial_axis import (
    resample_closed, repaired_loops, winding)

FAR_GAP = 20
SITE_TOL = 0.15
H = 0.05
PARTNER = {"SW": "NE", "NE": "SW", "NW": "SE", "SE": "NW"}
LOCATION_KEY = "suzuka"


def is_suzuka(track_object):
    text = " ".join(str(track_object.get(k) or "") for k in ("trackLocation", "eventOfficialName"))
    return LOCATION_KEY in text.lower()


def black_junction(tris):
    polys = [Polygon(t) for t in tris]
    tree = STRtree(polys)
    pieces = []
    for i, p in enumerate(polys):
        if p.area <= 0:
            continue
        for j in tree.query(p, predicate="intersects"):
            j = int(j)
            if j <= i:
                continue
            x = p.intersection(polys[j])
            if x.area <= 1e-6:
                continue
            if j - i > FAR_GAP:
                pieces.append(x)
    if not pieces:
        raise ValueError("suzuka: no far-apart overlapping black triangles, junction J not found")
    J = shapely.unary_union(pieces)
    if J.geom_type != "Polygon":
        raise ValueError(f"suzuka: junction J is a {J.geom_type}, expected exactly one Polygon")
    return J


def _prune(adj, protect=()):
    adj = {v: set(n) for v, n in adj.items()}
    changed = True
    while changed:
        changed = False
        for v in [v for v, n in adj.items() if len(n) <= 1 and v not in protect]:
            for w in adj[v]:
                adj[w].discard(v)
            del adj[v]
            changed = True
    return adj


def _n_branch(adj):
    return sum(1 for n in adj.values() if len(n) > 2)


def _walk_path(adj, start, first):
    out = [start, first]
    while True:
        cur, prev = out[-1], out[-2]
        nxt = [w for w in adj[cur] if w != prev]
        if len(nxt) != 1:
            return out, cur
        if nxt[0] == start:
            return out, start
        out.append(nxt[0])


def _quadrant(v):
    return ("N" if v[1] > 0 else "S") + ("E" if v[0] > 0 else "W")


def _band_inside(P, A, B, chunk=4000):
    out = np.zeros(len(P), bool)
    for k in range(0, len(P), chunk):
        w = winding(P[k:k + chunk], A) - winding(P[k:k + chunk], B)
        out[k:k + chunk] = w != 0
    return out


def _skeleton(A, B, J):
    SA, SB = resample_closed(A, H), resample_closed(B, H)
    SA = SA[shapely.distance(J, shapely.points(SA)) > SITE_TOL]
    SB = SB[shapely.distance(J, shapely.points(SB)) > SITE_TOL]
    pts = np.vstack([SA, SB])
    lab = np.concatenate([np.zeros(len(SA), int), np.ones(len(SB), int)])
    vor = Voronoi(pts)
    rp = vor.ridge_points
    rv = np.array([r if len(r) == 2 else (-1, -1) for r in vor.ridge_vertices])
    keep = (lab[rp[:, 0]] != lab[rp[:, 1]]) & (rv[:, 0] >= 0) & (rv[:, 1] >= 0)
    rv = rv[keep]
    V = vor.vertices
    used = np.unique(rv)
    ok = np.zeros(len(V), bool)
    ok[used] = _band_inside(V[used], A, B)
    rv = rv[ok[rv[:, 0]] & ok[rv[:, 1]]]
    adj = defaultdict(set)
    for a, b in rv:
        if a != b:
            adj[int(a)].add(int(b))
            adj[int(b)].add(int(a))
    return V, dict(adj)


def _arm_ends(adj, V, J):
    inJ = {v for v in adj if shapely.contains_xy(J, *V[v])}
    ends = sorted({v for v in adj if v not in inJ and any(w in inJ for w in adj[v])})
    out = {v: {w for w in n if w not in inJ} for v, n in adj.items() if v not in inJ}
    out = _prune(out, protect=set(ends))
    ends = [v for v in ends if v in out and len(out[v]) == 1]
    out = _prune(out, protect=set(ends))
    return out, ends


def _walk_lobes(out, ends, V, Jc):
    endq = defaultdict(list)
    for v in ends:
        endq[_quadrant(V[v] - Jc)].append(v)
    if sorted(endq) != ["NE", "NW", "SE", "SW"] or any(len(v) != 1 for v in endq.values()):
        raise ValueError(f"suzuka: arm ends are not one per quadrant: "
                         f"{ {q: len(v) for q, v in sorted(endq.items())} }")
    if _n_branch(out) != 0:
        raise ValueError("suzuka: branch nodes outside J")
    E = {q: v[0] for q, v in endq.items()}
    lobe = {}
    for q, v in E.items():
        path, last = _walk_path(out, v, next(iter(out[v])))
        lobe[q] = (path, [k for k, u in E.items() if u == last][0])
    return E, lobe


def _join(E, lobe, V, n_graph):
    seq, q, used = [], "SW", set()
    for _ in range(2):
        b = PARTNER[q]
        seq += [V[E[q]], V[E[b]]]
        path, reached = lobe[b]
        seq += [V[u] for u in path[1:-1]]
        used.update(path)
        q = reached
    if q != "SW":
        raise ValueError("suzuka: walk does not close after two passes")
    if len(used) != n_graph:
        raise ValueError(f"suzuka: walk covers {len(used)} of {n_graph} skeleton vertices")
    Pl = np.array(seq)
    return Pl[np.r_[True, np.hypot(*np.diff(Pl, axis=0).T) > 1e-12]]


def suzuka_loop(tris, cd):
    cents, _seqs, _stubs = repaired_loops(cd)
    if len(cents) != 2:
        raise ValueError(f"suzuka: expected 2 contour sides, got {sorted(cents)}")
    A, B = cents[0], cents[1]
    J = black_junction(tris)
    V, adj = _skeleton(A, B, J)
    out, ends = _arm_ends(adj, V, J)
    E, lobe = _walk_lobes(out, ends, V, np.array(J.centroid.coords[0]))
    loop = _join(E, lobe, V, len(out))
    return loop, {"junction_area_pt2": float(J.area), "arm_ends": len(ends),
                  "n_graph": len(out), "n_cycle": len(out), "n_branch": 0}, A, B
