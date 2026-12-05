import { test } from 'node:test';
import assert from 'node:assert/strict';
import { loadFile } from './helpers/load_file.mjs';
import { loadComponent as loadWithNamespace } from './helpers/f1_globals.mjs';
import { makeBus, makeWindow, oldGlobals, flush } from './helpers/f1_815B.mjs';

function fakeEl() {
    const classes = new Set();
    return {
        className: '', textContent: '', title: '', hidden: false, style: {}, dataset: {}, value: '',
        classList: {
            add: (...c) => c.forEach((x) => classes.add(x)),
            remove: (...c) => c.forEach((x) => classes.delete(x)),
            toggle: (c, force) => { const on = force === undefined ? !classes.has(c) : force; if (on) classes.add(c); else classes.delete(c); return on; },
            contains: (c) => classes.has(c),
        },
        removeAttribute() {}, setAttribute() {}, addEventListener() {}, appendChild() {},
        querySelector: () => null, querySelectorAll: () => [], closest: () => null,
    };
}

function fakeDocument() {
    const els = {};
    const listeners = {};
    return {
        els, listeners,
        getElementById: (id) => (els[id] || (els[id] = fakeEl())),
        querySelectorAll: () => [],
        querySelector: () => null,
        createElement: () => fakeEl(),
        addEventListener: (type, fn) => { (listeners[type] || (listeners[type] = [])).push(fn); },
        body: fakeEl(),
    };
}

const SCRIPTS = {
    'static/js/utils/html_escape.js': 'html_escape',
    'static/js/components/header.js': 'header',
    'static/js/components/status_footer.js': 'status_footer',
    'static/js/components/player_help.js': 'player_help',
    'static/js/settings.js': 'settings',
    'static/js/components/map_status.js': 'map_status',
    'static/js/components/tiles/track_map.js': 'track_map',
    'static/js/components/tiles/weather_radar.js': 'weather_radar',
    'static/js/components/tiles/race_control.js': 'race_control',
    'static/js/components/tiles/standings.js': 'standings',
    'static/js/components/tiles/telemetry.js': 'telemetry',
    'static/js/components/tiles/pit_strategy.js': 'pit_strategy',
    'static/js/home.js': 'home',
};

function loadComponent(rel, { bus, session = { sessionId: 'S1', sessionType: 'race' }, extra = {}, windowExtra = {} } = {}) {
    const b = bus || makeBus();
    const { win, written } = makeWindow({ SESSION_CONFIG: session, ...windowExtra });
    const g = oldGlobals({ bus: b, win, document: fakeDocument(), extra });
    const exported = loadWithNamespace(rel, g, { expose: false });
    return { bus: b, win, written, globals: g, exported };
}

test('AC-B1 inventory: no script writes an application name on window any more (the old window names are gone)', async () => {
    for (const [rel] of Object.entries(SCRIPTS)) {
        const h = loadComponent(rel);
        await flush();
        assert.deepEqual([...h.written].filter((k) => k !== 'F1Unleashed').sort(), [], rel);
    }
});

test('AC-B2 inventory: segment layout is published only when standings finds a layout to publish', () => {
    const h = loadComponent('static/js/components/tiles/standings.js');
    assert.equal('SEGMENT_LAYOUT' in h.win, false);
});

test('AC-B15 dev aids and dead API are present after header.js loads, and f1audioStats stays absent', () => {
    const h = loadComponent('static/js/components/header.js');
    const ns = h.win.F1Unleashed;
    for (const [group, name] of [['dev', 'setSpeed'], ['dev', 'placeAudio'], ['dev', 'syncDrift'], ['audio', 'availableNow']]) {
        assert.equal(typeof ns[group][name], 'function', name);
    }
    assert.equal(h.win.f1audioStats, undefined);
});

test('AC-B15 object-shaped exports keep their member names', () => {
    const tm = loadComponent('static/js/components/tiles/track_map.js');
    assert.deepEqual(Object.keys(tm.win.F1Unleashed.tiles.trackMap).sort(),
        ['getTrackMetadata', 'mountMini', 'positionBuffers', 'repositionCompass', 'setMiniFocus', 'setTrackRain', 'unmountMini']);
    const tel = loadComponent('static/js/components/tiles/telemetry.js');
    assert.deepEqual(Object.keys(tel.win.F1Unleashed.tiles.dashboard).sort(), ['focus', 'select']);
    assert.equal(typeof tel.win.F1Unleashed.dev.telemetryToggleLap, 'function');
    const ms = loadComponent('static/js/components/map_status.js');
    assert.deepEqual(Object.keys(ms.win.F1Unleashed.tiles.mapStatus).sort(), ['refresh', 'report', 'view']);
});

test('AC-B5 map_status disables itself silently when messageBus is absent (the absent case other tests rely on)', () => {
    const { win } = makeWindow();
    const g = oldGlobals({ win, document: fakeDocument() });
    delete g.messageBus;
    loadWithNamespace('static/js/components/map_status.js', g, { expose: false });
    assert.equal(win.F1Unleashed.tiles.mapStatus, undefined);
});

test('D9 applyAudioDelay and adjustAudioOffset do not exist until the first session:audio message', async () => {
    const h = loadComponent('static/js/components/header.js');
    assert.equal(h.win.F1Unleashed.audio.applyAudioDelay, undefined);
    assert.equal(h.win.F1Unleashed.audio.adjustAudioOffset, undefined);
    h.bus.emit('session:audio', { file: 'c.aac', start_utc: '2026-09-06T13:00:00Z', offset_seconds: 0, segments: [] });
    await flush();
    assert.equal(typeof h.win.F1Unleashed.audio.applyAudioDelay, 'function');
    assert.equal(typeof h.win.F1Unleashed.audio.adjustAudioOffset, 'function');
});

function loadBase({ win = {}, fetchImpl, ns } = {}) {
    const document = fakeDocument();
    const warnings = [];
    const sockets = [];
    class WS { constructor(url) { this.url = url; this.readyState = 1; sockets.push(this); } send() {} close() {} }
    WS.OPEN = 1;
    const window = { location: { protocol: 'http:', host: 'f1.test', search: '' }, ...win };
    const base = loadWithNamespace('static/js/base.js', {
        document, window, WebSocket: WS, URLSearchParams,
        ...(ns ? { F1Unleashed: ns } : {}),
        fetch: fetchImpl || (async () => { throw new Error('no network'); }),
        console: { log() {}, warn: (...a) => warnings.push(a), error() {} },
    });
    return { base, ns: window.F1Unleashed, document, window, warnings, sockets };
}

test('base.js messageBus carries the members the other scripts read', () => {
    const { ns } = loadBase();
    const bus = ns.messageBus;
    for (const fn of ['on', 'off', 'emit', 'send', 'scheduleRender', 'getCurrentOffset', 'connect']) {
        assert.equal(typeof bus[fn], 'function', fn);
    }
    assert.equal(bus.clockTime, null);
    assert.equal(bus.startTime, null);
    assert.equal(bus.duration, 0);
    assert.equal(bus.gmtOffset, null);
    assert.equal(bus.isPlaying, false);
    assert.equal(bus.finished, false);
    assert.equal(bus.isLive, false);
    assert.equal(bus.restoring, false);
    assert.equal(bus.speed, 1);
});

test('namespace.js creates the namespace once, with a qualifying config default, and leaves an existing namespace alone', () => {
    const win = {};
    loadFile('static/js/utils/namespace.js', { window: win }, { expose: false });
    assert.deepEqual(win.F1Unleashed.config, { sessionId: null, sessionType: 'qualifying' });
    for (const sub of ['settings', 'playback', 'audio', 'ui', 'tiles', 'home', 'dev']) assert.equal(typeof win.F1Unleashed[sub], 'object', sub);
    const first = win.F1Unleashed;
    loadFile('static/js/utils/namespace.js', { window: win }, { expose: false });
    assert.equal(win.F1Unleashed, first);
});

test('base.js team colours start empty and are reassigned after the fetch (readers must read live)', async () => {
    const ok = loadBase({ fetchImpl: async () => ({ ok: true, json: async () => ({ byCarNumber: { 44: '#112233' }, default: '#445566' }) }) });
    assert.deepEqual(ok.ns.colors.team, {});
    assert.equal(ok.ns.colors.defaultCar, '#888888');
    await ok.document.listeners.DOMContentLoaded[0]();
    assert.deepEqual(ok.ns.colors.team, { 44: '#112233' });
    assert.equal(ok.ns.colors.defaultCar, '#445566');
});

test('base.js team colours stay untouched on a non-ok response and on a thrown fetch', async () => {
    const notOk = loadBase({ fetchImpl: async () => ({ ok: false }) });
    await notOk.document.listeners.DOMContentLoaded[0]();
    assert.deepEqual(notOk.ns.colors.team, {});
    assert.equal(notOk.ns.colors.defaultCar, '#888888');
    const thrown = loadBase();
    await thrown.document.listeners.DOMContentLoaded[0]();
    assert.deepEqual(thrown.ns.colors.team, {});
    assert.equal(thrown.warnings.length, 1);
});

test('base.js without a session id emits an error and never connects; with one it connects', async () => {
    const none = loadBase();
    const errors = [];
    none.ns.messageBus.on('error', (d) => errors.push(d.message));
    await none.document.listeners.DOMContentLoaded[0]();
    assert.equal(errors.length, 1);
    assert.match(errors[0], /^No session specified/);
    assert.equal(none.sockets.length, 0);
    const some = loadBase({ ns: { config: { sessionId: 'S9', sessionType: 'race' } } });
    await some.document.listeners.DOMContentLoaded[0]();
    assert.equal(some.sockets.length, 1);
});

test('base.js togglePlayPause sends play or pause and calls resetAudioToSync only when it is a function', () => {
    const calls = [];
    const h = loadBase({ ns: { audio: { resetAudioToSync: () => calls.push('reset') } } });
    const sent = [];
    h.ns.messageBus.send = (m) => sent.push(m);
    h.base.togglePlayPause();
    h.ns.messageBus.isPlaying = true;
    h.base.togglePlayPause();
    assert.deepEqual(sent, [{ cmd: 'play' }, { cmd: 'pause' }]);
    assert.deepEqual(calls, ['reset', 'reset']);
    const bare = loadBase();
    bare.ns.messageBus.send = () => {};
    assert.doesNotThrow(() => bare.base.togglePlayPause());
});

test('base.js seekToOffset emits seek:start then sends; seekLive targets the duration, or 0 when unknown', () => {
    const h = loadBase();
    const sent = [];
    const events = [];
    h.ns.messageBus.send = (m) => sent.push(m);
    h.ns.messageBus.on('seek:start', (d) => events.push(d));
    h.base.seekToOffset(12);
    assert.deepEqual(events, [{ offset: 12 }]);
    assert.deepEqual(sent, [{ cmd: 'seek', offset: 12 }]);
    h.base.seekLive();
    assert.deepEqual(sent[1], { cmd: 'seek', offset: 0 });
    h.ns.messageBus.duration = 900;
    h.base.seekLive();
    assert.deepEqual(sent[2], { cmd: 'seek', offset: 900 });
});

test('base.js keyboard M calls F1Unleashed.audio.toggleMute only when it is a function and no modifier is held', () => {
    const calls = [];
    const h = loadBase({ ns: { audio: { toggleMute: () => calls.push('mute') } } });
    const key = (k, extra = {}) => h.document.listeners.keydown[0]({ key: k, target: { tagName: 'BODY' }, preventDefault() {}, ...extra });
    key('m');
    key('M');
    key('m', { ctrlKey: true });
    key('m', { altKey: true });
    assert.deepEqual(calls, ['mute', 'mute']);
    const bare = loadBase();
    const press = () => bare.document.listeners.keydown[0]({ key: 'm', target: { tagName: 'BODY' }, preventDefault() {} });
    assert.doesNotThrow(press);
});

test('base.js keyboard Space resolves togglePlayPause at call time; typing in an input is ignored', () => {
    const h = loadBase();
    const sent = [];
    h.ns.messageBus.send = (m) => sent.push(m);
    const handler = h.document.listeners.keydown[0];
    handler({ key: ' ', target: { tagName: 'INPUT' }, preventDefault() {} });
    assert.deepEqual(sent, []);
    handler({ key: ' ', target: { tagName: 'BODY' }, preventDefault() {} });
    assert.deepEqual(sent, [{ cmd: 'play' }]);
});

function clickEvent(match) {
    return { target: { closest: (sel) => (sel === match.sel ? match.el : null) }, preventDefault() {} };
}

test('AC-B5 race control radio click calls F1Unleashed.audio.playTeamRadio and stopTeamRadio, and tolerates their absence', () => {
    const calls = [];
    const h = loadComponent('static/js/components/tiles/race_control.js', {
        extra: { F1Unleashed: { audio: { playTeamRadio: (f) => calls.push(['play', f]), stopTeamRadio: () => calls.push(['stop']) } } },
    });
    const doc = h.globals.document;
    const click = doc.listeners.click[0];
    click(clickEvent({ sel: '.rc-radio-play', el: { dataset: { radio: 'a.mp3' } } }));
    click(clickEvent({ sel: '.rc-radio-play', el: { dataset: {} } }));
    click(clickEvent({ sel: '.rc-radio-stop', el: {} }));
    assert.deepEqual(calls, [['play', 'a.mp3'], ['stop']]);
    const bare = loadComponent('static/js/components/tiles/race_control.js');
    const bareClick = bare.globals.document.listeners.click[0];
    assert.doesNotThrow(() => bareClick(clickEvent({ sel: '.rc-radio-play', el: { dataset: { radio: 'a.mp3' } } })));
    assert.doesNotThrow(() => bareClick(clickEvent({ sel: '.rc-radio-stop', el: {} })));
});

test('AC-B5 status footer audio light follows F1Unleashed.audio.availableNow and stays off when it is absent', () => {
    const run = (producer) => {
        const ticks = [];
        const h = loadComponent('static/js/components/status_footer.js', {
            extra: {
                setInterval: (fn) => { ticks.push(fn); return 0; },
                ...(producer ? { F1Unleashed: { audio: { availableNow: producer } } } : {}),
            },
        });
        h.bus.emit('session:loaded', { isLive: false, audioInfo: { bitrateKbps: 128 } });
        assert.equal(ticks.length > 0, true);
        ticks.forEach((t) => t());
        const els = h.globals.document.els;
        return { text: els.sfAudio.textContent, light: els.sfAudioLight.className };
    };
    assert.deepEqual(run(() => true), { text: '128 kbps', light: 'sf-light green' });
    assert.deepEqual(run(() => false), { text: '0 kbps', light: 'sf-light grey' });
    assert.deepEqual(run(null), { text: '0 kbps', light: 'sf-light grey' });
});

test('AC-B5 header syncSeek seeks to the marker through F1Unleashed.playback.seekToOffset only when it is a function', () => {
    const seeks = [];
    const h = loadComponent('static/js/components/header.js', { extra: { seekToOffset: (o) => seeks.push(o) } });
    const doc = h.globals.document;
    doc.getElementById('syncBtn')._syncOffset = 42;
    h.win.F1Unleashed.playback.syncSeek();
    doc.getElementById('syncBtn')._syncOffset = null;
    h.win.F1Unleashed.playback.syncSeek();
    assert.deepEqual(seeks, [42]);
    const absent = loadComponent('static/js/components/header.js');
    absent.globals.document.getElementById('syncBtn')._syncOffset = 42;
    assert.doesNotThrow(() => absent.win.F1Unleashed.playback.syncSeek());
});

test('F1_SETTINGS consumer: a teamRadio frame starts playback only while teamRadioAutoplay is true', () => {
    const run = (settings) => {
        const created = [];
        class Rec {
            constructor() { created.push(this); this.volume = 1; }
            addEventListener() {}
            play() { return Promise.resolve(); }
            pause() {}
        }
        const bus = makeBus({ isPlaying: true, speed: 1 });
        const h = loadComponent('static/js/components/header.js', {
            bus, session: { sessionId: 'S1', sessionType: 'race' }, extra: { Audio: Rec },
            windowExtra: settings === undefined ? {} : { F1_SETTINGS: settings },
        });
        bus.emit('teamRadio', { file: 'a b.mp3' });
        return created.map((a) => a.src);
    };
    assert.deepEqual(run({ teamRadioAutoplay: true }), ['/api/v1/livetiming/teamradio/S1/a%20b.mp3']);
    assert.deepEqual(run({ teamRadioAutoplay: false }), []);
    assert.deepEqual(run({}), []);
    assert.deepEqual(run(undefined), []);
});

test('F1_SETTINGS consumer tolerates a full object that carries unrelated keys', () => {
    const created = [];
    class Rec { constructor() { created.push(this); } addEventListener() {} play() { return Promise.resolve(); } pause() {} }
    const bus = makeBus({ isPlaying: true, speed: 1 });
    loadComponent('static/js/components/header.js', {
        bus, extra: { Audio: Rec },
        windowExtra: { F1_SETTINGS: { teamRadioAutoplay: true, audio: { adaptiveBuffer: 5 }, ntfy: { x: 1 }, alerts: { favouriteDrivers: ['NOR'] } } },
    });
    bus.emit('teamRadio', { file: 'a.mp3' });
    assert.equal(created.length, 1);
});

test('settings favourites helpers read the published alerts and nothing else', async () => {
    const h = loadComponent('static/js/settings.js', { windowExtra: { F1_SETTINGS: { alerts: { favouriteDrivers: [' nor ', 'VER'], favouriteTeams: ['McLaren'] } } } });
    const ui = h.win.F1Unleashed.ui;
    assert.equal(ui.isFavouriteDriver('NOR'), true);
    assert.equal(ui.isFavouriteDriver('HAM'), false);
    assert.equal(ui.isFavouriteDriver(''), false);
    assert.equal(ui.isFavouriteTeam('McLaren Racing'), true);
    assert.equal(ui.isFavouriteTeam('Ferrari'), false);
    assert.equal(ui.isFavouriteTeam(''), false);
});
