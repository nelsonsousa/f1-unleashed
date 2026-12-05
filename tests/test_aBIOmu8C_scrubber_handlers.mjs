import { test } from 'node:test';
import assert from 'node:assert/strict';
import { loadComponent } from './helpers/f1_globals.mjs';

const RECT = { left: 1270.515625, width: 120 };

function makeHarness({ duration = 0, offset = 0, rect = RECT, sessionConfig, noScrubber = false } = {}) {
    const busHandlers = {};
    const docHandlers = {};
    const winHandlers = {};
    const seeks = [];
    const audios = [];
    const intervals = [];
    const messageBus = {
        on: (t, fn) => { (busHandlers[t] ||= []).push(fn); },
        scheduleRender: (_k, fn) => fn(), send() {}, getCurrentOffset: () => 0,
    };
    const stubEl = () => ({ classList: { add() {}, remove() {}, toggle() {} }, addEventListener() {}, style: {} });
    const scrubberHandlers = {};
    const scrubber = {
        addEventListener: (t, fn) => { scrubberHandlers[t] = fn; },
        getBoundingClientRect: () => ({ ...rect }),
    };
    const tooltip = { textContent: '', style: { display: 'none', left: '' } };
    const dot = stubEl();
    const eventsEl = { innerHTML: '' };
    const controls = { classList: { added: [], add(c) { this.added.push(c); }, remove() {}, toggle() {} } };
    const elementsById = { scrubber, scrubberTooltip: tooltip, scrubberDot: dot, scrubberEvents: eventsEl, audioControls: controls };
    class FakeAudio {
        constructor() { this.played = 0; audios.push(this); }
        play() { this.played += 1; return Promise.resolve(); }
        pause() {}
        addEventListener() {}
    }
    const win = {
        addEventListener: (t, fn) => { (winHandlers[t] ||= []).push(fn); },
    };
    if (sessionConfig !== undefined) win.SESSION_CONFIG = sessionConfig;
    loadComponent('static/js/components/header.js', {
        messageBus,
        localStorage: { getItem: () => null },
        window: win,
        document: {
            getElementById: (id) => (noScrubber && id === 'scrubber' ? null : (elementsById[id] || stubEl())),
            addEventListener: (t, fn) => { (docHandlers[t] ||= []).push(fn); },
        },
        seekToOffset: (o) => { seeks.push(o); },
        Audio: FakeAudio,
        setInterval: (fn, ms) => { intervals.push({ fn, ms }); return intervals.length; },
    }, { expose: false });
    const emit = (topic, ...args) => (busHandlers[topic] || []).forEach((fn) => fn(...args));
    emit('clock:update', { offset, duration });
    (docHandlers.DOMContentLoaded || []).forEach((fn) => fn());
    const flagFrom = (html, index = 0) => {
        const attrs = [...html.matchAll(/data-seek-offset="([^"]*)"/g)].map((m) => m[1]);
        return { dataset: { seekOffset: attrs[index] } };
    };
    const click = (clientX, target = { closest: () => null }) => {
        const ev = { clientX, target, propagationStopped: 0, stopPropagation() { this.propagationStopped += 1; } };
        scrubberHandlers.click(ev);
        return ev;
    };
    const flagClick = (flag) => click(0, { closest: (sel) => (sel === '[data-seek-offset]' ? flag : null) });
    const move = (clientX) => scrubberHandlers.mousemove({ clientX });
    const leave = () => scrubberHandlers.mouseleave();
    const resize = () => (winHandlers.resize || []).forEach((fn) => fn());
    return { emit, intervals, seeks, audios, tooltip, dot, eventsEl, controls, click, flagClick, flagFrom, move, leave, resize, win, scrubberHandlers };
}

const xAt = (f, rect = RECT) => rect.left + f * rect.width;
const near = (actual, expected) => assert.ok(Math.abs(actual - expected) < 1e-9, `expected ${expected}, got ${actual}`);

test('click, mousemove and mouseleave handlers are registered on the scrubber', () => {
    const h = makeHarness({ duration: 1000 });
    assert.equal(typeof h.scrubberHandlers.click, 'function');
    assert.equal(typeof h.scrubberHandlers.mousemove, 'function');
    assert.equal(typeof h.scrubberHandlers.mouseleave, 'function');
});

test('click at fraction f of the bar seeks to f times the playhead duration', () => {
    const duration = 1406.2;
    for (const f of [0.02, 0.1, 0.25, 0.5, 0.75, 0.98]) {
        const h = makeHarness({ duration });
        h.click(xAt(f));
        assert.equal(h.seeks.length, 1);
        near(h.seeks[0], f * duration);
    }
});

test('click uses the live duration: the same pixel seeks further as the playhead grows', () => {
    const h = makeHarness({ duration: 1000 });
    h.click(xAt(0.5));
    h.emit('clock:update', { offset: 0, duration: 2000 });
    h.click(xAt(0.5));
    near(h.seeks[0], 500);
    near(h.seeks[1], 1000);
});

test('click left of the bar seeks to 0 and right of the bar seeks to the playhead', () => {
    const h = makeHarness({ duration: 800 });
    h.click(RECT.left - 50);
    h.click(RECT.left + RECT.width + 50);
    assert.deepEqual(h.seeks, [0, 800]);
});

test('click exactly on the left and right edges seeks to 0 and to the playhead', () => {
    const h = makeHarness({ duration: 800 });
    h.click(RECT.left);
    h.click(RECT.left + RECT.width);
    assert.deepEqual(h.seeks, [0, 800]);
});

test('click on a zero-width bar seeks to 0 and never to NaN or Infinity', () => {
    const h = makeHarness({ duration: 800, rect: { left: 10, width: 0 } });
    h.click(500);
    assert.deepEqual(h.seeks, [0]);
});

test('click on a flag seeks 60 s before the flag, in seconds', () => {
    const h = makeHarness({ duration: 4285.5 });
    h.emit('session:events', [{ offset_ms: 750072, data: 'GREEN' }, { offset_ms: 1925966, data: 'RED' }]);
    h.flagClick(h.flagFrom(h.eventsEl.innerHTML, 0));
    h.flagClick(h.flagFrom(h.eventsEl.innerHTML, 1));
    near(h.seeks[0], 690.072);
    near(h.seeks[1], 1865.966);
});

test('click on a flag within the first 60 s seeks to 0, never negative', () => {
    const h = makeHarness({ duration: 600 });
    h.emit('session:events', [{ offset_ms: 30000, data: 'GREEN' }, { offset_ms: 60000, data: 'RED' }]);
    h.flagClick(h.flagFrom(h.eventsEl.innerHTML, 0));
    h.flagClick(h.flagFrom(h.eventsEl.innerHTML, 1));
    assert.deepEqual(h.seeks, [0, 0]);
});

test('flag click stops propagation and does not also seek by pixel position', () => {
    const h = makeHarness({ duration: 1000 });
    h.emit('session:events', [{ offset_ms: 500000, data: 'GREEN' }]);
    const ev = h.flagClick(h.flagFrom(h.eventsEl.innerHTML));
    assert.equal(ev.propagationStopped, 1);
    assert.deepEqual(h.seeks, [440]);
});

test('flag with a non-numeric seek offset stops propagation and seeks nowhere', () => {
    const h = makeHarness({ duration: 1000 });
    const ev = h.flagClick({ dataset: { seekOffset: 'abc' } });
    assert.equal(ev.propagationStopped, 1);
    assert.deepEqual(h.seeks, []);
});

test('hover shows the time under the cursor as h:mm:ss and positions the tooltip at the cursor', () => {
    const cases = [
        { duration: 3600, f: 0.25, text: '0:15:00' },
        { duration: 7200, f: 0.5, text: '1:00:00' },
        { duration: 100, f: 0.05, text: '0:00:05' },
        { duration: 3661.9, f: 1, text: '1:01:01' },
        { duration: 700.527, f: 0, text: '0:00:00' },
        { duration: 36000, f: 1, text: '10:00:00' },
    ];
    for (const c of cases) {
        const h = makeHarness({ duration: c.duration });
        const x = xAt(c.f);
        h.move(x);
        assert.equal(h.tooltip.textContent, c.text);
        assert.equal(h.tooltip.style.display, 'block');
        near(parseFloat(h.tooltip.style.left), x - RECT.left);
        assert.ok(h.tooltip.style.left.endsWith('px'));
    }
});

test('hover seconds are zero padded and a fraction of a second is dropped', () => {
    const h = makeHarness({ duration: 3600 });
    h.move(xAt(65.9 / 3600));
    assert.equal(h.tooltip.textContent, '0:01:05');
});

test('hover tooltip text clamps to the bar ends when the cursor is outside', () => {
    const h = makeHarness({ duration: 125 });
    h.move(RECT.left - 40);
    assert.equal(h.tooltip.textContent, '0:00:00');
    h.move(RECT.left + RECT.width + 40);
    assert.equal(h.tooltip.textContent, '0:02:05');
});

test('hover shows nothing while there is no playhead duration yet', () => {
    const h = makeHarness({ duration: 0 });
    h.move(xAt(0.5));
    assert.equal(h.tooltip.textContent, '');
    assert.equal(h.tooltip.style.display, 'none');
});

test('mouseleave hides the tooltip', () => {
    const h = makeHarness({ duration: 1000 });
    h.move(xAt(0.5));
    assert.equal(h.tooltip.style.display, 'block');
    h.leave();
    assert.equal(h.tooltip.style.display, 'none');
});

test('resize re-renders the dot at state.offset / state.duration', () => {
    const h = makeHarness({ duration: 1000, offset: 250 });
    h.dot.style.left = '';
    h.resize();
    assert.equal(h.dot.style.left, '25%');
});

test('dot never leaves the bar: an offset past the playhead pins to 100% and a negative one to 0%', () => {
    const h = makeHarness({ duration: 1000, offset: 1200 });
    assert.equal(h.dot.style.left, '100%');
    h.emit('clock:update', { offset: -5, duration: 1000 });
    assert.equal(h.dot.style.left, '0%');
});

test('a flag beyond the playhead is pinned to the right edge of the bar', () => {
    const h = makeHarness({ duration: 1000 });
    h.emit('session:events', [{ offset_ms: 2000000, data: 'GREEN' }]);
    assert.match(h.eventsEl.innerHTML, /left:100%/);
});

test('resize re-renders the event markers at their linear positions', () => {
    const h = makeHarness({ duration: 1000, offset: 0 });
    h.emit('session:events', [{ offset_ms: 500000, data: 'GREEN' }]);
    assert.match(h.eventsEl.innerHTML, /left:50%/);
    h.eventsEl.innerHTML = '';
    h.resize();
    assert.match(h.eventsEl.innerHTML, /left:50%/);
    assert.match(h.eventsEl.innerHTML, /data-seek-offset="440000"/);
});

test('resize with no events leaves the marker strip empty', () => {
    const h = makeHarness({ duration: 1000, offset: 100 });
    h.eventsEl.innerHTML = 'stale';
    h.resize();
    assert.equal(h.eventsEl.innerHTML, '');
});

test('resize before any playhead data leaves the dot untouched', () => {
    const h = makeHarness({ duration: 0, offset: 0 });
    h.resize();
    assert.equal(h.dot.style.left, undefined);
});

test('team radio does nothing and does not throw when no session is configured', () => {
    const h = makeHarness({ duration: 10 });
    h.win.F1Unleashed.audio.playTeamRadio('clip.mp3');
    assert.equal(h.audios.length, 0);
});

test('team radio does nothing when the session id is empty', () => {
    const h = makeHarness({ duration: 10, sessionConfig: { sessionId: '' } });
    h.win.F1Unleashed.audio.playTeamRadio('clip.mp3');
    assert.equal(h.audios.length, 0);
});

test('team radio with no file plays nothing even with a session', () => {
    const h = makeHarness({ duration: 10, sessionConfig: { sessionId: 'abc' } });
    h.win.F1Unleashed.audio.playTeamRadio('');
    assert.equal(h.audios.length, 0);
});

test('team radio plays the clip from the session teamradio endpoint, url encoded', () => {
    const h = makeHarness({ duration: 10, sessionConfig: { sessionId: '2026_x y' } });
    h.win.F1Unleashed.audio.playTeamRadio('a/b.mp3');
    assert.equal(h.audios.length, 1);
    assert.equal(h.audios[0].src, '/api/v1/livetiming/teamradio/2026_x%20y/a%2Fb.mp3');
    assert.equal(h.audios[0].played, 1);
});

test('audio init with no configured session disables the audio controls', () => {
    const h = makeHarness({ duration: 10 });
    h.emit('session:audio', { file: 'commentary.mp3' });
    assert.deepEqual(h.controls.classList.added, ['disabled']);
    assert.equal(h.audios.length, 0);
});

test('audio init with an empty session id disables the audio controls', () => {
    const h = makeHarness({ duration: 10, sessionConfig: { sessionId: '' } });
    h.emit('session:audio', { file: 'commentary.mp3' });
    assert.deepEqual(h.controls.classList.added, ['disabled']);
});

test('hover shows whole elapsed hours, minutes and seconds, never rounded up', () => {
    const cases = [
        { duration: 4000, at: 2400, text: '0:40:00' },
        { duration: 4000, at: 105, text: '0:01:45' },
        { duration: 4000, at: 3599.6, text: '0:59:59' },
        { duration: 4000, at: 3600, text: '1:00:00' },
        { duration: 8000, at: 3600.4, text: '1:00:00' },
        { duration: 8000, at: 5399.9, text: '1:29:59' },
        { duration: 8000, at: 6300, text: '1:45:00' },
        { duration: 8000, at: 7199.5, text: '1:59:59' },
        { duration: 4000, at: 29.5, text: '0:00:29' },
        { duration: 4000, at: 89.5, text: '0:01:29' },
        { duration: 4000, at: 1799.9, text: '0:29:59' },
    ];
    for (const c of cases) {
        const h = makeHarness({ duration: c.duration });
        h.move(xAt(c.at / c.duration));
        assert.equal(h.tooltip.textContent, c.text, `at ${c.at} s`);
    }
});

test('hover minutes and seconds are both zero padded to two digits', () => {
    const h = makeHarness({ duration: 4000 });
    h.move(xAt(3725.5 / 4000));
    assert.equal(h.tooltip.textContent, '1:02:05');
    h.move(xAt(61.5 / 4000));
    assert.equal(h.tooltip.textContent, '0:01:01');
});

test('stream:progress growing the duration moves the dot to offset over the new duration', () => {
    const h = makeHarness({ duration: 1000, offset: 250 });
    assert.equal(h.dot.style.left, '25%');
    h.emit('stream:progress', { duration: 2000 });
    assert.equal(h.dot.style.left, '12.5%');
});

test('stream:progress growing the duration moves every flag along the linear bar', () => {
    const h = makeHarness({ duration: 1000 });
    h.emit('session:events', [{ offset_ms: 500000, data: 'GREEN' }, { offset_ms: 800000, data: 'RED' }]);
    assert.match(h.eventsEl.innerHTML, /green" style="left:50%"/);
    assert.match(h.eventsEl.innerHTML, /red" style="left:80%"/);
    h.emit('stream:progress', { duration: 2000 });
    assert.match(h.eventsEl.innerHTML, /green" style="left:25%"/);
    assert.match(h.eventsEl.innerHTML, /red" style="left:40%"/);
    assert.doesNotMatch(h.eventsEl.innerHTML, /left:50%|left:80%/);
});

test('stream:progress sets the duration used by later clicks and tooltips', () => {
    const h = makeHarness({ duration: 1000 });
    h.emit('stream:progress', { duration: 4000 });
    h.click(xAt(0.5));
    near(h.seeks[0], 2000);
    h.move(xAt(0.5));
    assert.equal(h.tooltip.textContent, '0:33:20');
});

test('stream:progress without a duration changes nothing', () => {
    const h = makeHarness({ duration: 1000, offset: 250 });
    h.emit('session:events', [{ offset_ms: 500000, data: 'GREEN' }]);
    h.dot.style.left = 'sentinel';
    h.eventsEl.innerHTML = 'sentinel';
    h.emit('stream:progress', {});
    h.emit('stream:progress', { duration: 0 });
    assert.equal(h.dot.style.left, 'sentinel');
    assert.equal(h.eventsEl.innerHTML, 'sentinel');
    h.click(xAt(0.5));
    near(h.seeks[0], 500);
});

test('clock:update with a grown duration re-renders the markers at the new linear positions', () => {
    const h = makeHarness({ duration: 1000 });
    h.emit('session:events', [{ offset_ms: 500000, data: 'GREEN' }]);
    assert.match(h.eventsEl.innerHTML, /left:50%/);
    h.emit('clock:update', { offset: 100, duration: 2000 });
    assert.match(h.eventsEl.innerHTML, /left:25%/);
    assert.equal(h.dot.style.left, '5%');
});

test('clock:update with an unchanged duration leaves the markers alone', () => {
    const h = makeHarness({ duration: 1000 });
    h.emit('session:events', [{ offset_ms: 500000, data: 'GREEN' }]);
    h.eventsEl.innerHTML = 'sentinel';
    h.emit('clock:update', { offset: 300, duration: 1000 });
    assert.equal(h.eventsEl.innerHTML, 'sentinel');
    assert.equal(h.dot.style.left, '30%');
});

test('clock:update without a duration keeps the previous one and does not re-render markers', () => {
    const h = makeHarness({ duration: 1000 });
    h.emit('session:events', [{ offset_ms: 500000, data: 'GREEN' }]);
    h.eventsEl.innerHTML = 'sentinel';
    h.emit('clock:update', { offset: 400 });
    assert.equal(h.eventsEl.innerHTML, 'sentinel');
    assert.equal(h.dot.style.left, '40%');
});

test('session:loaded starts one 1 s scrubber heartbeat, however often it is emitted', () => {
    const h = makeHarness({ duration: 1000 });
    assert.equal(h.intervals.filter((i) => i.ms === 1000).length, 0);
    h.emit('session:loaded', { duration: 1000, events: [] });
    h.emit('session:loaded', { duration: 1000, events: [] });
    assert.equal(h.intervals.filter((i) => i.ms === 1000).length, 1);
});

test('each heartbeat tick re-renders the markers and the dot against the current duration', () => {
    const h = makeHarness({ duration: 1000, offset: 250 });
    h.emit('session:events', [{ offset_ms: 500000, data: 'GREEN' }]);
    h.emit('session:loaded', { duration: 1000 });
    const beat = h.intervals.find((i) => i.ms === 1000);
    h.eventsEl.innerHTML = 'sentinel';
    h.dot.style.left = 'sentinel';
    beat.fn();
    assert.match(h.eventsEl.innerHTML, /green" style="left:50%"/);
    assert.equal(h.dot.style.left, '25%');
    h.emit('stream:progress', { duration: 2000 });
    h.eventsEl.innerHTML = 'sentinel';
    h.dot.style.left = 'sentinel';
    beat.fn();
    assert.match(h.eventsEl.innerHTML, /green" style="left:25%"/);
    assert.equal(h.dot.style.left, '12.5%');
});

test('session:loaded duration and events feed the scrubber', () => {
    const h = makeHarness({ duration: 0, offset: 300 });
    h.emit('session:loaded', { duration: 1200, events: [{ offset_ms: 600000, data: 'GREEN' }] });
    h.click(xAt(0.5));
    near(h.seeks[0], 600);
    h.intervals.find((i) => i.ms === 1000).fn();
    assert.match(h.eventsEl.innerHTML, /left:50%/);
    assert.equal(h.dot.style.left, '25%');
});

test('every flag kind is placed at its linear position on the bar', () => {
    const h = makeHarness({ duration: 1000 });
    h.emit('session:events', [
        { offset_ms: 100000, data: 'RED' },
        { offset_ms: 200000, data: 'RED FLAG' },
        { offset_ms: 300000, data: 'VSC' },
        { offset_ms: 400000, data: 'CHEQUERED' },
        { offset_ms: 500000, data: 'GREEN' },
        { offset_ms: 600000, data: 'OTHER' },
    ]);
    const html = h.eventsEl.innerHTML;
    assert.match(html, /scrubber-flag red" style="left:10%"/);
    assert.match(html, /scrubber-flag red" style="left:20%"/);
    assert.match(html, /scrubber-flag yellow" style="left:30%"/);
    assert.match(html, /scrubber-flag chequered" style="left:40%"/);
    assert.match(html, /scrubber-flag green" style="left:50%"/);
    assert.match(html, /scrubber-event" style="left:60%;background:#888"/);
});

test('no markers are drawn while the duration is 0 and the dot stays untouched', () => {
    const h = makeHarness({ duration: 0 });
    h.emit('session:events', [{ offset_ms: 500000, data: 'GREEN' }]);
    assert.equal(h.eventsEl.innerHTML, '');
    h.emit('clock:update', { offset: 5, duration: 0 });
    assert.equal(h.dot.style.left, undefined);
});

test('a non-array events payload does not throw and keeps the markers already shown', () => {
    const h = makeHarness({ duration: 1000 });
    h.emit('session:events', [{ offset_ms: 500000, data: 'GREEN' }]);
    for (const bad of [null, undefined, {}, 'GREEN', 42]) {
        assert.doesNotThrow(() => h.emit('session:events', bad));
    }
    h.eventsEl.innerHTML = '';
    h.resize();
    assert.match(h.eventsEl.innerHTML, /green" style="left:50%"/);
});

test('a missing scrubber element does not throw and registers nothing', () => {
    let h;
    assert.doesNotThrow(() => { h = makeHarness({ duration: 1000, noScrubber: true }); });
    assert.deepEqual(Object.keys(h.scrubberHandlers), []);
});
