import { test } from 'node:test';
import assert from 'node:assert/strict';
import { loadComponent } from './helpers/f1_globals.mjs';

const flush = () => new Promise((r) => setTimeout(r, 10));

function fakeEl(tag = 'div') {
    const attrs = {};
    const children = [];
    let parent = null;
    let text = '';
    const target = {
        tag,
        attrs,
        children,
        classList: { add() {}, remove() {}, toggle() {}, contains: () => false },
        style: { setProperty() {}, getPropertyValue: () => '' },
        dataset: {},
        clientWidth: 200,
        clientHeight: 200,
        get textContent() { return text; },
        set textContent(v) { text = String(v); },
        get innerHTML() { return ''; },
        set innerHTML(v) { children.length = 0; },
        setAttribute: (k, v) => { attrs[k] = String(v); },
        getAttribute: (k) => (k in attrs ? attrs[k] : null),
        appendChild: (c) => { children.push(c); c.setParent?.(proxy); return c; },
        setParent: (p) => { parent = p; },
        remove: () => {
            const i = parent ? parent.children.indexOf(proxy) : -1;
            if (i >= 0) parent.children.splice(i, 1);
        },
        querySelector: (sel) => {
            for (const c of children) {
                if (c.tag === sel) return c;
                const found = c.querySelector(sel);
                if (found) return found;
            }
            return null;
        },
        querySelectorAll: () => [],
        addEventListener() {},
        closest: () => null,
        cloneNode: () => fakeEl(tag),
        getBoundingClientRect: () => ({ left: 0, top: 0, width: 200, height: 200 }),
    };
    const proxy = new Proxy(target, { get: (t, k) => (k in t ? Reflect.get(t, k) : () => null) });
    return proxy;
}

const markersIn = (root, out = []) => {
    for (const c of root.children) {
        if (c.attrs.class === 'car-marker') out.push(c);
        else markersIn(c, out);
    }
    return out;
};

async function makeMap() {
    const handlers = {};
    const prefixes = [];
    const messageBus = {
        startTime: new Date(0),
        clockTime: new Date(10000),
        isPlaying: false,
        speed: 1,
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
        fetch: async (url) => ({
            ok: true,
            status: 200,
            text: async () => '<svg/>',
            json: async () => ({ centreline_points_pdf: [[0, 0], [100, 0], [100, 100], [0, 100]] }),
        }),
        DOMParser: class { parseFromString() { return { querySelector: () => svgEl }; } },
        ResizeObserver: class { observe() {} disconnect() {} },
        requestAnimationFrame: (fn) => { frame = fn; return 1; },
        getComputedStyle: () => ({ getPropertyValue: () => '' }),
    }, { expose: false });
    messageBus.emit('trackGeometry', { url: '/map' });
    messageBus.emit('trackMetadata', { url: '/metadata' });
    await flush();
    const api = win.F1Unleashed.tiles.trackMap;
    api.mountMini(miniEl);
    const render = () => frame();
    const row = (car, t = 1000) => messageBus.emit(`livePosition:${car}`, { valid: true, x: 1, y: 1, dp: 10 }, t);
    const look = (m) => ({
        fill: m.querySelector('circle').attrs.fill,
        textFill: m.querySelector('text').attrs.fill,
        label: m.querySelector('text').textContent,
    });
    const main = () => markersIn(trackMapEl).map(look);
    const mini = () => markersIn(miniEl).map(look);
    return { messageBus, row, render, main, mini };
}

const GREY = { fill: '#888888', textFill: '#000', label: '44' };
const DARK = { fill: '#1e41ff', textFill: '#fff', label: 'HAM' };
const LIGHT = { fill: '#ffee00', textFill: '#000', label: 'NOR' };
const driverList = (look) => ({ 44: { tla: look.label, color: look.fill } });

test('1129 driverList after the markers exist recolours and relabels main and mini markers', async () => {
    const m = await makeMap();
    m.row('44');
    m.render();
    assert.deepEqual(m.main(), [GREY]);
    assert.deepEqual(m.mini(), [GREY]);
    m.messageBus.emit('driverList', driverList(DARK));
    assert.deepEqual(m.main(), [DARK]);
    assert.deepEqual(m.mini(), [DARK]);
});

test('1129 a later driverList changes the text contrast colour with the marker colour', async () => {
    const m = await makeMap();
    m.messageBus.emit('driverList', driverList(DARK));
    m.row('44');
    m.render();
    m.messageBus.emit('driverList', driverList(LIGHT));
    assert.deepEqual(m.main(), [LIGHT]);
    assert.deepEqual(m.mini(), [LIGHT]);
});

test('1129 driverList before the markers exist still colours them at creation', async () => {
    const m = await makeMap();
    m.messageBus.emit('driverList', driverList(DARK));
    m.row('44');
    m.render();
    assert.deepEqual(m.main(), [DARK]);
    assert.deepEqual(m.mini(), [DARK]);
});

test('1129 state:reset clears main and mini markers', async () => {
    const m = await makeMap();
    m.row('44');
    m.render();
    m.messageBus.emit('state:reset');
    assert.deepEqual(m.main(), []);
    assert.deepEqual(m.mini(), []);
});
