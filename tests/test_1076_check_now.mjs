import { test } from 'node:test';
import assert from 'node:assert/strict';
import { loadComponent } from './helpers/f1_globals.mjs';

function stubEl() {
    return {
        textContent: '', innerHTML: '', className: '', title: '', dataset: {}, style: {}, disabled: false,
        classList: { add() {}, remove() {}, toggle() {}, contains: () => false },
        addEventListener() {}, setAttribute() {}, querySelector: () => null, querySelectorAll: () => [],
    };
}

function harness(checkResponse) {
    const calls = [];
    const cache = {};
    const doc = {
        addEventListener() {},
        getElementById: (id) => (cache[id] = cache[id] || stubEl()),
        querySelector: () => null,
        querySelectorAll: () => [],
    };
    const fetchImpl = async (url, opts) => {
        calls.push({ url, method: (opts && opts.method) || 'GET' });
        if (url.endsWith('/schedule/check-now')) return checkResponse();
        if (url.endsWith('/schedule/live-capture')) return { ok: false, status: 204, json: async () => ({}) };
        return { ok: false, status: 404, json: async () => ({}) };
    };
    const w = {};
    loadComponent('static/js/home.js', {
        document: doc, fetch: fetchImpl, window: w, console: { log() {}, error() {}, warn() {} },
        setInterval: () => 1,
    });
    return { home: w.F1Unleashed.home, el: (id) => doc.getElementById(id), calls };
}

const ok = (body) => () => ({ ok: true, status: 200, json: async () => body });

test('checkNowMessage reports a session that was not started with the reason', () => {
    const { home } = harness(ok({}));
    assert.equal(home.checkNowMessage({ available: false, capturing: false, reason: 'no session inside its polling window' }),
        'Not started: no session inside its polling window');
});

test('checkNowMessage reports connected', () => {
    const { home } = harness(ok({}));
    assert.equal(home.checkNowMessage({ available: true, capturing: true, reason: 'connected, waiting for the scheduled session to appear' }),
        'Connected: connected, waiting for the scheduled session to appear');
});

test('checkNowMessage reports still connecting', () => {
    const { home } = harness(ok({}));
    assert.equal(home.checkNowMessage({ available: false, capturing: true, reason: 'not connected yet, retrying' }),
        'Connecting: not connected yet, retrying');
});

test('clicking Check now POSTs once and shows the result then re-enables the button', async () => {
    const h = harness(ok({ available: false, capturing: false, reason: 'no session inside its polling window' }));
    await h.home.checkSignalrNow();
    const posts = h.calls.filter((c) => c.url.endsWith('/schedule/check-now'));
    assert.equal(posts.length, 1);
    assert.equal(posts[0].method, 'POST');
    assert.equal(h.el('checkNowResult').textContent, 'Not started: no session inside its polling window');
    assert.equal(h.el('checkNowBtn').disabled, false);
});

test('a capture started by Check now refreshes the live state', async () => {
    const h = harness(ok({ available: true, capturing: true, reason: 'connected' }));
    h.calls.length = 0;
    await h.home.checkSignalrNow();
    assert.ok(h.calls.some((c) => c.url.endsWith('/schedule/live-capture')));
});

test('a failing endpoint shows a failure message and re-enables the button', async () => {
    const h = harness(() => ({ ok: false, status: 500, json: async () => ({}) }));
    await h.home.checkSignalrNow();
    assert.match(h.el('checkNowResult').textContent, /^Check failed: HTTP 500/);
    assert.equal(h.el('checkNowBtn').disabled, false);
});

test('home.js no longer calls the F1 live-session endpoint', async () => {
    const h = harness(ok({}));
    await h.home.checkSignalrNow();
    assert.ok(!h.calls.some((c) => c.url.includes('live-session')));
});
