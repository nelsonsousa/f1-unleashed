import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { makeSettingsHarness, fullSettings, SENTINELS } from './helpers/f1_815B_settings.mjs';
import { makeBus, makeWindow, makeNamespace, nsGlobals, loadTolerant, makeStub } from './helpers/f1_815B.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const read = (name) => readFileSync(join(here, 'fixtures', '815B', name), 'utf8');
const DIALOG_FULL = read('settings_dialog_full.html');
const DIALOG_DEFAULTS = read('settings_dialog_defaults.html');

const TRIMMED = (s) => ({ teamRadioAutoplay: s.teamRadioAutoplay, alerts: { favouriteDrivers: s.alerts.favouriteDrivers, favouriteTeams: s.alerts.favouriteTeams } });

function ns(steps, inputs) {
    return makeSettingsHarness({ shape: 'ns', steps, inputs });
}

test('AC-B10 the published settings are exactly teamRadioAutoplay and the two favourite lists', async () => {
    const full = fullSettings();
    const h = ns([{ json: full }]);
    await h.settle();
    assert.deepEqual(h.published(), TRIMMED(full));
    assert.deepEqual(Object.keys(h.published()).sort(), ['alerts', 'teamRadioAutoplay']);
    assert.deepEqual(Object.keys(h.published().alerts).sort(), ['favouriteDrivers', 'favouriteTeams']);
});

test('AC-B10 no sentinel secret, path, endpoint or topic appears anywhere in the published value', async () => {
    const full = fullSettings();
    const h = ns([{ json: full }]);
    await h.settle();
    assert.equal(h.published().teamRadioAutoplay, true);
    const text = JSON.stringify(h.published());
    for (const s of SENTINELS) assert.equal(text.includes(s), false, s);
    for (const k of ['webhookUrl', 'endpoints', 'topics', 'teamColors', 'keepFiles', '_cacheDir', '_dataHome', '_port', 'ntfy']) {
        assert.equal(text.includes(k), false, k);
    }
});

test('AC-B10 the old global name is no longer published', async () => {
    const h = ns([{ json: fullSettings() }]);
    await h.settle();
    assert.equal('F1_SETTINGS' in h.win, false);
});

test('AC-B10 keys missing from the source are omitted, not invented', async () => {
    const h = ns([{ json: { debug: true } }]);
    await h.settle();
    assert.deepEqual(h.published(), {});
    const h2 = ns([{ json: { alerts: { favouriteDrivers: ['NOR'] } } }]);
    await h2.settle();
    assert.deepEqual(h2.published(), { alerts: { favouriteDrivers: ['NOR'] } });
    assert.equal('favouriteTeams' in h2.published().alerts, false);
    assert.equal('teamRadioAutoplay' in h2.published(), false);
});

test('AC-B10 values are copied verbatim including a false teamRadioAutoplay', async () => {
    const h = ns([{ json: { teamRadioAutoplay: false, alerts: { favouriteDrivers: [], favouriteTeams: [] } } }]);
    await h.settle();
    assert.deepEqual(h.published(), { teamRadioAutoplay: false, alerts: { favouriteDrivers: [], favouriteTeams: [] } });
});

test('AC-B10 the published arrays are copies: changing them does not change what the dialog shows', async () => {
    const full = fullSettings();
    const h = ns([{ json: full }, { json: full }]);
    await h.settle();
    const pub = h.published();
    assert.notEqual(pub.alerts, undefined);
    assert.notEqual(pub.alerts.favouriteDrivers, full.alerts.favouriteDrivers);
    pub.alerts.favouriteDrivers.push('ZZZ');
    pub.teamRadioAutoplay = false;
    await h.clickOpen();
    assert.equal(h.body.innerHTML, DIALOG_FULL);
    assert.deepEqual(full.alerts.favouriteDrivers, ['NOR', 'VER']);
});

test('AC-B10 after save the published value is the projection of the PUT response', async () => {
    const full = fullSettings();
    const updated = { ...full, teamRadioAutoplay: false, alerts: { favouriteDrivers: ['HAM'], favouriteTeams: [] } };
    const h = ns([{ json: full }, { json: full }, { json: updated }], [{ dataset: { key: 'debug' }, type: 'checkbox', checked: true, value: '' }]);
    await h.settle();
    await h.clickOpen();
    await h.clickSave();
    assert.deepEqual(h.published(), TRIMMED(updated));
    const text = JSON.stringify(h.published());
    for (const s of SENTINELS) assert.equal(text.includes(s), false, s);
});

test('AC-B10 a PUT response that is already trimmed publishes the same trimmed value', async () => {
    const full = fullSettings();
    const trimmed = TRIMMED(full);
    const h = ns([{ json: full }, { json: full }, { json: trimmed }], [{ dataset: { key: 'debug' }, type: 'checkbox', checked: true, value: '' }]);
    await h.settle();
    await h.clickOpen();
    await h.clickSave();
    assert.deepEqual(h.published(), trimmed);
});

test('AC-B11 the dialog built after the trim is byte-identical to the unchanged-code pin and shows every row', async () => {
    const full = fullSettings();
    const h = ns([{ json: full }, { json: full }]);
    await h.settle();
    await h.clickOpen();
    assert.equal(h.body.innerHTML, DIALOG_FULL);
    assert.equal(h.published() && h.published().debug, undefined);
    assert.equal(h.published() && h.published().auth, undefined);
});

test('AC-B11 save still sends the same PUT body when the dialog was opened from the private full object', async () => {
    const full = fullSettings();
    const h = ns([{ json: full }, { json: full }, { json: full }], [
        { dataset: { key: 'debug' }, type: 'checkbox', checked: false, value: '' },
        { dataset: { key: 'auth.expiryWarningHours' }, type: 'number', checked: false, value: '9' },
    ]);
    await h.settle();
    await h.clickOpen();
    await h.clickSave();
    const put = h.calls.find((c) => c.method === 'PUT');
    assert.deepEqual(put.body, { debug: false, auth: { expiryWarningHours: 9 } });
});

test('AC-B12 D10 a failed refetch on open keeps the last good published value and the dialog keeps the loaded values', async () => {
    const full = fullSettings();
    const h = ns([{ json: full }, { throw: true }]);
    await h.settle();
    await h.clickOpen();
    assert.deepEqual(h.published(), TRIMMED(full));
    assert.equal(h.body.innerHTML, DIALOG_FULL);
});

test('AC-B12 D10 invalid JSON on the refetch is handled the same way', async () => {
    const full = fullSettings();
    const h = ns([{ json: full }, { badJson: true }]);
    await h.settle();
    await h.clickOpen();
    assert.deepEqual(h.published(), TRIMMED(full));
    assert.equal(h.body.innerHTML, DIALOG_FULL);
});

test('AC-B12 D10 a non-ok refetch response is not published either', async () => {
    const full = fullSettings();
    const h = ns([{ json: full }, { ok: false, json: { detail: 'boom' } }]);
    await h.settle();
    await h.clickOpen();
    assert.deepEqual(h.published(), TRIMMED(full));
});

test('AC-B12 a failure after a successful refetch still keeps the newest good value', async () => {
    const full = fullSettings();
    const newer = { ...full, teamRadioAutoplay: false };
    const h = ns([{ json: full }, { json: newer }, { throw: true }]);
    await h.settle();
    await h.clickOpen();
    assert.deepEqual(h.published(), TRIMMED(newer));
    await h.clickOpen();
    assert.deepEqual(h.published(), TRIMMED(newer));
});

test('AC-B12 with no good value ever loaded the published value is empty and the dialog shows schema defaults, without throwing', async () => {
    const h = ns([{ throw: true }, { throw: true }]);
    await h.settle();
    assert.deepEqual(h.published(), {});
    await h.clickOpen();
    assert.deepEqual(h.published(), {});
    assert.equal(h.body.innerHTML, DIALOG_DEFAULTS);
});

function headerWithSettings(settings) {
    const created = [];
    class Rec { constructor() { created.push(this); this.volume = 1; } addEventListener() {} play() { return Promise.resolve(); } pause() {} }
    const bus = makeBus({ isPlaying: true, speed: 1 });
    const namespace = makeNamespace({ bus, config: { sessionId: 'S1', sessionType: 'race' }, settings });
    const { win } = makeWindow();
    const g = nsGlobals({ ns: namespace, win, document: makeStub([]), decoys: false, extra: { Audio: Rec } });
    loadTolerant('static/js/components/header.js', g, { expose: false });
    bus.emit('teamRadio', { file: 'a.mp3' });
    return created.map((a) => a.src);
}

test('AC-B13 team radio autoplay reads the trimmed published settings from the namespace', () => {
    assert.deepEqual(headerWithSettings({ teamRadioAutoplay: true }), ['/api/v1/livetiming/teamradio/S1/a.mp3']);
    assert.deepEqual(headerWithSettings({ teamRadioAutoplay: false }), []);
    assert.deepEqual(headerWithSettings({}), []);
});

test('AC-B13 team radio autoplay tolerates the full shape with unrelated keys such as audio.adaptiveBuffer', () => {
    assert.deepEqual(
        headerWithSettings({ teamRadioAutoplay: true, audio: { adaptiveBuffer: 5 }, ntfy: {}, alerts: { favouriteDrivers: ['NOR'] } }),
        ['/api/v1/livetiming/teamradio/S1/a.mp3']);
});

test('AC-B10 favourites helpers read alerts from the published namespace settings', async () => {
    const full = fullSettings();
    const h = ns([{ json: full }]);
    await h.settle();
    const ui = h.win.F1Unleashed;
    const find = (names) => {
        const seen = new Set();
        const walk = (o, depth) => {
            if (!o || typeof o !== 'object' || seen.has(o) || depth < 0) return null;
            seen.add(o);
            for (const k of Object.keys(o)) {
                if (names.includes(k) && typeof o[k] === 'function') return o[k];
                const r = walk(o[k], depth - 1);
                if (r) return r;
            }
            return null;
        };
        return walk(ui, 3);
    };
    const driver = find(['f1IsFavouriteDriver', 'isFavouriteDriver']);
    const team = find(['f1IsFavouriteTeam', 'isFavouriteTeam']);
    assert.equal(typeof driver, 'function');
    assert.equal(typeof team, 'function');
    assert.equal(driver('NOR'), true);
    assert.equal(driver('HAM'), false);
    assert.equal(team('McLaren Racing'), true);
});
