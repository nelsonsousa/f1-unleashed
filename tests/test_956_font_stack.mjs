import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync, existsSync, statSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join, resolve, extname, relative } from 'node:path';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const SCAN_EXT = new Set(['.css', '.js', '.html']);
const FONTS_CSS = join(root, 'static', 'css', 'fonts.css');

function walk(dir, out = []) {
    for (const name of readdirSync(dir)) {
        const p = join(dir, name);
        if (statSync(p).isDirectory()) walk(p, out);
        else if (SCAN_EXT.has(extname(p))) out.push(p);
    }
    return out;
}

const files = [...walk(join(root, 'static')), ...walk(join(root, 'templates'))];

function stripFontFaceAndRootDefs(css) {
    return css
        .replace(/@font-face\s*\{[^}]*\}/g, '')
        .replace(/--font-(sans|mono)\s*:[^;]*;/g, '');
}

test('no font-family literal outside the two variables and @font-face', () => {
    const offenders = [];
    for (const f of files) {
        let text = readFileSync(f, 'utf8');
        if (f === FONTS_CSS) text = stripFontFaceAndRootDefs(text);
        text.split('\n').forEach((line, i) => {
            const rel = relative(root, f) + ':' + (i + 1);
            const fam = line.match(/(?<![-\w])font-family\s*:\s*([^;}]*)/);
            if (fam) {
                const v = fam[1].trim();
                if (v !== 'var(--font-sans)' && v !== 'var(--font-mono)' && v !== 'inherit') offenders.push(rel + '  ' + line.trim());
            }
            if (/--label-font-family/.test(line)) offenders.push(rel + '  ' + line.trim());
            if (/(?<![-\w])font\s*:\s*[^;]*\b(monospace|sans-serif|serif)\b/.test(line)) offenders.push(rel + '  ' + line.trim());
            if (/\.font\s*=\s*['"`][^'"`]*(Monaco|Consolas|monospace|sans-serif|Arial)/.test(line)) offenders.push(rel + '  ' + line.trim());
        });
    }
    assert.deepEqual(offenders, [], 'font literals remain:\n' + offenders.join('\n'));
});

test('fonts.css defines both families and the weight variables once', () => {
    const css = readFileSync(FONTS_CSS, 'utf8');
    for (const v of ['--font-sans', '--font-mono', '--fw-normal', '--fw-bold']) {
        assert.equal(css.split(new RegExp(v + '\\s*:')).length - 1, 1, v + ' must be defined exactly once');
    }
});

test('every @font-face url() points to an existing file and no external URL is used', () => {
    const css = readFileSync(FONTS_CSS, 'utf8');
    const blocks = css.match(/@font-face\s*\{[^}]*\}/g) || [];
    assert.ok(blocks.length >= 3, 'expected at least 3 @font-face blocks');
    for (const b of blocks) {
        const urls = [...b.matchAll(/url\(\s*['"]?([^'")]+)['"]?\s*\)/g)].map(m => m[1]);
        assert.ok(urls.length > 0, 'block without url(): ' + b);
        for (const u of urls) {
            assert.ok(!/^[a-z]+:\/\//i.test(u) && !u.startsWith('//'), 'external font url: ' + u);
            const target = resolve(dirname(FONTS_CSS), u);
            assert.ok(existsSync(target) && statSync(target).size > 1000, 'missing font file: ' + u);
        }
    }
});

test('every page template loads fonts.css', () => {
    assert.match(readFileSync(join(root, 'templates', 'document.html'), 'utf8'), /css\/fonts\.css/);
    for (const t of ['base.html', 'index.html', 'help.html']) {
        assert.match(readFileSync(join(root, 'templates', t), 'utf8'), /\{% extends "document\.html" %\}/, t);
    }
});
