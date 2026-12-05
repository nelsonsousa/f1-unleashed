import { test } from 'node:test';
import assert from 'node:assert/strict';
import { loadComponent } from './helpers/f1_globals.mjs';

function element() {
    const classes = new Set();
    return {
        classes,
        classList: {
            add: (c) => classes.add(c),
            remove: (c) => classes.delete(c),
            toggle: (c, on) => ((on === undefined ? !classes.has(c) : on) ? classes.add(c) : classes.delete(c)),
            contains: (c) => classes.has(c),
        },
        addEventListener() {}, style: {}, dataset: {}, value: '',
    };
}

function loadHeader() {
    const handlers = {};
    const elements = {};
    const byId = (id) => (elements[id] ||= element());
    const audios = [];
    class Audio {
        constructor() { this.volume = 1; this.paused = true; this.buffered = { length: 0 }; audios.push(this); }
        addEventListener() {}
        play() { return Promise.resolve(); }
        pause() {}
    }
    const window = { addEventListener() {}, SESSION_CONFIG: { sessionId: 'S1' }, F1_SETTINGS: {} };
    const messageBus = {
        on: (t, fn) => { (handlers[t] ||= []).push(fn); },
        emit() {}, send() {}, scheduleRender() {}, getCurrentOffset: () => 0,
        clockTime: null, isPlaying: false, isLive: false, speed: 1,
    };
    loadComponent('static/js/components/header.js', {
        messageBus, window,
        document: { getElementById: byId, addEventListener() {}, createElement: element },
        localStorage: { getItem: () => null, setItem() {} },
        Audio, MediaSource: undefined, performance: { now: () => 0 },
    }, { expose: false });
    return {
        button: byId('muteBtn'),
        audios,
        audioInfo: (info) => handlers['session:audio'][0](info),
        toggle: () => window.F1Unleashed.audio.toggleMute(),
    };
}

test('mute button shows muted as soon as the header loads', () => {
    const h = loadHeader();
    assert.equal(h.button.classes.has('muted'), true);
});

test('mute button still shows muted for a session whose audio info has no file', () => {
    const h = loadHeader();
    h.audioInfo({});
    assert.equal(h.button.classes.has('muted'), true);
});

test('the first toggle before audio arrives unmutes both the button and the audio created later', () => {
    const h = loadHeader();
    h.toggle();
    assert.equal(h.button.classes.has('muted'), false);
    h.audioInfo({ file: 'c.aac' });
    assert.equal(h.button.classes.has('muted'), false);
    assert.equal(h.audios[0].volume, 0.8);
});

test('audio created while muted is silent and the button shows muted', () => {
    const h = loadHeader();
    h.audioInfo({ file: 'c.aac' });
    assert.equal(h.button.classes.has('muted'), true);
    assert.equal(h.audios[0].volume, 0);
});
