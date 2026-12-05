(function (root) {
    'use strict';

    const MIN_GAP_EM = 0.5;
    const MIN_PAIR_EM = 1;
    const DEFAULT_EM_PX = 12;
    const EPS = 1e-9;

    function toPx(pct, view) {
        return view.leftMargin + ((pct - view.xMin) / (view.xMax - view.xMin)) * view.plotW;
    }

    function cornerLabelItems(corners, view) {
        if (!corners || !corners.length || !view || !(view.plotW > 0) || !(view.xMax > view.xMin)) return [];
        const items = [];
        for (const c of corners) {
            const pct = Number(c.pct);
            if (c.pct == null || !isFinite(pct) || pct < view.xMin || pct > view.xMax) continue;
            if (c.number == null || c.number === '') continue;
            items.push({ text: String(c.number), px: toPx(pct, view) });
        }
        return items.sort((a, b) => a.px - b.px);
    }

    function layoutCornerLabels(items, opts) {
        const list = items || [];
        const o = opts || {};
        const em = o.emPx > 0 && isFinite(o.emPx) ? o.emPx : DEFAULT_EM_PX;
        const minLeft = o.minLeft == null ? -Infinity : o.minLeft;
        const maxRight = o.maxRight == null ? Infinity : o.maxRight;
        const gap = MIN_GAP_EM * em;
        const pair = MIN_PAIR_EM * em;

        const order = list.map((_, i) => i).sort((a, b) => list[a].px - list[b].px || a - b);
        const out = list.map(() => ({ visible: false, shift: 0 }));
        const placed = [];
        const fits = (left, right) => left >= minLeft - EPS && right <= maxRight + EPS;

        for (let k = 0; k < order.length; k++) {
            const it = list[order[k]];
            const left = it.px - it.width / 2;
            const right = it.px + it.width / 2;
            const prevRight = placed.length ? placed[placed.length - 1].right : null;

            if (k === order.length - 1) {
                if (!fits(left, right)) continue;
                while (placed.length && left - placed[placed.length - 1].right < gap - EPS) {
                    out[placed.pop().index] = { visible: false, shift: 0 };
                }
                out[order[k]] = { visible: true, shift: 0 };
                continue;
            }

            const next = list[order[k + 1]];
            const leftGap = prevRight === null ? Infinity : left - prevRight;
            const rightGap = next.px - next.width / 2 - right;

            let shift;
            if (leftGap >= gap - EPS) shift = 0;
            else if (leftGap + rightGap >= pair - EPS) shift = gap - leftGap;
            else continue;

            if (!fits(left + shift, right + shift)) continue;
            out[order[k]] = { visible: true, shift };
            placed.push({ index: order[k], right: right + shift });
        }
        return out;
    }

    const api = { layoutCornerLabels, cornerLabelItems, MIN_GAP_EM, MIN_PAIR_EM, DEFAULT_EM_PX };
    if (typeof module !== 'undefined' && module.exports) {
        module.exports = api;
    }
    if (root) root.CornerLabelLayout = api;
})(typeof window !== 'undefined' ? window : this);
