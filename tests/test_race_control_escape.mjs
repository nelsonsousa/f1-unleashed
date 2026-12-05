import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { loadComponent } from './helpers/f1_globals.mjs';
import { loadFile } from './helpers/load_file.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const src = readFileSync(
  join(here, '..', 'static', 'js', 'components', 'tiles', 'race_control.js'), 'utf8');

test('rcmRow escapes the race-control message (no raw ${msg.message} in the text span)', () => {
  assert.ok(src.includes('race-control-text">${escapeHtml(msg.message)}'),
    'race-control-text span must interpolate escapeHtml(msg.message)');
  assert.ok(!/race-control-text">\$\{\s*msg\.message\s*\}/.test(src),
    'raw ${msg.message} must not reach the text span');
});

test('escapeHtml (extracted from shared source) neutralises markup', () => {
  const sharedSrc = readFileSync(
    join(here, '..', 'static', 'js', 'utils', 'html_escape.js'), 'utf8');
  const m = sharedSrc.match(/function escapeHtml\(s\)\s*\{[\s\S]*?\n {4}\}/);
  assert.ok(m, 'escapeHtml function found in source');
  const escapeHtml = eval('(' + m[0] + ')');
  assert.equal(escapeHtml('<img src=x onerror=alert(1)>'),
    '&lt;img src=x onerror=alert(1)&gt;');
  assert.equal(escapeHtml(`&<>"'`), '&amp;&lt;&gt;&quot;&#39;');
});

function loadTile(sessionType) {
  const handlers = {};
  const panes = { rcPaneRcm: { innerHTML: '' }, rcPanePecking: { innerHTML: '', classList: { remove: () => {} } } };
  const ns = { ui: {} };
  loadFile('static/js/utils/html_escape.js', { F1Unleashed: ns }, { expose: false });
  loadComponent('static/js/components/tiles/race_control.js', {
    document: {
      readyState: 'complete',
      addEventListener: () => {},
      getElementById: (id) => panes[id] || null,
      querySelector: () => null,
      querySelectorAll: () => [],
    },
    messageBus: { on: (t, fn) => { handlers[t] = fn; }, scheduleRender: (id, fn) => fn() },
    escapeHtml: ns.ui.escapeHtml,
    SESSION_CONFIG: { sessionId: 'S1', sessionType },
    fetch: async () => ({ ok: false }),
  }, { expose: false });
  return { handlers, pane: panes.rcPanePecking };
}

const row = (team) => ({ rank: 1, team, color: '#ff8000', gap_s: 0.25, confidence: 1 });
const both = { quali_pecking_order: [row('QualiTeam')], race_pecking_order: [row('RaceTeam')] };

test('peckingOrder shows the list that matches the session type', () => {
  for (const [type, team, kind] of [['qualifying', 'QualiTeam', 'Qualifying'], ['race', 'RaceTeam', 'Race']]) {
    const { handlers, pane } = loadTile(type);
    handlers.peckingOrder(both);
    assert.ok(pane.innerHTML.includes(team));
    assert.ok(pane.innerHTML.includes(`${kind} pace`));
    assert.ok(pane.innerHTML.includes('--team-colour:#ff8000'));
  }
});

test('no field of a received pecking order reaches the markup unescaped', () => {
  const evil = '"><img src=x onerror=alert(1)>';
  const { handlers, pane } = loadTile('qualifying');
  handlers.peckingOrder({ quali_pecking_order: [null, { rank: evil, team: evil, color: evil, gap_s: evil, confidence: evil }] });
  assert.ok(pane.innerHTML.includes('pecking-row'));
  assert.ok(!pane.innerHTML.includes('<img'));
  assert.ok(!pane.innerHTML.includes('--team-colour'));
  handlers.peckingOrder({ quali_pecking_order: { length: 1 } });
  assert.ok(pane.innerHTML.includes('rc-empty'));
});

test('a field with a non-function toString does not make the pecking order throw', () => {
  for (const trap of [{ toString: 1, valueOf: 1 }, [{ toString: 1, valueOf: 1 }]]) {
    for (const field of ['rank', 'team', 'color', 'gap_s', 'confidence']) {
      const { handlers, pane } = loadTile('qualifying');
      assert.doesNotThrow(() => handlers.peckingOrder(
        { quali_pecking_order: [{ ...row('QualiTeam'), [field]: trap }, row('NextTeam')] }), field);
      assert.ok(pane.innerHTML.includes('NextTeam'), field);
    }
  }
});
