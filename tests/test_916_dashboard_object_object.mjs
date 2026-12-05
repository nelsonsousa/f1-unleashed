import { test } from 'node:test';
import assert from 'node:assert/strict';
import { loadComponent } from './helpers/f1_globals.mjs';

const SRC_PATH = 'static/js/components/tiles/telemetry.js';

const VOID_TAGS = new Set(['img', 'br', 'hr', 'input', 'meta', 'link', 'col', 'area', 'base', 'embed', 'source', 'track', 'wbr']);

function makeStyle() {
    return {
        setProperty(name, val) { this[name] = val; },
        getPropertyValue(name) { return this[name] || ''; },
    };
}

class FakeElement {
    constructor(tagName) {
        this.tagName = (tagName || 'div').toUpperCase();
        this.attributes = {};
        this.childNodes = [];
        this.parentElement = null;
        this._classes = new Set();
        this.style = makeStyle();
        this._listeners = {};
        this._text = '';
    }
    get className() { return [...this._classes].join(' '); }
    set className(v) { this._classes = new Set(String(v == null ? '' : v).split(/\s+/).filter(Boolean)); }
    get classList() {
        const self = this;
        return {
            add: (...c) => c.forEach((x) => self._classes.add(x)),
            remove: (...c) => c.forEach((x) => self._classes.delete(x)),
            toggle: (c, force) => {
                if (force === undefined) { self._classes.has(c) ? self._classes.delete(c) : self._classes.add(c); }
                else if (force) self._classes.add(c); else self._classes.delete(c);
            },
            contains: (c) => self._classes.has(c),
        };
    }
    get dataset() {
        const self = this;
        return new Proxy({}, {
            get(_, key) {
                const attr = 'data-' + String(key).replace(/[A-Z]/g, (m) => '-' + m.toLowerCase());
                return self.attributes[attr];
            },
            set(_, key, value) {
                const attr = 'data-' + String(key).replace(/[A-Z]/g, (m) => '-' + m.toLowerCase());
                self.attributes[attr] = String(value);
                return true;
            },
        });
    }
    setAttribute(name, value) { if (name === 'class') this.className = value; else this.attributes[name] = String(value); }
    getAttribute(name) { return name === 'class' ? this.className : this.attributes[name]; }
    addEventListener(type, cb) { (this._listeners[type] || (this._listeners[type] = [])).push(cb); }
    removeEventListener() {}
    appendChild(child) { child.parentElement = this; this.childNodes.push(child); return child; }
    get textContent() {
        if (!this.childNodes.length) return this._text;
        return this.childNodes.map((c) => (c.tagName ? c.textContent : c._text)).join('');
    }
    set textContent(v) { this._text = v; this.childNodes = []; }
    get innerHTML() { return ''; }
    set innerHTML(html) { this.childNodes = parseHTML(html); this.childNodes.forEach((c) => { c.parentElement = this; }); }
    querySelectorAll(sel) {
        const seen = new Set();
        const out = [];
        for (const el of queryAll(this, sel)) { if (!seen.has(el)) { seen.add(el); out.push(el); } }
        return out;
    }
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
    closest(sel) { let el = this; while (el) { if (el.tagName && matches(el, sel)) return el; el = el.parentElement; } return null; }
    getContext() { return makeFakeCtx(); }
}

function walk(root, cb) {
    for (const child of root.childNodes) {
        if (child.tagName) { cb(child); walk(child, cb); }
    }
}

function parseCompound(sel) {
    const result = { tag: null, id: null, classes: [], attrs: [] };
    const re = /(^[a-zA-Z][\w-]*)|(#[\w-]+)|(\.[\w-]+)|(\[[^\]]+\])/g;
    let m;
    while ((m = re.exec(sel))) {
        if (m[1]) result.tag = m[1].toLowerCase();
        else if (m[2]) result.id = m[2].slice(1);
        else if (m[3]) result.classes.push(m[3].slice(1));
        else if (m[4]) {
            const inner = m[4].slice(1, -1);
            const am = inner.match(/^([\w-]+)(?:=["']?([^"'\]]*)["']?)?$/);
            if (am) result.attrs.push([am[1], am[2]]);
        }
    }
    return result;
}

function matches(el, sel) {
    const c = parseCompound(sel);
    if (c.tag && el.tagName.toLowerCase() !== c.tag) return false;
    if (c.id && el.attributes.id !== c.id) return false;
    for (const cls of c.classes) if (!el.classList.contains(cls)) return false;
    for (const [k, v] of c.attrs) {
        if (v === undefined) { if (el.attributes[k] === undefined) return false; }
        else if (String(el.getAttribute(k)) !== v) return false;
    }
    return true;
}

function queryAll(root, selector) {
    const parts = selector.trim().split(/\s+/);
    let contexts = [root];
    for (const part of parts) {
        const next = [];
        for (const ctx of contexts) walk(ctx, (el) => { if (matches(el, part)) next.push(el); });
        contexts = next;
    }
    return contexts;
}

function parseHTML(html) {
    const rootChildren = [];
    const stack = [{ children: rootChildren }];
    const tokenRe = /<(\/?)([a-zA-Z][\w-]*)((?:\s+[^<>]*?)?)\s*(\/?)>|([^<]+)/g;
    let m;
    while ((m = tokenRe.exec(html))) {
        if (m[5] !== undefined) {
            const text = m[5];
            if (text.trim() !== '') stack[stack.length - 1].children.push({ tagName: undefined, _text: text, get textContent() { return this._text; } });
            continue;
        }
        const closing = m[1] === '/';
        const tagName = m[2];
        const attrsStr = m[3] || '';
        const selfClose = m[4] === '/';
        if (closing) {
            for (let s = stack.length - 1; s >= 1; s--) {
                if (stack[s].tagName && stack[s].tagName.toLowerCase() === tagName.toLowerCase()) { stack.length = s; break; }
            }
            continue;
        }
        const el = new FakeElement(tagName);
        const attrRe = /([\w:-]+)(?:=("([^"]*)"|'([^']*)'|[^\s"'=<>`]+))?/g;
        let am;
        while ((am = attrRe.exec(attrsStr))) {
            const name = am[1];
            const value = am[3] !== undefined ? am[3] : am[4] !== undefined ? am[4] : (am[2] !== undefined ? am[2] : '');
            el.setAttribute(name, value);
        }
        stack[stack.length - 1].children.push(el);
        if (!selfClose && !VOID_TAGS.has(tagName.toLowerCase())) {
            stack.push({ children: el.childNodes, tagName });
        }
    }
    return rootChildren;
}

function makeFakeCtx() {
    const noop = () => {};
    return new Proxy({
        setTransform: noop, clearRect: noop, beginPath: noop, rect: noop,
        arc: noop, fill: noop, fillRect: noop, fillText: noop, setLineDash: noop,
        strokeStyle: '', fillStyle: '', lineWidth: 0, lineJoin: '', lineCap: '',
        textAlign: '', textBaseline: '', font: '',
        save() {}, restore() {}, clip() {}, stroke: noop, moveTo: noop, lineTo: noop,
    }, { get: (t, k) => (k in t ? t[k] : noop), set: (t, k, v) => { t[k] = v; return true; } });
}

function makeFakeCanvas(ctx) {
    const scroller = { clientWidth: 400, clientHeight: 300 };
    const wrapper = { parentElement: scroller };
    return {
        parentElement: wrapper,
        style: {},
        width: 0, height: 0,
        addEventListener() {},
        getContext: () => ctx,
    };
}

function makeFakeMessageBus() {
    const topicListeners = {};
    const prefixListeners = [];
    return {
        restoring: false,
        clockTime: null,
        startTime: null,
        on(topic, cb) {
            if (topic.endsWith(':')) { prefixListeners.push({ prefix: topic, cb }); return; }
            (topicListeners[topic] || (topicListeners[topic] = [])).push(cb);
        },
        emit(topic, data, offset_ms) {
            if (topicListeners[topic]) topicListeners[topic].forEach((cb) => cb(data, offset_ms));
            for (const p of prefixListeners) if (topic.startsWith(p.prefix)) p.cb(topic, data, offset_ms);
        },
        send() {},
        scheduleRender() {},
    };
}

function makeRaf() {
    let queue = [];
    const requestAnimationFrame = (cb) => { queue.push(cb); return queue.length; };
    const flushOnce = () => { const q = queue; queue = []; q.forEach((cb) => cb()); };
    return { requestAnimationFrame, flushOnce };
}

function makeHarness(sessionType) {
    const ctx = makeFakeCtx();
    const canvas = makeFakeCanvas(ctx);
    const telemetryTile = new FakeElement('div');
    const dashboardContainer = new FakeElement('div');
    const messageBus = makeFakeMessageBus();
    const { requestAnimationFrame, flushOnce } = makeRaf();
    const fakeWindow = {
        SESSION_CONFIG: { sessionType },
        devicePixelRatio: 1,
        addEventListener() {},
    };
    const fakeDocument = {
        getElementById: (id) => {
            if (id === 'telemetryCanvas') return canvas;
            if (id === 'telemetryTile') return telemetryTile;
            if (id === 'dashboardContainer') return dashboardContainer;
            return null;
        },
        querySelectorAll: () => [],
        createElement: (tag) => new FakeElement(tag),
        addEventListener: (type, cb) => { if (type === 'DOMContentLoaded') cb(); },
        body: { appendChild() {} },
    };
    const TEAM_COLORS = {};
    const DEFAULT_CAR_COLOR = '#888888';
    loadComponent(SRC_PATH, {
        window: fakeWindow, document: fakeDocument, messageBus, TEAM_COLORS, DEFAULT_CAR_COLOR, requestAnimationFrame,
    }, { expose: false });

    const emit = (topic, data, offset_ms) => { messageBus.emit(topic, data, offset_ms); flushOnce(); };
    return { emit, fakeWindow, dashboardContainer };
}

function txt(c, sel) {
    const el = c.querySelector(sel);
    assert.ok(el, 'no element ' + sel);
    return el.textContent;
}

test('race: position and tyre come from standings, driverStatus, currentTyre, driverInt', () => {
    const { emit, dashboardContainer } = makeHarness('race');
    emit('driverList', { 55: { tla: 'SAI', teamColour: 'ED1131', teamName: 'Williams' } });
    emit('standings', { drivers: [{ num: 55, position: 7 }] });
    emit('driverStatus:55', 'TRACK');
    emit('currentTyre:55', { compound: 'SOFT', isNew: true, age: 3 });
    emit('driverInt:55', { interval: '+0.834', trend: 'closing' });
    emit('dashAutoSelect', ['55']);
    emit('playback:status', { isPlaying: true });
    assert.equal(txt(dashboardContainer, '.dr-pos[data-side="0"]'), 'P7');
});

test('qualifying: forecast position and lap time come from lapPrediction', () => {
    const { emit, dashboardContainer } = makeHarness('qualifying');
    emit('driverList', { 44: { tla: 'HAM', teamColour: '00A19C', teamName: 'Mercedes' } });
    emit('driverStatus:44', 'TRACK');
    emit('driverLapClassification:44', { lap: 2, type: 'PUSH' });
    emit('lapPrediction:44', { status: 'predicting', projectedMs: 90123, posColour: 'green', predictedPos: 3 });
    emit('dashAutoSelect', ['44']);
    emit('playback:status', { isPlaying: true });
    assert.equal(txt(dashboardContainer, '.dm-pos'), 'P3');
    assert.equal(txt(dashboardContainer, '.dm-label'), 'FORECAST');
});

test('race: a driver missing from standings renders an empty position', () => {
    const { emit, dashboardContainer } = makeHarness('race');
    emit('driverList', { 16: { tla: 'LEC', teamColour: 'E8002D', teamName: 'Ferrari' } });
    emit('standings', { drivers: [{ num: 55, position: 7 }] });
    emit('dashAutoSelect', ['16']);
    emit('playback:status', { isPlaying: true });
    assert.equal(txt(dashboardContainer, '.dr-pos[data-side="0"]'), '');
});

test('race: the position is the number from standings, never an object', () => {
    const { emit, dashboardContainer } = makeHarness('race');
    emit('driverList', { 44: { tla: 'RUS', teamColour: '00A19C', teamName: 'Mercedes' } });
    emit('standings', { drivers: [{ num: 44, position: 3 }] });
    emit('dashAutoSelect', ['44']);
    emit('playback:status', { isPlaying: true });
    assert.equal(txt(dashboardContainer, '.dr-pos[data-side="0"]'), 'P3');
});
