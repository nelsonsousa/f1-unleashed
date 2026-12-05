import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { loadComponent } from './helpers/f1_globals.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const require = createRequire(import.meta.url);
const libPath = join(here, '..', 'static', 'js', 'lib', 'corner_label_layout.js');

const CHAR_W = 7.2;

function parseLabels(html) {
    return [...html.matchAll(/<span class="corner-label" style="left: ([\d.]+)px">([^<]*)<\/span>/g)]
        .map((m) => ({ text: m[2], left: Number(m[1]) }));
}

function loose(extra = {}) {
    return new Proxy(extra, {
        get: (t, p) => (p in t ? t[p] : (p === 'style' ? {} : () => undefined)),
        set: (t, p, v) => { t[p] = v; return true; },
    });
}

function harness(opts = {}) {
    const handlers = {};
    const axis = loose({
        innerHTML: '',
        ...(opts.axisWidth ? { clientWidth: opts.axisWidth } : {}),
        querySelectorAll() {
            return parseLabels(this.innerHTML).map((l) => ({ textContent: l.text, getBoundingClientRect: () => ({ width: l.text.length * CHAR_W }) }));
        },
    });
    const scroller = loose({ clientWidth: 855, clientHeight: 300 });
    const wrapper = loose({ parentElement: scroller });
    const canvasListeners = {};
    const canvas = loose({
        clientWidth: 855, width: 0, height: 0, parentElement: wrapper,
        getContext: () => loose(),
        getBoundingClientRect: () => ({ left: 0, top: 0 }),
        addEventListener: (t, cb) => { canvasListeners[t] = cb; },
    });
    const mapCalls = [];
    const mapCtx = loose({
        fillText: (t) => mapCalls.push(['fillText', String(t)]),
        setLineDash: (d) => mapCalls.push(['setLineDash', d.join(',')]),
    });
    const mapCv = loose({ clientWidth: 300, clientHeight: 120, getContext: () => mapCtx });
    const makeEl = () => loose({
        style: {}, dataset: {}, classList: loose(), appendChild() {}, setAttribute() {},
        querySelectorAll: () => [],
        querySelector: (sel) => (sel === '.dm-map-cv' ? mapCv : makeEl()),
    });
    let raf = null;
    const document = loose({
        createElement: makeEl,
        getElementById: (id) => (id === 'telemetryXAxis' ? axis : id === 'telemetryCanvas' ? canvas : id === 'dashboardContainer' ? (opts.dashboard ? makeEl() : null) : loose({ classList: loose() })),
        querySelectorAll: () => [],
        addEventListener: (t, cb) => { handlers[t] = cb; },
    });
    const bus = {
        listeners: {},
        on(t, cb) { (this.listeners[t] = this.listeners[t] || []).push(cb); },
        emit(t, d) { (this.listeners[t] || []).forEach((cb) => cb(d)); },
        scheduleRender() {}, send() {},
    };
    const meta = {
        centreline_points_pdf: [[0, 0], [500, 0]],
        track_markers: (opts.markers || [[8, 400], [9, 420], [10, 440], [11, 460], [12, 480], [15, 900]]).map(([n, st]) => ({
            kind: 'corner_marker', label: String(n), station_m: st,
        })),
    };
    const winListeners = {};
    const win = loose({
        addEventListener: (t, cb) => { winListeners[t] = cb; },
        PositionSwap: null, SESSION_CONFIG: { sessionType: opts.sessionType || 'race' }, devicePixelRatio: 1,
        getComputedStyle: () => (opts.style === undefined ? { fontSize: '12px' } : opts.style),
        CornerLabelLayout: require(libPath),
    });
    loadComponent('static/js/components/tiles/telemetry.js', {
        window: win, document, messageBus: bus, TEAM_COLORS: {}, DEFAULT_CAR_COLOR: '#888',
        fetch: async () => ({ ok: true, json: async () => meta }),
        requestAnimationFrame: (cb) => { raf = cb; return 0; },
    }, { expose: false });
    handlers.DOMContentLoaded();
    return { axis, canvasListeners, winListeners, canvas, bus, mapCalls, tick: () => raf && raf() };
}

const flush = () => new Promise((r) => setImmediate(r));
async function loaded(opts) {
    const h = harness(opts);
    h.bus.emit('trackMetadata', { url: '/meta' });
    await flush(); await flush();
    return h;
}

test('an unusable computed style (undefined, empty or non-numeric font size) falls back to the default 12px em', async () => {
    const reference = parseLabels((await loaded()).axis.innerHTML);
    assert.equal(reference.length, 5);
    for (const style of [null, { fontSize: '' }, { fontSize: 'normal' }]) {
        const { axis } = await loaded({ style });
        assert.deepEqual(parseLabels(axis.innerHTML), reference, JSON.stringify(style));
    }
});

test('a zoom window with no corner in it clears the labels without throwing, and zooming out brings them back', async () => {
    const { axis, canvasListeners } = await loaded({ markers: [[8, 100], [15, 900]] });
    assert.ok(parseLabels(axis.innerHTML).length > 0);
    for (let i = 0; i < 14; i++) canvasListeners.wheel({ preventDefault() {}, clientX: 45 + 800 * 0.5, deltaY: -1 });
    assert.equal(parseLabels(axis.innerHTML).length, 0);
    canvasListeners.dblclick();
    assert.ok(parseLabels(axis.innerHTML).length > 0);
});
