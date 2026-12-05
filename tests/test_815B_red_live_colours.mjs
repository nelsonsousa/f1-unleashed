import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
    makeBus, makeWindow, makeNamespace, nsGlobals, loadTolerant, makeStub, fakeElement,
} from './helpers/f1_815B.mjs';

const OLD_DEFAULT = '#a1a1a1';
const NEW_DEFAULT = '#b2b2b2';
const NEW_TEAM = '#c3c3c3';
const DEFAULT_KEYS = ['default', 'defaultCar', 'defaultCarColor'];

function colourNamespace(bus) {
    const colors = { team: {} };
    DEFAULT_KEYS.forEach((k) => { colors[k] = OLD_DEFAULT; });
    return makeNamespace({ bus, colors, config: { sessionId: 'S1', sessionType: 'race' } });
}

function reload(ns, how) {
    if (how === 'replace') {
        const colors = { team: { 44: NEW_TEAM } };
        DEFAULT_KEYS.forEach((k) => { colors[k] = NEW_DEFAULT; });
        ns.colors = colors;
    } else if (how === 'swap-members') {
        ns.colors.team = { 44: NEW_TEAM };
        DEFAULT_KEYS.forEach((k) => { ns.colors[k] = NEW_DEFAULT; });
    } else {
        ns.colors.team['44'] = NEW_TEAM;
        DEFAULT_KEYS.forEach((k) => { ns.colors[k] = NEW_DEFAULT; });
    }
}

function standingsColours(how) {
    const bus = makeBus();
    const ns = colourNamespace(bus);
    const container = fakeElement();
    container.addEventListener = () => {};
    const document = {
        getElementById: (id) => (id === 'driverList' ? container : null),
        createElement: () => fakeElement(), body: { appendChild() {} }, elementFromPoint: () => null, addEventListener() {},
    };
    const { win } = makeWindow();
    const g = nsGlobals({ ns, win, document, decoys: true });
    g.messageBus = bus;
    loadTolerant('static/js/components/tiles/standings.js', g, { expose: false });
    reload(ns, how);
    bus.emit('standings', { drivers: [{ num: '44', position: 1 }, { num: '63', position: 2 }] });
    return [...new Set([...container.innerHTML.matchAll(/--team-color:(#[0-9a-z]+)/g)].map((m) => m[1]))];
}

for (const how of ['replace', 'swap-members', 'mutate']) {
    test(`AC-B6 standings reads team and default colours live through the namespace (${how})`, () => {
        assert.deepEqual(standingsColours(how), [NEW_TEAM, NEW_DEFAULT]);
    });
}

function telemetrySwatches(how) {
    const sink = [];
    const queue = [];
    const bus = makeBus();
    const ns = colourNamespace(bus);
    const { win } = makeWindow();
    const g = nsGlobals({ ns, win, document: makeStub(sink), sink, decoys: true });
    g.messageBus = bus;
    g.requestAnimationFrame = (f) => { queue.push(f); return queue.length; };
    loadTolerant('static/js/components/tiles/telemetry.js', g, { expose: false });
    reload(ns, how);
    bus.emit('driverList', { 44: { tla: 'HAM' }, 63: { tla: 'RUS' } });
    queue.splice(0).forEach((f) => f(1000));
    const html = sink.find((s) => /telemetry-driver-entry/.test(s)) || '';
    const colourOf = (num) => (new RegExp(`data-driver="${num}"[^>]*--swatch-color:(#[0-9a-z]+)`).exec(html) || [])[1];
    return { 44: colourOf(44), 63: colourOf(63) };
}

for (const how of ['replace', 'swap-members', 'mutate']) {
    test(`AC-B6 telemetry reads team and default colours live through the namespace (${how})`, () => {
        assert.deepEqual(telemetrySwatches(how), { 44: NEW_TEAM, 63: NEW_DEFAULT });
    });
}

test('AC-B6 no colour is stale or undefined when the namespace is empty at load and filled after the fetch', () => {
    const bus = makeBus();
    const ns = makeNamespace({ bus, colors: { team: {} }, config: { sessionId: 'S1', sessionType: 'race' } });
    const container = fakeElement();
    container.addEventListener = () => {};
    const document = {
        getElementById: (id) => (id === 'driverList' ? container : null),
        createElement: () => fakeElement(), body: { appendChild() {} }, elementFromPoint: () => null, addEventListener() {},
    };
    const { win } = makeWindow();
    const g = nsGlobals({ ns, win, document, decoys: true });
    g.messageBus = bus;
    loadTolerant('static/js/components/tiles/standings.js', g, { expose: false });
    DEFAULT_KEYS.forEach((k) => { ns.colors[k] = NEW_DEFAULT; });
    ns.colors.team = { 44: NEW_TEAM };
    bus.emit('standings', { drivers: [{ num: '44', position: 1 }, { num: '63', position: 2 }] });
    const colours = [...new Set([...container.innerHTML.matchAll(/--team-color:([^";]+)/g)].map((m) => m[1]))];
    assert.deepEqual(colours, [NEW_TEAM, NEW_DEFAULT]);
    assert.equal(colours.includes('undefined'), false);
});
