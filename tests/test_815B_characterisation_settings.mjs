import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { makeSettingsHarness, fullSettings } from './helpers/f1_815B_settings.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const read = (name) => readFileSync(join(here, 'fixtures', '815B', name), 'utf8');
const DIALOG_FULL = read('settings_dialog_full.html');
const DIALOG_DEFAULTS = read('settings_dialog_defaults.html');

function inputs(spec) {
    return spec.map(([key, type, v]) => (type === 'checkbox'
        ? { dataset: { key }, type, checked: v, value: '' }
        : { dataset: { key }, type, value: String(v), checked: false }));
}

test('AC-B11 dialog HTML for the full settings fixture is byte-identical to the unchanged-code pin', async () => {
    const full = fullSettings();
    const h = makeSettingsHarness({ shape: 'ns', steps: [{ json: full }, { json: full }] });
    await h.settle();
    await h.clickOpen();
    assert.equal(h.body.innerHTML, DIALOG_FULL);
    assert.equal(h.modal.classList.contains('hidden'), false);
    assert.equal(h.msg.textContent, '');
});

test('the settings are fetched once at load and once more on every open', async () => {
    const full = fullSettings();
    const h = makeSettingsHarness({ shape: 'ns', steps: [{ json: full }, { json: full }, { json: full }] });
    await h.settle();
    assert.deepEqual(h.calls.map((c) => [c.method, c.url]), [['GET', '/api/v1/settings']]);
    await h.clickOpen();
    await h.clickOpen();
    assert.deepEqual(h.calls.map((c) => [c.method, c.url]), [
        ['GET', '/api/v1/settings'], ['GET', '/api/v1/settings'], ['GET', '/api/v1/settings'],
    ]);
});

test('AC-B11 save sends the collected updates as the PUT body and re-publishes from the response', async () => {
    const full = fullSettings();
    const updated = { ...full, debug: false, teamRadioAutoplay: false };
    const h = makeSettingsHarness({
        shape: 'ns',
        steps: [{ json: full }, { json: full }, { json: updated }],
        inputs: inputs([
            ['debug', 'checkbox', false],
            ['auth.expiryWarningHours', 'number', 9],
            ['alerts.favouriteDrivers', 'text', 'NOR, VER ,'],
            ['ntfy.repeat', 'checkbox', true],
        ]),
    });
    await h.settle();
    await h.clickOpen();
    await h.clickSave();
    const put = h.calls.find((c) => c.method === 'PUT');
    assert.equal(put.url, '/api/v1/settings');
    assert.deepEqual(put.body, {
        debug: false,
        auth: { expiryWarningHours: 9 },
        alerts: { favouriteDrivers: ['NOR', 'VER'] },
        ntfy: { repeat: true },
    });
    assert.equal(h.msg.textContent, 'Saved.');
});

test('save with a non-ok response reports the failure and leaves the published value alone', async () => {
    const full = fullSettings();
    const h = makeSettingsHarness({ shape: 'ns', steps: [{ json: full }, { json: full }, { ok: false, json: {} }], inputs: inputs([['debug', 'checkbox', true]]) });
    await h.settle();
    await h.clickOpen();
    const before = JSON.stringify(h.published());
    await h.clickSave();
    assert.equal(h.msg.textContent, 'Save failed.');
    assert.equal(JSON.stringify(h.published()), before);
});

test('a first-ever failure publishes an empty object and the dialog shows schema defaults without throwing', async () => {
    const h = makeSettingsHarness({ shape: 'ns', steps: [{ throw: true }, { throw: true }] });
    await h.settle();
    assert.deepEqual(h.published(), {});
    await h.clickOpen();
    assert.equal(h.body.innerHTML, DIALOG_DEFAULTS);
});
