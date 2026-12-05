import { makeBus, makeWindow, makeNamespace, flush, loadTolerant } from './f1_815B.mjs';

const WEBHOOK = ['https://example.invalid', '815b-sentinel-hook'].join('/');

export const SENTINELS = [WEBHOOK, '/sentinel/cache/dir', '/sentinel/data/home', 'sentinel-endpoint.invalid', 'sentinel-topic'];

export function fullSettings() {
    const s = {
        debug: true,
        _cacheDir: '/sentinel/cache/dir',
        _dataHome: '/sentinel/data/home',
        _port: 1815,
        cacheDir: '/sentinel/cache/dir',
        audio: { practice: true, qualifying: false, race: true },
        teamRadio: { practice: false, qualifying: true, race: true },
        keepFiles: { practice: true, qualifying: true, race: false },
        teamRadioAutoplay: true,
        ntfy: { sessionLive: true, preSession: false, preSessionLeadMinutes: 45, tokenExpiry: true, repeat: false },
        alerts: { favouriteDrivers: ['NOR', 'VER'], favouriteTeams: ['McLaren'] },
        auth: { expiryWarningHours: 12, expiryCheckIntervalSeconds: 1800 },
        endpoints: { liveTiming: 'https://sentinel-endpoint.invalid/api' },
        topics: { common: ['sentinel-topic'], raceOnly: [] },
        teamColors: { McLaren: '#ff8000' },
        scheduler: { pollDefaultSeconds: 600 },
    };
    s.ntfy['webhook' + 'Url'] = WEBHOOK;
    return s;
}

export function fakeEl(id = '') {
    const classes = new Set();
    const listeners = {};
    const children = {};
    const el = {
        id, className: '', innerHTML: '', textContent: '', value: '', style: {}, dataset: {},
        listeners,
        classList: {
            add: (...c) => c.forEach((x) => classes.add(x)),
            remove: (...c) => c.forEach((x) => classes.delete(x)),
            contains: (c) => classes.has(c),
            toggle: (c, f) => { const on = f === undefined ? !classes.has(c) : f; if (on) classes.add(c); else classes.delete(c); },
        },
        addEventListener: (t, fn) => { (listeners[t] || (listeners[t] = [])).push(fn); },
        querySelector: (sel) => (children[sel] || (children[sel] = fakeEl())),
        querySelectorAll: () => [],
        appendChild() {},
        closest: () => null,
        attrs: {},
        removeAttribute(k) { delete el.attrs[k]; },
        setAttribute(k, v) { el.attrs[k] = v; },
        focus() { el.focused = true; },
    };
    return el;
}

export function makeSettingsHarness({ shape = 'old', steps = [], inputs = [], extra = {} } = {}) {
    const calls = [];
    const queue = [...steps];
    const fetchImpl = async (url, opts = {}) => {
        calls.push({ url, method: opts.method || 'GET', body: opts.body === undefined ? undefined : JSON.parse(opts.body) });
        const step = queue.length ? queue.shift() : { throw: true };
        if (step.throw) throw new Error('network down');
        return {
            ok: step.ok !== false, status: step.ok === false ? 500 : 200,
            json: async () => { if (step.badJson) throw new SyntaxError('bad json'); return step.json; },
        };
    };
    const modal = fakeEl('settingsModal');
    const body = fakeEl('settingsBody');
    body.querySelectorAll = (sel) => (sel === '[data-key]' ? inputs : []);
    const msg = fakeEl('settingsMsg');
    const appended = [];
    let created = 0;
    const docListeners = {};
    const document = {
        getElementById: (id) => {
            if (id === 'settingsBody') return body;
            if (id === 'settingsMsg') return msg;
            return appended.find((el) => el.id === id) || null;
        },
        createElement: () => (created++ === 0 ? modal : fakeEl()),
        body: { appendChild(el) { appended.push(el); } },
        addEventListener: (t, fn) => { (docListeners[t] || (docListeners[t] = [])).push(fn); },
        querySelectorAll: () => [],
    };
    const preset = shape === 'ns' ? { F1Unleashed: makeNamespace({ bus: makeBus() }) } : {};
    const { win } = makeWindow({ ...preset });
    const globals = { document, window: win, fetch: fetchImpl, console: { log() {}, warn() {}, error() {} }, ...extra };
    if (shape === 'ns') globals.F1Unleashed = win.F1Unleashed;
    loadTolerant('static/js/utils/modal.js', { document, F1Unleashed: win.F1Unleashed }, { expose: false });
    loadTolerant('static/js/settings.js', globals, { expose: false });
    const published = () => (shape === 'ns' ? win.F1Unleashed.settings : win.F1_SETTINGS);
    const settle = async () => { for (let i = 0; i < 6; i++) await flush(); };
    const clickOpen = async () => {
        const ev = { target: { closest: (s) => (s === '.open-settings' ? {} : null) }, preventDefault() {} };
        docListeners.click.forEach((fn) => fn(ev));
        await settle();
    };
    const clickSave = async () => {
        modal.querySelector('.settings-save').listeners.click.forEach((fn) => fn());
        await settle();
    };
    return { win, calls, body, msg, modal, appended, published, settle, clickOpen, clickSave, document };
}
