import { test } from 'node:test';
import assert from 'node:assert/strict';
import { makeEnv, busScenario, leafCount, BEACON_URL } from './helpers/f1_824.mjs';

function started(opts) {
    const env = makeEnv(opts).boot();
    env.start();
    return env;
}

async function oneRecord(env) {
    const sent = await env.sent();
    assert.equal(sent.length, 1, `expected exactly one transmission, got ${sent.length}`);
    assert.ok(sent[0].body && typeof sent[0].body === 'object', 'transmitted body is not a JSON object');
    return sent[0].body;
}

test('AC1 F1Unleashed.metrics exists after load with start, stop, snapshot and record', () => {
    const env = makeEnv().boot();
    const m = env.ns.metrics;
    assert.ok(m, 'F1Unleashed.metrics missing');
    for (const f of ['start', 'stop', 'snapshot', 'record']) assert.equal(typeof m[f], 'function', f);
});

test('AC1 loading the collector adds no application property to window', () => {
    const env = makeEnv().boot();
    env.start();
    assert.ok(env.ns.metrics, 'F1Unleashed.metrics missing');
    assert.deepEqual([...env.windowWrites].filter((k) => k !== 'F1Unleashed'), []);
    assert.equal('metrics' in env.window, false);
});

test('AC2 with metrics.clientBeacon false start creates no observer, timer, frame callback or request', async () => {
    const env = makeEnv({ beacon: false }).boot();
    assert.ok(env.ns.metrics, 'F1Unleashed.metrics missing');
    env.resetCounters();
    env.start();
    env.connect();
    env.full();
    env.frame(16);
    env.setHidden(true);
    env.pagehide();
    env.advance(300000);
    assert.equal(env.observers.length, 0);
    assert.equal(env.activeIntervals().length, 0);
    assert.equal(env.timers.filter((t) => t.delay === 60000).length, 0);
    assert.equal(env.rafCalls, 0);
    assert.equal(env.sentCount(), 0);
});

test('AC2 the message bus behaves identically with no collector, with it off and with it on', () => {
    const none = busScenario(makeEnv().boot({ collector: false }));
    assert.ok(none.log.length > 8);
    assert.deepEqual(none.errors, ['scheduled render failed']);
    const off = makeEnv({ beacon: false }).boot();
    off.start();
    assert.ok(off.ns.metrics, 'F1Unleashed.metrics missing');
    assert.deepEqual(busScenario(off), none);
    const on = makeEnv({ beacon: true }).boot();
    on.start();
    assert.ok(on.ns.metrics, 'F1Unleashed.metrics missing');
    assert.deepEqual(busScenario(on), none);
});

test('AC2 hook calls in the bus are guarded when F1Unleashed.metrics is absent', () => {
    const env = makeEnv().boot({ collector: false });
    assert.equal(env.ns.metrics, undefined);
    assert.doesNotThrow(() => busScenario(env));
});

test('AC2 stop releases every observer, timer and frame callback and silences later beacons', async () => {
    const env = started();
    assert.ok(env.observers.length > 0, 'start created no observer');
    assert.ok(env.activeIntervals().length > 0, 'start created no periodic timer');
    env.ns.metrics.stop();
    assert.ok(env.observers.every((o) => o.disconnected));
    assert.equal(env.activeTimers().length, 0);
    assert.equal(env.rafQueue.length, 0);
    env.emit('longtask', [{ duration: 300 }]);
    env.setHidden(true);
    env.pagehide();
    env.advance(300000);
    assert.equal(env.sentCount(), 0);
});

test('AC2 start twice does not duplicate timers or observers', () => {
    const env = started();
    const observers = env.observers.length;
    env.start();
    assert.equal(env.activeIntervals().length, 1);
    assert.equal(env.observers.length, observers);
});

test('AC2 the setting is applied live: off then on again without reloading the script', () => {
    const env = started();
    env.ns.metrics.stop();
    env.ns.settings = { metrics: { clientBeacon: false } };
    env.resetCounters();
    env.start();
    assert.equal(env.observers.length, 0);
    assert.equal(env.activeTimers().length, 0);
    env.ns.settings = { metrics: { clientBeacon: true } };
    env.start();
    assert.equal(env.activeIntervals().length, 1);
    assert.ok(env.observers.length > 0);
});

test('AC3 M1 aggregates a scripted long task sequence exactly', async () => {
    const env = started();
    env.emit('longtask', [{ duration: 60 }, { duration: 120 }, { duration: 300 }, { duration: 260 }]);
    const s = env.ns.metrics.snapshot();
    assert.deepEqual(s.longTasks, { count: 4, totalMs: 740, maxMs: 300, over100: 3, over250: 2 });
});

test('AC3 M1 observes the longtask type without buffered history', () => {
    const env = started();
    const calls = env.observeCalls.filter((c) => c.resolved === 'longtask');
    assert.equal(calls.length, 1);
    assert.notEqual(calls[0].buffered, true);
});

test('AC3 snapshot does not reset the window and the next periodic record starts from zero', async () => {
    const env = started();
    env.emit('longtask', [{ duration: 120 }]);
    assert.deepEqual(env.ns.metrics.snapshot(), env.ns.metrics.snapshot());
    env.advance(60000);
    env.emit('longtask', [{ duration: 70 }]);
    env.advance(60000);
    const sent = await env.sent();
    assert.equal(sent.length, 2);
    assert.equal(sent[0].body.longTasks.count, 1);
    assert.equal(sent[0].body.longTasks.maxMs, 120);
    assert.equal(sent[1].body.longTasks.count, 1);
    assert.equal(sent[1].body.longTasks.maxMs, 70);
});

test('AC4 M2 buckets a scripted frame sequence exactly', () => {
    const env = started();
    env.frame(16);
    for (const dt of [16, 16, 25, 40, 70, 150]) env.frame(dt);
    const f = env.ns.metrics.snapshot().frames;
    assert.deepEqual(f.buckets, [2, 1, 1, 1, 1]);
    assert.equal(f.count, 6);
    assert.equal(f.maxMs, 150);
});

test('AC4 M2 ignores frame deltas while the page is hidden', () => {
    const env = started();
    env.frame(16);
    env.frame(16);
    env.setHidden(true);
    for (let i = 0; i < 3; i++) env.frame(500);
    env.setHidden(false);
    env.frame(16);
    env.frame(16);
    env.frame(16);
    const f = env.ns.metrics.snapshot().frames;
    assert.equal(f.buckets[4], 0);
    assert.ok(f.maxMs < 100);
});

test('AC5 M3 reports total flush time and the slowest render ids', () => {
    const env = started();
    const bus = env.ns.messageBus;
    const cost = (ms) => () => { env.now += ms; };
    bus.scheduleRender('a', cost(12));
    bus.scheduleRender('b', cost(3));
    bus.scheduleRender('c', cost(7));
    bus.scheduleRender('d', cost(1));
    env.frame(16);
    const f = env.ns.metrics.snapshot().flush;
    assert.equal(f.count, 1);
    assert.equal(f.maxMs, 23);
    assert.deepEqual(f.slowest, [{ id: 'a', ms: 12 }, { id: 'c', ms: 7 }, { id: 'b', ms: 3 }]);
});

test('AC5 M3 a render function that throws is still reported and still isolated', () => {
    const env = started();
    const bus = env.ns.messageBus;
    const ran = [];
    bus.scheduleRender('boom', () => { env.now += 9; throw new Error('render failed'); });
    bus.scheduleRender('after', () => ran.push('after'));
    assert.doesNotThrow(() => env.frame(16));
    assert.deepEqual(ran, ['after']);
    assert.deepEqual(env.consoleCalls.error.map((a) => String(a[0])), ['scheduled render failed']);
    const f = env.ns.metrics.snapshot().flush;
    assert.equal(f.count, 1);
    assert.equal(f.slowest[0].id, 'boom');
    assert.equal(f.slowest[0].ms, 9);
});

test('AC6 M4 counts messages and records max handler time and max queue age', () => {
    const env = started();
    env.connect();
    env.ns.messageBus.on('slow', () => { env.now += 7; });
    env.ns.messageBus.on('fast', () => { env.now += 2; });
    env.now = 2000;
    env.push('slow', {}, {}, 1400);
    env.push('fast', {}, {}, 1990);
    env.push('slow', {}, {}, 1990);
    const b = env.ns.metrics.snapshot().bus;
    assert.equal(b.messages, 3);
    assert.equal(b.maxHandlerMs, 7);
    assert.equal(b.maxQueueAgeMs, 600);
    assert.equal(b.buckets.length, 5);
    assert.equal(b.buckets.reduce((a, c) => a + c, 0), 3);
});

test('AC7 M5 measures seek:start to the first post-restore flush', () => {
    const env = started();
    env.connect();
    env.full();
    env.ns.playback.seekToOffset(30);
    env.advance(800);
    env.push('state:restore', [], { offset_ms: 30000 });
    env.ns.messageBus.scheduleRender('x', () => {});
    env.push('state:restore-done', {});
    const s = env.ns.metrics.snapshot().seek;
    assert.equal(s.count, 1);
    assert.equal(s.maxMs, 800);
    assert.equal(s.lastMs, 800);
});

test('AC7 M5 a seek that never completes yields no value, not zero', () => {
    const env = started();
    env.connect();
    env.full();
    env.ns.playback.seekToOffset(30);
    env.advance(5000);
    const s = env.ns.metrics.snapshot().seek;
    assert.ok(s === undefined || s === null || s.count === 0, JSON.stringify(s));
    if (s) {
        assert.ok(s.lastMs === undefined || s.lastMs === null);
        assert.ok(s.maxMs === undefined || s.maxMs === null);
    }
});

test('AC8 M6 event timing aggregates the worst duration and the count over 200 ms', () => {
    const env = started();
    const calls = env.observeCalls.filter((c) => c.resolved === 'event');
    assert.equal(calls.length, 1);
    assert.equal(calls[0].durationThreshold, 100);
    env.emit('event', [{ duration: 120, name: 'click' }, { duration: 250, name: 'keydown' }, { duration: 400, name: 'pointerup' }]);
    assert.deepEqual(env.ns.metrics.snapshot().inputDelay, { maxMs: 400, over200: 2 });
});

test('AC8 M6 never records the target or key of an event', () => {
    const env = started();
    env.emit('event', [{ duration: 250, name: 'keydown', target: { id: 'secret-field' }, key: 'x' }]);
    const text = JSON.stringify(env.ns.metrics.snapshot());
    assert.equal(text.includes('secret-field'), false);
    assert.equal(text.includes('keydown'), false);
});

test('AC8 M7 counts a reconnect and the time spent disconnected', () => {
    const env = started();
    const ws = env.connect();
    env.full();
    ws.onclose();
    env.advance(1000);
    const second = env.socket();
    assert.notEqual(second, ws);
    env.advance(1000);
    second.onopen();
    const r = env.ns.metrics.snapshot().reconnects;
    assert.equal(r.count, 1);
    assert.ok(r.disconnectedMs >= 1000 && r.disconnectedMs <= 2000, String(r.disconnectedMs));
});

test('AC8 M7 failed reconnect attempts are one episode and the whole outage is the disconnected time', () => {
    const env = started();
    const first = env.connect();
    env.full();
    first.onclose();
    env.advance(1000);
    const second = env.socket();
    assert.notEqual(second, first);
    second.onclose();
    env.advance(2000);
    const third = env.socket();
    assert.notEqual(third, second);
    env.advance(500);
    third.onopen();
    const r = env.ns.metrics.snapshot().reconnects;
    assert.equal(r.count, 1);
    assert.equal(r.disconnectedMs, 3500);
});

test('AC8 M7 a second outage after a successful reconnect is a second episode', () => {
    const env = started();
    const first = env.connect();
    env.full();
    first.onclose();
    env.advance(1000);
    env.socket().onopen();
    env.advance(5000);
    env.socket().onclose();
    env.advance(1000);
    env.socket().onopen();
    const r = env.ns.metrics.snapshot().reconnects;
    assert.equal(r.count, 2);
    assert.equal(r.disconnectedMs, 2000);
});

test('AC8 M8 samples the JS heap at beacon time', async () => {
    const env = started();
    env.emit('longtask', [{ duration: 80 }]);
    env.advance(60000);
    const body = await oneRecord(env);
    assert.equal(body.heapBytes, 50000000);
});

test('AC8 with no PerformanceObserver types and no performance.memory the fields are absent and the page works', async () => {
    const env = makeEnv({ supported: [], memory: null }).boot();
    assert.doesNotThrow(() => env.start());
    env.connect();
    env.frame(16);
    env.frame(16);
    const s = env.ns.metrics.snapshot();
    assert.equal('longTasks' in s, false);
    assert.equal('inputDelay' in s, false);
    assert.equal('heapBytes' in s, false);
    assert.equal(s.frames.count, 1);
    assert.doesNotThrow(() => busScenario(env));
});

test('AC8 with no PerformanceObserver at all start does not throw', () => {
    const env = makeEnv({ hasObserver: false }).boot();
    assert.doesNotThrow(() => env.start());
    assert.ok(env.ns.metrics);
});

test('AC9 the window summary stays fixed size after 100000 messages, 10000 frames and 1000 render ids', () => {
    const env = started();
    env.connect();
    env.full();
    const run = (messages, frames, ids) => {
        for (let i = 0; i < messages; i++) env.push('probe', { i }, {}, env.now);
        for (let i = 0; i < frames; i++) env.frame(16 + (i % 7));
        for (let i = 0; i < ids; i++) env.ns.messageBus.scheduleRender(`id-${i}`, () => { env.now += 1; });
        env.frame(16);
    };
    run(1000, 100, 10);
    const a = env.ns.metrics.snapshot();
    run(100000, 10000, 1000);
    const b = env.ns.metrics.snapshot();
    assert.equal(leafCount(b), leafCount(a));
    assert.equal(b.flush.slowest.length, 3);
    assert.ok(JSON.stringify(b).length < JSON.stringify(a).length + 200);
});

test('AC9 record with 10000 distinct names or odd values does not throw or grow the summary', () => {
    const env = started();
    const before = leafCount(env.ns.metrics.snapshot());
    assert.doesNotThrow(() => {
        for (let i = 0; i < 10000; i++) env.ns.metrics.record(`name-${i}`, i);
        env.ns.metrics.record('x', NaN);
        env.ns.metrics.record('x', undefined);
        env.ns.metrics.record(undefined, 1);
    });
    assert.equal(leafCount(env.ns.metrics.snapshot()), before);
});

test('AC10 one periodic record per 60 s of fake time and none when the window is empty', async () => {
    const env = started();
    env.advance(60000);
    assert.equal(env.sentCount(), 0);
    env.emit('longtask', [{ duration: 90 }]);
    env.advance(59999);
    assert.equal(env.sentCount(), 0);
    env.advance(1);
    const body = await oneRecord(env);
    assert.equal(body.longTasks.count, 1);
    assert.ok(Math.abs(body.windowMs - 60000) <= 1000 || Math.abs(body.windowMs - 120000) <= 1000, String(body.windowMs));
    env.advance(60000);
    assert.equal(env.sentCount(), 1);
    env.emit('longtask', [{ duration: 90 }]);
    env.advance(60000);
    assert.equal(env.sentCount(), 2);
});

test('AC10 page hide sends the partial window once via sendBeacon with an application/json Blob', async () => {
    const env = started();
    env.emit('longtask', [{ duration: 90 }]);
    env.advance(20000);
    env.setHidden(true);
    env.pagehide();
    const sent = await env.sent();
    assert.equal(sent.length, 1);
    assert.equal(sent[0].via, 'sendBeacon');
    assert.ok(sent[0].url.endsWith(BEACON_URL), sent[0].url);
    assert.equal(sent[0].type, 'application/json');
    assert.equal(sent[0].body.longTasks.count, 1);
    assert.ok(Math.abs(sent[0].body.windowMs - 20000) <= 1000);
});

function fireTick(env) {
    const tick = env.timers.find((t) => t.active && t.kind === 'interval' && t.delay === 60000);
    assert.ok(tick, 'no periodic timer');
    tick.fn();
}

test('B-1 the periodic send is not built or sent on the frame that triggers it', async () => {
    const env = started();
    env.emit('longtask', [{ duration: 90 }]);
    env.advance(30000);
    fireTick(env);
    assert.equal(env.sentCount(), 0);
    assert.equal(env.ns.metrics.snapshot().longTasks, undefined);
    env.advance(0);
    const body = await oneRecord(env);
    assert.equal(body.longTasks.count, 1);
});

test('B-1 data recorded after the tick belongs to the next window, not the deferred record', async () => {
    const env = started();
    env.emit('longtask', [{ duration: 90 }]);
    fireTick(env);
    env.emit('longtask', [{ duration: 70 }]);
    env.advance(0);
    const sent = await env.sent();
    assert.equal(sent.length, 1);
    assert.equal(sent[0].body.longTasks.count, 1);
    assert.equal(sent[0].body.longTasks.maxMs, 90);
    assert.equal(env.ns.metrics.snapshot().longTasks.count, 1);
});

test('B-1 page hide right after a tick sends the pending record once, synchronously, with no duplicate later', async () => {
    const env = started();
    env.emit('longtask', [{ duration: 90 }]);
    fireTick(env);
    assert.equal(env.sentCount(), 0);
    env.setHidden(true);
    env.pagehide();
    assert.equal(env.sentCount(), 1);
    env.advance(120000);
    assert.equal(env.sentCount(), 1);
});

test('B-1 stopping the collector discards a deferred record that has not been sent', () => {
    const env = started();
    env.emit('longtask', [{ duration: 90 }]);
    fireTick(env);
    env.ns.metrics.stop();
    env.advance(120000);
    assert.equal(env.sentCount(), 0);
});

test('B-1 page hide itself sends synchronously inside the event', () => {
    const env = started();
    env.emit('longtask', [{ duration: 90 }]);
    env.pagehide();
    assert.equal(env.sentCount(), 1);
});

test('B-1 with requestIdleCallback present the periodic send waits for idle with a timeout and page hide still sends at once', async () => {
    const idle = [];
    const env = makeEnv();
    env.globals.requestIdleCallback = (cb, opts) => { idle.push({ cb, opts }); return idle.length; };
    env.boot();
    env.start();
    env.emit('longtask', [{ duration: 90 }]);
    fireTick(env);
    env.advance(0);
    assert.equal(env.sentCount(), 0);
    assert.equal(idle.length, 1);
    assert.equal(typeof idle[0].opts.timeout, 'number');
    assert.ok(idle[0].opts.timeout > 0 && idle[0].opts.timeout <= 5000);
    idle[0].cb({ didTimeout: false, timeRemaining: () => 10 });
    const body = await oneRecord(env);
    assert.equal(body.longTasks.count, 1);
    env.emit('longtask', [{ duration: 80 }]);
    fireTick(env);
    env.pagehide();
    assert.equal(env.sentCount(), 2);
    idle[1].cb({ didTimeout: true, timeRemaining: () => 0 });
    assert.equal(env.sentCount(), 2);
});

test('AC10 a tab switch fires visibilitychange to hidden without pagehide and still flushes exactly one record', async () => {
    const env = started();
    env.emit('longtask', [{ duration: 90 }]);
    env.advance(20000);
    env.setHidden(true);
    const sent = await env.sent();
    assert.equal(sent.length, 1);
    assert.equal(sent[0].via, 'sendBeacon');
    assert.equal(sent[0].body.longTasks.count, 1);
    env.setHidden(false);
    assert.equal(env.sentCount(), 1);
});

test('AC7 an ordinary flush after seek:start and before the restore is not recorded as a seek latency', () => {
    const env = started();
    env.connect();
    env.full();
    env.ns.playback.seekToOffset(30);
    env.advance(100);
    env.ns.messageBus.scheduleRender('x', () => {});
    env.frame(16);
    assert.equal(env.ns.metrics.snapshot().seek, undefined);
    env.advance(700);
    env.push('state:restore', [], { offset_ms: 30000 });
    env.ns.messageBus.scheduleRender('y', () => {});
    env.push('state:restore-done', {});
    const s = env.ns.metrics.snapshot().seek;
    assert.equal(s.count, 1);
    assert.ok(s.lastMs >= 800, String(s.lastMs));
});

test('AC2 the bus hook guard tolerates F1Unleashed.metrics being an object with no hooks', () => {
    const none = busScenario(makeEnv().boot({ collector: false }));
    const env = makeEnv().boot({ collector: false });
    env.ns.metrics = {};
    let result;
    assert.doesNotThrow(() => { result = busScenario(env); });
    assert.deepEqual(result, none);
});

test('AC10 pagehide alone also flushes, and an empty window sends nothing on hide', async () => {
    const env = started();
    env.setHidden(true);
    env.pagehide();
    assert.equal(env.sentCount(), 0);
    env.setHidden(false);
    env.emit('longtask', [{ duration: 90 }]);
    env.pagehide();
    assert.equal(env.sentCount(), 1);
});

for (const [name, setup] of [
    ['a long task over 250 ms', (env) => env.emit('longtask', [{ duration: 300 }])],
    ['five frames over 100 ms', (env) => { env.frame(16); for (let i = 0; i < 5; i++) env.frame(150); }],
    ['a seek over 2 s', (env) => {
        env.connect(); env.full(); env.ns.playback.seekToOffset(30); env.advance(2500);
        env.push('state:restore', [], { offset_ms: 30000 });
        env.ns.messageBus.scheduleRender('x', () => {});
        env.push('state:restore-done', {});
    }],
    ['a queue age over 1 s', (env) => { env.connect(); env.now = 5000; env.push('probe', {}, {}, 3500); }],
]) {
    test(`AC10 breach: ${name} sets the breach flag in the next record without an extra request`, async () => {
        const env = started();
        setup(env);
        assert.equal(env.sentCount(), 0);
        env.advance(60000);
        const body = await oneRecord(env);
        assert.equal(body.breach, true);
    });
}

for (const [name, setup] of [
    ['a long task of 240 ms', (env) => env.emit('longtask', [{ duration: 240 }])],
    ['four frames over 100 ms', (env) => { env.frame(16); for (let i = 0; i < 4; i++) env.frame(150); }],
    ['a seek of 1.5 s', (env) => {
        env.connect(); env.full(); env.ns.playback.seekToOffset(30); env.advance(1500);
        env.push('state:restore', [], { offset_ms: 30000 });
        env.ns.messageBus.scheduleRender('x', () => {});
        env.push('state:restore-done', {});
    }],
    ['a queue age of 0.9 s', (env) => { env.connect(); env.now = 5000; env.push('probe', {}, {}, 4100); }],
]) {
    test(`AC10 no breach: ${name} leaves the flag false`, async () => {
        const env = started();
        setup(env);
        env.advance(60000);
        const body = await oneRecord(env);
        assert.equal(body.breach, false);
    });
}

test('AC10 without sendBeacon the client falls back to fetch with keepalive exactly once', async () => {
    const env = started({ sendBeacon: 'absent' });
    env.emit('longtask', [{ duration: 90 }]);
    env.advance(60000);
    const sent = await env.sent();
    assert.equal(sent.length, 1);
    assert.equal(sent[0].via, 'fetch');
    assert.ok(sent[0].url.endsWith(BEACON_URL));
    assert.equal(sent[0].opts.method, 'POST');
    assert.equal(sent[0].opts.keepalive, true);
    assert.equal(sent[0].type, 'application/json');
    assert.equal(sent[0].body.longTasks.count, 1);
});

test('AC10 sendBeacon returning false falls back to fetch once and never retries', async () => {
    const env = started({ sendBeacon: 'false', fetchMode: 'reject' });
    env.emit('longtask', [{ duration: 90 }]);
    env.advance(60000);
    await new Promise((r) => setImmediate(r));
    assert.equal(env.beaconCalls.length, 1);
    assert.equal(env.fetchCalls.length, 1);
    env.advance(30000);
    await new Promise((r) => setImmediate(r));
    assert.equal(env.beaconCalls.length, 1);
    assert.equal(env.fetchCalls.length, 1);
});

test('AC10 a successful sendBeacon does not also call fetch', async () => {
    const env = started();
    env.emit('longtask', [{ duration: 90 }]);
    env.advance(60000);
    assert.equal(env.beaconCalls.length, 1);
    assert.equal(env.fetchCalls.length, 0);
});

test('AC10 the record carries the dimensions: schema version, page path only, mode, speed bucket, session type, browser family', async () => {
    const env = started({ sessionType: 'qualifying' });
    env.connect();
    env.full({ isLive: true, speed: 1 });
    env.push('state:status', { isPlaying: true, speed: 16 });
    env.emit('longtask', [{ duration: 90 }]);
    env.advance(60000);
    const body = await oneRecord(env);
    assert.equal(body.v, 1);
    assert.equal(body.page, '/race');
    assert.equal(body.mode, 'live');
    assert.equal(body.speed, 4);
    assert.equal(body.sessionType, 'qualifying');
    assert.deepEqual(body.ua, { family: 'chrome', major: 130 });
    assert.equal(typeof body.pageId, 'string');
    assert.ok(body.pageId.length >= 8 && body.pageId.length <= 64);
    assert.equal(body.hiddenRatio, 0);
    assert.equal(body.restoringRatio, 0);
    assert.equal(body.breach, false);
});

test('AC10 the record never contains the query string, session id, full user agent or event name', async () => {
    const env = started();
    env.connect();
    env.full();
    env.emit('longtask', [{ duration: 90 }]);
    env.advance(60000);
    const sent = await env.sent();
    const raw = sent[0].raw;
    for (const bad of ['Monza', '2026_2026', 'year=', 'Mozilla', 'AppleWebKit', 'session=']) assert.equal(raw.includes(bad), false, bad);
});

test('AC10 replay mode and the 1 and 2 speed buckets', async () => {
    const env = started();
    env.connect();
    env.full({ isLive: false });
    env.push('state:status', { isPlaying: true, speed: 2 });
    env.emit('longtask', [{ duration: 90 }]);
    env.advance(60000);
    const body = await oneRecord(env);
    assert.equal(body.mode, 'replay');
    assert.equal(body.speed, 2);
});

test('AC10 restoringRatio reflects the share of the window spent restoring', async () => {
    const env = started();
    env.connect();
    env.full();
    env.advance(15000);
    env.push('state:restore', [], { offset_ms: 30000 });
    env.advance(15000);
    env.push('state:restore-done', {});
    env.emit('longtask', [{ duration: 90 }]);
    env.advance(30000);
    const body = await oneRecord(env);
    assert.ok(Math.abs(body.restoringRatio - 0.25) <= 0.05, String(body.restoringRatio));
});

test('AC10 the page id is random per load and differs between two loads', async () => {
    const ids = [];
    for (let i = 0; i < 2; i++) {
        const env = started();
        env.emit('longtask', [{ duration: 90 }]);
        env.advance(60000);
        ids.push((await oneRecord(env)).pageId);
    }
    assert.notEqual(ids[0], ids[1]);
});

test('AC11 an observer callback that throws is swallowed and does not reach bus handlers', () => {
    const env = started();
    env.connect();
    const seen = [];
    env.ns.messageBus.on('probe', (d) => seen.push(d));
    assert.doesNotThrow(() => env.emitBroken('longtask'));
    assert.doesNotThrow(() => env.emitBroken('event'));
    env.push('probe', { n: 1 });
    assert.deepEqual(seen, [{ n: 1 }]);
    assert.deepEqual(env.consoleCalls.error, []);
    assert.deepEqual(env.consoleCalls.warn, []);
});

test('AC11 a PerformanceObserver constructor that throws does not break start or the bus', () => {
    const env = makeEnv();
    env.globals.PerformanceObserver = function () { throw new Error('no observers here'); };
    env.globals.PerformanceObserver.supportedEntryTypes = ['longtask', 'event'];
    env.boot();
    assert.doesNotThrow(() => env.start());
    assert.doesNotThrow(() => busScenario(env));
});

test('AC11 a throwing sendBeacon and a throwing fetch are swallowed and nothing is logged above debug', async () => {
    for (const opts of [{ sendBeacon: 'throw', fetchMode: 'throw' }, { sendBeacon: 'absent', fetchMode: 'throw' }, { sendBeacon: 'false', fetchMode: 'reject' }]) {
        const env = started(opts);
        env.emit('longtask', [{ duration: 90 }]);
        assert.doesNotThrow(() => env.advance(60000));
        assert.doesNotThrow(() => { env.setHidden(true); env.pagehide(); });
        await new Promise((r) => setImmediate(r));
        assert.deepEqual(env.consoleCalls.error, []);
        assert.deepEqual(env.consoleCalls.warn, []);
    }
});

test('AC11 a failing clock inside the collector never reaches the message bus handlers', () => {
    const env = started();
    env.connect();
    env.full();
    const seen = [];
    env.ns.messageBus.on('probe', (d) => seen.push(d));
    const good = env.performance.now;
    env.performance.now = () => { throw new Error('clock gone'); };
    assert.doesNotThrow(() => {
        env.push('probe', { n: 1 });
        env.ns.messageBus.scheduleRender('a', () => seen.push('render'));
        env.frame(16);
    });
    env.performance.now = good;
    assert.deepEqual(seen, [{ n: 1 }, 'render']);
});

test('AC11 a throwing performance.memory getter is swallowed and the field is absent', async () => {
    const env = makeEnv({ memory: null }).boot();
    Object.defineProperty(env.performance, 'memory', { get() { throw new Error('denied'); } });
    env.start();
    env.emit('longtask', [{ duration: 90 }]);
    assert.doesNotThrow(() => env.advance(60000));
    const body = await oneRecord(env);
    assert.equal('heapBytes' in body, false);
});

test('B-8 the collector writes nothing to the console during normal operation', async () => {
    const env = started();
    env.connect();
    env.full();
    env.emit('longtask', [{ duration: 300 }]);
    env.frame(16);
    env.frame(16);
    env.advance(60000);
    env.setHidden(true);
    env.pagehide();
    assert.deepEqual(env.consoleCalls.warn, []);
    assert.deepEqual(env.consoleCalls.error, []);
});
