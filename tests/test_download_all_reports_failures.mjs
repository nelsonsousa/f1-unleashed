import { test } from 'node:test';
import assert from 'node:assert/strict';
import { homeCtx } from './helpers/home_context.mjs';

function load(responses) {
    const alerts = [];
    const calls = [];
    const btn = { disabled: false, textContent: '' };
    const ctx = homeCtx({
        refreshCache: () => {},
        alert: (msg) => alerts.push(msg),
        console: { error() {} },
        fetch: async (url, opts) => {
            const body = JSON.parse(opts.body);
            calls.push(body.session_type);
            const r = responses[body.session_type];
            if (r instanceof Error) throw r;
            return r;
        },
    });
    ctx.currentYear = 2026;
    ctx.currentEvents = [{
        name: 'Test GP',
        sessions: [
            { name: 'FP1', date_utc: '2026-01-01T00:00:00Z' },
            { name: 'FP2', date_utc: '2026-01-01T01:00:00Z' },
            { name: 'FP3', date_utc: '2026-01-02T00:00:00Z' },
        ],
    }];
    ctx.isSessionLive = () => false;
    ctx.sessionIsCached = () => false;
    ctx.loadCachedKeys = async () => {};
    ctx.renderScheduleCards = () => {};
    const fn = ctx.window.F1Unleashed.home.downloadAllSessions;
    return { fn, alerts, calls, btn };
}

const ok = { ok: true, status: 200, json: async () => ({ success: true }) };
const fail = (status, detail) => ({ ok: false, status, json: async () => ({ detail }) });

test('reports sessions whose fetch returned an error status', async () => {
    const { fn, alerts, calls, btn } = load({ FP1: ok, FP2: fail(500, 'boom'), FP3: ok });
    await fn(2026, 'Test GP', btn, false);
    assert.deepEqual(calls, ['FP1', 'FP2', 'FP3']);
    assert.equal(alerts.length, 1);
    assert.match(alerts[0], /FP2/);
    assert.doesNotMatch(alerts[0], /FP1|FP3/);
});

test('reports sessions whose fetch threw a network error', async () => {
    const { fn, alerts, btn } = load({ FP1: ok, FP2: ok, FP3: new Error('offline') });
    await fn(2026, 'Test GP', btn, false);
    assert.equal(alerts.length, 1);
    assert.match(alerts[0], /FP3/);
});

test('no alert when every session succeeds', async () => {
    const { fn, alerts, btn } = load({ FP1: ok, FP2: ok, FP3: ok });
    await fn(2026, 'Test GP', btn, false);
    assert.equal(alerts.length, 0);
});
