import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const here = dirname(fileURLToPath(import.meta.url));
const require = createRequire(import.meta.url);
const RD = require(join(here, '..', 'static', 'js', 'lib', 'rain_droplets.js'));
const { CONFIG } = RD;

const near = (a, b, eps = 1e-9) => assert.ok(Math.abs(a - b) <= eps, `${a} vs ${b}`);

test('CONFIG holds the 27 levels of the spec table and the global settings', () => {
    assert.equal(CONFIG.levels.length, 27);
    assert.deepEqual(CONFIG.levels.map((l) => l.dbz).slice(0, 8), [-10, -5, 0, 5, 10, 14, 15, 20]);
    assert.deepEqual(CONFIG.levels[0], { dbz: -10, tile: 240, drops: 24, fall: 3000, w: 0.5, h: 10 });
    assert.deepEqual(CONFIG.levels[9], { dbz: 30, tile: 140, drops: 24, fall: 1300, w: 0.6, h: 14 });
    assert.deepEqual(CONFIG.levels[26], { dbz: 95, tile: 5, drops: 24, fall: 300, w: 1.0, h: 14 });
    for (let i = 1; i < CONFIG.levels.length; i++) assert.ok(CONFIG.levels[i].dbz > CONFIG.levels[i - 1].dbz);
    assert.equal(CONFIG.scale, 1);
    assert.equal(CONFIG.speed, 1);
    assert.equal(CONFIG.opacity, 1);
    assert.equal(CONFIG.minSpacing, 0.4);
    assert.equal(CONFIG.dropSizeFactor, 1.5);
    assert.equal(CONFIG.referenceUnits, 600);
    assert.deepEqual(CONFIG.shades, ['#c7d0d7', '#a7b6c2', '#6d767e']);
    assert.ok(Number.isInteger(CONFIG.seed));
});

test('levelWeights: nothing below the first level, NaN draws nothing', () => {
    assert.deepEqual(RD.levelWeights(-10.001), []);
    assert.deepEqual(RD.levelWeights(-40), []);
    assert.deepEqual(RD.levelWeights(NaN), []);
});

test('levelWeights: exactly at a level start only that level, weight 1', () => {
    assert.deepEqual(RD.levelWeights(-10), [{ index: 0, weight: 1 }]);
    assert.deepEqual(RD.levelWeights(14), [{ index: 5, weight: 1 }]);
    assert.deepEqual(RD.levelWeights(15), [{ index: 6, weight: 1 }]);
    assert.deepEqual(RD.levelWeights(65), [{ index: 19, weight: 1 }]);
});

test('levelWeights: inside an interval level i has 1 - t and level i+1 has t', () => {
    const w = RD.levelWeights(-7.5);
    assert.equal(w.length, 2);
    assert.equal(w[0].index, 0); near(w[0].weight, 0.5);
    assert.equal(w[1].index, 1); near(w[1].weight, 0.5);
    const u = RD.levelWeights(16);
    assert.equal(u[0].index, 6); near(u[0].weight, 1 - 1 / 5);
    assert.equal(u[1].index, 7); near(u[1].weight, 1 / 5);
    const narrow = RD.levelWeights(14.25);
    assert.equal(narrow[0].index, 5); near(narrow[0].weight, 0.75);
    assert.equal(narrow[1].index, 6); near(narrow[1].weight, 0.25);
});

test('levelWeights: the top level has weight 1 from its start upward', () => {
    assert.deepEqual(RD.levelWeights(95), [{ index: 26, weight: 1 }]);
    assert.deepEqual(RD.levelWeights(130), [{ index: 26, weight: 1 }]);
    const w = RD.levelWeights(92.5);
    assert.equal(w[0].index, 25); near(w[0].weight, 0.5);
    assert.equal(w[1].index, 26); near(w[1].weight, 0.5);
});

test('levelWeights: weights of an interval always add to 1', () => {
    for (let v = -10; v < 95; v += 0.37) {
        const sum = RD.levelWeights(v).reduce((s, x) => s + x.weight, 0);
        near(sum, 1, 1e-9);
    }
});

test('prepareGrid: null cells carry no rain, they are a zero mask and not a 0 dBZ value', () => {
    const g = Array.from({ length: 5 }, () => Array(5).fill(null));
    g[2][2] = 9;
    g[0][0] = -10;
    const f = RD.prepareGrid({ grid: g, n: 5, m_per_px: 1, raw_units_per_meter: 1, center_raw: [0, 0], north_heading_deg: 0 });
    assert.equal(f.msk[2 * 5 + 2], 1);
    assert.equal(f.val[2 * 5 + 2], 9);
    assert.equal(f.msk[0], 1);
    assert.equal(f.val[0], -10);
    assert.equal(f.msk[1], 0);
    assert.equal(f.msk.reduce((a, b) => a + b, 0), 2);
});

test('sampleField: value is the average of the non-null neighbours, coverage the share of non-null weight', () => {
    const g = [[null, null, null], [null, 40, null], [null, null, null]];
    const f = RD.prepareGrid({ grid: g, n: 3, m_per_px: 1, raw_units_per_meter: 1, center_raw: [0, 0], north_heading_deg: 0 });
    let s = RD.sampleField(f, 1, 1);
    near(s.value, 40); near(s.coverage, 1);
    s = RD.sampleField(f, 1.25, 1);
    near(s.value, 40); near(s.coverage, 0.75);
    s = RD.sampleField(f, 1.5, 1.5);
    near(s.value, 40); near(s.coverage, 0.25);
    s = RD.sampleField(f, 0.25, 0.25);
    near(s.value, 40); near(s.coverage, 0.0625);
    s = RD.sampleField(f, 0, 0);
    assert.ok(Number.isNaN(s.value)); near(s.coverage, 0);
    s = RD.sampleField(f, 1.9, 1);
    near(s.coverage, 0.1);
});

test('sampleField: two rain cells blend by distance, a null neighbour never pulls the value toward 0', () => {
    const g = [[10, null], [null, 50]];
    const f = RD.prepareGrid({ grid: g, n: 2, m_per_px: 1, raw_units_per_meter: 1, center_raw: [0, 0], north_heading_deg: 0 });
    const s = RD.sampleField(f, 0.5, 0.5);
    near(s.value, 30); near(s.coverage, 0.5);
    const t = RD.sampleField(f, 0.1, 0.1);
    near(t.value, (10 * 0.81 + 50 * 0.01) / 0.82); near(t.coverage, 0.82);
    for (const [x, y] of [[0.2, 0.7], [0.9, 0.3], [0.5, 0.5]]) {
        const u = RD.sampleField(f, x, y);
        assert.ok(u.value >= 10 && u.value <= 50, `${u.value}`);
    }
});

test('sampleGrid: bilinear between cells, exact on cells, NaN outside', () => {
    const flat = [0, 10, 20, 30];
    near(RD.sampleGrid(flat, 2, 0, 0), 0);
    near(RD.sampleGrid(flat, 2, 0.5, 0), 5);
    near(RD.sampleGrid(flat, 2, 0, 0.5), 10);
    near(RD.sampleGrid(flat, 2, 0.5, 0.5), 15);
    near(RD.sampleGrid(flat, 2, 0.25, 0.75), 0 * 0.75 * 0.25 + 10 * 0.25 * 0.25 + 20 * 0.75 * 0.75 + 30 * 0.25 * 0.75);
    assert.ok(Number.isNaN(RD.sampleGrid(flat, 2, -0.1, 0)));
    assert.ok(Number.isNaN(RD.sampleGrid(flat, 2, 0, 1)));
    assert.ok(Number.isNaN(RD.sampleGrid(flat, 2, 1, 0.5)));
});

function forward(tr, col, row) {
    const h = (tr.north_heading_deg * Math.PI) / 180;
    const east = (col - (tr.n - 1) / 2) * tr.m_per_px;
    const north = -(row - (tr.n - 1) / 2) * tr.m_per_px;
    return [
        tr.center_raw[0] + (east * Math.cos(h) + north * Math.sin(h)) * tr.raw_units_per_meter,
        tr.center_raw[1] + (-east * Math.sin(h) + north * Math.cos(h)) * tr.raw_units_per_meter,
    ];
}
const TR = (over = {}) => ({
    grid: Array.from({ length: 9 }, () => Array(9).fill(null)),
    n: 9, m_per_px: 500, center_raw: [1000, 2000], raw_units_per_meter: 0.1,
    north_heading_deg: 0, display_side: 400, clip: [0, 0, 1, 1], ...over,
});

test('rawToGrid inverts the contract mapping at heading 0 and 90', () => {
    const a = RD.rawToGrid(TR(), 1100, 2100);
    near(a[0], 6); near(a[1], 2);
    const b = RD.rawToGrid(TR({ north_heading_deg: 90 }), 1100, 1900);
    near(b[0], 6); near(b[1], 2);
    const c = RD.rawToGrid(TR(), 1000, 2000);
    near(c[0], 4); near(c[1], 4);
});

test('rawToGrid round-trips the forward mapping for many headings and pixels', () => {
    for (const h of [0, 17, 90, 133.5, 180, 270, 357]) {
        const tr = TR({ north_heading_deg: h, n: 11, m_per_px: 421.5, raw_units_per_meter: 0.37, center_raw: [-55, 812] });
        for (const [col, row] of [[0, 0], [10, 0], [3.5, 7.25], [5, 5], [10, 10]]) {
            const [x, y] = forward(tr, col, row);
            const g = RD.rawToGrid(tr, x, y);
            near(g[0], col, 1e-8); near(g[1], row, 1e-8);
        }
    }
});

test('prepareGrid: empty, all-null and malformed grids give no field', () => {
    assert.equal(RD.prepareGrid(null), null);
    assert.equal(RD.prepareGrid(undefined), null);
    assert.equal(RD.prepareGrid(TR()), null);
    assert.equal(RD.prepareGrid(TR({ grid: [] })), null);
    assert.equal(RD.prepareGrid(TR({ n: 0 })), null);
    assert.equal(RD.prepareGrid(TR({ grid: [[1, 2], [3]] })), null);
    assert.equal(RD.prepareGrid(TR({ m_per_px: 0 })), null);
});

test('prepareGrid: any non-null value (also negative) gives a field', () => {
    const grid = Array.from({ length: 9 }, () => Array(9).fill(null));
    grid[4][4] = -10;
    const p = RD.prepareGrid(TR({ grid }));
    assert.ok(p);
    assert.equal(p.n, 9);
    assert.equal(p.val.length, 81);
    assert.equal(p.msk.length, 81);
});

function refRng(seed) {
    let s = seed >>> 0;
    return () => { s = (Math.imul(s, 1664525) + 1013904223) >>> 0; return s / 4294967296; };
}
function refPositions(dbz, dens, seed, min) {
    const rng = refRng((dbz * 7919 + seed * 104729) >>> 0);
    const out = [];
    for (let i = 0; i < dens; i++) {
        let best = [0, 0], bs = -1;
        for (let a = 0; a < 40; a++) {
            const x = rng(), y = rng();
            if (!out.length) { best = [x, y]; break; }
            let md = 1e9;
            out.forEach((o) => {
                const dx = Math.min(Math.abs(x - o[0]), 1 - Math.abs(x - o[0]));
                const dy = Math.min(Math.abs(y - o[1]), 1 - Math.abs(y - o[1]));
                md = Math.min(md, dx * dx + dy * dy);
            });
            if (md >= min * min) { best = [x, y]; break; }
            if (md > bs) { bs = md; best = [x, y]; }
        }
        out.push([best[0], best[1], 0.72 + rng() * 0.56, Math.floor(rng() * 3)]);
    }
    return out;
}

test('dropPositions equals the playground algorithm (transcribed reference) for several levels and seeds', () => {
    for (const seed of [0, 1, 123456789, 2147483647]) {
        for (const dbz of [-10, 0, 35, 95]) {
            assert.deepEqual(RD.dropPositions(dbz, 24, seed, 0.4), refPositions(dbz, 24, seed, 0.4));
        }
    }
});

test('dropPositions: count, ranges, determinism, seed and level sensitivity', () => {
    const p = RD.dropPositions(20, 24, 99, 0.4);
    assert.equal(p.length, 24);
    for (const [x, y, s, shade] of p) {
        assert.ok(x >= 0 && x < 1 && y >= 0 && y < 1);
        assert.ok(s >= 0.72 && s < 1.28 + 1e-12);
        assert.ok([0, 1, 2].includes(shade));
    }
    assert.deepEqual(RD.dropPositions(20, 24, 99, 0.4), p);
    assert.notDeepEqual(RD.dropPositions(20, 24, 100, 0.4), p);
    assert.notDeepEqual(RD.dropPositions(25, 24, 99, 0.4), p);
    const shades = new Set(RD.dropPositions(20, 200, 5, 0.1).map((q) => q[3]));
    assert.equal(shades.size, 3);
});

test('dropPositions: best of 40 spreads drops further apart than the first random candidate', () => {
    const torus = (a, b) => {
        const dx = Math.min(Math.abs(a[0] - b[0]), 1 - Math.abs(a[0] - b[0]));
        const dy = Math.min(Math.abs(a[1] - b[1]), 1 - Math.abs(a[1] - b[1]));
        return Math.hypot(dx, dy);
    };
    const minDist = (pts) => {
        let m = Infinity;
        for (let i = 0; i < pts.length; i++) for (let j = i + 1; j < pts.length; j++) m = Math.min(m, torus(pts[i], pts[j]));
        return m;
    };
    const spread = RD.dropPositions(40, 24, 7, 0.4);
    const rng = refRng((40 * 7919 + 7 * 104729) >>> 0);
    const naive = Array.from({ length: 24 }, () => { const x = rng(), y = rng(); rng(); rng(); return [x, y]; });
    assert.ok(minDist(spread) > minDist(naive));
});

test('unitPx and dropSize: 600 units are display_side on screen, width and length times 1.5 times scale', () => {
    near(RD.unitPx(900), 1.5);
    near(RD.unitPx(600), 1);
    const sz = RD.dropSize({ dbz: 30, tile: 140, w: 0.6, h: 14 }, 1.5);
    near(sz.cell, 210);
    near(sz.w, 0.6 * 1.5 * 1.5);
    near(sz.h, 14 * 1.5 * 1.5);
    const big = RD.dropSize({ dbz: 30, tile: 140, w: 0.6, h: 14 }, 1.5, 2);
    near(big.cell, 420);
    near(big.w, 0.6 * 1.5 * 1.5 * 2);
    near(big.h, 14 * 1.5 * 1.5 * 2);
});

const VIEW = (over = {}) => ({ width: 400, height: 300, viewBox: [0, 0, 400, 300], matrix: null, ...over });
const FIELD_TR = (grid, over = {}) => ({
    grid, n: 16, m_per_px: 50, center_raw: [200, 150], raw_units_per_meter: 1,
    north_heading_deg: 0, display_side: 400, clip: [0, 0, 400, 300], ...over,
});
const uniform = (v, n = 16) => Array.from({ length: n }, () => Array(n).fill(v));

test('buildValueMap: a uniform grid gives that value over the canvas and flags drops', () => {
    const m = RD.buildValueMap(FIELD_TR(uniform(25)), VIEW(), 4);
    assert.equal(m.w, 100); assert.equal(m.h, 75);
    assert.equal(m.hasDrops, true);
    for (const v of m.vm) near(v, 25, 1e-4);
});

test('buildValueMap: no field, all-null grid, or rain under the first level gives no drops', () => {
    assert.equal(RD.buildValueMap(null, VIEW(), 4).hasDrops, false);
    assert.equal(RD.buildValueMap(FIELD_TR(uniform(null)), VIEW(), 4).hasDrops, false);
    assert.equal(RD.buildValueMap(FIELD_TR(uniform(-20)), VIEW(), 4).hasDrops, false);
    assert.equal(RD.buildValueMap(FIELD_TR(uniform(30)), VIEW({ width: 0 }), 4).hasDrops, false);
});

test('buildValueMap: orientation, rain in the north half is found at the raw points the contract maps it to', () => {
    for (const h of [0, 90, 180, 33]) {
        const grid = uniform(null);
        for (let r = 0; r < 8; r++) for (let c = 0; c < 16; c++) grid[r][c] = 40;
        const tr = FIELD_TR(grid, { north_heading_deg: h });
        const m = RD.buildValueMap(tr, VIEW(), 4);
        const north = forward(tr, 7.5, 6);
        const south = forward(tr, 7.5, 9);
        const at = (p) => m.vm[Math.floor(p[1] / m.step) * m.w + Math.floor(p[0] / m.step)];
        const cov = (p) => m.cm[Math.floor(p[1] / m.step) * m.w + Math.floor(p[0] / m.step)];
        assert.ok(at(north) > 35, `heading ${h} north ${at(north)}`);
        near(at(north), 40, 1e-3);
        assert.equal(cov(south), 0, `heading ${h} south coverage ${cov(south)}`);
        assert.ok(Number.isNaN(at(south)));
    }
});

test('buildValueMap: the track matrix is undone between the layer box and raw coordinates', () => {
    const grid = uniform(null);
    for (let r = 0; r < 16; r++) for (let c = 8; c < 16; c++) grid[r][c] = 40;
    const tr = FIELD_TR(grid, { center_raw: [0, 0], display_side: 400 });
    const matrix = { a: 0, b: 1, c: -1, d: 0, e: 0, f: 0 };
    const view = VIEW({ viewBox: [-200, -150, 400, 300], matrix });
    const m = RD.buildValueMap(tr, view, 4);
    const toVb = (x, y) => [matrix.a * x + matrix.c * y + matrix.e, matrix.b * x + matrix.d * y + matrix.f];
    const eastRaw = forward(tr, 9.5, 8);
    const westRaw = forward(tr, 5.5, 8);
    const px = (raw) => { const v = toVb(raw[0], raw[1]); return [v[0] + 200, v[1] + 150]; };
    const at = (p) => m.vm[Math.floor(p[1] / m.step) * m.w + Math.floor(p[0] / m.step)];
    const cov = (p) => m.cm[Math.floor(p[1] / m.step) * m.w + Math.floor(p[0] / m.step)];
    near(at(px(eastRaw)), 40, 1e-3);
    assert.equal(cov(px(westRaw)), 0);
});

test('buildValueMap: null cells are not a level, a lone rain cell keeps its own dBZ at its centre', () => {
    const grid = uniform(null);
    grid[8][8] = 60;
    const tr = FIELD_TR(grid);
    const m = RD.buildValueMap(tr, VIEW(), 4);
    const raw = forward(tr, 8, 8);
    const i = Math.floor(raw[1] / m.step) * m.w + Math.floor(raw[0] / m.step);
    near(m.vm[i], 60, 1e-3);
    assert.ok(m.cm[i] > 0.9);
    let rainy = 0;
    for (let k = 0; k < m.vm.length; k++) {
        if (m.cm[k] > 0) { rainy++; near(m.vm[k], 60, 1e-3); } else assert.ok(Number.isNaN(m.vm[k]));
    }
    assert.ok(rainy > 0 && rainy < m.vm.length / 10);
});

test('buildValueMap: coverage fades with the distance to the rain cell and is zero beyond one cell', () => {
    const grid = uniform(null);
    grid[8][8] = 45;
    const tr = FIELD_TR(grid);
    const m = RD.buildValueMap(tr, VIEW(), 2);
    const c = forward(tr, 8, 8);
    const covAt = (dx, dy) => m.cm[Math.floor((c[1] + dy) / m.step) * m.w + Math.floor((c[0] + dx) / m.step)];
    let prev = 2;
    for (const d of [0, 10, 20, 30, 40, 49]) {
        const v = covAt(d, 0);
        assert.ok(v < prev + 1e-12 && v >= 0, `${d}: ${v}`);
        prev = v;
    }
    assert.ok(covAt(0, 0) > 0.9);
    assert.ok(covAt(25, 0) > 0.3 && covAt(25, 0) < 0.7);
    assert.equal(covAt(55, 0), 0);
    assert.equal(covAt(0, -55), 0);
    assert.equal(covAt(60, 60), 0);
});

test('buildValueMap: rain only outside the view gives no drops even though the grid has rain', () => {
    const grid = uniform(null);
    grid[0][0] = 40;
    const tr = FIELD_TR(grid);
    const m = RD.buildValueMap(tr, VIEW(), 4);
    assert.equal(m.hasDrops, false);
});

const SPEC_TABLE = [
    [-10, 240, 3000, 0.5, 10], [-5, 230, 2800, 0.5, 10], [0, 220, 2600, 0.5, 12], [5, 210, 2400, 0.5, 12],
    [10, 200, 2200, 0.5, 12], [14, 190, 2000, 0.5, 12], [15, 180, 1800, 0.6, 12], [20, 170, 1600, 0.6, 12],
    [25, 160, 1400, 0.6, 12], [30, 140, 1300, 0.6, 14], [34, 120, 1200, 0.6, 14], [35, 100, 1100, 0.8, 14],
    [40, 90, 1000, 0.8, 14], [45, 80, 950, 0.8, 14], [50, 70, 900, 0.8, 14], [54, 60, 850, 0.8, 14],
    [55, 55, 800, 0.8, 14], [60, 50, 750, 0.8, 14], [64, 45, 700, 0.8, 14], [65, 40, 650, 1.0, 14],
    [70, 35, 600, 1.0, 14], [74, 30, 550, 1.0, 14], [75, 25, 500, 1.0, 14], [80, 20, 450, 1.0, 14],
    [85, 15, 400, 1.0, 14], [90, 10, 350, 1.0, 14], [95, 5, 300, 1.0, 14],
];

test('CONFIG.levels equals every row of the requirement-spec level table', () => {
    assert.equal(SPEC_TABLE.length, 27);
    assert.equal(CONFIG.levels.length, 27);
    SPEC_TABLE.forEach(([dbz, tile, fall, w, h], i) => {
        assert.deepEqual(CONFIG.levels[i], { dbz, tile, drops: 24, fall, w, h }, `row ${i} (${dbz} dBZ)`);
    });
});
