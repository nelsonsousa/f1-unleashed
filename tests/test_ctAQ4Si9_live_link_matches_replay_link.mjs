import { test } from 'node:test';
import assert from 'node:assert/strict';
import { homeCtx } from './helpers/home_context.mjs';

const liveHrefFor = homeCtx().liveHrefFor;

function showLiveSessionHarness() {
    const urls = {};
    const stubEl = () => ({ textContent: '', classList: { add() {}, remove() {} } });
    const document = {
        getElementById: () => stubEl(),
        querySelector: () => stubEl(),
    };
    const ctx = homeCtx({ document });
    ctx.bindTimingWindow = (id, url) => { urls[id] = url; };
    ctx.countdownInterval = null;
    return { run: ctx.showLiveSession, urls };
}

const params = (url) => Object.fromEntries(new URL(url, 'http://x').searchParams);
const identity = (url) => {
    const p = params(url);
    delete p.mode;
    if (p.session !== undefined) p.session = p.session.replace(/\s+/g, '');
    return { path: new URL(url, 'http://x').pathname, ...p };
};

const YEAR = new Date().getFullYear();

const CASES = [
    { page: 'practice', sessionName: 'Practice 1', folder: 'Practice1', location: 'Monza', round: 14, cacheKey: '2026-09-06_Monza' },
    { page: 'qualifying', sessionName: 'Qualifying', folder: 'Qualifying', location: 'Monza', round: 14, cacheKey: '2026-09-06_Monza' },
    { page: 'race', sessionName: 'Race', folder: 'Race', location: 'Monza', round: 14, cacheKey: '2026-09-06_Monza' },
    { page: 'race', sessionName: 'Race', folder: 'Race', location: 'São Paulo', round: 21, cacheKey: '2026-11-08_Sao-Paulo' },
];

const scheduleEvent = (c) => ({ name: 'X Grand Prix', location: c.location, round: String(c.round), cache_key: c.cacheKey });
const cachedEntry = (c) => ({
    year: String(YEAR), event: c.cacheKey, session: c.folder,
    name: `${YEAR}_${c.cacheKey}_${c.folder}`,
});

for (const c of CASES) {
    test(`schedule card: Watch live link equals the Replay link for the same cached session (${c.location} ${c.sessionName})`, () => {
        const ev = scheduleEvent(c);
        const withEntry = liveHrefFor(YEAR, ev, { name: c.sessionName }, c.page, cachedEntry(c));
        const withoutEntry = liveHrefFor(YEAR, ev, { name: c.sessionName }, c.page, null);
        assert.deepEqual(identity(withoutEntry), identity(withEntry));
        assert.equal(params(withEntry).mode, 'live');
        assert.equal(params(withoutEntry).mode, 'live');
    });

    test(`home banner: btnLive and btnFromStart open the same session as the Replay link (${c.location} ${c.sessionName})`, () => {
        const { run, urls } = showLiveSessionHarness();
        run({
            event_name: 'X Grand Prix', session_name: c.sessionName, page: c.page,
            round: c.round, location: c.location, cache_key: c.cacheKey,
        });
        const replayLike = liveHrefFor(YEAR, scheduleEvent(c), { name: c.sessionName }, c.page, cachedEntry(c));
        assert.deepEqual(identity(urls.btnLive), identity(replayLike));
        assert.deepEqual(identity(urls.btnFromStart), identity(replayLike));
        assert.equal(params(urls.btnLive).mode, 'live');
        assert.equal(params(urls.btnFromStart).mode, 'start');
    });
}

test('no live link carries the round number inside a session identifier', () => {
    const c = CASES[0];
    const url = liveHrefFor(YEAR, scheduleEvent(c), { name: c.sessionName }, c.page, null);
    assert.ok(!/(^|[=_])14_/.test(decodeURIComponent(url)), url);
});

test('home banner: an event the calendar does not know gets no live or from-start link', () => {
    const { run, urls } = showLiveSessionHarness();
    run({
        event_name: 'X Grand Prix', session_name: 'Race', page: 'race',
        round: '', location: 'Nowhere', cache_key: null,
    });
    assert.equal(urls.btnLive, undefined);
    assert.equal(urls.btnFromStart, undefined);
});
