import { test } from 'node:test';
import assert from 'node:assert/strict';
import { loadFile } from './helpers/load_file.mjs';

const { SETTINGS_SCHEMA, buildSectionsHtml, collect } = loadFile('static/js/settings.js');

const root = (data, clear = []) => ({
    querySelectorAll: (sel) => (sel === '[data-key]' ? data : clear),
});
const keyInput = (value) => ({ dataset: { key: 'ds.key' }, type: 'password', value });
const clearBox = (checked) => ({ dataset: { clear: 'ds.key' }, type: 'checkbox', checked });

test('the access key field is a password input that never carries a value', () => {
    const html = buildSectionsHtml(SETTINGS_SCHEMA, { ds: { key: 'leaked', keySet: true } });
    assert.match(html, /type="password" id="set-ds\.key" data-key="ds\.key" value=""/);
    assert.doesNotMatch(html, /leaked/);
    assert.match(html, /data-clear="ds\.key"/);
});

test('the remove checkbox is offered only when a key is stored', () => {
    assert.doesNotMatch(buildSectionsHtml(SETTINGS_SCHEMA, { ds: { keySet: false } }), /data-clear/);
});

test('an untouched field sends an empty string, which the server ignores', () => {
    assert.deepEqual(collect(root([keyInput('')], [clearBox(false)])), { ds: { key: '' } });
});

test('ticking remove sends null', () => {
    assert.deepEqual(collect(root([keyInput('')], [clearBox(true)])), { ds: { key: null } });
});

test('a typed key wins over the remove checkbox', () => {
    assert.deepEqual(collect(root([keyInput('typed')], [clearBox(true)])), { ds: { key: 'typed' } });
});

function footer() {
    const handlers = {};
    const children = [];
    const bar = { prepend: (el) => children.unshift(el) };
    const document = {
        getElementById: (id) => (id === 'statusFooter' ? bar : children.find((c) => c.id === id) || null),
        createElement: () => ({ setAttribute() {} }),
        querySelectorAll: () => [],
    };
    const F1Unleashed = { messageBus: { on: (topic, fn) => { handlers[topic] = fn; } }, audio: {} };
    loadFile('static/js/components/status_footer.js',
        { document, F1Unleashed, performance: { now: () => 0 } }, { expose: false });
    return { handlers, children };
}

test('a rejected key is shown once in the status footer', () => {
    const { handlers, children } = footer();
    handlers.publisherStatus({ keyRejected: true });
    handlers.publisherStatus({ keyRejected: true });
    assert.equal(children.length, 1);
    assert.equal(children[0].textContent, 'Access key rejected or missing');
});
