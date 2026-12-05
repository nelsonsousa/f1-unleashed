import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const here = dirname(fileURLToPath(import.meta.url));
const fullSrc = readFileSync(join(here, '..', 'static', 'js', 'components', 'tiles', 'track_map.js'), 'utf8');

const startMarker = 'let _flashGen = 0;';
const endMarker = '\n    const POS_LAG_MS';
const startIdx = fullSrc.indexOf(startMarker);
const endIdx = fullSrc.indexOf(endMarker);
assert.ok(startIdx !== -1, 'expected to find the _flashGen block start marker in track_map.js');
assert.ok(endIdx !== -1, 'expected to find the block end marker (start of Handlers section) in track_map.js');
const block = fullSrc.slice(startIdx, endIdx);

function fakeEl() {
    const classes = new Set();
    const props = {};
    return {
        classList: {
            add: (c) => classes.add(c),
            remove: (...cs) => cs.forEach((c) => classes.delete(c)),
            contains: (c) => classes.has(c),
        },
        style: {
            setProperty: (k, v) => { props[k] = v; },
            getPropertyValue: (k) => props[k] || '',
        },
    };
}

function makeHarness() {
    const outline = fakeEl();
    const sectors = fakeEl();
    const trackSvg = {
        querySelector: (sel) => (sel === 'g.track' ? outline : sel === '#track-sectors' ? sectors : null),
    };
    const fn = new Function(
        'state',
        block + '\nreturn { clearTrackColour, flashTrack };'
    );
    const harness = fn({ trackSvg });
    return { ...harness, outline, sectors };
}

test('flashTrack (solid hold, no pulses) colours the outline but not the marshal sectors', () => {
    const { flashTrack, outline, sectors } = makeHarness();
    flashTrack('#e10600', 0, 500, 500, true);
    assert.equal(outline.classList.contains('flag-solid'), true, 'track outline must be flagged');
    assert.equal(outline.style.getPropertyValue('--flag-color'), '#e10600');
    assert.equal(sectors.classList.contains('flag-blink'), false,
        'marshal-sector group (#track-sectors) must NOT be recoloured by track-status flags (WB-27)');
});

test('clearTrackColour only clears the outline, and never touched the sectors in the first place', () => {
    const { clearTrackColour, flashTrack, outline, sectors } = makeHarness();
    flashTrack('#ffd700', 0, 500, 500, true);
    assert.equal(outline.classList.contains('flag-solid'), true);
    clearTrackColour();
    assert.equal(outline.classList.contains('flag-solid'), false, 'clearTrackColour must clear the outline');
    assert.equal(sectors.classList.contains('flag-blink'), false, 'sectors must remain unflagged throughout');
});
