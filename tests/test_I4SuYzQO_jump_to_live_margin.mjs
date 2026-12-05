import { test } from 'node:test';
import assert from 'node:assert/strict';
import { loadComponent } from './helpers/f1_globals.mjs';

const T = Date.parse('2026-10-04T13:00:00Z');
const el = () => ({ classList: { add() {}, remove() {}, toggle() {} }, addEventListener() {}, style: {}, dataset: {}, set value(v) {}, get value() { return ''; } });
const flush = () => new Promise((r) => setTimeout(r, 20));

async function makeHeader({ live = true, mse = true, settings = {}, E = 120, bufStart = 0, segDuration = 1, urls = [] } = {}) {
    const handlers = {};
    const timers = [];
    const clock = { now: 1000 };
    const messageBus = {
        on: (t, fn) => { (handlers[t] ||= []).push(fn); },
        emit: (t, d) => { (handlers[t] || []).forEach((fn) => fn(d)); },
        clockTime: null, isPlaying: true, isLive: live, speed: 1, duration: 0,
        send() {}, scheduleRender() {}, getCurrentOffset: () => 0,
    };
    const listeners = {};
    const box = { end: E, fed: E, start: bufStart, frameAtCalls: 0 };
    const ranges = { get length() { return 1; }, start: () => box.start, end: () => box.end };
    let audio;
    class Audio {
        constructor() {
            audio = this;
            this.currentTime = 0; this.paused = false; this.seeking = false; this.readyState = 4;
            this.playbackRate = 1; this.preservesPitch = true;
            this.buffered = ranges; this.seekable = ranges;
        }
        get duration() { return box.end; }
        addEventListener(t, fn) { (listeners[t] ||= []).push(fn); }
        pause() { this.paused = true; }
        play() { this.paused = false; return Promise.resolve(); }
    }
    const mux = {
        feed() { box.fed = box.end; }, ready: () => true, duration: () => box.fed, sampleRate: () => 48000,
        frameAt: (t) => { box.frameAtCalls++; return Math.floor(t * 48000 / 1024); },
        frameCount: () => Math.floor(box.fed * 48000 / 1024),
        init: () => new Uint8Array(1), frameTime: (i) => i * 1024 / 48000, segment: () => new Uint8Array(1),
    };
    const sb = { updating: false, buffered: ranges, addEventListener() {}, appendBuffer() {}, remove() {} };
    const ms = { addEventListener(t, fn) { if (t === 'sourceopen') queueMicrotask(fn); }, removeEventListener() {}, addSourceBuffer: () => sb };
    const win = { addEventListener() {}, SESSION_CONFIG: { sessionId: 'S1' }, F1_SETTINGS: settings };
    const globals = {
        messageBus, window: win,
        document: { getElementById: () => el(), addEventListener() {}, createElement: () => el(), visibilityState: 'visible', hidden: false },
        localStorage: { getItem: () => null, setItem() {} },
        Audio, performance: { now: () => clock.now },
        setTimeout: (fn, ms) => { timers.push({ fn, ms }); return timers.length; }, clearTimeout() {},
        MediaSource: mse ? Object.assign(function () { return ms; }, { isTypeSupported: () => true }) : undefined,
        AacFmp4: mse ? { create: () => mux } : undefined,
        URL: mse ? { createObjectURL: () => 'blob:x', revokeObjectURL() {} } : URL,
        fetch: async (u) => { urls.push(u); return { status: 206, arrayBuffer: async () => new ArrayBuffer(8) }; },
    };
    loadComponent('static/js/components/header.js', globals, { expose: false });
    handlers['session:audio'][0]({
        file: 'commentary.aac', start_utc: new Date(T).toISOString(), offset_seconds: 0,
        segments: [{ start_utc: new Date(T).toISOString(), duration: segDuration }],
    });
    await flush();
    const fire = (t) => (listeners[t] || []).forEach((fn) => fn());
    const seekTo = (audioSec) => {
        messageBus.clockTime = new Date(T + audioSec * 1000);
        messageBus.emit('state:seek-complete', {});
    };
    return { audio, box, timers, win, messageBus, handlers, fire, seekTo, clock };
}

test('AC16: a live clock inside a rotation gap between audio segments still pauses (gap)', async () => {
    const E = 120;
    const h = await makeHeader({ E });
    h.handlers['session:audio'][0]({
        file: 'commentary.aac', start_utc: new Date(T).toISOString(), offset_seconds: 0,
        segments: [{ start_utc: new Date(T).toISOString(), duration: 50 },
                   { start_utc: new Date(T + 80000).toISOString(), duration: 1 }],
    });
    const failed = [];
    h.messageBus.on('seek:failed', () => failed.push(1));
    h.seekTo(60);
    assert.deepEqual(failed, [1]);
    assert.equal(h.audio.paused, true);
});

test('AC15: a seek to an already buffered position lands exactly and does not re-window', async () => {
    const E = 120;
    const h = await makeHeader({ E });
    const calls = h.box.frameAtCalls;
    h.seekTo(E - 10);
    assert.ok(Math.abs(h.audio.currentTime - (E - 10)) < 1e-6, `placed at ${h.audio.currentTime}`);
    assert.equal(h.box.frameAtCalls, calls, 're-windowed a buffered seek');
});

test('AC15: an unbuffered seek re-windows as today', async () => {
    const E = 120;
    const h = await makeHeader({ E, bufStart: 60 });
    const calls = h.box.frameAtCalls;
    h.seekTo(20);
    assert.ok(h.box.frameAtCalls > calls, 'did not re-window');
    assert.ok(Math.abs(h.audio.currentTime - 20) < 1e-6);
});

test('AC16: live placement equals the pre-change client and the live poll schedule is the 200 ms long-poll floor', async () => {
    const E = 120;
    const h = await makeHeader({ E });
    h.seekTo(E - 0.01);
    assert.ok(Math.abs(h.audio.currentTime - (E - 0.01)) < 1e-6);
    assert.deepEqual(h.timers.map((t) => t.ms).filter((ms) => ms !== 500), [200]);
});

test('AC16: replay (isLive false) is unchanged: no margin, 3 s poll', async () => {
    const E = 120;
    const h = await makeHeader({ E, live: false });
    h.seekTo(E - 0.01);
    assert.ok(Math.abs(h.audio.currentTime - (E - 0.01)) < 1e-6);
    assert.deepEqual(h.timers.map((t) => t.ms).filter((ms) => ms !== 500), [3000]);
});

test('S1 / AC2: live polls at 200 ms', async () => {
    const h = await makeHeader({ E: 120 });
    assert.deepEqual(h.timers.map((t) => t.ms).filter((ms) => ms !== 500), [200]);
});

test('AC17: the non-MSE fallback path is unaffected (no margin)', async () => {
    const E = 120;
    const h = await makeHeader({ E, mse: false, segDuration: 200 });
    assert.equal(h.audio.src, '/api/v1/livetiming/audio/S1');
    h.seekTo(E - 0.01);
    assert.ok(Math.abs(h.audio.currentTime - (E - 0.01)) < 1e-6);
});

test('card eh6FD1Sv: the live poll asks the server to hold the request (wait=15)', async () => {
    const urls = [];
    await makeHeader({ E: 120, urls });
    assert.ok(urls.length > 0);
    assert.ok(urls.every((u) => /[?&]wait=15$/.test(u)), urls.join());
});

test('card eh6FD1Sv: the replay poll sends no wait', async () => {
    const urls = [];
    await makeHeader({ E: 120, urls, live: false });
    assert.ok(urls.length > 0);
    assert.ok(urls.every((u) => !/wait=/.test(u)), urls.join());
});
