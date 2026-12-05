import { test } from 'node:test';
import assert from 'node:assert/strict';
import { loadComponent } from './helpers/f1_globals.mjs';

function makeFakeContainer() {
    return {
        classList: { add() {}, remove() {}, contains() { return false; } },
        _stTooltipBound: false,
        addEventListener() {},
        innerHTML: '',
    };
}

function makeFakeDocument(container) {
    return {
        getElementById: (id) => (id === 'driverList' ? container : null),
        createElement: () => ({ style: {}, className: '', appendChild() {} }),
        body: { appendChild() {} },
        elementFromPoint: () => null,
    };
}

function makeFakeMessageBus() {
    const listeners = {};
    const prefixListeners = [];
    return {
        restoring: false,
        on(topic, cb) {
            if (topic.endsWith(':')) { prefixListeners.push({ prefix: topic, cb }); return; }
            (listeners[topic] || (listeners[topic] = [])).push(cb);
        },
        emit(topic, data, offset_ms) {
            if (listeners[topic]) listeners[topic].forEach((cb) => cb(data, offset_ms));
            for (const p of prefixListeners) {
                if (topic.startsWith(p.prefix)) p.cb(topic, data, offset_ms);
            }
        },
        scheduleRender(id, fn) { fn(); },
        getCurrentOffset() { return 0; },
    };
}

function makeHarness(sessionType) {
    const container = makeFakeContainer();
    const fakeWindow = { SESSION_CONFIG: { sessionType }, innerWidth: 1000, innerHeight: 1000 };
    const fakeDocument = makeFakeDocument(container);
    const messageBus = makeFakeMessageBus();
    const TEAM_COLORS = {};
    const DEFAULT_CAR_COLOR = '#888888';
    loadComponent('static/js/components/tiles/standings.js', {
        window: fakeWindow, document: fakeDocument, messageBus, TEAM_COLORS, DEFAULT_CAR_COLOR, SESSION_CONFIG: fakeWindow.SESSION_CONFIG,
    }, { expose: false });
    return { messageBus, container };
}

function gapText(html) {
    const m = html.match(/<span class="gap[^"]*">([^<]*)<\/span>/);
    return m ? m[1] : null;
}

function lastLapText(html) {
    const m = html.match(/<span class="lap-time lap-last[^"]*">([^<]*)<\/span>/);
    return m ? m[1] : null;
}

function driveRestore(messageBus, { segment, eliminated = [] }) {
    messageBus.restoring = true;
    messageBus.emit('state:reset', {});
    messageBus.emit('standings', { drivers: [{ num: '44', position: 3 }] });
    messageBus.emit('driverGap:44', { gap: '+0.532', cutoff: false, trend: '', band: 'blue' });
    messageBus.emit('driverLaps:44', {
        currentLap: 5,
        lastLap: { lap: 4, time: '1:23.456', personalBest: false, overallBest: false },
        bestLap: null,
    });
    messageBus.emit('qualifyingSegment', { segment, eliminated });
    messageBus.restoring = false;
}

test('restore (connect/seek): an active driver\'s gap survives the state:reset + restore-array replay', () => {
    const { messageBus, container } = makeHarness('qualifying');
    driveRestore(messageBus, { segment: 'Q3', eliminated: [] });
    assert.equal(gapText(container.innerHTML), '+0.532',
        'the driver\'s gap, correctly restored by driverGap:44, must not be wiped by the ' +
        'qualifyingSegment handler firing on the same restore batch');
});

test('restore (connect/seek): an active driver\'s last lap survives the same restore batch', () => {
    const { messageBus, container } = makeHarness('qualifying');
    driveRestore(messageBus, { segment: 'Q3', eliminated: [] });
    assert.equal(lastLapText(container.innerHTML), '1:23.456',
        'driverLaps:44\'s last lap must not be wiped by the same qualifyingSegment restore clear');
});

test('a genuine live part transition (no preceding state:reset) still clears an active driver\'s gap and last lap', () => {
    const { messageBus, container } = makeHarness('qualifying');
    messageBus.emit('standings', { drivers: [{ num: '44', position: 3 }] });
    messageBus.emit('qualifyingSegment', { segment: 'Q2', eliminated: [] });
    messageBus.emit('driverGap:44', { gap: '+0.532', cutoff: false, trend: '', band: 'blue' });
    messageBus.emit('driverLaps:44', {
        currentLap: 5,
        lastLap: { lap: 4, time: '1:23.456', personalBest: false, overallBest: false },
        bestLap: null,
    });
    assert.equal(gapText(container.innerHTML), '+0.532', 'sanity: gap set before the transition');

    messageBus.emit('qualifyingSegment', { segment: 'Q3', eliminated: [] });
    assert.equal(gapText(container.innerHTML), '+-.---',
        'a real Q2→Q3 transition (not a restore) must still clear the stale gap — the fix ' +
        'must not delete this intended behaviour');
    assert.equal(lastLapText(container.innerHTML), '--:--.---',
        'a real part transition must still clear the stale last lap too');
});

test('an eliminated driver\'s frozen gap is never touched by the restore clear, before or after the fix', () => {
    const { messageBus, container } = makeHarness('qualifying');
    messageBus.restoring = true;
    messageBus.emit('state:reset', {});
    messageBus.emit('standings', { drivers: [{ num: '10', position: 15 }] });
    messageBus.emit('driverGap:10', { gap: '+0.249', cutoff: false, trend: '', band: '' });
    messageBus.emit('qualifyingSegment', { segment: 'Q3', eliminated: ['10'] });
    messageBus.restoring = false;
    assert.equal(gapText(container.innerHTML), '+0.249',
        'eliminated drivers were already spared by the newElim skip — must remain unaffected');
});

test('Practice: no qualifyingSegment topic exists at all, so a restore never touches the gap (structural immunity, unaffected by this fix)', () => {
    const { messageBus, container } = makeHarness('practice');
    messageBus.restoring = true;
    messageBus.emit('state:reset', {});
    messageBus.emit('standings', { drivers: [{ num: '44', position: 3 }] });
    messageBus.emit('driverGap:44', { gap: '+0.532', cutoff: false, trend: '', band: 'blue' });
    messageBus.restoring = false;
    assert.equal(gapText(container.innerHTML), '+0.532');
});
