import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const here = dirname(fileURLToPath(import.meta.url));
const require = createRequire(import.meta.url);
const RD = require(join(here, '..', 'static', 'js', 'lib', 'rain_droplets.js'));

function fakeCtx() {
    const c = { fills: [], clears: 0, stack: 0, ops: [], tx: [0, 0], scaleBy: 1 };
    const saved = [];
    c.save = () => { saved.push([...c.tx]); };
    c.restore = () => { c.tx = saved.pop() || [0, 0]; };
    c.translate = (x, y) => { c.tx = [c.tx[0] + x, c.tx[1] + y]; };
    c.scale = () => {};
    c.setTransform = () => {};
    c.clearRect = () => { c.clears++; };
    c.beginPath = () => {}; c.moveTo = () => {}; c.bezierCurveTo = () => {}; c.closePath = () => {};
    c.fill = () => { c.fills.push({ x: c.tx[0], y: c.tx[1], style: c.fillStyle, alpha: c.globalAlpha }); };
    return c;
}
function fakeCanvas() {
    const ctx = fakeCtx();
    return { ctx, width: 0, height: 0, style: {}, getContext: () => ctx };
}
function fakeRaf() {
    const q = new Map();
    let id = 0;
    const api = {
        calls: 0, cancels: 0,
        raf: (fn) => { api.calls++; id++; q.set(id, fn); return id; },
        caf: (h) => { api.cancels++; q.delete(h); },
        pending: () => q.size,
        step(ts) { const e = [...q.entries()]; q.clear(); for (const [, fn] of e) fn(ts); },
    };
    return api;
}

const uniform = (v, n = 16) => Array.from({ length: n }, () => Array(n).fill(v));
const TR = (grid) => ({
    grid, n: 16, m_per_px: 50, center_raw: [200, 150], raw_units_per_meter: 1,
    north_heading_deg: 0, display_side: 400, clip: [0, 0, 400, 300],
});
const VIEW = { width: 400, height: 300, viewBox: [0, 0, 400, 300], matrix: null };

function make(over = {}) {
    const canvas = fakeCanvas();
    const f = fakeRaf();
    const state = { visible: true };
    const r = RD.createRenderer({ canvas, raf: f.raf, caf: f.caf, isVisible: () => state.visible, dpr: 1, ...over });
    return { r, canvas, f, state, ctx: canvas.ctx };
}

test('no rain: nothing is scheduled, whatever the order of view and rain', () => {
    const { r, f } = make();
    r.setView(VIEW);
    r.setRain(null);
    r.setRain(TR(uniform(null)));
    r.setRain(TR(uniform(-30)));
    assert.equal(f.calls, 0);
    assert.equal(f.pending(), 0);
    assert.equal(r.running(), false);
});

test('rain without a view does not start the loop, the view then starts it', () => {
    const { r, f } = make();
    r.setRain(TR(uniform(25)));
    assert.equal(f.calls, 0);
    r.setView(VIEW);
    assert.equal(f.pending(), 1);
    assert.equal(r.running(), true);
});

test('with rain the loop draws drops and keeps one frame pending', () => {
    const { r, f, ctx } = make();
    r.setView(VIEW);
    r.setRain(TR(uniform(25)));
    assert.equal(f.pending(), 1);
    f.step(1000);
    assert.ok(ctx.fills.length > 50, `${ctx.fills.length} drops`);
    assert.equal(f.pending(), 1);
    for (const d of ctx.fills) {
        assert.ok(RD.CONFIG.shades.includes(d.style));
        assert.equal(d.alpha, 1);
        assert.ok(d.x >= -20 && d.x <= 420 && d.y >= -20 && d.y <= 320);
    }
    f.step(1016);
    assert.equal(f.pending(), 1);
});

test('a second setRain with the loop already running does not stack frames', () => {
    const { r, f } = make();
    r.setView(VIEW);
    r.setRain(TR(uniform(25)));
    r.setRain(TR(uniform(30)));
    r.setView(VIEW);
    assert.equal(f.pending(), 1);
});

test('the loop wraps seamlessly: after one fall time the frame is the same', () => {
    const { r, f, ctx } = make();
    r.setView(VIEW);
    r.setRain(TR(uniform(25)));
    f.step(0);
    const a = ctx.fills.map((d) => [d.x.toFixed(6), d.y.toFixed(6), d.style]);
    ctx.fills.length = 0;
    f.step(1400);
    const b = ctx.fills.map((d) => [d.x.toFixed(6), d.y.toFixed(6), d.style]);
    assert.ok(a.length > 0);
    assert.deepEqual(b, a);
    ctx.fills.length = 0;
    f.step(700);
    const c = ctx.fills.map((d) => [d.x.toFixed(6), d.y.toFixed(6)]);
    assert.notDeepEqual(c, a.map((x) => [x[0], x[1]]));
});

test('drops fall straight down: the same x, y larger by the travelled part of a cell', () => {
    const { r, f, ctx } = make();
    r.setView(VIEW);
    r.setRain(TR(uniform(25)));
    f.step(0);
    const a = ctx.fills.map((d) => ({ x: d.x, y: d.y }));
    ctx.fills.length = 0;
    f.step(100);
    const dy = 160 * RD.unitPx(400) * (100 / 1400);
    let checked = 0;
    for (const d of ctx.fills) {
        if (d.y < 30 || d.y > 250) continue;
        checked++;
        assert.ok(a.some((o) => Math.abs(o.x - d.x) < 1e-6 && Math.abs(o.y - (d.y - dy)) < 1e-6), `drop ${d.x},${d.y}`);
    }
    assert.ok(checked > 20);
});

test('positions are stable for the whole session: a rebuilt rain field draws the same drops', () => {
    const { r, f, ctx } = make();
    r.setView(VIEW);
    r.setRain(TR(uniform(25)));
    f.step(500);
    const a = ctx.fills.map((d) => [d.x.toFixed(6), d.y.toFixed(6)]);
    ctx.fills.length = 0;
    r.setRain(TR(uniform(25)));
    f.step(500);
    assert.deepEqual(ctx.fills.map((d) => [d.x.toFixed(6), d.y.toFixed(6)]), a);
});

test('the seed option changes the positions', () => {
    const one = make({ seed: 1 });
    const two = make({ seed: 2 });
    for (const m of [one, two]) { m.r.setView(VIEW); m.r.setRain(TR(uniform(25))); m.f.step(0); }
    assert.notDeepEqual(one.ctx.fills.map((d) => d.x), two.ctx.fills.map((d) => d.x));
});

test('fade: a value between two levels draws drops of both with partial alpha', () => {
    const { r, f, ctx } = make();
    r.setView(VIEW);
    r.setRain(TR(uniform(27.5)));
    f.step(0);
    const alphas = new Set(ctx.fills.map((d) => d.alpha.toFixed(3)));
    assert.deepEqual([...alphas].sort(), ['0.500']);
    const exact = make();
    exact.r.setView(VIEW);
    exact.r.setRain(TR(uniform(30)));
    exact.f.step(0);
    assert.deepEqual([...new Set(exact.ctx.fills.map((d) => d.alpha))], [1]);
});

test('setRain(null) cancels the pending frame, clears the canvas and schedules nothing more', () => {
    const { r, f, ctx } = make();
    r.setView(VIEW);
    r.setRain(TR(uniform(25)));
    f.step(0);
    const clears = ctx.clears;
    r.setRain(null);
    assert.equal(f.pending(), 0);
    assert.ok(ctx.clears > clears);
    assert.equal(r.running(), false);
    const calls = f.calls;
    f.step(100);
    assert.equal(f.calls, calls);
});

test('a hidden tile stops the loop at the next frame and refresh restarts it', () => {
    const { r, f, state, ctx } = make();
    r.setView(VIEW);
    r.setRain(TR(uniform(25)));
    f.step(0);
    state.visible = false;
    ctx.fills.length = 0;
    f.step(16);
    assert.equal(f.pending(), 0);
    assert.equal(ctx.fills.length, 0);
    assert.equal(r.running(), false);
    r.refresh();
    assert.equal(f.pending(), 0);
    state.visible = true;
    r.refresh();
    assert.equal(f.pending(), 1);
    assert.equal(r.running(), true);
});

test('a zero sized view stops the loop, a real one restarts it', () => {
    const { r, f } = make();
    r.setView(VIEW);
    r.setRain(TR(uniform(25)));
    r.setView({ ...VIEW, width: 0, height: 0 });
    assert.equal(f.pending(), 0);
    r.setView(VIEW);
    assert.equal(f.pending(), 1);
});

test('destroy stops the loop and later calls do not restart it', () => {
    const { r, f } = make();
    r.setView(VIEW);
    r.setRain(TR(uniform(25)));
    r.destroy();
    assert.equal(f.pending(), 0);
    r.setRain(TR(uniform(25)));
    r.setView(VIEW);
    r.refresh();
    assert.equal(f.pending(), 0);
});

test('a map without a canvas context does not throw and schedules nothing', () => {
    const f = fakeRaf();
    const r = RD.createRenderer({ canvas: { getContext: () => null, style: {} }, raf: f.raf, caf: f.caf, isVisible: () => true, dpr: 1 });
    r.setView(VIEW);
    r.setRain(TR(uniform(25)));
    assert.equal(f.calls, 0);
});

test('the canvas is sized from the view times the device pixel ratio', () => {
    const { r, canvas } = make({ dpr: 2 });
    r.setView(VIEW);
    assert.equal(canvas.width, 800);
    assert.equal(canvas.height, 600);
});

const lone = (r, c, v, n = 16) => { const g = uniform(null, n); g[r][c] = v; return g; };

test('rain only in a grid corner far from the view creates no drops and no loop', () => {
    const { r, f, ctx } = make();
    r.setView(VIEW);
    r.setRain(TR(lone(0, 0, 40)));
    assert.equal(f.calls, 0);
    assert.equal(f.pending(), 0);
    assert.equal(r.running(), false);
    assert.equal(ctx.fills.length, 0);
});

test('a loop running on real rain stops when the next rain field has only null cells near the view', () => {
    const { r, f } = make();
    r.setView(VIEW);
    r.setRain(TR(uniform(25)));
    assert.equal(r.running(), true);
    r.setRain(TR(lone(15, 15, 40)));
    assert.equal(f.pending(), 0);
    assert.equal(r.running(), false);
});

test('a lone rain cell next to null cells: drops only within one cell of it, alpha fading with distance', () => {
    const { r, f, ctx } = make();
    r.setView(VIEW);
    r.setRain(TR(lone(8, 8, 40)));
    assert.equal(f.pending(), 1);
    const cx = 200 + (8 - 7.5) * 50, cy = 150 - (8 - 7.5) * 50;
    const pts = [];
    for (const t of [0, 250, 500, 750]) { ctx.fills.length = 0; f.step(t); pts.push(...ctx.fills); }
    assert.ok(pts.length > 20, `${pts.length}`);
    for (const d of pts) {
        const dist = Math.max(Math.abs(d.x - cx), Math.abs(d.y - cy));
        assert.ok(dist < 50 + 1e-6, `drop at distance ${dist}`);
        const expected = (1 - Math.abs(d.x - cx) / 50) * (1 - Math.abs(d.y - cy) / 50);
        assert.ok(Math.abs(d.alpha - expected) < 0.12, `alpha ${d.alpha} vs ${expected}`);
    }
    const sorted = [...pts].sort((a, b) => Math.hypot(a.x - cx, a.y - cy) - Math.hypot(b.x - cx, b.y - cy));
    assert.ok(sorted[0].alpha > sorted[sorted.length - 1].alpha);
});
