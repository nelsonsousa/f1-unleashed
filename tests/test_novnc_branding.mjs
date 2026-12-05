import { test } from 'node:test';
import assert from 'node:assert/strict';
import { loadComponent } from './helpers/f1_globals.mjs';

function load() {
    const document = { addEventListener() {}, getElementById: () => null };
    const window = {};
    const m = loadComponent('static/js/home.js', { document, fetch: async () => ({}), window });
    m.ns = window.F1Unleashed;
    return m;
}

const docWith = (...classes) => ({ documentElement: { classList: { contains: (c) => classes.includes(c) } } });

test('chrome css hides the branding and extras but keeps the control bar and the clipboard button', () => {
    const css = load().vncChromeCss();
    const hidden = css.split('}').filter(r => /display:\s*none\s*!important/.test(r)).join('}');
    for (const sel of ['#noVNC_status', '.noVNC_logo', '#noVNC_transition', '#noVNC_settings_button', '#noVNC_power_button',
        '#noVNC_disconnect_button', '#noVNC_toggle_extra_keys_button', '#noVNC_mobile_buttons']) {
        assert.ok(hidden.includes(sel), sel);
    }
    for (const sel of ['#noVNC_control_bar_anchor', '#noVNC_control_bar_handle', '#noVNC_clipboard_button', '#noVNC_clipboard']) {
        assert.ok(!hidden.includes(sel), 'must stay visible: ' + sel);
    }
    assert.match(css, /background[^;]*#0a0a0a/);
});

test('splash markup carries app name, spinner and one line of text', () => {
    const html = load().vncSplashHtml('Connecting to F1...');
    assert.match(html, /F1 Unleashed/);
    assert.match(html, /vnc-splash-spinner/);
    assert.match(html, /Connecting to F1\.\.\./);
});

test('splash markup escapes its message', () => {
    const html = load().vncSplashHtml('<b>x</b>');
    assert.doesNotMatch(html, /<b>/);
});

test('connected check reads the documentElement class', () => {
    const m = load();
    assert.equal(m.vncIsConnected(docWith('noVNC_connected')), true);
    assert.equal(m.vncIsConnected(docWith('noVNC_connecting')), false);
    assert.equal(m.vncIsConnected({}), false);
    assert.equal(m.vncIsConnected(null), false);
});

test('helpers are exposed on the home namespace', () => {
    const m = load();
    for (const n of ['vncChromeCss', 'vncSplashHtml', 'vncIsConnected']) assert.equal(typeof m.ns.home[n], 'function', n);
});
