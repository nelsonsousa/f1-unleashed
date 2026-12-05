import { test } from 'node:test';
import assert from 'node:assert/strict';
import { loadComponent } from './helpers/f1_globals.mjs';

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

const MATRIX = { a: 0, b: 1, c: -1, d: 0, e: 0, f: 50 };

async function build({ withRenderer = true, early = null } = {}) {
    const handlers = {};
    const messageBus = {
        on: (t, fn) => { (handlers[t] ||= []).push(fn); },
        emit: (t, ...a) => { (handlers[t] || []).forEach((fn) => fn(...a)); },
    };
    const tile = { left: 30, top: 20, width: 600, height: 400 };
    const cont = { left: 35, top: 25, width: 590, height: 390 };
    const tileEl = fakeEl({ getBoundingClientRect: () => tile });
    const trackMapEl = fakeEl({ getBoundingClientRect: () => cont, closest: () => tileEl });
    const trackBox = { left: 35, top: 25, width: 590, height: 390 };
    const svgEl = fakeEl({ getBoundingClientRect: () => trackBox, querySelectorAll: () => [] });
    svgEl.attrs.viewBox = '-200 -100 400 260';
    const g = { transform: { baseVal: { numberOfItems: 1, consolidate: () => ({ matrix: MATRIX }) } } };
    svgEl.querySelector = (q) => (q === 'g.track' ? g : null);
    const canvases = [];
    const renderers = [];
    const calls = [];
    const RainDroplets = {
        createRenderer(opts) {
            const rec = { opts, views: [], rains: [], destroyed: 0, refreshed: 0 };
            renderers.push(rec);
            calls.push(rec);
            return {
                setRain: (t) => rec.rains.push(t),
                setView: (v) => rec.views.push(v),
                refresh: () => { rec.refreshed++; },
                destroy: () => { rec.destroyed++; },
            };
        },
    };
    const win = { F1MapStatus: { report() {}, refresh() {} }, addEventListener() {}, devicePixelRatio: 2 };
    if (withRenderer) win.RainDroplets = RainDroplets;
    const globals = {
        messageBus,
        window: win,
        document: {
            getElementById: (id) => (id === 'trackMap' ? trackMapEl : null),
            createElement: () => { const e = fakeEl(); canvases.push(e); return e; },
            createElementNS: () => fakeEl(),
            addEventListener() {},
            hidden: false,
        },
        console: { warn() {}, log() {}, error() {} },
        fetch: async (url) => (url.endsWith('/map')
            ? { status: 200, ok: true, text: async () => '<svg/>' }
            : { status: 200, ok: true, json: async () => ({ centreline_points_pdf: [] }) }),
        DOMParser: class { parseFromString() { return { querySelector: () => svgEl }; } },
        ResizeObserver: class { observe() {} disconnect() {} },
        requestAnimationFrame: (fn) => 7,
        cancelAnimationFrame() {},
        setTimeout: () => 0,
        clearTimeout() {},
        getComputedStyle: () => ({ getPropertyValue: () => '' }),
    };
    const F1 = loadComponent('static/js/components/tiles/track_map.js', globals, { expose: false });
    const tm = globals.window.F1Unleashed.tiles.trackMap;
    if (early) tm.setTrackRain(early);
    messageBus.emit('session:loaded', { year: 2026, cacheKey: 'x' });
    messageBus.emit('trackCircuit', 'Somewhere');
    await flush();
    return { tm, canvases, renderers, tile, cont, svgEl, globals, win };
}

const RAIN = { grid: [[1]], n: 1 };

test('the track map exposes setTrackRain and no longer setRainContours', async () => {
    const m = await build();
    assert.equal(typeof m.tm.setTrackRain, 'function');
    assert.equal(m.tm.setRainContours, undefined);
});

test('a droplet canvas is created in the rain layer slot with its own renderer', async () => {
    const m = await build();
    assert.equal(m.canvases.length, 1);
    assert.equal(m.canvases[0].attrs.class, 'track-rain-canvas');
    assert.equal(m.renderers.length, 1);
    assert.equal(m.renderers[0].opts.canvas, m.canvases[0]);
    assert.equal(m.renderers[0].opts.dpr, 2);
    assert.equal(typeof m.renderers[0].opts.raf, 'function');
    assert.equal(m.renderers[0].opts.isVisible(), true);
});

test('the canvas takes the tile box, and the renderer view carries the layer viewBox and the track matrix', async () => {
    const m = await build();
    const c = m.canvases[0];
    assert.equal(c.props['--ov-left'], `${(m.tile.left - m.cont.left).toFixed(1)}px`);
    assert.equal(c.props['--ov-top'], `${(m.tile.top - m.cont.top).toFixed(1)}px`);
    assert.equal(c.props['--ov-w'], '600.0px');
    assert.equal(c.props['--ov-h'], '400.0px');
    const view = m.renderers[0].views.at(-1);
    assert.equal(view.width, 600);
    assert.equal(view.height, 400);
    assert.deepEqual(view.matrix, MATRIX);
    const [vx, vy, vw, vh] = view.viewBox;
    const s = 590 / 400;
    assert.ok(Math.abs(vx - (-200 - (35 - 30) / s)) < 1e-9);
    assert.ok(Math.abs(vy - (-100 - (25 - 20) / s)) < 1e-9);
    assert.ok(Math.abs(vw - 600 / s) < 1e-9);
    assert.ok(Math.abs(vh - 400 / s) < 1e-9);
});

test('rain set before the map exists is delivered when the renderer is built', async () => {
    const m = await build({ early: RAIN });
    assert.deepEqual(m.renderers[0].rains[0], RAIN);
});

test('setTrackRain after the build is forwarded, null and junk become null', async () => {
    const m = await build();
    m.tm.setTrackRain(RAIN);
    m.tm.setTrackRain(null);
    m.tm.setTrackRain('x');
    assert.deepEqual(m.renderers[0].rains.slice(1), [RAIN, null, null]);
});

test('without a droplet library the map still builds and setTrackRain is harmless', async () => {
    const m = await build({ withRenderer: false });
    assert.equal(m.canvases.length, 0);
    m.tm.setTrackRain(RAIN);
});

test('the hidden-tile check reports false for a hidden page and for an empty tile box', async () => {
    const m = await build();
    const vis = m.renderers[0].opts.isVisible;
    m.globals.document.hidden = true;
    assert.equal(vis(), false);
    m.globals.document.hidden = false;
    m.tile.width = 0;
    assert.equal(vis(), false);
});
