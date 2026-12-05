

import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const here = dirname(fileURLToPath(import.meta.url));
const require = createRequire(import.meta.url);
const { computeMoves, swapUntil, MOVE_MS, GLOW_MS } = require(join(here, '..', 'static', 'js', 'lib', 'position_swap.js'));

test('unchanged index produces no move', () => {
    const prev = [{ key: '1', index: 0, top: 0, left: 0 }, { key: '2', index: 1, top: 20, left: 0 }];
    const next = [{ key: '1', index: 0, top: 0, left: 0 }, { key: '2', index: 1, top: 20, left: 0 }];
    assert.deepEqual(computeMoves(prev, next), []);
});

test('a driver moving to a lower index is a gain (green), positive dy pulls it up', () => {
    const prev = [{ key: '1', index: 0, top: 0, left: 0 }, { key: '2', index: 1, top: 20, left: 0 }];
    const next = [{ key: '2', index: 0, top: 0, left: 0 }, { key: '1', index: 1, top: 20, left: 0 }];
    const moves = computeMoves(prev, next);
    const two = moves.find(m => m.key === '2');
    assert.equal(two.direction, 'gain');
    assert.equal(two.dy, 20);
    const one = moves.find(m => m.key === '1');
    assert.equal(one.direction, 'lose');
    assert.equal(one.dy, -20);
});

test('horizontal axis: dx reflects left-position delta, not dy', () => {
    const prev = [{ key: 'a', index: 0, top: 0, left: 0 }, { key: 'b', index: 1, top: 0, left: 100 }];
    const next = [{ key: 'b', index: 0, top: 0, left: 0 }, { key: 'a', index: 1, top: 0, left: 100 }];
    const moves = computeMoves(prev, next);
    const b = moves.find(m => m.key === 'b');
    assert.equal(b.direction, 'gain');
    assert.equal(b.dx, 100);
    const a = moves.find(m => m.key === 'a');
    assert.equal(a.direction, 'lose');
    assert.equal(a.dx, -100);
});

test('a driver appearing for the first time (no prior entry) is skipped, not animated', () => {
    const prev = [{ key: '1', index: 0, top: 0, left: 0 }];
    const next = [{ key: '1', index: 0, top: 0, left: 0 }, { key: '3', index: 1, top: 20, left: 0 }];
    const moves = computeMoves(prev, next);
    assert.equal(moves.length, 0);
});

test('empty inputs produce no moves', () => {
    assert.deepEqual(computeMoves([], []), []);
    assert.deepEqual(computeMoves(undefined, undefined), []);
});

test('exposes the documented timing constants (0.5s move, 1.5s total glow)', () => {
    assert.equal(MOVE_MS, 500);
    assert.equal(GLOW_MS, 1500);
});

test('swapUntil: no moves means no deferral window', () => {
    const prev = [{ key: '1', index: 0, top: 0, left: 0 }, { key: '2', index: 1, top: 20, left: 0 }];
    const next = [{ key: '1', index: 0, top: 0, left: 0 }, { key: '2', index: 1, top: 20, left: 0 }];
    const moves = computeMoves(prev, next);
    assert.equal(swapUntil(moves, 800, 1_000), 0);
});

test('swapUntil: a reorder holds the deferral window open for the full move duration', () => {
    const prev = [{ key: '1', index: 0, top: 0, left: 0 }, { key: '2', index: 1, top: 20, left: 0 }];
    const next = [{ key: '2', index: 0, top: 0, left: 0 }, { key: '1', index: 1, top: 20, left: 0 }];
    const moves = computeMoves(prev, next);
    assert.equal(swapUntil(moves, 800, 1_000), 1_800);
});
