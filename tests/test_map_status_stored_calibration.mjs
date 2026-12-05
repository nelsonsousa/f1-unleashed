import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import vm from 'node:vm';
import { loadComponent } from './helpers/f1_globals.mjs';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const read = (rel) => readFileSync(join(root, rel), 'utf8');

const CALIBRATING = 'calibrating track map...';
const REFRESH = 'Track map is ready but calibration has not run. Refresh the page.';
const FINISHED = ['playbackStatus', { finished: true }];
const CAL = { rotation_deg: 12.5, tx: 101.25, ty: -40.5, scale: 0.87 };

function load(globals = {}) {
    return loadComponent('static/js/components/map_status.js', globals);
}

function fold(events, m = load()) {
    let s = m.initialMapStatus();
    for (const [event, data] of events) s = m.reduceMapStatus(s, event, data);
    return s;
}

function run(events, m = load()) {
    return m.mapStatusView(fold(events, m));
}

class FakeEl {
    constructor(tag) {
        this.tagName = tag.toUpperCase();
        this.children = [];
        this.hidden = false;
        this.textContent = '';
        this.dataset = {};
        this.attrs = {};
        this._classes = new Set();
        const self = this;
        this.classList = {
            add: (...c) => c.forEach((x) => self._classes.add(x)),
            remove: (...c) => c.forEach((x) => self._classes.delete(x)),
            contains: (c) => self._classes.has(c),
        };
    }
    set className(v) { this._classes = new Set(String(v).split(/\s+/).filter(Boolean)); }
    get className() { return [...this._classes].join(' '); }
    setAttribute(k, v) { this.attrs[k] = String(v); }
    getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
    appendChild(c) { this.children.push(c); c.parentNode = this; return c; }
}

function fakeDocument(hostsBySelector) {
    return {
        createElement: (tag) => new FakeEl(tag),
        querySelectorAll: (sel) => hostsBySelector[sel] || [],
    };
}

function statusChild(host) {
    return host.children.find((c) => c.classList.contains('map-status')) || null;
}

function shown(host) {
    const el = statusChild(host);
    return el && !el.hidden ? el.textContent : null;
}

const HOST_SELECTORS = ['#trackMap', '.dm-map', '#telemetryChartWrapper', '#dashboardContainer'];

function fourHosts() {
    const hosts = {};
    for (const sel of HOST_SELECTORS) hosts[sel] = [new FakeEl('div')];
    return hosts;
}

function controller() {
    const hosts = fourHosts();
    const listeners = {};
    const messageBus = { on: (t, cb) => { (listeners[t] = listeners[t] || []).push(cb); } };
    const window = {};
    load({ document: fakeDocument(hosts), messageBus, window });
    const fire = (t, ...a) => (listeners[t] || []).forEach((cb) => cb(...a));
    return { hosts, window, ctl: window.F1Unleashed.tiles.mapStatus, fire };
}

function allShown(hosts) {
    return HOST_SELECTORS.map((sel) => shown(hosts[sel][0]));
}

test('AC-1 map loaded then stored calibration: ready before any trackCalibration or live row', () => {
    assert.equal(run([['mapLoaded'], ['storedCalibration', CAL]]), 'ready');
});

test('AC-1 stored calibration then map loaded: ready (order independent)', () => {
    assert.equal(run([['storedCalibration', CAL], ['mapLoaded']]), 'ready');
});

test('AC-1 both load orders reach the same state', () => {
    const m = load();
    assert.deepEqual(
        fold([['mapLoaded'], ['storedCalibration', CAL]], m),
        fold([['storedCalibration', CAL], ['mapLoaded']], m),
    );
});

test('AC-1 state:reset (seek back) keeps ready with a stored calibration', () => {
    assert.equal(run([['mapLoaded'], ['storedCalibration', CAL], ['state:reset']]), 'ready');
});

test('AC-1 state:reset does not clear the stored flag; the flag is carried by initialMapStatus as false', () => {
    const m = load();
    assert.equal(m.initialMapStatus().storedCalibration, false);
    const s = fold([['mapLoaded'], ['storedCalibration', CAL], ['state:reset']], m);
    assert.equal(s.storedCalibration, true);
});

test('AC-1 repeated seeks with a stored calibration stay ready', () => {
    assert.equal(
        run([['mapLoaded'], ['storedCalibration', CAL], ['state:reset'], ['state:reset'], ['state:reset']]),
        'ready',
    );
});

test('AC-1 reset before the metadata arrives still ends ready once it does', () => {
    assert.equal(run([['mapLoaded'], ['state:reset'], ['storedCalibration', CAL], ['state:reset']]), 'ready');
});

test('AC-1 session switch is a full page navigation: fresh state without the event is not ready', () => {
    const m = load();
    const before = fold([['mapLoaded'], ['storedCalibration', CAL]], m);
    assert.equal(m.mapStatusView(before), 'ready');
    const fresh = m.initialMapStatus();
    assert.equal(m.mapStatusView(fresh), 'unknown');
    assert.equal(m.mapStatusView(m.reduceMapStatus(fresh, 'mapLoaded')), 'calibrating');
});

test('AC-1 session switch: fresh state then map load and stored calibration is ready from the start', () => {
    const m = load();
    const fresh = m.initialMapStatus();
    const s = m.reduceMapStatus(m.reduceMapStatus(fresh, 'mapLoaded'), 'storedCalibration', CAL);
    assert.equal(m.mapStatusView(s), 'ready');
});

test('AC-1 documented flash: map loaded first is calibrating until the metadata event arrives', () => {
    const m = load();
    const loaded = fold([['mapLoaded']], m);
    assert.equal(m.mapStatusView(loaded), 'calibrating');
    assert.equal(m.mapStatusView(m.reduceMapStatus(loaded, 'storedCalibration', CAL)), 'ready');
});

test('AC-2 first session: mapLoaded alone is calibrating', () => {
    assert.equal(run([['mapLoaded']]), 'calibrating');
});

test('AC-2 first session: trackCalibration after mapLoaded gives ready', () => {
    assert.equal(run([['mapLoaded'], ['trackCalibration']]), 'ready');
});

test('AC-2 first session: a live row after mapLoaded gives ready', () => {
    assert.equal(run([['mapLoaded'], ['liveRow']]), 'ready');
});

test('AC-2 first session: reset forgets a live-row calibration as today', () => {
    assert.equal(run([['mapLoaded'], ['liveRow'], ['state:reset']]), 'calibrating');
});

test('AC-2 first session: the stored flag stays false without a storedCalibration event', () => {
    const m = load();
    assert.equal(fold([['mapLoaded'], ['trackCalibration'], ['state:reset']], m).storedCalibration, false);
});

test('AC-3 refit: a second storedCalibration never returns to calibrating', () => {
    assert.equal(run([['mapLoaded'], ['storedCalibration', CAL], ['storedCalibration', { ...CAL, scale: 0.9 }]]), 'ready');
});

test('AC-3 refit: trackCalibration after a stored calibration stays ready, also after a reset', () => {
    assert.equal(run([['mapLoaded'], ['storedCalibration', CAL], ['trackCalibration']]), 'ready');
    assert.equal(run([['mapLoaded'], ['storedCalibration', CAL], ['trackCalibration'], ['state:reset']]), 'ready');
});

test('AC-3 refit: a live row then a reset after a stored calibration stays ready', () => {
    assert.equal(run([['mapLoaded'], ['storedCalibration', CAL], ['liveRow'], ['state:reset']]), 'ready');
});

test('AC-4 contract: the empty object counts as stored (server isinstance(dict) parity)', () => {
    assert.equal(run([['mapLoaded'], ['storedCalibration', {}]]), 'ready');
});

for (const [label, value] of [
    ['null', null],
    ['undefined', undefined],
    ['an array', [1, 2]],
    ['an empty array', []],
    ['a string', 'x'],
    ['a number', 5],
    ['a boolean true', true],
    ['a boolean false', false],
]) {
    test(`AC-4 ${label} is not a stored calibration: stays calibrating and returns the same status object`, () => {
        const m = load();
        const s = m.reduceMapStatus(m.initialMapStatus(), 'mapLoaded');
        const next = m.reduceMapStatus(s, 'storedCalibration', value);
        assert.equal(next, s);
        assert.equal(m.mapStatusView(next), 'calibrating');
    });
}

test('AC-4 a storedCalibration event with no data argument is not stored', () => {
    assert.equal(run([['mapLoaded'], ['storedCalibration']]), 'calibrating');
});

test('AC-4 an invalid value after a valid one does not clear the stored flag', () => {
    assert.equal(run([['mapLoaded'], ['storedCalibration', CAL], ['storedCalibration', null]]), 'ready');
});

test('AC-5 stored flag with the map not loaded: unknown stays unknown', () => {
    assert.equal(run([['storedCalibration', CAL]]), 'unknown');
});

test('AC-5 stored flag with the map not loaded keeps generating', () => {
    assert.equal(run([['storedCalibration', CAL], ['trackMapBuild', { state: 'building' }]]), 'generating');
    assert.equal(run([['trackMapBuild', { state: 'building' }], ['storedCalibration', CAL]]), 'generating');
});

test('AC-5 stored flag with the map not loaded keeps none (missing, failed build)', () => {
    assert.equal(run([['storedCalibration', CAL], ['mapMissing']]), 'none');
    assert.equal(run([['mapMissing'], ['storedCalibration', CAL]]), 'none');
    assert.equal(run([['storedCalibration', CAL], ['trackMapBuild', { state: 'failed' }]]), 'none');
});

test('AC-5 stored flag with a build idle after building and no map keeps generating', () => {
    assert.equal(
        run([['storedCalibration', CAL], ['trackMapBuild', { state: 'building' }], ['trackMapBuild', { state: 'idle' }]]),
        'generating',
    );
});

test('AC-5 no stored calibration: refresh is produced as today when playback ended', () => {
    assert.equal(run([['mapLoaded'], FINISHED]), 'refresh');
});

test('AC-5 stored calibration with ended playback is ready, not refresh (either order)', () => {
    assert.equal(run([['mapLoaded'], ['storedCalibration', CAL], FINISHED]), 'ready');
    assert.equal(run([['mapLoaded'], FINISHED, ['storedCalibration', CAL]]), 'ready');
    assert.equal(run([FINISHED, ['mapLoaded'], ['storedCalibration', CAL]]), 'ready');
});

test('AC-5 stored calibration with ended playback stays ready after a reset', () => {
    assert.equal(run([['mapLoaded'], ['storedCalibration', CAL], FINISHED, ['state:reset']]), 'ready');
});

test('AC-7 repeated storedCalibration returns the same status object (no needless re-render)', () => {
    const m = load();
    const s1 = fold([['mapLoaded'], ['storedCalibration', CAL]], m);
    assert.equal(m.reduceMapStatus(s1, 'storedCalibration', CAL), s1);
    assert.equal(m.reduceMapStatus(s1, 'storedCalibration', { other: 1 }), s1);
});

test('AC-7 state:reset with a stored calibration returns the same status object', () => {
    const m = load();
    const s1 = fold([['mapLoaded'], ['storedCalibration', CAL]], m);
    assert.equal(m.reduceMapStatus(s1, 'state:reset'), s1);
});

test('AC-7 the reducer does not mutate the previous status', () => {
    const m = load();
    const s0 = m.reduceMapStatus(m.initialMapStatus(), 'mapLoaded');
    const frozen = JSON.stringify(s0);
    m.reduceMapStatus(s0, 'storedCalibration', CAL);
    assert.equal(JSON.stringify(s0), frozen);
});

test('controller: stored calibration before mapLoaded never shows the calibrating text', () => {
    const { hosts, ctl } = controller();
    const seen = [];
    ctl.report('storedCalibration', CAL);
    seen.push(...allShown(hosts));
    ctl.report('mapLoaded');
    seen.push(...allShown(hosts));
    assert.ok(!seen.includes(CALIBRATING));
    assert.equal(ctl.view(), 'ready');
    for (const sel of HOST_SELECTORS) {
        const el = statusChild(hosts[sel][0]);
        assert.ok(el === null || el.hidden, 'status element hidden or absent');
    }
});

test('controller: stored calibration after mapLoaded hides the existing status element', () => {
    const { hosts, ctl } = controller();
    ctl.report('mapLoaded');
    assert.deepEqual(allShown(hosts), [CALIBRATING, CALIBRATING, CALIBRATING, CALIBRATING]);
    ctl.report('storedCalibration', CAL);
    assert.deepEqual(allShown(hosts), [null, null, null, null]);
    for (const sel of HOST_SELECTORS) assert.equal(statusChild(hosts[sel][0]).hidden, true);
    assert.equal(ctl.view(), 'ready');
});

test('controller: a seek (state:reset) after a stored calibration does not bring the text back', () => {
    const { hosts, ctl, fire } = controller();
    ctl.report('mapLoaded');
    ctl.report('storedCalibration', CAL);
    fire('state:reset', {});
    assert.deepEqual(allShown(hosts), [null, null, null, null]);
    assert.equal(ctl.view(), 'ready');
});

test('controller: ended playback with a stored calibration shows no refresh notice', () => {
    const { hosts, ctl, fire } = controller();
    ctl.report('mapLoaded');
    ctl.report('storedCalibration', CAL);
    fire('playback:status', { finished: true });
    assert.deepEqual(allShown(hosts), [null, null, null, null]);
    assert.ok(!allShown(hosts).includes(REFRESH));
});

test('controller: an invalid stored value leaves the calibrating text in place', () => {
    const { hosts, ctl } = controller();
    ctl.report('mapLoaded');
    ctl.report('storedCalibration', null);
    assert.deepEqual(allShown(hosts), [CALIBRATING, CALIBRATING, CALIBRATING, CALIBRATING]);
});

function sliceFunction(source, header) {
    const start = source.indexOf(header);
    assert.ok(start >= 0, `${header} present in track_map.js`);
    const open = source.indexOf('{', source.indexOf(')', start));
    let depth = 0;
    for (let i = open; i < source.length; i++) {
        if (source[i] === '{') depth++;
        else if (source[i] === '}' && --depth === 0) return source.slice(start, i + 1);
    }
    throw new Error(`unbalanced braces after ${header}`);
}

function trackMapWiring({ fetchImpl, f1MapStatus }) {
    const source = read('static/js/components/tiles/track_map.js');
    const code = [
        sliceFunction(source, 'function reportMapStatus('),
        sliceFunction(source, 'async function fetchTrackMetadataFromUrl('),
        'return { fetchTrackMetadataFromUrl, reportMapStatus };',
    ].join('\n');
    const state = { trackMetadata: null };
    const warnings = [];
    const window = {};
    const F1Unleashed = { tiles: { mapStatus: f1MapStatus || undefined }, log: { warn: (...a) => warnings.push(a) } };
    const fn = vm.compileFunction(code, ['state', 'F1Unleashed', 'fetch', 'console']);
    const api = fn(state, F1Unleashed, fetchImpl, { warn: (...a) => warnings.push(a) });
    return { api, state, warnings, window };
}

function recorder() {
    const calls = [];
    return { calls, report: (...args) => { calls.push(args); }, refresh: () => {} };
}

const okResponse = (body) => ({ ok: true, json: async () => body });

test('wiring: metadata with a calibration object reports storedCalibration with that object', async () => {
    const rec = recorder();
    const meta = { sectors: [], calibration: CAL };
    const { api, state } = trackMapWiring({ fetchImpl: async () => okResponse(meta), f1MapStatus: rec });
    await api.fetchTrackMetadataFromUrl('/api/v1/tracks/2026/key/metadata');
    assert.deepEqual(state.trackMetadata, meta);
    const stored = rec.calls.filter((c) => c[0] === 'storedCalibration');
    assert.equal(stored.length, 1);
    assert.equal(stored[0].length, 2);
    assert.deepEqual(stored[0][1], CAL);
});

test('wiring: metadata without a calibration key does not make the status stored', async () => {
    const rec = recorder();
    const { api } = trackMapWiring({ fetchImpl: async () => okResponse({ sectors: [] }), f1MapStatus: rec });
    await api.fetchTrackMetadataFromUrl('/m');
    const m = load();
    let s = m.reduceMapStatus(m.initialMapStatus(), 'mapLoaded');
    for (const [event, data] of rec.calls) s = m.reduceMapStatus(s, event, data);
    assert.equal(s.storedCalibration, false);
    assert.equal(m.mapStatusView(s), 'calibrating');
    for (const c of rec.calls.filter((x) => x[0] === 'storedCalibration')) assert.equal(c[1], undefined);
});

test('wiring: calibration null in the metadata does not make the status stored', async () => {
    const rec = recorder();
    const { api } = trackMapWiring({ fetchImpl: async () => okResponse({ calibration: null }), f1MapStatus: rec });
    await api.fetchTrackMetadataFromUrl('/m');
    const m = load();
    let s = m.reduceMapStatus(m.initialMapStatus(), 'mapLoaded');
    for (const [event, data] of rec.calls) s = m.reduceMapStatus(s, event, data);
    assert.equal(m.mapStatusView(s), 'calibrating');
});

test('wiring: a non-OK response never reports', async () => {
    const rec = recorder();
    const { api, state } = trackMapWiring({
        fetchImpl: async () => ({ ok: false, json: async () => ({ calibration: CAL }) }),
        f1MapStatus: rec,
    });
    await api.fetchTrackMetadataFromUrl('/m');
    assert.equal(state.trackMetadata, null);
    assert.deepEqual(rec.calls, []);
});

test('wiring: a JSON parse failure never reports', async () => {
    const rec = recorder();
    const { api, state, warnings } = trackMapWiring({
        fetchImpl: async () => ({ ok: true, json: async () => { throw new SyntaxError('bad json'); } }),
        f1MapStatus: rec,
    });
    await api.fetchTrackMetadataFromUrl('/m');
    assert.equal(state.trackMetadata, null);
    assert.deepEqual(rec.calls, []);
    assert.equal(warnings.length, 1);
});

test('wiring: a network failure never reports', async () => {
    const rec = recorder();
    const { api } = trackMapWiring({
        fetchImpl: async () => { throw new TypeError('network down'); },
        f1MapStatus: rec,
    });
    await api.fetchTrackMetadataFromUrl('/m');
    assert.deepEqual(rec.calls, []);
});

test('wiring: reportMapStatus is safe when F1MapStatus is absent', async () => {
    const { api } = trackMapWiring({ fetchImpl: async () => okResponse({ calibration: CAL }), f1MapStatus: null });
    await api.fetchTrackMetadataFromUrl('/m');
    api.reportMapStatus('storedCalibration', CAL);
});

test('wiring: reportMapStatus forwards the data argument', () => {
    const rec = recorder();
    const { api } = trackMapWiring({ fetchImpl: async () => okResponse({}), f1MapStatus: rec });
    api.reportMapStatus('storedCalibration', CAL);
    api.reportMapStatus('mapLoaded');
    assert.deepEqual(rec.calls[0], ['storedCalibration', CAL]);
    assert.equal(rec.calls[1][0], 'mapLoaded');
    assert.equal(rec.calls[1][1], undefined);
});

test('wiring end to end: the real controller shows ready with a stored calibration, in both orders', async () => {
    for (const mapFirst of [true, false]) {
        const { hosts, window, ctl } = controller();
        const { api } = trackMapWiring({
            fetchImpl: async () => okResponse({ calibration: CAL }),
            f1MapStatus: window.F1Unleashed.tiles.mapStatus,
        });
        if (mapFirst) ctl.report('mapLoaded');
        await api.fetchTrackMetadataFromUrl('/m');
        if (!mapFirst) ctl.report('mapLoaded');
        assert.equal(ctl.view(), 'ready', `mapFirst=${mapFirst}`);
        assert.deepEqual(allShown(hosts), [null, null, null, null]);
    }
});

test('wiring end to end: a metadata response without calibration keeps calibrating', async () => {
    const { hosts, window, ctl } = controller();
    const { api } = trackMapWiring({
        fetchImpl: async () => okResponse({ sectors: [] }),
        f1MapStatus: window.F1Unleashed.tiles.mapStatus,
    });
    ctl.report('mapLoaded');
    await api.fetchTrackMetadataFromUrl('/m');
    assert.equal(ctl.view(), 'calibrating');
    assert.deepEqual(allShown(hosts), [CALIBRATING, CALIBRATING, CALIBRATING, CALIBRATING]);
});
