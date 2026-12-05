import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const here = dirname(fileURLToPath(import.meta.url));
const src = readFileSync(join(here, '..', 'static', 'js', 'components', 'tiles', 'track_map.js'), 'utf8');
const css = readFileSync(join(here, '..', 'static', 'css', 'components', 'tiles', 'track_map.css'), 'utf8');

const flashBlock = src.slice(src.indexOf('let _flashGen = 0;'), src.indexOf('\n    const POS_LAG_MS'));
const statusBlock = src.slice(src.indexOf('const FLASH_COLOUR'), src.indexOf('function handleYellowFlag'));
const resetStart = src.indexOf("messageBus.on('state:reset'");
const resetBlock = src.slice(resetStart, src.indexOf('\n    });', resetStart) + 8)
    .replace("messageBus.on('state:reset', () => {", 'function onReset() {')
    .replace(/\n    \}\);$/, '\n    }');

const rootBlock = css.match(/:root\s*\{([^}]*)\}/)[1];
const cssVars = {};
for (const m of rootBlock.matchAll(/(--[\w-]+):\s*([^;]+);/g)) cssVars[m[1]] = m[2].trim();

function makeSeekHarness() {
    const classes = new Set();
    const props = {};
    const group = {
        classList: {
            add: (c) => classes.add(c),
            remove: (...cs) => cs.forEach((c) => classes.delete(c)),
            contains: (c) => classes.has(c),
        },
        style: { setProperty: (k, v) => { props[k] = v; }, getPropertyValue: (k) => props[k] || '' },
    };
    const timers = [];
    const setTimeout = (fn, ms) => { timers.push({ fn, ms }); return timers.length; };
    const cssPx = (name, fallback) => {
        const v = parseFloat(cssVars[name]);
        return Number.isFinite(v) ? v : fallback;
    };
    const state = {
        trackSvg: { querySelector: (sel) => (sel === 'g.track' ? group : null), querySelectorAll: () => [] },
        lastFlashColour: null,
        carMarkersGroup: null,
        driverStatus: {},
    };
    const posBuf = {};
    const _mini = { sm: {} };
    const messageBus = { restoring: false };
    const fn = new Function('state', 'cssPx', 'setTimeout', 'posBuf', '_mini', 'messageBus',
        flashBlock + '\n' + statusBlock + '\n' + resetBlock + '\nreturn { handleTrackStatus, onReset };');
    const { handleTrackStatus, onReset } = fn(state, cssPx, setTimeout, posBuf, _mini, messageBus);
    const drain = () => { while (timers.length) timers.shift().fn(); };
    const seek = (status) => {
        messageBus.restoring = true;
        onReset();
        if (status) handleTrackStatus({ status });
        messageBus.restoring = false;
    };
    return { group, timers, handleTrackStatus, drain, seek };
}

for (const [status, colour] of [['vsc', 'var(--flag-yellow)'], ['sc', 'var(--flag-yellow)'], ['red', 'var(--flag-red)']]) {
    test(`${status} still held after a seek shows solid immediately`, () => {
        const h = makeSeekHarness();
        h.handleTrackStatus({ status });
        h.drain();
        h.seek(status);
        assert.equal(h.group.classList.contains('flag-solid'), true);
        assert.equal(h.group.classList.contains('flag-blink'), false);
        assert.equal(h.group.style.getPropertyValue('--flag-color'), colour);
        assert.equal(h.timers.length, 0);
    });

    test(`${status} restored by a seek from a calm state shows solid with no blink`, () => {
        const h = makeSeekHarness();
        h.seek(status);
        assert.equal(h.group.classList.contains('flag-solid'), true);
        assert.equal(h.group.classList.contains('flag-blink'), false);
    });
}

test('green does not stick after a seek', () => {
    const h = makeSeekHarness();
    h.handleTrackStatus({ status: 'green' });
    h.seek('green');
    h.drain();
    assert.equal(h.group.classList.contains('flag-solid'), false);
    assert.equal(h.group.classList.contains('flag-blink'), false);
});

test('seeking from vsc to a green restore clears the yellow', () => {
    const h = makeSeekHarness();
    h.handleTrackStatus({ status: 'vsc' });
    h.drain();
    h.seek('green');
    h.drain();
    assert.equal(h.group.classList.contains('flag-solid'), false);
});

test('a live change after a seek still blinks', () => {
    const h = makeSeekHarness();
    h.seek('vsc');
    h.handleTrackStatus({ status: 'red' });
    assert.equal(h.group.classList.contains('flag-blink'), true);
});
