import { loadFile } from './load_file.mjs';

export function buildNamespace(globals = {}) {
    const w = globals.window;
    const pick = (name) => (globals[name] !== undefined ? globals[name] : (w && w[name]));
    const config = pick('SESSION_CONFIG');
    const settings = pick('F1_SETTINGS');
    const ns = {
        config: config !== undefined ? config : { sessionId: null, sessionType: 'qualifying' },
        settings: settings !== undefined ? settings : {},
        colors: {
            team: globals.TEAM_COLORS !== undefined ? globals.TEAM_COLORS : {},
            defaultCar: globals.DEFAULT_CAR_COLOR !== undefined ? globals.DEFAULT_CAR_COLOR : '#888888',
        },
        playback: {}, audio: {}, ui: {}, tiles: {}, home: {}, dev: {},
    };
    if (globals.messageBus !== undefined) ns.messageBus = globals.messageBus;
    if (globals.escapeHtml !== undefined) ns.ui.escapeHtml = globals.escapeHtml;
    if (globals.seekToOffset !== undefined) ns.playback.seekToOffset = globals.seekToOffset;
    if (w && w.F1MapStatus !== undefined) ns.tiles.mapStatus = w.F1MapStatus;
    const partial = globals.F1Unleashed;
    if (partial) {
        for (const key of Object.keys(partial)) {
            const value = partial[key];
            const isPlain = value && typeof value === 'object' && !Array.isArray(value) && Object.getPrototypeOf(value) === Object.prototype;
            if (isPlain && ns[key] && typeof ns[key] === 'object') Object.assign(ns[key], value);
            else ns[key] = value;
        }
    }
    return ns;
}

const NAMESPACE_INPUTS = ['messageBus', 'TEAM_COLORS', 'DEFAULT_CAR_COLOR', 'SESSION_CONFIG', 'F1_SETTINGS', 'escapeHtml', 'seekToOffset'];

function attachLog(ns, target) {
    const forward = {};
    for (const name of ['error', 'warn', 'log', 'debug']) {
        forward[name] = (...args) => { if (typeof target[name] === 'function') target[name](...args); };
    }
    loadFile('static/js/utils/log.js', { F1Unleashed: ns, console: forward }, { expose: false });
}

function prepare(globals, namespace) {
    const ns = namespace || buildNamespace(globals);
    const g = { ...globals };
    for (const name of NAMESPACE_INPUTS) delete g[name];
    if (!ns.log) attachLog(ns, globals.console || console);
    if (g.window && typeof g.window === 'object') g.window.F1Unleashed = ns;
    g.F1Unleashed = ns;
    return { ns, g };
}

export function loadComponent(rel, globals = {}, opts = {}) {
    const { namespace, ...loadOpts } = opts;
    const { g } = prepare(globals, namespace);
    return loadFile(rel, g, loadOpts);
}
