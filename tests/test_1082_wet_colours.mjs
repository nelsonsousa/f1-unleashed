import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const telemetryCss = readFileSync('static/css/components/tiles/telemetry.css', 'utf8');
const standingsCss = readFileSync('static/css/components/tiles/standings.css', 'utf8');
const baseCss = readFileSync('static/css/base.css', 'utf8');

const blue = (baseCss.match(/--c-blue:\s*(#[0-9a-fA-F]{6})/) || [])[1];

test('standings status cell WET is blue', () => {
    const m = standingsCss.match(/\.status\.st-wet\s*\{\s*color:\s*([^;]+);/);
    assert.ok(m, 'no .st-wet rule');
    assert.ok(m[1].trim() === 'var(--c-blue)' || m[1].trim().toLowerCase() === blue.toLowerCase());
});

test('PUSH colour is unchanged', () => {
    assert.match(telemetryCss, /\.lap-push\s*\{\s*--pill:\s*#00ff88;/);
    assert.match(standingsCss, /\.status\.st-push\s*\{\s*color:\s*#00ff88;/);
});
