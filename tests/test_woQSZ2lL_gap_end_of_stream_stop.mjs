import { test } from 'node:test';
import assert from 'node:assert/strict';
import { loadComponent } from './helpers/f1_globals.mjs';

const T = Date.parse('2026-10-04T13:00:00Z');
const E = 120;
const END = 100;
const el = () => ({ classList: { add() {}, remove() {}, toggle() {} }, addEventListener() {}, style: {}, dataset: {}, set value(v) {}, get value() { return ''; } });
const flush = () => new Promise((r) => setTimeout(r, 20));

async function makeHeader({ live, light = null, rafs = [] }) {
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
        document: { getElementById: (id) => (id === 'audioStatusLight' && light ? light : el()), addEventListener() {}, createElement: () => el(), visibilityState: 'visible', hidden: false },
        localStorage: { getItem: () => null, setItem() {} },
        requestAnimationFrame: (fn) => { rafs.push(fn); return rafs.length; }, Audio, performance: { now: () => clock.now },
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

function makeLight() {
    const light = { dataset: {}, cls: new Set() };
    light.classList = {
        add: (...c) => c.forEach((x) => light.cls.add(x)),
        remove: (...c) => c.forEach((x) => light.cls.delete(x)),
        toggle() {},
    };
    return light;
}

function paintLight(h, rafs) {
    h.messageBus.emit('playback:status', { status: 'playing', isPlaying: true, finished: false });
    rafs[rafs.length - 1]();
}

for (const live of [false, true]) {
    const kind = live ? 'live' : 'replay';

    test(`${kind}: AC6 the status light is neutral once the audio is stopped at the end`, async () => {
        const light = makeLight();
        const rafs = [];
        const h = await makeHeader({ live, light, rafs });
        placeAt(h, 50);
        for (let k = 1; k <= 4; k++) tick(h, 50 + k * 0.25, END);
        paintLight(h, rafs);
        assert.ok(['green', 'yellow', 'red'].includes(light.dataset.cls), `light while playing: ${light.dataset.cls}`);
        placeAt(h, END);
        frozen(h, 12);
        assert.equal(h.audio.paused, true);
        paintLight(h, rafs);
        assert.equal(light.dataset.cls, '', 'status light not neutral while stopped');
        assert.equal(light.cls.size, 0);
    });

    test(`${kind}: AC1 the finished flag stops audio at the end without waiting for the hold`, async () => {
        const h = await makeHeader({ live });
        placeAt(h, END);
        h.messageBus.finished = true;
        frozen(h, 1);
        assert.equal(h.audio.paused, true, 'finished at the end did not stop audio');
        const sets = h.log.sets.length;
        frozen(h, 5);
        assert.equal(h.log.sets.length, sets);
        assert.equal(h.log.plays, 0);
    });

    test(`${kind}: AC5 the finished flag away from the end never stops audio`, async () => {
        const h = await makeHeader({ live });
        placeAt(h, 60);
        h.messageBus.finished = true;
        frozen(h, 12, 60, END);
        assert.equal(h.audio.paused, false);
    });

    test(`${kind}: AC5 a long freeze more than one second before the end never stops audio`, async () => {
        const h = await makeHeader({ live });
        placeAt(h, END - 1.5);
        frozen(h, 15, END - 1.5, END);
        assert.equal(h.audio.paused, false);
    });

    test(`${kind}: AC1 boundary: a freeze exactly one second before the end stops audio`, async () => {
        const h = await makeHeader({ live });
        placeAt(h, END - 1);
        frozen(h, 12, END - 1, END);
        assert.equal(h.audio.paused, true);
    });

    test(`${kind}: AC1 an offset past the duration, frozen, stops audio`, async () => {
        const h = await makeHeader({ live });
        placeAt(h, END + 3);
        frozen(h, 12, END + 3, END);
        assert.equal(h.audio.paused, true);
    });

    test(`${kind}: AC5 clock updates without a usable offset or duration never stop audio`, async () => {
        const h = await makeHeader({ live });
        placeAt(h, END);
        const bad = [{}, { offset: '100', duration: END }, { offset: END }, { offset: END, duration: 0 }, { offset: END, duration: -5 }];
        for (let k = 0; k < 60; k++) {
            h.clock.now += 250;
            h.messageBus.emit('clock:update', bad[k % bad.length]);
        }
        assert.equal(h.audio.paused, false);
    });

    test(`${kind}: AC2 a state reset clears a stop even if the clock stays frozen`, async () => {
        const h = await makeHeader({ live });
        placeAt(h, END);
        frozen(h, 12);
        assert.equal(h.audio.paused, true);
        h.messageBus.emit('state:reset', {});
        tick(h, END, END);
        assert.equal(h.audio.paused, false, 'reset did not clear the stop');
    });

    test(`${kind}: AC3 a stopped end never re-arms the autoplay unlock when play is pressed`, async () => {
        const h = await makeHeader({ live });
        placeAt(h, END);
        frozen(h, 12);
        h.messageBus.emit('playback:status', { status: 'playing', isPlaying: true, finished: false });
        await flush();
        assert.equal(h.log.plays, 0);
        assert.equal(h.audio.paused, true);
    });
}
