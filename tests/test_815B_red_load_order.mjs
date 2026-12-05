import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
    makeBus, makeWindow, makeNamespace, nsGlobals, loadTolerant, makeStub, fakeElement,
} from './helpers/f1_815B.mjs';

function standingsHarness({ configBeforeLoad, type }) {
    const added = [];
    const container = fakeElement();
    container.classList.add = (c) => added.push(c);
    container.addEventListener = () => {};
    const bus = makeBus();
    const ns = makeNamespace({ bus, config: configBeforeLoad ? { sessionId: 'S1', sessionType: type } : { sessionId: null }, bare: false });
    const { win } = makeWindow();
    const document = {
        getElementById: (id) => (id === 'driverList' ? container : null),
        createElement: () => fakeElement(),
        body: { appendChild() {} },
        elementFromPoint: () => null,
        addEventListener() {},
    };
    const g = nsGlobals({ ns, win, document, decoys: true });
    g.messageBus = bus;
    loadTolerant('static/js/components/tiles/standings.js', g, { expose: false });
    if (!configBeforeLoad) ns.config = { sessionId: 'S1', sessionType: type };
    bus.emit('standings', { drivers: [{ num: '44', position: 1 }] });
    return added;
}

test('AC-B7 standings reads the session type from F1Unleashed.config at load, and ignores config published after load (why config must come first)', () => {
    assert.deepEqual(standingsHarness({ configBeforeLoad: true, type: 'race' }), ['standings-race']);
    assert.deepEqual(standingsHarness({ configBeforeLoad: true, type: 'qualifying' }), ['standings-qualifying']);
    assert.deepEqual(standingsHarness({ configBeforeLoad: false, type: 'race' }), ['standings-practice']);
});

function telemetryRaceMapCount({ configBeforeLoad, type }) {
    const sink = [];
    const stubDoc = makeStub(sink);
    const toggles = [];
    const button = { dataset: { view: 'dashboard' }, addEventListener: (t, f) => toggles.push(f), classList: { toggle() {}, add() {}, remove() {} } };
    const domReady = [];
    const document = {
        getElementById: (id) => stubDoc.getElementById(id),
        createElement: () => stubDoc.createElement(),
        createElementNS: () => stubDoc.createElementNS(),
        querySelectorAll: (sel) => (sel === '#telemetryViewToggle .tile-btn' ? [button] : []),
        querySelector: () => stubDoc.q(),
        addEventListener: (t, f) => { if (t === 'DOMContentLoaded') domReady.push(f); },
        body: stubDoc.body,
    };
    const bus = makeBus();
    const ns = makeNamespace({ bus, config: configBeforeLoad ? { sessionId: 'S1', sessionType: type } : { sessionId: null } });
    const { win } = makeWindow();
    const g = nsGlobals({ ns, win, document, sink, decoys: true });
    g.messageBus = bus;
    g.requestAnimationFrame = () => 0;
    loadTolerant('static/js/components/tiles/telemetry.js', g, { expose: false });
    if (!configBeforeLoad) ns.config = { sessionId: 'S1', sessionType: type };
    domReady.forEach((f) => f());
    toggles.forEach((f) => f());
    return sink.filter((s) => /dm-map-race/.test(s)).length;
}

test('AC-B7 telemetry builds the race dashboard only when F1Unleashed.config says race or sprint at load, and ignores config published after load', () => {
    assert.equal(telemetryRaceMapCount({ configBeforeLoad: true, type: 'race' }), 1);
    assert.equal(telemetryRaceMapCount({ configBeforeLoad: true, type: 'sprint' }), 1);
    assert.equal(telemetryRaceMapCount({ configBeforeLoad: true, type: 'qualifying' }), 0);
    assert.equal(telemetryRaceMapCount({ configBeforeLoad: false, type: 'race' }), 0);
});

test('AC-B5 map_status initialises only against a bus on the namespace, and throws instead of staying silent without one', () => {
    const bus = makeBus();
    const ns = makeNamespace({ bus });
    const { win } = makeWindow();
    const g = nsGlobals({ ns, win, document: makeStub([]), decoys: false });
    loadTolerant('static/js/components/map_status.js', g, { expose: false });
    assert.equal(bus.topics.length, 5);
    const bare = makeNamespace({ bare: true });
    const { win: win2 } = makeWindow();
    const g2 = nsGlobals({ ns: bare, win: win2, document: makeStub([]), decoys: false });
    assert.throws(() => loadTolerant('static/js/components/map_status.js', g2, { expose: false }));
});
