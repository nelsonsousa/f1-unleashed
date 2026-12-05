import { test } from 'node:test';
import assert from 'node:assert/strict';
import { homeCtx } from './helpers/home_context.mjs';

function stubEl() {
    const el = {
        innerHTML: '', textContent: '', clicks: [], children: {},
        classList: { add() {}, remove() {}, toggle() {}, contains: () => false },
        addEventListener(type, fn) { if (type === 'click') el.clicks.push(fn); },
        querySelector: (sel) => (el.children[sel] = el.children[sel] || stubEl()),
        querySelectorAll: () => [],
    };
    return el;
}

function harness(responses) {
    const calls = [];
    const cache = {};
    const document = {
        addEventListener() {},
        getElementById: (id) => (cache[id] = cache[id] || stubEl()),
        querySelector: () => null,
        querySelectorAll: () => [],
    };
    const fetch = async (url, opts) => {
        calls.push(`${(opts && opts.method) || 'GET'} ${url.replace(/^.*\/auth\//, '')}`);
        const next = responses.shift();
        return { ok: next.status === 200, status: next.status, json: async () => next.body };
    };
    const m = homeCtx({
        document, fetch, console: { log() {}, error() {}, warn() {} },
        setInterval: () => 1, clearInterval() {}, setTimeout: () => 1, clearTimeout() {},
    });
    const modalBody = document.getElementById('loginModalBody');
    const replaceClicks = () => modalBody.querySelector('.btn-replace-login').clicks;
    return { home: m.window.F1Unleashed.home, body: () => modalBody.innerHTML, replaceClicks, calls };
}

const busy = { status: 409, body: { success: false, error: 'A login window is already open.' } };

test('a 409 offers to close the other login window', async () => {
    const h = harness([busy]);
    await h.home.handleLogin();
    assert.match(h.body(), /btn-replace-login/);
    assert.equal(h.replaceClicks().length, 1);
});

test('other failures do not offer to close a login window', async () => {
    const h = harness([{ status: 200, body: { success: false, error: 'Xvfb did not start' } }]);
    await h.home.handleLogin();
    assert.doesNotMatch(h.body(), /btn-replace-login/);
});

test('replacing cancels without an id and then starts again', async () => {
    const h = harness([
        busy,
        { status: 200, body: { success: true } },
        { status: 200, body: { success: true, attempt_id: 'n', novnc_url: '/x' } },
    ]);
    await h.home.handleLogin();
    await h.replaceClicks()[0]();
    assert.deepEqual(h.calls, ['POST browser-login', 'DELETE browser-login', 'POST browser-login']);
});
