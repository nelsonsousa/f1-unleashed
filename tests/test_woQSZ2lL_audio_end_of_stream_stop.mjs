import { test } from 'node:test';
import assert from 'node:assert/strict';
import { loadComponent } from './helpers/f1_globals.mjs';

const T = Date.parse('2026-10-04T13:00:00Z');
const E = 120;
const END = 100;
const el = () => ({ classList: { add() {}, remove() {}, toggle() {} }, addEventListener() {}, style: {}, dataset: {}, set value(v) {}, get value() { return ''; } });
const flush = () => new Promise((r) => setTimeout(r, 20));

async function makeHeader({ live }) {
    const handlers = {};
    const timers = [];
    const clock = { now: 1000 };
    const messageBus = {
        on: (t, fn) => { (handlers[t] ||= []).push(fn); },
        emit: (t, d) => { (handlers[t] || []).forEach((fn) => fn(d)); },
        clockTime: null, isPlaying: true, isLive: live, speed: 1, duration: 0, finished: false,
        send() {}, scheduleRender() {}, getCurrentOffset: () => 0,
    };
    const listeners = {};
    const box = { end: E, fed: E };
    const ranges = { get length() { return 1; }, start: () => 0, end: () => box.end };
    const log = { sets: [], plays: 0 };
    let audio;
    class Audio {
        constructor() {
            audio = this;
            this._t = 0;
            this.paused = false; this.seeking = false; this.readyState = 4;
            this.playbackRate = 1; this.preservesPitch = true;
            this.buffered = ranges; this.seekable = ranges;
        }
        get currentTime() { return this._t; }
        set currentTime(v) { log.sets.push(v); this._t = v; }
        get duration() { return box.end; }
        addEventListener(t, fn) { (listeners[t] ||= []).push(fn); }
        pause() { this.paused = true; }
        play() { log.plays++; this.paused = false; return Promise.resolve(); }
    }
    const mux = {
        feed() { box.fed = box.end; }, ready: () => true, duration: () => box.fed, sampleRate: () => 48000,
        frameAt: (t) => Math.floor(t * 48000 / 1024),
        frameCount: () => Math.floor(box.fed * 48000 / 1024),
        init: () => new Uint8Array(1), frameTime: (i) => i * 1024 / 48000, segment: () => new Uint8Array(1),
    };
    const sb = { updating: false, buffered: ranges, addEventListener() {}, appendBuffer() {}, remove() {} };
    const ms = { addEventListener(t, fn) { if (t === 'sourceopen') queueMicrotask(fn); }, removeEventListener() {}, addSourceBuffer: () => sb };
    const win = { addEventListener() {}, SESSION_CONFIG: { sessionId: 'S1' }, F1_SETTINGS: {} };
    const globals = {
        messageBus, window: win,
        document: { getElementById: () => el(), addEventListener() {}, createElement: () => el(), visibilityState: 'visible', hidden: false },
        localStorage: { getItem: () => null, setItem() {} },
        Audio, performance: { now: () => clock.now },
        setTimeout: (fn, ms) => { timers.push({ fn, ms }); return timers.length; }, clearTimeout() {},
        MediaSource: Object.assign(function () { return ms; }, { isTypeSupported: () => true }),
        AacFmp4: { create: () => mux },
        URL: { createObjectURL: () => 'blob:x', revokeObjectURL() {} },
        fetch: async () => ({ status: 206, arrayBuffer: async () => new ArrayBuffer(8) }),
    };
    loadComponent('static/js/components/header.js', globals, { expose: false });
    handlers['session:audio'][0]({
        file: 'commentary.aac', start_utc: new Date(T).toISOString(), offset_seconds: 0,
        segments: [{ start_utc: new Date(T).toISOString(), duration: 1 }],
    });
    await flush();
    const h = { audio, box, timers, win, messageBus, handlers, listeners, clock, log };
    if (live) {
        h.box.end += 2.56;
        h.clock.now += 200;
        await timers.filter((x) => x.ms !== 500).pop().fn();
        await flush();
        h.clock.now += 200;
        await timers.filter((x) => x.ms !== 500).pop().fn();
        await flush();
    }
    return h;
}

function tick(h, offset, duration, ms = 250) {
    h.clock.now += ms;
    if (!h.audio.paused) h.audio._t += ms / 1000;
    h.messageBus.clockTime = new Date(T + offset * 1000);
    h.messageBus.emit('clock:update', { offset, duration });
}

function placeAt(h, offset) {
    h.messageBus.emit('state:reset', {});
    h.messageBus.clockTime = new Date(T + offset * 1000);
    h.messageBus.emit('state:seek-complete', {});
    h.log.sets.length = 0;
    h.log.plays = 0;
}

function frozen(h, seconds, offset = END, duration = END) {
    for (let t = 0; t < seconds; t += 0.25) tick(h, offset, duration);
}

for (const live of [false, true]) {
    const kind = live ? 'live' : 'replay';

    test(`${kind}: playhead frozen at the end of the stream stops audio and no further seeks follow`, async () => {
        const h = await makeHeader({ live });
        placeAt(h, END);
        frozen(h, 12);
        assert.equal(h.audio.paused, true, 'audio still playing at the end of the stream');
        const setsAtStop = h.log.sets.length;
        frozen(h, 10);
        assert.equal(h.log.sets.length, setsAtStop, 'audio re-sought after it should have stopped');
        assert.equal(h.log.plays, 0, 'audio restarted');
    });

    test(`${kind}: a seek away from the end resumes normal playback`, async () => {
        const h = await makeHeader({ live });
        placeAt(h, END);
        frozen(h, 12);
        assert.equal(h.audio.paused, true);
        placeAt(h, 50);
        tick(h, 50, END);
        assert.equal(h.audio.paused, false, 'still stopped after seeking away');
        assert.ok(Math.abs(h.audio.currentTime - 50) < 0.5, `placed at ${h.audio.currentTime}`);
        for (let k = 1; k <= 8; k++) tick(h, 50 + k * 0.25, END);
        assert.equal(h.audio.paused, false);
        assert.equal(h.log.sets.length, 0, `unexpected extra seeks ${h.log.sets}`);
    });

    test(`${kind}: pressing play at the very end does not restart or loop the audio`, async () => {
        const h = await makeHeader({ live });
        placeAt(h, END);
        frozen(h, 12);
        h.messageBus.isPlaying = false;
        h.messageBus.emit('playback:status', { status: 'paused', isPlaying: false, finished: true });
        h.log.sets.length = 0;
        h.messageBus.isPlaying = true;
        h.messageBus.emit('playback:status', { status: 'playing', isPlaying: true, finished: false });
        frozen(h, 10);
        assert.equal(h.audio.paused, true, 'audio played after pressing play at the end');
        assert.equal(h.log.sets.length, 0, 'audio seeks after pressing play at the end');
        assert.equal(h.log.plays, 0);
    });

    test(`${kind}: guard: a clock stall shorter than the end hold does not stop audio`, async () => {
        const h = await makeHeader({ live });
        placeAt(h, END);
        frozen(h, 2.5);
        assert.equal(h.audio.paused, false);
    });

    test(`${kind}: guard: a clock that keeps advancing near the end never stops audio`, async () => {
        const h = await makeHeader({ live });
        placeAt(h, 80);
        for (let k = 1; k <= 80; k++) tick(h, 80 + k * 0.25, 80 + k * 0.25);
        assert.equal(h.audio.paused, false);
        assert.equal(h.log.sets.length, 0);
    });

    test(`${kind}: a feed that returns after the stop (clock advances again) resumes audio`, async () => {
        const h = await makeHeader({ live });
        placeAt(h, END);
        frozen(h, 12);
        assert.equal(h.audio.paused, true);
        h.box.end = E + 30;
        for (let k = 1; k <= 4; k++) tick(h, END + k * 0.25, END + k * 0.25);
        assert.equal(h.audio.paused, false, 'audio stayed stopped after the clock moved again');
    });
}

test('live: audio stopped at the end of the stream stays stopped through waiting and stalled events', async () => {
    const h = await makeHeader({ live: true });
    placeAt(h, END);
    frozen(h, 12);
    assert.equal(h.audio.paused, true);
    h.listeners.waiting.forEach((fn) => fn());
    h.listeners.stalled.forEach((fn) => fn());
    assert.equal(h.audio.paused, true);
});
