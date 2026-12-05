(function (root) {
    'use strict';

    const MOVE_MS = 500;
    const GLOW_MS = 1500;

    function computeMoves(prevEntries, newEntries) {
        const prevByKey = new Map();
        for (const e of prevEntries || []) prevByKey.set(e.key, e);
        const moves = [];
        for (const e of newEntries || []) {
            const prev = prevByKey.get(e.key);
            if (!prev) continue;
            if (prev.index === e.index) continue;
            moves.push({
                key: e.key,
                dx: prev.left - e.left,
                dy: prev.top - e.top,
                direction: e.index < prev.index ? 'gain' : 'lose',
            });
        }
        return moves;
    }

    function captureRects(container, itemSelector, keyAttr) {
        if (!container) return [];
        const items = container.querySelectorAll(itemSelector);
        const out = [];
        items.forEach((el, index) => {
            const key = el.getAttribute(keyAttr);
            if (key == null) return;
            const rect = el.getBoundingClientRect();
            out.push({ key, index, top: rect.top, left: rect.left });
        });
        return out;
    }

    function reducedMotion() {
        return typeof window !== 'undefined' && window.matchMedia
            && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    }

    function play(container, itemSelector, keyAttr, prevEntries, opts) {
        if (!container || !prevEntries || !prevEntries.length) return [];
        if (reducedMotion()) return [];
        const newEntries = captureRects(container, itemSelector, keyAttr);
        const moves = computeMoves(prevEntries, newEntries);
        if (!moves.length) return moves;
        const axis = (opts && opts.axis) || 'y';
        const moveMs = (opts && opts.moveMs) || MOVE_MS;
        const glowMs = (opts && opts.glowMs) || Math.round(GLOW_MS * (moveMs / MOVE_MS));
        const byKey = new Map();
        container.querySelectorAll(itemSelector).forEach((el) => {
            const key = el.getAttribute(keyAttr);
            if (key != null) byKey.set(key, el);
        });
        for (const move of moves) {
            const el = byKey.get(move.key);
            if (!el) continue;
            const delta = axis === 'x' ? move.dx : move.dy;
            const transformProp = axis === 'x'
                ? `translateX(${delta}px)` : `translateY(${delta}px)`;
            const glowClass = move.direction === 'gain' ? 'ps-glow-gain' : 'ps-glow-lose';
            el.style.transition = 'none';
            el.style.transform = transformProp;
            el.style.animationDuration = `${glowMs}ms`;
            el.classList.add(glowClass);

            el.offsetHeight;
            requestAnimationFrame(() => {
                el.style.transition = `transform ${moveMs}ms ease`;
                el.style.transform = '';
            });
            setTimeout(() => {
                el.classList.remove(glowClass);
                el.style.transition = '';
                el.style.transform = '';
                el.style.animationDuration = '';
            }, glowMs);
        }
        return moves;
    }

    function swapUntil(moves, moveMs, now) {
        return (moves && moves.length) ? now + moveMs : 0;
    }

    const api = { computeMoves, captureRects, play, swapUntil, MOVE_MS, GLOW_MS };
    if (typeof module !== 'undefined' && module.exports) {
        module.exports = api;
    }
    if (root) root.PositionSwap = api;
})(typeof window !== 'undefined' ? window : this);
