import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { loadRadar, trace } from './helpers/weather_radar_harness.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const SRC = readFileSync(join(here, '..', 'static', 'js', 'components', 'tiles', 'weather_radar.js'), 'utf8');

function sliceFn(name) {
    const st = SRC.indexOf(`function ${name}(`);
    let i = SRC.indexOf('{', st), d = 0;
    for (; i < SRC.length; i++) {
        if (SRC[i] === '{') d++;
        else if (SRC[i] === '}') { d--; if (!d) break; }
    }
    return SRC.slice(st, i + 1);
}
const constLine = (name) => SRC.match(new RegExp(`^\\s*const ${name} = .*;$`, 'm'))[0];

const FUNCS = ['miniRadarWindows', 'miniRadarClampWindow', 'miniRadarStepWindow', 'miniRadarRingRadii',
    'miniRadarBullseyeKm', 'miniRadarScaleText', 'miniRadarOrder', 'miniRadarSelectIndex', 'miniRadarNextIndex',
    'miniRadarGmtOffsetMs', 'miniRadarLocalHHMM'];
const pure = new Function(
    ['MINI_RADAR_WINDOWS_KM', 'MINI_RADAR_RING_STEP_KM', 'MINI_RADAR_DEFAULT_BULLSEYE_M'].map(constLine).join('\n') + '\n' +
    FUNCS.map(sliceFn).join('\n') + `\nreturn { ${FUNCS.join(', ')} };`
)();

const F = (kind, off, file, valid) => ({ file, valid_time: valid, kind, offset_min: off });
const PAST = F('past', -10, 'p10.png', '2026-11-08T19:20:00Z');
const NOW = F('now', 0, 'now.png', '2026-11-08T19:30:00Z');
const F10 = F('fcst', 10, 'forecast/s1_v2_precipitationIntensity.png', '2026-11-08T19:40:00Z');
const F20 = F('fcst', 20, 'forecast/s1_v3_precipitationIntensity.png', '2026-11-08T19:50:00Z');
const ALL = [PAST, NOW, F10, F20];
const GEO = { width_m: 100000, raster_px: 200, circuit_frac_x: 0.5, circuit_frac_y: 0.5, zoom: 7, bullseye_m: 1800, max_window_km: 100 };
const ALERT = { rain: true, over_circuit: false, distance_m: 3000, bearing_deg: 67 };
const visible = (frames = ALL) => ({ file: 'a.svg', snapshot: 1, valid_time: NOW.valid_time, alert: { rain: false },
    miniRadar: { visible: true, frames, geometry: GEO } });
const hiddenMsg = { file: 'a.svg', snapshot: 2, valid_time: NOW.valid_time, alert: ALERT,
    miniRadar: { visible: false, frames: [], geometry: GEO } };
const clearMsg = { file: null, clear: true, snapshot: 3, valid_time: NOW.valid_time, alert: { rain: false },
    miniRadar: { visible: false, frames: [] } };
const mk = (o = {}) => loadRadar(o);
const frameFiles = (r) => r.requests.filter((q) => q.isFrame).map((q) => q.file);

test('window levels are 20, 40, 60, 80, 100 km, limited by min(100, max_window_km)', () => {
    assert.deepEqual(pure.miniRadarWindows(100), [20, 40, 60, 80, 100]);
    assert.deepEqual(pure.miniRadarWindows(250), [20, 40, 60, 80, 100]);
    assert.deepEqual(pure.miniRadarWindows(70), [20, 40, 60]);
    assert.deepEqual(pure.miniRadarWindows(40), [20, 40]);
});

test('window levels never drop below 20 km and never include 10 km', () => {
    assert.deepEqual(pure.miniRadarWindows(10), [20]);
    assert.deepEqual(pure.miniRadarWindows(undefined), [20, 40, 60, 80, 100]);
    assert.ok(!pure.miniRadarWindows(100).includes(10));
});

test('window clamp snaps to the nearest allowed level', () => {
    assert.equal(pure.miniRadarClampWindow(10, 100), 20);
    assert.equal(pure.miniRadarClampWindow(60, 100), 60);
    assert.equal(pure.miniRadarClampWindow(100, 60), 60);
    assert.equal(pure.miniRadarClampWindow(45, 100), 40);
});

test('window step moves one level and stops at the ends', () => {
    assert.equal(pure.miniRadarStepWindow(40, -1, 100), 20);
    assert.equal(pure.miniRadarStepWindow(20, -1, 100), 20);
    assert.equal(pure.miniRadarStepWindow(40, 1, 100), 60);
    assert.equal(pure.miniRadarStepWindow(100, 1, 100), 100);
    assert.equal(pure.miniRadarStepWindow(60, 1, 60), 60);
});

test('rings every 5 km up to the corner distance, odd multiples of 5 km are thin', () => {
    const km = (w) => pure.miniRadarRingRadii(w).map((x) => x.km);
    assert.deepEqual(km(40), [5, 10, 15, 20, 25]);
    assert.deepEqual(km(20), [5, 10]);
    assert.deepEqual(km(100), [5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55, 60, 65, 70]);
    assert.deepEqual(pure.miniRadarRingRadii(40).map((x) => x.thin), [true, false, true, false, true]);
    assert.deepEqual(pure.miniRadarRingRadii(20), [{ km: 5, thin: true }, { km: 10, thin: false }]);
});

test('bullseye radius comes from bullseye_m, falling back to 1500 m', () => {
    assert.equal(pure.miniRadarBullseyeKm(1800), 1.8);
    assert.equal(pure.miniRadarBullseyeKm(undefined), 1.5);
    assert.equal(pure.miniRadarBullseyeKm(0), 1.5);
    assert.equal(pure.miniRadarBullseyeKm(-5), 1.5);
    assert.equal(pure.miniRadarBullseyeKm('x'), 1.5);
});

test('scale label text is the window side in km between two arrows', () => {
    assert.equal(pure.miniRadarScaleText(40), '\u2190 40 km \u2192');
    assert.equal(pure.miniRadarScaleText(100), '\u2190 100 km \u2192');
});

test('frames are ordered by valid time, ties by arrival', () => {
    assert.deepEqual(pure.miniRadarOrder([F20, NOW, PAST, F10]).map((f) => f.file), ALL.map((f) => f.file));
});

test('frame selection prefers the chosen file, then now, then the latest non-forecast, then the first', () => {
    assert.equal(pure.miniRadarSelectIndex(ALL, F10.file), 2);
    assert.equal(pure.miniRadarSelectIndex(ALL, 'gone.png'), 1);
    assert.equal(pure.miniRadarSelectIndex(ALL, null), 1);
    assert.equal(pure.miniRadarSelectIndex([PAST, F10], null), 0);
    assert.equal(pure.miniRadarSelectIndex([F10, F20], null), 0);
    assert.equal(pure.miniRadarSelectIndex([], null), -1);
});

test('play cycles through every frame and wraps', () => {
    assert.equal(pure.miniRadarNextIndex(0, 4), 1);
    assert.equal(pure.miniRadarNextIndex(3, 4), 0);
    assert.equal(pure.miniRadarNextIndex(0, 0), -1);
});

test('track-local hh:mm from the gmt offset', () => {
    assert.equal(pure.miniRadarGmtOffsetMs('-03:00:00'), -10800000);
    assert.equal(pure.miniRadarGmtOffsetMs('05:30:00'), 19800000);
    assert.equal(pure.miniRadarGmtOffsetMs(null), 0);
    assert.equal(pure.miniRadarLocalHHMM(NOW.valid_time, -10800000), '16:30');
    assert.equal(pure.miniRadarLocalHHMM('2026-11-08T01:05:00Z', -10800000), '22:05');
    assert.equal(pure.miniRadarLocalHHMM('junk', 0), '--:--');
});

test('the animation starts by itself at 800 ms per frame', async () => {
    const r = mk();
    await r.tile(visible());
    const live = r.timers.filter((t) => t.live);
    assert.equal(live.length, 1);
    assert.equal(live[0].ms, 800);
});

test('a visible miniRadar shows the viewer and fetches each frame by file from the frame endpoint', async () => {
    const r = mk();
    await r.tile(visible());
    assert.equal(r.miniRadar.hidden, false);
    assert.deepEqual([...new Set(frameFiles(r))].sort(), ALL.map((f) => f.file).sort());
    const q = r.requests.find((x) => x.file === F10.file);
    assert.ok(q.url.startsWith('/api/v1/weather/radar/frame?session=sess&file=forecast%2Fs1_v2'));
});

test('the top label shows the track-local time and the bottom label the scale', async () => {
    const r = mk();
    await r.tile(visible());
    assert.equal(r.els.miniRadarTime.textContent, '16:30');
    assert.equal(r.els.miniRadarScale.textContent, '\u2190 40 km \u2192');
});

test('miniRadar visible false hides the viewer and the alert behaves as today', async () => {
    const r = mk();
    await r.tile(visible());
    await r.tile(hiddenMsg);
    assert.equal(r.miniRadar.hidden, true);
    assert.match(r.els.rainAlert.innerHTML, /Rain detected/);
    assert.equal(r.els.rainAlert.classList.contains('hidden'), false);
});

test('the alert follows the alert of the message whether or not the mini radar is visible', async () => {
    const r = mk();
    await r.tile(hiddenMsg);
    assert.equal(r.els.rainAlert.classList.contains('hidden'), false);
    await r.tile({ ...visible(), alert: ALERT });
    assert.equal(r.els.rainAlert.classList.contains('hidden'), false);
    assert.equal(r.miniRadar.hidden, false);
    await r.tile(visible());
    assert.equal(r.els.rainAlert.classList.contains('hidden'), true);
    assert.equal(r.miniRadar.hidden, false);
});

test('a clear message with file null hides the viewer, clears the alert and the rain droplets', async () => {
    const r = mk();
    await r.tile({ ...visible(), alert: ALERT });
    await r.tile(hiddenMsg);
    await r.tile(visible());
    await r.tile(clearMsg);
    assert.equal(r.miniRadar.hidden, true);
    assert.equal(r.els.rainAlert.classList.contains('hidden'), true);
    assert.equal(r.calls.rain.at(-1), null);
    assert.equal(r.timers.filter((t) => t.live).length, 0);
});

test('the weather tile no longer fetches an svg tile, only mini radar frames are requested', async () => {
    const r = mk();
    await r.tile(visible());
    await r.tile(visible());
    await r.tile(clearMsg);
    await r.tile(visible());
    assert.equal(r.requests.filter((q) => !q.isFrame).length, 0);
});

test('a slow frame fetch finishing after a clear message draws nothing', async () => {
    const r = mk();
    const gate = r.hold(NOW.file);
    await r.tile(visible());
    const drawsBefore = r.canvas.draws.length;
    await r.tile(clearMsg);
    gate.release();
    await r.flush();
    assert.equal(r.miniRadar.hidden, true);
    assert.equal(r.canvas.draws.length, drawsBefore);
    assert.equal(r.els.miniRadarTime.textContent, '');
});

test('state:reset hides the viewer', async () => {
    const r = mk();
    await r.tile(visible());
    r.messageBus.emit('state:reset', {});
    assert.equal(r.miniRadar.hidden, true);
});

test('drawn parts: rings every 5 km (thin at odd multiples), crosshair, bullseye on top', async () => {
    const r = mk();
    await r.tile(visible());
    const pxPerKm = 200 / 40;
    assert.deepEqual(r.canvas.arcs.map((a) => a.r), [5, 10, 15, 20, 25, 1.8].map((km) => km * pxPerKm));
    assert.ok(r.canvas.arcs.every((a) => a.x === 100 && a.y === 100));
    assert.equal(r.canvas.points.length, 4);
    const unit = 200 / 96;
    const ringStrokes = r.canvas.ops.filter((o) => o.op === 'stroke' && o.arcs <= 5);
    assert.deepEqual(ringStrokes.slice(0, 5).map((o) => o.width / unit), [0.5, 1, 0.5, 1, 0.5]);
    const last = r.canvas.ops.at(-1), fill = r.canvas.ops.at(-2);
    assert.equal(fill.op, 'fill');
    assert.equal(fill.style, 'rgba(0, 0, 0, 0.5)');
    assert.equal(last.op, 'stroke');
    assert.equal(last.style, '#ffffff');
    assert.ok(Math.abs(last.width - 3 * unit) < 1e-9);
});

test('the bullseye uses the default radius when the geometry has no bullseye_m', async () => {
    const r = mk();
    const { bullseye_m, ...geo } = GEO;
    await r.tile({ ...visible([NOW]), miniRadar: { visible: true, frames: [NOW], geometry: geo } });
    assert.equal(r.canvas.arcs.at(-1).r, 1.5 * 5);
});

test('the bullseye is drawn even when the frame has no rain pixels', async () => {
    const r = loadRadar({ frames: { [NOW.file]: { status: 200 } } });
    await r.tile(visible([NOW]));
    assert.equal(r.canvas.arcs.at(-1).r, 1.8 * 5);
});

test('zoom steps through 20, 40, 60, 80, 100 km and the buttons disable at both ends', async () => {
    const r = mk();
    await r.tile(visible([NOW]));
    const scale = () => r.els.miniRadarScale.textContent;
    assert.equal(scale(), '\u2190 40 km \u2192');
    r.click('zin'); await r.flush();
    assert.equal(scale(), '\u2190 20 km \u2192');
    assert.equal(r.canvas.arcs.at(-1).r, 1.8 * 200 / 20);
    assert.equal(r.els.miniRadarZoomIn.disabled, true);
    assert.equal(r.els.miniRadarZoomOut.disabled, false);
    r.click('zin'); await r.flush();
    assert.equal(scale(), '\u2190 20 km \u2192');
    const seen = [];
    for (let i = 0; i < 6; i++) { r.click('zout'); await r.flush(); seen.push(scale()); }
    assert.deepEqual(seen, ['\u2190 40 km \u2192', '\u2190 60 km \u2192', '\u2190 80 km \u2192', '\u2190 100 km \u2192', '\u2190 100 km \u2192', '\u2190 100 km \u2192']);
    assert.equal(r.els.miniRadarZoomOut.disabled, true);
    assert.equal(r.els.miniRadarZoomIn.disabled, false);
});

test('max_window_km limits the zoom out', async () => {
    const r = mk();
    await r.tile({ ...visible([NOW]), miniRadar: { visible: true, frames: [NOW], geometry: { ...GEO, max_window_km: 60 } } });
    for (let i = 0; i < 5; i++) { r.click('zout'); await r.flush(); }
    assert.equal(r.els.miniRadarScale.textContent, '\u2190 60 km \u2192');
    assert.equal(r.els.miniRadarZoomOut.disabled, true);
});

test('play cycles past, now and forecast frames and wraps', async () => {
    const r = mk();
    await r.tile(visible());
    const timer = r.timers.find((t) => t.live);
    assert.ok(timer);
    const labels = [];
    for (let i = 0; i < 4; i++) {
        timer.fn();
        await r.flush();
        labels.push(r.els.miniRadarTime.textContent);
    }
    assert.deepEqual(labels, ['16:40', '16:50', '16:20', '16:30']);
});

test('pressing play pauses and pressing it again resumes', async () => {
    const r = mk();
    await r.tile(visible());
    assert.equal(r.timers.filter((t) => t.live).length, 1);
    r.click('play');
    assert.equal(r.timers.filter((t) => t.live).length, 0);
    r.click('play');
    assert.equal(r.timers.filter((t) => t.live).length, 1);
});

test('the clock button jumps to now and pauses', async () => {
    const r = mk();
    await r.tile(visible());
    const timer = r.timers.find((t) => t.live);
    timer.fn(); timer.fn();
    await r.flush();
    assert.equal(r.els.miniRadarTime.textContent, '16:50');
    r.click('clock');
    await r.flush();
    assert.equal(r.els.miniRadarTime.textContent, '16:30');
    assert.equal(r.timers.filter((t) => t.live).length, 0);
    await r.tile(visible());
    assert.equal(r.timers.filter((t) => t.live).length, 0);
});

test('a new message keeps the chosen frame while it exists and falls back to now otherwise', async () => {
    const r = mk();
    await r.tile(visible());
    r.timers.find((t) => t.live).fn();
    await r.flush();
    r.click('play');
    assert.equal(r.els.miniRadarTime.textContent, '16:40');
    await r.tile(visible());
    assert.equal(r.els.miniRadarTime.textContent, '16:40');
    await r.tile(visible([PAST, NOW]));
    assert.equal(r.els.miniRadarTime.textContent, '16:30');
});

test('while following now a new now frame replaces the old one', async () => {
    const r = mk();
    await r.tile(visible([PAST, NOW]));
    await r.tile(visible([PAST, F('now', 0, 'now2.png', '2026-11-08T19:40:00Z')]));
    assert.equal(r.els.miniRadarTime.textContent, '16:40');
});

test('the stored png is drawn directly, cropped to the window around the circuit, with no intermediate canvas', async () => {
    const r = mk();
    await r.tile(visible([NOW]));
    const bmp = r.bitmap(NOW.file);
    assert.ok(bmp);
    const d = r.canvas.draws.at(-1);
    assert.equal(d.src, bmp);
    assert.ok(Math.abs(d.sw - 2 * (20000 / 500) * 1.5) < 1e-9);
    assert.ok(trace(r.canvas, bmp, { x: 100, y: 100 }));
});

test('the scale label clears with the viewer content on a slow fetch after clear', async () => {
    const r = mk();
    const gate = r.hold(NOW.file);
    await r.tile(visible());
    await r.tile(clearMsg);
    gate.release();
    await r.flush();
    assert.equal(r.els.miniRadarScale.textContent, '');
});
