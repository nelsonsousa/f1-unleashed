import { test } from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { loadComponent } from './helpers/f1_globals.mjs';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const read = (rel) => readFileSync(join(root, rel), 'utf8');

const GENERATING = 'Track map is being generated, this may take some time';
const NONE = 'no map available';
const CALIBRATING = 'calibrating track map...';

function load(globals = {}) {
    return loadComponent('static/js/components/map_status.js', globals);
}

function run(events, m = load()) {
    let s = m.initialMapStatus();
    for (const [event, data] of events) s = m.reduceMapStatus(s, event, data);
    return m.mapStatusView(s);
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

test('AC-7 texts: generating, no map available, calibrating, and the hosts are the four places', () => {
    const m = load();
    assert.equal(m.MAP_STATUS_TEXT.generating, GENERATING);
    assert.equal(m.MAP_STATUS_TEXT.none, NONE);
    assert.equal(m.MAP_STATUS_TEXT.calibrating, CALIBRATING);
    assert.deepEqual([...m.MAP_STATUS_HOSTS], HOST_SELECTORS);
    for (const text of Object.values(m.MAP_STATUS_TEXT)) assert.ok(!text.includes('\u2014'), 'no em dash');
});

test('AC-7 nothing known yet shows no message', () => {
    assert.equal(run([]), 'unknown');
});

test('AC-7 building with no map: generating', () => {
    assert.equal(run([['trackMapBuild', { state: 'building' }]]), 'generating');
});

test('AC-7 failed: no map available', () => {
    assert.equal(run([['trackMapBuild', { state: 'building' }], ['trackMapBuild', { state: 'failed' }]]), 'none');
});

test('AC-7 late client: failed as the first frame on connect shows no map available', () => {
    assert.equal(run([['trackMapBuild', { state: 'failed' }]]), 'none');
});

test('AC-7 idle and the map fetch finds none: no map available', () => {
    assert.equal(run([['trackMapBuild', { state: 'idle' }], ['mapMissing']]), 'none');
    assert.equal(run([['mapMissing'], ['trackMapBuild', { state: 'idle' }]]), 'none');
});

test('AC-7 idle alone (map may still be fetched) shows nothing yet', () => {
    assert.equal(run([['trackMapBuild', { state: 'idle' }]]), 'unknown');
});

test('AC-7 map loaded, no trackCalibration: calibrating', () => {
    assert.equal(run([['trackMapBuild', { state: 'idle' }], ['mapLoaded']]), 'calibrating');
    assert.equal(run([['mapLoaded']]), 'calibrating');
});

test('AC-7 / AC-9 trackCalibration seen: ready, no message', () => {
    assert.equal(run([['mapLoaded'], ['trackCalibration']]), 'ready');
});

test('AC-9 full sequence: generating, then calibrating when the map arrives, then ready', () => {
    const m = load();
    let s = m.initialMapStatus();
    const views = [];
    for (const [e, d] of [['trackMapBuild', { state: 'building' }], ['trackMapBuild', { state: 'idle' }],
        ['mapLoaded'], ['trackCalibration']]) {
        s = m.reduceMapStatus(s, e, d);
        views.push(m.mapStatusView(s));
    }
    assert.deepEqual(views, ['generating', 'generating', 'calibrating', 'ready']);
});

test('AC-10 late success after a failure: failed, then calibrating once the map is loaded', () => {
    assert.equal(run([['trackMapBuild', { state: 'failed' }], ['trackMapBuild', { state: 'idle' }], ['mapLoaded']]), 'calibrating');
});

test('a map loaded wins over a failed build state', () => {
    assert.equal(run([['mapLoaded'], ['trackMapBuild', { state: 'failed' }]]), 'calibrating');
});

test('a new build clears an earlier "fetch found none"', () => {
    assert.equal(run([['mapMissing'], ['trackMapBuild', { state: 'building' }]]), 'generating');
    assert.equal(run([['mapMissing'], ['trackMapBuild', { state: 'building' }], ['trackMapBuild', { state: 'idle' }]]), 'generating');
});

test('idle right after a build keeps the message until the map is loaded or the fetch finds none (no blank gap)', () => {
    const built = [['trackMapBuild', { state: 'building' }], ['trackMapBuild', { state: 'idle' }]];
    assert.equal(run(built), 'generating');
    assert.equal(run([...built, ['mapLoaded']]), 'calibrating');
    assert.equal(run([...built, ['mapMissing']]), 'none');
});

test('idle after a failure keeps "no map available" until the late map is loaded', () => {
    const late = [['trackMapBuild', { state: 'failed' }], ['trackMapBuild', { state: 'idle' }]];
    assert.equal(run(late), 'none');
    assert.equal(run([...late, ['mapLoaded']]), 'calibrating');
});

test('a second build after idle is generating again, and idle repeated changes nothing', () => {
    const m = load();
    let s = m.initialMapStatus();
    for (const [e, d] of [['trackMapBuild', { state: 'idle' }], ['trackMapBuild', { state: 'building' }]]) s = m.reduceMapStatus(s, e, d);
    assert.equal(m.mapStatusView(s), 'generating');
    s = m.reduceMapStatus(s, 'trackMapBuild', { state: 'idle' });
    assert.equal(m.reduceMapStatus(s, 'trackMapBuild', { state: 'idle' }), s);
    s = m.reduceMapStatus(s, 'trackMapBuild', { state: 'building' });
    assert.equal(m.mapStatusView(s), 'generating');
});

test('a fetch finding none while a build runs is ignored (the build decides)', () => {
    assert.equal(run([['trackMapBuild', { state: 'building' }], ['mapMissing'], ['trackMapBuild', { state: 'idle' }]]), 'generating');
    assert.equal(run([['trackMapBuild', { state: 'building' }], ['mapMissing']]), 'generating');
});

test('a fetch finding none after the map was loaded is ignored', () => {
    assert.equal(run([['mapLoaded'], ['mapMissing']]), 'calibrating');
});

test('unknown build states and malformed frames are ignored', () => {
    const m = load();
    const s = m.reduceMapStatus(m.initialMapStatus(), 'trackMapBuild', { state: 'building' });
    assert.equal(m.reduceMapStatus(s, 'trackMapBuild', { state: 'weird' }), s);
    assert.equal(m.reduceMapStatus(s, 'trackMapBuild', null), s);
    assert.equal(m.reduceMapStatus(s, 'somethingElse', {}), s);
});

test('replay gap: a live position or telemetry row proves calibration (fit landed behind the playhead)', () => {
    assert.equal(run([['mapLoaded'], ['liveRow']]), 'ready');
});

test('AC-11 state:reset forgets calibration; the restore snapshot decides again', () => {
    assert.equal(run([['mapLoaded'], ['trackCalibration'], ['state:reset']]), 'calibrating');
    assert.equal(run([['mapLoaded'], ['trackCalibration'], ['state:reset'], ['trackCalibration']]), 'ready');
    assert.equal(run([['trackMapBuild', { state: 'building' }], ['trackCalibration'], ['state:reset']]), 'generating');
});

test('the reducer returns the same object when nothing changes (no re-render on every position row)', () => {
    const m = load();
    let s = m.reduceMapStatus(m.initialMapStatus(), 'mapLoaded');
    s = m.reduceMapStatus(s, 'liveRow');
    assert.equal(m.reduceMapStatus(s, 'liveRow'), s);
    assert.equal(m.reduceMapStatus(s, 'trackCalibration'), s);
    assert.equal(m.reduceMapStatus(s, 'mapLoaded'), s);
    const b = m.reduceMapStatus(m.initialMapStatus(), 'trackMapBuild', { state: 'building' });
    assert.equal(m.reduceMapStatus(b, 'trackMapBuild', { state: 'building' }), b);
    const r = m.reduceMapStatus(m.initialMapStatus(), 'state:reset');
    assert.deepEqual(r, m.initialMapStatus());
    const loaded = m.reduceMapStatus(m.initialMapStatus(), 'mapLoaded');
    assert.equal(m.reduceMapStatus(loaded, 'mapMissing'), loaded);
    const missing = m.reduceMapStatus(m.initialMapStatus(), 'mapMissing');
    assert.equal(m.reduceMapStatus(missing, 'mapMissing'), missing);
});

test('AC-7 renderer puts one .calibrating message in each of the four places, with the state text', () => {
    const hosts = fourHosts();
    const m = load();
    m.renderMapStatus(fakeDocument(hosts), 'generating');
    for (const sel of HOST_SELECTORS) {
        const el = statusChild(hosts[sel][0]);
        assert.ok(el, `message in ${sel}`);
        assert.ok(el.classList.contains('calibrating'), `${sel} uses the calibrating style`);
        assert.equal(el.textContent, GENERATING);
        assert.equal(el.hidden, false);
        assert.equal(el.dataset.state, 'generating');
        assert.equal(el.getAttribute('role'), 'status');
    }
    m.renderMapStatus(fakeDocument(hosts), 'none');
    m.renderMapStatus(fakeDocument(hosts), 'calibrating');
    for (const sel of HOST_SELECTORS) {
        assert.equal(hosts[sel][0].children.length, 1, `${sel}: the element is reused`);
        assert.equal(statusChild(hosts[sel][0]).textContent, CALIBRATING);
    }
    m.renderMapStatus(fakeDocument(hosts), 'ready');
    for (const sel of HOST_SELECTORS) assert.equal(statusChild(hosts[sel][0]).hidden, true);
    m.renderMapStatus(fakeDocument(hosts), 'none');
    for (const sel of HOST_SELECTORS) {
        assert.equal(statusChild(hosts[sel][0]).hidden, false);
        assert.equal(statusChild(hosts[sel][0]).textContent, NONE);
    }
});

test('renderer creates nothing for a state without a message', () => {
    const hosts = fourHosts();
    load().renderMapStatus(fakeDocument(hosts), 'unknown');
    for (const sel of HOST_SELECTORS) assert.equal(hosts[sel][0].children.length, 0);
});

test('renderer covers every matching host (race and non-race mini-map slots)', () => {
    const hosts = fourHosts();
    hosts['.dm-map'].push(new FakeEl('div'));
    load().renderMapStatus(fakeDocument(hosts), 'none');
    for (const h of hosts['.dm-map']) assert.equal(statusChild(h).textContent, NONE);
});

test('controller: bus frames drive the four places; a host cleared by its owner gets the message back on refresh', () => {
    const hosts = fourHosts();
    const listeners = {};
    const messageBus = { on: (t, cb) => { (listeners[t] = listeners[t] || []).push(cb); } };
    const window = {};
    load({ document: fakeDocument(hosts), messageBus, window });
    const ctl = window.F1Unleashed.tiles.mapStatus;
    assert.ok(ctl, 'F1Unleashed.tiles.mapStatus exposed');
    const fire = (t, ...a) => (listeners[t] || []).forEach((cb) => cb(...a));

    fire('trackMapBuild', { state: 'building' });
    for (const sel of HOST_SELECTORS) assert.equal(shown(hosts[sel][0]), GENERATING);
    assert.equal(ctl.view(), 'generating');

    hosts['#dashboardContainer'][0].children = [];
    ctl.refresh();
    assert.equal(shown(hosts['#dashboardContainer'][0]), GENERATING);

    fire('trackMapBuild', { state: 'failed' });
    for (const sel of HOST_SELECTORS) assert.equal(shown(hosts[sel][0]), NONE);

    ctl.report('mapLoaded');
    for (const sel of HOST_SELECTORS) assert.equal(shown(hosts[sel][0]), CALIBRATING);

    fire('trackCalibration', {});
    for (const sel of HOST_SELECTORS) assert.equal(shown(hosts[sel][0]), null);

    fire('state:reset', {});
    for (const sel of HOST_SELECTORS) assert.equal(shown(hosts[sel][0]), CALIBRATING);

    fire('livePosition:', 'livePosition:1', { dp: 1 }, 1000);
    for (const sel of HOST_SELECTORS) assert.equal(shown(hosts[sel][0]), null);

    fire('state:reset', {});
    fire('liveTelemetry:', 'liveTelemetry:1', { speed: 1 }, 1000);
    assert.equal(ctl.view(), 'calibrating');
    fire('livePosition:', 'livePosition:1', { dp: null, x: 1, y: 2 }, 1000);
    assert.equal(ctl.view(), 'calibrating');
    fire('livePosition:', 'livePosition:1', { x: 1, y: 2 }, 1000);
    assert.equal(ctl.view(), 'calibrating');
    fire('livePosition:', 'livePosition:1', { dp: 0, x: 1, y: 2 }, 1000);
    assert.equal(ctl.view(), 'ready');
});

test('controller: only a livePosition row with a numeric dp counts as calibrated, liveTelemetry never does', () => {
    const hosts = fourHosts();
    const listeners = {};
    const messageBus = { on: (t, cb) => { (listeners[t] = listeners[t] || []).push(cb); } };
    const window = {};
    load({ document: fakeDocument(hosts), messageBus, window });
    const ctl = window.F1Unleashed.tiles.mapStatus;
    const fire = (t, ...a) => (listeners[t] || []).forEach((cb) => cb(...a));
    ctl.report('mapLoaded');
    assert.equal(ctl.view(), 'calibrating');
    fire('liveTelemetry:', 'liveTelemetry:1', { speed: 280, valid: true }, 500);
    assert.equal(ctl.view(), 'calibrating');
    fire('livePosition:', 'livePosition:1', { dp: null, valid: false }, 600);
    assert.equal(ctl.view(), 'calibrating');
    fire('positionStatus:', 'positionStatus:1', { state: 'OUTAGE' }, 700);
    assert.equal(ctl.view(), 'calibrating');
    fire('livePosition:', 'livePosition:1', { dp: 41.5, valid: true }, 800);
    assert.equal(ctl.view(), 'ready');
    for (const sel of HOST_SELECTORS) assert.equal(shown(hosts[sel][0]), null);
});

test('controller is inert without a message bus (loaded outside the session page)', () => {
    const window = {};
    load({ document: fakeDocument({}), window });
    assert.equal(window.F1Unleashed.tiles.mapStatus, undefined);
});

test('AC-8 the block 6 blocking overlay is gone: file, markup, script tag, styles', () => {
    assert.equal(existsSync(join(root, 'static/js/components/track_build_overlay.js')), false);
    const baseHtml = read('templates/base.html');
    assert.doesNotMatch(baseHtml, /trackBuildOverlay|trackBuildContinue|track_build_overlay/);
    assert.doesNotMatch(read('static/css/base.css'), /trackBuildOverlay/);
    for (const rel of ['static/js/base.js', 'static/js/components/tiles/track_map.js',
        'static/js/components/tiles/telemetry.js', 'static/js/components/map_status.js']) {
        assert.doesNotMatch(read(rel), /inert|TRACK_BUILD_TIMEOUT_MS|stopImmediatePropagation/, rel);
    }
});

test('AC-7 the session page loads the component and the hosts are positioned for the absolute box', () => {
    assert.match(read('templates/pages/session.html'), /js\/components\/map_status\.js/);
    const css = read('static/css/components/tiles/track_map.css');
    assert.match(css, /\.map-status\[hidden\]\s*\{[^}]*display:\s*none/);
    assert.match(css, /\.dashboard-container\s*\{[^}]*position:\s*relative/);
});

const REFRESH = 'Track map is ready but calibration has not run. Refresh the page.';
const FINISHED = ['playbackStatus', { finished: true }];
const PLAYING = ['playbackStatus', { finished: false }];

test('F-C1 the refresh text is fixed, has no em dash and is in the text table', () => {
    const m = load();
    assert.equal(m.MAP_STATUS_TEXT.refresh, REFRESH);
    assert.ok(!REFRESH.includes('—'));
});

test('F-C1 map loaded, no calibration, the session finished playing: refresh notice', () => {
    assert.equal(run([['mapLoaded'], FINISHED]), 'refresh');
    assert.equal(run([FINISHED, ['mapLoaded']]), 'refresh');
});

test('F-C1 while the session is still playing the view stays calibrating (calibration can still arrive)', () => {
    assert.equal(run([['mapLoaded'], PLAYING]), 'calibrating');
    assert.equal(run([['mapLoaded'], ['playbackStatus', {}], ['playbackStatus', null]]), 'calibrating');
});

test('F-C1 finished without a loaded map keeps the generating and no-map messages', () => {
    assert.equal(run([['trackMapBuild', { state: 'building' }], FINISHED]), 'generating');
    assert.equal(run([['trackMapBuild', { state: 'failed' }], FINISHED]), 'none');
    assert.equal(run([['mapMissing'], FINISHED]), 'none');
    assert.equal(run([FINISHED]), 'unknown');
});

test('F-C1 a late map after a failed build and a finished session shows the refresh notice', () => {
    assert.equal(run([['trackMapBuild', { state: 'failed' }], FINISHED, ['trackMapBuild', { state: 'idle' }], ['mapLoaded']]), 'refresh');
});

test('F-C1 a calibration that exists wins over finished (ready, no notice)', () => {
    assert.equal(run([['mapLoaded'], ['trackCalibration'], FINISHED]), 'ready');
    assert.equal(run([['mapLoaded'], ['liveRow'], FINISHED]), 'ready');
});

test('F-C1 calibration arriving after the notice clears it', () => {
    assert.equal(run([['mapLoaded'], FINISHED, ['trackCalibration']]), 'ready');
    assert.equal(run([['mapLoaded'], FINISHED, ['liveRow']]), 'ready');
});

test('F-C1 / AC-11 seek back after the notice keeps the notice: no calibration exists anywhere', () => {
    assert.equal(run([['mapLoaded'], FINISHED, PLAYING, ['state:reset']]), 'refresh');
});

test('F-C1 / AC-11 seek back when a calibration exists later in the data still shows calibrating', () => {
    assert.equal(run([['mapLoaded'], ['liveRow'], FINISHED, PLAYING, ['state:reset']]), 'calibrating');
    assert.equal(run([['mapLoaded'], ['trackCalibration'], ['state:reset']]), 'calibrating');
});

test('F-C1 a client joining at the end: finished in state:full, then the restore snapshot decides', () => {
    assert.equal(run([['mapLoaded'], FINISHED, ['state:reset'], ['trackCalibration']]), 'ready');
    assert.equal(run([['mapLoaded'], FINISHED, ['state:reset']]), 'refresh');
});

test('F-C1 the reducer returns the same object for a repeated finished and for finished after ready', () => {
    const m = load();
    let s = m.reduceMapStatus(m.initialMapStatus(), 'mapLoaded');
    s = m.reduceMapStatus(s, 'playbackStatus', { finished: true });
    assert.equal(m.reduceMapStatus(s, 'playbackStatus', { finished: true }), s);
    assert.equal(m.reduceMapStatus(s, 'playbackStatus', { finished: false }), s);
    const ready = m.reduceMapStatus(m.reduceMapStatus(m.initialMapStatus(), 'trackCalibration'), 'x');
    assert.equal(m.reduceMapStatus(ready, 'playbackStatus', { finished: true }), ready);
});

test('F-C1 renderer shows the refresh text in the four places with the same element and style as the others', () => {
    const hosts = fourHosts();
    const m = load();
    m.renderMapStatus(fakeDocument(hosts), 'calibrating');
    m.renderMapStatus(fakeDocument(hosts), 'refresh');
    for (const sel of HOST_SELECTORS) {
        const el = statusChild(hosts[sel][0]);
        assert.equal(hosts[sel][0].children.length, 1);
        assert.equal(el.textContent, REFRESH);
        assert.equal(el.dataset.state, 'refresh');
        assert.ok(el.classList.contains('calibrating'));
        assert.equal(el.hidden, false);
    }
});

test('F-C1 controller: playback:status finished turns calibrating into the notice, calibration clears it', () => {
    const hosts = fourHosts();
    const listeners = {};
    const messageBus = { on: (t, cb) => { (listeners[t] = listeners[t] || []).push(cb); } };
    const window = {};
    load({ document: fakeDocument(hosts), messageBus, window });
    const fire = (t, ...a) => (listeners[t] || []).forEach((cb) => cb(...a));
    window.F1Unleashed.tiles.mapStatus.report('mapLoaded');
    fire('playback:status', { status: 'playing', isPlaying: true, finished: false });
    for (const sel of HOST_SELECTORS) assert.equal(shown(hosts[sel][0]), CALIBRATING);
    fire('playback:status', { status: 'paused', isPlaying: false, finished: true });
    for (const sel of HOST_SELECTORS) assert.equal(shown(hosts[sel][0]), REFRESH);
    fire('state:reset', {});
    for (const sel of HOST_SELECTORS) assert.equal(shown(hosts[sel][0]), REFRESH);
    fire('livePosition:', 'livePosition:1', { dp: 1 }, 1000);
    for (const sel of HOST_SELECTORS) assert.equal(shown(hosts[sel][0]), null);
});

test('F-C1 a calibration seen after the notice is forgotten by a later seek back: calibrating, not the notice', () => {
    assert.equal(run([['mapLoaded'], FINISHED, ['trackCalibration'], ['state:reset']]), 'calibrating');
});
