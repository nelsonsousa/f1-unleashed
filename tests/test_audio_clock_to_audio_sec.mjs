import { test } from 'node:test';
import assert from 'node:assert/strict';
import { loadComponent } from './helpers/f1_globals.mjs';

const el = () => ({ classList: { add() {}, remove() {}, toggle() {} }, addEventListener() {}, style: {}, set value(v) {}, get value() { return ''; } });

function make(audio) {
    const handlers = {};
    const messageBus = {
        on: (t, fn) => { (handlers[t] ||= []).push(fn); },
        clockTime: null, isPlaying: false, isLive: false,
        send() {}, scheduleRender() {}, getCurrentOffset: () => 0,
    };
    class Audio { constructor() { this.currentTime = 0; this.paused = true; this.buffered = { length: 0 }; }
        addEventListener() {} pause() {} play() { return Promise.resolve(); } }
    const totalAudioSec = audio.totalAudioSec;
    const mux = { feed() {}, ready: () => true, duration: () => totalAudioSec, sampleRate: () => 44100,
                  frameAt: () => 0, frameCount: () => 0, init: () => new Uint8Array(1), frameTime: () => 0, segment: () => new Uint8Array(1) };
    const useMse = totalAudioSec != null;
    const sb = { updating: false, buffered: { length: 0 }, addEventListener() {}, appendBuffer() {} };
    const ms = { addEventListener(t, fn) { if (t === 'sourceopen') queueMicrotask(fn); }, removeEventListener() {}, addSourceBuffer: () => sb };
    const win = { addEventListener() {}, SESSION_CONFIG: { sessionId: 'S1' } };
    loadComponent('static/js/components/header.js', {
        messageBus, window: win,
        document: { getElementById: () => el(), addEventListener() {}, createElement: () => el() },
        localStorage: { getItem: () => null, setItem() {} },
        Audio, performance: { now: () => 0 },
        MediaSource: useMse ? Object.assign(function () { return ms; }, { isTypeSupported: () => true }) : undefined,
        AacFmp4: useMse ? { create: () => mux } : undefined,
        URL: useMse ? { createObjectURL: () => 'blob:x', revokeObjectURL() {} } : URL,
        fetch: useMse ? async () => ({ status: 200, arrayBuffer: async () => new ArrayBuffer(8) }) : async () => { throw new Error('no fetch'); },
    }, { expose: false });
    const info = {
        file: 'a.aac',
        start_utc: audio.startUtc ? audio.startUtc.toISOString() : (audio.segments.length ? new Date(T).toISOString() : null),
        offset_seconds: audio.offsetSeconds,
        segments: audio.segments.map((s) => ({ start_utc: new Date(s.startMs).toISOString(), duration: s.duration })),
    };
    handlers['session:audio'][0](info);
    const place = () => (clockMs) => {
        messageBus.clockTime = new Date(clockMs);
        const drift = win.F1Unleashed.dev.syncDrift();
        return drift === null ? null : -drift;
    };
    if (!useMse) return place();
    return new Promise((r) => setTimeout(r, 20)).then(place);
}

const T = Date.parse('2026-10-04T13:00:00Z');
const seg = (offsetS, duration) => ({ startMs: T + offsetS * 1000, duration });

test('single segment: places clock at seconds since segment start', () => {
    const f = make({ segments: [seg(0, 100)], offsetSeconds: 0 });
    assert.equal(f(T + 30000), 30);
});

test('single segment: before start is null', () => {
    const f = make({ segments: [seg(10, 100)], offsetSeconds: 0 });
    assert.equal(f(T + 5000), null);
});

test('single segment: past end is null', () => {
    const f = make({ segments: [seg(0, 100)], offsetSeconds: 0 });
    assert.equal(f(T + 100000), null);
});

test('user offsetSeconds is subtracted from placement', () => {
    const f = make({ segments: [seg(0, 100)], offsetSeconds: 2 });
    assert.equal(f(T + 30000), 28);
});

test('multi segment: second segment placed after cumulative duration of the first', () => {
    const f = make({ segments: [seg(0, 100), seg(130, 50)], offsetSeconds: 0 });
    assert.equal(f(T + 140000), 110);
});

test('multi segment: rotation gap between segments is null', () => {
    const f = make({ segments: [seg(0, 100), seg(130, 50)], offsetSeconds: 0 });
    assert.equal(f(T + 115000), null);
});

test('multi segment: first segment still placed from its own anchor', () => {
    const f = make({ segments: [seg(0, 100), seg(130, 50)], offsetSeconds: 0 });
    assert.equal(f(T + 99000), 99);
});

test('multi segment: before the first segment is null', () => {
    const f = make({ segments: [seg(10, 100), seg(200, 50)], offsetSeconds: 0 });
    assert.equal(f(T), null);
});

test('multi segment: past the last segment is null', () => {
    const f = make({ segments: [seg(0, 100), seg(130, 50)], offsetSeconds: 0 });
    assert.equal(f(T + 181000), null);
});

test('overlap: clock inside overlap resolves to the earlier segment', () => {
    const f = make({ segments: [seg(0, 100), seg(90, 50)], offsetSeconds: 0 });
    assert.equal(f(T + 95000), 95);
});

test('overlap: after the overlap the later segment is placed after cumulative duration', () => {
    const f = make({ segments: [seg(0, 100), seg(90, 50)], offsetSeconds: 0 });
    assert.equal(f(T + 110000), 120);
});

test('last segment duration extends to totalAudioSec when the file grew', async () => {
    const f = await make({ segments: [seg(0, 100), seg(130, 50)], offsetSeconds: 0, totalAudioSec: 180 });
    assert.equal(f(T + 185000), 155);
});

test('last segment totalAudioSec never shortens the probed duration', async () => {
    const f = await make({ segments: [seg(0, 100)], offsetSeconds: 0, totalAudioSec: 50 });
    assert.equal(f(T + 80000), 80);
});

test('no segments with startUtc: single-anchor fallback places from startUtc', () => {
    const f = make({ segments: [], startUtc: new Date(T), offsetSeconds: 0 });
    assert.equal(f(T + 42000), 42);
});

test('no segments and no startUtc: null', () => {
    const f = make({ segments: [], offsetSeconds: 0 });
    assert.equal(f(T), null);
});

test('single-anchor fallback ignores rotation gaps (characterizes hS4N2GA2 item 3, card gives no checkable expected value)', () => {
    const multi = make({ segments: [seg(0, 100), seg(130, 50)], startUtc: new Date(T), offsetSeconds: 0 });
    const fallback = make({ segments: [], startUtc: new Date(T), offsetSeconds: 0 });
    assert.equal(multi(T + 140000), 110);
    assert.equal(fallback(T + 140000), 140);
});
