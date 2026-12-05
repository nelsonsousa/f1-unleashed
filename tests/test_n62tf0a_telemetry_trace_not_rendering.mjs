import { test } from 'node:test';
import assert from 'node:assert/strict';
import { loadComponent } from './helpers/f1_globals.mjs';

const SRC_PATH = 'static/js/components/tiles/telemetry.js';

const PLOT_LEFT = 45, PLOT_RIGHT = 10, PLOT_TOP = 10, PLOT_BOTTOM = 4;
const SCROLLER_W = 400, SCROLLER_H = 300;
const PLOT_W = SCROLLER_W - PLOT_LEFT - PLOT_RIGHT;
const PLOT_H = SCROLLER_H - PLOT_TOP - PLOT_BOTTOM;

function makeFakeCtx(tracePoints) {
    let clipDepth = 0;
    const noop = () => {};
    return {
        setTransform: noop, clearRect: noop, beginPath: noop, rect: noop,
        arc: noop, fill: noop, fillRect: noop, fillText: noop, setLineDash: noop,
        strokeStyle: '', fillStyle: '', lineWidth: 0, lineJoin: '', lineCap: '',
        textAlign: '', textBaseline: '', font: '',
        save() { clipDepth++; },
        restore() { clipDepth = Math.max(0, clipDepth - 1); },
        clip() { this._clipped = true; },
        stroke: noop,
        moveTo(x, y) { if (this._clipped) tracePoints.push({ x, y }); },
        lineTo(x, y) { if (this._clipped) tracePoints.push({ x, y }); },
    };
}

function makeFakeCanvas(ctx) {
    const scroller = { clientWidth: SCROLLER_W, clientHeight: SCROLLER_H };
    const wrapper = { parentElement: scroller };
    return {
        parentElement: wrapper,
        style: {},
        width: 0, height: 0,
        addEventListener() {},
        getContext: () => ctx,
    };
}

function makeFakeDocument(canvas) {
    const listeners = {};
    const fakeTile = { classList: { add() {}, remove() {}, toggle() {} } };
    return {
        getElementById: (id) => {
            if (id === 'telemetryCanvas') return canvas;
            if (id === 'telemetryTile') return fakeTile;
            return null;
        },
        querySelectorAll(sel) {
            if (sel === '#telemetryViewToggle .tile-btn') {
                if (!listeners.viewToggleBtn) {
                    listeners.viewToggleBtn = { dataset: { view: 'telemetry' }, _click: null,
                        classList: { add() {}, remove() {}, toggle() {} },
                        addEventListener(type, cb) { if (type === 'click') this._click = cb; } };
                }
                return [listeners.viewToggleBtn];
            }
            return [];
        },
        addEventListener(type, cb) { if (type === 'DOMContentLoaded') cb(); },
        createElement: () => ({ style: {}, className: '', appendChild() {} }),
        body: { appendChild() {} },
        _listeners: listeners,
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
            for (const p of prefixListeners) {
                if (topic.startsWith(p.prefix)) p.cb(topic, data, offset_ms);
            }
        },
        send() {},
    };
}

function makeRaf() {
    let queue = [];
    const requestAnimationFrame = (cb) => { queue.push(cb); return queue.length; };
    const flushOnce = () => { const q = queue; queue = []; q.forEach((cb) => cb()); };
    return { requestAnimationFrame, flushOnce };
}

function makeHarness(sessionType) {
    const tracePoints = [];
    const ctx = makeFakeCtx(tracePoints);
    const canvas = makeFakeCanvas(ctx);
    const fakeDocument = makeFakeDocument(canvas);
    const messageBus = makeFakeMessageBus();
    const { requestAnimationFrame, flushOnce } = makeRaf();
    const fakeWindow = {
        SESSION_CONFIG: { sessionType }, devicePixelRatio: 1,
        addEventListener() {},
    };
    const TEAM_COLORS = {};
    const DEFAULT_CAR_COLOR = '#888888';
    loadComponent(SRC_PATH, {
        window: fakeWindow, document: fakeDocument, messageBus, TEAM_COLORS, DEFAULT_CAR_COLOR, requestAnimationFrame,
    }, { expose: false });

    return { messageBus, flushOnce, tracePoints, fakeDocument, fakeWindow };
}

test('a completed-lap trace, as the live pipeline now emits it, paints at least one point inside the visible plot', () => {
    const { messageBus, flushOnce, tracePoints, fakeDocument, fakeWindow } = makeHarness('practice');

    messageBus.emit('driverList', { 44: { tla: 'HAM', teamColour: '00A19C', teamName: 'Mercedes' } });

    const viewBtn = fakeDocument._listeners.viewToggleBtn;
    assert.ok(viewBtn && viewBtn._click, 'view toggle button was not wired by init()');
    viewBtn._click();

    assert.ok(typeof fakeWindow.F1Unleashed.dev.telemetryToggleLap === 'function', 'toggleLap was not exposed on the namespace');
    fakeWindow.F1Unleashed.dev.telemetryToggleLap('44', 1);
    flushOnce();

    const unifiedShapeSamples = [];
    for (let i = 0; i <= 100; i += 5) {
        const offsetMs = 30000 + i * 40;
        unifiedShapeSamples.push([offsetMs, 1, 0, 0, i, 200 + i, 10000, 4, 80, 0, 0, 0, 0]);
    }
    messageBus.emit('telemetryLap:44:1', unifiedShapeSamples, 30000);
    flushOnce();

    const inPlot = tracePoints.filter(
        (p) => p.x >= PLOT_LEFT && p.x <= PLOT_LEFT + PLOT_W &&
               p.y >= PLOT_TOP && p.y <= PLOT_TOP + PLOT_H
    );
    assert.ok(
        tracePoints.length > 0,
        'no trace draw calls were made at all for the selected completed lap'
    );
    assert.ok(
        inPlot.length > 0,
        `completed-lap trace drew ${tracePoints.length} point(s) but NONE fell inside the ` +
        `visible plot rectangle [${PLOT_LEFT}, ${PLOT_LEFT + PLOT_W}] x ` +
        `[${PLOT_TOP}, ${PLOT_TOP + PLOT_H}] — sample x=${JSON.stringify(tracePoints[0])} — ` +
        'this is the n62tfN0a missing-trace bug (x computed from offsetMs, not dp)'
    );
});
