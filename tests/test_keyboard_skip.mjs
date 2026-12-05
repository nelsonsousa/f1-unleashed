import { test } from 'node:test';
import assert from 'node:assert/strict';
import { loadComponent } from './helpers/f1_globals.mjs';

function harness(currentOffset = 100) {
    const seeks = [];
    const sent = [];
    let handler = null;
    const document = {
        addEventListener: (type, fn) => { if (type === 'keydown') handler = fn; },
        getElementById: () => null,
    };
    const window = {};
    const base = loadComponent('static/js/base.js', { document, window, fetch: async () => { throw new Error('no network'); } });
    window.F1Unleashed.messageBus.send = (m) => sent.push(m);
    window.F1Unleashed.messageBus.getCurrentOffset = () => currentOffset;
    base.seekToOffset = (o) => seeks.push(o);
    base.togglePlayPause = () => {};
    const press = (key, mods = {}) => {
        let prevented = false;
        handler({ key, target: { tagName: 'BODY' }, preventDefault: () => { prevented = true; }, ...mods });
        return prevented;
    };
    return { press, seeks, sent };
}

test('plus skips forward 1s', () => {
    const h = harness(100);
    h.press('+');
    assert.deepEqual(h.seeks, [101]);
});

test('equals skips forward 1s', () => {
    const h = harness(100);
    h.press('=');
    assert.deepEqual(h.seeks, [101]);
});

test('ArrowLeft / ArrowRight still skip 10s', () => {
    const h = harness(100);
    h.press('ArrowLeft');
    h.press('ArrowRight');
    assert.deepEqual(h.seeks, [90, 110]);
});

test('Shift+ArrowLeft skips back 60s', () => {
    const h = harness(100);
    assert.equal(h.press('ArrowLeft', { shiftKey: true }), true);
    assert.deepEqual(h.seeks, [40]);
});

test('Shift+ArrowRight skips forward 60s', () => {
    const h = harness(100);
    assert.equal(h.press('ArrowRight', { shiftKey: true }), true);
    assert.deepEqual(h.seeks, [160]);
});

test('Shift+ArrowLeft clamps at 0', () => {
    const h = harness(20);
    h.press('ArrowLeft', { shiftKey: true });
    assert.deepEqual(h.seeks, [0]);
});

test('minus still pauses then plays', () => {
    const h = harness(100);
    h.press('-');
    assert.deepEqual(h.sent, [{ cmd: 'pause' }]);
    assert.deepEqual(h.seeks, []);
});
