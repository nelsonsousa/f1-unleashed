import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const here = dirname(fileURLToPath(import.meta.url));
const CSS = readFileSync(join(here, '..', 'static', 'css', 'components', 'tiles', 'track_map.css'), 'utf8');

test('mini-map outline width variable is 3px (2x the previous 1.5px)', () => {
    assert.match(CSS, /--mini-edge-px: 3px;/);
});

test('mini-map outline stroke is driven by --tm-edge-w', () => {
    assert.match(CSS, /\.track-outline \{[^}]*stroke-width: var\(--tm-edge-w,/);
});
