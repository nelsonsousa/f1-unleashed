"""Medial axis."""
from __future__ import annotations

from collections import defaultdict

import numpy as np
from scipy.spatial import Voronoi, cKDTree

H_SAMPLE = 0.05
H_CHECK = 0.20


def loop_length(P):
    Q = np.roll(P, -1, axis=0)
    return float(np.hypot(*(Q - P).T).sum())


def contour_loops(d):
    side = d["site_side"]
    cents = [tuple(p) for p in d["site_centroids"]]
    adj = defaultdict(set)
    for a, b, m in d["edges"]:
        if m != 1:
            continue
        if side.get(a) is None or side.get(b) is None:
            continue
        if side[a] != side[b]:
            continue
        adj[a].add(b)
        adj[b].add(a)

    seen = set()
    loops = []
    for start in sorted(adj):
        if start in seen:
            continue
        chain = [start]
        seen.add(start)
        prev, cur = None, start
        while True:
            nxt = [v for v in sorted(adj[cur]) if v != prev and v not in seen]
            if not nxt:
                closed = prev is not None and start in adj[cur]
                loops.append((chain, closed))
                break
            cur, prev = nxt[0], cur
            chain.append(cur)
            seen.add(cur)
    out = {}
    for chain, closed in loops:
        s = side[chain[0]]
        out.setdefault(s, []).append({"sites": chain, "closed": closed,
                                      "pts": [cents[i] for i in chain]})
    for s in out:
        out[s].sort(key=lambda c: -len(c["sites"]))
    return out


def repaired_loops(d):
    side = d["site_side"]
    cents = np.array(d["site_centroids"], dtype=float)
    adj = defaultdict(set)
    for a, b, m in d["edges"]:
        if m != 1 or side.get(a) is None or side.get(b) is None or side[a] != side[b]:
            continue
        adj[a].add(b)
        adj[b].add(a)
    stubs = {v for v, n in adj.items() if len(n) == 1}

    loops = contour_loops(d)
    out = {}
    for s, chains in loops.items():
        if len(chains) == 1 and chains[0]["closed"]:
            out[s] = list(chains[0]["sites"])
            continue
        seq = []
        for c in sorted(chains, key=lambda c: c["sites"][0]):
            seq += list(c["sites"])
        out[s] = seq
    return {s: cents[np.array(v)] for s, v in out.items()}, out, sorted(stubs)


def signed_area(P):
    return 0.5 * float(np.sum(P[:, 0] * np.roll(P[:, 1], -1)
                              - np.roll(P[:, 0], -1) * P[:, 1]))


def orient_ccw(P):
    return P if signed_area(P) > 0 else P[::-1]


def resample_closed(P, h):
    Q = np.vstack([P, P[:1]])
    seg = np.hypot(*np.diff(Q, axis=0).T)
    s = np.concatenate([[0.0], np.cumsum(seg)])
    L = s[-1]
    n = max(8, int(round(L / h)))
    t = np.arange(n) * (L / n)
    return np.column_stack([np.interp(t, s, Q[:, 0]), np.interp(t, s, Q[:, 1])])


def resample_n(P, n):
    Q = np.vstack([P, P[:1]])
    seg = np.hypot(*np.diff(Q, axis=0).T)
    s = np.concatenate([[0.0], np.cumsum(seg)])
    t = np.arange(n) * (s[-1] / n)
    return np.column_stack([np.interp(t, s, Q[:, 0]), np.interp(t, s, Q[:, 1])])


def inside(P, poly):
    x, y = P[:, 0], P[:, 1]
    ax, ay = poly[:, 0], poly[:, 1]
    bx, by = np.roll(ax, -1), np.roll(ay, -1)
    c = np.zeros(len(P), dtype=bool)
    for i in range(len(poly)):
        cond = ((ay[i] > y) != (by[i] > y))
        with np.errstate(divide="ignore", invalid="ignore"):
            xin = (bx[i] - ax[i]) * (y - ay[i]) / (by[i] - ay[i]) + ax[i]
        c ^= cond & (x < xin)
    return c


def winding(P, poly):
    x, y = P[:, 0][:, None], P[:, 1][:, None]
    a = poly
    b = np.roll(poly, -1, axis=0)
    ax, ay, bx, by = a[:, 0][None], a[:, 1][None], b[:, 0][None], b[:, 1][None]
    isl = (bx - ax) * (y - ay) - (x - ax) * (by - ay)
    up = (ay <= y) & (by > y) & (isl > 0)
    dn = (ay > y) & (by <= y) & (isl < 0)
    return up.sum(1) - dn.sum(1)


def self_intersections(P):
    p = np.vstack([P, P[:1]])
    a, b = p[:-1], p[1:]
    n = len(a)
    hits = []
    for i in range(n):
        j = np.arange(i + 2, n)
        if i == 0:
            j = j[j != n - 1]
        if not len(j):
            continue
        d1 = b[i] - a[i]
        p3, d2 = a[j], b[j] - a[j]
        den = d1[0] * d2[:, 1] - d1[1] * d2[:, 0]
        ok = np.abs(den) > 1e-12
        with np.errstate(divide="ignore", invalid="ignore"):
            t = ((p3[:, 0] - a[i][0]) * d2[:, 1] - (p3[:, 1] - a[i][1]) * d2[:, 0]) / den
            u = ((p3[:, 0] - a[i][0]) * d1[1] - (p3[:, 1] - a[i][1]) * d1[0]) / den
        m = ok & (t >= 0) & (t <= 1) & (u >= 0) & (u <= 1)
        for jj in j[m]:
            hits.append((i, int(jj)))
    return hits


def contour_pair(cd):
    cents, _seqs, stubs = repaired_loops(cd)
    areas = {s: abs(signed_area(P)) for s, P in cents.items()}
    if len(areas) != 2:
        raise ValueError(f"expected 2 contour sides, got {sorted(areas)}")
    outer_side = max(areas, key=areas.get)
    inner_side = [s for s in areas if s != outer_side][0]
    return orient_ccw(cents[outer_side]), orient_ccw(cents[inner_side]), stubs


def medial_axis(outer, inner, h):
    A = resample_closed(outer, h)
    B = resample_closed(inner, h)
    pts = np.vstack([A, B])
    lab = np.concatenate([np.zeros(len(A), int), np.ones(len(B), int)])

    vor = Voronoi(pts)
    rp = vor.ridge_points
    rv = np.array([r if len(r) == 2 else (-1, -1) for r in vor.ridge_vertices])
    keep = (lab[rp[:, 0]] != lab[rp[:, 1]]) & (rv[:, 0] >= 0) & (rv[:, 1] >= 0)
    rv = rv[keep]

    V = vor.vertices
    used = np.unique(rv)
    ok = np.zeros(len(V), dtype=bool)
    ok[used] = inside(V[used], outer) & ~inside(V[used], inner)
    keep2 = ok[rv[:, 0]] & ok[rv[:, 1]]
    rv = rv[keep2]

    adj = defaultdict(set)
    for a, b in rv:
        if a != b:
            adj[int(a)].add(int(b))
            adj[int(b)].add(int(a))

    changed = True
    while changed:
        changed = False
        for v in [v for v, n in adj.items() if len(n) <= 1]:
            for w in list(adj[v]):
                adj[w].discard(v)
            del adj[v]
            changed = True

    deg = {v: len(n) for v, n in adj.items()}
    branch = [v for v, k in deg.items() if k > 2]

    start = min(adj)
    order = [start]
    prev, cur = None, start
    while True:
        nxt = [w for w in adj[cur] if w != prev]
        if not nxt:
            break
        if len(nxt) > 1:
            nxt.sort(key=lambda w: np.hypot(*(V[w] - V[cur])))
        cur, prev = nxt[0], cur
        if cur == start:
            break
        order.append(cur)
    P = V[np.array(order)]

    clearA, _ = cKDTree(A).query(P)
    clearB, _ = cKDTree(B).query(P)
    return {
        "P": P, "A": A, "B": B, "h": h,
        "n_sites": len(pts), "n_ridges_kept": int(len(rv)),
        "n_graph": len(adj), "n_cycle": len(order), "n_branch": len(branch),
        "clear_A": clearA, "clear_B": clearB,
    }
