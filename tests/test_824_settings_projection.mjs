import { test } from 'node:test';
import assert from 'node:assert/strict';
import { makeSettingsHarness, fullSettings } from './helpers/f1_815B_settings.mjs';
import { loadFile } from './helpers/load_file.mjs';

const withMetrics = (value) => ({ ...fullSettings(), metrics: { clientBeacon: value } });

async function published(full) {
    const h = makeSettingsHarness({ shape: 'ns', steps: [{ json: full }] });
    await h.settle();
    return h.published();
}

test('AC16 the projection carries metrics.clientBeacon true into F1Unleashed.settings', async () => {
    const p = await published(withMetrics(true));
    assert.deepEqual(p.metrics, { clientBeacon: true });
});

test('AC16 the projection carries metrics.clientBeacon false verbatim, not as a missing key', async () => {
    const p = await published(withMetrics(false));
    assert.deepEqual(p.metrics, { clientBeacon: false });
    assert.equal(p.metrics.clientBeacon === false, true);
});

test('AC16 the projection keeps the existing keys and adds only metrics', async () => {
    const full = withMetrics(true);
    const p = await published(full);
    assert.deepEqual(Object.keys(p).sort(), ['alerts', 'metrics', 'teamRadioAutoplay']);
    assert.deepEqual(Object.keys(p.metrics), ['clientBeacon']);
    assert.deepEqual(p.alerts, { favouriteDrivers: full.alerts.favouriteDrivers, favouriteTeams: full.alerts.favouriteTeams });
});

test('AC16 no other metrics key from the server settings leaks into the client object', async () => {
    const full = withMetrics(true);
    full.metrics.retentionDays = 14;
    full.metrics.capMb = 50;
    const p = await published(full);
    assert.deepEqual(p.metrics, { clientBeacon: true });
});

test('AC16 a source with no metrics group publishes no invented metrics value', async () => {
    const p = await published({ debug: true });
    assert.equal('metrics' in p && p.metrics !== undefined && 'clientBeacon' in p.metrics, false);
});

test('AC16 saving the dialog with the checkbox off publishes false live without a reload', async () => {
    const full = withMetrics(true);
    const off = withMetrics(false);
    const inputs = [{ dataset: { key: 'metrics.clientBeacon' }, type: 'checkbox', checked: false, value: '' }];
    const h = makeSettingsHarness({ shape: 'ns', steps: [{ json: full }, { json: full }, { json: off }], inputs });
    await h.settle();
    assert.deepEqual(h.published().metrics, { clientBeacon: true });
    await h.clickOpen();
    await h.clickSave();
    const put = h.calls.find((c) => c.method === 'PUT');
    assert.ok(put, 'no PUT was sent');
    assert.deepEqual(put.body, { metrics: { clientBeacon: false } });
    assert.deepEqual(h.published().metrics, { clientBeacon: false });
});

test('AC16 the settings dialog schema offers metrics.clientBeacon as a checkbox', () => {
    const m = loadFile('static/js/settings.js');
    const fields = m.SETTINGS_SCHEMA.flatMap((s) => s.fields);
    const f = fields.find((x) => x.key === 'metrics.clientBeacon');
    assert.ok(f, 'metrics.clientBeacon is not in SETTINGS_SCHEMA');
    assert.equal(f.type, 'bool');
    assert.equal(typeof f.label, 'string');
    assert.ok(f.label.length > 0);
});

async function saveWith({ before, after, input }) {
    const inputs = [{ dataset: { key: 'metrics.clientBeacon' }, type: 'checkbox', checked: input, value: '' }];
    const h = makeSettingsHarness({ shape: 'ns', steps: [{ json: withMetrics(before) }, { json: withMetrics(before) }, { json: withMetrics(after) }], inputs });
    const calls = [];
    h.win.F1Unleashed.metrics = { start() { calls.push('start'); }, stop() { calls.push('stop'); } };
    await h.settle();
    calls.length = 0;
    await h.clickOpen();
    await h.clickSave();
    assert.ok(h.calls.find((c) => c.method === 'PUT'), 'no PUT was sent');
    return calls;
}

test('AC15 saving the dialog with clientBeacon switched off calls F1Unleashed.metrics.stop once and not start', async () => {
    assert.deepEqual(await saveWith({ before: true, after: false, input: false }), ['stop']);
});

test('AC15 saving the dialog with clientBeacon switched on calls F1Unleashed.metrics.start once and not stop', async () => {
    assert.deepEqual(await saveWith({ before: false, after: true, input: true }), ['start']);
});

test('AC15 saving the dialog with an unchanged clientBeacon calls neither start nor stop', async () => {
    assert.deepEqual(await saveWith({ before: true, after: true, input: true }), []);
    assert.deepEqual(await saveWith({ before: false, after: false, input: false }), []);
});

test('AC15 the first settings load applies the stored value: start when on, stop when off', async () => {
    for (const [value, expected] of [[true, 'start'], [false, 'stop']]) {
        const h = makeSettingsHarness({ shape: 'ns', steps: [{ json: withMetrics(value) }] });
        const calls = [];
        h.win.F1Unleashed.metrics = { start() { calls.push('start'); }, stop() { calls.push('stop'); } };
        await h.settle();
        assert.deepEqual(calls, [expected]);
    }
});
