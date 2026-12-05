import { test } from 'node:test';
import assert from 'node:assert/strict';
import { makeHarness } from './test_1068_red_flag_blink_then_solid.mjs';

for (const status of ['sc', 'vsc']) {
    test(`${status} blinks the outline yellow with glow first`, () => {
        const h = makeHarness();
        h.handleTrackStatus({ status });
        assert.equal(h.group.classList.contains('flag-blink'), true);
        assert.equal(h.group.classList.contains('flag-solid'), false);
        assert.equal(h.group.style.getPropertyValue('--flag-color'), 'var(--flag-yellow)');
    });

    test(`${status} goes solid yellow after the blinks and holds`, () => {
        const h = makeHarness();
        h.handleTrackStatus({ status });
        while (h.timers.length) h.run();
        assert.equal(h.group.classList.contains('flag-solid'), true);
        assert.equal(h.group.classList.contains('flag-blink'), false);
        assert.equal(h.group.style.getPropertyValue('--flag-color'), 'var(--flag-yellow)');
    });

    test(`${status} ending clears the solid yellow`, () => {
        const h = makeHarness();
        h.handleTrackStatus({ status });
        while (h.timers.length) h.run();
        h.handleTrackStatus({ status: 'green' });
        assert.equal(h.group.classList.contains('flag-solid'), false);
        assert.equal(h.group.style.getPropertyValue('--flag-color'), '#00ff00');
    });
}

test('moving from sc to vsc stays solid and does not restart the blink', () => {
    const h = makeHarness();
    h.handleTrackStatus({ status: 'sc' });
    while (h.timers.length) h.run();
    h.handleTrackStatus({ status: 'vsc' });
    assert.equal(h.group.classList.contains('flag-solid'), true);
    assert.equal(h.group.classList.contains('flag-blink'), false);
});
