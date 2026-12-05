import { test } from 'node:test';
import assert from 'node:assert/strict';
import { loadComponent } from './helpers/f1_globals.mjs';

function makeCtx(strokes) {
    const noop = () => {};
    const stack = [];
    let path = [];
    const ctx = {
        setTransform: noop, rect: noop, fill: noop, arc: noop, fillRect: noop, fillText: noop,
        setLineDash: noop, strokeRect: noop,
        clearRect() { strokes.length = 0; },
        globalAlpha: 1, clipped: false,
        strokeStyle: '', fillStyle: '', lineWidth: 0, lineJoin: '', lineCap: '',
        textAlign: '', textBaseline: '', font: '',
        save() { stack.push([this.globalAlpha, this.clipped]); },
        restore() { [this.globalAlpha, this.clipped] = stack.pop(); },
        clip() { this.clipped = true; },
        beginPath() { path = []; },
        moveTo(x) { path.push(x); },
        lineTo(x) { path.push(x); },
        stroke() {
            if (this.clipped && this.lineWidth === 2.5) strokes.push({ alpha: this.globalAlpha, xs: path.slice() });
        },
    };
    return ctx;
}

function fakeElement(cv) {
    const found = {};
    return {
        style: { setProperty() {} }, dataset: {}, className: '', textContent: '', innerHTML: '',
        classList: { add() {}, remove() {}, toggle() {}, contains: () => false },
        appendChild() {}, setAttribute() {}, addEventListener() {},
        querySelector(sel) { return sel === '.dm-map-cv' ? cv : (found[sel] ||= fakeElement(cv)); },
        querySelectorAll: () => [],
    };
}

function makeHarness({ view = 'telemetry', sessionType = 'practice' } = {}) {
    const strokes = [];
    const ctx = makeCtx(strokes);
    const canvas = {
        parentElement: { parentElement: { clientWidth: 400, clientHeight: 300 } }, style: {}, width: 0, height: 0,
        clientWidth: 400, clientHeight: 300, addEventListener() {}, getContext: () => ctx,
    };
    const button = (dataset) => ({
        dataset, click: null, classList: { add() {}, remove() {}, toggle() {} },
        addEventListener(type, cb) { if (type === 'click') this.click = cb; },
    });
    const viewBtn = button({ view: 'telemetry' });
    const channelBtn = button({ channel: 'throttleBrake' });
    const clicks = [];
    const tile = { classList: { add() {}, remove() {}, toggle() {}, contains: () => false } };
    const container = fakeElement(canvas);
    const document = {
        getElementById: (id) => {
            if (id === 'telemetryCanvas') return canvas;
            if (id === 'telemetryTile') return tile;
            if (id === 'dashboardContainer' && view === 'dashboard') return container;
            return null;
        },
        querySelectorAll: (sel) => {
            if (sel === '#telemetryViewToggle .tile-btn') return [viewBtn];
            if (sel === '.telemetry-channel') return [channelBtn];
            return [];
        },
        addEventListener(type, cb) {
            if (type === 'DOMContentLoaded') cb();
            if (type === 'click') clicks.push(cb);
        },
        createElement: () => fakeElement(canvas),
        body: { appendChild() {} },
    };
    const exact = {};
    const prefixes = [];
    const messageBus = {
        restoring: false, clockTime: null, startTime: null,
        on(topic, cb) {
            if (topic.endsWith(':')) prefixes.push({ topic, cb });
            else (exact[topic] ||= []).push(cb);
        },
        emit(topic, payload, offset) {
            (exact[topic] || []).forEach((cb) => cb(payload, offset));
            prefixes.forEach((p) => { if (topic.startsWith(p.topic)) p.cb(topic, payload, offset); });
        },
        send() {},
    };
    let queue = [];
    let now = 10000;
    const window = { SESSION_CONFIG: { sessionType }, devicePixelRatio: 1, addEventListener() {} };
    loadComponent('static/js/components/tiles/telemetry.js', {
        window, document, messageBus, TEAM_COLORS: {}, DEFAULT_CAR_COLOR: '#888',
        requestAnimationFrame: (cb) => queue.push(cb),
        performance: { now: () => now },
    }, { expose: false });
    messageBus.emit('driverList', { 1: { tla: 'AAA', teamColour: '112233', teamName: 'T' } });
    clicks.forEach((h) => h({ target: { closest: () => ({ classList: { contains: () => true } }) } }));
    if (view === 'telemetry') viewBtn.click();
    else messageBus.emit('dashAutoSelect', ['1']);

    const frame = () => { const q = queue; queue = []; q.forEach((cb) => cb()); };
    const sample = (offset, dp) => {
        messageBus.emit('livePosition:1', { offsetMs: offset, x: 0, y: 0, dp, valid: true });
        messageBus.emit('liveTelemetry:1', {
            offsetMs: offset, speed: 200, rpm: 10000, gear: 5, throttle: 50, brake: 10, valid: true,
        }, offset);
    };
    const lapEnd = () => {
        sample(1000, 40); sample(2000, 70); sample(3000, 95);
        sample(4000, 2); sample(5000, 5);
        if (view === 'dashboard') messageBus.emit('playback:status', { isPlaying: true });
        frame();
    };
    const at = (ms) => { now = 10000 + ms; frame(); };
    const pctOfX = (x) => view === 'dashboard' ? (x - 30) / 362 * 100 : (x - 45) / 345 * 100;
    const traces = () => strokes.map((s) => ({
        alpha: Math.round(s.alpha * 100) / 100,
        dps: s.xs.map((x) => Math.round(pctOfX(x))),
    }));
    const old = () => traces().filter((t) => t.dps.includes(70));
    const fresh = () => traces().filter((t) => t.dps.includes(5));
    const channel = () => channelBtn.click();
    return { messageBus, sample, frame, lapEnd, at, traces, old, fresh, channel };
}

test('the finished lap stays at full opacity for 1 s while the new lap draws', () => {
    const h = makeHarness();
    h.lapEnd();
    assert.deepEqual(h.old(), [{ alpha: 1, dps: [40, 70, 95] }]);
    assert.deepEqual(h.fresh(), [{ alpha: 1, dps: [2, 5] }]);
    h.at(999);
    assert.deepEqual(h.old().map((t) => t.alpha), [1]);
});

test('it then fades over 1 s and is gone, also while paused', () => {
    const h = makeHarness();
    h.lapEnd();
    h.at(1250);
    assert.deepEqual(h.old().map((t) => t.alpha), [0.75]);
    h.at(1750);
    assert.deepEqual(h.old().map((t) => t.alpha), [0.25]);
    assert.deepEqual(h.fresh().map((t) => t.alpha), [1]);
    h.at(2000);
    assert.deepEqual(h.old(), []);
    assert.deepEqual(h.fresh().map((t) => t.alpha), [1]);
});

test('a seek or restore leaves no ghost', () => {
    const h = makeHarness();
    h.lapEnd();
    h.messageBus.emit('state:reset', {});
    h.sample(100, 5);
    h.sample(200, 8);
    h.messageBus.emit('playback:status', { isPlaying: false });
    h.at(500);
    assert.deepEqual(h.old(), []);
    assert.equal(h.fresh().length, 1);
});

test('PIT in practice hides the old trace at once, as before', () => {
    const h = makeHarness();
    h.lapEnd();
    h.messageBus.emit('driverStatus:1', 'PIT');
    h.at(100);
    assert.deepEqual(h.traces(), []);
});

test('STOP drops the old trace for good', () => {
    const h = makeHarness();
    h.lapEnd();
    h.messageBus.emit('driverStatus:1', 'STOP');
    h.messageBus.emit('driverStatus:1', 'TRACK');
    h.at(100);
    assert.deepEqual(h.old(), []);
});

test('the stacked throttle/brake chart fades the old trace too', () => {
    const h = makeHarness();
    h.channel();
    h.lapEnd();
    h.at(1500);
    assert.deepEqual(h.old().map((t) => t.alpha), [0.5, 0.5]);
    assert.deepEqual(h.fresh().map((t) => t.alpha), [1, 1]);
    h.at(2100);
    assert.deepEqual(h.old(), []);
});

test('the dashboard speed chart fades the old trace too', () => {
    const h = makeHarness({ view: 'dashboard' });
    h.lapEnd();
    assert.deepEqual(h.old().map((t) => t.alpha), [1]);
    h.at(1500);
    assert.deepEqual(h.old().map((t) => t.alpha), [0.5]);
    h.at(2100);
    assert.deepEqual(h.old(), []);
});
