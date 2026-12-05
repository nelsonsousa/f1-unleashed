import { test } from 'node:test';
import assert from 'node:assert/strict';
import { loadComponent } from './helpers/f1_globals.mjs';

function load(fetchImpl, doc, extraGlobals = {}) {
    const docRef = { current: { addEventListener() {}, getElementById: () => null } };
    const document = new Proxy({}, { get: (_t, k) => docRef.current[k] });
    const m = loadComponent('static/js/home.js', { document, fetch: fetchImpl, window: {}, ...extraGlobals });
    docRef.current = doc;
    m.currentYear = 2026;
    return m;
}

const EV = { round: '14', cache_key: '2026-09-06_Monza', track_map: true, calibrated: true };
const SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><path class="track-outline" d="M 0 0 L 1 1"/></svg>';

function mod(fetchImpl = async () => { throw new Error('unexpected fetch'); }, doc = {}) {
    const m = load(fetchImpl, doc);
    return { get trackMapCache() { return m.trackMapCache; }, get trackMapInflight() { return m.trackMapInflight; },
             trackThumbHtml: m.trackThumbHtml, fetchTrackMap: m.fetchTrackMap, loadTrackMaps: m.loadTrackMaps,
             setYear: (y) => { m.currentYear = y; } };
}

test('no track map shows the missing thumbnail icon', () => {
    const m = mod();
    const html = m.trackThumbHtml(2026, { ...EV, track_map: false });
    assert.match(html, /gp-thumb-missing/);
    assert.doesNotMatch(html, /gp-track-(solid|dotted)/);
});

test('event without a cache key shows the missing icon even if flagged', () => {
    const m = mod();
    assert.match(m.trackThumbHtml(2026, { ...EV, cache_key: null }), /gp-thumb-missing/);
});

test('map present and calibrated renders the inline svg with the solid class', async () => {
    const m = mod(async () => ({ ok: true, text: async () => 'RAW' }));
    await m.fetchTrackMap(2026, EV, () => SVG);
    const html = m.trackThumbHtml(2026, EV);
    assert.match(html, /<svg[^>]*class="gp-track-solid"/);
    assert.doesNotMatch(html, /gp-track-dotted|gp-thumb-missing|<img/);
});

test('map present and uncalibrated renders the dotted class', async () => {
    const m = mod(async () => ({ ok: true, text: async () => 'RAW' }));
    await m.fetchTrackMap(2026, EV, () => SVG);
    const html = m.trackThumbHtml(2026, { ...EV, calibrated: false });
    assert.match(html, /<svg[^>]*class="gp-track-dotted"/);
    assert.doesNotMatch(html, /gp-track-solid/);
});

test('map expected but not yet fetched renders an empty placeholder, not the missing icon', () => {
    const m = mod();
    const html = m.trackThumbHtml(2026, EV);
    assert.match(html, /gp-thumb-loading/);
    assert.doesNotMatch(html, /gp-thumb-missing|<svg/);
});

test('fetch rejection falls back to the missing icon', async () => {
    const m = mod(async () => { throw new Error('network'); });
    const entry = await m.fetchTrackMap(2026, EV, () => SVG);
    assert.match(m.trackThumbHtml(2026, EV, entry), /gp-thumb-missing/);
});

test('non-ok response falls back to the missing icon', async () => {
    const m = mod(async () => ({ ok: false, status: 404, text: async () => '' }));
    const entry = await m.fetchTrackMap(2026, EV, () => SVG);
    assert.match(m.trackThumbHtml(2026, EV, entry), /gp-thumb-missing/);
});

test('unsafe markup rejected by the sanitiser falls back to the missing icon', async () => {
    const m = mod(async () => ({ ok: true, text: async () => 'RAW' }));
    const entry = await m.fetchTrackMap(2026, EV, () => null);
    assert.match(m.trackThumbHtml(2026, EV, entry), /gp-thumb-missing/);
});

test('a failed fetch is not cached and the next request tries again', async () => {
    let calls = 0;
    const m = mod(async () => {
        calls += 1;
        if (calls === 1) throw new Error('network');
        return { ok: true, text: async () => 'RAW' };
    });
    await m.fetchTrackMap(2026, EV, () => SVG);
    assert.equal(m.trackMapCache.has('2026|2026-09-06_Monza'), false);
    assert.equal(m.trackMapInflight.size, 0);
    const second = await m.fetchTrackMap(2026, EV, () => SVG);
    assert.equal(calls, 2);
    assert.match(m.trackThumbHtml(2026, EV, second), /gp-track-solid/);
});

test('a rejected sanitiser result is not cached either', async () => {
    let calls = 0;
    const m = mod(async () => { calls += 1; return { ok: true, text: async () => 'RAW' }; });
    await m.fetchTrackMap(2026, EV, () => null);
    await m.fetchTrackMap(2026, EV, () => SVG);
    assert.equal(calls, 2);
});

test('loadTrackMaps paints the missing icon for a failure and retries on the next render', async () => {
    let calls = 0;
    const thumb = { outerHTML: '' };
    const doc = { querySelector: () => thumb };
    const m = mod(async () => {
        calls += 1;
        if (calls === 1) throw new Error('network');
        return { ok: true, text: async () => 'RAW' };
    }, doc);
    await m.loadTrackMaps(2026, [EV], () => SVG);
    assert.match(thumb.outerHTML, /gp-thumb-missing/);
    await m.loadTrackMaps(2026, [EV], () => SVG);
    assert.equal(calls, 2);
    assert.match(thumb.outerHTML, /gp-track-solid/);
});

test('missing icon is announced as an image with a label', () => {
    const m = mod();
    const html = m.trackThumbHtml(2026, { ...EV, track_map: false });
    assert.match(html, /class="gp-thumb gp-thumb-missing"[^>]*role="img"/);
    assert.match(html, /aria-label="Track map not available"/);
});

test('calibrated and uncalibrated maps carry distinct accessible labels', async () => {
    const m = mod(async () => ({ ok: true, text: async () => 'RAW' }));
    await m.fetchTrackMap(2026, EV, () => SVG);
    const solid = m.trackThumbHtml(2026, EV);
    const dotted = m.trackThumbHtml(2026, { ...EV, calibrated: false });
    assert.match(solid, /role="img"/);
    assert.match(solid, /aria-label="Track map, calibrated"/);
    assert.match(dotted, /role="img"/);
    assert.match(dotted, /aria-label="Track map, not calibrated"/);
    assert.match(solid, /<svg[^>]*aria-hidden="true"/);
});

test('each map is fetched once per page load even when requested twice', async () => {
    let calls = 0;
    const m = mod(async () => { calls += 1; return { ok: true, text: async () => 'RAW' }; });
    await Promise.all([m.fetchTrackMap(2026, EV, () => SVG), m.fetchTrackMap(2026, EV, () => SVG)]);
    await m.fetchTrackMap(2026, EV, () => SVG);
    assert.equal(calls, 1);
});

test('the map is requested from the existing tracks endpoint', async () => {
    const urls = [];
    const m = mod(async (u) => { urls.push(u); return { ok: true, text: async () => 'RAW' }; });
    await m.fetchTrackMap(2026, EV, () => SVG);
    assert.deepEqual(urls, ['/api/v1/tracks/2026/2026-09-06_Monza/map']);
});

test('loadTrackMaps only fetches events that have a map and a key', async () => {
    const urls = [];
    const thumb = { outerHTML: '' };
    const doc = { querySelector: () => thumb };
    const m = mod(async (u) => { urls.push(u); return { ok: true, text: async () => 'RAW' }; }, doc);
    await m.loadTrackMaps(2026, [
        EV,
        { ...EV, round: '1', cache_key: '2026-03-08_Sakhir', track_map: false },
        { ...EV, round: '2', cache_key: null },
    ], () => SVG);
    assert.deepEqual(urls, ['/api/v1/tracks/2026/2026-09-06_Monza/map']);
    assert.match(thumb.outerHTML, /gp-track-solid/);
});

test('loadTrackMaps leaves the DOM alone when the year changed meanwhile', async () => {
    const thumb = { outerHTML: 'untouched' };
    const doc = { querySelector: () => thumb };
    const m = mod(async () => ({ ok: true, text: async () => 'RAW' }), doc);
    const p = m.loadTrackMaps(2026, [EV], () => SVG);
    m.setYear(2025);
    await p;
    assert.equal(thumb.outerHTML, 'untouched');
});

test('every schedule tile carries a thumbnail slot', () => {
    const grid = { innerHTML: '' };
    const doc = { getElementById: () => grid, querySelector: () => null };
    const m = load(async () => {}, doc, { escapeHtml: (s) => String(s) });
    m.eventHasAnyCached = () => false;
    m.isEventLive = () => false;
    m.eventIsOpenable = () => true;
    m.eventDateRange = () => 'Sep 4 - Sep 6';
    m.loadTrackMaps = () => {};
    m.renderScheduleCards(2026, [
        { ...EV, name: 'Italian Grand Prix', location: 'Monza', country: 'Italy' },
        { ...EV, round: '15', track_map: false, name: 'Spanish Grand Prix', location: 'Madrid', country: 'Spain' },
    ]);
    assert.equal((grid.innerHTML.match(/class="gp-thumb /g) || []).length, 2);
    assert.match(grid.innerHTML, /gp-thumb-loading/);
    assert.match(grid.innerHTML, /gp-thumb-missing/);
});
