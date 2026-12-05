(function (root) {
    'use strict';

    const CORNERS = ['anchor-top-left', 'anchor-top-right', 'anchor-bottom-left', 'anchor-bottom-right'];
    const EDGES = ['anchor-top-mid', 'anchor-left-mid', 'anchor-right-mid', 'anchor-bottom-mid'];
    const ANCHORS = CORNERS.concat(EDGES);
    const DEFAULT_MIN_CLEARANCE = 10;
    const DEFAULT_PAD = 8;
    const TIE_PX = 4;
    const GAP_BETWEEN_OVERLAYS = 4;

    function anchorRect(anchor, container, size, pad) {
        const w = size.width, h = size.height;
        const cw = container.width, ch = container.height;
        let left, top;
        switch (anchor) {
            case 'anchor-top-left':     left = pad;               top = pad;               break;
            case 'anchor-top-right':    left = cw - w - pad;      top = pad;               break;
            case 'anchor-bottom-left':  left = pad;               top = ch - h - pad;      break;
            case 'anchor-bottom-right': left = cw - w - pad;      top = ch - h - pad;      break;
            case 'anchor-top-mid':      left = (cw - w) / 2;      top = pad;               break;
            case 'anchor-bottom-mid':   left = (cw - w) / 2;      top = ch - h - pad;      break;
            case 'anchor-left-mid':     left = pad;               top = (ch - h) / 2;      break;
            case 'anchor-right-mid':    left = cw - w - pad;      top = (ch - h) / 2;      break;
            default: return null;
        }
        return { left, top, right: left + w, bottom: top + h };
    }

    function adjacentRects(placedItem, size, container, gap) {
        const r = placedItem.rect;
        const a = placedItem.anchor || '';
        const w = size.width, h = size.height;
        const vAlign = a.indexOf('bottom-') >= 0 ? r.bottom - h
            : a.indexOf('top-') >= 0 ? r.top
            : (r.top + r.bottom) / 2 - h / 2;
        const hAlign = a.indexOf('-left') >= 0 ? r.left
            : a.indexOf('-right') >= 0 ? r.right - w
            : (r.left + r.right) / 2 - w / 2;
        const mk = (left, top) => ({ left, top, right: left + w, bottom: top + h });
        return [
            ['left', mk(r.left - gap - w, vAlign)],
            ['right', mk(r.right + gap, vAlign)],
            ['above', mk(hAlign, r.top - gap - h)],
            ['below', mk(hAlign, r.bottom + gap)],
        ];
    }

    function pointRectDist(px, py, r) {
        const dx = Math.max(r.left - px, 0, px - r.right);
        const dy = Math.max(r.top - py, 0, py - r.bottom);
        return Math.hypot(dx, dy);
    }

    function pointSegDist(px, py, ax, ay, bx, by) {
        const vx = bx - ax, vy = by - ay;
        const len2 = vx * vx + vy * vy;
        let t = len2 > 0 ? ((px - ax) * vx + (py - ay) * vy) / len2 : 0;
        t = Math.max(0, Math.min(1, t));
        return Math.hypot(px - (ax + t * vx), py - (ay + t * vy));
    }

    function segIntersectsRect(ax, ay, bx, by, r) {
        let t0 = 0, t1 = 1;
        const dx = bx - ax, dy = by - ay;
        const p = [-dx, dx, -dy, dy];
        const q = [ax - r.left, r.right - ax, ay - r.top, r.bottom - ay];
        for (let i = 0; i < 4; i++) {
            if (p[i] === 0) {
                if (q[i] < 0) return false;
            } else {
                const t = q[i] / p[i];
                if (p[i] < 0) { if (t > t1) return false; if (t > t0) t0 = t; }
                else { if (t < t0) return false; if (t < t1) t1 = t; }
            }
        }
        return true;
    }

    function clearanceToPolyline(rect, polyline) {
        const n = polyline.length;
        if (!n) return Infinity;
        const corners = [[rect.left, rect.top], [rect.right, rect.top],
                         [rect.left, rect.bottom], [rect.right, rect.bottom]];
        let best = Infinity;
        for (let i = 0; i < n; i++) {
            const a = polyline[i], b = polyline[(i + 1) % n];
            if (segIntersectsRect(a[0], a[1], b[0], b[1], rect)) return 0;
            let d = Math.min(pointRectDist(a[0], a[1], rect), pointRectDist(b[0], b[1], rect));
            for (let k = 0; k < 4; k++) {
                const dc = pointSegDist(corners[k][0], corners[k][1], a[0], a[1], b[0], b[1]);
                if (dc < d) d = dc;
            }
            if (d < best) best = d;
        }
        return best;
    }

    function rectsOverlap(a, b, gap) {
        return a.left < b.right + gap && b.left < a.right + gap
            && a.top < b.bottom + gap && b.top < a.bottom + gap;
    }

    function inside(rect, container) {
        return rect.left >= 0 && rect.top >= 0 && rect.right <= container.width && rect.bottom <= container.height;
    }

    function pickBest(cands, previous) {
        let top = -Infinity;
        for (const c of cands) if (c.clearance > top) top = c.clearance;
        const tied = cands.filter((c) => c.clearance >= top - TIE_PX);
        const corner = tied.filter((c) => CORNERS.indexOf(c.anchor) >= 0);
        const pool = corner.length ? corner : tied;
        const prev = pool.find((c) => (c.key || c.anchor) === previous);
        if (prev) return prev;
        return pool.reduce((m, c) => (c.clearance > m.clearance ? c : m));
    }

    function placeOverlays(opts) {
        const polyline = opts.polyline || [];
        const container = opts.container;
        const previous = opts.previous || {};
        const placements = {};
        const placed = [];
        const placedItems = [];
        const half = (opts.trackWidth || 0) / 2;
        const clear = (rect) => Math.max(0, clearanceToPolyline(rect, polyline) - half);

        for (const ov of opts.overlays || []) {
            const pad = ov.pad == null ? DEFAULT_PAD : ov.pad;
            const minClear = ov.minClearance == null ? DEFAULT_MIN_CLEARANCE : ov.minClearance;
            const size = { width: ov.width, height: ov.height };
            const cands = ANCHORS.map((anchor) => {
                const rect = anchorRect(anchor, container, size, pad);
                return {
                    anchor,
                    rect,
                    clearance: clear(rect),
                    overlaps: placed.some((p) => rectsOverlap(rect, p, GAP_BETWEEN_OVERLAYS)),
                    fits: inside(rect, container),
                };
            });
            const free = cands.filter((c) => !c.overlaps && c.fits);
            const usable = free.filter((c) => c.clearance >= minClear);

            let chosen = null;
            let fallback = false;
            if (usable.length) {
                if (ov.cornersFirst) {
                    const cs = usable.filter((c) => CORNERS.indexOf(c.anchor) >= 0);
                    chosen = pickBest(cs.length ? cs : usable, previous[ov.id]);
                } else {
                    chosen = pickBest(usable, previous[ov.id]);
                }
            } else {
                const adj = [];
                for (const item of placedItems) {
                    for (const [dir, rect] of adjacentRects(item, size, container, GAP_BETWEEN_OVERLAYS + 0.01)) {
                        adj.push({
                            anchor: null,
                            base: item.anchor,
                            key: 'adj:' + item.id + ':' + dir,
                            rect,
                            clearance: clear(rect),
                            overlaps: placed.some((p) => rectsOverlap(rect, p, GAP_BETWEEN_OVERLAYS)),
                            fits: inside(rect, container),
                        });
                    }
                }
                const adjUsable = adj.filter((c) => !c.overlaps && c.fits && c.clearance >= minClear);
                if (adjUsable.length) chosen = pickBest(adjUsable, previous[ov.id]);
            }
            if (!chosen) {
                fallback = true;
                const pool = free.length ? free : cands;
                chosen = pickBest(pool, previous[ov.id]);
            }
            placements[ov.id] = {
                anchor: chosen.anchor,
                key: chosen.key || chosen.anchor,
                adjacent: !!chosen.key,
                clearance: chosen.clearance,
                rect: chosen.rect,
                fallback,
                overlapsOther: chosen.overlaps,
            };
            placed.push(chosen.rect);
            placedItems.push({ id: ov.id, anchor: chosen.anchor || chosen.base, rect: chosen.rect });
        }
        return placements;
    }

    const api = { placeOverlays, clearanceToPolyline, anchorRect, ANCHORS, CORNERS, EDGES };
    if (typeof module !== 'undefined' && module.exports) {
        module.exports = api;
    }
    if (root) root.OverlayPlacement = api;
})(typeof window !== 'undefined' ? window : this);
