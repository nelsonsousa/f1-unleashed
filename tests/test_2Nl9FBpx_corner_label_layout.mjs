import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { loadComponent } from './helpers/f1_globals.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const require = createRequire(import.meta.url);
const libPath = join(here, '..', 'static', 'js', 'lib', 'corner_label_layout.js');
const { layoutCornerLabels, cornerLabelItems, MIN_GAP_EM, MIN_PAIR_EM, DEFAULT_EM_PX } = require(libPath);

const CHAR_W = 7.2;
const close = (a, b, msg) => assert.ok(Math.abs(a - b) < 1e-9, `${msg || ''} expected ${b}, got ${a}`);
const box = (px, width) => ({ px, width });
const vis = (res) => res.map((r) => r.visible);

test('literal pin: the gap is half an em, the pair threshold one em, the default em 12px', () => {
    assert.equal(MIN_GAP_EM, 0.5);
    assert.equal(MIN_PAIR_EM, 1);
    assert.equal(DEFAULT_EM_PX, 12);
});

test('empty and missing input give no layout', () => {
    assert.deepEqual(layoutCornerLabels([]), []);
    assert.deepEqual(layoutCornerLabels(null), []);
    assert.deepEqual(layoutCornerLabels(undefined), []);
});

test('a single label stays at its natural position', () => {
    assert.deepEqual(layoutCornerLabels([box(100, 10)]), [{ visible: true, shift: 0 }]);
});

test('labels with a gap of at least 6px keep their natural positions', () => {
    const r = layoutCornerLabels([box(100, 10), box(200, 10), box(300, 10)]);
    assert.deepEqual(r, [
        { visible: true, shift: 0 }, { visible: true, shift: 0 }, { visible: true, shift: 0 },
    ]);
});

test('a left gap of exactly 6px keeps the label where it is', () => {
    const r = layoutCornerLabels([box(100, 10), box(116, 10), box(300, 10)]);
    assert.deepEqual(r[1], { visible: true, shift: 0 });
});

test('a left gap just under 6px slides the label right by exactly the shortfall', () => {
    const r = layoutCornerLabels([box(100, 10), box(115.9, 10), box(300, 10)]);
    assert.equal(r[1].visible, true);
    close(r[1].shift, 0.1);
});

test('an overlapping label slides right by 6px minus its (negative) left gap', () => {
    const r = layoutCornerLabels([box(100, 10), box(108, 10), box(200, 10)]);
    assert.deepEqual(r, [
        { visible: true, shift: 0 }, { visible: true, shift: 8 }, { visible: true, shift: 0 },
    ]);
});

test('left gap plus right gap of exactly 12px slides', () => {
    const r = layoutCornerLabels([box(100, 10), box(108, 10), box(132, 10)]);
    assert.deepEqual(r, [
        { visible: true, shift: 0 }, { visible: true, shift: 8 }, { visible: true, shift: 0 },
    ]);
});

test('left gap plus right gap just under 12px hides the label', () => {
    const r = layoutCornerLabels([box(100, 10), box(108, 10), box(131.9, 10)]);
    assert.deepEqual(vis(r), [true, false, true]);
    assert.equal(r[2].shift, 0);
});

test('a hidden label does not count as the previous visible label', () => {
    const r = layoutCornerLabels([box(100, 10), box(108, 30), box(131, 10)]);
    assert.deepEqual(r, [
        { visible: true, shift: 0 }, { visible: false, shift: 0 }, { visible: true, shift: 0 },
    ]);
});

test('a label placed exactly one gap after a slid predecessor keeps its position', () => {
    const r = layoutCornerLabels([box(100, 10), box(108, 10), box(132, 10), box(300, 10)]);
    assert.deepEqual(r, [
        { visible: true, shift: 0 }, { visible: true, shift: 8 }, { visible: true, shift: 0 }, { visible: true, shift: 0 },
    ]);
});

test('the first label never slides even when the next one is close', () => {
    const r = layoutCornerLabels([box(100, 10), box(102, 10), box(300, 10)]);
    assert.deepEqual(r[0], { visible: true, shift: 0 });
    assert.deepEqual(r[1], { visible: true, shift: 14 });
});

test('D2: the last label never slides, the second from last is hidden instead', () => {
    const r = layoutCornerLabels([box(100, 10), box(104, 10)]);
    assert.deepEqual(r, [{ visible: false, shift: 0 }, { visible: true, shift: 0 }]);
});

test('D2: a last label with exactly the 6px gap to its predecessor keeps both', () => {
    const r = layoutCornerLabels([box(100, 10), box(116, 10)]);
    assert.deepEqual(r, [{ visible: true, shift: 0 }, { visible: true, shift: 0 }]);
});

test('D2: a last label just under the 6px gap hides the second from last', () => {
    const r = layoutCornerLabels([box(100, 10), box(115.9, 10)]);
    assert.deepEqual(r, [{ visible: false, shift: 0 }, { visible: true, shift: 0 }]);
});

test('D2: the second from last is hidden even when it would have kept its own position', () => {
    const r = layoutCornerLabels([box(50, 10), box(120, 10), box(124, 10)]);
    assert.deepEqual(r, [{ visible: true, shift: 0 }, { visible: false, shift: 0 }, { visible: true, shift: 0 }]);
});

test('D2: the last label keeps its marker even when the whole run before it is crowded', () => {
    const r = layoutCornerLabels([box(100, 10), box(101, 10), box(102, 10)]);
    assert.deepEqual(r, [{ visible: false, shift: 0 }, { visible: false, shift: 0 }, { visible: true, shift: 0 }]);
});

test('D2: a last label with room leaves the labels before it untouched', () => {
    const r = layoutCornerLabels([box(100, 10), box(108, 10), box(200, 10)]);
    assert.deepEqual(r, [{ visible: true, shift: 0 }, { visible: true, shift: 8 }, { visible: true, shift: 0 }]);
});

test('D2: only the last label is exempt, an earlier close pair still slides', () => {
    const r = layoutCornerLabels([box(100, 10), box(108, 10), box(300, 10), box(400, 10)]);
    assert.deepEqual(r[1], { visible: true, shift: 8 });
    assert.deepEqual(r[3], { visible: true, shift: 0 });
});

test('two labels at the same position: the first is skipped and the last stays on its marker', () => {
    const r = layoutCornerLabels([box(100, 10), box(100, 10)]);
    assert.deepEqual(r, [{ visible: false, shift: 0 }, { visible: true, shift: 0 }]);
});

test('duplicate positions in the middle: the last label never slides', () => {
    const r = layoutCornerLabels([box(100, 10), box(100, 10), box(300, 10)]);
    assert.deepEqual(r, [{ visible: true, shift: 0 }, { visible: true, shift: 16 }, { visible: true, shift: 0 }]);
});

test('D2 sweep: the last label is shown at shift 0 whenever it fits in the container, whatever precedes it', () => {
    let seed = 7;
    const rnd = () => { seed = (seed * 1103515245 + 12345) % 2147483648; return seed / 2147483648; };
    for (let t = 0; t < 400; t++) {
        const n = 2 + Math.floor(rnd() * 8);
        const items = [];
        for (let i = 0; i < n; i++) items.push(box(60 + rnd() * 120, rnd() < 0.5 ? 7.2 : 14.4));
        const last = items.reduce((m, it, i) => (it.px >= items[m].px ? i : m), 0);
        const r = layoutCornerLabels(items, { minLeft: 0, maxRight: 1000 });
        assert.deepEqual(r[last], { visible: true, shift: 0 }, `trial ${t}`);
    }
});

test('D1 sweep: every shown label lies inside [minLeft, maxRight] and keeps 6px to the previous shown one', () => {
    let seed = 11;
    const rnd = () => { seed = (seed * 1103515245 + 12345) % 2147483648; return seed / 2147483648; };
    for (let t = 0; t < 400; t++) {
        const n = 1 + Math.floor(rnd() * 9);
        const items = [];
        for (let i = 0; i < n; i++) items.push(box(rnd() * 140, rnd() < 0.5 ? 7.2 : 14.4));
        const o = { minLeft: 20, maxRight: 120 };
        const r = layoutCornerLabels(items, o);
        const shown = items.map((it, i) => ({ it, r: r[i] })).filter((x) => x.r.visible)
            .sort((a, b) => a.it.px - b.it.px);
        let prev = -Infinity;
        for (const x of shown) {
            const left = x.it.px + x.r.shift - x.it.width / 2;
            const right = left + x.it.width;
            assert.ok(left >= o.minLeft - 1e-9 && right <= o.maxRight + 1e-9, `trial ${t}: box ${left}..${right} outside`);
            assert.ok(left - prev >= 6 - 1e-9, `trial ${t}: gap ${left - prev}`);
            prev = right;
        }
    }
});

test('results are aligned with the input order, not the sorted order', () => {
    const r = layoutCornerLabels([box(200, 10), box(100, 10), box(108, 10)]);
    assert.deepEqual(r, [
        { visible: true, shift: 0 }, { visible: true, shift: 0 }, { visible: true, shift: 8 },
    ]);
});

test('a first label whose natural box starts left of the minimum is hidden, one touching it is kept', () => {
    assert.equal(layoutCornerLabels([box(4, 10)], { minLeft: 0 })[0].visible, false);
    assert.equal(layoutCornerLabels([box(5, 10)], { minLeft: 0 })[0].visible, true);
});

test('a label hidden by the left bound does not count as previous visible', () => {
    const r = layoutCornerLabels([box(4, 10), box(22, 10)], { minLeft: 0 });
    assert.deepEqual(r, [{ visible: false, shift: 0 }, { visible: true, shift: 0 }]);
});

test('em comes from the options: 16px gives an 8px gap and a 16px pair threshold', () => {
    const slid = layoutCornerLabels([box(100, 10), box(111, 10), box(300, 10)], { emPx: 16 });
    assert.equal(slid[1].shift, 7);
    const sumOk = layoutCornerLabels([box(100, 10), box(108, 10), box(136, 10)], { emPx: 16 });
    assert.deepEqual(sumOk.map((x) => x.visible), [true, true, true]);
    assert.equal(sumOk[1].shift, 10);
    const sumLow = layoutCornerLabels([box(100, 10), box(108, 10), box(135.9, 10)], { emPx: 16 });
    assert.deepEqual(vis(sumLow), [true, false, true]);
});

test('an invalid em falls back to 12px', () => {
    for (const bad of [NaN, 0, -3, undefined, 'x']) {
        const r = layoutCornerLabels([box(100, 10), box(108, 10), box(300, 10)], { emPx: bad });
        assert.equal(r[1].shift, 8);
    }
});

const view = (over = {}) => ({ xMin: 0, xMax: 100, leftMargin: 0, plotW: 1000, ...over });
const corner = (number, pct) => ({ number, pct });

test('cornerLabelItems: empty, missing, zero width and degenerate span give nothing', () => {
    assert.deepEqual(cornerLabelItems([], view()), []);
    assert.deepEqual(cornerLabelItems(null, view()), []);
    assert.deepEqual(cornerLabelItems([corner(1, 10)], null), []);
    assert.deepEqual(cornerLabelItems([corner(1, 10)], view({ plotW: 0 })), []);
    assert.deepEqual(cornerLabelItems([corner(1, 10)], view({ xMin: 50, xMax: 50 })), []);
});

test('cornerLabelItems: a zero span window gives nothing even for a corner exactly on it', () => {
    assert.deepEqual(cornerLabelItems([corner(1, 50)], view({ xMin: 50, xMax: 50 })), []);
});

test('cornerLabelItems maps percent to pixels with the left margin and sorts by position', () => {
    const r = cornerLabelItems([corner(3, 60), corner(1, 10), corner(2, 30)], view({ leftMargin: 45, plotW: 800 }));
    assert.deepEqual(r, [
        { text: '1', px: 125 }, { text: '2', px: 285 }, { text: '3', px: 525 },
    ]);
});

test('cornerLabelItems keeps window edges, drops outside, non finite and numberless corners, keeps duplicates', () => {
    const r = cornerLabelItems([
        corner(1, -5), corner(2, 0), corner(3, 100), corner(4, 120), corner('x', 'x'), corner(5, null),
        { pct: 40 }, corner(null, 41), corner('', 42), corner(7, 50), corner(7, 50),
    ], view());
    assert.deepEqual(r.map((x) => x.text), ['2', '7', '7', '3']);
});

test('cornerLabelItems coerces the number to a string and honours the zoom window', () => {
    const r = cornerLabelItems([corner(8, 40), corner(9, 60)], view({ xMin: 30, xMax: 50, plotW: 200 }));
    assert.deepEqual(r, [{ text: '8', px: 100 }]);
});

const texts = (items, res) => items.filter((_, i) => res[i].visible).map((x) => x.text);
function labelsFor(corners, v, em = 12) {
    const items = cornerLabelItems(corners, v);
    const res = layoutCornerLabels(items.map((x) => box(x.px, x.text.length * CHAR_W)), { emPx: em });
    return texts(items, res);
}

test('zooming in reveals labels that were hidden in the full view', () => {
    const cs = [corner(10, 40), corner(11, 41), corner(12, 42)];
    assert.deepEqual(labelsFor(cs, view()), ['12']);
    assert.deepEqual(labelsFor(cs, view({ xMin: 30, xMax: 50 })), ['10', '11', '12']);
});

test('zooming out hides labels that were visible when zoomed in', () => {
    const cs = [corner(10, 40), corner(11, 41), corner(12, 42)];
    assert.equal(labelsFor(cs, view({ xMin: 30, xMax: 50 })).length, 3);
    assert.equal(labelsFor(cs, view()).length, 1);
});

const MONACO = [
    [1, 6.4729], [2, 18.3592], [3, 23.5399], [4, 27.1129], [5, 34.1423], [6, 37.8193], [7, 39.7257],
    [8, 43.0127], [9, 53.0026], [10, 62.0639], [11, 64.7962], [12, 71.1667], [13, 76.3063],
    [14, 77.345], [15, 81.3508], [16, 82.1052], [17, 85.5479], [18, 87.9624], [19, 90.5604],
].map(([n, pct]) => corner(n, pct));

const BAKU = [
    [1, 5.7933], [2, 11.5119], [3, 26.0343], [4, 29.8585], [5, 35.0489], [6, 36.3236], [7, 42.2492],
    [8, 45.9863], [9, 46.3175], [10, 47.1459], [11, 47.587], [12, 48.2448], [13, 54.9018],
    [14, 59.091], [15, 63.1658], [16, 68.2243], [17, 71.9796], [18, 75.92], [19, 78.4575], [20, 84.007],
].map(([n, pct]) => corner(n, pct));

const AXIS = { 1280: 628, 1600: 842, 1920: 1056 };

function realLayout(corners, cssW, xMin = 0, xMax = 100) {
    const items = cornerLabelItems(corners, { xMin, xMax, leftMargin: 45, plotW: cssW - 55 });
    const boxes = items.map((x) => box(x.px, x.text.length * CHAR_W));
    const res = layoutCornerLabels(boxes, { minLeft: 0, maxRight: cssW });
    return items.map((it, i) => ({ ...it, width: boxes[i].width, ...res[i] }));
}

function checkInvariants(rows, cssW, tag) {
    const shown = rows.filter((r) => r.visible);
    for (let i = 0; i < shown.length; i++) {
        const s = shown[i];
        const left = s.px + s.shift - s.width / 2;
        const right = s.px + s.shift + s.width / 2;
        assert.ok(left >= -1e-9 && right <= cssW + 1e-9, `${tag}: ${s.text} outside the axis`);
        assert.ok(s.shift >= 0, `${tag}: ${s.text} slid left`);
        if (i > 0) {
            const p = shown[i - 1];
            const gap = left - (p.px + p.shift + p.width / 2);
            assert.ok(gap >= 6 - 1e-9, `${tag}: gap ${gap} between ${p.text} and ${s.text}`);
        }
        const own = Math.abs(s.shift);
        for (const o of rows) {
            if (o === s) continue;
            assert.ok(Math.abs(o.px - (s.px + s.shift)) > own, `${tag}: ${s.text} nearer marker ${o.text} than its own`);
        }
        assert.ok(s.shift <= 14, `${tag}: ${s.text} slid ${s.shift}px`);
    }
    const lastRow = rows.reduce((m, r) => (m === null || r.px >= m.px ? r : m), null);
    if (lastRow && lastRow.visible) assert.equal(lastRow.shift, 0, `${tag}: last label ${lastRow.text} slid`);
}

const summary = (rows) => ({
    visible: rows.filter((r) => r.visible).map((r) => r.text),
    hidden: rows.filter((r) => !r.visible).map((r) => r.text),
    slid: rows.filter((r) => r.visible && r.shift > 0).map((r) => [r.text, Math.round(r.shift * 100) / 100]),
});

const ALL_BAKU = ['1', '2', '3', '4', '5', '6', '7', '8', '12', '13', '14', '15', '16', '17', '18', '19', '20'];
const ALL_MONACO = ['1', '2', '3', '4', '5', '6', '7', '8', '9', '10', '11', '12', '13', '15', '17', '19'];

test('Baku full view at 1280px (axis 628): 9, 10, 11 hidden, 6, 12 and 19 slid', () => {
    const rows = realLayout(BAKU, AXIS[1280]);
    assert.deepEqual(summary(rows), {
        visible: ALL_BAKU, hidden: ['9', '10', '11'], slid: [['6', 5.9], ['12', 3.86], ['19', 5.86]],
    });
    checkInvariants(rows, AXIS[1280], 'baku1280');
});

test('Baku full view at 1600px (axis 842): 9, 10, 11 hidden, 6 and 19 slid', () => {
    const rows = realLayout(BAKU, AXIS[1600]);
    assert.deepEqual(summary(rows), {
        visible: ALL_BAKU, hidden: ['9', '10', '11'], slid: [['6', 3.17], ['19', 0.43]],
    });
    checkInvariants(rows, AXIS[1600], 'baku1600');
});

test('Baku full view at 1920px (axis 1056): 9, 10, 11 hidden, 6 slid', () => {
    const rows = realLayout(BAKU, AXIS[1920]);
    assert.deepEqual(summary(rows), {
        visible: ALL_BAKU, hidden: ['9', '10', '11'], slid: [['6', 0.44]],
    });
    checkInvariants(rows, AXIS[1920], 'baku1920');
});

test('Monaco full view at 1280px (axis 628): 14, 16, 18 hidden, 7 and 11 slid', () => {
    const rows = realLayout(MONACO, AXIS[1280]);
    assert.deepEqual(summary(rows), {
        visible: ALL_MONACO, hidden: ['14', '16', '18'], slid: [['7', 2.28], ['11', 4.74]],
    });
    checkInvariants(rows, AXIS[1280], 'monaco1280');
});

test('Monaco full view at 1600px (axis 842): 14, 16, 18 hidden, nothing slid', () => {
    const rows = realLayout(MONACO, AXIS[1600]);
    assert.deepEqual(summary(rows), { visible: ALL_MONACO, hidden: ['14', '16', '18'], slid: [] });
    checkInvariants(rows, AXIS[1600], 'monaco1600');
});

test('Monaco full view at 1920px (axis 1056): all 19 shown, 14 and 16 slid right', () => {
    const rows = realLayout(MONACO, AXIS[1920]);
    assert.deepEqual(summary(rows), {
        visible: ALL_MONACO.slice(0, 12).concat(['13', '14', '15', '16', '17', '18', '19']),
        hidden: [],
        slid: [['14', 10], ['16', 12.85]],
    });
    checkInvariants(rows, AXIS[1920], 'monaco1920');
});

test('every zoom window on Monaco and Baku at three widths keeps the invariants', () => {
    for (const [name, data] of [['monaco', MONACO], ['baku', BAKU]]) {
        for (const [vw, cssW] of Object.entries(AXIS)) {
            for (let start = 0; start <= 90; start += 5) {
                for (const span of [10, 20, 40, 100 - start]) {
                    if (span <= 0 || start + span > 100) continue;
                    checkInvariants(realLayout(data, cssW, start, start + span), cssW, `${name}${vw}[${start},${start + span}]`);
                }
            }
        }
    }
});

test('Baku zoomed onto corners 8 to 12 at 1280px shows all five numbers', () => {
    const rows = realLayout(BAKU, AXIS[1280], 45, 49);
    assert.deepEqual(summary(rows).visible, ['8', '9', '10', '11', '12']);
});

function parseLabels(html) {
    return [...html.matchAll(/<span class="corner-label" style="left: ([\d.]+)px">([^<]*)<\/span>/g)]
        .map((m) => ({ text: m[2], left: Number(m[1]) }));
}

function loose(extra = {}) {
    return new Proxy(extra, {
        get: (t, p) => (p in t ? t[p] : (p === 'style' ? {} : () => undefined)),
        set: (t, p, v) => { t[p] = v; return true; },
    });
}

function harness(opts = {}) {
    const handlers = {};
    const axis = loose({
        innerHTML: '',
        ...(opts.axisWidth ? { clientWidth: opts.axisWidth } : {}),
        querySelectorAll() {
            return parseLabels(this.innerHTML).map((l) => ({ textContent: l.text, getBoundingClientRect: () => ({ width: l.text.length * CHAR_W }) }));
        },
    });
    const scroller = loose({ clientWidth: 855, clientHeight: 300 });
    const wrapper = loose({ parentElement: scroller });
    const canvasListeners = {};
    const canvas = loose({
        clientWidth: 855, width: 0, height: 0, parentElement: wrapper,
        getContext: () => loose(),
        getBoundingClientRect: () => ({ left: 0, top: 0 }),
        addEventListener: (t, cb) => { canvasListeners[t] = cb; },
    });
    const mapCalls = [];
    const mapCtx = loose({
        fillText: (t) => mapCalls.push(['fillText', String(t)]),
        setLineDash: (d) => mapCalls.push(['setLineDash', d.join(',')]),
    });
    const mapCv = loose({ clientWidth: 300, clientHeight: 120, getContext: () => mapCtx });
    const makeEl = () => loose({
        style: {}, dataset: {}, classList: loose(), appendChild() {}, setAttribute() {},
        nextElementSibling: null, parentElement: null,
        querySelectorAll: () => [],
        querySelector: (sel) => (sel === '.dm-map-cv' ? mapCv : makeEl()),
    });
    let raf = null;
    const document = loose({
        createElement: makeEl,
        getElementById: (id) => (id === 'telemetryXAxis' ? axis : id === 'telemetryCanvas' ? canvas : id === 'dashboardContainer' ? (opts.dashboard ? makeEl() : null) : loose({ classList: loose() })),
        querySelectorAll: () => [],
        addEventListener: (t, cb) => { handlers[t] = cb; },
    });
    const bus = {
        listeners: {},
        on(t, cb) { (this.listeners[t] = this.listeners[t] || []).push(cb); },
        emit(t, d) { (this.listeners[t] || []).forEach((cb) => cb(d)); },
        scheduleRender() {}, send() {},
    };
    const meta = {
        centreline_points_pdf: [[0, 0], [500, 0]],
        track_markers: (opts.markers || [[8, 400], [9, 420], [10, 440], [11, 460], [12, 480], [15, 900]]).map(([n, st]) => ({
            kind: 'corner_marker', label: String(n), station_m: st,
        })),
    };
    const winListeners = {};
    const win = loose({
        addEventListener: (t, cb) => { winListeners[t] = cb; },
        PositionSwap: null, SESSION_CONFIG: { sessionType: opts.sessionType || 'race' }, devicePixelRatio: 1,
        getComputedStyle: () => ({ fontSize: opts.fontSize || '12px' }),
        CornerLabelLayout: require(libPath),
    });
    loadComponent('static/js/components/tiles/telemetry.js', {
        window: win, document, messageBus: bus, TEAM_COLORS: {}, DEFAULT_CAR_COLOR: '#888',
        fetch: async () => ({ ok: true, json: async () => meta }),
        requestAnimationFrame: (cb) => { raf = cb; return 0; },
    }, { expose: false });
    handlers.DOMContentLoaded();
    return { axis, canvasListeners, winListeners, canvas, bus, mapCalls, tick: () => raf && raf() };
}

const flush = () => new Promise((r) => setImmediate(r));
async function loaded(opts) {
    const h = harness(opts);
    h.bus.emit('trackMetadata', { url: '/meta' });
    await flush(); await flush();
    return h;
}

test('main trace hides 10, slides 12 right and keeps the rest under their markers', async () => {
    const { axis } = await loaded();
    const l = parseLabels(axis.innerHTML);
    assert.deepEqual(l.map((x) => x.text), ['8', '9', '11', '12', '15']);
    assert.deepEqual(l.map((x) => Math.round(x.left * 10) / 10), [365, 381, 413, 433.4, 765]);
    assert.doesNotMatch(axis.innerHTML, /corner-label-range|display:\s*none|visibility/);
});

test('D2: a last label that would have slid stays on its marker and the second from last is skipped', async () => {
    const { axis } = await loaded({ markers: [[19, 970], [20, 982]] });
    const l = parseLabels(axis.innerHTML);
    assert.deepEqual(l.map((x) => x.text), ['20']);
    assert.ok(Math.abs(l[0].left - (45 + 0.982 * 800)) < 0.01);
});

test('D1: no label extends outside a container narrower than the canvas', async () => {
    const { axis } = await loaded({ axisWidth: 740, markers: [[8, 400], [12, 700], [15, 900], [16, 960]] });
    const l = parseLabels(axis.innerHTML);
    assert.ok(l.length > 0);
    for (const x of l) {
        const w = x.text.length * CHAR_W;
        assert.ok(x.left - w / 2 >= -1e-9 && x.left + w / 2 <= 740 + 1e-9, `label ${x.text} at ${x.left} outside 740`);
    }
    assert.ok(!l.some((x) => x.text === '15'));
});

test('the em for the gaps is read from the rendered font size', async () => {
    const { axis } = await loaded({ fontSize: '24px' });
    assert.deepEqual(parseLabels(axis.innerHTML).map((x) => x.text), ['8', '10', '12', '15']);
});

test('a corner label from track data is shown as text, not markup', async () => {
    const { axis } = await loaded({ markers: [['<img src=x onerror=alert(1)>', 400]] });
    assert.doesNotMatch(axis.innerHTML, /<img/);
    assert.match(axis.innerHTML, />&lt;img src=x onerror=alert\(1\)&gt;<\/span>/);
});

test('x axis zoom recomputes the labels and double click restores them', async () => {
    const { axis, canvasListeners } = await loaded();
    for (let i = 0; i < 12; i++) {
        canvasListeners.wheel({ preventDefault() {}, clientX: 45 + 800 * 0.44, deltaY: -1 });
    }
    assert.ok(parseLabels(axis.innerHTML).some((x) => x.text === '10'));
    canvasListeners.dblclick();
    assert.deepEqual(parseLabels(axis.innerHTML).map((x) => x.text), ['8', '9', '11', '12', '15']);
});

test('drag pan recomputes the labels for the new window', async () => {
    const { axis, canvasListeners, winListeners } = await loaded();
    for (let i = 0; i < 6; i++) {
        canvasListeners.wheel({ preventDefault() {}, clientX: 45 + 800 * 0.44, deltaY: -1 });
    }
    const before = axis.innerHTML;
    assert.match(before, />8</);
    canvasListeners.mousedown({ clientX: 400 });
    winListeners.mousemove({ clientX: 0 });
    winListeners.mouseup();
    assert.notEqual(axis.innerHTML, before);
    assert.doesNotMatch(axis.innerHTML, />8</);
});

test('window resize recomputes the labels for the new width', async () => {
    const { axis, canvas, winListeners } = await loaded();
    assert.equal(parseLabels(axis.innerHTML).length, 5);
    canvas.clientWidth = 300;
    winListeners.resize();
    assert.deepEqual(parseLabels(axis.innerHTML).map((x) => x.text), ['8', '12', '15']);
});

test('the dashboard mini map draws dashed corner markers and no corner numbers', async () => {
    const { mapCalls, tick, bus } = await loaded({ sessionType: 'qualifying', dashboard: true });
    bus.emit('playback:status', { isPlaying: true });
    tick();
    assert.ok(mapCalls.some((c) => c[0] === 'setLineDash' && c[1] === '3,3'));
    const drawn = mapCalls.filter((c) => c[0] === 'fillText').map((c) => c[1]);
    assert.ok(drawn.length > 0);
    for (const n of ['8', '9', '10', '11', '12', '15']) assert.ok(!drawn.includes(n), `mini map drew corner number ${n}`);
});
