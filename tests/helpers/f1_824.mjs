import { existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join, resolve } from 'node:path';
import assert from 'node:assert/strict';
import { loadComponent } from './f1_globals.mjs';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..');

export const BEACON_URL = '/api/v1/metrics/client';
export const COLLECTOR_CANDIDATES = [
    'static/js/components/metrics.js',
    'static/js/metrics.js',
    'static/js/utils/metrics.js',
];
export const CHROME_UA = 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36';

export function collectorPath() {
    return COLLECTOR_CANDIDATES.find((p) => existsSync(join(root, p))) || null;
}

export function makeEnv(opts = {}) {
    const {
        beacon = true,
        supported = ['longtask', 'event'],
        hasObserver = true,
        memory = 50000000,
        sendBeacon = 'ok',
        fetchMode = 'ok',
        ua = CHROME_UA,
        pathname = '/race',
        sessionType = 'race',
        hidden = false,
    } = opts;

    const env = { now: 1000, timers: [], timerSeq: 0, rafQueue: [], rafSeq: 0, rafCalls: 0, observers: [], observeCalls: [],
        beaconCalls: [], fetchCalls: [], sockets: [], windowWrites: new Set(), consoleCalls: { log: [], warn: [], error: [] } };

    const performance = { now: () => env.now };
    if (memory !== null) performance.memory = { usedJSHeapSize: memory };
    env.performance = performance;

    function setTimer(kind, fn, delay) {
        const t = { id: ++env.timerSeq, kind, fn, delay: delay || 0, due: env.now + (delay || 0), active: true };
        env.timers.push(t);
        return t.id;
    }
    const clearTimer = (id) => { const t = env.timers.find((x) => x.id === id); if (t) t.active = false; };
    const setTimeoutF = (fn, d) => setTimer('timeout', fn, d);
    const setIntervalF = (fn, d) => setTimer('interval', fn, d);

    env.advance = (ms) => {
        const target = env.now + ms;
        for (;;) {
            const due = env.timers.filter((t) => t.active && t.due <= target).sort((a, b) => a.due - b.due || a.id - b.id)[0];
            if (!due) break;
            env.now = Math.max(env.now, due.due);
            if (due.kind === 'timeout') due.active = false;
            else due.due += Math.max(due.delay, 1);
            due.fn();
        }
        env.now = target;
    };
    env.activeIntervals = () => env.timers.filter((t) => t.active && t.kind === 'interval');
    env.activeTimers = () => env.timers.filter((t) => t.active);

    const raf = (cb) => { env.rafCalls += 1; const id = ++env.rafSeq; env.rafQueue.push({ id, cb }); return id; };
    const caf = (id) => { env.rafQueue = env.rafQueue.filter((r) => r.id !== id); };
    env.frame = (dt) => {
        env.now += dt;
        const q = env.rafQueue;
        env.rafQueue = [];
        for (const r of q) r.cb(env.now);
    };

    class FakeObserver {
        constructor(cb) { this.cb = cb; this.types = []; this.disconnected = false; env.observers.push(this); }
        observe(o) {
            const types = o.type ? [o.type] : (o.entryTypes || []);
            for (const t of types) {
                if (!supported.includes(t)) throw new TypeError(`unsupported entry type ${t}`);
                this.types.push(t);
                env.observeCalls.push({ ...o, resolved: t });
            }
        }
        disconnect() { this.disconnected = true; }
        takeRecords() { return []; }
    }
    FakeObserver.supportedEntryTypes = supported;
    env.emit = (type, entries) => {
        for (const o of env.observers.filter((x) => !x.disconnected && x.types.includes(type))) {
            const list = { getEntries: () => entries.map((e) => ({ entryType: type, startTime: env.now, ...e })) };
            o.cb(list, o);
        }
    };
    env.emitBroken = (type) => {
        for (const o of env.observers.filter((x) => !x.disconnected && x.types.includes(type))) {
            o.cb({ getEntries: () => { throw new Error('boom'); } }, o);
        }
    };

    const listeners = { window: {}, document: {} };
    const add = (bag) => (t, fn) => { (bag[t] || (bag[t] = [])).push(fn); };
    const rm = (bag) => (t, fn) => { bag[t] = (bag[t] || []).filter((f) => f !== fn); };
    const base = {
        innerWidth: 1600, innerHeight: 900,
        location: { pathname, search: '?year=2026&event=2026-09-06_Monza&session=Race', protocol: 'http:', host: 'f1.test:1824', port: '1824', href: `http://f1.test:1824${pathname}?year=2026&event=2026-09-06_Monza&session=Race` },
        addEventListener: add(listeners.window), removeEventListener: rm(listeners.window),
        matchMedia: () => ({ matches: false, addEventListener() {} }),
    };
    base.performance = performance;
    const initial = new Set(Object.keys(base));
    const win = new Proxy(base, {
        set(t, p, v) { if (typeof p === 'string' && !initial.has(p)) env.windowWrites.add(p); t[p] = v; return true; },
    });
    env.window = win;

    const doc = {
        visibilityState: hidden ? 'hidden' : 'visible', hidden,
        addEventListener: add(listeners.document), removeEventListener: rm(listeners.document),
        getElementById: () => null,
    };
    env.document = doc;
    env.setHidden = (h) => {
        doc.visibilityState = h ? 'hidden' : 'visible';
        doc.hidden = h;
        for (const fn of (listeners.document.visibilitychange || [])) fn({ type: 'visibilitychange' });
        for (const fn of (listeners.window.visibilitychange || [])) fn({ type: 'visibilitychange' });
    };
    env.pagehide = () => { for (const fn of (listeners.window.pagehide || [])) fn({ type: 'pagehide' }); };

    const navigator = { userAgent: ua };
    if (sendBeacon !== 'absent') {
        navigator.sendBeacon = (url, data) => {
            env.beaconCalls.push({ url, data });
            if (sendBeacon === 'throw') throw new Error('beacon blocked');
            return sendBeacon !== 'false';
        };
    }
    env.navigator = navigator;

    const fetchF = (url, o = {}) => {
        env.fetchCalls.push({ url, opts: o });
        if (fetchMode === 'throw') throw new Error('fetch blocked');
        if (fetchMode === 'reject') return Promise.reject(new Error('network down'));
        return Promise.resolve({ ok: true, status: 204, json: async () => ({}), text: async () => '' });
    };

    class FakeWebSocket {
        constructor(url) { this.url = url; this.readyState = 1; this.sent = []; env.sockets.push(this); }
        send(t) { this.sent.push(JSON.parse(t)); }
        close() { this.readyState = 3; }
    }
    FakeWebSocket.OPEN = 1;

    const cons = {
        log: (...a) => env.consoleCalls.log.push(a), warn: (...a) => env.consoleCalls.warn.push(a),
        error: (...a) => env.consoleCalls.error.push(a),
    };

    const ns = {
        config: { sessionId: '2026_2026-09-06_Monza_Race', sessionType },
        settings: beacon === undefined ? {} : { metrics: { clientBeacon: beacon } },
        colors: { team: {}, defaultCar: '#888888' },
        playback: {}, audio: {}, ui: {}, tiles: {}, home: {}, dev: {},
    };
    env.ns = ns;

    const globals = {
        window: win, document: doc, navigator, performance, WebSocket: FakeWebSocket, URLSearchParams, Blob, console: cons,
        setTimeout: setTimeoutF, clearTimeout: clearTimer, setInterval: setIntervalF, clearInterval: clearTimer,
        requestAnimationFrame: raf, cancelAnimationFrame: caf, fetch: fetchF,
    };
    if (hasObserver) globals.PerformanceObserver = FakeObserver;
    env.globals = globals;

    env.loadBase = () => loadComponent('static/js/base.js', globals, { namespace: ns });
    env.loadCollector = () => {
        const p = collectorPath();
        assert.ok(p, `no collector script found at any of ${COLLECTOR_CANDIDATES.join(', ')}`);
        return loadComponent(p, globals, { namespace: ns });
    };
    env.metrics = () => ns.metrics;
    env.boot = ({ collector = true } = {}) => {
        env.loadBase();
        if (collector) env.loadCollector();
        return env;
    };
    env.resetCounters = () => {
        env.observers.length = 0; env.observeCalls.length = 0; env.beaconCalls.length = 0; env.fetchCalls.length = 0;
        env.timers.length = 0; env.rafQueue = []; env.rafCalls = 0;
    };
    env.start = () => {
        assert.ok(ns.metrics && typeof ns.metrics.start === 'function', 'F1Unleashed.metrics.start is not a function');
        return ns.metrics.start();
    };

    env.connect = () => {
        ns.messageBus.connect('2026_2026-09-06_Monza_Race');
        return env.sockets[env.sockets.length - 1];
    };
    env.socket = () => env.sockets[env.sockets.length - 1];
    env.push = (topic, data, extra = {}, timeStamp) => {
        const ev = { data: JSON.stringify({ topic, data, ...extra }) };
        if (timeStamp !== undefined) ev.timeStamp = timeStamp;
        env.socket().onmessage(ev);
    };
    env.full = (extra = {}) => env.push('state:full', {
        sessionType: 'race', isLive: false, duration: 900, offset: 0, year: 2026, cacheKey: '2026-09-06_Monza',
        startTime: '2026-09-06T13:00:00+00:00', endTime: null, isPlaying: true, speed: 1, ...extra,
    });

    env.sent = async () => {
        const out = [];
        const calls = [
            ...env.beaconCalls.map((c, i) => ({ order: c.order ?? i, via: 'sendBeacon', url: c.url, data: c.data })),
            ...env.fetchCalls.filter((c) => String(c.url).includes('metrics')).map((c) => ({ via: 'fetch', url: c.url, data: c.opts.body, opts: c.opts })),
        ];
        for (const c of calls) {
            let raw = c.data;
            let type = null;
            if (raw && typeof raw === 'object' && typeof raw.text === 'function') { type = raw.type; raw = await raw.text(); }
            else if (c.via === 'fetch') {
                const h = c.opts.headers || {};
                type = h['Content-Type'] || h['content-type'] || null;
            }
            let body = null;
            try { body = JSON.parse(raw); } catch (e) { body = null; }
            out.push({ via: c.via, url: c.url, type, raw, body, opts: c.opts });
        }
        return out;
    };
    env.sentCount = () => env.beaconCalls.length + env.fetchCalls.filter((c) => String(c.url).includes('metrics')).length;
    return env;
}

export function leafCount(v) {
    if (Array.isArray(v)) return 1 + v.reduce((n, x) => n + leafCount(x), 0);
    if (v && typeof v === 'object') return 1 + Object.values(v).reduce((n, x) => n + leafCount(x), 0);
    return 1;
}

export function busScenario(env) {
    const bus = env.ns.messageBus;
    const log = [];
    bus.on('probe', (d) => log.push(['probe', d]));
    bus.on('seek:start', (d) => log.push(['seek:start', d]));
    bus.on('clock:update', (d) => log.push(['clock', d.offset]));
    env.connect();
    env.full();
    env.push('probe', { n: 1 }, {}, env.now - 5);
    env.push('batch', [{ topic: 'probe', data: { n: 2 }, offset_ms: 1 }, { topic: 'probe', data: { n: 3 }, offset_ms: 2 }]);
    bus.scheduleRender('a', () => log.push(['render', 'a']));
    bus.scheduleRender('boom', () => { throw new Error('render failed'); });
    bus.scheduleRender('b', () => log.push(['render', 'b']));
    env.frame(16);
    env.ns.playback.seekToOffset(30);
    env.push('state:restore', [{ topic: 'probe', data: { n: 4 }, offset_ms: 3 }], { offset_ms: 30000 });
    bus.scheduleRender('c', () => log.push(['render', 'c']));
    env.push('state:restore-done', {});
    env.push('state:clock', { offset: 31, duration: 900 });
    env.frame(16);
    return { log, errors: env.consoleCalls.error.map((a) => String(a[0])) };
}
