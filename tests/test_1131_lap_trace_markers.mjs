import { test } from 'node:test';
import assert from 'node:assert/strict';
import { loadComponent } from './helpers/f1_globals.mjs';

function makeHarness() {
    let markers = 0;
    let traces = 0;
    const noop = () => {};
    let clipped = false;
    const ctx = {
        setTransform: noop, rect: noop, fill: noop, fillRect: noop, fillText: noop, setLineDash: noop,
        strokeRect: noop, beginPath: noop, moveTo: noop, lineTo: noop,
        clearRect() { markers = 0; traces = 0; },
        arc(x, y, r) { if (r === 11.25) markers++; },
        stroke() { if (clipped && this.lineWidth === 2.5) traces++; },
        strokeStyle: '', fillStyle: '', lineWidth: 0, lineJoin: '', lineCap: '',
        textAlign: '', textBaseline: '', font: '',
        save() { clipped = false; }, restore() { clipped = false; }, clip() { clipped = true; },
    };
    const canvas = {
        parentElement: { parentElement: { clientWidth: 400, clientHeight: 300 } }, style: {}, width: 0, height: 0,
        addEventListener() {}, getContext: () => ctx,
    };
    const button = (dataset) => ({
        dataset, click: null, classList: { add() {}, remove() {}, toggle() {} },
        addEventListener(type, cb) { if (type === 'click') this.click = cb; },
    });
    const viewBtn = button({ view: 'telemetry' });
    const modes = Object.fromEntries(['live', 'last', 'best', 'selection'].map((m) => [m, button({ mode: m })]));
    const clicks = [];
    const tile = { classList: { add() {}, remove() {}, toggle() {}, contains: () => false } };
    const document = {
        getElementById: (id) => (id === 'telemetryCanvas' ? canvas : id === 'telemetryTile' ? tile : null),
        querySelectorAll: (sel) => {
            if (sel === '#telemetryViewToggle .tile-btn') return [viewBtn];
            if (sel === '.telemetry-mode') return Object.values(modes);
            return [];
        },
        addEventListener(type, cb) {
            if (type === 'DOMContentLoaded') cb();
            if (type === 'click') clicks.push(cb);
        },
        createElement: () => ({ style: {}, className: '', appendChild() {} }),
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
    const window = { SESSION_CONFIG: { sessionType: 'practice' }, devicePixelRatio: 1, addEventListener() {} };
    loadComponent('static/js/components/tiles/telemetry.js', {
        window, document, messageBus, TEAM_COLORS: {}, DEFAULT_CAR_COLOR: '#888',
        requestAnimationFrame: (cb) => queue.push(cb),
    }, { expose: false });
    messageBus.emit('driverList', { 1: { tla: 'AAA', teamColour: '112233', teamName: 'T' } });
    clicks.forEach((h) => h({ target: { closest: () => ({ classList: { contains: () => true } }) } }));
    viewBtn.click();

    const draw = () => {
        const q = queue; queue = []; q.forEach((cb) => cb());
        return { markers, traces };
    };
    const live = (offset, dp) => {
        messageBus.emit('livePosition:1', { offsetMs: offset, x: 0, y: 0, dp, valid: true });
        messageBus.emit('liveTelemetry:1', {
            offsetMs: offset, speed: 200, rpm: 10000, gear: 5, throttle: 50, brake: 0, valid: true,
        }, offset);
    };
    const lap = () => messageBus.emit('telemetryLap:1:3',
        [10, 40, 70].map((dp, i) => [0, 0, 0, dp, 200 + i, 10000, 5, 50, 0]));
    const select = (num, n) => window.F1Unleashed.dev.telemetryToggleLap(num, n);
    return { modes, draw, live, lap, select };
}

for (const mode of ['last', 'best', 'selection']) {
    test(`a ${mode} lap trace has no car marker`, () => {
        const h = makeHarness();
        h.modes[mode].click();
        if (mode === 'selection') h.select('1', 3);
        h.lap();
        const view = h.draw();
        assert.equal(view.traces, 1);
        assert.equal(view.markers, 0);
    });
}

test('the live trace keeps its car marker', () => {
    const h = makeHarness();
    h.live(1000, 10);
    h.live(2000, 20);
    const view = h.draw();
    assert.equal(view.traces, 1);
    assert.equal(view.markers, 1);
});
