import { test } from 'node:test';
import assert from 'node:assert/strict';
import { loadComponent } from './helpers/f1_globals.mjs';

const flush = () => new Promise((r) => setTimeout(r, 10));

function fakeElement(extra = {}) {
    const attrs = { viewBox: '0 0 100 100' };
    const target = {
        classList: { add() {}, remove() {}, toggle() {}, contains: () => false },
        style: { setProperty() {} },
        dataset: {},
        getAttribute: (k) => (k in attrs ? attrs[k] : null),
        setAttribute: (k, v) => { attrs[k] = String(v); },
        querySelector: () => null,
        querySelectorAll: () => [],
        appendChild() {},
        addEventListener() {},
        closest: () => null,
        getBoundingClientRect: () => ({ left: 0, top: 0, width: 100, height: 100 }),
        innerHTML: '',
        ...extra,
    };
    return new Proxy(target, { get: (t, k) => (k in t ? t[k] : () => fakeElement()) });
}

function makeMap({ responses = [], throws = false } = {}) {
    const handlers = {};
    const reports = [];
    const refreshes = [];
    const fetched = [];
    const timers = [];
    const warnings = [];
    const queue = [...responses];
    const messageBus = {
        on: (t, fn) => { (handlers[t] ||= []).push(fn); },
        emit: (t, ...a) => { (handlers[t] || []).forEach((fn) => fn(...a)); },
    };
    const trackMapEl = fakeElement();
    const svgEl = fakeElement();
    const globals = {
        messageBus,
        window: { F1MapStatus: { report: (e) => reports.push(e), refresh: () => refreshes.push(1) } },
        document: {
            getElementById: (id) => (id === 'trackMap' ? trackMapEl : null),
            createElement: () => fakeElement(),
            createElementNS: () => fakeElement(),
            addEventListener() {},
        },
        console: { warn: (...a) => warnings.push(a.join(' ')), log() {}, error() {} },
        fetch: async (url) => {
            fetched.push(url);
            if (throws) throw new Error('network down');
            const r = queue.shift() || { status: 500, ok: false };
            return {
                status: r.status,
                ok: r.status >= 200 && r.status < 300,
                json: async () => { if (r.body === undefined) throw new Error('not json'); return r.body; },
                text: async () => r.text || '<svg/>',
            };
        },
        DOMParser: class { parseFromString() { return { querySelector: () => svgEl }; } },
        getComputedStyle: () => ({ getPropertyValue: () => '', width: '100px' }),
        ResizeObserver: class { observe() {} disconnect() {} },
        setTimeout: (fn, ms) => { timers.push({ fn, ms }); return timers.length; },
        clearTimeout() {},
    };
    loadComponent('static/js/components/tiles/track_map.js', globals, { expose: false });
    messageBus.emit('session:loaded', { year: 2026, cacheKey: 'monza' });
    return { messageBus, reports, refreshes, fetched, timers, warnings };
}

const BASE = '/api/v1/tracks/2026/monza';

test('a 404 that says buildable schedules a retry and reports nothing yet', async () => {
    const h = makeMap({ responses: [{ status: 404, body: { buildable: true } }] });
    h.messageBus.emit('trackCircuit', 'Monza');
    await flush();
    assert.deepEqual(h.fetched, [`${BASE}/map`]);
    assert.deepEqual(h.reports, []);
    assert.equal(h.timers.length, 1);
    assert.equal(h.timers[0].ms, 10000);
});

test('a buildable 404 is retried 12 times and then reports the map missing', async () => {
    const h = makeMap({ responses: Array.from({ length: 13 }, () => ({ status: 404, body: { buildable: true } })) });
    h.messageBus.emit('trackCircuit', 'Monza');
    await flush();
    for (let k = 0; k < 12; k++) {
        assert.deepEqual(h.reports, [], `reported too early at retry ${k}`);
        assert.equal(h.timers.length, 1);
        const t = h.timers.shift();
        t.fn();
        await flush();
    }
    assert.equal(h.fetched.length, 13);
    assert.deepEqual(h.reports, ['mapMissing']);
    assert.equal(h.timers.length, 0);
});

test('a 404 that is not buildable reports the map missing and does not retry', async () => {
    const h = makeMap({ responses: [{ status: 404, body: { buildable: false } }] });
    h.messageBus.emit('trackCircuit', 'Monza');
    await flush();
    assert.deepEqual(h.reports, ['mapMissing']);
    assert.equal(h.timers.length, 0);
});

test('a 404 whose body is not JSON counts as not buildable: map missing, no retry', async () => {
    const h = makeMap({ responses: [{ status: 404 }] });
    h.messageBus.emit('trackCircuit', 'Monza');
    await flush();
    assert.deepEqual(h.reports, ['mapMissing']);
    assert.equal(h.timers.length, 0);
});

test('a server error status reports the map missing', async () => {
    const h = makeMap({ responses: [{ status: 500 }] });
    h.messageBus.emit('trackCircuit', 'Monza');
    await flush();
    assert.deepEqual(h.reports, ['mapMissing']);
});

test('a network error reports the map missing and logs a warning', async () => {
    const h = makeMap({ throws: true });
    h.messageBus.emit('trackCircuit', 'Monza');
    await flush();
    assert.deepEqual(h.reports, ['mapMissing']);
    assert.equal(h.warnings.length, 1);
});

test('a loaded map reports mapLoaded, refreshes the status and fetches the metadata once', async () => {
    const h = makeMap({ responses: [{ status: 200, text: '<svg/>' }, { status: 200, body: { centreline_points_pdf: [] } }] });
    h.messageBus.emit('trackCircuit', 'Monza');
    await flush();
    assert.deepEqual(h.reports, ['mapLoaded', 'storedCalibration']);
    assert.equal(h.refreshes.length, 1);
    assert.deepEqual(h.fetched, [`${BASE}/map`, `${BASE}/metadata`]);
});

test('metadata already pushed by the server is not fetched again after the map loads', async () => {
    const h = makeMap({ responses: [{ status: 200, body: { centreline_points_pdf: [] } }, { status: 200, text: '<svg/>' }] });
    h.messageBus.emit('trackMetadata', { url: `${BASE}/metadata` });
    await flush();
    h.fetched.length = 0;
    h.messageBus.emit('trackCircuit', 'Monza');
    await flush();
    assert.deepEqual(h.fetched, [`${BASE}/map`]);
    assert.deepEqual(h.reports, ['storedCalibration', 'mapLoaded']);
});

test('trackMapBuild idle after the circuit is known fetches the map once; a second idle during the fetch does not start another', async () => {
    const h = makeMap({ responses: [{ status: 404, body: { buildable: false } }, { status: 404, body: { buildable: false } }] });
    h.messageBus.emit('trackCircuit', 'Monza');
    await flush();
    h.fetched.length = 0;
    h.messageBus.emit('trackMapBuild', { state: 'idle' });
    h.messageBus.emit('trackMapBuild', { state: 'idle' });
    await flush();
    assert.equal(h.fetched.length, 1);
});

test('trackMapBuild frames that are not idle, or arrive before the circuit and session are known, fetch nothing', async () => {
    const h = makeMap();
    h.messageBus.emit('trackMapBuild', { state: 'building' });
    h.messageBus.emit('trackMapBuild', { state: 'failed' });
    h.messageBus.emit('trackMapBuild', null);
    h.messageBus.emit('trackMapBuild', { state: 'idle' });
    await flush();
    assert.deepEqual(h.fetched, []);
});

test('trackMapBuild idle after the map is already loaded fetches nothing', async () => {
    const h = makeMap({ responses: [{ status: 200, text: '<svg/>' }, { status: 200, body: {} }] });
    h.messageBus.emit('trackCircuit', 'Monza');
    await flush();
    h.fetched.length = 0;
    h.messageBus.emit('trackMapBuild', { state: 'idle' });
    await flush();
    assert.deepEqual(h.fetched, []);
});

test('trackCalibration with a heading is accepted and one without is ignored, neither reports map status itself', async () => {
    const h = makeMap();
    h.messageBus.emit('trackCalibration', { northHeadingDeg: 12.5 });
    h.messageBus.emit('trackCalibration', {});
    h.messageBus.emit('trackCalibration', null);
    assert.deepEqual(h.reports, []);
});
