import { test } from 'node:test';
import assert from 'node:assert/strict';
import { loadComponent } from './helpers/f1_globals.mjs';

const T = Date.parse('2026-10-04T13:00:00Z');
const el = () => ({ classList: { add() {}, remove() {}, toggle() {} }, addEventListener() {}, style: {}, dataset: {}, set value(v) {}, get value() { return ''; } });
const flush = () => new Promise((r) => setTimeout(r, 20));

async function makeHeader({ live = true, mse = true, settings = {}, E = 120, bufStart = 0, segDuration = 1, urls = [], respond = null, fetchDelayMs = 0 } = {}) {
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
        fetch: async (u) => {
            urls.push(u);
            clock.now += fetchDelayMs;
            return respond ? respond(u) : { status: 206, arrayBuffer: async () => new ArrayBuffer(8) };
        },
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

async function nextPoll(h, advanceMs = 0) {
    h.clock.now += advanceMs;
    const t = h.timers.filter((x) => x.ms !== 500).pop();
    await t.fn();
    await flush();
}

const pollDelays = (h) => h.timers.map((t) => t.ms).filter((ms) => ms !== 500);

test('990 AC1: a live MSE poll carries wait=15 with default settings', async () => {
    const urls = [];
    await makeHeader({ E: 120, urls });
    assert.ok(urls.length > 0);
    assert.ok(urls.every((u) => /[?&]wait=15$/.test(u)), urls.join());
});

test('990 AC1: a live poll carries wait=15 with no settings object at all', async () => {
    const urls = [];
    await makeHeader({ E: 120, urls, settings: undefined });
    assert.ok(urls.length > 0);
    assert.ok(urls.every((u) => /[?&]wait=15$/.test(u)), urls.join());
});

test('990 AC1: a live poll carries wait=15 with the retired audio.adaptiveBuffer false (or true) in the user settings', async () => {
    for (const adaptiveBuffer of [false, true]) {
        const urls = [];
        await makeHeader({ E: 120, urls, settings: { audio: { adaptiveBuffer } } });
        assert.ok(urls.length > 0);
        assert.ok(urls.every((u) => /[?&]wait=15$/.test(u)), urls.join());
    }
});

test('990 AC2: after a held response the next live poll is scheduled at once', async () => {
    const h = await makeHeader({ E: 120, fetchDelayMs: 5000 });
    await nextPoll(h);
    assert.equal(pollDelays(h).slice(-1)[0], 0);
});

test('990 AC2: after an instant live response the next poll honours the 200 ms floor', async () => {
    const h = await makeHeader({ E: 120 });
    assert.deepEqual(pollDelays(h), [200]);
    await nextPoll(h);
    assert.equal(pollDelays(h).slice(-1)[0], 200);
});

test('990 AC2: a live response taking 50 ms leaves 150 ms of the floor', async () => {
    const h = await makeHeader({ E: 120, fetchDelayMs: 50 });
    assert.equal(pollDelays(h)[0], 150);
});

test('990 AC2: a live 416 keeps the poll loop going with wait=15', async () => {
    const urls = [];
    const h = await makeHeader({ E: 120, urls, respond: () => ({ status: 416 }), fetchDelayMs: 3000 });
    const before = h.timers.length;
    await nextPoll(h);
    assert.ok(h.timers.length > before, 'poll loop stopped after a live 416');
    assert.ok(urls.every((u) => /[?&]wait=15$/.test(u)));
});

test('990 AC3: replay sends no wait and polls every 3000 ms', async () => {
    const urls = [];
    const h = await makeHeader({ E: 120, live: false, urls });
    assert.ok(urls.length > 0);
    assert.ok(urls.every((u) => !/wait=/.test(u)), urls.join());
    assert.deepEqual(pollDelays(h), [3000]);
    await nextPoll(h);
    assert.equal(pollDelays(h).slice(-1)[0], 3000);
});

test('990 AC3: replay 416 stops the poll loop', async () => {
    const urls = [];
    const h = await makeHeader({ E: 120, live: false, urls, respond: () => ({ status: 416 }) });
    assert.equal(urls.length, 1);
    assert.equal(h.timers.filter((x) => x.ms === 3000 || x.ms === 200).length, 0);
});

test('990 AC4: live placement is exact: a jump to the live edge lands at the clock position', async () => {
    const E = 120;
    const h = await makeHeader({ E });
    h.seekTo(E - 0.01);
    assert.ok(Math.abs(h.audio.currentTime - (E - 0.01)) < 1e-6);
});

test('990 AC4: a live starvation event neither pauses the audio nor changes the playback rate', async () => {
    const h = await makeHeader({ E: 120 });
    h.seekTo(h.box.end - 0.01);
    h.fire('playing');
    h.audio.currentTime = h.box.end - 0.05;
    h.clock.now += 5000;
    h.fire('waiting');
    assert.equal(h.audio.paused, false);
    assert.equal(h.audio.playbackRate, 1);
});

test('990 AC5: the retired controller leaves no global behind', async () => {
    const h = await makeHeader({ E: 120 });
    assert.equal(h.win.f1audioStats, undefined);
});
