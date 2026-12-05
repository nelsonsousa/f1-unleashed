import { test } from 'node:test';
import assert from 'node:assert/strict';
import { loadRadar } from './helpers/weather_radar_harness.mjs';

const TRACK_RAIN = {
    grid: [[null, 12], [30, null]], n: 2, m_per_px: 500, center_raw: [10, 20], raw_units_per_meter: 0.1,
    north_heading_deg: 5, display_side: 400, clip: [0, 0, 1, 1],
};
const msg = (extra = {}) => ({ file: 'a.png', snapshot: 1, valid_time: '2026-11-08T10:00:00Z', alert: { rain: false }, ...extra });

test('a rain message hands trackRain to the track map and fetches no svg tile', async () => {
    const r = loadRadar();
    await r.tile(msg({ trackRain: TRACK_RAIN }));
    assert.deepEqual(r.calls.rain, [TRACK_RAIN]);
    assert.equal(r.requests.length, 0);
});

test('every message replaces the rain: a later message without trackRain clears the droplets', async () => {
    const r = loadRadar();
    await r.tile(msg({ trackRain: TRACK_RAIN }));
    await r.tile(msg({ file: 'b.png' }));
    await r.tile(msg({ file: 'c.png', trackRain: null }));
    assert.deepEqual(r.calls.rain, [TRACK_RAIN, null, null]);
});

test('a clear message and state:reset clear the droplets', async () => {
    const r = loadRadar();
    await r.tile(msg({ trackRain: TRACK_RAIN }));
    await r.tile({ file: null, clear: true, alert: { rain: false } });
    assert.equal(r.calls.rain.at(-1), null);
    await r.tile(msg({ trackRain: TRACK_RAIN }));
    r.messageBus.emit('state:reset', {});
    assert.equal(r.calls.rain.at(-1), null);
});

test('the rain alert text is still produced from the alert field', async () => {
    const r = loadRadar();
    await r.tile(msg({ trackRain: TRACK_RAIN, alert: { rain: true, over_circuit: true } }));
    assert.match(r.els.rainAlert.innerHTML, /Rain detected! Currently over circuit/);
});
