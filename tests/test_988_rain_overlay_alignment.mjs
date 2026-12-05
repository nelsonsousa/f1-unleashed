import { test } from 'node:test';
import assert from 'node:assert/strict';
import { loadComponent } from './helpers/f1_globals.mjs';

const flush = () => new Promise((r) => setTimeout(r, 10));
const nums = (s) => s.trim().split(/\s+/).map(Number);

function mapping(box, viewBox, par) {
    const [vx, vy, vw, vh] = nums(viewBox);
    const spec = (par || 'xMidYMid meet').trim().split(/\s+/);
    if (spec[0] === 'none') {
        const sx = box.width / vw;
        const sy = box.height / vh;
        return { sx, sy, tx: box.left - vx * sx, ty: box.top - vy * sy };
    }
    const align = spec[0];
    const slice = spec[1] === 'slice';
    const fx = box.width / vw;
    const fy = box.height / vh;
    const s = slice ? Math.max(fx, fy) : Math.min(fx, fy);
    const frac = (a) => (a === 'Min' ? 0 : a === 'Max' ? 1 : 0.5);
    const ax = frac(align.slice(1, 4));
    const ay = frac(align.slice(5, 8));
    const offX = (box.width - vw * s) * ax;
    const offY = (box.height - vh * s) * ay;
    return { sx: s, sy: s, tx: box.left + offX - vx * s, ty: box.top + offY - vy * s };
}
const toScreen = (m, x, y) => ({ x: m.tx + m.sx * x, y: m.ty + m.sy * y });

function fakeEl(extra = {}) {
    const attrs = {};
    const props = {};
    const target = {
        classList: { add() {}, remove() {}, toggle() {}, contains: () => false },
        style: { setProperty: (k, v) => { props[k] = v; }, getPropertyValue: (k) => props[k] || '' },
        props,
        attrs,
        dataset: {},
        getAttribute: (k) => (k in attrs ? attrs[k] : null),
        setAttribute: (k, v) => { attrs[k] = String(v); },
        querySelector: () => null,
        querySelectorAll: () => [],
        appendChild() {},
        addEventListener() {},
        closest: () => null,
        innerHTML: '',
        ...extra,
    };
    return new Proxy(target, { get: (t, k) => (k in t ? t[k] : () => fakeEl()) });
}

const TILE_ORIGIN = { left: 37, top: 21 };
const PAD = 5;

async function build(viewBox, cw, ch) {
    const handlers = {};
    const messageBus = {
        on: (t, fn) => { (handlers[t] ||= []).push(fn); },
        emit: (t, ...a) => { (handlers[t] || []).forEach((fn) => fn(...a)); },
    };
    const tile = { left: TILE_ORIGIN.left, top: TILE_ORIGIN.top, width: cw, height: ch };
    const cont = { left: tile.left + PAD, top: tile.top + PAD, width: cw - 2 * PAD, height: ch - 2 * PAD };
    const tileEl = fakeEl({ getBoundingClientRect: () => tile });
    const trackMapEl = fakeEl({ getBoundingClientRect: () => cont, closest: () => tileEl });
    const [, , vw, vh] = nums(viewBox);
    const s = Math.min(cont.width / vw, cont.height / vh);
    const trackBox = {
        left: cont.left + (cont.width - vw * s) / 2,
        top: cont.top + (cont.height - vh * s) / 2,
        width: vw * s,
        height: vh * s,
    };
    const svgEl = fakeEl({
        getBoundingClientRect: () => trackBox,
        querySelectorAll: () => [],
    });
    svgEl.attrs.viewBox = viewBox;
    const overlays = [];
    const globals = {
        messageBus,
        window: { F1MapStatus: { report() {}, refresh() {} } },
        document: {
            getElementById: (id) => (id === 'trackMap' ? trackMapEl : null),
            createElement: () => fakeEl(),
            createElementNS: () => { const e = fakeEl(); overlays.push(e); return e; },
            addEventListener() {},
        },
        console: { warn() {}, log() {}, error() {} },
        fetch: async (url) => (url.endsWith('/map')
            ? { status: 200, ok: true, text: async () => '<svg/>' }
            : { status: 200, ok: true, json: async () => ({ centreline_points_pdf: [] }) }),
        DOMParser: class { parseFromString() { return { querySelector: () => svgEl }; } },
        ResizeObserver: class { observe() {} disconnect() {} },
        setTimeout: () => 0,
        clearTimeout() {},
        getComputedStyle: () => ({ getPropertyValue: () => '' }),
    };
    loadComponent('static/js/components/tiles/track_map.js', globals, { expose: false });
    messageBus.emit('session:loaded', { year: 2026, cacheKey: 'x' });
    messageBus.emit('trackCircuit', 'Somewhere');
    await flush();
    const rain = overlays.find((e) => e.attrs.class === 'track-rain-layer');
    assert.ok(rain, 'rain layer was not created');
    const px = (k) => parseFloat(rain.props[k]);
    const rainBox = {
        left: cont.left + px('--ov-left'),
        top: cont.top + px('--ov-top'),
        width: px('--ov-w'),
        height: px('--ov-h'),
    };
    for (const [k, v] of Object.entries(rainBox)) assert.ok(Number.isFinite(v), `rain box ${k} is not set: ${v}`);
    return { tile, trackBox, rainBox, rain, svgEl };
}

const centred = (w, h) => `${-w / 2} ${-h / 2} ${w} ${h}`;
const VIEWBOXES = [
    ['Miami turned (wide after turn)', centred(1646.8606, 721.7756)],
    ['Montreal landscape', centred(2157.7493, 692.8143)],
    ['Zandvoort near square', centred(920.8373, 939.4172)],
];
const TILES = [
    ['618x508', 618, 508],
    ['1280x720', 1280, 720],
    ['1:1', 600, 600],
    ['3:2', 900, 600],
];
const FRACTIONS = [[0.05, 0.1], [0.5, 0.5], [0.95, 0.9], [0.1, 0.9], [0.9, 0.1], [0.25, 0.75], [0.75, 0.25], [0.5, 0.05]];

test('helper: meet, slice and none follow the SVG mapping rules', () => {
    const box = { left: 10, top: 20, width: 200, height: 100 };
    const meet = mapping(box, '0 0 50 100', 'xMidYMid meet');
    assert.equal(meet.sx, 1);
    assert.deepEqual(toScreen(meet, 0, 0), { x: 10 + 75, y: 20 });
    const slice = mapping(box, '0 0 50 100', 'xMidYMid slice');
    assert.equal(slice.sx, 4);
    assert.deepEqual(toScreen(slice, 0, 0), { x: 10, y: 20 - 150 });
    const none = mapping(box, '5 5 100 100', 'none');
    assert.equal(none.sx, 2);
    assert.equal(none.sy, 1);
    assert.deepEqual(toScreen(none, 5, 5), { x: 10, y: 20 });
    assert.deepEqual(toScreen(mapping(box, '0 0 50 100', 'xMinYMax meet'), 0, 100), { x: 10, y: 120 });
});

for (const [vlabel, vb] of VIEWBOXES) {
    const [vx, vy, vw, vh] = nums(vb);
    for (const [tlabel, cw, ch] of TILES) {
        const name = `${vlabel} in a ${tlabel} tile`;

        test(`AC22 ${name}: 8 track-space points land within 0.5 px of the track svg`, async () => {
            const m = await build(vb, cw, ch);
            const trackM = mapping(m.trackBox, m.svgEl.attrs.viewBox, m.svgEl.attrs.preserveAspectRatio);
            const rainM = mapping(m.rainBox, m.rain.attrs.viewBox, m.rain.attrs.preserveAspectRatio);
            const bad = [];
            for (const [fx, fy] of FRACTIONS) {
                const x = vx + fx * vw;
                const y = vy + fy * vh;
                const a = toScreen(trackM, x, y);
                const b = toScreen(rainM, x, y);
                const d = Math.hypot(a.x - b.x, a.y - b.y);
                if (!(d <= 0.5)) bad.push(`(${x.toFixed(1)},${y.toFixed(1)}) off by ${d.toFixed(4)} px`);
            }
            assert.deepEqual(bad, [], `misaligned points: ${bad.join('; ')}`);
        });

        test(`AC22 ${name}: rain layer x and y scales are equal`, async () => {
            const m = await build(vb, cw, ch);
            const rainM = mapping(m.rainBox, m.rain.attrs.viewBox, m.rain.attrs.preserveAspectRatio);
            const ratio = rainM.sx / rainM.sy;
            assert.ok(Math.abs(ratio - 1) <= 0.001, `rain sx/sy = ${ratio.toFixed(4)}`);
        });

        test(`AC22 guard ${name}: rain layer box stays the whole tile`, async () => {
            const m = await build(vb, cw, ch);
            assert.ok(Math.abs(m.rainBox.left - m.tile.left) < 0.06, `left ${m.rainBox.left} vs ${m.tile.left}`);
            assert.ok(Math.abs(m.rainBox.top - m.tile.top) < 0.06, `top ${m.rainBox.top} vs ${m.tile.top}`);
            assert.ok(Math.abs(m.rainBox.width - m.tile.width) < 0.06, `width ${m.rainBox.width} vs ${m.tile.width}`);
            assert.ok(Math.abs(m.rainBox.height - m.tile.height) < 0.06, `height ${m.rainBox.height} vs ${m.tile.height}`);
        });
    }
}
