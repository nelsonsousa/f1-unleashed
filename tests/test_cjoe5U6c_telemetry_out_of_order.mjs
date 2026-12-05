import { test } from 'node:test';
import assert from 'node:assert/strict';
import { loadComponent } from './helpers/f1_globals.mjs';

const SRC_PATH = 'static/js/components/tiles/telemetry.js';

function makeHarness() {
    const arcs = [];
    const trace = [];
    const noop = () => {};
    const ctx = {
        setTransform: noop, clearRect: noop, beginPath: noop, rect: noop, fill: noop,
        fillRect: noop, fillText: noop, setLineDash: noop, strokeRect: noop, stroke: noop,
        strokeStyle: '', fillStyle: '', lineWidth: 0, lineJoin: '', lineCap: '',
        textAlign: '', textBaseline: '', font: '',
        save() { this._clipped = false; }, restore() { this._clipped = false; },
        clip() { this._clipped = true; },
        arc(x, y, r) { if (r === 11.25) arcs.push(x); },
        moveTo(x) { if (this._clipped) trace.push(x); },
        lineTo(x) { if (this._clipped) trace.push(x); },
    };
    const scroller = { clientWidth: 400, clientHeight: 300 };
    const canvas = {
        parentElement: { parentElement: scroller }, style: {}, width: 0, height: 0,
        addEventListener() {}, getContext: () => ctx,
    };
    const listeners = {};
    const clickHandlers = [];
    const tile = { classList: { add() {}, remove() {}, toggle() {}, contains: () => false } };
    const fakeDocument = {
        getElementById: (id) => (id === 'telemetryCanvas' ? canvas : id === 'telemetryTile' ? tile : null),
        querySelectorAll(sel) {
            if (sel === '#telemetryViewToggle .tile-btn') {
                if (!listeners.btn) {
                    listeners.btn = { dataset: { view: 'telemetry' }, _click: null,
                        classList: { add() {}, remove() {}, toggle() {} },
                        addEventListener(type, cb) { if (type === 'click') this._click = cb; } };
                }
                return [listeners.btn];
            }
            return [];
        },
        addEventListener(type, cb) {
            if (type === 'DOMContentLoaded') cb();
            if (type === 'click') clickHandlers.push(cb);
        },
        createElement: () => ({ style: {}, className: '', appendChild() {} }),
        body: { appendChild() {} },
    };
    const topicListeners = {};
    const prefixListeners = [];
    const messageBus = {
        restoring: false, clockTime: null, startTime: null,
        on(topic, cb) {
            if (topic.endsWith(':')) { prefixListeners.push({ prefix: topic, cb }); return; }
            (topicListeners[topic] || (topicListeners[topic] = [])).push(cb);
        },
        emit(topic, data, offset) {
            (topicListeners[topic] || []).forEach((cb) => cb(data, offset));
            for (const p of prefixListeners) if (topic.startsWith(p.prefix)) p.cb(topic, data, offset);
        },
        send() {},
    };
    let queue = [];
    const raf = (cb) => { queue.push(cb); return queue.length; };
    const flush = () => { const q = queue; queue = []; q.forEach((cb) => cb()); };
    const fakeWindow = { SESSION_CONFIG: { sessionType: 'practice' }, devicePixelRatio: 1, addEventListener() {} };
    loadComponent(SRC_PATH, {
        window: fakeWindow, document: fakeDocument, messageBus, TEAM_COLORS: {}, DEFAULT_CAR_COLOR: '#888', requestAnimationFrame: raf,
    }, { expose: false });

    messageBus.emit('driverList', { 1: { tla: 'AAA', teamColour: '112233', teamName: 'T' } });
    const allBtn = { classList: { contains: () => true } };
    clickHandlers.forEach((h) => h({ target: { closest: () => allBtn } }));
    listeners.btn._click();

    const sampleCar = (num, offset, dp, speed = 200) => {
        messageBus.emit(`livePosition:${num}`, { offsetMs: offset, x: 0, y: 0, dp, valid: true });
        messageBus.emit(`liveTelemetry:${num}`, {
            offsetMs: offset, speed, rpm: 10000, gear: 5, throttle: 50, brake: 0, valid: true,
            lastGoodMs: offset, freshnessMs: 0,
        }, offset);
    };
    const sample = (offset, dp) => sampleCar('1', offset, dp);
    const draw = () => {
        arcs.length = 0; trace.length = 0;
        flush();
        return { marker: arcs.slice(), trace: trace.slice() };
    };
    return { messageBus, sample, sampleCar, draw };
}

test('late liveTelemetry rows older than the last sample leave the marker and trace unchanged', () => {
    const h = makeHarness();
    h.sample(1000, 10);
    h.sample(2000, 20);
    h.sample(3000, 30);
    const before = h.draw();
    assert.ok(before.marker.length > 0, 'harness drew no marker for live samples');
    for (const off of [100, 300, 500, 700, 900]) h.sample(off, 55);
    h.messageBus.emit('playback:status', { isPlaying: false });
    const after = h.draw();
    assert.deepEqual(after.marker, before.marker);
    assert.deepEqual(after.trace, before.trace);
});

test('late rows carrying a wrapped position do not reset the trace', () => {
    const h = makeHarness();
    h.sample(1000, 92);
    h.sample(2000, 94);
    h.sample(3000, 96);
    const before = h.draw();
    h.sample(500, 3);
    h.messageBus.emit('playback:status', { isPlaying: false });
    const after = h.draw();
    assert.deepEqual(after.trace, before.trace);
    assert.deepEqual(after.marker, before.marker);
});

test('the same offset delivered twice adds one sample', () => {
    const once = makeHarness();
    once.sample(1000, 10);
    once.sample(2000, 20);
    const a = once.draw();
    const twice = makeHarness();
    twice.sample(1000, 10);
    twice.sample(2000, 20);
    twice.sample(2000, 20);
    const b = twice.draw();
    assert.deepEqual(b.trace, a.trace);
});

test('strictly increasing offsets are all kept', () => {
    const h = makeHarness();
    h.sample(1000, 10);
    h.sample(2000, 20);
    h.sample(3000, 30);
    const trace = h.draw().trace;
    assert.equal(trace.length, 3);
});

test('the guard is per car', () => {
    const h = makeHarness();
    h.sample(5000, 50);
    h.sampleCar('2', 1000, 12);
    const view = h.draw();
    assert.equal(view.marker.length, 2);
});

test('after state:reset a range read inside the held window is accepted', () => {
    const h = makeHarness();
    h.sample(9000, 90);
    h.draw();
    h.messageBus.emit('state:reset');
    h.sample(100, 5);
    h.sample(200, 6);
    const view = h.draw();
    assert.equal(view.trace.length, 2);
});
