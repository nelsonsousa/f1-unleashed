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

const { miniRadarView } = new Function(`${sliceFn('miniRadarView')}\nreturn { miniRadarView };`)();

const WIDTH_M = 100000;
const RASTER = 200;
const FRAC = { fx: 0.46, fy: 0.54 };
const GEOMETRY = { width_m: WIDTH_M, raster_px: RASTER, circuit_frac_x: FRAC.fx, circuit_frac_y: FRAC.fy, zoom: 7, bullseye_m: 1800, max_window_km: 100 };
const FRAME = { file: 'now.png', valid_time: '2026-11-08T19:30:00Z', kind: 'now', offset_min: 0 };

test('the view is a square window centred on the circuit point', () => {
    const v = miniRadarView(FRAC.fx, FRAC.fy, WIDTH_M, 40, RASTER);
    assert.equal(v.srcCx, FRAC.fx * RASTER);
    assert.equal(v.srcCy, FRAC.fy * RASTER);
    assert.ok(Math.abs(v.halfCrop - 20000 / (WIDTH_M / RASTER)) < 1e-9);
});

test('the crop follows the raster size: a larger raster of the same square has proportionally more pixels', () => {
    const a = miniRadarView(0.5, 0.5, WIDTH_M, 40, 179), b = miniRadarView(0.5, 0.5, WIDTH_M, 40, 266);
    assert.ok(Math.abs(b.halfCrop / a.halfCrop - 266 / 179) < 1e-9);
    assert.equal(b.srcCx, 133);
});

test('doubling the window doubles the source crop', () => {
    const a = miniRadarView(0.5, 0.5, WIDTH_M, 20, RASTER), b = miniRadarView(0.5, 0.5, WIDTH_M, 40, RASTER);
    assert.ok(Math.abs(b.halfCrop - 2 * a.halfCrop) < 1e-9);
});

const CASES = [
    { name: 'Brazil', h: 357, rot: 90, heading: 267 },
    { name: 'Silverstone', h: 268, rot: 0, heading: 268 },
    { name: 'Mexico City', h: 300, rot: 90, heading: 210 },
    { name: 'Austin', h: 22, rot: 0, heading: 22 },
];

async function renderCase(c) {
    const r = loadRadar({
        metadata: { svg_to_meters: 1, north_heading_deg: c.h, rotation_deg: c.rot },
        rasterPx: RASTER,
    });
    await r.tile({ file: 'a.svg', alert: { rain: true }, miniRadar: { visible: true, frames: [FRAME], geometry: GEOMETRY } });
    return r;
}

const bearing = (dx, dy) => (Math.atan2(dx, -dy) * 180 / Math.PI + 360) % 360;
const angDiff = (a, b) => Math.abs(((a - b + 540) % 360) - 180);

for (const c of CASES) {
    test(`${c.name}: the circuit point is the canvas centre and north is ${c.heading} degrees clockwise from up`, async () => {
        const r = await renderCase(c);
        assert.equal(r.miniRadar.hidden, false);
        const grid = r.bitmap(FRAME.file);
        assert.ok(grid, 'the frame bitmap was never created');
        const sx = FRAC.fx * RASTER, sy = FRAC.fy * RASTER;
        const centre = trace(r.canvas, grid, { x: sx, y: sy });
        const north = trace(r.canvas, grid, { x: sx, y: sy - 20 });
        assert.ok(centre && north, 'the frame bitmap was never drawn onto the mini radar canvas');
        assert.ok(Math.abs(centre.x - 100) < 1e-6 && Math.abs(centre.y - 100) < 1e-6);
        assert.ok(angDiff(bearing(north.x - centre.x, north.y - centre.y), c.heading) < 0.01);
    });
}

test('default window is 40 km: 1 km on the ground is 5 canvas pixels', async () => {
    const r = await renderCase(CASES[0]);
    const grid = r.bitmap(FRAME.file);
    const sx = FRAC.fx * RASTER, sy = FRAC.fy * RASTER;
    const kmPerGridPx = WIDTH_M / RASTER / 1000;
    const a = trace(r.canvas, grid, { x: sx, y: sy });
    const b = trace(r.canvas, grid, { x: sx + 10, y: sy });
    assert.ok(Math.abs(Math.hypot(b.x - a.x, b.y - a.y) - 10 * kmPerGridPx * 5) < 1e-6);
});

test('a zero heading draws the radar unrotated (north straight up)', async () => {
    const r = await renderCase({ h: 90, rot: 90 });
    const grid = r.bitmap(FRAME.file);
    const sx = FRAC.fx * RASTER, sy = FRAC.fy * RASTER;
    const centre = trace(r.canvas, grid, { x: sx, y: sy });
    const north = trace(r.canvas, grid, { x: sx, y: sy - 20 });
    assert.ok(Math.abs(north.x - centre.x) < 1e-6 && north.y < centre.y);
});

test('the drawn source rectangle is the chosen window around the circuit, 1.5 x overdrawn', async () => {
    const r = await renderCase({ h: 90, rot: 90 });
    const d = r.canvas.draws.at(-1);
    assert.equal(d.src, r.bitmap(FRAME.file));
    assert.ok(Math.abs(d.sw - 2 * 40 * 1.5) < 1e-9);
    assert.ok(Math.abs(d.sx + d.sw / 2 - FRAC.fx * RASTER) < 1e-9);
    assert.ok(Math.abs(d.sy + d.sh / 2 - FRAC.fy * RASTER) < 1e-9);
});

test('a different raster size of the same 100 km square keeps the scale at 5 canvas pixels per km', async () => {
    const r = loadRadar({ metadata: { svg_to_meters: 1, north_heading_deg: 90, rotation_deg: 90 }, rasterPx: 266 });
    await r.tile({ file: 'a.svg', alert: { rain: true },
        miniRadar: { visible: true, frames: [FRAME], geometry: { ...GEOMETRY, raster_px: 266 } } });
    const bmp = r.bitmap(FRAME.file);
    const a = trace(r.canvas, bmp, { x: 133, y: 133 }), b = trace(r.canvas, bmp, { x: 143, y: 133 });
    assert.ok(Math.abs(Math.hypot(b.x - a.x, b.y - a.y) - 10 * (100 / 266) * 5) < 1e-6);
});
