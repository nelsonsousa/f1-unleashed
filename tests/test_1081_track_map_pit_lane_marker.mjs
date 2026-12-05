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
    const row = (car, t, data) => messageBus.emit(`livePosition:${car}`, data, t);
    const status = (car, s) => messageBus.emit(`driverStatus:${car}`, s, 0);
    const buffer = (car) => win.F1Unleashed.tiles.trackMap.positionBuffers[car] || [];
    const holds = (car, value) => buffer(car).some((s) => Object.values(s).includes(value));
    return { row, status, buffer, holds };
}

test('AC4 a row with null dp and numeric mdp keeps a buffered position carrying the mdp', () => {
    const m = makeMap();
    m.row('62', 1000, { valid: true, x: 10, y: 20, dp: null, mdp: 7.2 });
    assert.equal(m.buffer('62').length, 1);
    assert.ok(m.holds('62', 7.2), 'the mdp value is not the buffered position');
});

test('AC4 the marker moves: later null-dp rows with new mdp values are buffered in order', () => {
    const m = makeMap();
    m.row('62', 1000, { valid: true, x: 10, y: 20, dp: null, mdp: 7.2 });
    m.row('62', 1250, { valid: true, x: 12, y: 22, dp: null, mdp: 7.9 });
    m.row('62', 1500, { valid: true, x: 14, y: 24, dp: null, mdp: 8.6 });
    assert.deepEqual(m.buffer('62').map((s) => s.t), [1000, 1250, 1500]);
    assert.ok(m.holds('62', 7.9) && m.holds('62', 8.6));
});

test('AC4 a row with a numeric dp still buffers that dp', () => {
    const m = makeMap();
    m.row('62', 1000, { valid: true, x: 10, y: 20, dp: 41.5, mdp: 41.5 });
    assert.equal(m.buffer('62').length, 1);
    assert.ok(m.holds('62', 41.5));
});

test('AC4 a legacy row with dp and no mdp key still buffers', () => {
    const m = makeMap();
    m.row('62', 1000, { valid: true, x: 10, y: 20, dp: 41.5 });
    assert.equal(m.buffer('62').length, 1);
});

test('AC4 a row with neither dp nor mdp removes the buffered position', () => {
    const m = makeMap();
    m.row('62', 1000, { valid: true, x: 10, y: 20, dp: null, mdp: 7.2 });
    m.row('62', 1250, { valid: true, x: 10, y: 20, dp: null, mdp: null });
    assert.equal(m.buffer('62').length, 0);
});

test('AC4 a row with valid false removes the buffer even when mdp is numeric', () => {
    const m = makeMap();
    m.row('62', 1000, { valid: true, x: 10, y: 20, dp: null, mdp: 7.2 });
    m.row('62', 1250, { valid: false, x: null, y: null, dp: null, mdp: 7.2 });
    assert.equal(m.buffer('62').length, 0);
});

test('AC4 a non-finite or non-numeric mdp with null dp removes the buffer', () => {
    for (const bad of [NaN, Infinity, '7.2', undefined]) {
        const m = makeMap();
        m.row('62', 1000, { valid: true, x: 10, y: 20, dp: null, mdp: 7.2 });
        m.row('62', 1250, { valid: true, x: 10, y: 20, dp: null, mdp: bad });
        assert.equal(m.buffer('62').length, 0, String(bad));
    }
});

test('AC4 STOP and RET still clear the buffer of a car that had an mdp-only position', () => {
    for (const s of ['STOP', 'RET']) {
        const m = makeMap();
        m.row('62', 1000, { valid: true, x: 10, y: 20, dp: null, mdp: 7.2 });
        assert.equal(m.buffer('62').length, 1);
        m.status('62', s);
        assert.equal(m.buffer('62').length, 0, s);
    }
});

test('AC4 a PIT status does not clear an mdp-only position', () => {
    const m = makeMap();
    m.status('62', 'PIT');
    m.row('62', 1000, { valid: true, x: 10, y: 20, dp: null, mdp: 7.2 });
    assert.equal(m.buffer('62').length, 1);
});
