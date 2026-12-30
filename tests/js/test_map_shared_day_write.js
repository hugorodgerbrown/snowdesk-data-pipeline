/*
 * tests/js/test_map_shared_day_write.js — the shared date write changes
 * ``?d=`` alone (map_shared.js).
 *
 * Every other parameter is kept, the 3D view's among them. ``?mode=`` is
 * the exception: the Conditions switch it named went with SNOW-1779, so a
 * link that still carries it loses it on the first day change.
 */

import { readFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { beforeEach, describe, expect, it } from 'vitest';

const here = path.dirname(fileURLToPath(import.meta.url));
const SOURCE = readFileSync(path.join(here, '../../static/js/map_shared.js'), 'utf8');

/** Fresh copies of map_shared.js's two date writers, in their own scope. */
const writers = () => new Function(
  `${SOURCE}\nreturn { write: writeUrlDateParam, clear: clearUrlDateParam };`,
)();

beforeEach(() => {
  history.replaceState(null, '', '/map/?d=2026-02-10&view=3d#CH-4115');
});

describe('writeUrlDateParam', () => {
  it('sets the day and keeps the view and the region', () => {
    writers().write('2026-02-11');
    expect(location.search).toBe('?d=2026-02-11&view=3d');
    expect(location.hash).toBe('#CH-4115');
  });

  it('drops the old ?mode=', () => {
    history.replaceState(null, '', '/map/?mode=terrain&view=3d');
    writers().write('2026-02-11');
    expect(location.search).toBe('?view=3d&d=2026-02-11');
  });
});

describe('clearUrlDateParam', () => {
  it('takes the day off and keeps the rest', () => {
    writers().clear();
    expect(location.search).toBe('?view=3d');
    expect(location.hash).toBe('#CH-4115');
  });

  it('leaves a bare address bare', () => {
    history.replaceState(null, '', '/map/?d=2026-02-10&mode=dated');
    writers().clear();
    expect(location.search).toBe('');
  });
});
