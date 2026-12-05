import { test } from 'node:test';
import assert from 'node:assert/strict';
import { loadComponent } from './helpers/f1_globals.mjs';
import { loadFile } from './helpers/load_file.mjs';

const EVIL = '"><img src=x onerror=alert(1)>';

function load() {
    const handlers = {};
    const pane = { innerHTML: '' };
    const ns = { ui: {} };
    loadFile('static/js/utils/html_escape.js', { F1Unleashed: ns }, { expose: false });
    const tabs = {
        appendChild: () => {},
        closest: () => ({ querySelector: () => ({ appendChild: () => {} }) }),
    };
    let injected = false;
    const document = {
        readyState: 'complete',
        addEventListener: () => {},
        createElement: () => ({ dataset: {} }),
        getElementById: (id) => {
            if (id === 'rcTabs') return tabs;
            if (id !== 'pitPaneStops') return null;
            if (!injected) { injected = true; return null; }
            return pane;
        },
    };
    loadComponent('static/js/components/tiles/pit_strategy.js', {
        document,
        messageBus: { on: (t, fn) => { handlers[t] = fn; }, scheduleRender: (id, fn) => fn() },
        escapeHtml: ns.ui.escapeHtml,
        SESSION_CONFIG: { sessionId: 'S1', sessionType: 'race' },
        fetch: async () => ({ ok: false }),
    }, { expose: false });
    return { handlers, pane };
}

test('pitLossEstimate shows the predicted transit', () => {
    const { handlers, pane } = load();
    handlers.pitLossEstimate({ pit_lane_transit_s: 21.44 });
    assert.match(pane.innerHTML, /21\.4s<\/span><span class="pit-strat-title">Predicted/);
});

test('pitLossEstimate without a number changes nothing', () => {
    const { handlers, pane } = load();
    const before = pane.innerHTML;
    handlers.pitLossEstimate(null);
    handlers.pitLossEstimate({ pit_lane_transit_s: EVIL });
    assert.equal(pane.innerHTML, before);
    assert.ok(!pane.innerHTML.includes('Predicted'));
});

test('no field of a received pit stop reaches the markup unescaped', () => {
    const { handlers, pane } = load();
    handlers.pitStopTimeLoss({
        stops: [null, {
            lap: EVIL, stopNumber: EVIL, posBefore: EVIL, posAfter: EVIL, compound: EVIL, color: EVIL,
            tla: EVIL, cls: EVIL, t_pit_utc: EVIL, stationary_s: EVIL, timeLost_s: EVIL,
            aheadStops: EVIL, intAfter_s: EVIL,
        }],
        observed: { transit_s: 20, transit_std_s: EVIL },
    });
    assert.ok(pane.innerHTML.includes('pit-row'));
    assert.ok(!pane.innerHTML.includes('<img'));
    assert.ok(pane.innerHTML.includes('--team-colour:#888'));
});

test('a normal stop keeps its colour and tyre image', () => {
    const { handlers, pane } = load();
    handlers.pitStopTimeLoss({
        stops: [{ tla: 'HAM', color: '#00d2be', compound: 'MEDIUM', lap: 12, stopNumber: 1, posBefore: 3, posAfter: 5 }],
        observed: null,
    });
    assert.ok(pane.innerHTML.includes('--team-colour:#00d2be'));
    assert.ok(pane.innerHTML.includes('/static/images/tyres/medium-new.svg'));
    assert.ok(pane.innerHTML.includes('P3 → P5'));
});

const TRAPS = [{ toString: 1, valueOf: 1 }, [{ toString: 1, valueOf: 1 }]];
const FIELDS = ['lap', 'stopNumber', 'posBefore', 'posAfter', 'compound', 'color', 'tla', 'cls', 't_pit_utc',
    'stationary_s', 'timeLost_s', 'aheadStops', 'intAfter_s'];

test('a field with a non-function toString neither throws nor keeps the pit tile from rendering', () => {
    for (const trap of TRAPS) {
        for (const field of FIELDS) {
            const { handlers, pane } = load();
            const stop = { tla: 'HAM', aheadStops: 0, stopNumber: 1, [field]: trap };
            assert.doesNotThrow(() => handlers.pitStopTimeLoss({
                stops: [stop, { tla: 'VER', t_pit_utc: '2026-11-29T15:00:00' }],
                observed: { transit_s: 20, transit_std_s: trap },
            }), field);
            assert.doesNotThrow(() => handlers.pitLossEstimate({ pit_lane_transit_s: 21 }), field);
            assert.ok(pane.innerHTML.includes('VER'), field);
        }
    }
});
