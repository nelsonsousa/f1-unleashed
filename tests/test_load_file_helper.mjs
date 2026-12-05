import { test } from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdtempSync, readdirSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { loadFile } from './helpers/load_file.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, '..');
const SAMPLE = 'tests/fixtures/js/sample.js';
const sampleAbs = join(root, SAMPLE);
const sampleUrl = pathToFileURL(sampleAbs).href;
const helperUrl = pathToFileURL(join(here, 'helpers', 'load_file.mjs')).href;

function lineOf(source, offset) {
    return source.slice(0, offset).split('\n').length;
}

function v8CoverageOf(script) {
    const dir = mkdtempSync(join(tmpdir(), 'v8cov-'));
    try {
        const run = spawnSync(process.execPath, ['--input-type=module', '-e', script], {
            env: { ...process.env, NODE_V8_COVERAGE: dir }, encoding: 'utf8',
        });
        assert.equal(run.status, 0, run.stderr);
        const entries = [];
        for (const f of readdirSync(dir)) {
            entries.push(...JSON.parse(readFileSync(join(dir, f), 'utf8')).result);
        }
        return entries;
    } finally {
        rmSync(dir, { recursive: true, force: true });
    }
}

test('loadFile exposes top-level functions and consts of the real file', () => {
    const m = loadFile(SAMPLE, { injected: 7 });
    assert.equal(m.LIMIT, 3);
    assert.equal(m.used(5), 'big');
    assert.equal(m.used(1), 'small');
    assert.equal(m.readInjected(), 7);
});

test('loadFile exposes a setter for let but not for const', () => {
    const m = loadFile(SAMPLE);
    m.used(1);
    assert.equal(m.counter, 1);
    m.counter = 10;
    m.used(1);
    assert.equal(m.counter, 11);
    assert.throws(() => { 'use strict'; m.LIMIT = 9; }, TypeError);
    assert.equal(m.LIMIT, 3);
});

test('loadFile with expose false returns undefined', () => {
    assert.equal(loadFile(SAMPLE, {}, { expose: false }), undefined);
});

test('V8 coverage is attributed to the real file URL with correct line numbers', () => {
    const script = `
        import { loadFile } from ${JSON.stringify(helperUrl)};
        const m = loadFile(${JSON.stringify(SAMPLE)});
        m.used(5);
    `;
    const entries = v8CoverageOf(script);
    const entry = entries.find((e) => e.url === sampleUrl);
    assert.ok(entry, 'a coverage entry exists for the real file URL');
    const source = readFileSync(sampleAbs, 'utf8');
    const byName = Object.fromEntries(entry.functions.map((f) => [f.functionName, f]));
    const used = byName.used.ranges[0];
    const unused = byName.unused.ranges[0];
    assert.equal(lineOf(source, used.startOffset), 3);
    assert.ok(used.count >= 1);
    assert.equal(lineOf(source, unused.startOffset), 10);
    assert.equal(unused.count, 0);
});

test('no coverage entry is produced for an anonymous script', () => {
    const script = `
        import { loadFile } from ${JSON.stringify(helperUrl)};
        loadFile(${JSON.stringify(SAMPLE)});
    `;
    const entries = v8CoverageOf(script);
    const anonymous = entries.filter((e) => e.url === '' && e.functions.some((f) => f.functionName === 'used'));
    assert.deepEqual(anonymous, []);
});

test('an error thrown by the file reports the file URL and the real line', () => {
    let caught;
    try {
        loadFile('tests/fixtures/js/throws.js');
    } catch (e) {
        caught = e;
    }
    assert.ok(caught instanceof Error);
    assert.equal(caught.message, 'boom from fixture');
    assert.ok(caught.stack.includes(`${pathToFileURL(join(root, 'tests/fixtures/js/throws.js')).href}:4:`), caught.stack);
});

test('a syntax error in the file throws a SyntaxError naming the file', () => {
    let caught;
    try {
        loadFile('tests/fixtures/js/syntax_error.js');
    } catch (e) {
        caught = e;
    }
    assert.ok(caught instanceof SyntaxError);
    assert.ok(caught.stack.includes('syntax_error.js'), caught.stack);
});

test('a missing file throws ENOENT', () => {
    assert.throws(() => loadFile('tests/fixtures/js/does_not_exist.js'), { code: 'ENOENT' });
});

test('globals passed in are the free variables, others are not leaked from the test realm', () => {
    const m = loadFile(SAMPLE, { injected: 'x' });
    assert.equal(m.readInjected(), 'x');
    const bare = loadFile(SAMPLE);
    assert.throws(() => bare.readInjected(), ReferenceError);
});

test('timers default to inert so a loaded file cannot keep the process alive', () => {
    const m = loadFile(SAMPLE);
    assert.equal(m.readTimer(), 'function:0');
});

test('a caller supplied timer overrides the inert default', () => {
    const calls = [];
    const m = loadFile(SAMPLE, { setInterval: (fn, ms) => { calls.push(ms); return 42; } });
    assert.equal(m.readTimer(), 'function:42');
    assert.deepEqual(calls, [1000]);
});

test('repeated loads of the same file are independent and never clash on const or let', () => {
    const a = loadFile(SAMPLE);
    const b = loadFile(SAMPLE);
    a.used(1);
    a.used(1);
    b.used(1);
    assert.equal(a.counter, 2);
    assert.equal(b.counter, 1);
    assert.notEqual(a.used, b.used);
});

test('objects built by the loaded file share the test realm so deepStrictEqual works', () => {
    const a = loadFile(SAMPLE);
    assert.ok(Object.getPrototypeOf(a) === Object.prototype);
});
