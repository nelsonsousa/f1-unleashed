import { test } from 'node:test';
import assert from 'node:assert/strict';
import { loadComponent } from './helpers/f1_globals.mjs';

function stubEl() {
    return {
        textContent: '', innerHTML: '', className: '', title: '', dataset: {}, style: {}, disabled: false,
        hidden: undefined,
        classList: { add() {}, remove() {}, toggle() {}, contains: () => false },
        addEventListener() {}, setAttribute() {}, querySelector: () => null, querySelectorAll: () => [],
    };
}

function harness(statusResponse) {
    const cache = {};
    const doc = {
        addEventListener() {},
        getElementById: (id) => (cache[id] = cache[id] || stubEl()),
        querySelector: () => null,
        querySelectorAll: () => [],
    };
    const fetchImpl = async (url) => {
        if (url.endsWith('/schedule/connection-status')) return statusResponse();
        if (url.endsWith('/schedule/live-capture')) return { ok: false, status: 204, json: async () => ({}) };
        return { ok: false, status: 404, json: async () => ({}) };
    };
    const w = {};
    loadComponent('static/js/home.js', {
        document: doc, fetch: fetchImpl, window: w, console: { log() {}, error() {}, warn() {} },
        setInterval: () => 1,
    });
    return { home: w.F1Unleashed.home, el: (id) => doc.getElementById(id) };
}

const body = (status) => () => ({ ok: true, status: 200, json: async () => ({ status }) });
const flush = () => new Promise((resolve) => setTimeout(resolve, 20));

test('checkNowVisible is true only for an empty status', () => {
    const { home } = harness(body(null));
    assert.equal(home.checkNowVisible(null), true);
    assert.equal(home.checkNowVisible(undefined), true);
    assert.equal(home.checkNowVisible(''), true);
    assert.equal(home.checkNowVisible('   '), true);
});

test('checkNowVisible is false for LIVE and for Connected (awaiting session start)', () => {
    const { home } = harness(body(null));
    assert.equal(home.checkNowVisible('LIVE'), false);
    assert.equal(home.checkNowVisible('Connected (awaiting session start)'), false);
});

test('applyConnectionStatus with an empty status shows the panel and clears the line', () => {
    const h = harness(body(null));
    h.el('connectionStatus').textContent = 'LIVE';
    h.home.applyConnectionStatus(null);
    assert.equal(h.el('connectionStatus').textContent, '');
    assert.equal(h.el('checkNowPanel').hidden, false);
});

test('applyConnectionStatus with LIVE shows the line and hides the panel', () => {
    const h = harness(body(null));
    h.home.applyConnectionStatus('LIVE');
    assert.equal(h.el('connectionStatus').textContent, 'LIVE');
    assert.equal(h.el('checkNowPanel').hidden, true);
});

test('applyConnectionStatus with awaiting session start hides the panel', () => {
    const h = harness(body(null));
    h.home.applyConnectionStatus('Connected (awaiting session start)');
    assert.equal(h.el('connectionStatus').textContent, 'Connected (awaiting session start)');
    assert.equal(h.el('checkNowPanel').hidden, true);
});

test('the panel comes back when the status goes from connected to empty', () => {
    const h = harness(body(null));
    h.home.applyConnectionStatus('LIVE');
    h.home.applyConnectionStatus(null);
    assert.equal(h.el('checkNowPanel').hidden, false);
});

test('the live check drives the panel from the endpoint: LIVE hides it', async () => {
    const h = harness(body('LIVE'));
    await h.home.checkForLiveSession();
    await flush();
    assert.equal(h.el('connectionStatus').textContent, 'LIVE');
    assert.equal(h.el('checkNowPanel').hidden, true);
});

test('the live check drives the panel from the endpoint: null shows it', async () => {
    const h = harness(body(null));
    h.el('checkNowPanel').hidden = true;
    await h.home.checkForLiveSession();
    await flush();
    assert.equal(h.el('connectionStatus').textContent, '');
    assert.equal(h.el('checkNowPanel').hidden, false);
});

test('an unreachable status endpoint counts as an empty status: panel shown', async () => {
    const h = harness(() => ({ ok: false, status: 500, json: async () => ({}) }));
    h.el('checkNowPanel').hidden = true;
    await h.home.checkForLiveSession();
    await flush();
    assert.equal(h.el('connectionStatus').textContent, '');
    assert.equal(h.el('checkNowPanel').hidden, false);
});
