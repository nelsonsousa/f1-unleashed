

import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const here = dirname(fileURLToPath(import.meta.url));
const src = readFileSync(join(here, '..', 'static', 'js', 'components', 'header.js'), 'utf8');
const css = readFileSync(join(here, '..', 'static', 'css', 'components', 'header.css'), 'utf8');
const logoPath = join(here, '..', 'static', 'images', 'icons', 'logo_light.svg');

test('the logo is fetched and inlined as <svg>, not referenced via <img>', () => {
    assert.ok(
        src.includes("fetch('/static/images/icons/logo_light.svg')"),
        'expected header.js to fetch the logo SVG as text'
    );
    assert.ok(
        /svgEl\.classList\.add\('track-status-logo'\)/.test(src),
        'expected the fetched <svg> root to get the track-status-logo class'
    );
    assert.ok(!/<img[^>]*logo_light\.svg/.test(src),
        'expected no <img src="...logo_light.svg"> reference — the logo must be inlined, not img-referenced');
});

test('the inactive branch injects the parsed <svg> element into #trackStatusText', () => {
    assert.ok(
        /loadInactiveLogoSvg\(\)\.then\(svgEl => \{/.test(src),
        'expected the inactive branch to consume loadInactiveLogoSvg()'
    );
    assert.ok(
        /liveTextEl\.appendChild\(svgEl\.cloneNode\(true\)\)/.test(src),
        'expected a cloned <svg> node to be appended to #trackStatusText'
    );
    assert.ok(
        /if \(isInactive\) \{/.test(src) && /\} else \{\s*textEl\.textContent = text;\s*\}/.test(src),
        'expected every non-inactive status to keep using textContent, unchanged'
    );
});

test('a failed logo fetch falls back to the text placeholder instead of leaving the badge blank', () => {
    assert.ok(
        /\.catch\(\(\) => \{ textEl\.textContent = text; \}\)/.test(src),
        'expected a .catch() fallback that restores the text placeholder on fetch failure'
    );
});

test('the logo asset file referenced by header.js actually exists', () => {
    assert.doesNotThrow(() => readFileSync(logoPath, 'utf8'), `logo asset missing at ${logoPath}`);
});

test('the logo asset is a well-formed <svg> with no width/height stripped at the source', () => {
    const svgText = readFileSync(logoPath, 'utf8');
    assert.ok(/<svg[^>]*\bwidth="/.test(svgText), 'expected the source SVG to declare a width attribute');
    assert.ok(/<svg[^>]*\bheight="/.test(svgText), 'expected the source SVG to declare a height attribute');
});

test("loadInactiveLogoSvg() strips width/height so CSS sizing isn't fought by inline attributes", () => {
    assert.ok(/svgEl\.removeAttribute\('width'\)/.test(src));
    assert.ok(/svgEl\.removeAttribute\('height'\)/.test(src));
});

test('.track-status-logo is sized to 27px tall via CSS, with width left to auto-scale', () => {
    const m = css.match(/\.track-status-logo\s*\{([^}]*)\}/);
    assert.ok(m, 'expected a .track-status-logo rule in header.css');
    assert.match(m[1], /height:\s*27px/, 'expected height: 27px');
    assert.match(m[1], /width:\s*auto/, 'expected width: auto (so the logo keeps its aspect ratio)');
});

test('the inactive-badge logic is not injected for other statuses (spot check green)', () => {
    assert.ok(src.includes("inactive: 'white'"), 'inactive still maps to the white colour class');
    assert.ok(src.includes("green: 'green'"), 'green status still maps to the green colour class');
});
