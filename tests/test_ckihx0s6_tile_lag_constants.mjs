import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const here = dirname(fileURLToPath(import.meta.url));
const staticJsRoot = join(here, '..', 'static', 'js');

const trackMapSrc = readFileSync(
    join(staticJsRoot, 'components', 'tiles', 'track_map.js'), 'utf8'
);
const telemetrySrc = readFileSync(
    join(staticJsRoot, 'components', 'tiles', 'telemetry.js'), 'utf8'
);

const MAX_SANE_LAG_MS = 2000;

function extractLagConstant(src, name) {
    const m = src.match(new RegExp(`const\\s+${name}\\s*=\\s*(\\d+)\\s*;`));
    assert.ok(m, `expected to find \`const ${name} = <number>;\` in source`);
    return Number(m[1]);
}

test('POS_LAG_MS (track_map.js) is a small smoothing buffer, not a visible lag', () => {
    const value = extractLagConstant(trackMapSrc, 'POS_LAG_MS');
    assert.ok(
        value <= MAX_SANE_LAG_MS,
        `POS_LAG_MS = ${value}ms exceeds ${MAX_SANE_LAG_MS}ms — this renders the ` +
        `map visibly behind every other (clock-driven) tile (regression: commit ` +
        `11b5f2e set this to 10000).`
    );
});

test('TEL_LAG_MS (telemetry.js) is a small smoothing buffer, not a visible lag', () => {
    const value = extractLagConstant(telemetrySrc, 'TEL_LAG_MS');
    assert.ok(
        value <= MAX_SANE_LAG_MS,
        `TEL_LAG_MS = ${value}ms exceeds ${MAX_SANE_LAG_MS}ms — this renders the ` +
        `telemetry trace visibly behind every other (clock-driven) tile (regression: ` +
        `commit 11b5f2e set this to 10000).`
    );
});

test('POS_LAG_MS and TEL_LAG_MS stay in parity with each other', () => {
    const pos = extractLagConstant(trackMapSrc, 'POS_LAG_MS');
    const tel = extractLagConstant(telemetrySrc, 'TEL_LAG_MS');
    assert.equal(
        pos, tel,
        'the map and telemetry-trace smoothing buffers diverged — they should track ' +
        'the same value so neither tile drifts relative to the other or to standings'
    );
});
