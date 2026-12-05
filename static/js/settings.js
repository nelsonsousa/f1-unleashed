const TYPES = ['practice', 'qualifying', 'race'];

const esc = (s) => String(s == null ? '' : s).replace(/"/g, '&quot;');
const cap = (s) => s.charAt(0).toUpperCase() + s.slice(1);
const FOLDER_SVG = '<svg viewBox="0 0 24 24"><path d="M10 4H4c-1.1 0-1.99.9-1.99 2L2 18c0 1.1.9 2 2 2h16c1.1 0 2-.9 2-2V8c0-1.1-.9-2-2-2h-8l-2-2z"/></svg>';

const SETTINGS_SCHEMA = [
    {
        id: 'general', label: 'General',
        fields: [
            { key: 'debug', label: 'Debug — keep transient/ephemeral files', type: 'bool' },
            { key: 'metrics.clientBeacon', label: 'Send client performance metrics to this server', type: 'bool' },
            { key: 'cacheDir', label: 'Cache location', type: 'cacheDir' },
        ],
    },
    {
        id: 'audio', label: 'Audio &amp; team radio',
        fields: [
            { key: 'audio', label: 'Download &amp; play commentary', type: 'perType' },
            { key: 'teamRadio', label: 'Download team radio', type: 'perType' },
            { key: 'keepFiles', label: 'Keep downloaded files', type: 'perType' },
            { key: 'teamRadioAutoplay', label: 'Auto-play team radio (mutes commentary)', type: 'bool' },
        ],
    },
    {
        id: 'notifications', label: 'Notifications',
        fields: [
            { key: 'ntfy.webhookUrl', label: 'Webhook URL (ntfy / Discord / Slack)', type: 'text' },
            { key: 'ntfy.sessionLive', label: 'Notify when a session goes live', type: 'bool' },
            { key: 'ntfy.preSession', label: 'Notify before a session', type: 'bool' },
            { key: 'ntfy.preSessionLeadMinutes', label: 'Minutes before session', type: 'num' },
            { key: 'ntfy.tokenExpiry', label: 'Notify on F1 token expiry', type: 'bool' },
            { key: 'ntfy.repeat', label: 'Repeat notifications', type: 'bool' },
            { key: 'ntfy.newTopicDetected', label: 'Notify when a session\'s Index.json lists an unrecognised topic', type: 'bool' },
        ],
    },
    {
        id: 'alerts', label: 'Alerts',
        fields: [
            { key: 'alerts.favouriteDrivers', label: 'Favourite drivers (TLAs)', type: 'csv', placeholder: 'e.g. NOR, VER' },
            { key: 'alerts.favouriteTeams', label: 'Favourite teams (short names)', type: 'csv', placeholder: 'e.g. McLaren, Ferrari' },
        ],
    },
    {
        id: 'auth', label: 'Authentication',
        fields: [
            { key: 'ds.key', label: 'Access key', type: 'password', setKey: 'ds.keySet' },
            { key: 'auth.expiryWarningHours', label: 'Token-expiry warning (hours)', type: 'num' },
            { key: 'auth.expiryCheckIntervalSeconds', label: 'Token-check interval (seconds)', type: 'num' },
        ],
    },
    {
        id: 'advanced', label: 'Advanced', advanced: true,
        fields: [
            { key: 'scheduler.scheduleRefreshIntervalSeconds', label: 'Schedule refresh interval (seconds)', type: 'num' },
            { key: 'scheduler.serverReadyGraceSeconds', label: 'Startup grace before first check (seconds)', type: 'num' },
            { key: 'scheduler.pollDefaultSeconds', label: 'Poll interval, session >2h away (seconds)', type: 'num' },
            { key: 'scheduler.pollNearSeconds', label: 'Poll interval, session 1-2h away (seconds)', type: 'num' },
            { key: 'scheduler.pollImminentSeconds', label: 'Poll interval, session <1h away (seconds)', type: 'num' },
            { key: 'scheduler.pollErrorRecoverySeconds', label: 'Retry delay after a monitor error (seconds)', type: 'num' },
            { key: 'topics.common', label: 'Subscription topics — every session type', type: 'csv', placeholder: 'e.g. Heartbeat, TimingData, TrackStatus' },
            { key: 'topics.raceOnly', label: 'Subscription topics — Race/Sprint only', type: 'csv', placeholder: 'e.g. LapCount, PitStop' },
            { key: '_port', label: 'Server port (set via instance.env, read-only)', type: 'readonly' },
        ],
    },
];

function perTypeRow(key, label, vals) {
    vals = vals || {};
    const boxes = TYPES.map((t) =>
        `<label class="set-pt"><input type="checkbox" data-key="${key}.${t}" ${vals[t] ? 'checked' : ''}><span>${cap(t)}</span></label>`
    ).join('');
    return `<div class="set-row set-pt-row"><span class="set-label">${label}</span><span class="set-pt-boxes">${boxes}</span></div>`;
}
const boolRow = (key, label, val) =>
    `<div class="set-row"><label class="set-check"><input type="checkbox" data-key="${key}" ${val ? 'checked' : ''}><span>${label}</span></label></div>`;
const textRow = (key, label, val, ph) =>
    `<div class="set-row"><label class="set-label" for="set-${key}">${label}</label><input type="text" id="set-${key}" data-key="${key}" value="${esc(val)}" placeholder="${esc(ph || '')}"></div>`;
const numRow = (key, label, val) =>
    `<div class="set-row"><label class="set-label" for="set-${key}">${label}</label><input type="number" id="set-${key}" data-key="${key}" value="${esc(val)}"></div>`;

const readonlyRow = (key, label, val) =>
    `<div class="set-row"><span class="set-label">${label}</span><input type="text" id="set-${key}" value="${esc(val)}" readonly></div>`;
const cacheDirRow = (s) =>
    `<div class="set-row">
                <span class="set-label">Cache location</span>
                <span class="set-cachedir">
                    <input type="text" id="set-cacheDir-display" value="${esc((s && s._cacheDir) || '')}" readonly>
                    <button class="set-folder-btn" id="pickCacheDir" title="Choose folder" aria-label="Choose folder">${FOLDER_SVG}</button>
                </span>
            </div>`;

function getDeep(obj, path) {
    return String(path).split('.').reduce((cur, k) => (cur == null ? undefined : cur[k]), obj);
}

function fieldRow(field, s) {
    const val = field.type === 'cacheDir' ? undefined : getDeep(s, field.key);
    switch (field.type) {
        case 'bool': return boolRow(field.key, field.label, val);
        case 'num': return numRow(field.key, field.label, val);
        case 'text': return textRow(field.key, field.label, val, field.placeholder);
        case 'csv': return textRow(field.key, field.label, (val || []).join(', '), field.placeholder);
        case 'perType': return perTypeRow(field.key, field.label, val);
        case 'cacheDir': return cacheDirRow(s);
        case 'readonly': return readonlyRow(field.key, field.label, val);
        case 'password': {

            const isSet = !!getDeep(s, field.setKey);
            const input = `<div class="set-row"><label class="set-label" for="set-${field.key}">${field.label}</label><input type="password" id="set-${field.key}" data-key="${field.key}" value="" autocomplete="new-password" placeholder="${isSet ? 'Stored, leave empty to keep' : 'Not set'}"></div>`;
            const clear = `<div class="set-row"><label class="set-check"><input type="checkbox" data-clear="${field.key}"><span>Remove the stored ${field.label.toLowerCase()}</span></label></div>`;
            return isSet ? input + clear : input;
        }
        default: return '';
    }
}

const ADVANCED_EMPTY_MSG = 'No advanced settings yet — future config work blocks will add tuning options here.';

function sectionHtml(section, s) {
    const fields = section.fields || [];
    const rows = fields.length
        ? fields.map((f) => fieldRow(f, s)).join('')
        : (section.advanced ? `<div class="set-row set-empty">${ADVANCED_EMPTY_MSG}</div>` : '');
    if (section.advanced) {
        return `<details class="set-section set-advanced"><summary>${section.label}</summary>${rows}</details>`;
    }
    return `<div class="set-section"><h4>${section.label}</h4>${rows}</div>`;
}

function buildSectionsHtml(schema, s) {
    s = s || {};
    return (schema || []).map((section) => sectionHtml(section, s)).join('');
}

function csvKeysFromSchema(schema) {
    const out = new Set();
    (schema || []).forEach((section) => (section.fields || []).forEach((f) => {
        if (f.type === 'csv') out.add(f.key);
    }));
    return out;
}
const CSV_KEYS = csvKeysFromSchema(SETTINGS_SCHEMA);

function setDeep(obj, path, val) {
    const parts = path.split('.');
    let cur = obj;
    for (let i = 0; i < parts.length - 1; i++) {
        cur[parts[i]] = cur[parts[i]] || {};
        cur = cur[parts[i]];
    }
    cur[parts[parts.length - 1]] = val;
}

function collect(root) {
    const out = {};
    root.querySelectorAll('[data-key]').forEach((el) => {
        const key = el.dataset.key;
        let val;
        if (el.type === 'checkbox') val = el.checked;
        else if (el.type === 'number') val = el.value === '' ? null : Number(el.value);
        else if (CSV_KEYS.has(key)) val = el.value.split(',').map((x) => x.trim()).filter(Boolean);
        else val = el.value;
        if (val !== null) setDeep(out, key, val);
    });
    root.querySelectorAll('[data-clear]').forEach((el) => {
        const key = el.dataset.clear;
        if (key && el.checked && !getDeep(out, key)) setDeep(out, key, null);
    });
    return out;
}

(function () {
    if (typeof window === 'undefined') return;

    const API = '/api/v1/settings';
    let current = null;

    function toClientSettings(full) {
        const out = {};
        if (!full || typeof full !== 'object') return out;
        if ('teamRadioAutoplay' in full) out.teamRadioAutoplay = full.teamRadioAutoplay;
        const alerts = {};
        const src = full.alerts;
        if (src && typeof src === 'object') {
            if (Array.isArray(src.favouriteDrivers)) alerts.favouriteDrivers = src.favouriteDrivers.slice();
            if (Array.isArray(src.favouriteTeams)) alerts.favouriteTeams = src.favouriteTeams.slice();
        }
        if (Object.keys(alerts).length) out.alerts = alerts;
        const metrics = full.metrics;
        if (metrics && typeof metrics === 'object' && 'clientBeacon' in metrics) {
            out.metrics = { clientBeacon: metrics.clientBeacon };
        }
        if (full.ds && typeof full.ds.url === 'string') out.ds = { url: full.ds.url };
        return out;
    }

    function beaconEnabled() {
        const m = F1Unleashed.settings && F1Unleashed.settings.metrics;
        return !(m && m.clientBeacon === false);
    }

    function applyMetrics(on) {
        const m = F1Unleashed.metrics;
        if (!m) return;
        const fn = on ? m.start : m.stop;
        if (typeof fn === 'function') fn.call(m);
    }

    async function load() {
        try {
            const r = await fetch(API);
            if (!r.ok) throw new Error(r.status);
            current = await r.json();
        } catch (e) {
        }
        F1Unleashed.settings = toClientSettings(current);
        F1Unleashed.log.verbose('Settings applied');
        return current;
    }

    function ensureModal() {
        const m = F1Unleashed.ui.ensureModal({
            id: 'settingsModal',
            className: 'settings-modal',
            html:
            `<div class="settings-dialog">
                <div class="settings-head"><h3>Settings</h3><button class="settings-close" aria-label="Close">&times;</button></div>
                <div class="settings-body" id="settingsBody"></div>
                <div class="settings-foot">
                    <span class="settings-msg" id="settingsMsg"></span>
                    <button class="settings-btn settings-cancel">Cancel</button>
                    <button class="settings-btn settings-save">Save</button>
                </div>
            </div>`,
            closeSelectors: ['.settings-close', '.settings-cancel'],
            close,
        });
        if (m) m.querySelector('.settings-save').addEventListener('click', save);
    }

    async function open() {
        ensureModal();
        const s = await load();
        document.getElementById('settingsBody').innerHTML = buildSectionsHtml(SETTINGS_SCHEMA, s || {});
        document.getElementById('settingsMsg').textContent = '';
        document.getElementById('settingsModal').classList.remove('hidden');
    }
    function close() {
        const m = document.getElementById('settingsModal');
        if (m) m.classList.add('hidden');
    }
    function restartMessage(keys) {
        if (!keys || !keys.length) return '';
        const fields = SETTINGS_SCHEMA.flatMap((section) => section.fields || []);
        const names = keys.map((key) => (fields.find((f) => f.key === key) || { label: key }).label);
        return `Saved. Restart required for: ${names.join(', ')}`;
    }

    function showRestartModal(text) {
        const created = F1Unleashed.ui.ensureModal({
            id: 'restartModal',
            className: 'settings-modal',
            html:
            `<div class="settings-dialog restart-dialog" role="alertdialog" aria-modal="true" aria-label="Restart required">
                <div class="settings-body"><p class="restart-msg"></p></div>
                <div class="settings-foot">
                    <button class="settings-btn restart-ok">Ok</button>
                </div>
            </div>`,
            closeSelectors: [],
            close: () => {},
        });
        if (created) created.querySelector('.restart-ok').addEventListener('click', acknowledgeRestart);
        const m = document.getElementById('restartModal');
        m.querySelector('.restart-msg').textContent = text;
        document.getElementById('settingsModal').setAttribute('inert', '');
        m.classList.remove('hidden');
        m.querySelector('.restart-ok').focus();
    }
    function acknowledgeRestart() {
        document.getElementById('restartModal').classList.add('hidden');
        document.getElementById('settingsModal').removeAttribute('inert');
        close();
    }

    async function save() {
        const updates = collect(document.getElementById('settingsBody'));
        const msg = document.getElementById('settingsMsg');
        msg.textContent = 'Saving…';
        try {
            const r = await fetch(API, {
                method: 'PUT',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(updates),
            });
            if (!r.ok) throw new Error(r.status);
            current = await r.json();
            const wasEnabled = beaconEnabled();
            F1Unleashed.settings = toClientSettings(current);
            F1Unleashed.log.verbose('Settings applied');
            if (beaconEnabled() !== wasEnabled) applyMetrics(beaconEnabled());
            const warning = restartMessage(current._restartRequired);
            msg.textContent = warning ? '' : 'Saved.';
            if (warning) showRestartModal(warning);
            else setTimeout(close, 600);
        } catch (e) {
            msg.textContent = 'Save failed.';
        }
    }

    async function pickCacheDir() {
        const msg = document.getElementById('settingsMsg');
        let path;
        try {
            path = (await (await fetch('/api/v1/settings/pick-folder', { method: 'POST' })).json()).path;
        } catch (e) { path = ''; }
        if (!path) return;
        const move = window.confirm('Move existing cached files to the new location?');
        msg.textContent = move ? 'Moving cache…' : 'Saving…';
        try {
            const r = await fetch('/api/v1/settings/cache-location', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ path, move }),
            });
            if (!r.ok) throw new Error(r.status);
            const d = await r.json();
            const disp = document.getElementById('set-cacheDir-display');
            if (disp) disp.value = d.cacheDir;
            msg.textContent = '';
            window.alert('Cache location updated. Please restart F1 Unleashed for the change to take effect.');
        } catch (e) {
            msg.textContent = 'Cache change failed.';
        }
    }

    F1Unleashed.ui.openSettings = open;
    document.addEventListener('click', (e) => {
        if (e.target.closest('.open-settings')) { e.preventDefault(); open(); return; }
        if (e.target.closest('#pickCacheDir')) { e.preventDefault(); pickCacheDir(); }
    });

    function _favs(key) {
        const a = (F1Unleashed.settings && F1Unleashed.settings.alerts) || {};
        return (a[key] || []).map((s) => String(s).trim().toLowerCase()).filter(Boolean);
    }
    F1Unleashed.ui.isFavouriteDriver = (tla) =>
        !!tla && _favs('favouriteDrivers').includes(String(tla).trim().toLowerCase());
    F1Unleashed.ui.isFavouriteTeam = (name) => {
        if (!name) return false;
        const n = String(name).trim().toLowerCase();
        return _favs('favouriteTeams').some((f) => n.includes(f) || f.includes(n));
    };

    load().then(() => applyMetrics(beaconEnabled()));
})();
