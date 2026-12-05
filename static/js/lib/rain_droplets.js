(function (root) {
    'use strict';

    const LEVEL_ROWS = [
        [-10, 240, 3000, 0.5, 10], [-5, 230, 2800, 0.5, 10], [0, 220, 2600, 0.5, 12],
        [5, 210, 2400, 0.5, 12], [10, 200, 2200, 0.5, 12], [14, 190, 2000, 0.5, 12],
        [15, 180, 1800, 0.6, 12], [20, 170, 1600, 0.6, 12], [25, 160, 1400, 0.6, 12],
        [30, 140, 1300, 0.6, 14], [34, 120, 1200, 0.6, 14], [35, 100, 1100, 0.8, 14],
        [40, 90, 1000, 0.8, 14], [45, 80, 950, 0.8, 14], [50, 70, 900, 0.8, 14],
        [54, 60, 850, 0.8, 14], [55, 55, 800, 0.8, 14], [60, 50, 750, 0.8, 14],
        [64, 45, 700, 0.8, 14], [65, 40, 650, 1.0, 14], [70, 35, 600, 1.0, 14],
        [74, 30, 550, 1.0, 14], [75, 25, 500, 1.0, 14], [80, 20, 450, 1.0, 14],
        [85, 15, 400, 1.0, 14], [90, 10, 350, 1.0, 14], [95, 5, 300, 1.0, 14],
    ];

    const CONFIG = {
        levels: LEVEL_ROWS.map(([dbz, tile, fall, w, h]) => ({ dbz, tile, drops: 24, fall, w, h })),
        scale: 1,
        speed: 1,
        opacity: 1,
        minSpacing: 0.4,
        shades: ['#c7d0d7', '#a7b6c2', '#6d767e'],
        seed: Math.floor(Math.random() * 2147483647),
        referenceUnits: 600,
        dropSizeFactor: 1.5,
        candidates: 40,
        valueStepPx: 4,
        minWeight: 0.02,
        minCellPx: 3,
        minFallMs: 50,
        cullMarginPx: 20,
        maxDpr: 2,
    };

    function weightFor(v, i, levels) {
        if (!(v === v)) return 0;
        const d0 = levels[i].dbz;
        const d1 = i < levels.length - 1 ? levels[i + 1].dbz : Infinity;
        if (v >= d0 && v < d1) return d1 === Infinity ? 1 : 1 - (v - d0) / (d1 - d0);
        if (i > 0) {
            const dp = levels[i - 1].dbz;
            if (v >= dp && v < d0) return (v - dp) / (d0 - dp);
        }
        return 0;
    }

    function levelWeights(v, levels) {
        const L = levels || CONFIG.levels;
        const out = [];
        for (let i = 0; i < L.length; i++) {
            const weight = weightFor(v, i, L);
            if (weight > 0) out.push({ index: i, weight });
        }
        return out;
    }

    function sampleGrid(g, n, fx, fy) {
        if (!(fx >= 0 && fy >= 0 && fx < n - 1 && fy < n - 1)) return NaN;
        const x0 = Math.floor(fx), y0 = Math.floor(fy);
        const ax = fx - x0, ay = fy - y0;
        const a = g[y0 * n + x0], b = g[y0 * n + x0 + 1];
        const c = g[(y0 + 1) * n + x0], d = g[(y0 + 1) * n + x0 + 1];
        return a * (1 - ax) * (1 - ay) + b * ax * (1 - ay) + c * (1 - ax) * ay + d * ax * ay;
    }

    function sampleField(field, fx, fy) {
        const cov = sampleGrid(field.msk, field.n, fx, fy);
        if (!(cov > 0)) return { value: NaN, coverage: 0 };
        const num = sampleGrid(field.val, field.n, fx, fy);
        return { value: num / cov, coverage: cov };
    }

    function rawToGrid(tr, x, y) {
        const h = (tr.north_heading_deg * Math.PI) / 180;
        const cos = Math.cos(h), sin = Math.sin(h);
        const u = tr.raw_units_per_meter;
        const dx = (x - tr.center_raw[0]) / u;
        const dy = (y - tr.center_raw[1]) / u;
        const east = dx * cos - dy * sin;
        const north = dx * sin + dy * cos;
        const mid = (tr.n - 1) / 2;
        return [east / tr.m_per_px + mid, -north / tr.m_per_px + mid];
    }

    function prepareGrid(tr) {
        if (!tr || typeof tr !== 'object') return null;
        const n = tr.n;
        if (!Number.isInteger(n) || n < 2 || !Array.isArray(tr.grid) || tr.grid.length !== n) return null;
        if (!(tr.m_per_px > 0) || !(tr.raw_units_per_meter > 0)) return null;
        if (!Array.isArray(tr.center_raw) || !Number.isFinite(tr.north_heading_deg)) return null;
        const val = new Float64Array(n * n), msk = new Float64Array(n * n);
        let any = false;
        for (let y = 0; y < n; y++) {
            const row = tr.grid[y];
            if (!Array.isArray(row) || row.length !== n) return null;
            for (let x = 0; x < n; x++) {
                const v = row[x];
                if (v === null || v === undefined || typeof v !== 'number' || !(v === v)) continue;
                val[y * n + x] = v;
                msk[y * n + x] = 1;
                any = true;
            }
        }
        if (!any) return null;
        return { n, val, msk };
    }

    function rngMk(seed) {
        let s = seed >>> 0;
        return () => { s = (Math.imul(s, 1664525) + 1013904223) >>> 0; return s / 4294967296; };
    }

    function dropPositions(dbz, count, seed, minSpacing) {
        const rng = rngMk((dbz * 7919 + seed * 104729) >>> 0);
        const min2 = minSpacing * minSpacing;
        const out = [];
        for (let i = 0; i < count; i++) {
            let best = [0, 0], bs = -1;
            for (let a = 0; a < CONFIG.candidates; a++) {
                const x = rng(), y = rng();
                if (!out.length) { best = [x, y]; break; }
                let md = 1e9;
                for (const o of out) {
                    const dx = Math.min(Math.abs(x - o[0]), 1 - Math.abs(x - o[0]));
                    const dy = Math.min(Math.abs(y - o[1]), 1 - Math.abs(y - o[1]));
                    md = Math.min(md, dx * dx + dy * dy);
                }
                if (md >= min2) { best = [x, y]; break; }
                if (md > bs) { bs = md; best = [x, y]; }
            }
            out.push([best[0], best[1], 0.72 + rng() * 0.56, Math.floor(rng() * 3)]);
        }
        return out;
    }

    function unitPx(displaySidePx) {
        return displaySidePx / CONFIG.referenceUnits;
    }

    function dropSize(level, unit, scale) {
        const ref = unit * (scale === undefined ? CONFIG.scale : scale);
        return {
            cell: level.tile * ref,
            w: level.w * ref * CONFIG.dropSizeFactor,
            h: level.h * ref * CONFIG.dropSizeFactor,
        };
    }

    function invertMatrix(m) {
        if (!m) return { a: 1, b: 0, c: 0, d: 1, e: 0, f: 0, det: 1 };
        const det = m.a * m.d - m.b * m.c;
        if (!(Math.abs(det) > 1e-12)) return null;
        return {
            a: m.d / det, b: -m.b / det, c: -m.c / det, d: m.a / det,
            e: (m.c * m.f - m.d * m.e) / det, f: (m.b * m.e - m.a * m.f) / det, det,
        };
    }

    function emptyMap(step) {
        return { vm: null, cm: null, w: 0, h: 0, step, hasDrops: false, max: NaN, pxPerRaw: 0 };
    }

    function buildValueMap(tr, view, step) {
        const st = step || CONFIG.valueStepPx;
        const field = prepareGrid(tr);
        if (!field || !view || !(view.width > 0) || !(view.height > 0)) return emptyMap(st);
        const vb = view.viewBox;
        if (!Array.isArray(vb) || !(vb[2] > 0) || !(vb[3] > 0)) return emptyMap(st);
        const inv = invertMatrix(view.matrix);
        if (!inv) return emptyMap(st);
        const w = Math.ceil(view.width / st), h = Math.ceil(view.height / st);
        const vm = new Float32Array(w * h);
        const cm = new Float32Array(w * h);
        const sx = vb[2] / view.width, sy = vb[3] / view.height;
        let max = -Infinity;
        for (let j = 0; j < h; j++) {
            const vy = vb[1] + (j + 0.5) * st * sy;
            for (let i = 0; i < w; i++) {
                const vx = vb[0] + (i + 0.5) * st * sx;
                const rx = inv.a * vx + inv.c * vy + inv.e;
                const ry = inv.b * vx + inv.d * vy + inv.f;
                const g = rawToGrid(tr, rx, ry);
                const s = sampleField(field, g[0], g[1]);
                const covered = s.coverage > CONFIG.minWeight;
                const v = covered ? Math.round(s.value * 1000) / 1000 : NaN;
                vm[j * w + i] = v;
                cm[j * w + i] = covered ? s.coverage : 0;
                if (v > max) max = v;
            }
        }
        const det = view.matrix ? Math.abs(view.matrix.a * view.matrix.d - view.matrix.b * view.matrix.c) : 1;
        const pxPerRaw = (view.width / vb[2]) * Math.sqrt(det);
        return { vm, cm, w, h, step: st, hasDrops: max >= CONFIG.levels[0].dbz, max, pxPerRaw };
    }

    function dropPath(c, w, h) {
        c.beginPath();
        c.moveTo(0, 0);
        c.bezierCurveTo(-0.75 * w, 0.35 * h, -0.75 * w, 0.825 * h, 0, h);
        c.bezierCurveTo(0.75 * w, 0.825 * h, 0.75 * w, 0.35 * h, 0, 0);
        c.closePath();
    }

    function createRenderer(opts) {
        const canvas = opts.canvas;
        const raf = opts.raf, caf = opts.caf;
        const isVisible = opts.isVisible || (() => true);
        const cfg = opts.config || CONFIG;
        const levels = cfg.levels;
        const seed = opts.seed === undefined ? cfg.seed : opts.seed;
        const dpr = Math.min(opts.dpr || 1, cfg.maxDpr);
        const ctx = canvas && canvas.getContext ? canvas.getContext('2d') : null;
        let rain = null, view = null, map = emptyMap(cfg.valueStepPx), active = [];
        let handle = null, destroyed = false, sized = '';
        const positions = [];

        function posFor(i) {
            if (!positions[i]) positions[i] = dropPositions(levels[i].dbz, levels[i].drops, seed, cfg.minSpacing);
            return positions[i];
        }

        function clear() {
            if (!ctx || !view) return;
            ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
            ctx.clearRect(0, 0, view.width, view.height);
        }

        function rebuild() {
            map = buildValueMap(rain, view, cfg.valueStepPx);
            active = levels.map(() => false);
            if (map.hasDrops) {
                for (let k = 0; k < map.vm.length; k++) {
                    const v = map.vm[k];
                    if (!(v === v) || v < levels[0].dbz) continue;
                    const cov = map.cm[k];
                    for (let i = 0; i < levels.length; i++) {
                        if (!active[i] && weightFor(v, i, levels) * cov > cfg.minWeight) active[i] = true;
                    }
                }
            }
        }

        function canWork() {
            return !destroyed && !!ctx && !!view && view.width > 0 && view.height > 0
                && map.hasDrops && isVisible();
        }

        function stop() {
            if (handle !== null) caf(handle);
            handle = null;
        }

        function refresh() {
            if (canWork()) {
                if (handle === null) handle = raf(frame);
            } else {
                stop();
                clear();
            }
        }

        function frame(ts) {
            handle = null;
            if (!canWork()) { clear(); return; }
            draw(ts);
            handle = raf(frame);
        }

        function draw(ts) {
            const W = view.width, H = view.height;
            ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
            ctx.clearRect(0, 0, W, H);
            const unit = unitPx(map.pxPerRaw * rain.display_side);
            const cx = W / 2, cy = H / 2, st = map.step, vm = map.vm, cm = map.cm, mw = map.w, mh = map.h;
            const margin = cfg.cullMarginPx;
            for (let li = 0; li < levels.length; li++) {
                if (!active[li]) continue;
                const level = levels[li];
                const size = dropSize(level, unit, cfg.scale);
                if (!(size.cell > cfg.minCellPx)) continue;
                const fall = Math.max(cfg.minFallMs, level.fall / cfg.speed);
                const phase = (ts % fall) / fall;
                const nx = Math.ceil(W / 2 / size.cell) + 1, ny = Math.ceil(H / 2 / size.cell) + 1;
                const pos = posFor(li);
                for (let gy = -ny; gy <= ny; gy++) {
                    for (let gx = -nx; gx <= nx; gx++) {
                        for (let k = 0; k < pos.length; k++) {
                            const o = pos[k];
                            const x = cx + (gx + o[0]) * size.cell;
                            const y = cy + (gy + o[1] + phase) * size.cell;
                            if (x < -margin || y < -margin || x > W + margin || y > H + margin) continue;
                            const i = Math.floor(x / st), j = Math.floor(y / st);
                            if (i < 0 || j < 0 || i >= mw || j >= mh) continue;
                            const weight = weightFor(vm[j * mw + i], li, levels) * cm[j * mw + i];
                            if (!(weight > cfg.minWeight)) continue;
                            ctx.save();
                            ctx.translate(x, y);
                            ctx.scale(o[2], o[2]);
                            ctx.globalAlpha = cfg.opacity * weight;
                            ctx.fillStyle = cfg.shades[o[3]];
                            dropPath(ctx, size.w, size.h);
                            ctx.fill();
                            ctx.restore();
                        }
                    }
                }
            }
        }

        return {
            setRain(tr) {
                rain = tr || null;
                rebuild();
                refresh();
            },
            setView(v) {
                view = v || null;
                if (canvas && view) {
                    const key = `${view.width}x${view.height}`;
                    if (key !== sized) {
                        sized = key;
                        canvas.width = Math.max(0, Math.round(view.width * dpr));
                        canvas.height = Math.max(0, Math.round(view.height * dpr));
                    }
                }
                rebuild();
                refresh();
            },
            refresh,
            running: () => handle !== null,
            destroy() {
                stop();
                clear();
                destroyed = true;
                rain = null;
            },
        };
    }

    const api = {
        CONFIG, levelWeights, sampleGrid, sampleField, rawToGrid, prepareGrid, dropPositions,
        unitPx, dropSize, buildValueMap, createRenderer,
    };
    if (typeof module !== 'undefined' && module.exports) {
        module.exports = api;
    }
    if (root) root.RainDroplets = api;
})(typeof window !== 'undefined' ? window : this);
