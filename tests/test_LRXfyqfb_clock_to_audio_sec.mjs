import { test } from 'node:test';
import assert from 'node:assert/strict';
import { loadComponent, buildNamespace } from './helpers/f1_globals.mjs';

const el = () => ({ classList: { add() {}, remove() {}, toggle() {} }, addEventListener() {}, style: {}, set value(v) {}, get value() { return ''; } });

function make(info) {
    const handlers = {};
    const messageBus = {
        on: (t, fn) => { (handlers[t] ||= []).push(fn); },
        clockTime: null, isPlaying: false, isLive: false,
        send() {}, scheduleRender() {}, getCurrentOffset: () => 0,
    };
    class Audio { constructor() { this.currentTime = 0; this.paused = true; this.buffered = { length: 0 }; }
        addEventListener() {} pause() {} play() { return Promise.resolve(); } }
    const win = { addEventListener() {}, SESSION_CONFIG: { sessionId: 'S1' } };
    const F1Unleashed = buildNamespace({ messageBus, window: win });
    loadComponent('static/js/components/header.js', {
        messageBus, window: win,
        document: { getElementById: () => el(), addEventListener() {}, createElement: () => el() },
        localStorage: { getItem: () => null, setItem() {} },
        Audio, performance: { now: () => 0 },
        MediaSource: undefined, AacFmp4: undefined, URL,
        fetch: async () => { throw new Error('no fetch'); },
    }, { expose: false, namespace: F1Unleashed });
    handlers['session:audio'][0]({ file: 'a.aac', ...info });
    return (clockMs) => {
        messageBus.clockTime = new Date(clockMs);
        const drift = F1Unleashed.dev.syncDrift();
        return drift === null ? null : 0 - drift;
    };
}

const T = Date.parse('2026-10-04T13:00:00Z');
const iso = (offsetS) => new Date(T + offsetS * 1000).toISOString();
const S = (offsetS, duration) => ({ start_utc: iso(offsetS), duration });
const at = (s) => T + s * 1000;

test('three segments with two rotation gaps: each segment placed from its own anchor, gaps skipped', () => {
    const f = make({ start_utc: iso(0), offset_seconds: 0, segments: [S(0, 100), S(130, 50), S(250, 40)] });
    assert.equal(f(at(10)), 10);
    assert.equal(f(at(135)), 105);
    assert.equal(f(at(255)), 155);
});

test('gap is a skip: the last audio second before a gap and the first after are contiguous', () => {
    const f = make({ start_utc: iso(0), offset_seconds: 0, segments: [S(0, 100), S(130, 50)] });
    assert.equal(f(at(99.5)), 99.5);
    assert.equal(f(at(130)), 100);
});

test('gap interior returns null, both gap edges behave as half-open interval', () => {
    const f = make({ start_utc: iso(0), offset_seconds: 0, segments: [S(0, 100), S(130, 50)] });
    assert.equal(f(at(100)), null);
    assert.equal(f(at(129.999)), null);
    assert.equal(f(at(130)), 100);
});

test('segment start boundary is inclusive and segment end boundary is exclusive', () => {
    const f = make({ start_utc: iso(0), offset_seconds: 0, segments: [S(0, 100)] });
    assert.equal(f(at(0)), 0);
    assert.equal(f(at(100)), null);
    assert.equal(f(at(99.999)), 99.999);
});

test('second gap after third segment start is not confused with the first gap', () => {
    const f = make({ start_utc: iso(0), offset_seconds: 0, segments: [S(0, 100), S(130, 50), S(250, 40)] });
    assert.equal(f(at(200)), null);
    assert.equal(f(at(290)), null);
    assert.equal(f(at(249)), null);
});

test('adjacent segments with no gap place continuously', () => {
    const f = make({ start_utc: iso(0), offset_seconds: 0, segments: [S(0, 100), S(100, 50)] });
    assert.equal(f(at(100)), 100);
    assert.equal(f(at(149)), 149);
});

test('offset_seconds shifts placement in every segment and in a gap-adjacent position', () => {
    const f = make({ start_utc: iso(0), offset_seconds: 3, segments: [S(0, 100), S(130, 50)] });
    assert.equal(f(at(10)), 7);
    assert.equal(f(at(140)), 107);
    assert.equal(f(at(115)), null);
});

test('overlap: clock inside overlap is placed on the earlier segment', () => {
    const f = make({ start_utc: iso(0), offset_seconds: 0, segments: [S(0, 100), S(90, 50)] });
    assert.equal(f(at(90)), 90);
    assert.equal(f(at(99.9)), 99.9);
});

test('overlap: audio position jumps forward at the end of the earlier segment', () => {
    const f = make({ start_utc: iso(0), offset_seconds: 0, segments: [S(0, 100), S(90, 50)] });
    assert.equal(f(at(100)), 110);
    assert.equal(f(at(139)), 149);
});

test('overlap: clock past the later segment end is null', () => {
    const f = make({ start_utc: iso(0), offset_seconds: 0, segments: [S(0, 100), S(90, 50)] });
    assert.equal(f(at(140)), null);
});

test('overlap that fully contains the next segment: contained segment is never selected and positions stay on the first', () => {
    const f = make({ start_utc: iso(0), offset_seconds: 0, segments: [S(0, 100), S(20, 30)] });
    assert.equal(f(at(30)), 30);
    assert.equal(f(at(99)), 99);
    assert.equal(f(at(100)), null);
});

test('single anchor fallback: empty segments list places from start_utc', () => {
    const f = make({ start_utc: iso(0), offset_seconds: 0, segments: [] });
    assert.equal(f(at(42)), 42);
});

test('single anchor fallback: missing segments property places from start_utc', () => {
    const f = make({ start_utc: iso(0), offset_seconds: 0 });
    assert.equal(f(at(42)), 42);
});

test('single anchor fallback: applies offset_seconds', () => {
    const f = make({ start_utc: iso(0), offset_seconds: 2, segments: [] });
    assert.equal(f(at(42)), 40);
});

test('single anchor fallback: has no upper bound and may be negative before start', () => {
    const f = make({ start_utc: iso(0), offset_seconds: 0, segments: [] });
    assert.equal(f(at(100000)), 100000);
    assert.equal(f(at(-5)), -5);
});

test('1 segment with null start_utc falls back to the single anchor', () => {
    const f = make({ start_utc: iso(0), offset_seconds: 0, segments: [{ start_utc: null, duration: 100 }] });
    assert.equal(f(at(150)), 150);
});

test('1 segment with missing start_utc falls back to the single anchor', () => {
    const f = make({ start_utc: iso(0), offset_seconds: 0, segments: [{ duration: 100 }] });
    assert.equal(f(at(150)), 150);
});

test('1 segment with zero duration falls back to the single anchor', () => {
    const f = make({ start_utc: iso(0), offset_seconds: 0, segments: [{ start_utc: iso(0), duration: 0 }] });
    assert.equal(f(at(150)), 150);
});

test('2 segments both without usable start_utc fall back to the single anchor and ignore the gap', () => {
    const f = make({ start_utc: iso(0), offset_seconds: 0,
        segments: [{ start_utc: null, duration: 100 }, { start_utc: null, duration: 50 }] });
    assert.equal(f(at(115)), 115);
    assert.equal(f(at(140)), 140);
});

test('2+ segments where only one is usable: unusable one is filtered and the survivor is placed from cumulative zero', () => {
    const f = make({ start_utc: iso(0), offset_seconds: 0,
        segments: [{ start_utc: null, duration: 100 }, S(130, 50)] });
    assert.equal(f(at(140)), 10);
    assert.equal(f(at(50)), null);
    assert.equal(f(at(180)), null);
});

test('2+ segments where a middle one is unusable: remaining two are chained by cumulative duration', () => {
    const f = make({ start_utc: iso(0), offset_seconds: 0,
        segments: [S(0, 100), { start_utc: null, duration: 60 }, S(300, 40)] });
    assert.equal(f(at(310)), 110);
});

test('2+ usable segments never use the single anchor even when it disagrees', () => {
    const f = make({ start_utc: iso(-1000), offset_seconds: 0, segments: [S(0, 100), S(130, 50)] });
    assert.equal(f(at(140)), 110);
});

test('no segments and no start_utc: null', () => {
    const f = make({ offset_seconds: 0, segments: [] });
    assert.equal(f(at(5)), null);
});

test('unusable segments and no start_utc: null', () => {
    const f = make({ offset_seconds: 0, segments: [{ start_utc: null, duration: 10 }] });
    assert.equal(f(at(5)), null);
});

test('start_utc with Z suffix and with explicit +00:00 resolve to the same placement', () => {
    const a = make({ start_utc: iso(0), offset_seconds: 0, segments: [{ start_utc: '2026-10-04T13:00:00Z', duration: 100 }] });
    const b = make({ start_utc: iso(0), offset_seconds: 0, segments: [{ start_utc: '2026-10-04T13:00:00+00:00', duration: 100 }] });
    assert.equal(a(at(30)), 30);
    assert.equal(b(at(30)), 30);
});

test('segment list is scanned in order: a clock before an earlier-listed segment start is null even if a later-listed one covers it', () => {
    const f = make({ start_utc: iso(0), offset_seconds: 0, segments: [S(130, 50), S(0, 100)] });
    assert.equal(f(at(10)), null);
    assert.equal(f(at(140)), 10);
});
