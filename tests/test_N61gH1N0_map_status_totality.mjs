import { test } from 'node:test';
import assert from 'node:assert/strict';
import { loadComponent } from './helpers/f1_globals.mjs';

const m = loadComponent('static/js/components/map_status.js');

const ALPHABET = [
    ['trackMapBuild', { state: 'building' }],
    ['trackMapBuild', { state: 'failed' }],
    ['trackMapBuild', { state: 'idle' }],
    ['mapLoaded'],
    ['mapMissing'],
    ['trackCalibration'],
    ['liveRow'],
    ['playbackStatus', { finished: true }],
    ['playbackStatus', { finished: false }],
    ['state:reset'],
];
const VIEWS = new Set(['generating', 'calibrating', 'none', 'refresh', 'ready', 'unknown']);

function forEachSequence(maxLen, fn) {
    const seq = [];
    (function walk(status, depth) {
        fn(status, seq);
        if (depth === maxLen) return;
        for (const ev of ALPHABET) {
            seq.push(ev);
            walk(m.reduceMapStatus(status, ev[0], ev[1]), depth + 1);
            seq.pop();
        }
    })(m.initialMapStatus(), 0);
}

test('AC-32 totality: every sequence of up to 5 client inputs yields exactly one known view', () => {
    let count = 0;
    forEachSequence(5, (status, seq) => {
        count++;
        const view = m.mapStatusView(status);
        assert.ok(VIEWS.has(view), `${view} after ${JSON.stringify(seq)}`);
    });
    assert.ok(count > 100000);
});

test('AC-32 a calibrated map always shows ready, whatever the build state was', () => {
    forEachSequence(5, (status, seq) => {
        if (status.calibrated) assert.equal(m.mapStatusView(status), 'ready', JSON.stringify(seq));
    });
});

test('AC-32 a loaded map is never reported as generating or missing (a loaded map overrides any build state)', () => {
    forEachSequence(5, (status, seq) => {
        if (status.mapLoaded && !status.calibrated) {
            assert.ok(['calibrating', 'refresh'].includes(m.mapStatusView(status)), JSON.stringify(seq));
        }
    });
});

test('AC-31 the refresh notice needs a loaded map, no calibration and a finished session, and nothing else', () => {
    forEachSequence(5, (status, seq) => {
        const refresh = m.mapStatusView(status) === 'refresh';
        assert.equal(refresh, status.mapLoaded && !status.calibrated && status.ended, JSON.stringify(seq));
    });
});

test('AC-31 a finished session without a loaded map never shows the refresh notice', () => {
    for (const build of ['building', 'failed', 'idle']) {
        let s = m.initialMapStatus();
        s = m.reduceMapStatus(s, 'trackMapBuild', { state: build });
        s = m.reduceMapStatus(s, 'playbackStatus', { finished: true });
        assert.notEqual(m.mapStatusView(s), 'refresh', build);
    }
    let s = m.reduceMapStatus(m.initialMapStatus(), 'playbackStatus', { finished: true });
    assert.equal(m.mapStatusView(s), 'unknown');
});

test('AC-7 the three conditions have fixed texts: A generating, B calibrating, C error (two causes)', () => {
    assert.equal(m.MAP_STATUS_TEXT.generating, 'Track map is being generated, this may take some time');
    assert.equal(m.MAP_STATUS_TEXT.calibrating, 'calibrating track map...');
    assert.equal(m.MAP_STATUS_TEXT.none, 'no map available');
    assert.equal(m.MAP_STATUS_TEXT.refresh, 'Track map is ready but calibration has not run. Refresh the page.');
    assert.deepEqual(Object.keys(m.MAP_STATUS_TEXT).sort(), ['calibrating', 'generating', 'none', 'refresh']);
});

test('AC-11 a seek back after a calibration shows calibrating; with no calibration ever seen a finished session keeps the notice', () => {
    forEachSequence(5, (status, seq) => {
        const after = m.reduceMapStatus(status, 'state:reset');
        assert.equal(after.calibrated, false, JSON.stringify(seq));
        if (status.calibrated && status.mapLoaded) {
            assert.equal(m.mapStatusView(after), 'calibrating', JSON.stringify(seq));
        }
        if (!status.calibrated && status.mapLoaded && status.ended) {
            assert.equal(m.mapStatusView(after), 'refresh', JSON.stringify(seq));
        }
    });
});
