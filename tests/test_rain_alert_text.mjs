import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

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

function run(alert) {
    const el = { innerHTML: '', classList: { add() {}, remove() {} }, id: '', className: '' };
    const container = { appendChild() {} };
    const document = {
        getElementById: (id) => (id === 'trackAlerts' ? container : id === 'rainAlert' ? el : null),
        createElement: () => el,
    };
    const body = `const RAIN_DROP_ICON = '';\nconst COMPASS_16 = ['N','NNE','NE','ENE','E','ESE','SE','SSE','S','SSW','SW','WSW','W','WNW','NW','NNW'];\n` +
        `const compass16 = (deg) => COMPASS_16[Math.round((deg % 360) / 22.5) % 16];\n${sliceFn('updateRainAlert')}\nupdateRainAlert(alert);`;
    new Function('document', 'alert', body)(document, alert);
    return el.innerHTML;
}

test('alert shows under 1km below one kilometre', () => {
    assert.match(run({ rain: true, over_circuit: false, distance_m: 300, bearing_deg: 67, near_corner: 'T4' }), /Currently &lt;1km ENE of T4/);
});

test('alert shows km with one decimal from one kilometre', () => {
    assert.match(run({ rain: true, over_circuit: false, distance_m: 1540, bearing_deg: 67, near_corner: 'T4' }), /Currently 1\.5km ENE of T4/);
});

test('alert without a corner keeps the legacy wording', () => {
    assert.match(run({ rain: true, over_circuit: false, distance_m: 3000, bearing_deg: 67 }), /3\.0km ENE of circuit edge/);
});

test('alert over the whole track says over circuit', () => {
    assert.match(run({ rain: true, over_circuit: true, distance_m: 0, bearing_deg: 0, near_corner: 'T4' }), /over circuit/);
});

test('alert over part of the circuit names the corners', () => {
    assert.match(run({ rain: true, over_circuit: false, distance_m: 0, bearing_deg: 0, over_text: 'T4-T7, T11' }), /Currently over T4-T7, T11/);
});

test('alert over a stretch without corners names the nearest corner', () => {
    assert.match(run({ rain: true, over_circuit: false, distance_m: 0, bearing_deg: 0, over_text: 'near T4' }), /over circuit near T4/);
});

test('corner text from track data is shown as text, not markup', () => {
    const bad = 'T<img src=x onerror=alert(1)>';
    for (const alert of [{ over_text: bad, distance_m: 0 }, { over_text: `near ${bad}`, distance_m: 0 },
        { near_corner: bad, distance_m: 3000 }]) {
        const html = run({ rain: true, over_circuit: false, bearing_deg: 67, ...alert });
        assert.doesNotMatch(html, /<img src=x/);
        assert.match(html, /T&lt;img src=x onerror=alert\(1\)&gt;/);
    }
});
