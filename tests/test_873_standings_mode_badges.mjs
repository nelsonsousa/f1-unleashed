import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { loadComponent } from './helpers/f1_globals.mjs';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');

function makeFakeContainer() {
    return {
        classList: { add() {}, remove() {}, contains() { return false; } },
        _stTooltipBound: false,
        addEventListener() {},
        innerHTML: '',
    };
}

function makeFakeMessageBus() {
    const listeners = {};
    const prefixListeners = [];
    return {
        restoring: false,
        on(topic, cb) {
            if (topic.endsWith(':')) { prefixListeners.push({ prefix: topic, cb }); return; }
            (listeners[topic] || (listeners[topic] = [])).push(cb);
        },
        emit(topic, data, offset_ms) {
            if (listeners[topic]) listeners[topic].forEach((cb) => cb(data, offset_ms));
            for (const p of prefixListeners) {
                if (topic.startsWith(p.prefix)) p.cb(topic, data, offset_ms);
            }
        },
        scheduleRender(id, fn) { fn(); },
        getCurrentOffset() { return 0; },
    };
}

function makeHarness(sessionType = 'race') {
    const container = makeFakeContainer();
    const fakeWindow = { SESSION_CONFIG: { sessionType }, innerWidth: 1000, innerHeight: 1000 };
    const fakeDocument = {
        getElementById: (id) => (id === 'driverList' ? container : null),
        createElement: () => ({ style: {}, className: '', appendChild() {} }),
        body: { appendChild() {} },
        elementFromPoint: () => null,
    };
    const messageBus = makeFakeMessageBus();
    loadComponent('static/js/components/tiles/standings.js', {
        window: fakeWindow, document: fakeDocument, messageBus, TEAM_COLORS: {}, DEFAULT_CAR_COLOR: '#888888',
        SESSION_CONFIG: fakeWindow.SESSION_CONFIG,
    }, { expose: false });
    messageBus.emit('standings', { drivers: [{ num: '44', position: 1 }] });
    return { messageBus, container };
}

function badges(html) {
    return [...html.matchAll(/<span class="pen-badge ([^"]*)"[^>]*>([^<]*)<\/span>/g)]
        .map((m) => ({ cls: m[1].split(/\s+/), text: m[2] }));
}

test('no driverMode row means no SM or OT badge', () => {
    const { container } = makeHarness();
    assert.deepEqual(badges(container.innerHTML), []);
});

test('SM normal and low render no badge in a race session', () => {
    const { messageBus, container } = makeHarness();
    messageBus.emit('driverMode:44', { sm: 'normal', ot: null, grip: 'normal' });
    assert.deepEqual(badges(container.innerHTML), []);
    messageBus.emit('driverMode:44', { sm: 'low', ot: null, grip: 'low' });
    assert.deepEqual(badges(container.innerHTML), []);
    assert.ok(!container.innerHTML.includes('pen-stack'));
});

test('OT detected renders an outlined green OT badge, OT active adds the solid class', () => {
    const { messageBus, container } = makeHarness();
    messageBus.emit('driverMode:44', { sm: null, ot: 'detected', grip: 'normal' });
    let b = badges(container.innerHTML);
    assert.equal(b.length, 1);
    assert.equal(b[0].text, 'OT');
    assert.ok(b[0].cls.includes('pen-ot'));
    assert.ok(!b[0].cls.includes('pen-ot-active'));
    messageBus.emit('driverMode:44', { sm: null, ot: 'active', grip: 'normal' });
    b = badges(container.innerHTML);
    assert.equal(b.length, 1);
    assert.ok(b[0].cls.includes('pen-ot') && b[0].cls.includes('pen-ot-active'));
});

test('OT detected_low renders an outlined yellow OT badge, active_low the solid yellow variant', () => {
    const { messageBus, container } = makeHarness();
    messageBus.emit('driverMode:44', { sm: null, ot: 'detected_low', grip: 'normal' });
    let b = badges(container.innerHTML);
    assert.equal(b.length, 1);
    assert.equal(b[0].text, 'OT');
    assert.ok(b[0].cls.includes('pen-ot') && b[0].cls.includes('pen-ot-low'));
    assert.ok(!b[0].cls.includes('pen-ot-active'));
    messageBus.emit('driverMode:44', { sm: null, ot: 'active_low', grip: 'normal' });
    b = badges(container.innerHTML);
    assert.ok(b[0].cls.includes('pen-ot-low') && b[0].cls.includes('pen-ot-active'));
});

test('an unknown ot value renders no OT badge', () => {
    const { messageBus, container } = makeHarness();
    messageBus.emit('driverMode:44', { sm: null, ot: 'bogus', grip: 'normal' });
    assert.deepEqual(badges(container.innerHTML), []);
});

test('OT renders alone in one stack when SM is also set', () => {
    const { messageBus, container } = makeHarness();
    messageBus.emit('driverMode:44', { sm: 'normal', ot: 'active', grip: 'normal' });
    const b = badges(container.innerHTML);
    assert.deepEqual(b.map((x) => x.text), ['OT']);
    assert.equal((container.innerHTML.match(/class="pen-stack"/g) || []).length, 1);
});

test('badges follow the latest payload and disappear when cleared', () => {
    const { messageBus, container } = makeHarness();
    messageBus.emit('driverMode:44', { sm: 'normal', ot: 'detected', grip: 'normal' });
    assert.equal(badges(container.innerHTML).length, 1);
    messageBus.emit('driverMode:44', { sm: null, ot: null, grip: 'normal' });
    assert.deepEqual(badges(container.innerHTML), []);
    assert.ok(!container.innerHTML.includes('pen-stack'));
});

test('a penalty under investigation keeps its place before the mode badges', () => {
    const { messageBus, container } = makeHarness();
    messageBus.emit('driverPenalties:44', [{ kind: 'investigation', label: 'PEN', color: 'yellow', tooltip: 't' }]);
    messageBus.emit('driverMode:44', { sm: null, ot: 'detected', grip: 'normal' });
    assert.deepEqual(badges(container.innerHTML).map((x) => x.text), ['PEN', 'OT']);
});

test('state:reset (seek, reconnect) clears the mode badges until the restored rows arrive', () => {
    const { messageBus, container } = makeHarness();
    messageBus.emit('driverMode:44', { sm: 'normal', ot: 'active', grip: 'normal' });
    messageBus.restoring = true;
    messageBus.emit('state:reset', {});
    assert.deepEqual(badges(container.innerHTML), []);
    messageBus.emit('standings', { drivers: [{ num: '44', position: 1 }] });
    messageBus.emit('driverMode:44', { sm: null, ot: 'detected', grip: 'normal' });
    messageBus.restoring = false;
    assert.deepEqual(badges(container.innerHTML).map((x) => x.text), ['OT']);
});

test('practice sessions render no SM badge either', () => {
    const { messageBus, container } = makeHarness('practice');
    messageBus.emit('driverMode:44', { sm: 'normal', ot: null, grip: 'normal' });
    assert.deepEqual(badges(container.innerHTML), []);
    messageBus.emit('driverMode:44', { sm: 'low', ot: null, grip: 'low' });
    assert.deepEqual(badges(container.innerHTML), []);
});

test('CSS: OT green outline, active OT solid green with black text', () => {
    const css = readFileSync(join(root, 'static/css/components/tiles/standings.css'), 'utf8');
    assert.ok(!/\.pen-sm/.test(css));
    assert.match(css, /\.pen-ot\s*\{\s*color:\s*var\(--c-green\);\s*\}/);
    assert.match(css, /\.pen-ot-active\s*\{[^}]*background:\s*var\(--c-green\);[^}]*color:\s*#000000;[^}]*\}/);
    assert.match(css, /\.pen-ot-low\s*\{\s*color:\s*var\(--c-yellow\);\s*\}/);
    assert.match(css, /\.pen-ot-low\.pen-ot-active\s*\{[^}]*background:\s*var\(--c-yellow\);[^}]*color:\s*#000000;[^}]*\}/);
    const badge = css.match(/\.pen-badge\s*\{[^}]*\}/)[0];
    assert.match(badge, /border:\s*0\.5px solid currentColor/);
    assert.ok(!/background/.test(badge), 'the shared badge has no fill, so the unsolid OT stays transparent');
});

test('no em dash in the touched client sources', () => {
    for (const rel of ['static/js/components/tiles/standings.js', 'static/css/components/tiles/standings.css']) {
        const added = readFileSync(join(root, rel), 'utf8').split('\n').filter((l) => /pen-(ot|mode)|driverMode|renderModeBadges/.test(l));
        for (const line of added) assert.ok(!line.includes(String.fromCharCode(0x2014)), line);
    }
});
