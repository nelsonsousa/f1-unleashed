import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { loadComponent } from './helpers/f1_globals.mjs';

const data = JSON.parse(readFileSync(new URL('./fixtures/pit_entry_1090.json', import.meta.url), 'utf8'));
const square = (side) => ({ centreline_points_pdf: [[0, 0], [side, 0], [side, side], [0, side]], svg_to_meters: 0.5 });
const LENGTH_1000 = square(500);

function drawnDps(rows, meta = LENGTH_1000) {
    const trace = [];
    const noop = () => {};
    let clipped = false;
    const point = (x) => { if (clipped) trace.push((x - 45) / 345 * 100); };
    const ctx = {
        setTransform: noop, clearRect: noop, beginPath: noop, rect: noop, fill: noop, arc: noop,
        fillRect: noop, fillText: noop, setLineDash: noop, strokeRect: noop, stroke: noop,
        strokeStyle: '', fillStyle: '', lineWidth: 0, lineJoin: '', lineCap: '',
        textAlign: '', textBaseline: '', font: '',
        save() { clipped = false; }, restore() { clipped = false; }, clip() { clipped = true; },
        moveTo: point, lineTo: point,
    };
    const canvas = {
        parentElement: { parentElement: { clientWidth: 400, clientHeight: 300 } }, style: {}, width: 0, height: 0,
        addEventListener() {}, getContext: () => ctx,
    };
    const button = {
        dataset: { view: 'telemetry' }, click: null, classList: { add() {}, remove() {}, toggle() {} },
        addEventListener(type, cb) { if (type === 'click') this.click = cb; },
    };
    const clicks = [];
    const tile = { classList: { add() {}, remove() {}, toggle() {}, contains: () => false } };
    const document = {
        getElementById: (id) => (id === 'telemetryCanvas' ? canvas : id === 'telemetryTile' ? tile : null),
        querySelectorAll: (sel) => (sel === '#telemetryViewToggle .tile-btn' ? [button] : []),
        addEventListener(type, cb) {
            if (type === 'DOMContentLoaded') cb();
            if (type === 'click') clicks.push(cb);
        },
        createElement: () => ({ style: {}, className: '', appendChild() {} }),
        body: { appendChild() {} },
    };
    const exact = {};
    const prefixes = [];
    const messageBus = {
        restoring: false, clockTime: null, startTime: null,
        on(topic, cb) {
            if (topic.endsWith(':')) prefixes.push({ topic, cb });
            else (exact[topic] ||= []).push(cb);
        },
        emit(topic, payload, offset) {
            (exact[topic] || []).forEach((cb) => cb(payload, offset));
            prefixes.forEach((p) => { if (topic.startsWith(p.topic)) p.cb(topic, payload, offset); });
        },
        send() {},
    };
    let queue = [];
    loadComponent('static/js/components/tiles/telemetry.js', {
        window: { SESSION_CONFIG: { sessionType: 'practice' }, devicePixelRatio: 1, addEventListener() {} },
        document, messageBus, TEAM_COLORS: {}, DEFAULT_CAR_COLOR: '#888',
        requestAnimationFrame: (cb) => queue.push(cb),
        F1Unleashed: { tiles: { trackMap: { getTrackMetadata: () => meta } } },
    }, { expose: false });
    messageBus.emit('driverList', { 1: { tla: 'AAA', teamColour: '112233', teamName: 'T' } });
    clicks.forEach((h) => h({ target: { closest: () => ({ classList: { contains: () => true } }) } }));
    button.click();
    for (const row of rows) {
        const [offset, kind] = row;
        if (kind === 'p') {
            const [, , x, y, dp, mdp, far] = row;
            messageBus.emit('livePosition:1', { offsetMs: offset, x, y, dp, mdp, far, valid: x !== null });
        } else if (kind === 's') {
            messageBus.emit('driverStatus:1', row[2]);
        } else {
            const [, , speed, rpm, gear, throttle, brake] = row;
            messageBus.emit('liveTelemetry:1', { offsetMs: offset, speed, rpm, gear, throttle, brake, valid: true }, offset);
        }
    }
    trace.length = 0;
    const pending = queue;
    queue = [];
    pending.forEach((cb) => cb());
    return trace;
}

const pos = (t, dp, mdp = dp, x = 1) => [t, 'p', x, x, dp, mdp];
const tel = (t, speed = 72) => [t + 10, 't', speed, 9000, 3, 50, 0];
const close = (got, want) => {
    assert.equal(got.length, want.length, JSON.stringify(got));
    got.forEach((v, i) => assert.ok(Math.abs(v - want[i]) < 0.03, `${i}: ${JSON.stringify(got)}`));
};

test('every telemetry sample around a pit entry reaches the live trace', () => {
    const firstPosition = data.rows.findIndex((r) => r[1] === 'p' && r[4] !== null);
    const expected = data.rows.slice(firstPosition).filter((r) => r[1] === 't').length;
    const got = drawnDps(data.rows, square(5891 / 2));
    assert.equal(got.length, expected);
    got.forEach((v, i) => assert.ok(i === 0 || v >= got[i - 1] - 1e-9, `backwards at ${i}`));
});

test('off the band the trace advances by speed from the last in-band position, not by mdp', () => {
    close(drawnDps([
        pos(0, 10), tel(0),
        pos(1000, null, 90), tel(1000),
        pos(2000, null, 91), tel(2000),
    ]), [10, 12.02, 14.02]);
});

test('back in the band the trace holds until the position passes it, then follows', () => {
    close(drawnDps([
        pos(0, 10), tel(0),
        pos(1000, null, 90), tel(1000),
        pos(2000, 11), tel(2000),
        pos(3000, 11.5), tel(3000),
        pos(4000, 15), tel(4000),
        pos(5000, 14.5), tel(5000),
    ]), [10, 12.02, 12.02, 12.02, 15, 14.5]);
});

test('a step back that never left the band is drawn as before', () => {
    close(drawnDps([pos(0, 10), tel(0), pos(1000, 9), tel(1000)]), [10, 9]);
});

test('no in-band position yet: mdp places nothing', () => {
    close(drawnDps([pos(0, null, 50), tel(0), pos(1000, 10), tel(1000)]), [10]);
});

test('a position row with neither value does not lose the speed reference', () => {
    close(drawnDps([
        pos(0, 10), tel(0),
        pos(1000, null, null), tel(1000),
        pos(2000, null, 90), tel(2000),
    ]), [10, 14.02]);
});

test('an invalid position row stops the samples until the next position', () => {
    close(drawnDps([pos(0, 10), tel(0), [1000, 'p', null, null, null, null], tel(1000)]), [10]);
});

test('without a track length the off-band samples are kept at the last position', () => {
    close(drawnDps([pos(0, 10), tel(0), pos(1000, null, 90), tel(1000)], null), [10, 10]);
});

test('STOP drops the speed reference', () => {
    close(drawnDps([
        pos(0, 10), tel(0), [500, 's', 'STOP'], [600, 's', 'TRACK'],
        pos(1000, null, 90), tel(1000), pos(2000, 30), tel(2000),
    ]), [30]);
});

test('rows flagged far keep the trace advancing by speed', () => {
    close(drawnDps([
        pos(0, 10), tel(0),
        [1000, 'p', 1, 1, null, null, true], tel(1000),
        [2000, 'p', 1, 1, null, null, true], tel(2000),
    ]), [10, 12.02, 14.02]);
});
