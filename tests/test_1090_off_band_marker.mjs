import { test } from 'node:test';
import assert from 'node:assert/strict';
import { loadComponent } from './helpers/f1_globals.mjs';

const flush = () => new Promise((r) => setTimeout(r, 10));

function fakeEl(tag = 'div') {
    const attrs = {};
    const children = [];
    const target = {
        tag, attrs, children,
        classList: { add() {}, remove() {}, toggle() {}, contains: () => false },
        style: { setProperty() {}, getPropertyValue: () => '' },
        dataset: {}, clientWidth: 200, clientHeight: 200,
        setAttribute: (k, v) => { attrs[k] = String(v); },
        getAttribute: (k) => (k in attrs ? attrs[k] : null),
        appendChild: (c) => {
            children.push(c);
            c.remove = () => { const i = children.indexOf(c); if (i >= 0) children.splice(i, 1); };
            return c;
        },
        querySelector: (sel) => children.find((c) => c.tag === sel) || null,
        querySelectorAll: () => [],
        addEventListener() {},
        closest: () => null,
        cloneNode: () => fakeEl(tag),
        getBoundingClientRect: () => ({ left: 0, top: 0, width: 200, height: 200 }),
    };
    return new Proxy(target, {
        get: (t, k) => (k in t ? Reflect.get(t, k) : () => null),
        set: (t, k, v) => { t[k] = v; return true; },
    });
}

const markerAt = (root) => {
    for (const c of root.children) {
        if (c.attrs.class === 'car-marker') return c.attrs.transform;
        const found = markerAt(c);
        if (found) return found;
    }
    return null;
};

const CALIBRATION = { rotation_deg: 90, scale: 2, tx: 5, ty: 7 };

async function makeMap(calibration = CALIBRATION, matrix = null) {
    const handlers = {};
    const prefixes = [];
    const messageBus = {
        startTime: new Date(0), clockTime: new Date(1500), isPlaying: false, speed: 1,
        on: (t, fn) => {
            if (t.endsWith(':')) prefixes.push({ prefix: t, fn });
            else (handlers[t] ||= []).push(fn);
        },
        emit: (t, data, offset) => {
            (handlers[t] || []).forEach((fn) => fn(data, offset));
            prefixes.forEach((p) => { if (t.startsWith(p.prefix)) p.fn(t, data, offset); });
        },
    };
    const trackMapEl = fakeEl();
    const miniEl = fakeEl();
    const svgEl = fakeEl('svg');
    svgEl.setAttribute('viewBox', '0 0 100 100');
    if (matrix) {
        const g = fakeEl('g.track');
        g.transform = { baseVal: { numberOfItems: 1, consolidate: () => ({ matrix }) } };
        svgEl.appendChild(g);
    }
    let frame = null;
    const win = {};
    loadComponent('static/js/components/tiles/track_map.js', {
        messageBus,
        window: win,
        document: {
            getElementById: (id) => (id === 'trackMap' ? trackMapEl : null),
            createElement: (tag) => fakeEl(tag),
            createElementNS: (ns, tag) => fakeEl(tag),
            addEventListener() {},
        },
        console: { warn() {}, log() {}, error() {} },
        fetch: async () => ({
            ok: true, status: 200,
            text: async () => '<svg/>',
            json: async () => ({ centreline_points_pdf: [[0, 0], [100, 0], [100, 100], [0, 100]], svg_to_meters: 0.5 }),
        }),
        DOMParser: class { parseFromString() { return { querySelector: () => svgEl }; } },
        ResizeObserver: class { observe() {} disconnect() {} },
        requestAnimationFrame: (fn) => { frame = fn; return 1; },
        getComputedStyle: () => ({ getPropertyValue: () => '' }),
    }, { expose: false });
    messageBus.emit('trackGeometry', { url: '/map' });
    messageBus.emit('trackMetadata', { url: '/metadata' });
    await flush();
    if (calibration) messageBus.emit('trackCalibration', calibration);
    win.F1Unleashed.tiles.trackMap.mountMini(miniEl);
    const row = (t, dp, mdp, x = 100, y = 200, far = undefined) =>
        messageBus.emit('livePosition:44', { valid: true, x, y, dp, mdp, far }, t);
    const at = (renderMs) => {
        messageBus.clockTime = new Date(renderMs + 500);
        frame();
        return { main: markerAt(trackMapEl), mini: markerAt(miniEl) };
    };
    return { row, at };
}

const OWN = 'translate(-70.0, 54.0)';

test('off the band both markers are drawn at the car X,Y through the calibration', async () => {
    const m = await makeMap();
    m.row(1000, null, 12.5);
    assert.deepEqual(m.at(1000), { main: OWN, mini: OWN });
});

test('in the band the markers are drawn at the centreline station', async () => {
    const m = await makeMap();
    m.row(1000, 12.5, 12.5);
    assert.deepEqual(m.at(1000), { main: 'translate(50.0, 0.0)', mini: 'translate(50.0, 0.0)' });
});

test('the marker is interpolated in a straight line on the way out and on the way back', async () => {
    const m = await makeMap();
    m.row(1000, 12.5, 12.5);
    m.row(2000, null, 12.5);
    m.row(3000, 37.5, 37.5);
    assert.equal(m.at(1500).main, 'translate(-10.0, 27.0)');
    assert.equal(m.at(2500).main, 'translate(15.0, 52.0)');
    assert.equal(m.at(3000).main, 'translate(100.0, 50.0)');
});

test('between two off-band rows the marker follows the X,Y', async () => {
    const m = await makeMap();
    m.row(1000, null, 12.5, 100, 200);
    m.row(2000, null, 80, 200, 200);
    assert.equal(m.at(1500).main, 'translate(-70.0, 74.0)');
});

test('without a calibration an off-band car stays on its station', async () => {
    const m = await makeMap(null);
    m.row(1000, null, 12.5);
    assert.equal(m.at(1000).main, 'translate(50.0, 0.0)');
});

test('the off-band position goes through the same g.track matrix as the centreline', async () => {
    const m = await makeMap(CALIBRATION, { a: 1, b: 0, c: 0, d: 1, e: 3, f: 4 });
    m.row(1000, null, 12.5);
    assert.equal(m.at(1000).main, 'translate(-67.0, 58.0)');
});

test('a car flagged far is drawn at its own X,Y on both maps', async () => {
    const m = await makeMap();
    m.row(1000, null, null, 100, 200, true);
    assert.deepEqual(m.at(1000), { main: OWN, mini: OWN });
});

test('the marker is interpolated into and out of a far row', async () => {
    const m = await makeMap();
    m.row(1000, 12.5, 12.5);
    m.row(2000, null, null, 100, 200, true);
    m.row(3000, 37.5, 37.5);
    assert.equal(m.at(1500).main, 'translate(-10.0, 27.0)');
    assert.equal(m.at(2500).main, 'translate(15.0, 52.0)');
});

test('a row with neither value and no far flag still removes the marker', async () => {
    const m = await makeMap();
    m.row(1000, 12.5, 12.5);
    m.at(1000);
    m.row(2000, null, null);
    assert.equal(m.at(2000).main, null);
});

test('a far car without a calibration is not drawn on the start line', async () => {
    const m = await makeMap(null);
    m.row(1000, null, null, 100, 200, true);
    assert.deepEqual(m.at(1000), { main: null, mini: null });
});
