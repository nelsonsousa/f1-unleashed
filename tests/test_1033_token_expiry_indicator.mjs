import { test } from 'node:test';
import assert from 'node:assert/strict';
import { homeCtx } from './helpers/home_context.mjs';

const MIN = 60 * 1000;
const HOUR = 60 * MIN;
const NOW = Date.parse('2026-10-25T12:00:00Z');

const H = homeCtx();

function ev(over = {}) {
    return H.window.F1Unleashed.home.evaluateTokenIndicator({
        isAuthenticated: true,
        expiresAt: new Date(NOW + 100 * HOUR).toISOString(),
        session: null,
        live: false,
        now: NOW,
        knownExpired: false,
        ...over,
    });
}

function sess(name, startMs) {
    return { session_name: name, session_date: new Date(startMs).toISOString() };
}

test('AC3 not logged in is red even when an expiry is supplied', () => {
    const r = ev({ isAuthenticated: false, expiresAt: new Date(NOW + HOUR).toISOString(), session: sess('Race', NOW + HOUR) });
    assert.equal(r.colour, 'red');
});

test('AC3 not logged in is red with no expiry and no session', () => {
    assert.equal(ev({ isAuthenticated: false, expiresAt: null }).colour, 'red');
});

test('AC4 session more than 24h away is green even if the token expires before it', () => {
    const start = NOW + 48 * HOUR;
    const r = ev({ expiresAt: new Date(NOW + HOUR).toISOString(), session: sess('Race', start) });
    assert.equal(r.colour, 'green');
});

test('AC8 session exactly 24h away is within 24h: token expiring before the end is yellow', () => {
    const start = NOW + 24 * HOUR;
    const r = ev({ expiresAt: new Date(start + 10 * MIN).toISOString(), session: sess('Practice 1', start) });
    assert.equal(r.colour, 'yellow');
});

test('AC8 session exactly 24h away is within 24h: token expiring after the end is green', () => {
    const start = NOW + 24 * HOUR;
    const r = ev({ expiresAt: new Date(start + 90 * MIN).toISOString(), session: sess('Practice 1', start) });
    assert.equal(r.colour, 'green');
});

test('AC9 session 24h plus 1s away is plain green even when the token expires first', () => {
    const start = NOW + 24 * HOUR + 1000;
    const r = ev({ expiresAt: new Date(NOW + 2 * HOUR).toISOString(), session: sess('Practice 1', start) });
    assert.equal(r.colour, 'green');
});

test('AC8/AC9 24h minus 1s away still applies the end rule', () => {
    const start = NOW + 24 * HOUR - 1000;
    const r = ev({ expiresAt: new Date(NOW + 2 * HOUR).toISOString(), session: sess('Practice 1', start) });
    assert.equal(r.colour, 'yellow');
});

const END_CASES = [
    ['Practice 1', 90],
    ['Practice 2', 90],
    ['Practice 3', 90],
    ['Qualifying', 90],
    ['Sprint Qualifying', 90],
    ['Sprint Shootout', 90],
    ['Sprint', 90],
    ['Race', 180],
];

for (const [name, minutes] of END_CASES) {
    const start = NOW + 5 * HOUR;
    const end = start + minutes * MIN;

    test(`AC7 ${name}: estimateSessionEnd is start plus ${minutes} min`, () => {
        assert.equal(H.window.F1Unleashed.home.estimateSessionEnd(name, start), end);
    });

    test(`AC10 ${name}: token one second before the end is yellow`, () => {
        assert.equal(ev({ expiresAt: new Date(end - 1000).toISOString(), session: sess(name, start) }).colour, 'yellow');
    });

    test(`AC10 ${name}: token exactly at the end is green`, () => {
        assert.equal(ev({ expiresAt: new Date(end).toISOString(), session: sess(name, start) }).colour, 'green');
    });

    test(`AC10 ${name}: token one second after the end is green`, () => {
        assert.equal(ev({ expiresAt: new Date(end + 1000).toISOString(), session: sess(name, start) }).colour, 'green');
    });
}

test('AC7 Sprint is not treated as a Race: 100 min after start is green for Sprint, yellow for Race', () => {
    const start = NOW + 5 * HOUR;
    const x = new Date(start + 100 * MIN).toISOString();
    assert.equal(ev({ expiresAt: x, session: sess('Sprint', start) }).colour, 'green');
    assert.equal(ev({ expiresAt: x, session: sess('Race', start) }).colour, 'yellow');
});

test('AC7 Sprint Qualifying is not treated as a Race', () => {
    const start = NOW + 5 * HOUR;
    const x = new Date(start + 100 * MIN).toISOString();
    assert.equal(ev({ expiresAt: x, session: sess('Sprint Qualifying', start) }).colour, 'green');
});

test('AC11 session started 5 min ago: Race needs expiry at start plus 180 min', () => {
    const start = NOW - 5 * MIN;
    const end = start + 180 * MIN;
    assert.equal(ev({ expiresAt: new Date(end - 1000).toISOString(), session: sess('Race', start) }).colour, 'yellow');
    assert.equal(ev({ expiresAt: new Date(end).toISOString(), session: sess('Race', start) }).colour, 'green');
});

test('AC11 session started 5 min ago: end is computed from the scheduled start, not from now', () => {
    const start = NOW - 5 * MIN;
    const x = new Date(NOW + 100 * MIN).toISOString();
    assert.equal(ev({ expiresAt: x, session: sess('Practice 1', start) }).colour, 'green');
    assert.equal(ev({ expiresAt: new Date(NOW + 80 * MIN).toISOString(), session: sess('Practice 1', start) }).colour, 'yellow');
});

test('AC13 logged in with a valid expiry and no session is green', () => {
    const r = ev({ session: null, expiresAt: new Date(NOW + HOUR).toISOString() });
    assert.equal(r.colour, 'green');
    assert.equal(r.unknownExpiry, false);
    assert.ok(r.expiryDate instanceof Date);
});

test('AC14 missing expiry is yellow with unknownExpiry, with and without a session', () => {
    for (const session of [null, sess('Race', NOW + 2 * HOUR), sess('Race', NOW + 200 * HOUR)]) {
        const r = ev({ expiresAt: null, session });
        assert.equal(r.colour, 'yellow');
        assert.equal(r.unknownExpiry, true);
        assert.equal(r.expiryDate, null);
    }
});

test('AC14 empty string expiry is yellow unknown', () => {
    const r = ev({ expiresAt: '' });
    assert.equal(r.colour, 'yellow');
    assert.equal(r.unknownExpiry, true);
});

test('AC15 unparseable expiry is yellow unknown and never yields an invalid date', () => {
    for (const bad of ['not-a-date', '2026-13-45T99:99:99Z', 'NaN', 'undefined']) {
        const r = ev({ expiresAt: bad });
        assert.equal(r.colour, 'yellow', bad);
        assert.equal(r.unknownExpiry, true, bad);
        assert.equal(r.expiryDate, null, bad);
    }
});

test('AC17 live session with a start time follows the same rules', () => {
    const start = NOW - 20 * MIN;
    const live = sess('Race', start);
    assert.equal(ev({ live: true, session: live, expiresAt: new Date(start + 179 * MIN).toISOString() }).colour, 'yellow');
    assert.equal(ev({ live: true, session: live, expiresAt: new Date(start + 180 * MIN).toISOString() }).colour, 'green');
});

test('AC17 live session without a start time is green for a valid expiry', () => {
    const r = ev({ live: true, session: { session_name: 'Race' }, expiresAt: new Date(NOW + HOUR).toISOString() });
    assert.equal(r.colour, 'green');
});

test('AC17 live session without a start time and a missing expiry is still yellow', () => {
    const r = ev({ live: true, session: { session_name: 'Race' }, expiresAt: null });
    assert.equal(r.colour, 'yellow');
    assert.equal(r.unknownExpiry, true);
});

test('AC19 expiry in the past is red and flagged expired', () => {
    const r = ev({ expiresAt: new Date(NOW - 1000).toISOString(), session: sess('Race', NOW + 2 * HOUR) });
    assert.equal(r.colour, 'red');
    assert.equal(r.expired, true);
});

test('AC19 expiry exactly now is not yet expired', () => {
    const r = ev({ expiresAt: new Date(NOW).toISOString() });
    assert.equal(r.expired, false);
    assert.notEqual(r.colour, 'red');
});

test('AC19 knownExpired keeps red even though the cached expiry is in the future', () => {
    const r = ev({ expiresAt: new Date(NOW + 100 * HOUR).toISOString(), knownExpired: true });
    assert.equal(r.colour, 'red');
    assert.equal(r.expired, true);
});

test('injected now accepts a Date as well as milliseconds', () => {
    const start = NOW + 5 * HOUR;
    const a = ev({ now: new Date(NOW), expiresAt: new Date(start + 60 * MIN).toISOString(), session: sess('Practice 1', start) });
    assert.equal(a.colour, 'yellow');
});

test('AC3 not-authenticated result carries no expiry date', () => {
    const r = ev({ isAuthenticated: false });
    assert.equal(r.expiryDate, null);
});

test('AC7 a Sprint-named session containing the word Race is still +90 min, a Grand Prix race name is +180 min', () => {
    const start = NOW + 5 * HOUR;
    assert.equal(H.window.F1Unleashed.home.estimateSessionEnd('Sprint Race', start), start + 90 * MIN);
    assert.equal(H.window.F1Unleashed.home.estimateSessionEnd('Grand Prix', start), start + 180 * MIN);
});

test('AC7 session name matching is case-insensitive and tolerates a missing name', () => {
    const start = NOW + 5 * HOUR;
    assert.equal(H.window.F1Unleashed.home.estimateSessionEnd('RACE', start), start + 180 * MIN);
    assert.equal(H.window.F1Unleashed.home.estimateSessionEnd(undefined, start), start + 90 * MIN);
});
