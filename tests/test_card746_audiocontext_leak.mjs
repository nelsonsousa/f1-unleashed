import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const here = dirname(fileURLToPath(import.meta.url));
const fullSrc = readFileSync(join(here, '..', 'static', 'js', 'components', 'header.js'), 'utf8');

const startMarker = '    function initAudio(audioInfo) {';
const endMarker = '\n    F1Unleashed.audio.resetAudioToSync = function';
const startIdx = fullSrc.indexOf(startMarker);
const endIdx = fullSrc.indexOf(endMarker);
assert.ok(startIdx !== -1, 'expected to find initAudio() in header.js');
assert.ok(endIdx !== -1, 'expected to find the end-of-Audio-Commentary-section marker in header.js');
const block = fullSrc.slice(startIdx, endIdx);

function makeAudioEl() {
    const listeners = {};
    return {
        addEventListener(evt, fn) { (listeners[evt] = listeners[evt] || []).push(fn); },
        removeEventListener() {},
        paused: true,
        pause() { this.paused = true; this.pauseCalls = (this.pauseCalls || 0) + 1; },
        play() { this.paused = false; return Promise.resolve(); },
        volume: 1,
        preload: '',
        loop: false,
        currentTime: 0,
        _listeners: listeners,
    };
}

function makeHarness() {
    const state = { audio: {}, liveInterval: null, maxReceivedOffset: 0 };
    const pageListeners = {};
    const fakeWindow = {
        location: { search: '?session=test-session' },
        addEventListener(evt, fn) { (pageListeners[evt] = pageListeners[evt] || []).push(fn); },
    };
    const audioEl = makeAudioEl();
    function Audio() { return audioEl; }
    const messageBus = { clockTime: null, isPlaying: false, speed: 1 };
    const F1Unleashed = { config: { sessionId: 'test-session' }, messageBus, audio: {}, playback: {}, ui: {}, settings: {}, dev: {} };
    const fakeDocument = {
        getElementById() { return null; },
        activeElement: null,
    };
    const fn = new Function(
        'state', 'document', 'window', 'messageBus', 'F1Unleashed', 'Audio', 'updateMuteButton', 'armAudioUnlock',
        'atel', 'bufSnap', 'updateAudioDelayInput', 'mseAudioSupported', 'startMseAudio', 'placeAudioAtClock', 'syncAudio',
        block + '\nreturn { initAudio: initAudio };'
    );
    const harness = fn(
        state, fakeDocument, fakeWindow, messageBus, F1Unleashed, Audio, () => {}, () => {},
        () => {}, () => ({}), () => {}, () => false, () => {}, () => {}, () => {}
    );
    return { initAudio: harness.initAudio, state, window: fakeWindow, audioEl, pageListeners };
}

const AUDIO_INFO = { file: 'commentary.aac', start_utc: '2026-01-01T00:00:00Z', segments: [] };

test('initAudio() registers a pagehide/beforeunload cleanup listener for the audio pipeline', () => {
    const { initAudio, pageListeners } = makeHarness();
    initAudio(AUDIO_INFO);
    const hasCleanupListener = Boolean(pageListeners.pagehide || pageListeners.beforeunload);
    assert.equal(
        hasCleanupListener, true,
        'expected header.js to register a pagehide/beforeunload listener that tears down ' +
        'the audio pipeline on navigate-away — none was registered'
    );
});

test('navigating away (pagehide) pauses the still-buffering audio element', () => {
    const { initAudio, audioEl, pageListeners } = makeHarness();
    initAudio(AUDIO_INFO);
    audioEl.paused = false;

    (pageListeners.pagehide || []).forEach((fn) => fn({ persisted: false }));

    assert.equal(
        audioEl.paused, true,
        'expected the audio element to be paused on pagehide so it stops buffering/decoding ' +
        'once the page is navigated away from — it was left playing, which is the leak'
    );
});

test('sanity: initAudio() does still construct the Audio element and set src (confirms the harness exercises the real leaking code path)', () => {
    const { initAudio, audioEl, state } = makeHarness();
    initAudio(AUDIO_INFO);
    assert.equal(state.audio.element, audioEl);
    assert.equal(audioEl.src, '/api/v1/livetiming/audio/test-session');
});
