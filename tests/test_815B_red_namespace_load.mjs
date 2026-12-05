import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import {
    makeBus, makeWindow, makeNamespace, nsGlobals, loadTolerant, makeStub, flush,
    COMPONENT_SCRIPTS, OTHER_SCRIPTS,
} from './helpers/f1_815B.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const INVENTORY = JSON.parse(readFileSync(join(here, 'fixtures', '815B', 'old_shape_inventory.json'), 'utf8'));
const ALLOWED_WINDOW_WRITES = new Set(['F1Unleashed', 'PositionSwap', 'CornerLabelLayout', 'AacFmp4']);

function both(rel, session = { sessionId: 'S1', sessionType: 'race' }) {
    const bus = makeBus();
    const ns = makeNamespace({ bus, config: session });
    const { win, written } = makeWindow();
    const g = nsGlobals({ ns, win, document: makeStub([]), decoys: true });
    g.messageBus = bus;
    loadTolerant(rel, g, { expose: false });
    return { bus, ns, win, written };
}

for (const [key, rel] of Object.entries({ ...COMPONENT_SCRIPTS, ...OTHER_SCRIPTS })) {
    test(`AC-B1 ${key} adds no application property to window other than the allowlist`, async () => {
        const h = both(rel);
        await flush();
        const extra = [...h.written].filter((k) => !ALLOWED_WINDOW_WRITES.has(k)).sort();
        assert.deepEqual(extra, []);
    });
}

for (const [key, rel] of Object.entries({ ...COMPONENT_SCRIPTS, ...OTHER_SCRIPTS })) {
    test(`AC-B7 ${key} loaded before the namespace bootstrap fails loudly instead of disabling itself`, async () => {
        const control = both(rel);
        await flush();
        assert.ok(control.ns);
        const bus = makeBus();
        const { win } = makeWindow();
        const g = nsGlobals({ ns: undefined, win, document: makeStub([]), decoys: true });
        delete g.F1Unleashed;
        delete win.F1Unleashed;
        g.messageBus = bus;
        win.SESSION_CONFIG = { sessionId: 'S1', sessionType: 'race' };
        let thrown = null;
        try {
            loadTolerant(rel, g, { expose: false });
            await flush();
        } catch (e) {
            thrown = e;
        }
        assert.ok(thrown, `${rel} loaded without window.F1Unleashed and did not throw`);
        assert.notEqual(thrown.name, 'SyntaxError');
    });
}

function baseGlobals(win) {
    class WS { constructor() { this.readyState = 1; } send() {} close() {} }
    WS.OPEN = 1;
    return {
        document: { addEventListener() {}, getElementById: () => null },
        window: win, WebSocket: WS, URLSearchParams,
        fetch: async () => { throw new Error('no network'); },
        console: { log() {}, warn() {}, error() {} },
    };
}

test('AC-B1 base.js publishes the bus, config and colours on the namespace and adds nothing else to window', () => {
    const ns = makeNamespace({ config: { sessionId: 'S1', sessionType: 'race' }, bare: true });
    const { win, written } = makeWindow();
    win.F1Unleashed = ns;
    const g = baseGlobals(win);
    g.F1Unleashed = ns;
    loadTolerant('static/js/base.js', g, { expose: false });
    assert.equal(typeof ns.messageBus, 'object');
    assert.equal(typeof ns.messageBus.on, 'function');
    assert.equal(typeof ns.messageBus.connect, 'function');
    assert.equal(typeof ns.colors.team, 'object');
    assert.deepEqual([...written].filter((k) => k !== 'F1Unleashed'), []);
});

test('AC-B7 base.js loaded before the namespace bootstrap fails loudly', () => {
    const { win } = makeWindow({ SESSION_CONFIG: { sessionId: 'S1', sessionType: 'race' } });
    let thrown = null;
    try {
        loadTolerant('static/js/base.js', baseGlobals(win), { expose: false });
    } catch (e) {
        thrown = e;
    }
    assert.ok(thrown, 'base.js loaded without window.F1Unleashed and did not throw');
    assert.notEqual(thrown.name, 'SyntaxError');
});
