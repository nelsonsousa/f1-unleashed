import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const here = dirname(fileURLToPath(import.meta.url));
const require = createRequire(import.meta.url);
const { placeOverlays, clearanceToPolyline } = require(join(here, '..', 'static', 'js', 'lib', 'overlay_placement.js'));

const container = { width: 627, height: 642 };
const overlaps = (a, b) => a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom;
const sizeOf = (r) => ({ width: r.right - r.left, height: r.bottom - r.top });
const frame = [[60, 0], [60, 642], [567, 642], [567, 0]];
const sparse = [[300, 321], [320, 321]];

test('an open tile places every overlay on a valid anchor without overlap', () => {
    const overlays = [
        { id: 'forecast', width: 150, height: 130, pad: 6 },
        { id: 'radar', width: 95, height: 95 },
        { id: 'north', width: 36, height: 40, cornersFirst: true },
        { id: 'wind', width: 84, height: 44 },
    ];
    const res = placeOverlays({ polyline: sparse, container, overlays });
    const ids = Object.keys(res);
    for (const id of ids) {
        assert.ok(res[id].anchor, id);
        assert.equal(res[id].fallback, false);
        assert.equal(res[id].adjacent, false);
    }
    assert.ok(['anchor-top-left', 'anchor-top-right', 'anchor-bottom-left', 'anchor-bottom-right'].includes(res.north.anchor));
    assert.deepEqual(ids, ['forecast', 'radar', 'north', 'wind']);
    for (let i = 0; i < ids.length; i++) {
        for (let j = i + 1; j < ids.length; j++) assert.equal(overlaps(res[ids[i]].rect, res[ids[j]].rect), false, `${ids[i]} ${ids[j]}`);
    }
});

test('a track under every anchor makes the overlay adjacent to a placed one, unshrunk and clear of the track', () => {
    const overlays = [
        { id: 'forecast', width: 150, height: 130, pad: 6, minClearance: 0 },
        { id: 'radar', width: 95, height: 95 },
    ];
    const res = placeOverlays({ polyline: frame, container, overlays });
    assert.equal(res.radar.adjacent, true);
    assert.equal(res.radar.anchor, null);
    assert.equal(res.radar.fallback, false);
    assert.deepEqual(sizeOf(res.radar.rect), { width: 95, height: 95 });
    assert.deepEqual(sizeOf(res.forecast.rect), { width: 150, height: 130 });
    assert.equal(overlaps(res.radar.rect, res.forecast.rect), false);
    assert.ok(res.radar.rect.left >= 0 && res.radar.rect.top >= 0);
    assert.ok(res.radar.rect.right <= container.width && res.radar.rect.bottom <= container.height);
    assert.ok(clearanceToPolyline(res.radar.rect, frame) >= 10);
});

test('the track stroke width is subtracted from the clearance', () => {
    const overlays = [{ id: 'a', width: 100, height: 100, pad: 0 }];
    const line = [[250, 0], [250, 642]];
    const thin = placeOverlays({ polyline: line, container, overlays });
    const thick = placeOverlays({ polyline: line, container, overlays, trackWidth: 20 });
    assert.ok(Math.abs(thin.a.clearance - thick.a.clearance - 10) < 1e-9 || thin.a.anchor !== thick.a.anchor);
});

test('with nothing valid anywhere the old fallback applies and is flagged', () => {
    const tiny = { width: 120, height: 120 };
    const res = placeOverlays({
        polyline: [[60, 0], [60, 120]],
        container: tiny,
        overlays: [{ id: 'a', width: 100, height: 100, pad: 4 }],
    });
    assert.equal(res.a.fallback, true);
    assert.ok(res.a.anchor);
});

test('the previous choice is kept among tied anchors', () => {
    const overlays = [{ id: 'a', width: 50, height: 50 }];
    const first = placeOverlays({ polyline: sparse, container, overlays });
    const again = placeOverlays({ polyline: sparse, container, overlays, previous: { a: first.a.key } });
    assert.equal(again.a.key, first.a.key);
});
