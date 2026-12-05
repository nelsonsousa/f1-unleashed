import { test } from 'node:test';
import assert from 'node:assert/strict';
import { homeCtx } from './helpers/home_context.mjs';

const eventIsOpenable = homeCtx().eventIsOpenable;

const FRIDAY_EVENING = new Date('2026-07-24T20:00:00Z');
const HUNGARY = {
    round: 13,
    name: 'Hungarian Grand Prix',
    date: '2026-07-26',
    sessions: [
        { name: 'Practice 1', date_utc: '2026-07-24T11:30:00' },
        { name: 'Practice 2', date_utc: '2026-07-24T15:00:00' },
        { name: 'Practice 3', date_utc: '2026-07-25T10:30:00' },
        { name: 'Qualifying', date_utc: '2026-07-25T14:00:00' },
        { name: 'Race',       date_utc: '2026-07-26T13:00:00' },
    ],
};

test('mid-weekend event with nothing cached is openable', () => {
    assert.equal(eventIsOpenable(HUNGARY, FRIDAY_EVENING, false, false), true);
});

test('a fully future event stays closed', () => {
    const before = new Date('2026-07-20T12:00:00Z');
    assert.equal(eventIsOpenable(HUNGARY, before, false, false), false);
});

test('a past event is openable even with nothing cached', () => {
    const after = new Date('2026-08-01T12:00:00Z');
    assert.equal(eventIsOpenable(HUNGARY, after, false, false), true);
});

test('cached or live forces it open regardless of dates', () => {
    const before = new Date('2026-07-20T12:00:00Z');
    assert.equal(eventIsOpenable(HUNGARY, before, true, false), true);
    assert.equal(eventIsOpenable(HUNGARY, before, false, true), true);
});

test('the first session starting exactly now counts as begun', () => {
    const atFp1 = new Date('2026-07-24T11:30:00Z');
    assert.equal(eventIsOpenable(HUNGARY, atFp1, false, false), true);
});

test('date_utc is read as UTC, not local time', () => {
    const justBefore = new Date('2026-07-24T11:29:00Z');
    assert.equal(eventIsOpenable(HUNGARY, justBefore, false, false), false);
});

test('missing or unparseable session dates do not throw', () => {
    const ev = { date: '2026-07-26', sessions: [{ name: 'Practice 1' }, { name: 'X', date_utc: 'nonsense' }] };
    assert.equal(eventIsOpenable(ev, FRIDAY_EVENING, false, false), false);
    assert.equal(eventIsOpenable({ date: '2026-07-26' }, FRIDAY_EVENING, false, false), false);
});
