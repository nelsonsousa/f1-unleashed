import { test } from 'node:test';
import assert from 'node:assert/strict';
import { homeCtx } from './helpers/home_context.mjs';

const hc = homeCtx();
const api = { buildSessionUrl: hc.buildSessionUrl, sessionHref: hc.sessionHref, liveHrefFor: hc.liveHrefFor };

const params = (url) => Object.fromEntries(new URL(url, 'http://x').searchParams);
const path = (url) => new URL(url, 'http://x').pathname;

const MONZA = { name: 'Italian Grand Prix', location: 'Monza', round: '14', cache_key: '2026-09-06_Monza' };
const SAO_PAULO = { name: 'Brazilian Grand Prix', location: 'São Paulo', round: '21', cache_key: '2026-11-08_Sao-Paulo' };
const MONZA_RACE_ENTRY = { year: '2026', event: '2026-09-06_Monza', session: 'Race', name: '2026_2026-09-06_Monza_Race' };

test('live URL carries year, event, session and mode=live as separate parameters', () => {
    const url = api.liveHrefFor(2026, MONZA, { name: 'Practice 1' }, 'practice', null);
    assert.equal(path(url), '/practice');
    assert.deepEqual(params(url), { year: '2026', event: '2026-09-06_Monza', session: 'Practice 1', mode: 'live' });
});

test('from-start URL differs from live only in the mode', () => {
    const live = params(api.sessionHref('race', 2026, MONZA, { name: 'Race' }, null, 'live'));
    const start = params(api.sessionHref('race', 2026, MONZA, { name: 'Race' }, null, 'start'));
    assert.equal(start.mode, 'start');
    assert.deepEqual({ ...start, mode: 'live' }, live);
});

test('replay URL has no mode parameter', () => {
    const url = api.sessionHref('race', 2026, MONZA, { name: 'Race' }, MONZA_RACE_ENTRY);
    assert.equal(path(url), '/race');
    assert.deepEqual(params(url), { year: '2026', event: '2026-09-06_Monza', session: 'Race' });
});

test('live and replay buttons for the same session produce the same parameters', () => {
    const live = params(api.liveHrefFor(2026, MONZA, { name: 'Race' }, 'race', MONZA_RACE_ENTRY));
    const replay = params(api.sessionHref('race', 2026, MONZA, { name: 'Race' }, MONZA_RACE_ENTRY));
    assert.deepEqual({ ...live, mode: undefined }, { ...replay, mode: undefined });
    const liveNoEntry = params(api.liveHrefFor(2026, MONZA, { name: 'Race' }, 'race', null));
    assert.deepEqual(liveNoEntry, live);
});

test('every session type keeps its own page and session value', () => {
    for (const [type, name] of [['practice', 'Practice 2'], ['qualifying', 'Qualifying'], ['race', 'Race']]) {
        const url = api.liveHrefFor(2026, MONZA, { name }, type, null);
        assert.equal(path(url), `/${type}`);
        assert.equal(params(url).session, name);
    }
});

test('an event whose location needs sanitising uses the server-provided event key untouched', () => {
    const url = api.liveHrefFor(2026, SAO_PAULO, { name: 'Race' }, 'race', null);
    assert.equal(params(url).event, '2026-11-08_Sao-Paulo');
    assert.ok(!url.includes('S%C3%A3o'));
});

test('the cached entry wins over the schedule event when both exist', () => {
    const entry = { year: '2026', event: '01_Melbourne', session: 'Race' };
    const p = params(api.sessionHref('race', 2026, MONZA, { name: 'Race' }, entry));
    assert.equal(p.event, '01_Melbourne');
});

test('no round number or underscore-joined identifier is ever produced', () => {
    const url = api.liveHrefFor(2026, MONZA, { name: 'Race' }, 'race', null);
    assert.ok(!('session' in params(url)) || !/^\d{4}_/.test(params(url).session));
    assert.ok(!url.includes('14'));
});

test('direct builder omits mode when absent and defends against missing event or session', () => {
    const p = params(api.buildSessionUrl({ page: 'race', year: 2026 }));
    assert.deepEqual(p, { year: '2026', event: '', session: '' });
});

test('no calendar event key and no cached entry: no live link is built', () => {
    const ev = { name: 'Unknown Grand Prix', location: 'Nowhere', round: '3', cache_key: null };
    assert.equal(api.liveHrefFor(2026, ev, { name: 'Race' }, 'race', null), null);
    assert.equal(api.sessionHref('race', 2026, ev, { name: 'Race' }, null, 'start'), null);
});

test('no calendar event key but a cached entry: the entry still resolves', () => {
    const ev = { name: 'Unknown Grand Prix', location: 'Nowhere', round: '3', cache_key: null };
    const p = params(api.liveHrefFor(2026, ev, { name: 'Race' }, 'race', MONZA_RACE_ENTRY));
    assert.equal(p.event, MONZA_RACE_ENTRY.event);
});
