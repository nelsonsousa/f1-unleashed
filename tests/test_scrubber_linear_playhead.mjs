

import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { loadComponent } from './helpers/f1_globals.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const fullSrc = readFileSync(join(here, '..', 'static', 'js', 'components', 'header.js'), 'utf8');
const templateSrc = readFileSync(join(here, '..', 'templates', 'components', 'header.html'), 'utf8');
const cssSrc = readFileSync(join(here, '..', 'static', 'css', 'components', 'header.css'), 'utf8');

function makeHarness({ duration = 0, offset = 0, events = [] } = {}) {
    const handlers = {};
    const messageBus = {
        on: (t, fn) => { (handlers[t] ||= []).push(fn); },
        scheduleRender: (_k, fn) => fn(), send() {}, getCurrentOffset: () => 0,
    };
    const stubEl = () => ({ classList: { add() {}, remove() {}, toggle() {} }, addEventListener() {}, style: {} });
    const dot = stubEl();
    const eventsEl = { innerHTML: '' };
    const elementsById = { scrubberDot: dot, scrubberEvents: eventsEl };
    loadComponent('static/js/components/header.js', {
        messageBus, localStorage: { getItem: () => null }, window: { addEventListener() {} },
        document: { getElementById: (id) => elementsById[id] || stubEl(), addEventListener() {} },
    }, { expose: false });
    const emit = (topic, ...args) => (handlers[topic] || []).forEach((fn) => fn(...args));
    const state = { duration, offset, events, maxReceivedOffset: 0 };
    emit('clock:update', { offset, duration });
    const updateScrubberPosition = () => emit('clock:update', { offset: state.offset, duration: state.duration });
    const renderEventMarkers = (evs) => emit('session:events', evs);
    const offsetToPct = (offset_ms) => {
        renderEventMarkers([{ offset_ms, data: 'GREEN' }]);
        const m = /left:([\d.]+)%/.exec(eventsEl.innerHTML);
        return m ? Number(m[1]) : 0;
    };
    return { offsetToPct, updateScrubberPosition, renderEventMarkers, state, dot, eventsEl };
}

const flag = (offset_ms, data) => ({ offset_ms, data });

test('offsetToPct maps [0, duration] linearly, whatever events exist', () => {
    for (const events of [[], [flag(600_000, 'GREEN')], [flag(600_000, 'GREEN'), flag(3_000_000, 'CHEQUERED')]]) {
        const { offsetToPct } = makeHarness({ duration: 3600, events });
        assert.equal(offsetToPct(0), 0);
        assert.equal(offsetToPct(1_800_000), 50);
        assert.equal(offsetToPct(3_600_000), 100);
    }
});

test('offsetToPct for a given offset does not change when a flag event arrives', () => {
    const before = makeHarness({ duration: 3600, events: [] }).offsetToPct(900_000);
    const after = makeHarness({ duration: 3600, events: [flag(100_000, 'GREEN')] }).offsetToPct(900_000);
    assert.equal(before, 25);
    assert.equal(after, 25);
});

test('offsetToPct is 0 while there is no data yet (duration 0)', () => {
    assert.equal(makeHarness({ duration: 0 }).offsetToPct(500), 0);
});

test('dot sits at state.offset / state.duration', () => {
    const h = makeHarness({ duration: 1000, offset: 250, events: [flag(100_000, 'GREEN')] });
    h.updateScrubberPosition();
    assert.equal(h.dot.style.left, '25%');
    h.state.offset = 1000;
    h.updateScrubberPosition();
    assert.equal(h.dot.style.left, '100%');
});

test('dot follows the playhead as duration grows', () => {
    const h = makeHarness({ duration: 1000, offset: 500 });
    h.updateScrubberPosition();
    assert.equal(h.dot.style.left, '50%');
    h.state.duration = 2000;
    h.updateScrubberPosition();
    assert.equal(h.dot.style.left, '25%');
});

test('event marker is placed at its linear position', () => {
    const h = makeHarness({ duration: 3600, events: [flag(900_000, 'GREEN')] });
    h.renderEventMarkers(h.state.events);
    assert.match(h.eventsEl.innerHTML, /left:25%/);
});

test('markup and stylesheet have no pre/post regions', () => {
    assert.ok(!/scrub-pre|scrubPre|scrub-post|scrubPost/.test(templateSrc));
    assert.ok(!/scrub-pre|scrub-post/.test(cssSrc));
    assert.ok(!/activeBoundaries|regionSidePct|REGION_SIDE_PCT/.test(fullSrc));
});
