import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const here = dirname(fileURLToPath(import.meta.url));
const fullSrc = readFileSync(join(here, '..', 'static', 'js', 'components', 'tiles', 'track_map.js'), 'utf8');
const css = readFileSync(join(here, '..', 'static', 'css', 'components', 'tiles', 'track_map.css'), 'utf8');

const startMarker = 'function handleYellowFlag(data) {';
const startIdx = fullSrc.indexOf(startMarker);
assert.ok(startIdx !== -1, 'expected to find handleYellowFlag() in track_map.js');
const endMarker = '\n    }\n';
const endIdx = fullSrc.indexOf(endMarker, startIdx);
assert.ok(endIdx !== -1, 'expected to find the closing brace of handleYellowFlag()');
const block = fullSrc.slice(startIdx, endIdx + endMarker.length - 1);

function fakePath(sector, kind) {
    const classes = new Set([kind]);
    return {
        sector,
        kind,
        getAttribute: (name) => (name === 'data-sector' ? 'sector-' + sector : null),
        classList: {
            add: (c) => classes.add(c),
            remove: (c) => classes.delete(c),
            contains: (c) => classes.has(c),
            toggle: (c, on) => { if (on) classes.add(c); else classes.delete(c); },
        },
    };
}

function makeFakeTrackSvg(paths) {
    return {
        querySelectorAll(sel) {
            assert.equal(sel, '.marshall-sector-outline, .marshall-sector',
                `unexpected selector passed to querySelectorAll: ${sel} - ` +
                'handleYellowFlag() must only touch the marshal-sector paths and their outlines');
            return paths;
        },
    };
}

function makeHarness(sectorCount) {
    const outlinePaths = [];
    const sectorPaths = [];
    for (let i = 1; i <= sectorCount; i++) {
        outlinePaths.push(fakePath(String(i), 'marshall-sector-outline'));
        sectorPaths.push(fakePath(String(i), 'marshall-sector'));
    }
    const trackSvg = makeFakeTrackSvg([...outlinePaths, ...sectorPaths]);
    const fn = new Function('state', block + '\nreturn handleYellowFlag;');
    const handleYellowFlag = fn({ trackSvg });
    return { handleYellowFlag, outlinePaths, sectorPaths };
}

test('a sector yellow flag highlights the matching outline arc', () => {
    const { handleYellowFlag, outlinePaths } = makeHarness(20);
    handleYellowFlag(['5']);

    const flaggedOutline = outlinePaths.find(p => p.sector === '5');
    assert.equal(flaggedOutline.classList.contains('sector-yellow-outline'), true,
        'flagged sector must get .sector-yellow-outline on the matching outline arc');
});

test('handleYellowFlag never touches #track-sectors (the centreline)', () => {
    const { handleYellowFlag } = makeHarness(20);
    assert.doesNotThrow(() => handleYellowFlag(['1', '9', '15']));
});

test('unflagged sectors receive no outline class', () => {
    const { handleYellowFlag, outlinePaths } = makeHarness(20);
    handleYellowFlag(['5']);
    for (const p of outlinePaths) {
        if (p.sector !== '5') assert.equal(p.classList.contains('sector-yellow-outline'), false);
    }
});

test('multiple simultaneous sector flags all mark their outline arc', () => {
    const { handleYellowFlag, outlinePaths } = makeHarness(20);
    handleYellowFlag(['3', '12']);
    for (const sector of ['3', '12']) {
        assert.equal(outlinePaths.find(p => p.sector === sector).classList.contains('sector-yellow-outline'), true);
    }
});

test('a later call clears the previous flag before applying the new one', () => {
    const { handleYellowFlag, outlinePaths } = makeHarness(20);
    handleYellowFlag(['5']);
    handleYellowFlag(['9']);

    assert.equal(outlinePaths.find(p => p.sector === '5').classList.contains('sector-yellow-outline'), false);
    assert.equal(outlinePaths.find(p => p.sector === '9').classList.contains('sector-yellow-outline'), true);
});

test('an empty flag list clears every sector', () => {
    const { handleYellowFlag, outlinePaths } = makeHarness(20);
    handleYellowFlag(['5']);
    handleYellowFlag([]);
    for (const p of outlinePaths) {
        assert.equal(p.classList.contains('sector-yellow-outline'), false);
    }
});

test('a non-array payload (e.g. null) clears highlights and adds none, without throwing', () => {
    const { handleYellowFlag, outlinePaths } = makeHarness(20);
    handleYellowFlag(['5']);
    assert.doesNotThrow(() => handleYellowFlag(null));
    for (const p of outlinePaths) {
        assert.equal(p.classList.contains('sector-yellow-outline'), false);
    }
});

test('a sector yellow flag also colours the matching sector path', () => {
    const { handleYellowFlag, sectorPaths } = makeHarness(20);
    handleYellowFlag(['5']);
    assert.equal(sectorPaths.find(p => p.sector === '5').classList.contains('sector-yellow'), true);
    assert.equal(sectorPaths.find(p => p.sector === '6').classList.contains('sector-yellow'), false);
});

test('.sector-yellow-outline is solid yellow with no glow', () => {
    const outlineRule = css.match(/\.sector-yellow-outline\s*\{([^}]*)\}/);
    assert.ok(outlineRule, 'expected a .sector-yellow-outline rule');
    assert.match(outlineRule[1], /stroke:\s*#ffd700/);
    assert.doesNotMatch(outlineRule[1], /drop-shadow|filter/, 'card 1069: yellow sectors have no glow');
});

test('.marshall-sector.sector-yellow colours the sector path yellow with no glow', () => {
    const rule = css.match(/\.marshall-sector\.sector-yellow\s*\{([^}]*)\}/);
    assert.ok(rule, 'expected a .marshall-sector.sector-yellow rule');
    assert.match(rule[1], /stroke:\s*#ffd700/);
    assert.doesNotMatch(rule[1], /drop-shadow|filter/);
});
