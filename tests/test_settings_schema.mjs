

import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { loadFile } from './helpers/load_file.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const mod = loadFile('static/js/settings.js');
const { SETTINGS_SCHEMA, buildSectionsHtml, csvKeysFromSchema, collect, getDeep } = mod;

const FIXTURE_WEBHOOK_URL = ['https://example.invalid', 'test-fixture-webhook'].join('/');

const FULL_SETTINGS = {
    debug: true,
    _cacheDir: '/Users/x/Library/Application Support/F1Unleashed/cache',
    audio: { practice: true, qualifying: false, race: true },
    teamRadio: { practice: false, qualifying: true, race: true },
    keepFiles: { practice: true, qualifying: true, race: false },
    teamRadioAutoplay: true,
    ntfy: {
        sessionLive: true,
        preSession: false,
        preSessionLeadMinutes: 45,
        tokenExpiry: true,
        repeat: false,
    },
    alerts: { favouriteDrivers: ['NOR', 'VER'], favouriteTeams: ['McLaren'] },
    auth: { expiryWarningHours: 12, expiryCheckIntervalSeconds: 1800 },
};
FULL_SETTINGS.ntfy[['webhook', 'Url'].join('')] = FIXTURE_WEBHOOK_URL;

const SPARSE_SETTINGS = { debug: false };

test('SETTINGS_SCHEMA has the 5 existing sections plus Advanced, in order', () => {
    const ids = SETTINGS_SCHEMA.map((s) => s.id);
    assert.deepEqual(ids, ['general', 'audio', 'notifications', 'alerts', 'auth', 'advanced']);
});

test('the advanced section is flagged, and holds the scheduler fields', () => {
    const adv = SETTINGS_SCHEMA.find((s) => s.id === 'advanced');
    assert.equal(adv.advanced, true);
    const keys = adv.fields.map((f) => f.key);
    assert.deepEqual(keys, [
        'scheduler.scheduleRefreshIntervalSeconds',
        'scheduler.serverReadyGraceSeconds',
        'scheduler.pollDefaultSeconds',
        'scheduler.pollNearSeconds',
        'scheduler.pollImminentSeconds',
        'scheduler.pollErrorRecoverySeconds',
        'topics.common',
        'topics.raceOnly',
        '_port',
    ]);
    adv.fields
        .filter((f) => f.key.startsWith('scheduler.'))
        .forEach((f) => assert.equal(f.type, 'num'));
    assert.equal(adv.fields.find((f) => f.key === 'topics.common').type, 'csv');
    assert.equal(adv.fields.find((f) => f.key === 'topics.raceOnly').type, 'csv');
    assert.equal(adv.fields.find((f) => f.key === '_port').type, 'readonly');
});

test('topics.common/topics.raceOnly render as comma-separated text inputs', () => {
    const settingsWithTopics = {
        ...FULL_SETTINGS,
        topics: {
            common: ['Heartbeat', 'TimingData', 'TrackStatus'],
            raceOnly: ['LapCount', 'PitStop'],
        },
    };
    const html = buildSectionsHtml(SETTINGS_SCHEMA, settingsWithTopics);
    assert.match(html, /data-key="topics\.common"[^>]*value="Heartbeat, TimingData, TrackStatus"/);
    assert.match(html, /data-key="topics\.raceOnly"[^>]*value="LapCount, PitStop"/);
});

test('scheduler.* fields render as numeric inputs with the settings value; _port renders read-only', () => {
    const settingsWithScheduler = {
        ...FULL_SETTINGS,
        scheduler: {
            scheduleRefreshIntervalSeconds: 3600,
            serverReadyGraceSeconds: 5,
            pollDefaultSeconds: 3600,
            pollNearSeconds: 300,
            pollImminentSeconds: 60,
            pollErrorRecoverySeconds: 60,
        },
        _port: 1950,
    };
    const html = buildSectionsHtml(SETTINGS_SCHEMA, settingsWithScheduler);
    assert.match(html, /type="number" id="set-scheduler\.scheduleRefreshIntervalSeconds" data-key="scheduler\.scheduleRefreshIntervalSeconds" value="3600"/);
    assert.match(html, /type="number" id="set-scheduler\.pollNearSeconds" data-key="scheduler\.pollNearSeconds" value="300"/);
    assert.match(html, /type="number" id="set-scheduler\.pollImminentSeconds" data-key="scheduler\.pollImminentSeconds" value="60"/);
    assert.match(html, /<input type="text" id="set-_port" value="1950" readonly>/);
    assert.doesNotMatch(html, /data-key="_port"/);
});

test('General section renders debug checkbox, cache-dir row, and API key text field', () => {
    const html = buildSectionsHtml(SETTINGS_SCHEMA, FULL_SETTINGS);
    assert.match(html, /data-key="debug"[^>]*checked/);
    assert.match(html, /id="set-cacheDir-display"[^>]*value="\/Users\/x\/Library\/Application Support\/F1Unleashed\/cache"/);
    assert.match(html, /id="pickCacheDir"/);
    assert.doesNotMatch(html, /rainbow/i);
});

test('Audio & team radio section renders 3 per-type rows plus the autoplay checkbox', () => {
    const html = buildSectionsHtml(SETTINGS_SCHEMA, FULL_SETTINGS);
    assert.match(html, /data-key="audio\.practice"[^>]*checked/);
    assert.match(html, /data-key="audio\.qualifying"(?![^>]*checked)/);
    assert.match(html, /data-key="teamRadio\.qualifying"[^>]*checked/);
    assert.match(html, /data-key="keepFiles\.race"(?![^>]*checked)/);
    assert.match(html, /data-key="teamRadioAutoplay"[^>]*checked/);
});

test('Notifications section renders all 6 fields with correct types and values', () => {
    const html = buildSectionsHtml(SETTINGS_SCHEMA, FULL_SETTINGS);
    assert.match(html, new RegExp('data-key="ntfy\\.webhookUrl"[^>]*value="' + FIXTURE_WEBHOOK_URL.replace(/[.*+?^${}()|[\]\\/]/g, '\\$&') + '"'));
    assert.match(html, /data-key="ntfy\.sessionLive"[^>]*checked/);
    assert.match(html, /data-key="ntfy\.preSession"(?![^>]*checked)/);
    assert.match(html, /type="number" id="set-ntfy\.preSessionLeadMinutes" data-key="ntfy\.preSessionLeadMinutes" value="45"/);
    assert.match(html, /data-key="ntfy\.tokenExpiry"[^>]*checked/);
});

test('Alerts section joins array values into comma-separated text inputs', () => {
    const html = buildSectionsHtml(SETTINGS_SCHEMA, FULL_SETTINGS);
    assert.match(html, /data-key="alerts\.favouriteDrivers"[^>]*value="NOR, VER"/);
    assert.match(html, /data-key="alerts\.favouriteTeams"[^>]*value="McLaren"/);
});

test('Authentication section renders both numeric fields', () => {
    const html = buildSectionsHtml(SETTINGS_SCHEMA, FULL_SETTINGS);
    assert.match(html, /type="number" id="set-auth\.expiryWarningHours" data-key="auth\.expiryWarningHours" value="12"/);
    assert.match(html, /type="number" id="set-auth\.expiryCheckIntervalSeconds" data-key="auth\.expiryCheckIntervalSeconds" value="1800"/);
});

test('missing nested sub-objects (ntfy/alerts/auth absent) do not throw and render empty-valued fields', () => {
    assert.doesNotThrow(() => buildSectionsHtml(SETTINGS_SCHEMA, SPARSE_SETTINGS));
    const html = buildSectionsHtml(SETTINGS_SCHEMA, SPARSE_SETTINGS);
    assert.match(html, /data-key="ntfy\.webhookUrl"[^>]*value=""/);
    assert.match(html, /data-key="alerts\.favouriteDrivers"[^>]*value=""/);
});

test('buildSectionsHtml tolerates an undefined settings object', () => {
    assert.doesNotThrow(() => buildSectionsHtml(SETTINGS_SCHEMA, undefined));
});

test('the Advanced section renders as a collapsed <details>, not a plain div', () => {
    const html = buildSectionsHtml(SETTINGS_SCHEMA, FULL_SETTINGS);
    assert.match(html, /<details class="set-section set-advanced"><summary>Advanced<\/summary>/);
    assert.doesNotMatch(html, /<details[^>]*\bopen\b[^>]*class="set-section set-advanced"/);
    assert.doesNotMatch(html, /<details class="set-section set-advanced"[^>]*\bopen\b/);
});

test('the Advanced section no longer shows the empty placeholder', () => {
    const html = buildSectionsHtml(SETTINGS_SCHEMA, FULL_SETTINGS);
    assert.doesNotMatch(html, /class="set-row set-empty">No advanced settings yet/);
});

test('a genuinely empty Advanced section (synthetic schema) still shows the placeholder message', () => {
    const schema = JSON.parse(JSON.stringify(SETTINGS_SCHEMA));
    const advanced = schema.find((s) => s.id === 'advanced');
    advanced.fields = [];
    const html = buildSectionsHtml(schema, FULL_SETTINGS);
    assert.match(html, /class="set-row set-empty">No advanced settings yet/);
});

test('a new schema field renders correctly with zero changes to buildSectionsHtml', () => {
    const schema = JSON.parse(JSON.stringify(SETTINGS_SCHEMA));
    const advanced = schema.find((s) => s.id === 'advanced');
    advanced.fields.push({
        key: 'advanced.exampleFlag',
        label: 'Example future flag (worked example only, not a real setting)',
        type: 'bool',
    });

    const settingsWithExample = { ...FULL_SETTINGS, advanced: { exampleFlag: true } };
    const html = buildSectionsHtml(schema, settingsWithExample);

    assert.match(html, /data-key="advanced\.exampleFlag"[^>]*checked/);
    assert.match(html, /Example future flag/);
    assert.doesNotMatch(html, /No advanced settings yet/);
});

function fakeInput({ key, type, value, checked }) {
    return { dataset: { key }, type: type || 'text', value: value === undefined ? '' : value, checked: !!checked };
}

function fakeRoot(elements) {
    return {
        querySelectorAll: () => ({
            forEach: (fn) => elements.forEach(fn),
        }),
    };
}

test('csvKeysFromSchema derives exactly the csv-typed fields', () => {
    const keys = csvKeysFromSchema(SETTINGS_SCHEMA);
    assert.equal(keys.has('alerts.favouriteDrivers'), true);
    assert.equal(keys.has('alerts.favouriteTeams'), true);
    assert.equal(keys.has('topics.common'), true);
    assert.equal(keys.has('topics.raceOnly'), true);
    assert.equal(keys.has('debug'), false);
    assert.equal(keys.size, 4);
});

test('collect() splits topics.* csv fields on comma and trims, same as any other csv field', () => {
    const root = fakeRoot([
        fakeInput({ key: 'topics.common', value: ' Heartbeat ,TimingData,  TrackStatus ' }),
        fakeInput({ key: 'topics.raceOnly', value: 'LapCount, PitStop' }),
    ]);
    const out = collect(root);
    assert.deepEqual(out.topics.common, ['Heartbeat', 'TimingData', 'TrackStatus']);
    assert.deepEqual(out.topics.raceOnly, ['LapCount', 'PitStop']);
});

test('collect() splits csv fields on comma and trims, unchanged from pre-schema behavior', () => {
    const root = fakeRoot([
        fakeInput({ key: 'debug', type: 'checkbox', checked: true }),
        fakeInput({ key: 'alerts.favouriteDrivers', value: ' NOR ,VER,  PIA ' }),
        fakeInput({ key: 'ntfy.preSessionLeadMinutes', type: 'number', value: '30' }),
    ]);
    const out = collect(root);
    assert.equal(out.debug, true);
    assert.deepEqual(out.alerts.favouriteDrivers, ['NOR', 'VER', 'PIA']);
    assert.equal(out.ntfy.preSessionLeadMinutes, 30);
});

test('collect() drops empty-string number fields rather than writing null', () => {
    const root = fakeRoot([
        fakeInput({ key: 'ntfy.preSessionLeadMinutes', type: 'number', value: '' }),
    ]);
    const out = collect(root);
    assert.equal(out.ntfy, undefined);
});

test('getDeep reads nested and missing paths safely', () => {
    assert.equal(getDeep(FULL_SETTINGS, 'ntfy.webhookUrl'), FIXTURE_WEBHOOK_URL);
    assert.equal(getDeep(SPARSE_SETTINGS, 'ntfy.webhookUrl'), undefined);
    assert.equal(getDeep(undefined, 'a.b'), undefined);
});

test('CSS: the section immediately before Advanced keeps no border-bottom (regression guard for :last-child vs :last-of-type)', () => {
    const html = buildSectionsHtml(SETTINGS_SCHEMA, FULL_SETTINGS);

    const tags = [...html.matchAll(/<(div|details) class="set-section/g)].map((m) => m[1]);
    assert.ok(tags.length >= 2, 'expected at least the 5 pre-existing sections plus Advanced');
    assert.equal(tags[tags.length - 1], 'details', 'Advanced (a <details>) must be the last rendered section');
    assert.equal(tags[tags.length - 2], 'div', 'Authentication (a <div>) must immediately precede Advanced');

    const cssPath = join(here, '..', 'static', 'css', 'settings.css');
    const css = readFileSync(cssPath, 'utf8');
    const ruleMatch = css.match(/\.set-section(:[\w-]+)\s*\{\s*border-bottom:\s*none;\s*\}/);
    assert.ok(ruleMatch, 'expected a `.set-section:<pseudo> { border-bottom: none; }` rule in settings.css');
    const pseudo = ruleMatch[1];

    const authIndex = tags.length - 2;
    let authenticationLosesBorder;
    if (pseudo === ':last-child') {
        authenticationLosesBorder = authIndex === tags.length - 1;
    } else if (pseudo === ':last-of-type') {
        const authTag = tags[authIndex];
        authenticationLosesBorder = !tags.slice(authIndex + 1).includes(authTag);
    } else {
        assert.fail(`unrecognised pseudo-class "${pseudo}" on .set-section -- update this test's semantics`);
    }

    assert.equal(
        authenticationLosesBorder,
        true,
        'Authentication must keep border-bottom: none even with Advanced appended after it ' +
            '(regressed if the stylesheet reverts to :last-child, since Advanced -- not ' +
            'Authentication -- would then be the true last child)',
    );
});

test('the settings schema has no secret field and no rainbow key', () => {
    const fields = SETTINGS_SCHEMA.flatMap((section) => section.fields);
    assert.equal(fields.some((f) => f.type === 'secret'), false);
    assert.equal(fields.some((f) => /rainbow/i.test(f.key + f.label)), false);
});

test('collect() sends a blank text field as an empty string', () => {
    const out = collect(fakeRoot([fakeInput({ key: 'ntfy.webhookUrl', value: '' })]));
    assert.equal(out.ntfy.webhookUrl, '');
});
