
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { loadFile } from './helpers/load_file.mjs';
import { makeSettingsHarness, fullSettings } from './helpers/f1_815B_settings.mjs';

const { SETTINGS_SCHEMA } = loadFile('static/js/settings.js');
const label = (key) => SETTINGS_SCHEMA.flatMap((s) => s.fields).find((f) => f.key === key).label;

async function saveWith(...restartKeys) {
    const full = fullSettings();
    const delays = [];
    const steps = [{ json: full }, { json: full }];
    for (const keys of restartKeys) steps.push({ json: { ...full, _restartRequired: keys } }, { json: full });
    const h = makeSettingsHarness({
        shape: 'ns',
        steps,
        inputs: [{ dataset: { key: 'debug' }, type: 'checkbox', checked: false, value: '' }],
        extra: { setTimeout: (fn, ms) => delays.push(ms) },
    });
    await h.settle();
    await h.clickOpen();
    await h.clickSave();
    return { ...h, delays };
}

const restartModal = (h) => h.appended.find((el) => el.id === 'restartModal');
const shown = (el) => !!el && !el.classList.contains('hidden');
const text = (h) => restartModal(h).querySelector('.restart-msg').textContent;
const clickOk = (h) => restartModal(h).querySelector('.restart-ok').listeners.click.forEach((fn) => fn());

test('one Save sends the change and shows a modal naming every setting that needs a restart', async () => {
    const h = await saveWith(['debug', 'scheduler.serverReadyGraceSeconds', 'x.y']);
    assert.equal(h.calls.filter((c) => c.method === 'PUT').length, 1);
    assert.equal(shown(restartModal(h)), true);
    assert.equal(
        text(h),
        `Saved. Restart required for: ${label('debug')}, ${label('scheduler.serverReadyGraceSeconds')}, x.y`,
    );
});

test('the modal has a single Ok button and no other close control', async () => {
    const h = await saveWith(['debug']);
    const html = restartModal(h).innerHTML;
    const buttons = html.match(/<button[\s\S]*?<\/button>/g);
    assert.equal(buttons.length, 1);
    assert.match(buttons[0], />Ok<\/button>$/);
    const modal = restartModal(h);
    (modal.listeners.click || []).forEach((fn) => fn({ target: modal }));
    assert.equal(shown(modal), true);
    assert.equal(shown(h.modal), true);
});

test('Ok closes both the restart modal and Settings', async () => {
    const h = await saveWith(['debug']);
    assert.equal(shown(h.modal), true);
    clickOk(h);
    assert.equal(shown(restartModal(h)), false);
    assert.equal(shown(h.modal), false);
});

test('while the modal is open Settings is inert and focus is on Ok', async () => {
    const h = await saveWith(['debug']);
    assert.equal('inert' in h.modal.attrs, true);
    assert.equal(restartModal(h).querySelector('.restart-ok').focused, true);
    assert.deepEqual(h.appended.map((el) => el.id), ['settingsModal', 'restartModal']);
    clickOk(h);
    assert.equal('inert' in h.modal.attrs, false);
});

test('a later restart save reuses the modal with the new names', async () => {
    const h = await saveWith(['debug'], ['x.y']);
    clickOk(h);
    await h.clickOpen();
    await h.clickSave();
    assert.equal(h.appended.filter((el) => el.id === 'restartModal').length, 1);
    assert.equal(shown(restartModal(h)), true);
    assert.equal(text(h), 'Saved. Restart required for: x.y');
});

test('save without restart keys still says Saved. and closes the dialog itself', async () => {
    const h = await saveWith([]);
    assert.equal(h.msg.textContent, 'Saved.');
    assert.equal(restartModal(h), undefined);
    assert.deepEqual(h.delays.filter((ms) => ms === 600), [600]);
});

test('a restart save does not start the self-close timer', async () => {
    const h = await saveWith(['debug']);
    assert.deepEqual(h.delays.filter((ms) => ms === 600), []);
});
