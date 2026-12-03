/*
 * tests/js/test_search_core.js — Vitest unit tests for
 * static/js/search_core.js (SNOW-618, extended by SNOW-697).
 *
 * The map's search box had no coverage of any kind: matching, accent
 * folding, resort-name folding and result ordering all lived inside
 * ``map.js``'s main IIFE, which cannot be imported under jsdom. SNOW-618
 * extracted them; these are the tests that extraction was for.
 *
 * SNOW-697 gave resorts their own rows again and replaced region-id
 * ordering with match-quality ranking, so the assertions about both have
 * been rewritten rather than added to — the old ones described behaviour
 * that is deliberately gone.
 *
 * ``search_core.js`` is a browser IIFE with no exports — importing it for
 * side effects publishes ``self.pwaSearchCore``.
 */

import { describe, expect, it } from 'vitest';

import '../../static/js/search_core.js';

const core = self.pwaSearchCore;

/**
 * Build a full index from `[props, resorts]` pairs, as `map.js` does.
 *
 * @param {Array<[object, string[]]>} pairs
 * @returns {Array<object>}
 */
function buildIndex(pairs) {
  return pairs.flatMap(([props, resorts]) => core.buildEntries(props, resorts));
}

const INDEX = buildIndex([
  [{ regionID: 'CH-4115', name: 'Martigny / Verbier', subregion_name: 'Lower Valais' }, ['Verbier', 'La Fouly']],
  [{ regionID: 'CH-2101', name: 'Évolène', subregion_name: 'Central Valais' }, ['Évolène']],
  [{ regionID: 'AT-07-01', name: 'Arlberg', subregion_name: '' }, ['St. Anton']],
  [{ regionID: 'IT-32-BZ-01', name: 'Graubünden Border', subregion_name: '' }, []],
  [{ regionID: 'FR-73-01', name: 'Chablais', subregion_name: '' }, ['Avoriaz']],
]);

/** @param {Array<object>} rows @returns {string[]} */
const primaries = (rows) => rows.map((r) => r.primary);

describe('normalise', () => {
  it('folds punctuation so a query need not type it', () => {
    expect(core.normalise('St. Anton')).toBe(core.normalise('St Anton'));
    expect(core.normalise("Val d'Isère")).toBe('val disere');
    expect(core.normalise('Val d’Isère')).toBe('val disere');
    expect(core.normalise('Saint-Gervais')).toBe('saint gervais');
    expect(core.normalise('Selva / Wolkenstein')).toBe('selva wolkenstein');
  });

  it('folds case and accents so an unaccented query still matches', () => {
    // What an Alpine map's visitors actually type.
    expect(core.normalise('Évolène')).toBe('evolene');
    expect(core.normalise('Graubünden')).toBe('graubunden');
    expect(core.normalise('MARTIGNY')).toBe('martigny');
  });

  it('leaves an unaccented string alone', () => {
    expect(core.normalise('arlberg')).toBe('arlberg');
  });

  it('tolerates null and undefined', () => {
    expect(core.normalise(null)).toBe('');
    expect(core.normalise(undefined)).toBe('');
  });
});

describe('buildRegionEntry', () => {
  it('labels the row with the region name and its L2 parent', () => {
    const entry = core.buildRegionEntry({
      regionID: 'CH-4115',
      name: 'Martigny / Verbier',
      subregion_name: 'Lower Valais',
    });

    expect(entry.type).toBe('region');
    expect(entry.primary).toBe('Martigny / Verbier');
    expect(entry.secondary).toBe('Lower Valais');
    expect(entry.regionID).toBe('CH-4115');
  });

  it('makes the region id and the L2 name searchable', () => {
    const entry = core.buildRegionEntry({
      regionID: 'CH-4115',
      name: 'Martigny / Verbier',
      subregion_name: 'Lower Valais',
    });

    // The hyphen reads as a space, as it does in a query ("CH-4115").
    expect(entry.searchable).toContain(core.normalise('CH-4115'));
    expect(entry.searchable).toContain('lower valais');
  });

  it('does not fold resort names in — the resort has its own row now', () => {
    // SNOW-697: folding as well would return two rows for one query that
    // both select the same region.
    const entry = core.buildRegionEntry({ regionID: 'CH-4115', name: 'Martigny / Verbier' });
    expect(entry.searchable).not.toContain('la fouly');
  });

  it('falls back to the id when the region has no name', () => {
    expect(core.buildRegionEntry({ regionID: 'CH-4115' }).primary).toBe('CH-4115');
  });

  it('returns null for props with no region id', () => {
    // A row with nothing to select is worse than no row.
    expect(core.buildRegionEntry({ name: 'Nowhere' })).toBeNull();
    expect(core.buildRegionEntry(null)).toBeNull();
  });
});

describe('buildUnindexedResortEntries', () => {
  const feature = (name, regionId, regionName) => ({
    properties: { name, region_id: regionId, region_name: regionName },
  });

  it('gives a row to each resort in a region not indexed yet, under its region name', () => {
    const rows = core.buildUnindexedResortEntries(
      [feature('Méribel', 'FR-10', 'Vanoise'), feature('Val Thorens', 'FR-10', 'Vanoise')],
      new Set(),
    );

    expect(Object.keys(rows)).toEqual(['FR-10']);
    expect(primaries(rows['FR-10'])).toEqual(['Méribel', 'Val Thorens']);
    expect(rows['FR-10'].every((e) => e.type === 'resort' && e.secondary === 'Vanoise')).toBe(true);
  });

  it('leaves out the resorts of a region already indexed', () => {
    const rows = core.buildUnindexedResortEntries(
      [feature('Verbier', 'CH-4115', 'Martigny / Verbier'), feature('Tignes', 'FR-06', 'Haute-Tarentaise')],
      new Set(['CH-4115']),
    );

    expect(Object.keys(rows)).toEqual(['FR-06']);
  });

  it('finds St. Anton typed without its full stop', () => {
    const rows = core.buildUnindexedResortEntries([feature('St. Anton', 'AT-07-07', 'Lechtaler Alpen West')], new Set());
    expect(primaries(core.runSearch(rows['AT-07-07'], 'St Anton'))).toEqual(['St. Anton']);
  });

  it('makes a row search finds without the accent', () => {
    const rows = core.buildUnindexedResortEntries([feature('Méribel', 'FR-10', 'Vanoise')], new Set());
    const results = core.runSearch(rows['FR-10'], 'meribel');

    expect(primaries(results)).toEqual(['Méribel']);
  });

  it('falls back to the region id, and skips a feature with no name or region', () => {
    const rows = core.buildUnindexedResortEntries(
      [feature('Söll', 'AT-07-17-02', ''), feature('', 'IT-23', 'Aosta'), { properties: { name: 'Nowhere' } }, null],
      new Set(),
    );

    expect(Object.keys(rows)).toEqual(['AT-07-17-02']);
    expect(rows['AT-07-17-02'][0].secondary).toBe('AT-07-17-02');
  });
});

describe('buildResortEntries', () => {
  const props = { regionID: 'CH-4115', name: 'Martigny / Verbier' };

  it('gives each resort its own row, labelled with its parent region', () => {
    const entries = core.buildResortEntries(props, ['Verbier', 'La Fouly']);

    expect(primaries(entries)).toEqual(['Verbier', 'La Fouly']);
    expect(entries.every((e) => e.type === 'resort')).toBe(true);
    expect(entries.every((e) => e.secondary === 'Martigny / Verbier')).toBe(true);
  });

  it('points every resort row at its parent region, not at itself', () => {
    // The row is a better label for the same destination, not a new one.
    const entries = core.buildResortEntries(props, ['Verbier']);
    expect(entries[0].regionID).toBe('CH-4115');
  });

  it('keeps a resort whose name is its region name', () => {
    // A resort row opens the resort, not the region (SNOW-1161), so
    // "Zermatt" in "Zermatt" is a second place, not a duplicate row.
    const entries = core.buildResortEntries({ regionID: 'CH-4222', name: 'Zermatt' }, ['Zermatt']);
    expect(entries).toHaveLength(1);
    expect(entries[0]).toMatchObject({ type: 'resort', primary: 'Zermatt', secondary: 'Zermatt' });
  });

  it('tolerates a region with no resorts, and blank names', () => {
    expect(core.buildResortEntries(props, [])).toEqual([]);
    expect(core.buildResortEntries(props)).toEqual([]);
    expect(core.buildResortEntries(props, ['', null])).toEqual([]);
  });

  it('returns nothing for props with no region id', () => {
    expect(core.buildResortEntries({ name: 'Nowhere' }, ['Somewhere'])).toEqual([]);
  });
});

describe('buildEntries', () => {
  it('returns the region row first, then one per resort', () => {
    const entries = core.buildEntries(
      { regionID: 'CH-4115', name: 'Martigny / Verbier', subregion_name: 'Lower Valais' },
      ['Verbier', 'La Fouly'],
    );

    expect(primaries(entries)).toEqual(['Martigny / Verbier', 'Verbier', 'La Fouly']);
  });

  it('returns nothing at all when the region has no id', () => {
    expect(core.buildEntries({ name: 'Nowhere' }, ['Somewhere'])).toEqual([]);
  });
});

describe('runSearch', () => {
  it('matches a region by name, and lists its resorts under it', () => {
    // The resort rows carry their parent's name in `searchable`, so a
    // region query answers "what is in here?" as well as "where is it?" —
    // and the score bands keep the region itself on top.
    expect(primaries(core.runSearch(INDEX, 'arlberg'))).toEqual(['Arlberg', 'St. Anton']);
  });

  it('returns the resort itself as a row', () => {
    // SNOW-697, and the whole point of it: before, this query returned the
    // parent region and never showed the word it matched on.
    const rows = core.runSearch(INDEX, 'la fouly');
    expect(rows).toHaveLength(1);
    expect(rows[0].primary).toBe('La Fouly');
    expect(rows[0].type).toBe('resort');
    expect(rows[0].secondary).toBe('Martigny / Verbier');
  });

  it('still selects the parent region from a resort row', () => {
    expect(core.runSearch(INDEX, 'st. anton')[0].regionID).toBe('AT-07-01');
  });

  it('matches a region by its EAWS id', () => {
    // The region leads; its same-named resort follows, matched on the
    // parent id it carries in `searchable`.
    const rows = core.runSearch(INDEX, 'CH-2101');
    expect(rows.map((r) => [r.type, r.primary])).toEqual([
      ['region', 'Évolène'],
      ['resort', 'Évolène'],
    ]);
  });

  it('matches a region by its parent sub-region name', () => {
    expect(primaries(core.runSearch(INDEX, 'lower valais'))).toEqual(['Martigny / Verbier']);
  });

  it('matches an accented name typed without accents', () => {
    // Region and same-named resort both match (Zermatt in Zermatt).
    expect(primaries(core.runSearch(INDEX, 'evolene'))).toEqual(['Évolène', 'Évolène']);
    expect(primaries(core.runSearch(INDEX, 'graubunden'))).toEqual(['Graubünden Border']);
  });

  it('ranks a name-prefix match above a mid-name one', () => {
    // The three score bands in one query. "Verbier" the resort starts with
    // it (0); "Martigny / Verbier" the region merely contains it (1); "La
    // Fouly" matched only through its parent's name, which is not on the
    // row (2) — so the resort you asked for, then its region, then that
    // region's other resorts.
    expect(primaries(core.runSearch(INDEX, 'verbier'))).toEqual([
      'Verbier',
      'Martigny / Verbier',
      'La Fouly',
    ]);
  });

  it('lists a resort over every region whose name matches (Hugo, 3 Dec)', () => {
    // "Mer" on the phone opened on Mercantour and four Italian regions
    // containing "meridionale", with Méribel last. A resort leads whatever
    // the regions score, so long as it matched on its own name.
    const index = buildIndex([
      [{ regionID: 'FR-23', name: 'Mercantour' }, []],
      [{ regionID: 'IT-32-TN-02', name: 'Adamello meridionale' }, []],
      [{ regionID: 'IT-32-BZ-04', name: 'Alpi dello Stubai meridionali' }, []],
      [{ regionID: 'FR-10', name: 'Vanoise' }, ['Méribel', 'Courchevel']],
    ]);
    const results = core.runSearch(index, 'Mer');
    expect(primaries(results)).toEqual([
      'Méribel',
      'Mercantour',
      'Adamello meridionale',
      'Alpi dello Stubai meridionali',
    ]);
    expect(core.groupResults(results).map((g) => g.type)).toEqual(['resort', 'region']);
  });

  it('still opens on a region named by the query, over resorts matched through it', () => {
    // A resort found only by its parent's name is not a name match, so it
    // does not jump the region the reader typed.
    const index = buildIndex([[{ regionID: 'FR-10', name: 'Vanoise' }, ['Méribel']]]);
    expect(core.runSearch(index, 'vanoise').map((r) => r.type)).toEqual(['region', 'resort']);
  });

  it('ranks rows matched on an invisible field last', () => {
    // A query hitting only the L2 name or the parent's name cannot be seen
    // in the row, so it sorts below anything matched on the row's own name.
    const index = buildIndex([
      [{ regionID: 'CH-1000', name: 'Valais Ridge', subregion_name: '' }, []],
      [{ regionID: 'CH-2000', name: 'Somewhere', subregion_name: 'Lower Valais' }, []],
    ]);

    expect(primaries(core.runSearch(index, 'valais'))).toEqual(['Valais Ridge', 'Somewhere']);
  });

  it('breaks ties by name, then region id — never by insertion order', () => {
    // Determinism is what makes the list safe to aim arrow keys at.
    const index = buildIndex([
      [{ regionID: 'CH-9000', name: 'Alpha Ridge' }, []],
      [{ regionID: 'CH-1000', name: 'Alpha Ridge' }, []],
      [{ regionID: 'AT-5000', name: 'Alpha Basin' }, []],
    ]);
    const rows = core.runSearch(index, 'alpha');

    expect(primaries(rows)).toEqual(['Alpha Basin', 'Alpha Ridge', 'Alpha Ridge']);
    expect(rows.map((r) => r.regionID)).toEqual(['AT-5000', 'CH-1000', 'CH-9000']);
  });

  it('is a pure function of the query — same input, same order', () => {
    expect(core.runSearch(INDEX, 'v')).toEqual(core.runSearch(INDEX, 'v'));
  });

  it('caps the result list', () => {
    const many = buildIndex(
      Array.from({ length: 20 }, (_, i) => [
        { regionID: `CH-${1000 + i}`, name: `Region ${i}` },
        [],
      ]),
    );

    expect(core.runSearch(many, 'region')).toHaveLength(core.MAX_RESULTS);
    expect(core.runSearch(many, 'region', 3)).toHaveLength(3);
  });

  it('shows an exact resort match that region-id ordering would have buried', () => {
    // The concrete failure that retired SNOW-188's sort: eight regions all
    // matching "val", sorting ahead of the resort actually named "Val".
    const index = buildIndex([
      ...Array.from({ length: 8 }, (_, i) => [
        { regionID: `AT-07-${10 + i}`, name: `Valley ${i}` },
        [],
      ]),
      [{ regionID: 'CH-4115', name: 'Martigny' }, ['Val']],
    ]);

    expect(primaries(core.runSearch(index, 'val'))[0]).toBe('Val');
  });

  it('returns nothing for a blank or whitespace-only query', () => {
    // An empty box must not read as "no matches" — it has not been asked
    // anything yet.
    expect(core.runSearch(INDEX, '')).toEqual([]);
    expect(core.runSearch(INDEX, '   ')).toEqual([]);
  });

  it('returns nothing for a query that matches nothing', () => {
    expect(core.runSearch(INDEX, 'zermatt')).toEqual([]);
  });

  it('tolerates an empty or missing index, and malformed entries', () => {
    expect(core.runSearch([], 'anything')).toEqual([]);
    expect(core.runSearch(null, 'anything')).toEqual([]);
    expect(core.runSearch([null, {}, { searchable: 'x' }], 'x')).toEqual([]);
  });
});

describe('groupResults (SNOW-1173)', () => {
  const { groupResults } = self.pwaSearchCore;
  const row = (type, primary) => ({
    type, primary, secondary: '', primaryKey: primary.toLowerCase(), regionID: 'CH-4115', searchable: '',
  });

  it('leads with the kind that holds the best-ranked row', () => {
    const groups = groupResults([
      row('resort', 'Verbier'),
      row('region', 'Martigny-Verbier'),
      row('resort', 'Nendaz'),
    ]);
    expect(groups.map((g) => g.type)).toEqual(['resort', 'region']);
    expect(groups[0].items.map((r) => r.primary)).toEqual(['Verbier', 'Nendaz']);
    expect(groups[1].items.map((r) => r.primary)).toEqual(['Martigny-Verbier']);
  });

  it('puts regions first when a region ranks first', () => {
    const groups = groupResults([row('region', 'Haut Val de Bagnes'), row('resort', 'Bruson')]);
    expect(groups.map((g) => g.type)).toEqual(['region', 'resort']);
  });

  it('returns no group for a kind with no rows, and nothing for no rows', () => {
    expect(groupResults([row('region', 'Zermatt')]).map((g) => g.type)).toEqual(['region']);
    expect(groupResults([])).toEqual([]);
  });
});

describe('buildPinnedResortEntries', () => {
  const ADELBODEN = {
    resort_slug: 'adelboden', resort_name: 'Adelboden',
    resort_region_id: 'CH-1226', resort_region_name: 'Adelboden',
  };
  const WENGEN = {
    resort_slug: 'wengen', resort_name: 'Wengen',
    resort_region_id: 'CH-1233', resort_region_name: 'Lauterbrunnen',
  };
  const PIN = { resort_slug: null, resort_name: null, resort_region_id: null, resort_region_name: null };

  it('builds a resort row carrying the slug it opens', () => {
    const [row] = core.buildPinnedResortEntries([WENGEN]);
    expect(row).toMatchObject({
      type: 'resort', primary: 'Wengen', secondary: 'Lauterbrunnen',
      regionID: 'CH-1233', slug: 'wengen',
    });
  });

  it('keeps a resort named like its region, which the index skips', () => {
    expect(core.buildPinnedResortEntries([ADELBODEN]).map((r) => r.primary)).toEqual(['Adelboden']);
  });

  it('ignores a plain dropped pin', () => {
    expect(core.buildPinnedResortEntries([PIN, WENGEN]).map((r) => r.slug)).toEqual(['wengen']);
  });

  it('sorts by name and lists a resort once', () => {
    const rows = core.buildPinnedResortEntries([WENGEN, ADELBODEN, WENGEN]);
    expect(rows.map((r) => r.slug)).toEqual(['adelboden', 'wengen']);
  });

  it('falls back to the region id when the region has no name', () => {
    const [row] = core.buildPinnedResortEntries([{ ...WENGEN, resort_region_name: null }]);
    expect(row.secondary).toBe('CH-1233');
  });

  it('is empty for no feed', () => {
    expect(core.buildPinnedResortEntries(null)).toEqual([]);
  });
});

describe('buildPinEntries (SNOW-1264)', () => {
  const pin = (over) => ({
    uuid: 'u1', name: 'Col de Mille', created_at: '2026-10-01T10:00:00+00:00',
    resort_slug: null, region_id: 'CH-4115', region_name: 'Martigny-Verbier', ...over,
  });

  it('builds a pin row carrying the uuid it opens', () => {
    const [row] = core.buildPinEntries([pin()], 'Unnamed pin');
    expect(row).toMatchObject({
      type: 'pin', primary: 'Col de Mille', secondary: 'Martigny-Verbier',
      regionID: 'CH-4115', uuid: 'u1',
    });
  });

  it('labels an unnamed pin and leaves it nothing to match on', () => {
    const [row] = core.buildPinEntries([pin({ name: '' })], 'Unnamed pin');
    expect(row.primary).toBe('Unnamed pin');
    expect(row.primaryKey).toBe('');
    expect(row.searchable).toBe('');
  });

  it('ignores a resort favourite and a pin not yet saved', () => {
    const rows = core.buildPinEntries(
      [pin({ resort_slug: 'verbier' }), pin({ uuid: null }), pin({ uuid: 'u2' })],
      'Unnamed pin',
    );
    expect(rows.map((r) => r.uuid)).toEqual(['u2']);
  });

  it('lists named pins by name, then unnamed ones newest first', () => {
    const rows = core.buildPinEntries([
      pin({ uuid: 'old', name: '', created_at: '2026-01-01T00:00:00+00:00' }),
      pin({ uuid: 'z', name: 'Zinal hut' }),
      pin({ uuid: 'new', name: '', created_at: '2026-10-01T00:00:00+00:00' }),
      pin({ uuid: 'a', name: 'Arolla car park' }),
    ], 'Unnamed pin');
    expect(rows.map((r) => r.uuid)).toEqual(['a', 'z', 'new', 'old']);
  });

  it('is found by its name, accents folded, and not by its region', () => {
    const index = core.buildPinEntries([pin({ name: 'Évolène bus stop' })], 'Unnamed pin');
    expect(core.runSearch(index, 'evol').map((r) => r.uuid)).toEqual(['u1']);
    expect(core.runSearch(index, 'martigny')).toEqual([]);
  });

  it('is never found by typing when unnamed, even by its label', () => {
    const index = core.buildPinEntries([pin({ name: '' })], 'Unnamed pin');
    expect(core.runSearch(index, 'unnamed')).toEqual([]);
  });

  it('ranks over a region and groups as its own kind', () => {
    const index = buildIndex([[{ regionID: 'CH-4115', name: 'Verbier' }, []]])
      .concat(core.buildPinEntries([pin({ name: 'Verbier chalet' })], 'Unnamed pin'));
    const results = core.runSearch(index, 'verbier');
    expect(results.map((r) => r.type)).toEqual(['pin', 'region']);
    expect(core.groupResults(results).map((g) => g.type)).toEqual(['pin', 'region']);
  });

  it('is empty for no feed', () => {
    expect(core.buildPinEntries(null, 'Unnamed pin')).toEqual([]);
  });
});

describe('buildSummitEntries (SNOW-1294)', () => {
  const STRINGS = {
    summit: 'Summit',
    hut: 'Hut',
    altitude: '%(value)s m',
    'tours-one': '1 SAC tour',
    'tours-other': '%(count)s SAC tours',
  };
  /** @param {object} [over] */
  const summit = (over = {}) => ({
    key: 'piz-bernina-4049',
    name: 'Piz Bernina',
    altitude_m: 4049,
    kind: 'summit',
    lon: 9.908,
    lat: 46.382,
    tours: 4,
    ...over,
  });

  it('builds a summit row carrying its key and place', () => {
    const [row] = core.buildSummitEntries([summit()], STRINGS, 'en');
    expect(row).toEqual({
      type: 'summit',
      primary: 'Piz Bernina',
      secondary: 'Summit · 4,049 m · 4 SAC tours',
      primaryKey: 'piz bernina',
      regionID: '',
      searchable: 'piz bernina',
      key: 'piz-bernina-4049',
      hut: false,
      lon: 9.908,
      lat: 46.382,
    });
  });

  it('says hut for a hut, and one tour in the singular', () => {
    const [row] = core.buildSummitEntries(
      [summit({ name: 'Chamonna Tuoi CAS', kind: 'hut', altitude_m: 2250, tours: 1 })],
      STRINGS,
      'en',
    );
    expect(row.hut).toBe(true);
    expect(row.secondary).toBe('Hut · 2,250 m · 1 SAC tour');
  });

  it('leaves out an altitude or tour count it does not have', () => {
    const [row] = core.buildSummitEntries([summit({ altitude_m: null, tours: 0 })], STRINGS, 'en');
    expect(row.secondary).toBe('Summit');
  });

  it('drops a row with no key, name or place', () => {
    expect(core.buildSummitEntries([
      summit({ key: '' }),
      summit({ name: '' }),
      summit({ lon: undefined }),
      null,
    ], STRINGS, 'en')).toEqual([]);
  });

  it('is found by a partial name, accents folded', () => {
    const index = core.buildSummitEntries([
      summit(),
      summit({ key: 'piz-palu-3901', name: 'Piz Palü', altitude_m: 3901 }),
    ], STRINGS, 'en');
    expect(core.runSearch(index, 'piz bern').map((r) => r.key)).toEqual(['piz-bernina-4049']);
    expect(core.runSearch(index, 'piz palu').map((r) => r.key)).toEqual(['piz-palu-3901']);
  });

  it('ranks under a resort and over every region that matches by name', () => {
    const index = buildIndex([
      [{ regionID: 'CH-5123', name: 'Bernina' }, ['Bernina Diavolezza']],
      [{ regionID: 'CH-5124', name: 'Upper Engadine Bernina' }, []],
    ]).concat(core.buildSummitEntries([summit({ name: 'Bernina' })], STRINGS, 'en'));
    const results = core.runSearch(index, 'bernina');
    expect(results.map((r) => r.type)).toEqual(['resort', 'summit', 'region', 'region']);
    expect(core.groupResults(results).map((g) => g.type)).toEqual(['resort', 'summit', 'region']);
  });

  it('is empty for no feed', () => {
    expect(core.buildSummitEntries(null, STRINGS, 'en')).toEqual([]);
  });
});

describe('buildPlaceEntries (SNOW-1608)', () => {
  /** @param {object} [over] */
  const place = (over = {}) => ({
    short_id: 'Ab3dE_fGh1J',
    name: 'Bruson',
    lat: 46.06,
    lon: 7.22,
    region_id: 'CH-4115',
    country: 'CH',
    ...over,
  });

  it('builds a place row carrying its short id and point', () => {
    const [row] = core.buildPlaceEntries([place()], 'Village');
    expect(row).toEqual({
      type: 'place',
      primary: 'Bruson',
      secondary: 'Village',
      primaryKey: 'bruson',
      regionID: 'CH-4115',
      searchable: 'bruson',
      shortId: 'Ab3dE_fGh1J',
      lon: 7.22,
      lat: 46.06,
    });
  });

  it('drops a row with no id, name or point', () => {
    expect(core.buildPlaceEntries([
      place({ short_id: '' }),
      place({ name: '' }),
      place({ lat: undefined }),
      null,
    ], 'Village')).toEqual([]);
    expect(core.buildPlaceEntries(undefined, 'Village')).toEqual([]);
  });

  it('matches an accented name typed without accents', () => {
    const rows = core.buildPlaceEntries([place({ name: 'Grächen' })], 'Village');
    expect(primaries(core.runSearch(rows, 'grachen'))).toEqual(['Grächen']);
  });

  it('matches on the name only, never the region', () => {
    const rows = core.buildPlaceEntries([place()], 'Village');
    expect(core.runSearch(rows, 'CH-4115')).toEqual([]);
  });

  it('ranks a place under a resort of the same name, in its own group', () => {
    const resorts = core.buildEntries({ regionID: 'CH-4115', name: 'Lower Valais' }, ['Bruson']);
    const rows = resorts.concat(core.buildPlaceEntries([place()], 'Village'));
    const found = core.runSearch(rows, 'bruson');
    expect(found.map((r) => r.type)).toEqual(['resort', 'place']);
    expect(core.groupResults(found).map((g) => g.type)).toEqual(['resort', 'place']);
  });

  it('finds a place by an alternate name (SNOW-1609)', () => {
    const rows = core.buildPlaceEntries(
      [place({ name: 'St. Anton', alt: ['Sankt Anton am Arlberg'] })],
      'Village',
    );
    expect(primaries(core.runSearch(rows, 'Sankt Anton am Arlberg'))).toEqual(['St. Anton']);
    expect(rows[0].primaryKey).toBe('st anton');
    expect(rows[0].searchable).toBe('st anton sankt anton am arlberg');
  });

  it('still ranks by the primary name over an alternate match', () => {
    const rows = core.buildPlaceEntries([
      place({ short_id: 'a', name: 'Arlberg Hof', alt: [] }),
      place({ short_id: 'b', name: 'St. Anton', alt: ['Sankt Anton am Arlberg'] }),
    ], 'Village');
    expect(primaries(core.runSearch(rows, 'arlberg'))).toEqual(['Arlberg Hof', 'St. Anton']);
  });

  it('ignores an alt member that is not a list of names', () => {
    const [row] = core.buildPlaceEntries([place({ alt: 'Brusong' })], 'Village');
    expect(row.searchable).toBe('bruson');
    const [other] = core.buildPlaceEntries([place({ alt: ['', 3, 'Brusong'] })], 'Village');
    expect(other.searchable).toBe('bruson brusong');
  });

  it('ranks a place over a summit of the same name', () => {
    const summits = core.buildSummitEntries(
      [{ key: 'bruson-2000', name: 'Bruson', lon: 7.2, lat: 46.1, kind: 'summit' }],
      { summit: 'Summit', hut: 'Hut', altitude: '%(value)s m', 'tours-one': '', 'tours-other': '' },
    );
    const rows = summits.concat(core.buildPlaceEntries([place()], 'Village'));
    expect(core.runSearch(rows, 'bruson').map((r) => r.type)).toEqual(['place', 'summit']);
  });
});
