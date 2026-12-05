import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { loadComponent } from './helpers/f1_globals.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const SRC = readFileSync(join(here, '..', 'static', 'js', 'components', 'tiles', 'track_map.js'), 'utf8');

const flush = () => new Promise((r) => setTimeout(r, 10));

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

function loadMap({ viewBox, cw, ch }) {
    const handlers = {};
    const messageBus = {
        on: (t, fn) => { (handlers[t] ||= []).push(fn); },
        emit: (t, ...a) => { (handlers[t] || []).forEach((fn) => fn(...a)); },
    };
    const containerRect = () => ({ left: 0, top: 0, width: cw, height: ch });
    const trackMapEl = fakeEl({ getBoundingClientRect: containerRect });
    const strokes = [];
    const svgEl = fakeEl({
        style: { setProperty: (k, v) => { if (k === '--tm-track-w') strokes.push(Number(v)); }, getPropertyValue: () => '' },
        getBoundingClientRect() {
            const [, , vw, vh] = this.attrs.viewBox.split(/\s+/).map(Number);
            const s = Math.min(cw / vw, ch / vh);
            const width = vw * s;
            const height = vh * s;
            const left = (cw - width) / 2;
            const top = (ch - height) / 2;
            return { left, top, width, height };
        },
    });
    svgEl.attrs.viewBox = viewBox;
    const overlays = [];
    const globals = {
        messageBus,
        window: { F1MapStatus: { report() {}, refresh() {} } },
        getComputedStyle: () => ({ getPropertyValue: () => '' }),
        document: {
            documentElement: {},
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
    };
    loadComponent('static/js/components/tiles/track_map.js', globals, { expose: false });
    messageBus.emit('session:loaded', { year: 2026, cacheKey: 'x' });
    return { messageBus, svgEl, overlays, strokes };
}

async function apply(viewBox, cw, ch) {
    const h = loadMap({ viewBox, cw, ch });
    h.messageBus.emit('trackCircuit', 'Somewhere');
    await flush();
    return h;
}

const nums = (s) => s.split(/\s+/).map(Number);
const drawnPxPerUnit = (h, cw, ch) => {
    const [, , vw, vh] = nums(h.svgEl.attrs.viewBox);
    return Math.min(cw / vw, ch / vh);
};
const paddedPxPerUnit = (w, h, cw, ch) => Math.min(cw, ch) / Math.max(w, h);

const BOXES = [
    ['2:1 landscape', '0 0 2000 1000', 2000, 1000],
    ['1:2 portrait', '0 0 1000 2000', 1000, 2000],
    ['offset origin like a built map', '-770 -370 1540 740', 1540, 740],
];

for (const [label, vb, w, h] of BOXES) {
    test(`AC15 ${label}: applyTrackSvg leaves the viewBox at the map's own W:H, no square padding`, async () => {
        const m = await apply(vb, 618, 508);
        assert.deepEqual(nums(m.svgEl.attrs.viewBox), nums(vb));
    });

    test(`AC15 ${label}: width and height attributes keep the aspect of the map`, async () => {
        const m = await apply(vb, 618, 508);
        const aw = Number(m.svgEl.attrs.width);
        const ah = Number(m.svgEl.attrs.height);
        if (Number.isNaN(aw) && Number.isNaN(ah)) return;
        assert.ok(aw > 0 && ah > 0);
        assert.ok(Math.abs(aw / ah - w / h) < 1e-9, `width/height ${aw}/${ah} is not ${w}:${h}`);
    });

    test(`AC15 ${label}: stroke scale (f1PerPx) stays finite and positive`, async () => {
        const m = await apply(vb, 618, 508);
        assert.ok(m.strokes.length > 0, '--tm-track-w never set');
        for (const s of m.strokes) assert.ok(Number.isFinite(s) && s > 0, `stroke ${s}`);
    });
}

for (const [cname, cw, ch] of [['16:9', 1600, 900], ['9:16', 900, 1600], ['6:5', 618, 508]]) {
    for (const [label, vb, w, h] of BOXES.slice(0, 2)) {
        test(`AC19 ${label} in a ${cname} container: drawn px per unit is not below the padded value`, async () => {
            const m = await apply(vb, cw, ch);
            assert.ok(drawnPxPerUnit(m, cw, ch) >= paddedPxPerUnit(w, h, cw, ch) - 1e-12);
        });
    }
}

test('AC19 Miami turned box in the 618 x 508 tile draws at 0.375 px per unit, not the padded 0.30', async () => {
    const w = 1646.8606;
    const h = 721.7756;
    const m = await apply(`0 0 ${w} ${h}`, 618, 508);
    const got = drawnPxPerUnit(m, 618, 508);
    assert.ok(Math.abs(got - 0.375) < 0.001, `drawn ${got}`);
    assert.ok(got > paddedPxPerUnit(w, h, 618, 508) * 1.19);
});

test('AC19 a 2:1 map in the 6:5 tile gains 20 percent over the padded value', async () => {
    const m = await apply('0 0 2000 1000', 600, 500);
    const gain = drawnPxPerUnit(m, 600, 500) / paddedPxPerUnit(2000, 1000, 600, 500) - 1;
    assert.ok(Math.abs(gain - 0.2) < 1e-9, `gain ${gain}`);
});

test('AC14 overlay layers sit exactly on the svg box', async () => {
    const m = await apply('0 0 2000 1000', 618, 508);
    const marker = m.overlays.find((e) => e.attrs.class === 'track-marker-layer');
    assert.ok(marker, 'marker layer not created');
    const box = m.svgEl.getBoundingClientRect();
    assert.ok(Math.abs(parseFloat(marker.props['--ov-w']) - box.width) < 0.06);
    assert.ok(Math.abs(parseFloat(marker.props['--ov-h']) - box.height) < 0.06);
    assert.ok(Math.abs(parseFloat(marker.props['--ov-left']) - box.left) < 0.06);
    assert.ok(Math.abs(parseFloat(marker.props['--ov-top']) - box.top) < 0.06);
});

test('AC14 the overlay box of a 2:1 map is non-square, as wide as the unpadded map', async () => {
    const m = await apply('0 0 2000 1000', 618, 508);
    const marker = m.overlays.find((e) => e.attrs.class === 'track-marker-layer');
    assert.ok(marker, 'marker layer not created');
    const w = parseFloat(marker.props['--ov-w']);
    const h = parseFloat(marker.props['--ov-h']);
    assert.ok(w > h * 1.9, `overlay box ${w} x ${h} must keep the 2:1 aspect`);
});

test('AC14 the marker layer carries the viewBox of the map', async () => {
    const m = await apply('-770 -370 1540 740', 618, 508);
    const marker = m.overlays.find((e) => e.attrs.class === 'track-marker-layer');
    assert.ok(marker, 'marker layer not created');
    assert.deepEqual(nums(marker.attrs.viewBox), [-770, -370, 1540, 740]);
});

function sliceFn(name) {
    const start = SRC.indexOf(`function ${name}(`);
    assert.ok(start !== -1, `function ${name} not found in track_map.js`);
    let i = SRC.indexOf('{', start);
    let depth = 0;
    for (; i < SRC.length; i++) {
        if (SRC[i] === '{') depth++;
        else if (SRC[i] === '}') { depth--; if (depth === 0) break; }
    }
    return SRC.slice(start, i + 1);
}

function matrixFor(rotDeg, f) {
    const t = (rotDeg * Math.PI) / 180;
    return { a: Math.cos(t), b: Math.sin(t), c: -Math.sin(t), d: Math.cos(t), e: 0, f };
}

function harness(matrix, pts) {
    const state = {
        trackMetadata: { centreline_points_pdf: pts },
        centrelineSource: null, centrelineStations: null, centrelineMatrix: matrix,
    };
    const body = `${sliceFn('metadataCentreline')}\n${sliceFn('dpToXY')}\nreturn { dpToXY };`;
    return { state, ...new Function('state', body)(state) };
}

const LOOP = Array.from({ length: 200 }, (_, k) => {
    const t = (2 * Math.PI * k) / 200;
    return [300 * Math.cos(t), 700 * Math.sin(t)];
});

function walk(pts, dp) {
    const n = pts.length;
    const cum = [0];
    for (let i = 0; i < n; i++) {
        const a = pts[i];
        const b = pts[(i + 1) % n];
        cum.push(cum[i] + Math.hypot(b[0] - a[0], b[1] - a[1]));
    }
    const target = (dp / 100) * cum[n];
    let i = 0;
    while (i < n - 1 && cum[i + 1] <= target) i++;
    const a = pts[i];
    const b = pts[(i + 1) % n];
    const t = (target - cum[i]) / (cum[i + 1] - cum[i]);
    return [a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])];
}

for (const rot of [0, -90, 90, -30, 76.075]) {
    test(`AC10 dpToXY maps along the centreline through the g.track matrix for rotate(${rot})`, () => {
        const matrix = matrixFor(rot, 123.5);
        const h = harness(matrix, LOOP);
        for (const dp of [0, 25, 50, 99.9]) {
            const [x, y] = walk(LOOP, dp);
            const got = h.dpToXY(dp);
            assert.ok(Math.abs(got.x - (matrix.a * x + matrix.c * y + matrix.e)) < 1e-6);
            assert.ok(Math.abs(got.y - (matrix.b * x + matrix.d * y + matrix.f)) < 1e-6);
        }
    });
}

test('AC10 without a matrix dpToXY returns the raw centreline point', () => {
    const h = harness(null, LOOP);
    const [x, y] = walk(LOOP, 25);
    const got = h.dpToXY(25);
    assert.ok(Math.abs(got.x - x) < 1e-6 && Math.abs(got.y - y) < 1e-6);
});
