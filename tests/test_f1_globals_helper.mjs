import { test } from 'node:test';
import assert from 'node:assert/strict';
import { buildNamespace, loadComponent } from './helpers/f1_globals.mjs';

test('buildNamespace maps the harness inputs onto the namespace sub-objects', () => {
    const bus = { on() {} };
    const colours = { 44: '#fff' };
    const seek = () => {};
    const ns = buildNamespace({
        messageBus: bus, TEAM_COLORS: colours, DEFAULT_CAR_COLOR: '#123456',
        SESSION_CONFIG: { sessionId: 'S1', sessionType: 'race' }, F1_SETTINGS: { teamRadioAutoplay: true },
        escapeHtml: String, seekToOffset: seek, window: { F1MapStatus: { report() {} } },
    });
    assert.equal(ns.messageBus, bus);
    assert.equal(ns.colors.team, colours);
    assert.equal(ns.colors.defaultCar, '#123456');
    assert.deepEqual(ns.config, { sessionId: 'S1', sessionType: 'race' });
    assert.deepEqual(ns.settings, { teamRadioAutoplay: true });
    assert.equal(ns.ui.escapeHtml, String);
    assert.equal(ns.playback.seekToOffset, seek);
    assert.equal(typeof ns.tiles.mapStatus.report, 'function');
});

test('buildNamespace falls back to the bootstrap defaults and omits an absent bus', () => {
    const ns = buildNamespace({});
    assert.deepEqual(ns.config, { sessionId: null, sessionType: 'qualifying' });
    assert.deepEqual(ns.settings, {});
    assert.deepEqual(ns.colors, { team: {}, defaultCar: '#888888' });
    assert.equal('messageBus' in ns, false);
});

test('buildNamespace reads the config and settings from the fake window when they are not passed directly', () => {
    const ns = buildNamespace({ window: { SESSION_CONFIG: { sessionId: 'W' }, F1_SETTINGS: { a: 1 } } });
    assert.deepEqual(ns.config, { sessionId: 'W' });
    assert.deepEqual(ns.settings, { a: 1 });
});

test('loadComponent exposes the namespace on the fake window and as a free variable', () => {
    const win = {};
    const seen = {};
    loadComponent('static/js/utils/html_escape.js', { window: win }, { expose: false });
    seen.ns = win.F1Unleashed;
    assert.equal(typeof seen.ns, 'object');
    assert.equal(typeof seen.ns.config, 'object');
});

test('buildNamespace merges a partial F1Unleashed passed by the harness into the sub-objects', () => {
    const play = () => {};
    const ns = buildNamespace({ F1Unleashed: { audio: { playTeamRadio: play }, extra: 1 } });
    assert.equal(ns.audio.playTeamRadio, play);
    assert.equal(ns.extra, 1);
    assert.deepEqual(ns.config, { sessionId: null, sessionType: 'qualifying' });
});
