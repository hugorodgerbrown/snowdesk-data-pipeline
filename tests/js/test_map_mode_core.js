/*
 * tests/js/test_map_mode_core.js — the Conditions switch's pure rules
 * (SNOW-1394, SNOW-1421, SNOW-1586). Conditions on is `dated`, off is
 * `terrain`.
 *
 * What is pinned:
 *   - the table: bulletins, their grouping, problem terrain, weather and
 *     (SNOW-1586) the field observations are Conditions' own, held while it
 *     is off; Terrain has nothing of its own, so Steep terrain, SAC's tours
 *     and summits, the rest zones, the region tiers and the reader's data
 *     draw as their switches say either way;
 *   - the URL and storage round trip, an unknown value read as Dated, a
 *     link's ?mode= winning over the device's last mode;
 *   - a mode change keeps ?d= and every other parameter, and a date write
 *     keeps ?mode=terrain;
 *   - SUPPRESSION, NEVER PREFERENCE: with every overlay on and off,
 *     Conditions off, a Steep-terrain toggle there and back on leaves every
 *     preference as it was, and only what is drawn moved;
 *   - problem terrain draws with Steep terrain on (SNOW-1586).
 */

import { describe, expect, it } from 'vitest';

import '../../static/js/map_mode_core.js';

const core = window.pwaMapModeCore;
const { DATED, TERRAIN } = core.MODES;

const DATED_ONLY = [
  'bulletins', 'l3', 'problem_terrain', 'weather', 'community_reports',
  // SNOW-1742: the reader's recordings, on the date row's day.
  'your_season',
];
// The map is always the terrain (SNOW-1586): these draw as their switches
// say, Conditions on or off. The region tiers are fixed (a region exists
// beyond the day's bulletin).
const SHARED = [
  'terrain_filter', 'ski_tours', 'ski_summits', 'rest_zones',
  'l1', 'l2', 'l4', 'routes', 'favourites', 'downloads',
];

describe('the per-mode table', () => {
  it('lists Conditions\' own layers, and none for Terrain', () => {
    expect([...core.ONLY_IN[DATED]]).toEqual(DATED_ONLY);
    expect([...core.ONLY_IN[TERRAIN]]).toEqual([]);
    expect(Object.isFrozen(core.ONLY_IN[TERRAIN])).toBe(true);
  });

  it.each(DATED_ONLY)('%s is Conditions\' own: held with it off, drawn with it on', (key) => {
    expect(core.modeOf(key)).toBe(DATED);
    expect(core.isSuppressed(key, TERRAIN)).toBe(true);
    expect(core.isSuppressed(key, DATED)).toBe(false);
  });

  it.each(SHARED)('%s is the terrain\'s, and Conditions never holds it', (key) => {
    expect(core.modeOf(key)).toBeNull();
    expect(core.isSuppressed(key, DATED)).toBe(false);
    expect(core.isSuppressed(key, TERRAIN)).toBe(false);
  });

  it('holds Conditions\' own while it is off, and nothing while it is on', () => {
    expect([...core.suppressedIn(DATED)]).toEqual([]);
    expect([...core.suppressedIn(TERRAIN)]).toEqual(DATED_ONLY);
    // An unknown mode reads as Conditions on.
    expect([...core.suppressedIn('bogus')]).toEqual([]);
  });
});

describe('reading the mode', () => {
  it('reads terrain, and anything else as dated', () => {
    expect(core.parseMode('terrain')).toBe(TERRAIN);
    for (const value of ['dated', 'TERRAIN', '', null, undefined, 'now', 1]) {
      expect(core.parseMode(value)).toBe(DATED);
    }
  });

  it("takes a link's ?mode= over the device's last mode", () => {
    expect(core.readMode('?mode=terrain', 'dated')).toBe(TERRAIN);
    expect(core.readMode('?mode=dated', 'terrain')).toBe(DATED);
    expect(core.readMode('?mode=bogus', 'terrain')).toBe(DATED);
  });

  it("takes the device's last mode on a bare URL", () => {
    expect(core.readMode('', 'terrain')).toBe(TERRAIN);
    expect(core.readMode('?d=2026-02-10', 'terrain')).toBe(TERRAIN);
    expect(core.readMode('', null)).toBe(DATED);
  });

  it('is dated when forced, whatever the link or the device says (SNOW-1754)', () => {
    expect(core.readMode('?mode=terrain', 'dated', true)).toBe(DATED);
    expect(core.readMode('', 'terrain', true)).toBe(DATED);
    expect(core.readMode('', 'terrain', false)).toBe(TERRAIN);
  });

  it('round-trips through the URL', () => {
    expect(core.readMode(core.withMode('?d=2026-02-10', TERRAIN), null)).toBe(TERRAIN);
    expect(core.readMode(core.withMode('?d=2026-02-10&mode=terrain', DATED), null)).toBe(DATED);
  });
});

describe('writing the URL', () => {
  it('keeps ?d= and every other parameter through a mode change', () => {
    expect(core.withMode('?d=2026-02-10&panel=routes', TERRAIN)).toBe(
      '?d=2026-02-10&panel=routes&mode=terrain',
    );
    expect(core.withMode('?d=2026-02-10&mode=terrain&panel=routes', DATED)).toBe(
      '?d=2026-02-10&panel=routes',
    );
  });

  it('spells Dated by leaving the parameter out', () => {
    expect(core.withMode('?mode=terrain', DATED)).toBe('');
    expect(core.withMode('', DATED)).toBe('');
  });

  it('keeps ?mode=terrain through a date write', () => {
    expect(core.withDate('?d=2026-02-10&mode=terrain', '2026-02-11')).toBe(
      '?d=2026-02-11&mode=terrain',
    );
  });

  it('keeps ?view=3d with the mode in Terrain (SNOW-1449)', () => {
    expect(core.withDate('?d=2026-02-10&mode=terrain&view=3d', '2026-02-11')).toBe(
      '?d=2026-02-11&mode=terrain&view=3d',
    );
  });

  it('keeps ?view=3d in Conditions too (SNOW-1452), and drops any value but 3d', () => {
    expect(core.withDate('?d=2026-02-10&view=3d', '2026-02-11')).toBe('?d=2026-02-11&view=3d');
    expect(core.withDate('?mode=terrain&view=tilted', '2026-02-11')).toBe(
      '?d=2026-02-11&mode=terrain',
    );
    expect(core.withDate('?d=2026-02-10&view=tilted', '2026-02-11')).toBe('?d=2026-02-11');
  });

  it("writes ?d= alone in Dated, as the date write always has", () => {
    expect(core.withDate('?d=2026-02-10', '2026-02-11')).toBe('?d=2026-02-11');
    expect(core.withDate('?d=2026-02-10&mode=bogus', '2026-02-11')).toBe('?d=2026-02-11');
  });
});

describe('suppression, never preference', () => {
  /**
   * What is drawn for one set of preferences in one mode. The preferences
   * are an input the function cannot write: it returns a fresh object.
   */
  const drawn = (prefs, mode) => ({
    weather: core.effective('weather', prefs.weather, mode),
    community_reports: core.effective('community_reports', prefs.community_reports, mode),
    terrain_filter: core.effective('terrain_filter', prefs.terrain_filter, mode),
    problem_terrain: core.problemTerrainShown({
      available: true,
      problemTerrain: prefs.problem_terrain,
      steepTerrain: prefs.terrain_filter,
      mode,
    }),
  });

  const COMBINATIONS = [];
  for (const weather of [true, false]) {
    for (const reports of [true, false]) {
      for (const steep of [true, false]) {
        for (const problem of [true, false]) {
          COMBINATIONS.push({
            weather, community_reports: reports, terrain_filter: steep, problem_terrain: problem,
          });
        }
      }
    }
  }

  it.each(COMBINATIONS)('Conditions off and back on keeps %o', (start) => {
    const prefs = Object.freeze({ ...start });
    const dated = drawn(prefs, DATED);

    // Conditions on: everything as the reader had it, Steep terrain and
    // problem terrain both (SNOW-1586).
    expect(dated.weather).toBe(prefs.weather);
    expect(dated.terrain_filter).toBe(prefs.terrain_filter);
    expect(dated.community_reports).toBe(prefs.community_reports);
    expect(dated.problem_terrain).toBe(prefs.problem_terrain);

    // Conditions off: its own held, the observations with them, Steep
    // terrain as the reader had it.
    const inTerrain = drawn(prefs, TERRAIN);
    expect(inTerrain.weather).toBe(false);
    expect(inTerrain.problem_terrain).toBe(false);
    expect(inTerrain.community_reports).toBe(false);
    expect(inTerrain.terrain_filter).toBe(prefs.terrain_filter);

    // Steep terrain toggled there and back changes Steep terrain alone.
    const toggled = { ...prefs, terrain_filter: !prefs.terrain_filter };
    expect(drawn(toggled, TERRAIN).terrain_filter).toBe(!prefs.terrain_filter);
    expect(drawn(toggled, DATED)).toEqual({ ...dated, terrain_filter: !prefs.terrain_filter });
    expect(toggled.problem_terrain).toBe(prefs.problem_terrain);
    const back = { ...toggled, terrain_filter: prefs.terrain_filter };

    // Back to Conditions: exactly what was drawn before, from untouched choices.
    expect(back).toEqual(start);
    expect(drawn(back, DATED)).toEqual(dated);
  });

  it('draws the sync with Steep terrain on, and never with Conditions off (SNOW-1586)', () => {
    // Problem terrain is the day's subset of steep terrain, drawn over it,
    // so Steep terrain no longer hides it (SNOW-1377's precedence).
    const shown = (steepTerrain, mode) => core.problemTerrainShown({
      available: true, problemTerrain: true, steepTerrain, mode,
    });
    expect(shown(true, DATED)).toBe(true);
    expect(shown(false, DATED)).toBe(true);
    expect(shown(true, TERRAIN)).toBe(false);
    expect(shown(false, TERRAIN)).toBe(false);
    expect(core.problemTerrainShown({
      available: false, problemTerrain: true, steepTerrain: false, mode: DATED,
    })).toBe(false);
  });
});

describe('toggled', () => {
  it('swaps the two modes', () => {
    expect(core.toggled(DATED)).toBe(TERRAIN);
    expect(core.toggled(TERRAIN)).toBe(DATED);
    expect(core.toggled('bogus')).toBe(TERRAIN);
  });
});
