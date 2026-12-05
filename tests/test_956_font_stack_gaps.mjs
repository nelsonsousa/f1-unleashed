import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync, statSync, existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join, extname, relative } from 'node:path';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const cssDir = join(root, 'static', 'css');
const fontsDir = join(root, 'static', 'fonts');

function walk(dir, out = []) {
    for (const name of readdirSync(dir)) {
        const p = join(dir, name);
        if (statSync(p).isDirectory()) walk(p, out);
        else if (extname(p) === '.css') out.push(p);
    }
    return out;
}

const fontsCss = readFileSync(join(cssDir, 'fonts.css'), 'utf8');

test('every font-weight in the stylesheets is one of the two weight variables (only @font-face may carry numbers)', () => {
    const offenders = [];
    for (const f of walk(cssDir)) {
        const text = readFileSync(f, 'utf8').replace(/@font-face\s*\{[^}]*\}/g, '');
        text.split('\n').forEach((line, i) => {
            const m = line.match(/(?<![-\w])font-weight\s*:\s*([^;}]*)/);
            if (m && !/^var\(--fw-(normal|bold)\)$/.test(m[1].trim())) offenders.push(relative(root, f) + ':' + (i + 1) + '  ' + line.trim());
        });
    }
    assert.deepEqual(offenders, []);
});

test('the two weights are the shipped ones: normal 300 and bold 500, and every @font-face weight is covered by a file', () => {
    assert.match(fontsCss, /--fw-normal\s*:\s*300\s*;/);
    assert.match(fontsCss, /--fw-bold\s*:\s*500\s*;/);
    const faces = fontsCss.match(/@font-face\s*\{[^}]*\}/g);
    const sans = faces.filter((b) => /Fira Sans/.test(b)).map((b) => b.match(/font-weight:\s*(\d+)/)[1]).sort();
    assert.deepEqual(sans, ['300', '500']);
    const mono = faces.find((b) => /Fira Code/.test(b)).match(/font-weight:\s*(\d+)\s+(\d+)/);
    assert.ok(Number(mono[1]) <= 300 && Number(mono[2]) >= 500, 'the Fira Code range must contain both 300 and 500');
});

test('the font files are real woff2 containers, not placeholders or HTML error pages', () => {
    for (const name of ['FiraSans-Light.woff2', 'FiraSans-Medium.woff2', 'FiraCode-VF.woff2']) {
        const bytes = readFileSync(join(fontsDir, name));
        assert.equal(bytes.subarray(0, 4).toString('latin1'), 'wOF2', name);
        assert.ok(bytes.length > 50_000, name + ' is suspiciously small: ' + bytes.length);
    }
});

test('both licence texts ship with the fonts (SIL Open Font License 1.1)', () => {
    for (const name of ['OFL-FiraSans.txt', 'OFL-FiraCode.txt']) {
        const p = join(fontsDir, name);
        assert.ok(existsSync(p), name);
        assert.match(readFileSync(p, 'utf8'), /SIL OPEN FONT LICENSE Version 1\.1/i, name);
    }
});

test('body text uses the normal weight in the three stylesheets that set it (base, home, help)', () => {
    for (const f of ['base.css', 'home.css', 'help.css']) {
        const css = readFileSync(join(cssDir, f), 'utf8');
        assert.match(css, /body\s*\{[^}]*font-weight:\s*var\(--fw-normal\)/, f);
    }
});

test('the stylesheet that defines the families is linked before the page stylesheets in every template', () => {
    const shared = readFileSync(join(root, 'templates', 'document.html'), 'utf8');
    const fontsAt = shared.search(/css\/fonts\.css/);
    assert.ok(fontsAt >= 0, 'document.html does not link fonts.css');
    assert.ok(fontsAt < shared.indexOf('{% block head_assets %}'), 'fonts.css must precede the page stylesheets');
    assert.doesNotMatch(shared, /css\/(base|home|help)\.css/);
    for (const t of ['base.html', 'index.html', 'help.html']) {
        const html = readFileSync(join(root, 'templates', t), 'utf8');
        assert.match(html, /\{% extends "document\.html" %\}/, t);
        assert.ok(html.indexOf('{% block head_assets %}') < html.search(/css\/(base|home|help)\.css/), t);
    }
});
