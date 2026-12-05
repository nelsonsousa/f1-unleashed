"""Ribbon contours."""
from __future__ import annotations
import math
from collections import Counter, defaultdict
from dataclasses import dataclass, field

Point = tuple[float, float]
Tri = tuple[Point, Point, Point]

def dist(p, q): return math.hypot(p[0] - q[0], p[1] - q[1])
def cross2(o, a, b): return (a[0]-o[0])*(b[1]-o[1]) - (a[1]-o[1])*(b[0]-o[0])
def area2(t): return abs(cross2(t[0], t[1], t[2]))

def altitudes(t):
    out = []
    a2 = area2(t)
    for i in range(3):
        j, k = [x for x in range(3) if x != i]
        bx, by = t[k][0]-t[j][0], t[k][1]-t[j][1]
        bl2 = bx*bx + by*by
        if bl2 <= 0:
            out.append((0.0, t[j], 0.0)); continue
        par = ((t[i][0]-t[j][0])*bx + (t[i][1]-t[j][1])*by) / bl2
        foot = (t[j][0]+par*bx, t[j][1]+par*by)
        out.append((a2/math.sqrt(bl2), foot, par))
    return out

class Sites:
    def __init__(self, tol):
        self.tol = tol; self.buckets = defaultdict(list); self.reps = []; self.members = []
    def get(self, p):
        cx, cy = int(math.floor(p[0]/self.tol)), int(math.floor(p[1]/self.tol))
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for idx in self.buckets.get((cx+dx, cy+dy), ()):
                    r = self.reps[idx]
                    if (p[0]-r[0])**2 + (p[1]-r[1])**2 <= self.tol*self.tol:
                        self.members[idx].append(p); return idx
        idx = len(self.reps); self.reps.append(p); self.members.append([p])
        self.buckets[(cx, cy)].append(idx); return idx
    def centroid(self, i):
        m = self.members[i]
        return (sum(p[0] for p in m)/len(m), sum(p[1] for p in m)/len(m))

class ParityDSU:
    def __init__(self): self.p = {}; self.r = {}
    def find(self, x):
        if x not in self.p: self.p[x] = x; self.r[x] = 0; return x, 0
        root, par = x, 0
        while self.p[root] != root: par ^= self.r[root]; root = self.p[root]
        cur, cp = x, par
        while self.p[cur] != cur:
            nxt, nr = self.p[cur], self.r[cur]
            self.p[cur] = root; self.r[cur] = cp; cp ^= nr; cur = nxt
        return root, par
    def union(self, a, b, rel):
        ra, pa = self.find(a); rb, pb = self.find(b)
        if ra == rb: return (pa ^ pb) == rel
        self.p[ra] = rb; self.r[ra] = pa ^ pb ^ rel; return True
    def rel(self, a, b):
        ra, pa = self.find(a); rb, pb = self.find(b)
        return (pa ^ pb) if ra == rb else None

CLEAN = "clean"
SPLIT_PAIR = "split-pair"
ALONG = "along-sliver"
DEGENERATE = "degenerate"
SIDE_INFERRED = "side-inferred"
UNRESOLVED = "unresolved"

@dataclass
class TriInfo:
    idx: int
    tri: Tri
    sites: tuple
    kind: str = UNRESOLVED
    apex: int | None = None
    apex_side: int | None = None
    width: float | None = None
    point: Point | None = None
    partner: int | None = None
    note: str = ""

@dataclass
class RibbonResult:
    slug: str
    W: float
    infos: list
    dsu: object
    sites: object
    site_side: dict
    steiner: set
    stats: Counter = field(default_factory=Counter)

def _make_not_interior(S, infos, W):
    def not_interior(e, tri_of_edge):
        a, b = e
        pa, pb = S.centroid(a), S.centroid(b)
        signs = set()
        for t in tri_of_edge[e]:
            inf = infos[t]
            s = inf.sites
            th = [v for v in s if v != a and v != b]
            if not th:
                dup = [x for x in set(s) if s.count(x) == 2]
                if not dup:
                    return False
                k = [i for i in range(3) if s[i] != dup[0]][0]
                if altitudes(inf.tri)[k][0] >= 0.5 * W:
                    return False
                continue
            c = cross2(pa, pb, S.centroid(th[0]))
            signs.add((c > 0) - (c < 0))
        return len(signs) == 1 and 0 not in signs

    return not_interior


def decompose(tris, W, slug="", width_tol=0.25, site_tol=0.15, tjunction_eps=0.08,
              geometric_tjunction=False):
    S = Sites(site_tol)
    infos = [TriInfo(i, t, tuple(S.get(v) for v in t)) for i, t in enumerate(tris)]
    alts = [altitudes(t) for t in tris]
    cands = [[k for k in range(3) if abs(alts[i][k][0] - W) <= width_tol]
             for i in range(len(tris))]

    ec = Counter()
    tri_of_edge = defaultdict(list)
    for inf in infos:
        s = inf.sites
        for e in {tuple(sorted((s[k], s[(k+1) % 3]))) for k in range(3) if s[k] != s[(k+1) % 3]}:
            ec[e] += 1
            tri_of_edge[e].append(inf.idx)

    dsu = ParityDSU()
    conflicts = Counter()

    not_interior = _make_not_interior(S, infos, W)
    for (a, b), m in sorted(ec.items()):
        if m >= 2 and not_interior((a, b), tri_of_edge):
            continue
        if m >= 2 and not dsu.union(a, b, 1):
            conflicts["t1-interior-edge"] += 1

    def commit(inf, apex):
        s = inf.sites
        b = [k for k in range(3) if k != apex]
        ok = dsu.union(s[b[0]], s[b[1]], 0)
        ok &= dsu.union(s[apex], s[b[0]], 1)
        inf.apex = apex
        return ok

    for inf in infos:
        if len(cands[inf.idx]) == 1 and len(set(inf.sites)) == 3:
            if not commit(inf, cands[inf.idx][0]):
                conflicts["t2-single-altitude"] += 1

    def candidate_ok(inf, apex):
        s = inf.sites
        b = [k for k in range(3) if k != apex]
        if dsu.rel(s[b[0]], s[b[1]]) == 1: return False
        if dsu.rel(s[apex], s[b[0]]) == 0: return False
        if dsu.rel(s[apex], s[b[1]]) == 0: return False
        return True

    def propagate():
        for _ in range(80):
            changed = 0
            for inf in infos:
                if inf.apex is not None or len(cands[inf.idx]) < 2: continue
                if len(set(inf.sites)) < 3: continue
                good = [a for a in cands[inf.idx] if candidate_ok(inf, a)]
                if len(good) == 1:
                    commit(inf, good[0]); changed += 1
            if not changed: return

    propagate()

    outline = [e for e, m in ec.items() if m == 1]
    outline_nbrs = defaultdict(set)
    for a, b in outline:
        outline_nbrs[a].add(b); outline_nbrs[b].add(a)

    steiner = set()
    cents = [S.centroid(i) for i in range(len(S.reps))]
    cell = max(W, 1.0)
    grid = defaultdict(list)
    for i, p in enumerate(cents):
        grid[(int(p[0]//cell), int(p[1]//cell))].append(i)
    for a, b in outline:
        pa, pb = cents[a], cents[b]
        L = dist(pa, pb)
        if not geometric_tjunction or L < W / 2: continue
        x0, x1 = min(pa[0], pb[0]), max(pa[0], pb[0])
        y0, y1 = min(pa[1], pb[1]), max(pa[1], pb[1])
        for gx in range(int(x0//cell), int(x1//cell)+1):
            for gy in range(int(y0//cell), int(y1//cell)+1):
                for v in grid.get((gx, gy), ()):
                    if v == a or v == b: continue
                    pv = cents[v]
                    par = ((pv[0]-pa[0])*(pb[0]-pa[0]) + (pv[1]-pa[1])*(pb[1]-pa[1])) / (L*L)
                    if not (0.02 < par < 0.98): continue
                    perp = abs((pb[0]-pa[0])*(pv[1]-pa[1]) - (pb[1]-pa[1])*(pv[0]-pa[0])) / L
                    if perp <= tjunction_eps:
                        steiner.add(v)
    conflicts["steiner-geometric"] = len(steiner)
    for v, nbrs in outline_nbrs.items():
        if v in steiner: continue
        ns = sorted(nbrs)
        if any(dsu.rel(ns[i], ns[j]) == 1
               for i in range(len(ns)) for j in range(i+1, len(ns))):
            steiner.add(v); conflicts["steiner-colour"] += 1

    for inf in infos:
        s = inf.sites
        es = [tuple(sorted((s[k], s[(k+1) % 3]))) for k in range(3)]
        if len(set(es)) < 3: continue
        interior = [e for e in es if ec[e] >= 2]
        if len(interior) != 2: continue
        a, b = [e for e in es if ec[e] == 1][0]
        if a in steiner or b in steiner: continue
        r = dsu.rel(a, b)
        if r is None: dsu.union(a, b, 0)
        elif r == 1: conflicts["t4-along-edge"] += 1

    propagate()

    for inf in infos:
        t = inf.tri
        s = inf.sites
        if area2(t) < 1e-6:
            inf.kind = DEGENERATE; inf.note = "zero area"; inf.apex = None; continue

        apex = inf.apex
        if apex is None and len(set(s)) == 2:
            dup = [x for x in set(s) if s.count(x) == 2][0]
            k = [i for i in range(3) if s[i] != dup][0]
            if dsu.rel(s[k], dup) == 1 and altitudes(t)[k][0] >= 0.5 * W:
                apex = k; inf.note = "base collapsed to one site"
        if apex is None and len(set(s)) == 3 and not any(x in steiner for x in s):
            cols = [0, dsu.rel(s[0], s[1]), dsu.rel(s[0], s[2])]
            if None not in cols:
                n1 = sum(cols)
                if n1 == 1: apex = cols.index(1)
                elif n1 == 2: apex = cols.index(0)
                if apex is not None:
                    inf.note = "apex from contour labels (altitude outside the width band)"

        if apex is not None:
            h, foot, par = altitudes(t)[apex]
            inf.apex = apex; inf.width = h; inf.kind = CLEAN
            inf.point = ((t[apex][0]+foot[0])/2, (t[apex][1]+foot[1])/2)
            if abs(h - W) > width_tol:
                inf.note = (inf.note + "; " if inf.note else "") + f"width {h:.3f} ({h-W:+.3f} vs mode)"
            continue

        if any(x in steiner for x in s):
            inf.kind = UNRESOLVED; inf.note = "touches a T-junction vertex"
        elif len(set(s)) == 3 and all(dsu.rel(s[i], s[j]) == 0
                                      for i, j in ((0, 1), (1, 2), (0, 2))):
            inf.kind = ALONG; inf.note = "all three vertices on one contour"
        else:
            inf.kind = UNRESOLVED; inf.note = "apex undetermined"

    def pair_parts():
        pending = [inf for inf in infos
                   if inf.point is None and inf.kind != DEGENERATE]
        by_site = defaultdict(list)
        for inf in pending:
            for x in set(inf.sites):
                by_site[x].append(inf)
        used = set()
        for x, group in sorted(by_site.items()):
            group = [g for g in group if g.idx not in used]
            if len(group) != 2: continue
            a, b = group

            def part(inf):
                ks = [i for i, y in enumerate(inf.sites) if y == x]
                if len(ks) != 1: return None
                k = ks[0]
                other = [inf.sites[i] for i in range(3) if i != k]
                if other[0] != other[1] and dsu.rel(other[0], other[1]) == 1: return None
                h, foot, par = altitudes(inf.tri)[k]
                if not (0.0 < h < W): return None
                return k, h, foot, other[0]

            pa, pb = part(a), part(b)
            if pa is None or pb is None: continue
            if dsu.rel(pa[3], pb[3]) == 0: continue
            if abs((pa[1] + pb[1]) - W) > width_tol: continue
            mid = ((pa[2][0]+pb[2][0])/2, (pa[2][1]+pb[2][1])/2)
            for inf, other, me in ((a, b, pa), (b, a, pb)):
                inf.kind = SPLIT_PAIR; inf.partner = other.idx; inf.apex = me[0]
                inf.width = pa[1] + pb[1]; inf.point = mid
                inf.note = (f"T-junction shared with raw {other.idx}: "
                            f"{pa[1]:.3f} + {pb[1]:.3f} = {pa[1]+pb[1]:.3f}")
                used.add(inf.idx)

    pair_parts()

    done = [inf for inf in infos if inf.point is not None]
    if done:
        pts = [inf.point for inf in done]
        cell = max(W, 1.0)
        cg = defaultdict(list)
        for n, p in enumerate(pts): cg[(int(p[0]//cell), int(p[1]//cell))].append(n)

        def cl_side(p):
            cx, cy = int(p[0]//cell), int(p[1]//cell)
            best, bd = None, float("inf")
            for dx in range(-2, 3):
                for dy in range(-2, 3):
                    for n in cg.get((cx+dx, cy+dy), ()):
                        dd = (p[0]-pts[n][0])**2 + (p[1]-pts[n][1])**2
                        if dd < bd: bd, best = dd, n
            if best is None: return None
            a = pts[max(0, best-2)]; b = pts[min(len(pts)-1, best+2)]
            tx, ty = b[0]-a[0], b[1]-a[1]
            L = math.hypot(tx, ty)
            if L <= 1e-9: return None
            c = tx*(p[1]-pts[best][1]) - ty*(p[0]-pts[best][0])
            if abs(c)/L < 0.15: return None
            return 0 if c >= 0 else 1

        for inf in infos:
            if inf.point is not None or inf.kind == DEGENERATE: continue
            sd = [cl_side(v) for v in inf.tri]
            if any(x is None for x in sd): continue
            n1 = sum(sd)
            if n1 in (0, 3):
                inf.kind = ALONG; inf.note = "all three vertices on one side of the centreline"
                continue
            apex = sd.index(1) if n1 == 1 else sd.index(0)
            h, foot, par = altitudes(inf.tri)[apex]
            if h < 0.5 * W:
                inf.note = f"part-section, altitude {h:.3f} < W/2"
                continue
            inf.apex = apex; inf.width = h; inf.kind = SIDE_INFERRED
            inf.point = ((inf.tri[apex][0]+foot[0])/2, (inf.tri[apex][1]+foot[1])/2)
            inf.note = f"apex from centreline side; width {h:.3f} ({h-W:+.3f} vs mode)"

    pair_parts()

    seq = [inf for inf in infos if inf.point is not None]
    raw_side = {}
    for n, inf in enumerate(seq):
        p0 = seq[max(0, n-2)].point; p1 = seq[min(len(seq)-1, n+2)].point
        tx, ty = p1[0]-p0[0], p1[1]-p0[1]
        ax = inf.tri[inf.apex][0]-inf.point[0]; ay = inf.tri[inf.apex][1]-inf.point[1]
        raw_side[inf.idx] = 0 if (tx*ay - ty*ax) >= 0 else 1

    votes = defaultdict(Counter)
    for inf in seq:
        if inf.kind != CLEAN: continue
        root, par = dsu.find(inf.sites[inf.apex])
        votes[root][par ^ raw_side[inf.idx]] += 1
    orient = {root: c.most_common(1)[0][0] for root, c in votes.items()}

    for inf in seq:
        root, par = dsu.find(inf.sites[inf.apex]) if inf.apex is not None else (None, 0)
        if root in orient:
            inf.apex_side = par ^ orient[root]
        else:
            inf.apex_side = raw_side[inf.idx]

    site_side = {}
    for inf in seq:
        if inf.kind != CLEAN: continue
        site_side[inf.sites[inf.apex]] = inf.apex_side
        for k in range(3):
            if k != inf.apex: site_side[inf.sites[k]] = 1 - inf.apex_side

    stats = Counter(inf.kind for inf in infos)
    stats.update({f"conflict:{k}": v for k, v in conflicts.items() if v})
    return RibbonResult(slug, W, infos, dsu, S, site_side, steiner, stats)


def contour_dict(tris, W, slug=""):
    r = decompose(tris, W, slug)
    ec = Counter()
    for inf in r.infos:
        s = inf.sites
        for e in {tuple(sorted((s[k], s[(k + 1) % 3]))) for k in range(3)
                  if s[k] != s[(k + 1) % 3]}:
            ec[e] += 1
    cents = [r.sites.centroid(i) for i in range(len(r.sites.reps))]
    return {
        "site_centroids": [list(p) for p in cents],
        "site_side": {int(k): v for k, v in r.site_side.items()},
        "edges": [[a, b, m] for (a, b), m in sorted(ec.items())],
        "stats": dict(r.stats),
    }
