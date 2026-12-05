import { test } from 'node:test';
import assert from 'node:assert/strict';
import { loadComponent } from './helpers/f1_globals.mjs';

const MIN = 60 * 1000;
const HOUR = 60 * MIN;
const NOW0 = Date.parse('2026-10-25T12:00:00Z');

function stubEl() {
    return {
        textContent: '', innerHTML: '', className: '', title: '', dataset: {}, style: {},
        classList: { add() {}, remove() {}, toggle() {}, contains: () => false },
        addEventListener() {}, setAttribute() {}, querySelector: () => null, querySelectorAll: () => [],
    };
}

function harness({ status, next = null, tz } = {}) {
    const clock = { now: NOW0 };
    const calls = [];
    const warns = [];
    const intervals = [];
    const handlers = {};
    const RealDate = Date;
    class FakeDate extends RealDate {
        constructor(...a) { if (a.length === 0) super(clock.now); else super(...a); }
        static now() { return clock.now; }
    }
    const responses = { status: { ...status }, next };
    const els = {
        authStatus: stubEl(), loginBtn: stubEl(), indicator: stubEl(), text: stubEl(),
    };
    els.authStatus.querySelector = (sel) => (sel === '.auth-indicator' ? els.indicator : sel === '.auth-text' ? els.text : null);
    const cache = {};
    const doc = {
        addEventListener(name, fn) { handlers[name] = fn; },
        getElementById(id) {
            if (els[id]) return els[id];
            return (cache[id] = cache[id] || stubEl());
        },
        querySelector: () => null,
        querySelectorAll: () => [],
    };
    const fetchImpl = async (url) => {
        calls.push(url);
        if (url.endsWith('/auth/status')) {
            if (responses.statusFail) throw new Error('down');
            return { ok: true, status: 200, json: async () => responses.status };
        }
        if (url.endsWith('/schedule/next-session')) {
            if (!responses.next) return { ok: false, status: 404, json: async () => ({}) };
            return { ok: true, status: 200, json: async () => responses.next };
        }
        if (url.endsWith('/schedule/live-session')) return { ok: false, status: 204, json: async () => ({}) };
        return { ok: false, status: 404, json: async () => ({}) };
    };
    const console_ = { log() {}, error() {}, warn: (...a) => warns.push(a.join(' ')) };
    const w = {};
    const m = loadComponent('static/js/home.js', {
        document: doc, fetch: fetchImpl, window: w, Date: FakeDate, console: console_,
        setInterval: (fn, ms) => { intervals.push({ fn, ms }); return intervals.length; },
    });
    return { m, F1Unleashed: w.F1Unleashed, els, clock, calls, warns, intervals, handlers, responses, authCalls: () => calls.filter((u) => u.endsWith('/auth/status')).length };
}

const iso = (ms) => new Date(ms).toISOString();
const valid = (ms) => ({ is_authenticated: true, expires_at: iso(ms), subscription_status: 'active', subscribed_product: 'F1 TV Pro Secret' });

test('AC1 logged in shows the word expires and the countdownDate formatted date', () => {
    const h = harness();
    const x = NOW0 + 100 * HOUR;
    h.m.updateAuthUI(valid(x));
    const expected = new Date(x).toLocaleString('en-US', {
        weekday: 'long', year: 'numeric', month: 'long', day: 'numeric', hour: '2-digit', minute: '2-digit', timeZoneName: 'short',
    });
    assert.match(h.els.text.textContent, /^Logged in/);
    assert.match(h.els.text.textContent, /expires/);
    assert.ok(h.els.text.textContent.includes(expected), h.els.text.textContent);
    assert.doesNotMatch(h.els.text.textContent, /\bin \d+ (days?|hours?)\b/);
});

test('AC1 logged in text contains no Invalid Date or NaN', () => {
    const h = harness();
    h.m.updateAuthUI(valid(NOW0 + HOUR));
    assert.doesNotMatch(h.els.text.textContent, /Invalid Date|NaN/);
});

test('AC2 subscription plan text is not rendered in text, markup or title', () => {
    const h = harness();
    h.m.updateAuthUI(valid(NOW0 + 100 * HOUR));
    for (const v of [h.els.text.textContent, h.els.text.innerHTML, h.els.authStatus.title, h.els.authStatus.innerHTML, h.els.indicator.className]) {
        assert.doesNotMatch(String(v), /F1 TV Pro Secret|auth-product|active/);
    }
});

test('AC2 subscription plan text is not rendered in the yellow and unknown-expiry states either', () => {
    const h = harness();
    h.m.updateAuthUI({ is_authenticated: true, expires_at: null, subscription_status: 'active', subscribed_product: 'PLANX' });
    assert.doesNotMatch(h.els.text.textContent + h.els.text.innerHTML + h.els.authStatus.title, /PLANX|auth-product/);
});

test('AC3 not logged in is red, shows the error text, no date, and the Login button', () => {
    const h = harness();
    h.m.updateAuthUI({ is_authenticated: false, error: 'Subscription is not active', expires_at: iso(NOW0 + 100 * HOUR), subscribed_product: 'PLANX' });
    assert.match(h.els.indicator.className, /not-logged-in/);
    assert.doesNotMatch(h.els.indicator.className, /^auth-indicator logged-in/);
    assert.equal(h.els.text.textContent, 'Subscription is not active');
    assert.doesNotMatch(h.els.text.textContent, /expires|PLANX/);
    assert.equal(h.els.loginBtn.textContent, 'Login to F1');
});

test('AC3 not logged in without error text shows Not logged in', () => {
    const h = harness();
    h.m.updateAuthUI({ is_authenticated: false });
    assert.equal(h.els.text.textContent, 'Not logged in');
    assert.match(h.els.indicator.className, /not-logged-in/);
});

test('logged in uses the logged-in dot and the Logout button', () => {
    const h = harness();
    h.m.updateAuthUI(valid(NOW0 + 100 * HOUR));
    assert.match(h.els.indicator.className, /^auth-indicator logged-in/);
    assert.doesNotMatch(h.els.indicator.className, /not-logged-in/);
    assert.equal(h.els.loginBtn.textContent, 'Logout');
});

test('green dot has no yellow class', () => {
    const h = harness();
    h.m.updateAuthUI(valid(NOW0 + 100 * HOUR));
    assert.doesNotMatch(h.els.indicator.className, /yellow/);
});

test('AC6 yellow dot when the token expires before the end of the next session within 24h', () => {
    const h = harness();
    h.m.nextSession = { session_name: 'Race', session_date: iso(NOW0 + 2 * HOUR) };
    h.m.updateAuthUI(valid(NOW0 + 3 * HOUR));
    assert.match(h.els.indicator.className, /logged-in/);
    assert.match(h.els.indicator.className, /yellow/);
    assert.match(h.els.text.textContent, /expires/);
    assert.notEqual(h.els.authStatus.title, '');
});

test('AC5 green dot when the token outlives the estimated end', () => {
    const h = harness();
    h.m.nextSession = { session_name: 'Race', session_date: iso(NOW0 + 2 * HOUR) };
    h.m.updateAuthUI(valid(NOW0 + 2 * HOUR + 180 * MIN));
    assert.doesNotMatch(h.els.indicator.className, /yellow/);
    assert.match(h.els.indicator.className, /logged-in/);
});

test('AC14 missing expiry renders yellow with unknown expiry date text and no date', () => {
    const h = harness();
    h.m.updateAuthUI({ is_authenticated: true, expires_at: null });
    assert.match(h.els.indicator.className, /logged-in/);
    assert.match(h.els.indicator.className, /yellow/);
    assert.match(h.els.text.textContent, /unknown expiry date/);
    assert.doesNotMatch(h.els.text.textContent, /expires|Invalid Date|NaN/);
    assert.deepEqual(h.warns, []);
});

test('AC15 unparseable expiry renders yellow unknown, no Invalid Date, and warns on the console', () => {
    const h = harness();
    h.m.updateAuthUI({ is_authenticated: true, expires_at: 'garbage' });
    assert.match(h.els.indicator.className, /yellow/);
    assert.match(h.els.text.textContent, /unknown expiry date/);
    assert.doesNotMatch(h.els.text.textContent, /Invalid Date|NaN/);
    assert.ok(h.warns.length >= 1);
});

test('AC16 fetch failure of auth status is red with Failed to check status', async () => {
    const h = harness();
    h.responses.statusFail = true;
    await h.m.checkAuthStatus();
    assert.match(h.els.indicator.className, /not-logged-in/);
    assert.equal(h.els.text.textContent, 'Failed to check status');
    assert.equal(h.els.loginBtn.textContent, 'Login to F1');
});

test('AC17 live session without a start time renders green even though next session would be yellow', () => {
    const h = harness();
    h.m.nextSession = { session_name: 'Race', session_date: iso(NOW0 + 2 * HOUR) };
    h.m.liveSession = { session_name: 'Practice 1', location: 'X' };
    h.m.updateAuthUI(valid(NOW0 + 3 * HOUR));
    assert.doesNotMatch(h.els.indicator.className, /yellow/);
});

test('AC17 live session with a start time is used instead of the next session', () => {
    const h = harness();
    h.m.nextSession = { session_name: 'Practice 1', session_date: iso(NOW0 + 300 * HOUR) };
    h.m.liveSession = { session_name: 'Race', session_date: iso(NOW0 - 10 * MIN), location: 'X' };
    h.m.updateAuthUI(valid(NOW0 + 60 * MIN));
    assert.match(h.els.indicator.className, /yellow/);
});

test('AC18 re-evaluation without reload turns green into yellow once the 24h mark is crossed, with no request', () => {
    const h = harness();
    const start = NOW0 + 25 * HOUR;
    h.m.nextSession = { session_name: 'Race', session_date: iso(start) };
    h.m.updateAuthUI(valid(start + 60 * MIN));
    assert.doesNotMatch(h.els.indicator.className, /yellow/);
    const before = h.calls.length;
    h.clock.now = NOW0 + 2 * HOUR;
    h.F1Unleashed.home.renderAuthIndicator(true);
    assert.match(h.els.indicator.className, /yellow/);
    assert.equal(h.calls.length, before);
});

test('AC18 hourly timer is registered after the first auth check and re-evaluates without a request', async () => {
    const h = harness({ status: valid(NOW0 + 25 * HOUR + 60 * MIN) });
    h.m.nextSession = { session_name: 'Race', session_date: iso(NOW0 + 25 * HOUR) };
    h.handlers.DOMContentLoaded().catch(() => {});
    await new Promise((r) => setImmediate(r));
    const t = h.intervals.find((i) => i.ms <= HOUR);
    assert.ok(t, 'no interval of at most one hour registered');
    assert.doesNotMatch(h.els.indicator.className, /yellow/);
    const before = h.calls.length;
    h.clock.now = NOW0 + 2 * HOUR;
    t.fn();
    assert.match(h.els.indicator.className, /yellow/);
    assert.equal(h.calls.length, before);
});

test('AC18 render before any auth status is a no-op', () => {
    const h = harness();
    assert.doesNotThrow(() => h.F1Unleashed.home.renderAuthIndicator(true));
    assert.equal(h.els.text.textContent, '');
    assert.equal(h.calls.length, 0);
});

test('AC18 loading the next session re-evaluates the colour without a second auth request', async () => {
    const h = harness({ next: { event_name: 'GP', session_name: 'Race', session_date: iso(NOW0 + 2 * HOUR) } });
    h.m.updateAuthUI(valid(NOW0 + 3 * HOUR));
    assert.doesNotMatch(h.els.indicator.className, /yellow/);
    await h.m.loadNextSession();
    assert.match(h.els.indicator.className, /yellow/);
    assert.equal(h.authCalls(), 0);
});

test('AC18 next session fetch failure re-evaluates and does not break the indicator', async () => {
    const h = harness({ next: null });
    h.m.updateAuthUI(valid(NOW0 + 3 * HOUR));
    await h.m.loadNextSession();
    assert.doesNotMatch(h.els.indicator.className, /yellow|not-logged-in/);
    assert.match(h.els.text.textContent, /expires/);
});

test('AC18 a change of live session re-evaluates the colour', async () => {
    const h = harness();
    h.m.nextSession = { session_name: 'Race', session_date: iso(NOW0 + 2 * HOUR) };
    h.m.updateAuthUI(valid(NOW0 + 3 * HOUR));
    assert.match(h.els.indicator.className, /yellow/);
    await h.m.setLiveSession({ session_name: 'Practice 1', location: 'X' });
    assert.doesNotMatch(h.els.indicator.className, /yellow/);
});

test('AC19 expired token renders red and re-fetches auth status exactly once', async () => {
    const h = harness({ status: { is_authenticated: false, error: 'Token has expired. Please log in again.' } });
    h.m.updateAuthUI(valid(NOW0 + HOUR));
    h.clock.now = NOW0 + 2 * HOUR;
    h.F1Unleashed.home.renderAuthIndicator(true);
    h.F1Unleashed.home.renderAuthIndicator(true);
    h.F1Unleashed.home.renderAuthIndicator(true);
    assert.match(h.els.indicator.className, /not-logged-in/);
    await new Promise((r) => setImmediate(r));
    assert.equal(h.authCalls(), 1);
    assert.match(h.els.indicator.className, /not-logged-in/);
    assert.equal(h.els.text.textContent, 'Token has expired. Please log in again.');
});

test('AC19 render without allowRefetch does not fetch even when expired', async () => {
    const h = harness();
    h.m.updateAuthUI(valid(NOW0 + HOUR));
    h.clock.now = NOW0 + 2 * HOUR;
    h.F1Unleashed.home.renderAuthIndicator(false);
    await new Promise((r) => setImmediate(r));
    assert.equal(h.calls.length, 0);
    assert.match(h.els.indicator.className, /not-logged-in/);
});

test('AC19 the re-fetch does not loop when the server still reports the stale expiry as authenticated', async () => {
    const stale = valid(NOW0 + HOUR);
    const h = harness({ status: stale });
    h.m.updateAuthUI(stale);
    h.clock.now = NOW0 + 2 * HOUR;
    h.F1Unleashed.home.renderAuthIndicator(true);
    await new Promise((r) => setImmediate(r));
    await new Promise((r) => setImmediate(r));
    assert.equal(h.authCalls(), 1);
    assert.match(h.els.indicator.className, /not-logged-in/);
});

test('AC19 once expired the hourly evaluation never turns it back to green or yellow', async () => {
    const h = harness({ status: valid(NOW0 + HOUR) });
    h.m.updateAuthUI(valid(NOW0 + HOUR));
    h.clock.now = NOW0 + 2 * HOUR;
    h.F1Unleashed.home.renderAuthIndicator(true);
    await new Promise((r) => setImmediate(r));
    for (let i = 0; i < 3; i++) {
        h.clock.now += HOUR;
        h.F1Unleashed.home.renderAuthIndicator(true);
        await new Promise((r) => setImmediate(r));
        assert.match(h.els.indicator.className, /not-logged-in/);
        assert.doesNotMatch(h.els.indicator.className, /^auth-indicator logged-in/);
    }
});

test('AC19 a new valid login after expiry returns to a logged-in colour', async () => {
    const h = harness({ status: valid(NOW0 + HOUR) });
    h.m.updateAuthUI(valid(NOW0 + HOUR));
    h.clock.now = NOW0 + 2 * HOUR;
    h.F1Unleashed.home.renderAuthIndicator(false);
    assert.match(h.els.indicator.className, /not-logged-in/);
    h.m.updateAuthUI(valid(NOW0 + 200 * HOUR));
    assert.match(h.els.indicator.className, /^auth-indicator logged-in/);
    assert.match(h.els.text.textContent, /expires/);
});

test('AC19 a not-logged-in answer clears the expired memory so a later login is shown', () => {
    const h = harness();
    h.m.updateAuthUI(valid(NOW0 + HOUR));
    h.clock.now = NOW0 + 2 * HOUR;
    h.F1Unleashed.home.renderAuthIndicator(false);
    h.m.updateAuthUI({ is_authenticated: false });
    h.clock.now = NOW0 - HOUR;
    h.m.updateAuthUI(valid(NOW0 + HOUR));
    assert.match(h.els.indicator.className, /^auth-indicator logged-in/);
});

const CANARY = 'CANARY-1033-NOT-A-REAL-VALUE';
const surfaces = (h) => [h.els.text.textContent, h.els.text.innerHTML, h.els.authStatus.title, h.els.indicator.className, ...h.warns].join('|');

test('AC20 and AC22 logged-in payload fields never reach the page', () => {
    const h = harness();
    h.m.updateAuthUI({
        is_authenticated: true, expires_at: iso(NOW0 + HOUR), error: CANARY,
        subscription_status: CANARY, subscribed_product: CANARY, unrelated_field: CANARY,
    });
    assert.match(h.els.text.textContent, /expires/);
    assert.doesNotMatch(surfaces(h), /CANARY-1033/);
});

test('AC20 and AC22 logged-in unknown-expiry payload fields never reach the page', () => {
    const h = harness();
    h.m.updateAuthUI({
        is_authenticated: true, expires_at: null, error: CANARY,
        subscription_status: CANARY, subscribed_product: CANARY, unrelated_field: CANARY,
    });
    assert.match(h.els.text.textContent, /unknown expiry date/);
    assert.doesNotMatch(surfaces(h), /CANARY-1033/);
});

test('AC20 and AC22 logged-out payload fields other than the error text never reach the page', () => {
    const h = harness();
    h.m.updateAuthUI({
        is_authenticated: false, error: 'Not allowed', expires_at: iso(NOW0 + HOUR),
        subscription_status: CANARY, subscribed_product: CANARY, unrelated_field: CANARY,
    });
    assert.equal(h.els.text.textContent, 'Not allowed');
    assert.doesNotMatch(surfaces(h), /CANARY-1033/);
});

test('AC20 and AC22 a payload with an unparseable expiry and canary fields does not leak', () => {
    const h = harness();
    h.m.updateAuthUI({
        is_authenticated: true, expires_at: 'garbage', error: CANARY,
        subscription_status: CANARY, subscribed_product: CANARY, unrelated_field: CANARY,
    });
    assert.ok(h.warns.length >= 1);
    assert.doesNotMatch(surfaces(h), /CANARY-1033/);
});

test('AC20 and AC22 a failed status fetch shows only the fixed failure text', async () => {
    const h = harness({ status: { is_authenticated: true, error: CANARY, subscribed_product: CANARY } });
    h.responses.statusFail = true;
    await h.m.checkAuthStatus();
    assert.equal(h.els.text.textContent, 'Failed to check status');
    assert.doesNotMatch(surfaces(h), /CANARY-1033/);
});

test('AC19 once rendered expired the dot stays red when the clock steps back, with no extra re-fetch', async () => {
    const h = harness({ status: valid(NOW0 + HOUR) });
    h.m.updateAuthUI(valid(NOW0 + HOUR));
    h.clock.now = NOW0 + 2 * HOUR;
    h.F1Unleashed.home.renderAuthIndicator(true);
    await new Promise((r) => setImmediate(r));
    assert.match(h.els.indicator.className, /not-logged-in/);
    const before = h.calls.length;
    h.clock.now = NOW0 + 30 * MIN;
    h.F1Unleashed.home.renderAuthIndicator(false);
    assert.match(h.els.indicator.className, /not-logged-in/);
    assert.doesNotMatch(h.els.indicator.className, /^auth-indicator logged-in/);
    assert.equal(h.calls.length, before);
});

const FORMAT_RE = {
    'America/New_York': [
        ['2026-03-08T06:59:00Z', /Sunday, March 8, 2026.*01:59 AM EST/],
        ['2026-03-08T07:00:00Z', /Sunday, March 8, 2026.*03:00 AM EDT/],
        ['2026-11-01T05:59:00Z', /Sunday, November 1, 2026.*01:59 AM EDT/],
        ['2026-11-01T06:00:00Z', /Sunday, November 1, 2026.*01:00 AM EST/],
    ],
    'Europe/London': [
        ['2026-03-29T00:59:00Z', /Sunday, March 29, 2026.*12:59 AM GMT/],
        ['2026-03-29T01:00:00Z', /Sunday, March 29, 2026.*02:00 AM GMT\+1|Sunday, March 29, 2026.*02:00 AM BST/],
    ],
    'UTC': [
        ['2026-10-25T18:42:00Z', /Sunday, October 25, 2026.*06:42 PM UTC/],
    ],
};

for (const [tz, cases] of Object.entries(FORMAT_RE)) {
    for (const [instant, re] of cases) {
        test(`AC12 ${tz} renders ${instant} in local time with a short zone name`, () => {
            const prev = process.env.TZ;
            process.env.TZ = tz;
            try {
                const h = harness();
                h.clock.now = Date.parse(instant) - 100 * HOUR;
                h.m.updateAuthUI({ is_authenticated: true, expires_at: instant });
                assert.match(h.els.text.textContent, re);
            } finally {
                if (prev === undefined) delete process.env.TZ; else process.env.TZ = prev;
            }
        });
    }
}
