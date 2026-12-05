import { test } from 'node:test';
import assert from 'node:assert/strict';
import { loadComponent } from './helpers/f1_globals.mjs';

function fakeElement() {
    const target = {
        classList: { add() {}, remove() {}, toggle() {}, contains: () => false },
        style: { setProperty() {} },
        dataset: {},
        getAttribute: () => null,
        setAttribute() {},
        querySelector: () => null,
        querySelectorAll: () => [],
        appendChild() {},
        addEventListener() {},
        closest: () => null,
        innerHTML: '',
    };
    return new Proxy(target, { get: (t, k) => (k in t ? t[k] : () => fakeElement()) });
}

function makeMap() {
    const handlers = {};
    const prefixes = [];
    const messageBus = {
        on: (t, fn) => {
            if (t.endsWith(':')) prefixes.push({ prefix: t, fn });
            else (handlers[t] ||= []).push(fn);
        },
        emit: (t, data, offset) => {
            (handlers[t] || []).forEach((fn) => fn(data, offset));
            prefixes.forEach((p) => { if (t.startsWith(p.prefix)) p.fn(t, data, offset); });
        },
    };
    const win = {};
    loadComponent('static/js/components/tiles/track_map.js', {
        messageBus,
        window: win,
        document: {
            getElementById: () => fakeElement(),
            createElement: () => fakeElement(),
            createElementNS: () => fakeElement(),
            addEventListener() {},
        },
        console: { warn() {}, log() {}, error() {} },
        fetch: async () => ({ ok: false, status: 500 }),
        DOMParser: class {},
        ResizeObserver: class { observe() {} disconnect() {} },
    }, { expose: false });
    const row = (car, t, x = t, y = 0) => messageBus.emit(`livePosition:${car}`, { x, y, dp: 0.5 }, t);
    const samples = (car) => win.F1Unleashed.tiles.trackMap.positionBuffers[car] || [];
    const times = (car) => samples(car).map((s) => s.t);
    return { messageBus, row, times, samples };
}

test('AC-9b a late batch after later rows leaves the position buffer unchanged', () => {
    const m = makeMap();
    m.row('44', 1000);
    m.row('44', 2000);
    for (let t = 100; t <= 900; t += 100) m.row('44', t);
    assert.deepEqual(m.times('44'), [1000, 2000]);
});

test('AC-9b the same offset fed twice adds one sample', () => {
    const m = makeMap();
    m.row('44', 1000);
    m.row('44', 2000, 7, 8);
    m.row('44', 2000, 9, 9);
    assert.deepEqual(m.times('44'), [1000, 2000]);
    assert.equal(m.times('44').length, 2);
});

test('AC-9b boundary: one millisecond past the newest is kept, one before is dropped', () => {
    const m = makeMap();
    m.row('44', 2000);
    m.row('44', 1999);
    assert.deepEqual(m.times('44'), [2000]);
    m.row('44', 2001);
    assert.deepEqual(m.times('44'), [2000, 2001]);
});

test('AC-9b the first row is kept even at offset 0, and 0 after it is dropped', () => {
    const m = makeMap();
    m.row('44', 0);
    m.row('44', 0);
    assert.deepEqual(m.times('44'), [0]);
});

test('AC-9b the guard is per car: an older offset for another car is kept', () => {
    const m = makeMap();
    m.row('44', 2000);
    m.row('1', 1500);
    m.row('1', 1400);
    assert.deepEqual(m.times('44'), [2000]);
    assert.deepEqual(m.times('1'), [1500]);
});

test('AC-9b a kept sample carries the row values', () => {
    const m = makeMap();
    m.row('44', 1000, 11, 22);
    assert.deepEqual(m.samples('44'), [{ t: 1000, x: 11, y: 22, dp: 0.5 }]);
});

test('AC-9b invalid rows are ignored: no data, non-object data, null offset, no car number', () => {
    const m = makeMap();
    m.messageBus.emit('livePosition:44', null, 1000);
    m.messageBus.emit('livePosition:44', 'x', 1000);
    m.messageBus.emit('livePosition:44', { x: 1, y: 1 }, null);
    m.messageBus.emit('livePosition:44', { x: 1, y: 1 }, undefined);
    m.messageBus.emit('livePosition:', { x: 1, y: 1 }, 1000);
    assert.deepEqual(m.times('44'), []);
    assert.deepEqual(m.times(''), []);
});

test('AC-9b after state:reset an earlier offset is accepted again', () => {
    const m = makeMap();
    m.row('44', 2000);
    m.messageBus.emit('state:reset');
    m.row('44', 100);
    assert.deepEqual(m.times('44'), [100]);
});
