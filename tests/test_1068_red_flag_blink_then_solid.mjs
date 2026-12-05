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

const rootBlock = css.match(/:root\s*\{([^}]*)\}/)[1];
const cssVars = {};
for (const m of rootBlock.matchAll(/(--[\w-]+):\s*([^;]+);/g)) cssVars[m[1]] = m[2].trim();

function fakeGroup() {
    const classes = new Set();
    const props = {};
    return {
        classList: {
            add: (c) => classes.add(c),
            remove: (...cs) => cs.forEach((c) => classes.delete(c)),
            contains: (c) => classes.has(c),
        },
        style: { setProperty: (k, v) => { props[k] = v; }, getPropertyValue: (k) => props[k] || '' },
    };
}

export function makeHarness() {
    const group = fakeGroup();
    const timers = [];
    const fakeSetTimeout = (fn, ms) => { timers.push({ fn, ms }); return timers.length; };
    const cssPx = (name, fallback) => {
        const v = parseFloat(cssVars[name]);
        return Number.isFinite(v) ? v : fallback;
    };
    const state = { trackSvg: { querySelector: (sel) => (sel === 'g.track' ? group : null) }, lastFlashColour: null };
    const fn = new Function('state', 'cssPx', 'setTimeout', 'messageBus',
        flashBlock + '\n' + statusBlock + '\nreturn handleTrackStatus;');
    const handleTrackStatus = fn(state, cssPx, fakeSetTimeout, { restoring: false });
    const run = () => { const t = timers.shift(); t.fn(); return t.ms; };
    return { group, timers, handleTrackStatus, run };
}

test('red flag starts blinking with glow and the red colour variable', () => {
    const h = makeHarness();
    h.handleTrackStatus({ status: 'red' });
    assert.equal(h.group.classList.contains('flag-blink'), true);
    assert.equal(h.group.classList.contains('flag-solid'), false);
    assert.equal(h.group.style.getPropertyValue('--flag-color'), 'var(--flag-red)');
});

test('red flag blinks the configured number of times then goes solid and stays', () => {
    const h = makeHarness();
    h.handleTrackStatus({ status: 'red' });
    const count = parseFloat(cssVars['--flag-blink-count']);
    const ms = parseFloat(cssVars['--flag-blink-ms']);
    let blinksOn = 1;
    while (!h.group.classList.contains('flag-solid')) {
        assert.ok(h.timers.length > 0, 'timers ran out before going solid');
        const waited = h.run();
        assert.equal(waited, ms);
        if (h.group.classList.contains('flag-blink')) blinksOn++;
    }
    assert.equal(blinksOn, count);
    assert.equal(h.group.classList.contains('flag-blink'), false, 'solid state must drop the blink class');
    assert.equal(h.timers.length, 0, 'solid must hold with nothing left scheduled');
});

test('leaving red clears both the blink and the solid class', () => {
    const h = makeHarness();
    h.handleTrackStatus({ status: 'red' });
    while (h.timers.length) h.run();
    assert.equal(h.group.classList.contains('flag-solid'), true);
    h.handleTrackStatus({ status: 'green' });
    assert.equal(h.group.classList.contains('flag-solid'), false);
});

test('a stale timer from a previous red flag cannot re-apply solid after a status change', () => {
    const h = makeHarness();
    h.handleTrackStatus({ status: 'red' });
    const stale = h.timers.slice();
    h.handleTrackStatus({ status: 'green' });
    stale.forEach((t) => t.fn());
    assert.equal(h.group.classList.contains('flag-solid'), false);
});

test('css exposes the flag tunables at the top of the file and a solid rule without the blink glow', () => {
    assert.ok(css.indexOf(':root') < css.indexOf('.loading-message'), 'tunable block must lead the file');
    for (const v of ['--flag-red', '--flag-blink-ms', '--flag-blink-count', '--flag-glow-px', '--flag-glow-opacity', '--flag-solid-glow-px']) {
        assert.ok(v in cssVars, `${v} missing from the top :root block`);
    }
    const solid = css.match(/g\.track\.flag-solid \.track-outline\s*\{([^}]*)\}/);
    assert.ok(solid, 'expected a g.track.flag-solid .track-outline rule');
    assert.match(solid[1], /--flag-solid-glow-px/);
    assert.doesNotMatch(solid[1], /--flag-glow-px/);
});

test('the mini-map copies the solid class from the main map', () => {
    const body = src.slice(src.indexOf('function syncMiniFlags'), src.indexOf('let _flashGen'));
    assert.match(body, /toggle\('flag-solid'/);
});
