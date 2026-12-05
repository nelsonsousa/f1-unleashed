import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const here = dirname(fileURLToPath(import.meta.url));
const SRC = readFileSync(process.env.WEATHER_RADAR_SRC ||
    join(here, '..', '..', 'static', 'js', 'components', 'tiles', 'weather_radar.js'), 'utf8');

function mul(m, n) {
    return [
        m[0] * n[0] + m[2] * n[1], m[1] * n[0] + m[3] * n[1],
        m[0] * n[2] + m[2] * n[3], m[1] * n[2] + m[3] * n[3],
        m[0] * n[4] + m[2] * n[5] + m[4], m[1] * n[4] + m[3] * n[5] + m[5],
    ];
}
const apply = (m, x, y) => ({ x: m[0] * x + m[2] * y + m[4], y: m[1] * x + m[3] * y + m[5] });

export function makeSurface(width, height) {
    const s = { width, height, clientWidth: 96, draws: [], points: [], arcs: [], ops: [] };
    let ctm = [1, 0, 0, 1, 0, 0];
    const stack = [];
    const ctx = {
        save() { stack.push(ctm.slice()); },
        restore() { if (stack.length) ctm = stack.pop(); },
        translate(x, y) { ctm = mul(ctm, [1, 0, 0, 1, x, y]); },
        scale(x, y) { ctm = mul(ctm, [x, 0, 0, y, 0, 0]); },
        rotate(a) { const c = Math.cos(a), n = Math.sin(a); ctm = mul(ctm, [c, n, -n, c, 0, 0]); },
        transform(a, b, c, d, e, f) { ctm = mul(ctm, [a, b, c, d, e, f]); },
        setTransform(a, b, c, d, e, f) {
            if (a && typeof a === 'object') ctm = [a.a, a.b, a.c, a.d, a.e, a.f];
            else ctm = [a, b, c, d, e, f];
        },
        resetTransform() { ctm = [1, 0, 0, 1, 0, 0]; },
        drawImage(src, ...a) {
            let sx = 0, sy = 0, sw = src.width, sh = src.height, dx, dy, dw, dh;
            if (a.length === 2) { [dx, dy] = a; dw = src.width; dh = src.height; }
            else if (a.length === 4) { [dx, dy, dw, dh] = a; }
            else { [sx, sy, sw, sh, dx, dy, dw, dh] = a; }
            s.draws.push({ src, sx, sy, sw, sh, dx, dy, dw, dh, ctm: ctm.slice() });
        },
        beginPath() {},
        moveTo(x, y) { s.points.push(apply(ctm, x, y)); },
        lineTo(x, y) { s.points.push(apply(ctm, x, y)); },
        arc(x, y, r) { s.arcs.push({ x, y, r }); },
        stroke() { s.ops.push({ op: 'stroke', style: ctx.strokeStyle, width: ctx.lineWidth, arcs: s.arcs.length }); },
        fill() { s.ops.push({ op: 'fill', style: ctx.fillStyle, arcs: s.arcs.length }); },
        fillRect() {}, clearRect() {}, rect() {}, clip() {},
    };
    s.getContext = () => ctx;
    s.ctx = ctx;
    return s;
}

export function trace(surface, bitmap, pt) {
    for (let i = surface.draws.length - 1; i >= 0; i--) {
        const d = surface.draws[i];
        let local = null;
        if (d.src === bitmap) local = pt;
        else if (d.src && d.src.draws) local = trace(d.src, bitmap, pt);
        if (!local) continue;
        const u = (local.x - d.sx) / d.sw, v = (local.y - d.sy) / d.sh;
        return apply(d.ctm, d.dx + u * d.dw, d.dy + v * d.dh);
    }
    return null;
}

function makeEl(extra = {}) {
    const classes = new Set();
    return {
        hidden: false, disabled: false, textContent: '', innerHTML: '', title: '', style: {}, dataset: {},
        classList: {
            add: (...c) => c.forEach((x) => classes.add(x)),
            remove: (...c) => c.forEach((x) => classes.delete(x)),
            contains: (c) => classes.has(c),
            toggle() {},
        },
        getBoundingClientRect: () => ({ width: 96, height: 96, left: 0, top: 0, right: 96, bottom: 96 }),
        addEventListener() {},
        ...extra,
    };
}

export function loadRadar(opts = {}) {
    const handlers = {};
    const messageBus = {
        clockTime: null,
        restoring: false,
        gmtOffset: opts.gmtOffset === undefined ? '-03:00:00' : opts.gmtOffset,
        on(topic, fn) { (handlers[topic] = handlers[topic] || []).push(fn); },
        emit(topic, data) { return (handlers[topic] || []).map((fn) => fn(data)); },
    };
    const metadata = opts.metadata || { svg_to_meters: 1, north_heading_deg: 357, rotation_deg: 90 };
    const calls = { rain: [] };
    const trackMap = {
        getTrackMetadata: () => metadata,
        setTrackRain: (trackRain) => calls.rain.push(trackRain),
    };
    const F1Unleashed = { messageBus, config: { sessionId: 'sess' }, tiles: { trackMap } };

    let onClick = null;
    const miniRadar = makeEl({ hidden: true, addEventListener: (t, fn) => { if (t === 'click') onClick = fn; } });
    const canvas = makeSurface(200, 200);
    canvas.clientWidth = 96;
    const els = {
        miniRadar,
        miniRadarCanvas: canvas,
        miniRadarPlay: makeEl(),
        miniRadarZoomIn: makeEl(),
        miniRadarZoomOut: makeEl(),
        miniRadarTime: makeEl(),
        miniRadarScale: makeEl(),
        trackAlerts: makeEl({ appendChild(e) { els.rainAlert = e; } }),
    };

    const document = {
        getElementById: (id) => els[id] || null,
        querySelector: () => null,
        createElement: (tag) => (tag === 'canvas' ? makeSurface(300, 150) : makeEl()),
    };
    const window = { addEventListener() {}, location: { search: '?year=2026' } };

    const requests = [];
    const frames = opts.frames || {};
    const holds = {};
    const fetchStub = async (url) => {
        const u = new URL(`http://x${url}`);
        const file = u.searchParams.get('file');
        const isFrame = u.pathname.endsWith('/radar/frame');
        requests.push({ url, file, isFrame });
        if (!isFrame) return { status: 200, text: async () => '<g/>' };
        if (holds[file]) await holds[file].promise;
        const f = frames[file] || opts.defaultFrame || { status: 200, rain: true };
        return { status: f.status, blob: async () => ({ frame: f, file }) };
    };
    const bitmaps = {};
    const createImageBitmap = async (blob) => {
        const bmp = { width: opts.rasterPx || 200, height: opts.rasterPx || 200, file: blob.file };
        bitmaps[blob.file] = bmp;
        return bmp;
    };
    const timers = [];
    const setInterval = (fn, ms) => { timers.push({ fn, ms, live: true }); return timers.length; };
    const clearInterval = (id) => { if (timers[id - 1]) timers[id - 1].live = false; };

    new Function('F1Unleashed', 'document', 'window', 'fetch', 'createImageBitmap', 'setInterval', 'clearInterval',
        'requestAnimationFrame', 'getComputedStyle', SRC)(
        F1Unleashed, document, window, fetchStub, createImageBitmap, setInterval, clearInterval, (fn) => fn(), () => ({}));

    return {
        messageBus, miniRadar, canvas, requests, timers, els, calls,
        hold(file) {
            let release;
            const promise = new Promise((r) => { release = r; });
            holds[file] = { promise };
            return { release };
        },
        bitmap: (file) => bitmaps[file],
        click(act) {
            onClick({ target: { closest: () => ({ dataset: { act } }) } });
        },
        async tile(data) { await Promise.all(messageBus.emit('weatherTiles', data)); await this.flush(); },
        async flush(n = 12) { for (let i = 0; i < n; i++) await new Promise((r) => setImmediate(r)); },
    };
}
