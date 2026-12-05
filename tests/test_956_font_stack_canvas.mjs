import { test } from 'node:test';
import assert from 'node:assert/strict';
import { loadComponent } from './helpers/f1_globals.mjs';

function loose(extra = {}) {
    return new Proxy(extra, {
        get: (t, p) => (p in t ? t[p] : (p === 'style' ? {} : (p === 'nextElementSibling' || p === 'parentElement') ? null : () => undefined)),
        set: (t, p, v) => { t[p] = v; return true; },
    });
}

const flush = () => new Promise((r) => setImmediate(r));

function harness({ vars, withGetComputedStyle = true, fonts = 'ok', dashboard = false } = {}) {
    const handlers = {};
    const fontSets = [];
    const loads = [];
    let raf = [];
    const ctx = loose({
        set font(v) { fontSets.push(v); },
        get font() { return fontSets[fontSets.length - 1]; },
        measureText: () => ({ width: 10 }),
    });
    const canvas = loose({
        clientWidth: 600, clientHeight: 300, width: 0, height: 0,
        parentElement: loose({ clientWidth: 600, clientHeight: 300, parentElement: loose({ clientWidth: 600, clientHeight: 300 }) }),
        getContext: () => ctx,
        getBoundingClientRect: () => ({ left: 0, top: 0 }),
        addEventListener() {},
    });
    const axis = loose({ innerHTML: '', querySelectorAll: () => [] });
    const mapSets = [];
    const mapCtx = loose({ set font(v) { mapSets.push(v); }, get font() { return mapSets[mapSets.length - 1]; } });
    const mapCv = loose({ clientWidth: 300, clientHeight: 120, getContext: () => { mapSets.push('getContext'); return mapCtx; } });
    const makeEl = () => loose({
        style: loose({ setProperty() {} }), dataset: {}, classList: loose(), appendChild() {}, setAttribute() {},
        querySelectorAll: () => [],
        querySelector: (sel) => (sel === '.dm-map-cv' ? mapCv : makeEl()),
    });
    const meta = {
        centreline_points_pdf: [[0, 0], [500, 0]],
        track_markers: [[8, 400], [9, 420]].map(([n, st]) => ({ kind: 'corner_marker', label: String(n), station_m: st })),
    };
    const documentElement = {};
    const fontsApi = fonts === 'missing' ? undefined : {
        load: (descriptor) => { loads.push(descriptor); return Promise.resolve([]); },
        ready: Promise.resolve(),
    };
    const document = loose({
        documentElement,
        fonts: fontsApi,
        body: loose(),
        createElement: makeEl,
        getElementById: (id) => (id === 'telemetryCanvas' ? canvas : id === 'telemetryXAxis' ? axis : id === 'dashboardContainer' ? (dashboard ? makeEl() : null) : id === 'telemetryDriverSelector' ? null : loose({ classList: loose() })),
        querySelectorAll: (sel) => (sel === '.telemetry-channel' ? channelButtons : sel === '#telemetryViewToggle .tile-btn' ? viewButtons : []),
        addEventListener: (t, cb) => { handlers[t] = cb; },
    });
    const prefix = [];
    const bus = {
        listeners: {},
        on(t, cb) {
            if (t.endsWith(':')) { prefix.push({ t, cb }); return; }
            (this.listeners[t] = this.listeners[t] || []).push(cb);
        },
        emit(t, d, off) {
            (this.listeners[t] || []).forEach((cb) => cb(d, off));
            prefix.filter((p) => t.startsWith(p.t)).forEach((p) => p.cb(t, d, off));
        },
        scheduleRender() {}, send() {}, clockTime: null, restoring: false,
    };
    const viewButtons = ['chart', 'dashboard'].map((view) => {
        const btn = { dataset: { view }, clicks: [], classList: loose(), addEventListener: (t, cb) => btn.clicks.push(cb) };
        return btn;
    });
    const channelButtons = ['speed', 'throttleBrake'].map((channel) => {
        const btn = { dataset: { channel }, clicks: [], classList: loose(), addEventListener: (t, cb) => btn.clicks.push(cb) };
        return btn;
    });
    const win = loose({ addEventListener() {}, PositionSwap: null, SESSION_CONFIG: { sessionType: dashboard ? 'qualifying' : 'race' }, devicePixelRatio: 1 });
    const globals = {
        window: win,
        document, messageBus: bus, TEAM_COLORS: {}, DEFAULT_CAR_COLOR: '#888',
        requestAnimationFrame: (cb) => { raf.push(cb); return raf.length; },
        fetch: async () => (dashboard ? { ok: true, json: async () => meta } : { ok: false }),
    };
    if (withGetComputedStyle) {
        globals.getComputedStyle = (el) => {
            assert.equal(el, documentElement);
            return { getPropertyValue: (name) => vars[name] ?? '' };
        };
    }
    loadComponent('static/js/components/tiles/telemetry.js', globals, { expose: false });
    return { win, handlers, mapSets, channelButtons, viewButtons, fontSets, loads, bus, runRaf: () => { const q = raf; raf = []; q.forEach((cb) => cb()); return q.length; }, renderRequests: () => raf.filter((cb) => cb.name === '').length };
}

const VARS = { '--font-mono': " 'Fira Code', monospace ", '--fw-normal': ' 300 ', '--fw-bold': ' 500 ' };

test('page load asks the browser to load both weights of the mono family named by the CSS variables', async () => {
    const h = harness({ vars: VARS });
    await flush();
    assert.deepEqual(h.loads, ["300 10px 'Fira Code', monospace", "500 10px 'Fira Code', monospace"]);
});

test('the family and weights follow the variables (a different value in fonts.css changes the font requested)', async () => {
    const h = harness({ vars: { '--font-mono': 'Other Mono, monospace', '--fw-normal': '400', '--fw-bold': '700' } });
    await flush();
    assert.deepEqual(h.loads, ['400 10px Other Mono, monospace', '700 10px Other Mono, monospace']);
});

test('without getComputedStyle the canvas font falls back to plain monospace instead of throwing', async () => {
    const h = harness({ vars: VARS, withGetComputedStyle: false });
    await flush();
    assert.deepEqual(h.loads, ['10px monospace', '10px monospace']);
});

test('without the Font Loading API the page script still loads and initialises', async () => {
    const h = harness({ vars: VARS, fonts: 'missing' });
    assert.doesNotThrow(() => h.handlers.DOMContentLoaded());
    await flush();
    assert.deepEqual(h.loads, []);
});

test('once the fonts are ready the canvas is re-rendered so the first paint is not left in the fallback font', async () => {
    const h = harness({ vars: VARS });
    h.handlers.DOMContentLoaded();
    h.runRaf();
    assert.equal(h.renderRequests(), 0, 'no render left pending before the fonts resolve');
    await flush();
    await flush();
    assert.ok(h.renderRequests() >= 1, 'no re-render was scheduled after the fonts became ready');
});

test('fonts becoming ready before the canvas exists schedules nothing', async () => {
    const h = harness({ vars: VARS });
    const atLoad = h.renderRequests();
    await flush();
    await flush();
    assert.equal(h.renderRequests(), atLoad);
});

test('canvas text takes its font from the CSS variables, not from a literal stack', async () => {
    const h = harness({ vars: VARS });
    h.handlers.DOMContentLoaded();
    h.runRaf();
    assert.ok(h.fontSets.length >= 1, 'the chart drew no canvas text');
    for (const f of h.fontSets) {
        assert.match(f, /^(300|500) \d+px 'Fira Code', monospace$/);
        assert.doesNotMatch(f, /Monaco|Consolas/);
    }
});

function liveDrive(h, channel) {
    h.handlers.DOMContentLoaded();
    h.bus.emit('driverList', { 44: { tla: 'HAM', teamColour: '00A19C', teamName: 'Mercedes' } });
    h.handlers.click({ target: { closest: () => ({ classList: { contains: () => true } }) } });
    h.viewButtons.find((b) => b.dataset.view === 'chart').clicks.forEach((cb) => cb());
    const btn = h.channelButtons.find((b) => b.dataset.channel === channel);
    btn.clicks.forEach((cb) => cb());
    h.bus.emit('livePosition:44', { valid: true, dp: 0.10 });
    h.bus.emit('liveTelemetry:44', { valid: true, dp: 0.10, lap: 3, speed: 200, rpm: 11000, gear: 6, throttle: 100, brake: 0 }, 1000);
    h.bus.emit('livePosition:44', { valid: true, dp: 0.12 });
    h.bus.emit('liveTelemetry:44', { valid: true, dp: 0.12, lap: 3, speed: 210, rpm: 11500, gear: 7, throttle: 90, brake: 0 }, 1200);
    h.fontSets.length = 0;
    h.runRaf();
    h.runRaf();
}

test('speed chart with live samples draws every canvas text (axis, marker) from the CSS variables', () => {
    const h = harness({ vars: VARS });
    liveDrive(h, 'speed');
    assert.deepEqual([...new Set(h.fontSets)].sort(), ["300 10px 'Fira Code', monospace", "500 11px 'Fira Code', monospace"]);
});

test('throttle and brake rows draw the driver code from the CSS variables', () => {
    const h = harness({ vars: VARS });
    liveDrive(h, 'throttleBrake');
    assert.deepEqual([...new Set(h.fontSets)], ["500 11px 'Fira Code', monospace"]);
    assert.ok(h.fontSets.every((f) => !/Monaco|Consolas/.test(f)));
});

test('dashboard mini map draws its corner text and the driver marker from the CSS variables', async () => {
    const h = harness({ vars: VARS, dashboard: true });
    h.handlers.DOMContentLoaded();
    h.bus.emit('driverList', { 44: { tla: 'HAM', teamColour: '00A19C', teamName: 'Mercedes' } });
    h.bus.emit('trackMetadata', { url: '/meta' });
    await flush();
    await flush();
    h.bus.emit('livePosition:44', { valid: true, dp: 0.10 });
    h.bus.emit('liveTelemetry:44', { valid: true, dp: 0.10, lap: 3, speed: 200, rpm: 11000, gear: 6, throttle: 100, brake: 0 }, 1000);
    h.bus.emit('livePosition:44', { valid: true, dp: 0.12 });
    h.bus.emit('liveTelemetry:44', { valid: true, dp: 0.12, lap: 3, speed: 210, rpm: 11500, gear: 7, throttle: 90, brake: 0 }, 1200);
    h.win.F1Unleashed.tiles.dashboard.focus('44');
    h.bus.emit('playback:status', { isPlaying: true });
    h.mapSets.length = 0;
    h.runRaf();
    const fonts = h.mapSets.filter((f) => f !== 'getContext');
    assert.deepEqual([...new Set(fonts)].sort(), ["300 9px 'Fira Code', monospace", "500 7px 'Fira Code', monospace"]);
    assert.ok(fonts.every((f) => !/Monaco|Consolas/.test(f)));
}
);
