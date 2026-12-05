import { loadFile } from './load_file.mjs';

export function makeStub(sink) {
    const f = function () {};
    return new Proxy(f, {
        get(t, p) {
            if (p === Symbol.toPrimitive) return () => '';
            if (p === Symbol.iterator) return function* () {};
            if (p === 'then') return undefined;
            if (p === 'length') return 0;
            if (p === 'forEach' || p === 'addEventListener') return () => {};
            return makeStub(sink);
        },
        set(t, p, v) {
            if (sink && typeof v === 'string') sink.push(v);
            return true;
        },
        apply(t, self, args) {
            if (sink) args.forEach((a) => { if (typeof a === 'string') sink.push(a); });
            return makeStub(sink);
        },
        construct() { return makeStub(sink); },
        has() { return true; },
    });
}

export function makeBus(extra = {}) {
    const handlers = {};
    const prefixes = [];
    const topics = [];
    const sent = [];
    const bus = {
        topics, sent,
        listeners: handlers,
        clockTime: null, startTime: null, endTime: null, duration: 0, gmtOffset: null,
        isPlaying: false, finished: false, speed: 1, streamComplete: false, isLive: false, restoring: false,
        on(topic, cb) {
            topics.push(topic);
            if (topic.endsWith(':')) { prefixes.push({ prefix: topic, cb }); return; }
            (handlers[topic] || (handlers[topic] = [])).push(cb);
        },
        off() {},
        emit(topic, data, offset) {
            (handlers[topic] || []).forEach((cb) => cb(data, offset));
            prefixes.forEach((p) => { if (topic.startsWith(p.prefix)) p.cb(topic, data, offset); });
        },
        send(m) { sent.push(m); },
        scheduleRender(id, fn) { fn(); },
        getCurrentOffset() { return 0; },
        connect() {},
        ...extra,
    };
    return bus;
}

export function makeWindow(extra = {}) {
    const written = new Set();
    const base = {
        innerWidth: 1600, innerHeight: 900, devicePixelRatio: 1,
        location: { search: '', protocol: 'http:', host: 'f1.test', href: '' },
        history: { length: 1, back() {} },
        addEventListener() {}, removeEventListener() {},
        matchMedia: () => ({ matches: false, addEventListener() {} }),
        getComputedStyle: () => ({ getPropertyValue: () => '' }),
        confirm: () => true, alert() {},
        ...extra,
    };
    const initial = new Set(Object.keys(base));
    const win = new Proxy(base, {
        set(t, p, v) {
            if (typeof p === 'string' && !initial.has(p)) written.add(p);
            t[p] = v;
            return true;
        },
    });
    return { win, written };
}

export function flush() {
    return new Promise((resolve) => setImmediate(resolve));
}

const REDECLARED = /Identifier '([\w$]+)' has already been declared/;

export function loadTolerant(rel, globals, opts) {
    const g = { ...globals };
    for (let i = 0; i < 12; i++) {
        try {
            return loadFile(rel, g, opts);
        } catch (e) {
            const m = e instanceof SyntaxError && REDECLARED.exec(e.message);
            if (m && m[1] in g) { delete g[m[1]]; continue; }
            throw e;
        }
    }
    throw new Error('too many redeclaration retries for ' + rel);
}

export const OLD_COLOURS = { TEAM_COLORS: {}, DEFAULT_CAR_COLOR: '#888888' };

export function oldGlobals({ bus, win, document, sink, session = { sessionId: null, sessionType: 'race' }, extra = {} } = {}) {
    const b = bus || makeBus();
    const w = win || makeWindow({ SESSION_CONFIG: session }).win;
    return {
        messageBus: b, window: w, document: document || makeStub(sink),
        TEAM_COLORS: {}, DEFAULT_CAR_COLOR: '#888888', SESSION_CONFIG: w.SESSION_CONFIG,
        AacFmp4: undefined, localStorage: makeStub(sink),
        fetch: async () => ({ ok: false, status: 500, json: async () => ({}), text: async () => '' }),
        console: { log() {}, warn() {}, error() {} },
        ResizeObserver: class { observe() {} disconnect() {} }, DOMParser: class {},
        Audio: class { constructor() { this.listeners = {}; } addEventListener() {} play() { return Promise.resolve(); } pause() {} },
        URL, performance: { now: () => 0 }, MediaSource: undefined,
        ...extra,
    };
}

export const SILENT_LOG = {
    enabled: () => false, error() {}, warn() {}, info() {}, verbose() {}, debug() {},
};

export function makeNamespace({ bus, config, colors, settings, preset = {}, bare = false } = {}) {
    const target = bare
        ? { log: SILENT_LOG, ...(config ? { config } : {}), ...preset }
        : {
            log: SILENT_LOG,
            messageBus: bus || makeBus(),
            config: config || { sessionId: null, sessionType: 'race' },
            colors: colors || { team: {}, default: '#888888', defaultCar: '#888888', defaultCarColor: '#888888' },
            settings: settings || {},
            ...preset,
        };
    return new Proxy(target, {
        get(t, k) {
            if (k in t) return t[k];
            if (typeof k === 'string' && /^[a-z][A-Za-z]*$/.test(k)) t[k] = {};
            return t[k];
        },
    });
}

export function nsGlobals({ ns, win, document, sink, extra = {}, decoys = true } = {}) {
    const w = win || makeWindow().win;
    w.F1Unleashed = ns;
    const g = {
        window: w, document: document || makeStub(sink), F1Unleashed: ns,
        localStorage: makeStub(sink),
        fetch: async () => ({ ok: false, status: 500, json: async () => ({}), text: async () => '' }),
        console: { log() {}, warn() {}, error() {} },
        ResizeObserver: class { observe() {} disconnect() {} }, DOMParser: class {},
        Audio: class { addEventListener() {} play() { return Promise.resolve(); } pause() {} },
        URL, performance: { now: () => 0 }, MediaSource: undefined,
        ...extra,
    };
    if (decoys) {
        g.TEAM_COLORS = { __decoy: '#decoy0' };
        g.DEFAULT_CAR_COLOR = '#decoy1';
        g.SESSION_CONFIG = { sessionId: 'DECOY', sessionType: 'decoy' };
    }
    return g;
}

export function leafPaths(obj, depth = 3, prefix = '', seen = new Set()) {
    const out = [];
    if (!obj || (typeof obj !== 'object' && typeof obj !== 'function') || seen.has(obj) || depth < 0) return out;
    seen.add(obj);
    for (const k of Object.keys(obj)) {
        out.push(prefix + k);
        out.push(...leafPaths(obj[k], depth - 1, prefix + k + '.', seen));
    }
    return out;
}

export function fakeElement() {
    const classes = new Set();
    return {
        className: '', textContent: '', title: '', hidden: false, style: {}, dataset: {}, value: '', innerHTML: '',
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

export const COMPONENT_SCRIPTS = {
    header: 'static/js/components/header.js',
    status_footer: 'static/js/components/status_footer.js',
    map_status: 'static/js/components/map_status.js',
    track_map: 'static/js/components/tiles/track_map.js',
    weather_radar: 'static/js/components/tiles/weather_radar.js',
    race_control: 'static/js/components/tiles/race_control.js',
    standings: 'static/js/components/tiles/standings.js',
    telemetry: 'static/js/components/tiles/telemetry.js',
    pit_strategy: 'static/js/components/tiles/pit_strategy.js',
};

export const OTHER_SCRIPTS = {
    html_escape: 'static/js/utils/html_escape.js',
    player_help: 'static/js/components/player_help.js',
    settings: 'static/js/settings.js',
    home: 'static/js/home.js',
};
