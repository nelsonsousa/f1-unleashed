import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { loadFile } from './helpers/load_file.mjs';
import { loadComponent } from './helpers/f1_globals.mjs';

function spyConsole() {
    const calls = [];
    const console = {};
    for (const name of ['error', 'warn', 'log', 'debug']) console[name] = (...a) => calls.push([name, a.map(String).join(' ')]);
    return { console, calls };
}

function makeLog({ page, stored, throwing } = {}) {
    const spy = spyConsole();
    const F1Unleashed = {};
    const window = {
        localStorage: { getItem: (k) => { if (throwing) throw new Error('denied'); return k === 'f1LogLevel' ? stored ?? null : null; } },
    };
    const document = { currentScript: page === undefined ? null : { dataset: { level: page } } };
    loadFile('static/js/utils/log.js', { F1Unleashed, window, document, console: spy.console }, { expose: false });
    return { log: F1Unleashed.log, ...spy };
}

function everything(log) {
    log.error('e'); log.warn('w'); log.info('i'); log.verbose('v'); log.debug('d');
}

const WRITTEN = {
    error: [['error', 'e']],
    warning: [['error', 'e'], ['warn', 'w']],
    normal: [['error', 'e'], ['warn', 'w'], ['log', 'i']],
    verbose: [['error', 'e'], ['warn', 'w'], ['log', 'i'], ['log', 'v']],
    debug: [['error', 'e'], ['warn', 'w'], ['log', 'i'], ['log', 'v'], ['debug', 'd']],
};

for (const [level, expected] of Object.entries(WRITTEN)) {
    test(`level ${level} filters the methods`, () => {
        const { log, calls } = makeLog({ page: level });
        everything(log);
        assert.deepEqual(calls, expected);
        const names = ['error', 'warning', 'normal', 'verbose', 'debug'];
        for (const name of names) assert.equal(log.enabled(name), names.indexOf(name) <= names.indexOf(level), name);
        assert.equal(log.enabled('nonsense'), false);
    });
}

test('localStorage overrides the page default, invalid values are ignored', () => {
    assert.equal(makeLog({ page: 'error', stored: 'debug' }).log.level, 'debug');
    assert.equal(makeLog({ page: 'error', stored: 'loud' }).log.level, 'error');
    assert.equal(makeLog({ page: 'loud' }).log.level, 'normal');
    assert.equal(makeLog({}).log.level, 'normal');
    assert.equal(makeLog({ page: 'verbose', throwing: true }).log.level, 'verbose');
});

function loadBase(level) {
    const spy = spyConsole();
    let now = 0;
    const sockets = [];
    class FakeSocket {
        static OPEN = 1;
        constructor() { this.readyState = 1; sockets.push(this); }
        send() {}
        close() {}
    }
    const F1Unleashed = {};
    const window = { localStorage: { getItem: () => level }, location: { protocol: 'http:', host: 'h', search: '' } };
    loadFile('static/js/utils/log.js', { F1Unleashed, window, document: {}, console: spy.console }, { expose: false });
    const log = F1Unleashed.log;
    loadComponent('static/js/base.js', {
        window, console: spy.console, WebSocket: FakeSocket, URLSearchParams,
        document: { addEventListener() {} },
        performance: { now: () => now },
        setTimeout: () => 1, clearTimeout: () => {},
        requestAnimationFrame: () => 1,
    }, { namespace: Object.assign(F1Unleashed, { log, config: {}, playback: {}, audio: {} }), expose: false });
    const bus = F1Unleashed.messageBus;
    bus.connect('s1');
    const ws = sockets[0];
    const send = (m) => ws.onmessage({ data: typeof m === 'string' ? m : JSON.stringify(m) });
    return { bus, ws, send, F1Unleashed, calls: spy.calls, tick: (ms) => { now += ms; } };
}

function traffic(env, count = 50) {
    for (let i = 0; i < count; i++) {
        env.send({ topic: 'batch', data: [{ topic: 'driverStatus:1', data: 'SECRETPAYLOAD' }, { topic: 'clockX', data: 1 }] });
        env.bus.scheduleRender('tile', () => {});
        env.bus._flushRenders();
        env.tick(200);
    }
}

test('normal: nothing per message, frame, seek or restore', () => {
    const env = loadBase('normal');
    env.ws.onopen();
    traffic(env);
    env.F1Unleashed.playback.seekToOffset(30);
    env.send({ topic: 'state:restore', data: [], offset_ms: 30000 });
    env.send({ topic: 'state:restore-done' });
    assert.deepEqual(env.calls, []);
});

test('normal: socket close is still the one line it was, errors unchanged', () => {
    const env = loadBase('normal');
    env.ws.onerror('boom');
    env.ws.onclose();
    assert.deepEqual(env.calls, [['error', 'WebSocket error: boom'], ['log', 'WebSocket closed']]);
});

test('verbose: connection, session, restore and seek lines, nothing per message', () => {
    const env = loadBase('verbose');
    env.ws.onopen();
    env.send({ topic: 'state:full', data: { duration: 10 } });
    traffic(env);
    const before = env.calls.length;
    traffic(env);
    assert.equal(env.calls.length, before);
    env.F1Unleashed.playback.seekToOffset(30);
    env.tick(120);
    env.send({ topic: 'state:restore', data: [{ topic: 'a', data: 1 }], offset_ms: 30000 });
    env.send({ topic: 'state:restore-done' });
    env.ws.onclose();
    const lines = env.calls.map((c) => c[1]);
    for (const expected of [/^WebSocket open$/, /^Session loaded$/, /^Restore start/, /^Restore end/,
        /^Seek complete: offset 30 s, 120 ms$/, /^WebSocket reconnecting in 1000 ms \(attempt 1\)$/]) {
        assert.ok(lines.some((l) => expected.test(l)), `${expected}: ${lines.join(' | ')}`);
    }
    assert.ok(env.calls.every((c) => c[0] === 'log'));
});

test('debug: topic counts and flush summary once per 5 s, restore count, no payloads', () => {
    const env = loadBase('debug');
    traffic(env, 60);
    const debug = env.calls.filter((c) => c[0] === 'debug').map((c) => c[1]);
    const topics = debug.filter((l) => l.startsWith('Messages per topic'));
    const flushes = debug.filter((l) => l.startsWith('Render flushes'));
    assert.equal(topics.length, 2, debug.join(' | '));
    assert.equal(flushes.length, 2);
    assert.match(topics[0], /driverStatus=25/);
    assert.match(flushes[0], /Render flushes in 5\.0 s: 25, slowest tile \d/);
    env.send({ topic: 'state:restore', data: [{ topic: 'a', data: 1 }, { topic: 'b', data: 2 }], offset_ms: 0 });
    env.send('SECRETPAYLOAD{');
    const after = env.calls.filter((c) => c[0] === 'debug').map((c) => c[1]);
    assert.ok(after.includes('Restore carries 2 messages'));
    assert.ok(after.includes('Malformed WS message: string of length 14'), after.join(' | '));
    assert.ok(after.every((l) => !l.includes('SECRETPAYLOAD')));
    assert.ok(env.calls.some((c) => c[0] === 'warn' && c[1].startsWith('Dropping malformed WS message')));
});

const FILES = ['static/js/base.js', 'static/js/home.js', 'static/js/components/header.js',
    'static/js/components/tiles/track_map.js', 'static/js/components/tiles/telemetry.js', 'static/js/settings.js'];

test('no direct console calls are left in the converted files', () => {
    for (const file of FILES) {
        assert.doesNotMatch(readFileSync(new URL(`../${file}`, import.meta.url), 'utf8'), /\bconsole\./, file);
    }
});

test('severity mapping of the existing calls', () => {
    const count = (file, method) => (readFileSync(new URL(`../${file}`, import.meta.url), 'utf8')
        .match(new RegExp(`F1Unleashed\\.log\\.${method}\\(`, 'g')) || []).length;
    const tally = (method) => FILES.reduce((n, f) => n + count(f, method), 0);
    assert.equal(tally('error'), 13);
    assert.equal(tally('warn'), 8);
    assert.equal(tally('info'), 2);
});

test('settings and audio state changes are verbose lines', () => {
    for (const [file, text] of [['static/js/settings.js', "log.verbose('Settings applied')"],
        ['static/js/components/header.js', "log.verbose('Audio status:'"]]) {
        assert.ok(readFileSync(new URL(`../${file}`, import.meta.url), 'utf8').includes(text), file);
    }
});
