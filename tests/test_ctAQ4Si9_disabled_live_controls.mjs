import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { homeCtx } from './helpers/home_context.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const css = readFileSync(join(here, '..', 'static', 'css', 'home.css'), 'utf8');
const indexHtml = readFileSync(join(here, '..', 'templates', 'index.html'), 'utf8');

function cssDeclarations(selectorFragment) {
    const rules = [...css.matchAll(/([^{}]+)\{([^{}]*)\}/g)]
        .filter((m) => m[1].includes(selectorFragment));
    return rules.map((m) => m[2]).join(';');
}

test('schedule card: a Watch live button without a link exposes its reason accessibly', () => {
    const liveActionHtml = homeCtx().liveActionHtml;
    const html = liveActionHtml(null);
    assert.match(html, /aria-disabled="true"/);
    const describedBy = html.match(/aria-describedby="([^"]+)"/);
    assert.ok(describedBy, html);
    const reason = html.match(new RegExp(`id="${describedBy[1]}"[^>]*>([^<]+)<`));
    assert.ok(reason && reason[1].trim().length > 0, `visible reason text for ${describedBy[1]} in ${html}`);
    assert.match(reason[1], /calendar/i);
    assert.ok(!/href=/.test(html), 'no link on the unavailable control');
    assert.ok(!/—/.test(html), 'no em dash in user-facing text');
});

test('schedule card: a Watch live button with a link is an ordinary enabled link', () => {
    const liveActionHtml = homeCtx().liveActionHtml;
    const html = liveActionHtml('/practice?year=2026&event=2026-09-06_Monza&session=Practice1&mode=live');
    assert.match(html, /<a class="ses-btn live" href="\/practice\?year=2026/);
    assert.ok(!/aria-disabled/.test(html), html);
});

test('schedule card: the unavailable Watch live control has no pulse and no pointer cursor in CSS', () => {
    const declarations = cssDeclarations('.session-card .ses-btn.live[aria-disabled="true"]');
    assert.match(declarations, /animation:\s*none/);
    assert.match(declarations, /cursor:\s*not-allowed/);
});

function bannerHarness() {
    const elements = {};
    const stubEl = () => {
        const classes = new Set();
        return {
            textContent: '',
            classes,
            classList: {
                add: (c) => classes.add(c),
                remove: (c) => classes.delete(c),
                contains: (c) => classes.has(c),
            },
        };
    };
    const get = (id) => (elements[id] ??= stubEl());
    const document = { getElementById: get, querySelector: () => stubEl() };
    const urls = {};
    const ctx = homeCtx({ document });
    ctx.bindTimingWindow = (id, url) => { urls[id] = url; };
    ctx.countdownInterval = null;
    return { run: ctx.showLiveSession, urls, get };
}

const LIVE = { event_name: 'X Grand Prix', session_name: 'Race', page: 'race', location: 'Monza' };

test('home banner: for an unknown event both buttons are hidden and a visible reason is shown', () => {
    const { run, urls, get } = bannerHarness();
    run({ ...LIVE, cache_key: null });
    assert.equal(urls.btnLive, undefined);
    assert.ok(get('btnLive').classes.has('hidden'));
    assert.ok(get('btnFromStart').classes.has('hidden'));
    const why = get('liveUnavailable');
    assert.ok(!why.classes.has('hidden'), 'reason visible');
    assert.match(why.textContent, /calendar/i);
    assert.ok(!/—/.test(why.textContent));
});

test('home banner: for a known event both buttons are visible and the reason is hidden', () => {
    const { run, urls, get } = bannerHarness();
    run({ ...LIVE, cache_key: '2026-09-06_Monza' });
    assert.ok(urls.btnLive && urls.btnFromStart);
    assert.ok(!get('btnLive').classes.has('hidden'));
    assert.ok(!get('btnFromStart').classes.has('hidden'));
    assert.ok(get('liveUnavailable').classes.has('hidden'));
});

test('home banner: an unknown event followed by a known one restores the buttons', () => {
    const { run, get } = bannerHarness();
    run({ ...LIVE, cache_key: null });
    run({ ...LIVE, cache_key: '2026-09-06_Monza' });
    assert.ok(!get('btnLive').classes.has('hidden'));
    assert.ok(get('liveUnavailable').classes.has('hidden'));
});

test('home page template has the banner reason element, hidden by default', () => {
    assert.match(indexHtml, /id="liveUnavailable"[^>]*class="[^"]*hidden|class="[^"]*hidden[^"]*"[^>]*id="liveUnavailable"/);
});
