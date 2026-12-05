import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const here = dirname(fileURLToPath(import.meta.url));
const SRC = readFileSync(join(here, '..', 'static', 'js', 'components', 'tiles', 'track_map.js'), 'utf8');
const CSS = readFileSync(join(here, '..', 'static', 'css', 'components', 'tiles', 'track_map.css'), 'utf8');

function sliceFn(name) {
    const start = SRC.indexOf(`function ${name}(`);
    assert.ok(start !== -1, `function ${name} not found`);
    let i = SRC.indexOf('{', start);
    let depth = 0;
    for (; i < SRC.length; i++) {
        if (SRC[i] === '{') depth++;
        else if (SRC[i] === '}') { depth--; if (depth === 0) break; }
    }
    return SRC.slice(start, i + 1);
}

function node(tag) {
    const n = {
        tagName: tag, attrs: {}, children: [], parent: null,
        setAttribute(k, v) { n.attrs[k] = String(v); },
        getAttribute(k) { return k in n.attrs ? n.attrs[k] : null; },
        appendChild(c) { c.parent = n; n.children.push(c); },
        replaceChildren() { n.children = []; },
        replaceWith(r) { const i = n.parent.children.indexOf(n); r.parent = n.parent; n.parent.children[i] = r; },
    };
    return n;
}

function build(vars, markerKinds = ['start-finish']) {
    const svg = node('svg');
    svg.props = {};
    svg.style = { setProperty: (k, v) => { svg.props[k] = v; } };
    for (const kind of markerKinds) {
        const r = node('rect');
        r.setAttribute('class', `track-marker ${kind}`);
        r.setAttribute('transform', 'translate(1, 2) rotate(90)');
        svg.appendChild(r);
    }
    svg.querySelectorAll = (sel) => svg.children.filter((c) => c.attrs.class.split(' ').includes('start-finish'));
    const document = {
        documentElement: {},
        createElementNS: (_ns, tag) => node(tag),
    };
    const getComputedStyle = () => ({ getPropertyValue: (k) => (k in vars ? String(vars[k]) : '') });
    const src = ['cssPx', 'setLineWidths', 'layoutStartFinish'].map(sliceFn).join('\n');
    const setLineWidths = new Function('document', 'getComputedStyle', `${src}; return setLineWidths;`)(document, getComputedStyle);
    return { svg, setLineWidths };
}

const sf = (svg) => svg.children.find((c) => c.attrs.class.includes('start-finish'));
const squares = (g) => g.children.map((c) => ({
    cls: c.attrs.class, x: +c.attrs.x, y: +c.attrs.y, w: +c.attrs.width, h: +c.attrs.height,
}));

test('marker width spans track width units plus the outline overhang (main)', () => {
    const { svg, setLineWidths } = build({ '--track-outline-px': '3.875', '--track-width-units': '15' });
    setLineWidths(svg, 2, false);
    assert.equal(Number(svg.props['--tm-marker-w']), 15 + 3.875 * 2);
});

test('marker width uses the mini edge width in the mini-map', () => {
    const { svg, setLineWidths } = build({ '--mini-edge-px': '3', '--track-width-units': '15' });
    setLineWidths(svg, 4, true);
    assert.equal(Number(svg.props['--tm-marker-w']), 15 + 3 * 4);
});

test('default 3x3 checker: dark in corners and centre, light elsewhere', () => {
    const { svg, setLineWidths } = build({});
    setLineWidths(svg, 1, false);
    const q = squares(sf(svg));
    assert.equal(q.length, 9);
    const dark = q.map((s) => s.cls === 'sf-cell-dark');
    assert.deepEqual(dark, [true, false, true, false, true, false, true, false, true]);
});

for (const [cols, rows] of [[3, 3], [3, 5], [5, 3]]) {
    test(`checker ${cols}x${rows}: grid fills the marker, corners dark`, () => {
        const { svg, setLineWidths } = build({ '--sf-cols': cols, '--sf-rows': rows });
        setLineWidths(svg, 1, false);
        const q = squares(sf(svg));
        assert.equal(q.length, cols * rows);
        const W = 15 + 3.875;
        const T = W / cols * rows;
        assert.ok(Math.abs(Math.min(...q.map((s) => s.x)) + W / 2) < 1e-2);
        assert.ok(Math.abs(Math.max(...q.map((s) => s.x + s.w)) - W / 2) < 1e-2);
        assert.ok(Math.abs(Math.min(...q.map((s) => s.y)) + T / 2) < 1e-2);
        assert.ok(Math.abs(Math.max(...q.map((s) => s.y + s.h)) - T / 2) < 1e-2);
        const at = (r, c) => q[r * cols + c].cls;
        for (const [r, c] of [[0, 0], [0, cols - 1], [rows - 1, 0], [rows - 1, cols - 1]]) assert.equal(at(r, c), 'sf-cell-dark');
        assert.equal(at(0, 1), 'sf-cell-light');
    });
}

for (const [cols, rows] of [[3, 3], [3, 5], [5, 3]]) {
    for (const [label, upp, mini, vars] of [
        ['main', 0.25, false, { '--track-outline-px': '3.875' }],
        ['mini', 1.8, true, { '--mini-edge-px': '3' }],
    ]) {
        test(`S/F cells are square in map units: ${cols}x${rows} ${label}`, () => {
            const { svg, setLineWidths } = build({ '--sf-cols': cols, '--sf-rows': rows, ...vars });
            setLineWidths(svg, upp, mini);
            const q = squares(sf(svg));
            assert.equal(q.length, cols * rows);
            for (const s of q) assert.ok(Math.abs(s.w - s.h) < 2e-3, `cell ${s.w} x ${s.h}`);
            const edge = mini ? 3 : 3.875;
            const W = 15 + edge * upp;
            assert.ok(Math.abs(q[0].w * cols - W) < 1e-2);
        });
    }
}

test('relayout reuses the group, keeps the transform, and rescales with unitsPerPx', () => {
    const { svg, setLineWidths } = build({});
    setLineWidths(svg, 1, false);
    const g = sf(svg);
    assert.equal(g.tagName, 'g');
    assert.equal(g.attrs.transform, 'translate(1, 2) rotate(90)');
    setLineWidths(svg, 2, false);
    assert.equal(sf(svg), g);
    assert.equal(g.children.length, 9);
    const maxX = Math.max(...squares(g).map((s) => s.x + s.w));
    assert.ok(Math.abs(maxX - (15 + 3.875 * 2) / 2) < 1e-2);
});

test('css: markers use the scaled width, 2x thickness, S/F is not a plain fill', () => {
    assert.match(CSS, /--marker-thick-mult: 2;/);
    assert.doesNotMatch(CSS, /--sf-thick-mult/);
    assert.match(CSS, /--sf-cols: 5;/);
    assert.match(CSS, /--sf-rows: 3;/);
    assert.match(CSS, /width: calc\(var\(--tm-marker-w, 8\) \* 1px\);/);
    assert.match(CSS, /height: calc\(var\(--line-thickness\) \* var\(--marker-thick-mult\)\);/);
    assert.match(CSS, /\.sf-cell-dark \{ fill: var\(--sf-dark\); \}/);
    assert.match(CSS, /\.sf-cell-light \{ fill: var\(--sf-light\); \}/);
    assert.match(CSS, /--sf-dark: var\(--track-outline, #222\);/);
    assert.match(CSS, /--sf-light: #DDD;/);
});
