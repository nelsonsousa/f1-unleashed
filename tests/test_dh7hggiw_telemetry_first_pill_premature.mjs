import { test } from 'node:test';
import assert from 'node:assert/strict';
import { loadComponent } from './helpers/f1_globals.mjs';

function makeFakeContainer() {
    return {
        _html: '',
        get innerHTML() { return this._html; },
        set innerHTML(v) { this._html = v; },
        scrollLeft: 0,
        querySelectorAll() { return []; },
    };
}

function makeFakeDocument(container) {
    return {
        getElementById: (id) => (id === 'telemetryDriverSelector' ? container : null),
        createElement: () => ({ style: {}, className: '', appendChild() {} }),
        addEventListener() {},
        body: { appendChild() {} },
    };
}

function makeFakeMessageBus() {
    const listeners = {};
    const prefixListeners = [];
    return {
        restoring: false,
        clockTime: null,
        startTime: null,
        on(topic, cb) {
            if (topic.endsWith(':')) { prefixListeners.push({ prefix: topic, cb }); return; }
            (listeners[topic] || (listeners[topic] = [])).push(cb);
        },
        emit(topic, data, offset_ms) {
            if (listeners[topic]) listeners[topic].forEach((cb) => cb(data, offset_ms));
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
    const container = makeFakeContainer();
    const fakeDocument = makeFakeDocument(container);
    const messageBus = makeFakeMessageBus();
    const { requestAnimationFrame, flushOnce } = makeRaf();
    const fakeWindow = { SESSION_CONFIG: { sessionType }, devicePixelRatio: 1 };
    const TEAM_COLORS = {};
    const DEFAULT_CAR_COLOR = '#888888';
    loadComponent('static/js/components/tiles/telemetry.js', {
        window: fakeWindow, document: fakeDocument, messageBus, TEAM_COLORS, DEFAULT_CAR_COLOR, requestAnimationFrame,
    }, { expose: false });
    const emit = (topic, data, offset_ms) => { messageBus.emit(topic, data, offset_ms); flushOnce(); };
    return { emit, container };
}

function lap1PillState(html) {
    if (/telemetry-lap-pill[^"]*"\s+data-driver="44"\s+data-lap="1"/.test(html)) return 'pill';
    if (/telemetry-lap-empty" style="grid-column:2"/.test(html)) return 'empty';
    return 'absent';
}

test('the first pill does NOT render the instant the driver goes out on track (out-lap just started, not yet committed)', () => {
    const { emit, container } = makeHarness('practice');
    emit('driverList', { 44: { tla: 'HAM', teamColour: '00A19C', teamName: 'Mercedes' } });
    emit('driverLaps:44', { currentLap: 1, lastLap: null, bestLap: null });
    emit('driverLapClassification:44', { lap: 1, trackPct: 0.0, type: 'OUT' });

    assert.equal(
        lap1PillState(container.innerHTML), 'empty',
        'lap 1 pill rendered before the out-lap committed (no lap time, no on-disk telemetry)'
    );
});

test('the first pill DOES render once the out-lap actually commits (on-disk telemetry arrives)', () => {
    const { emit, container } = makeHarness('practice');
    emit('driverList', { 44: { tla: 'HAM', teamColour: '00A19C', teamName: 'Mercedes' } });
    emit('driverLaps:44', { currentLap: 1, lastLap: null, bestLap: null });
    emit('driverLapClassification:44', { lap: 1, trackPct: 0.0, type: 'OUT' });
    emit('telemetryAvailable', { 44: [1] });

    assert.equal(
        lap1PillState(container.innerHTML), 'pill',
        'lap 1 pill must render once its telemetry is committed, same as every later pill'
    );
});

test('pill count is unaffected: two committed laps plus one in-progress lap render exactly two pills', () => {
    const { emit, container } = makeHarness('practice');
    emit('driverList', { 44: { tla: 'HAM', teamColour: '00A19C', teamName: 'Mercedes' } });
    emit('driverLaps:44', { currentLap: 1, lastLap: null, bestLap: null });
    emit('driverLapClassification:44', { lap: 1, trackPct: 0.0, type: 'OUT' });
    emit('telemetryAvailable', { 44: [1] });
    emit('driverLaps:44', { currentLap: 2, lastLap: { lap: 1, time: '1:32.456' }, bestLap: null });
    emit('driverLapClassification:44', { lap: 2, trackPct: 0.0, type: 'PUSH' });
    emit('telemetryAvailable', { 44: [1, 2] });
    emit('driverLaps:44', { currentLap: 3, lastLap: { lap: 2, time: '1:31.111' }, bestLap: null });
    emit('driverLapClassification:44', { lap: 3, trackPct: 0.0, type: 'PUSH' });

    const pillCount = (container.innerHTML.match(/telemetry-lap-pill/g) || []).length;
    assert.equal(pillCount, 2, 'expected exactly 2 selectable pills (laps 1 and 2); lap 3 is still in progress');
});
