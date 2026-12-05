import { test } from 'node:test';
import assert from 'node:assert/strict';
import { loadComponent } from './helpers/f1_globals.mjs';

const START = '2026-09-04T10:17:29.981000+00:00';

function harness() {
    let socket = null;
    class FakeWebSocket {
        constructor(url) { this.url = url; this.readyState = 1; this.sent = []; socket = this; }
        send(t) { this.sent.push(JSON.parse(t)); }
        close() {}
    }
    FakeWebSocket.OPEN = 1;
    const window = { location: { protocol: 'http:', host: 'f1.test', search: '' } };
    const document = { addEventListener: () => {}, getElementById: () => null };
    const base = loadComponent('static/js/base.js', {
        document, window, WebSocket: FakeWebSocket, URLSearchParams,
        fetch: async () => { throw new Error('no network'); },
        console: { log() {}, warn() {}, error() {} },
    });
    const bus = window.F1Unleashed.messageBus;
    const events = [];
    bus.on('clock:update', (d) => events.push(['clock:update', d]));
    bus.on('stream:progress', (d) => events.push(['stream:progress', d]));
    bus.connect('2026_2026-09-06_Monza_Practice1');
    const push = (topic, data, extra = {}) => socket.onmessage({ data: JSON.stringify({ topic, data, ...extra }) });
    return { base, bus, push, events, sent: () => socket.sent };
}

function full(extra = {}) {
    return { sessionType: 'practice', isLive: false, duration: 0, offset: 0, year: 2026,
        cacheKey: '2026-09-06_Monza', startTime: null, endTime: null, ...extra };
}

test('AC-5 state:clock before startTime: messageBus.duration takes its duration', () => {
    const h = harness();
    h.push('state:full', full());
    h.push('state:clock', { offset: 0, duration: 12.5 });
    assert.equal(h.bus.duration, 12.5);
});

test('AC-5 state:stream-progress sets messageBus.duration (with or without startTime)', () => {
    const h = harness();
    h.push('state:full', full());
    h.push('state:stream-progress', { duration: 30.25, buffered: 0 });
    assert.equal(h.bus.duration, 30.25);
    h.push('state:full', full({ startTime: START, duration: 30.25, offset: 1 }));
    h.push('state:stream-progress', { duration: 45, buffered: 0 });
    assert.equal(h.bus.duration, 45);
});

test('AC-5 the second state:full with startTime and duration 0 does not wipe a known duration', () => {
    const h = harness();
    h.push('state:full', full());
    h.push('state:stream-progress', { duration: 15.1 });
    h.push('state:full', full({ startTime: START, duration: 0, offset: 0 }));
    assert.equal(h.bus.duration, 15.1);
    assert.equal(h.bus.startTime.toISOString(), '2026-09-04T10:17:29.981Z');
});

test('AC-5 zero or missing durations never replace a positive one', () => {
    const h = harness();
    h.push('state:full', full({ startTime: START, duration: 20, offset: 2 }));
    assert.equal(h.bus.duration, 20);
    h.push('state:clock', { offset: 3, duration: 0 });
    h.push('state:stream-progress', {});
    h.push('state:clock', { offset: 4 });
    h.push('state:clock', { offset: 4, duration: '99' });
    h.push('state:stream-progress', { duration: null });
    assert.equal(h.bus.duration, 20);
});

test('AC-5 every positive duration is taken, in any order of startTime', () => {
    const orders = [
        ['clock', 'progress', 'full'],
        ['full', 'clock', 'progress'],
        ['progress', 'full', 'clock'],
    ];
    for (const order of orders) {
        const h = harness();
        h.push('state:full', full());
        const seen = [];
        const step = { clock: 10, progress: 20, full: 30 };
        let d = 0;
        for (const s of order) {
            d += step[s];
            if (s === 'clock') h.push('state:clock', { offset: 1, duration: d });
            if (s === 'progress') h.push('state:stream-progress', { duration: d });
            if (s === 'full') h.push('state:full', full({ startTime: START, duration: d, offset: 1 }));
            seen.push(h.bus.duration);
        }
        const expected = order.reduce((acc, s) => { acc.push((acc.at(-1) || 0) + step[s]); return acc; }, []);
        assert.deepEqual(seen, expected, order.join(','));
    }
});

test('AC-5 clock frames after the late startTime are applied (time and offset)', () => {
    const h = harness();
    h.push('state:full', full());
    h.push('state:clock', { offset: 0.5, duration: 5 });
    assert.equal(h.events.filter(([t]) => t === 'clock:update').length, 0);
    h.push('state:full', full({ startTime: START, duration: 5, offset: 1 }));
    h.push('state:clock', { offset: 2, duration: 6 });
    const clocks = h.events.filter(([t]) => t === 'clock:update').map(([, d]) => d);
    assert.equal(clocks.length, 2);
    assert.equal(clocks[1].offset, 2);
    assert.equal(clocks[1].duration, 6);
    assert.equal(h.bus.getCurrentOffset(), 2);
    assert.equal(h.bus.duration, 6);
});

test('AC-26 seekLive lands on the server duration learnt before startTime arrived (live tab)', () => {
    const h = harness();
    h.push('state:full', full({ isLive: true }));
    h.push('state:clock', { offset: 0, duration: 42 });
    h.base.seekLive();
    assert.deepEqual(h.sent().at(-1), { cmd: 'seek', offset: 42 });
});
