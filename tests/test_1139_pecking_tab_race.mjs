import { test } from 'node:test';
import assert from 'node:assert/strict';
import { loadComponent } from './helpers/f1_globals.mjs';
import { loadFile } from './helpers/load_file.mjs';

function loadTile(sessionType) {
  const handlers = {};
  const fetched = [];
  const classList = { remove: () => {}, toggle: () => {} };
  const tab = { style: { display: '' } };
  const panes = { rcPaneRcm: { innerHTML: '' }, rcPanePecking: { innerHTML: '', classList } };
  const ns = { ui: {} };
  loadFile('static/js/utils/html_escape.js', { F1Unleashed: ns }, { expose: false });
  loadComponent('static/js/components/tiles/race_control.js', {
    document: {
      readyState: 'complete',
      addEventListener: () => {},
      getElementById: (id) => panes[id] || null,
      querySelector: (sel) => (sel.includes('data-tab="pecking"') ? tab : null),
      querySelectorAll: () => [],
    },
    messageBus: { on: (t, fn) => { handlers[t] = fn; }, scheduleRender: (id, fn) => fn() },
    escapeHtml: ns.ui.escapeHtml,
    SESSION_CONFIG: { sessionId: 'S1', sessionType },
    fetch: async (url) => { fetched.push(url); return { ok: false }; },
  }, { expose: false });
  return { handlers, tab, fetched, pane: panes.rcPanePecking };
}

const row = (team) => ({ rank: 1, team, color: '#ff8000', gap_s: 0, confidence: 1 });
const both = { quali_pecking_order: [row('QualiTeam')], race_pecking_order: [row('RaceTeam')] };

test('race and sprint show the pecking order tab with the race list', () => {
  for (const type of ['race', 'sprint']) {
    const { handlers, tab, fetched, pane } = loadTile(type);
    assert.equal(tab.style.display, '', type);
    assert.equal(fetched.filter((u) => u.includes('pecking_order')).length, 1, type);
    handlers.peckingOrder(both);
    assert.ok(pane.innerHTML.includes('RaceTeam') && !pane.innerHTML.includes('QualiTeam'), type);
  }
});

test('qualifying keeps the tab and practice keeps it hidden', () => {
  assert.equal(loadTile('qualifying').tab.style.display, '');
  const practice = loadTile('practice');
  assert.equal(practice.tab.style.display, 'none');
  assert.equal(practice.fetched.length, 0);
});
