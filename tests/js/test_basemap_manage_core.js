/*
 * tests/js/test_basemap_manage_core.js — Vitest unit tests for
 * static/js/basemap_manage_core.js (SNOW-588).
 *
 * The pure half of the "Manage downloads" sheet: the budget arithmetic,
 * the MB conversion and its display form, and the row model the sheet
 * renders. The DOM half is covered by test_map_downloads_manager.js
 * (SNOW-649 cut the e2e suite to its ~dozen-test cap; this module's own
 * coverage lives here and in that file, not in tests/e2e/).
 *
 * Three of these assertions are load-bearing rather than incidental:
 *
 *   - ``DEFAULT_BUDGET_MB`` matches ``basemap_download_core.js``'s
 *     ``DOWNLOAD_BUDGET_MB`` (SNOW-615) — the standing 500 MB budget is
 *     declared in both, and a device that has never opened the sheet
 *     budgets on one while a device that has budgets on the other.
 *   - ``MIN_BUDGET_MB`` matches ``basemap_download_core.js``'s
 *     ``DOWNLOAD_CEILING_MB``. The two modules are separate page-scope
 *     IIFEs with no module system between them, so the constant is
 *     re-declared and this round-trip is the only thing holding them
 *     together. A budget below the per-run ceiling would let a user
 *     choose a setting under which some single downloads can never be
 *     kept — the "two limits that do not talk to each other" bug
 *     SNOW-586 exists to fix, reintroduced through the front door.
 *   - ``budgetSummary`` reports ``overBudget`` independently of its
 *     clamped ``pct``. A total over budget is exactly the state the
 *     surface must be able to say out loud, and it is the state in which
 *     the percentage has run out of room to say it.
 *   - ``manageRows`` never drops a row whose record carries no name. A
 *     download the user cannot see is the bug this ticket is fixing, so a
 *     missing name has to degrade to a listed, deletable row rather than
 *     to nothing.
 *
 * Both modules are plain IIFEs assigning a frozen global; jsdom's
 * `window` is also `self`, so importing for side effects is enough.
 */

import { describe, expect, it } from 'vitest';

import '../../static/js/basemap_download_core.js';
import '../../static/js/basemap_manage_core.js';

const core = self.pwaBasemapManageCore;
const downloadCore = self.pwaBasemapDownloadCore;

const MB = 1024 * 1024;

describe('constants', () => {
  it('pins the minimum budget to the per-run download ceiling', () => {
    // See the file header: the only link between the two re-declared
    // constants. If DOWNLOAD_CEILING_MB moves, this fails and the budget
    // floor must move with it.
    expect(core.MIN_BUDGET_MB).toBe(downloadCore.DOWNLOAD_CEILING_MB);
  });

  it("agrees with basemap_download_core.js's DOWNLOAD_BUDGET_MB default", () => {
    // SNOW-615: the same 500 MB standing budget is declared twice — here as
    // `DEFAULT_BUDGET_MB` (what the manage sheet preselects) and in
    // `basemap_download_core.js` as `DOWNLOAD_BUDGET_MB` (what
    // `basemapDownloadBudgetBytes()` falls back to when no `basemap.budgetMb`
    // row exists). A device that has never opened the sheet budgets on the
    // second; one that has, on the first. If they drift, the sheet opens
    // showing a figure the planner has never used, and the first interaction
    // silently changes the budget by writing the row.
    expect(core.DEFAULT_BUDGET_MB).toBe(downloadCore.DOWNLOAD_BUDGET_MB);
  });

  it('offers the minimum as the smallest choice and 500 as the default', () => {
    expect(core.BUDGET_CHOICES_MB[0]).toBe(core.MIN_BUDGET_MB);
    expect(core.BUDGET_CHOICES_MB).toContain(core.DEFAULT_BUDGET_MB);
    // Ascending, so a <select> can render it in order without sorting.
    const sorted = [...core.BUDGET_CHOICES_MB].sort((a, b) => a - b);
    expect([...core.BUDGET_CHOICES_MB]).toEqual(sorted);
  });

  it('uses 1024-based megabytes, matching the download core', () => {
    // Every size the user has been shown for a download is computed this
    // way (buildBlob / basemap_tiles.py). Decimal MB here would report a
    // different number for the same download.
    expect(core.BYTES_PER_MB).toBe(MB);
    expect(core.megabytesToBytes(200)).toBe(200 * MB);
  });
});

describe('megabytesToBytes', () => {
  it('converts megabytes to bytes', () => {
    expect(core.megabytesToBytes(1)).toBe(MB);
    expect(core.megabytesToBytes(0.5)).toBe(MB / 2);
  });

  it('returns 0 rather than NaN for unusable input', () => {
    // A NaN budget would make every comparison against it false, which
    // reads as "always under budget" — the silent-overrun failure mode.
    for (const bad of [undefined, null, 'abc', NaN, -5]) {
      expect(core.megabytesToBytes(bad)).toBe(0);
    }
  });
});

describe('formatMegabytes', () => {
  it('shows one decimal below 100 MB', () => {
    expect(core.formatMegabytes(12.34 * MB)).toBe('12.3 MB');
    expect(core.formatMegabytes(99.94 * MB)).toBe('99.9 MB');
  });

  it('drops the decimal at and above 100 MB', () => {
    expect(core.formatMegabytes(100 * MB)).toBe('100 MB');
    expect(core.formatMegabytes(487.6 * MB)).toBe('488 MB');
  });

  it('never renders a real download as costing nothing', () => {
    // A sub-0.1 MB area is still an area; "0.0 MB" would read as free.
    expect(core.formatMegabytes(1024)).toBe('< 0.1 MB');
    expect(core.formatMegabytes(0.09 * MB)).toBe('< 0.1 MB');
  });

  it('renders genuinely-empty and unusable sizes as 0 MB', () => {
    expect(core.formatMegabytes(0)).toBe('0 MB');
    expect(core.formatMegabytes(undefined)).toBe('0 MB');
    expect(core.formatMegabytes(NaN)).toBe('0 MB');
  });
});

describe('clampBudgetMb', () => {
  it('returns an offered choice unchanged', () => {
    for (const choice of core.BUDGET_CHOICES_MB) {
      expect(core.clampBudgetMb(choice)).toBe(choice);
    }
  });

  it('snaps an unoffered value to the nearest choice', () => {
    expect(core.clampBudgetMb(510)).toBe(500);
    expect(core.clampBudgetMb(1900)).toBe(2000);
  });

  it('snaps out-of-range values to the ends', () => {
    expect(core.clampBudgetMb(1)).toBe(core.MIN_BUDGET_MB);
    expect(core.clampBudgetMb(999999)).toBe(2000);
  });

  it('breaks a tie towards the larger choice', () => {
    // Rounding a budget DOWN unasked is the direction that silently
    // evicts downloads, so a midpoint must not do it.
    expect(core.clampBudgetMb(750)).toBe(1000);
  });

  it('falls back to the default for an unset or unusable value', () => {
    // null and '' are the trap: both coerce to a perfectly finite 0, which
    // would snap to the SMALLEST budget. An absent row must land on the
    // default, not quietly shrink the user's budget to the minimum.
    for (const bad of [undefined, null, '', 'abc', NaN]) {
      expect(core.clampBudgetMb(bad)).toBe(core.DEFAULT_BUDGET_MB);
    }
  });
});

describe('budgetSummary', () => {
  const budget = 500 * MB;

  it('sums stored bytes and reports the remainder', () => {
    const summary = core.budgetSummary(
      [{ bytes: 100 * MB }, { bytes: 150 * MB }],
      budget,
    );
    expect(summary.usedBytes).toBe(250 * MB);
    expect(summary.freeBytes).toBe(250 * MB);
    expect(summary.pct).toBe(50);
    expect(summary.overBudget).toBe(false);
    expect(summary.count).toBe(2);
  });

  it('reports an empty device as zero rather than as unknown', () => {
    const summary = core.budgetSummary([], budget);
    expect(summary.usedBytes).toBe(0);
    expect(summary.pct).toBe(0);
    expect(summary.count).toBe(0);
    expect(summary.overBudget).toBe(false);
  });

  it('says overBudget even though pct has run out of room to', () => {
    // The load-bearing case: pct is clamped so it can drive a bar's width
    // directly, so the boolean is the only thing left that can carry the
    // truth. A user who has just lowered their budget below what they
    // already hold lands here.
    const summary = core.budgetSummary([{ bytes: 900 * MB }], budget);
    expect(summary.usedBytes).toBe(900 * MB);
    expect(summary.pct).toBe(100);
    expect(summary.overBudget).toBe(true);
    expect(summary.freeBytes).toBe(0);
  });

  it('treats malformed entries as zero rather than poisoning the total', () => {
    const summary = core.budgetSummary(
      [{ bytes: 100 * MB }, { bytes: 'nonsense' }, {}, null],
      budget,
    );
    expect(summary.usedBytes).toBe(100 * MB);
    expect(Number.isNaN(summary.usedBytes)).toBe(false);
  });

  it('survives a missing or zero budget without dividing by it', () => {
    const summary = core.budgetSummary([{ bytes: 10 * MB }], 0);
    expect(summary.pct).toBe(0);
    expect(Number.isFinite(summary.pct)).toBe(true);
    expect(summary.overBudget).toBe(true);
  });

  it('tolerates a non-array record', () => {
    expect(core.budgetSummary(undefined, budget).usedBytes).toBe(0);
    expect(core.budgetSummary(null, budget).count).toBe(0);
  });
});

describe('manageRows', () => {
  // Areas as map.js's basemapDownloadedAreas() hands them over: the union
  // of the basemap.regions array and (SNOW-635) the basemap.customAreas
  // array, each already keyed by the id that names its Cache Storage
  // bucket. SNOW-635 review: `name` is always populated for a non-orphan —
  // a region's is stored; a custom area's is either a rename or the
  // numbered default `basemapDownloadedAreas()` fills in from `ordinal` —
  // so `custom-b2` here (never renamed) already carries "Custom area 2",
  // exactly as that upstream reader would hand it over.
  const areas = [
    { id: 'region-CH-2101', name: 'Aletsch', bytes: 40 * MB, savedAt: '2026-08-01T10:00:00.000Z' },
    { id: 'custom-a1', name: 'Home run', bytes: 120 * MB, savedAt: '2026-08-02T10:00:00.000Z' },
    { id: 'region-CH-2102', name: 'Gotthard', bytes: 80 * MB, savedAt: '2026-07-30T10:00:00.000Z' },
    { id: 'custom-b2', name: 'Custom area 2', bytes: 90 * MB, savedAt: '2026-08-03T10:00:00.000Z' },
  ];
  const isCustomAreaId = (id) => id === 'custom' || String(id).startsWith('custom-');
  const options = { isCustomAreaId };

  it('orders regions before custom areas, alphabetically within each (SNOW-832)', () => {
    // Replaces largest-first. The sheet groups by basemap now, so a row is
    // FOUND by its name before it is judged by its size — and a list read
    // for a name cannot be ordered by a number. Aletsch before Gotthard,
    // then Custom area 2 before Home run, and every region before every
    // custom area whatever the bytes say (custom-a1 is the biggest here).
    const rows = core.manageRows(areas, options);
    expect(rows.map((r) => r.id)).toEqual([
      'region-CH-2101',
      'region-CH-2102',
      'custom-b2',
      'custom-a1',
    ]);
  });

  it('labels a region from the name the download recorded', () => {
    const rows = core.manageRows(areas, options);
    const aletsch = rows.find((r) => r.id === 'region-CH-2101');
    expect(aletsch.label).toBe('Aletsch');
    expect(aletsch.size).toBe('40.0 MB');
    expect(aletsch.kind).toBe('region');
    expect(aletsch.renameable).toBe(false);
  });

  it("uses a renamed custom area's stored name", () => {
    // SNOW-635: the custom branch used to ALWAYS render a generic
    // "Custom area" label, because the one custom area's stored name was
    // the literal 'custom'. Now that a rename writes a REAL name, that
    // name must win — uniformly with how a region's name already does.
    const rows = core.manageRows(areas, options);
    const renamed = rows.find((r) => r.id === 'custom-a1');
    expect(renamed.kind).toBe('custom');
    expect(renamed.label).toBe('Home run');
    expect(renamed.renameable).toBe(true);
  });

  it("shows an unrenamed custom area's numbered default, read straight off name", () => {
    // The "Custom area N" text itself is built upstream, by
    // basemapDownloadedAreas() (map.js), from `ordinal` — this module
    // never sees `ordinal` at all any more, only the already-defaulted
    // `name` (see manageRows' own docstring for why the defaulting moved).
    const rows = core.manageRows(areas, options);
    const unrenamed = rows.find((r) => r.id === 'custom-b2');
    expect(unrenamed.kind).toBe('custom');
    expect(unrenamed.label).toBe('Custom area 2');
    expect(unrenamed.renameable).toBe(true);
  });

  it('identifies a custom area via the predicate, not the id shape', () => {
    // A region whose id merely LOOKS custom-ish must not be mistaken for
    // it — only what isCustomAreaId itself accepts is.
    const rows = core.manageRows(
      [{ id: 'region-custom-valley', name: 'Custom Valley', bytes: MB }],
      options,
    );
    expect(rows[0].kind).toBe('region');
    expect(rows[0].label).toBe('Custom Valley');
    expect(rows[0].renameable).toBe(false);
  });

  it('marks an orphaned custom bucket as not renameable', () => {
    // SNOW-612: an orphan has no record entry left to write a name onto,
    // and reconcileAreas never fills a default name for one either — so
    // unlike a real custom area it falls all the way back to its id.
    const rows = core.manageRows(
      [{ id: 'custom-orphan', bytes: MB, orphaned: true }],
      options,
    );
    expect(rows[0].kind).toBe('custom');
    expect(rows[0].renameable).toBe(false);
    expect(rows[0].label).toBe('custom-orphan');
  });

  it('still lists a row whose record stored no name', () => {
    // A download the user cannot see is the bug this ticket is fixing, so
    // a missing name degrades to the id rather than to nothing.
    const rows = core.manageRows([{ id: 'region-CH-9999', bytes: MB }], options);
    expect(rows).toHaveLength(1);
    expect(rows[0].label).toBe('region-CH-9999');
  });

  it('treats every area as a region when no predicate is supplied', () => {
    const rows = core.manageRows([{ id: 'custom-a1', name: 'Home run', bytes: MB }]);
    expect(rows[0].kind).toBe('region');
    expect(rows[0].renameable).toBe(false);
  });

  it('skips entries with no id, which nothing could delete', () => {
    const rows = core.manageRows([{ bytes: MB }, { id: 'custom-a1', bytes: MB }], options);
    expect(rows.map((r) => r.id)).toEqual(['custom-a1']);
  });

  it('orders identically-named areas stably across renders', () => {
    // SNOW-832: the label is the sort key, so the tie that needs breaking
    // is two areas with the SAME name — three regions all called "Verbier"
    // must not reshuffle between opens. The id breaks it.
    const same = [
      { id: 'region-b', name: 'Verbier', bytes: 3 * MB },
      { id: 'region-a', name: 'Verbier', bytes: MB },
      { id: 'region-c', name: 'Verbier', bytes: 2 * MB },
    ];
    const first = core.manageRows(same, options).map((r) => r.id);
    const second = core.manageRows([...same].reverse(), options).map((r) => r.id);
    expect(first).toEqual(second);
    expect(first).toEqual(['region-a', 'region-b', 'region-c']);
  });

  it('tolerates a non-array record', () => {
    expect(core.manageRows(undefined, options)).toEqual([]);
    expect(core.manageRows(null, options)).toEqual([]);
  });

  it("carries a record's basemapKey through to the row (SNOW-645)", () => {
    const rows = core.manageRows(
      [{ id: 'region-CH-2101', name: 'Aletsch', bytes: MB, basemapKey: 'openfreemap_liberty' }],
      options,
    );
    expect(rows[0].basemapKey).toBe('openfreemap_liberty');
  });

  it("yields '' rather than a wrong basemap for a record with none", () => {
    // A record written before SNOW-645 shipped, or an orphan — see
    // reconcileAreas below. Either way this is "unknown", never a guess.
    const rows = core.manageRows(
      [{ id: 'region-CH-2101', name: 'Aletsch', bytes: MB }],
      options,
    );
    expect(rows[0].basemapKey).toBe('');
  });
});

describe('groupRowsByPresence (SNOW-XXX — grouped by what is here)', () => {
  // SNOW-832 grouped by basemap, each group under a coloured heading with
  // its own total. The basemap moved onto the row — a dot and a word —
  // and the split became the one that changes what a row can DO: an
  // account-only row can be downloaded, an on-device row can be removed,
  // never both.
  const HERE = { id: 'region-A', onDevice: true, basemapKey: 'swisstopo_winter' };
  const HERE_2 = { id: 'custom-b', onDevice: true, basemapKey: 'openfreemap_liberty' };
  const ELSEWHERE = { id: 'region-C', onDevice: false, basemapKey: 'swisstopo_winter' };

  it('puts what is here first, and what is only on the account after', () => {
    const groups = core.groupRowsByPresence([ELSEWHERE, HERE]);

    expect(groups.map((group) => group.key)).toEqual(['device', 'account']);
    expect(groups[0].rows.map((row) => row.id)).toEqual(['region-A']);
    expect(groups[1].rows.map((row) => row.id)).toEqual(['region-C']);
  });

  it('keeps manageRows own row order inside a group, never re-sorting it', () => {
    const groups = core.groupRowsByPresence([HERE_2, HERE]);

    expect(groups[0].rows.map((row) => row.id)).toEqual(['custom-b', 'region-A']);
  });

  it('omits a group with no rows rather than rendering an empty heading', () => {
    expect(core.groupRowsByPresence([HERE, HERE_2]).map((g) => g.key)).toEqual(['device']);
    expect(core.groupRowsByPresence([ELSEWHERE]).map((g) => g.key)).toEqual(['account']);
    expect(core.groupRowsByPresence([])).toEqual([]);
  });

  it('treats a row with no onDevice flag as here', () => {
    // The pre-SNOW-749 shape, and the reading that was true then: a
    // recorded area was on the device that recorded it.
    const groups = core.groupRowsByPresence([{ id: 'region-D' }]);

    expect(groups.map((group) => group.key)).toEqual(['device']);
  });
});

describe('the shared overview map is app data, not a download', () => {
  // It is fetched once per basemap, shared by every area, never chosen and
  // never removable on its own. This panel is the user's DOWNLOADS and the
  // budget they set for them, so it does not appear here at all — neither
  // as a row nor in the total. Account settings' Reset local data summary
  // is where the app's own storage is stated and cleared.
  //
  // Two earlier passes put it here in different clothes: a row beside the
  // user's areas (which denied it their one control), and a neutral
  // "system files" segment on the budget bar (which still spent their
  // allowance on it).
  const isBaseLayerAreaId = (id) => id.indexOf('base-') === 0;
  const AREAS = [
    { id: 'base-openfreemap_liberty', basemapKey: 'openfreemap_liberty', bytes: 100 * MB },
    { id: 'region-CH-1111', name: 'Wildhorn', basemapKey: 'openfreemap_liberty', bytes: 4 * MB },
  ];

  it('is not listed among the rows', () => {
    const rows = core.manageRows(AREAS, { isBaseLayerAreaId });
    expect(rows.map((row) => row.id)).toEqual(['region-CH-1111']);
  });

  it('leaves every listed row removable', () => {
    // The flag existed to say "except that one". With that one gone, a row
    // the user cannot act on would be a new bug, not a known state.
    const rows = core.manageRows(AREAS, { isBaseLayerAreaId });
    expect(rows.every((row) => row.deletable)).toBe(true);
  });
});

describe('budgetSegments (SNOW-645 review — per-basemap budget bar)', () => {
  it('sums bytes per basemapKey rather than emitting one segment per area', () => {
    const segments = core.budgetSegments([
      { basemapKey: 'openfreemap_liberty', bytes: 10 * MB },
      { basemapKey: 'openfreemap_liberty', bytes: 5 * MB },
      { basemapKey: 'swisstopo_winter', bytes: 8 * MB },
    ]);
    expect(segments).toEqual([
      { basemapKey: 'openfreemap_liberty', bytes: 15 * MB },
      { basemapKey: 'swisstopo_winter', bytes: 8 * MB },
    ]);
  });

  it('counts the overview past the border under the Winter map (SNOW-1473)', () => {
    const segments = core.budgetSegments([
      { basemapKey: 'swisstopo_winter', bytes: 8 * MB },
      { basemapKey: 'swisstopo_winter-beyond', bytes: 19 * MB },
    ]);
    expect(segments).toEqual([{ basemapKey: 'swisstopo_winter', bytes: 27 * MB }]);
  });

  it('orders keyed segments largest first', () => {
    const segments = core.budgetSegments([
      { basemapKey: 'a', bytes: 1 * MB },
      { basemapKey: 'b', bytes: 20 * MB },
      { basemapKey: 'c', bytes: 5 * MB },
    ]);
    expect(segments.map((s) => s.basemapKey)).toEqual(['b', 'c', 'a']);
  });

  it('puts the keyless group last regardless of its size', () => {
    // A legacy (pre-SNOW-645) record or an orphaned bucket has no
    // basemapKey — that group must never jump the queue just because it
    // happens to be the biggest one on the device.
    const segments = core.budgetSegments([
      { basemapKey: '', bytes: 100 * MB },
      { basemapKey: 'openfreemap_liberty', bytes: 1 * MB },
    ]);
    expect(segments.map((s) => s.basemapKey)).toEqual(['openfreemap_liberty', '']);
  });

  it('treats a missing/null basemapKey the same as an empty string', () => {
    const segments = core.budgetSegments([
      { basemapKey: null, bytes: 4 * MB },
      { bytes: 6 * MB },
    ]);
    expect(segments).toEqual([{ basemapKey: '', bytes: 10 * MB }]);
  });

  it('drops entries with zero, negative or unusable bytes', () => {
    const segments = core.budgetSegments([
      { basemapKey: 'a', bytes: 0 },
      { basemapKey: 'b', bytes: -5 },
      { basemapKey: 'c', bytes: NaN },
      { basemapKey: 'd', bytes: 3 * MB },
    ]);
    expect(segments).toEqual([{ basemapKey: 'd', bytes: 3 * MB }]);
  });

  it('returns an empty array for nothing stored', () => {
    expect(core.budgetSegments([])).toEqual([]);
  });

  it('tolerates a non-array input', () => {
    expect(core.budgetSegments(undefined)).toEqual([]);
    expect(core.budgetSegments(null)).toEqual([]);
  });
});

describe('reconcileAreas (SNOW-612)', () => {
  const recorded = [
    { id: 'region-ch-4115', name: 'Verbier', bytes: 40 * MB, savedAt: '2026-08-01T00:00:00.000Z' },
    { id: 'custom', name: 'custom', bytes: 12 * MB, savedAt: '2026-08-02T00:00:00.000Z' },
  ];

  it('surfaces a pinned bucket with no record as an orphan', () => {
    const areas = core.reconcileAreas(recorded, ['region-ch-4115', 'custom', 'region-ch-1000'], {
      'region-ch-1000': 9 * MB,
    });

    const orphan = areas.find((a) => a.id === 'region-ch-1000');
    // This is the whole point: a run that failed partway left a bucket the
    // budget never counted and the sheet could not delete.
    expect(orphan).toBeTruthy();
    expect(orphan.orphaned).toBe(true);
    expect(orphan.bytes).toBe(9 * MB);
  });

  it('does not double-count an area present in both sources', () => {
    const areas = core.reconcileAreas(recorded, ['region-ch-4115', 'custom'], {});

    expect(areas).toHaveLength(2);
    expect(areas.map((a) => a.id)).toEqual(['region-ch-4115', 'custom']);
    // The record wins — it carries the name and timestamp a bucket id cannot.
    expect(areas[0].name).toBe('Verbier');
    expect(areas[0].bytes).toBe(40 * MB);
    expect(areas[0].orphaned).toBe(false);
  });

  it('counts an orphan toward the standing budget', () => {
    const areas = core.reconcileAreas(recorded, ['region-ch-1000'], {
      'region-ch-1000': 9 * MB,
    });
    const summary = core.budgetSummary(areas, 500 * MB);

    // 40 + 12 + 9 — the stranded bucket is what SNOW-612 makes visible to
    // the planner, so eviction can act on it.
    expect(summary.usedBytes).toBe(61 * MB);
  });

  it('lists an unmeasurable orphan at zero rather than guessing', () => {
    const areas = core.reconcileAreas([], ['region-ch-1000'], {});
    expect(areas[0].bytes).toBe(0);
    // Zero bytes, but still a row — deletable is the point.
    expect(areas[0].orphaned).toBe(true);
  });

  it('gives an orphan no savedAt, so it cannot sort as the newest download', () => {
    const areas = core.reconcileAreas(recorded, ['region-ch-1000'], { 'region-ch-1000': MB });
    const orphan = areas.find((a) => a.id === 'region-ch-1000');
    expect(orphan.savedAt).toBeUndefined();
  });

  it("carries a recorded area's basemapKey through, and gives an orphan none (SNOW-645)", () => {
    const withKey = [{ ...recorded[0], basemapKey: 'openfreemap_liberty' }];
    const areas = core.reconcileAreas(withKey, ['region-ch-4115', 'region-ch-1000'], {
      'region-ch-1000': 9 * MB,
    });

    expect(areas.find((a) => a.id === 'region-ch-4115').basemapKey).toBe(
      'openfreemap_liberty',
    );
    // No record means no known basemap either.
    expect(areas.find((a) => a.id === 'region-ch-1000').basemapKey).toBeNull();
  });

  it('renders an orphan as a deletable row carrying its bucket id', () => {
    const areas = core.reconcileAreas([], ['region-ch-1000'], { 'region-ch-1000': 3 * MB });
    const rows = core.manageRows(areas, { isCustomAreaId: (id) => id === 'custom' });

    expect(rows).toHaveLength(1);
    expect(rows[0].orphaned).toBe(true);
    // No stored name, so the id is the label — and the id is what the
    // delete button needs to name the bucket.
    expect(rows[0].id).toBe('region-ch-1000');
    expect(rows[0].label).toBe('region-ch-1000');
  });

  it('orders orphans by id for a stable render', () => {
    const first = core.reconcileAreas([], ['region-c', 'region-a', 'region-b'], {});
    const second = core.reconcileAreas([], ['region-b', 'region-c', 'region-a'], {});
    expect(first.map((a) => a.id)).toEqual(['region-a', 'region-b', 'region-c']);
    expect(first).toEqual(second);
  });

  it('degrades to the records alone when nothing is stored', () => {
    expect(core.reconcileAreas(recorded, [], {})).toHaveLength(2);
    expect(core.reconcileAreas(recorded, undefined, undefined)).toHaveLength(2);
  });

  it('tolerates a non-array record', () => {
    expect(core.reconcileAreas(undefined, ['region-x'], {})).toHaveLength(1);
    expect(core.reconcileAreas(null, null, null)).toEqual([]);
  });
});

describe('reconcileAreas with the account (SNOW-749)', () => {
  // The three-way merge: what is RECORDED here, what is in Cache Storage
  // here, and what is on the ACCOUNT. Every combination is reachable and
  // each one paints differently, so each one is asserted.
  //
  // The assertion that matters most is the LAST describe in this block:
  // with no account list, the output must be what it was before this
  // ticket. That is the anonymous path, the flag-off path and the offline
  // path — three of the four ways this function is called in production.

  const RECORD = {
    id: 'region-ch-4115',
    name: 'Verbier',
    bytes: 40 * MB,
    savedAt: '2026-08-01T00:00:00.000Z',
    basemapKey: 'openfreemap_liberty',
    regionId: 'CH-4115',
  };

  /** One account row in the server's own JSON shape (downloads/areas.json). */
  function accountRow(overrides) {
    return Object.assign(
      {
        area_id: 'region-ch-4115',
        kind: 'region',
        region_id: 'CH-4115',
        bbox: null,
        basemap_key: 'openfreemap_liberty',
        name: '',
        created_at: '2026-07-01T00:00:00.000Z',
      },
      overrides || {},
    );
  }

  const byId = (areas, id) => areas.find((area) => area.id === id);

  it('marks a recorded area synced when the account knows it', () => {
    const areas = core.reconcileAreas([RECORD], ['region-ch-4115'], {}, [accountRow()]);

    expect(areas).toHaveLength(1);
    expect(areas[0].onDevice).toBe(true);
    expect(areas[0].synced).toBe(true);
    // The record still wins for everything it carries — it has the bytes
    // and the completion time an account row does not.
    expect(areas[0].bytes).toBe(40 * MB);
    expect(areas[0].savedAt).toBe('2026-08-01T00:00:00.000Z');
  });

  it('marks a recorded area unsynced when the account does not', () => {
    // A download made before the gate opened, or one whose queued sync has
    // not drained yet. It is on the device and it works; it just is not on
    // the account.
    const areas = core.reconcileAreas([RECORD], ['region-ch-4115'], {}, []);

    expect(areas[0].onDevice).toBe(true);
    expect(areas[0].synced).toBe(false);
  });

  it('surfaces an account row this device has never downloaded', () => {
    // The whole point of the ticket: an area framed on a laptop is listed
    // on the phone.
    const areas = core.reconcileAreas([], [], {}, [
      accountRow({ area_id: 'region-ch-1000', region_id: 'CH-1000', name: 'Aletsch' }),
    ]);

    expect(areas).toHaveLength(1);
    expect(areas[0].onDevice).toBe(false);
    expect(areas[0].synced).toBe(true);
    expect(areas[0].name).toBe('Aletsch');
    expect(areas[0].regionId).toBe('CH-1000');
  });

  it('gives an account-only area no bytes, so it cannot touch the budget', () => {
    // It costs THIS device nothing, and the budget is what this device is
    // holding. A non-zero figure here would charge a user for storage they
    // are not using.
    const areas = core.reconcileAreas([RECORD], [], {}, [
      accountRow({ area_id: 'custom-elsewhere', kind: 'custom', bbox: [7, 46, 8, 47] }),
    ]);
    const summary = core.budgetSummary(areas, 500 * MB);

    expect(byId(areas, 'custom-elsewhere').bytes).toBe(0);
    expect(summary.usedBytes).toBe(40 * MB);
  });

  it('never calls an account-only area an orphan', () => {
    // An orphan is a failed download's leftovers ON THIS DEVICE, with
    // space to reclaim. An account-only area is neither of those things,
    // and the sheet offers a completely different action for each.
    const areas = core.reconcileAreas([], [], {}, [accountRow()]);

    expect(areas[0].orphaned).toBe(false);
  });

  it('carries a custom area\'s bbox, so another device can fetch it', () => {
    const areas = core.reconcileAreas([], [], {}, [
      accountRow({ area_id: 'custom-a1', kind: 'custom', bbox: [7.9, 46.4, 8.1, 46.6] }),
    ]);

    expect(areas[0].bbox).toEqual([7.9, 46.4, 8.1, 46.6]);
  });

  it('does not list an area twice when it is in all three sources', () => {
    const areas = core.reconcileAreas(
      [RECORD],
      ['region-ch-4115'],
      {},
      [accountRow()],
    );

    expect(areas.map((a) => a.id)).toEqual(['region-ch-4115']);
  });

  it('marks an orphaned bucket synced when the account knows it', () => {
    // Reachable: the sync landed, then the run failed and left no record.
    // It is still an orphan — there are stranded bytes to reclaim — but it
    // is one the account can describe.
    const areas = core.reconcileAreas([], ['region-ch-4115'], { 'region-ch-4115': MB }, [
      accountRow(),
    ]);

    expect(areas[0].orphaned).toBe(true);
    expect(areas[0].onDevice).toBe(true);
    expect(areas[0].synced).toBe(true);
  });

  it('orders records, then orphans, then account-only areas', () => {
    // Three ordered groups, each internally stable, so the sheet's own
    // sort has a deterministic input and a re-open never reshuffles.
    const areas = core.reconcileAreas([RECORD], ['region-orphan'], {}, [
      accountRow({ area_id: 'region-zz' }),
      accountRow({ area_id: 'region-aa' }),
    ]);

    expect(areas.map((a) => a.id)).toEqual([
      'region-ch-4115',
      'region-orphan',
      'region-aa',
      'region-zz',
    ]);
  });

  it('ignores an account row with no area_id', () => {
    expect(core.reconcileAreas([], [], {}, [{ name: 'nameless' }])).toEqual([]);
  });
});

describe('manageRows orders every kind it produces (SNOW-1133)', () => {
  const isCustomAreaId = (id) => id.indexOf('custom-') === 0;
  const AREAS = [
    { id: 'custom-z', name: 'Zeta', bytes: 1, type: 'custom' },
    { id: 'custom-d', name: 'Drop', bytes: 1, type: 'dropzone' },
    { id: 'region-b', name: 'Verbier', bytes: 1 },
    { id: 'region-a', name: 'Arolla', bytes: 1 },
    { id: 'custom-a', name: 'Alpha', bytes: 1, type: 'custom' },
  ];
  const order = (areas) =>
    core.manageRows(areas, { isCustomAreaId: isCustomAreaId }).map((row) => row.id);

  it('puts regions, then custom areas, then drop zones, whatever the input order', () => {
    // A drop zone had no rank, so the comparator returned NaN and the order
    // depended on how the areas were read.
    const expected = ['region-a', 'region-b', 'custom-a', 'custom-z', 'custom-d'];
    expect(order(AREAS)).toEqual(expected);
    expect(order(AREAS.slice().reverse())).toEqual(expected);
  });
});

describe('an unnamed account-only area asks for a label (SNOW-1133)', () => {
  const isCustomAreaId = (id) => id.indexOf('custom-') === 0;
  const ACCOUNT_ONLY = {
    id: 'custom-0f3c',
    bytes: 0,
    onDevice: false,
    synced: true,
    bbox: [7, 46, 8, 47],
    savedAt: '2026-10-12T08:00:00Z',
  };

  it('labels it with the caller\'s label rather than its raw id', () => {
    const rows = core.manageRows([ACCOUNT_ONLY], {
      isCustomAreaId: isCustomAreaId,
      unnamedLabel: (area) => 'Area saved ' + area.savedAt.slice(0, 10),
    });
    expect(rows[0].label).toBe('Area saved 2026-10-12');
  });

  it('keeps a stored name, and never asks for one on this device', () => {
    const unnamedLabel = () => 'should not be used';
    const rows = core.manageRows(
      [
        { ...ACCOUNT_ONLY, name: 'Ridge' },
        { id: 'custom-here', name: 'Custom area 3', bytes: 5, onDevice: true, bbox: [7, 46, 8, 47] },
      ],
      { isCustomAreaId: isCustomAreaId, unnamedLabel: unnamedLabel },
    );
    expect(rows.map((row) => row.label).sort()).toEqual(['Custom area 3', 'Ridge']);
  });

  it('falls back to the id without a label function', () => {
    const rows = core.manageRows([ACCOUNT_ONLY], { isCustomAreaId: isCustomAreaId });
    expect(rows[0].label).toBe('custom-0f3c');
  });
});

describe('a download that did not finish is named (12 Nov 2026)', () => {
  const isCustomAreaId = (id) => id.indexOf('custom-') === 0;
  const regionIdForArea = (id) => (id.indexOf('region-') === 0 ? id.slice(7) : '');
  const orphanLabel = (orphan) =>
    orphan.custom ? 'Custom area' : orphan.regionId === 'CH-4115' ? 'Martigny-Verbier' : 'Region';
  const OPTIONS = { isCustomAreaId, regionIdForArea, orphanLabel };

  it('names a region orphan from its region id and marks it completable', () => {
    const rows = core.manageRows([{ id: 'region-CH-4115', bytes: MB, orphaned: true }], OPTIONS);
    expect(rows[0].label).toBe('Martigny-Verbier');
    expect(rows[0].regionId).toBe('CH-4115');
    expect(rows[0].completable).toBe(true);
  });

  it('names a custom orphan by the caller, and never marks it completable', () => {
    const rows = core.manageRows([{ id: 'custom-x9', bytes: MB, orphaned: true }], OPTIONS);
    expect(rows[0].label).toBe('Custom area');
    expect(rows[0].regionId).toBe('');
    expect(rows[0].completable).toBe(false);
  });

  it('never marks a recorded area completable', () => {
    const rows = core.manageRows(
      [{ id: 'region-CH-4115', name: 'Martigny-Verbier', regionId: 'CH-4115', bytes: MB }],
      OPTIONS,
    );
    expect(rows[0].completable).toBe(false);
  });

  it('falls back to the id without the options', () => {
    const rows = core.manageRows([{ id: 'region-CH-4115', bytes: MB, orphaned: true }], {});
    expect(rows[0].label).toBe('region-CH-4115');
    expect(rows[0].completable).toBe(false);
  });
});

describe('reconcileAreas carries the stored name (SNOW-1133)', () => {
  it('passes storedName through for a local area', () => {
    const out = core.reconcileAreas(
      [{ id: 'custom-a', name: 'Custom area 2', storedName: '', bytes: 1, bbox: [7, 46, 8, 47] }],
      [],
      {},
      [],
    );
    expect(out[0].storedName).toBe('');
    expect(out[0].name).toBe('Custom area 2');
  });
});

describe('reconcileAreas carries the principal (SNOW-1142)', () => {
  it('passes a stamp through, and reads a missing one as null', () => {
    const out = core.reconcileAreas(
      [
        { id: 'region-a', bytes: 1, regionId: 'A', principal: 'u-2' },
        { id: 'custom-b', bytes: 1, bbox: [7, 46, 8, 47], principal: '' },
        { id: 'custom-c', bytes: 1, bbox: [7, 46, 8, 47] },
      ],
      [],
      {},
      [],
    );
    expect(out.map((area) => area.principal)).toEqual(['u-2', '', null]);
  });
});

describe('manageRows with the account (SNOW-749)', () => {
  const isCustomAreaId = (id) => id.indexOf('custom-') === 0;

  const rowFor = (area) => core.manageRows([area], { isCustomAreaId: isCustomAreaId })[0];

  it('offers a re-download for an account-only region', () => {
    const row = rowFor({
      id: 'region-ch-1000',
      name: 'Aletsch',
      bytes: 0,
      onDevice: false,
      synced: true,
      regionId: 'CH-1000',
    });

    expect(row.onDevice).toBe(false);
    expect(row.synced).toBe(true);
    expect(row.redownloadable).toBe(true);
    expect(row.regionId).toBe('CH-1000');
  });

  it('offers a re-download for an account-only custom area with a box', () => {
    const row = rowFor({
      id: 'custom-a1',
      name: 'Ridge',
      bytes: 0,
      onDevice: false,
      synced: true,
      bbox: [7.9, 46.4, 8.1, 46.6],
    });

    expect(row.kind).toBe('custom');
    expect(row.redownloadable).toBe(true);
  });

  it('withholds the re-download when there is nothing to act on', () => {
    // A custom area with no stored box, or a region with no id, cannot be
    // fetched — so no control, rather than a control that does nothing.
    expect(
      rowFor({ id: 'custom-a1', bytes: 0, onDevice: false, synced: true }).redownloadable,
    ).toBe(false);
    expect(
      rowFor({ id: 'region-x', bytes: 0, onDevice: false, synced: true }).redownloadable,
    ).toBe(false);
  });

  it('never offers a re-download for something already here', () => {
    const row = rowFor({
      id: 'custom-a1',
      name: 'Ridge',
      bytes: 12 * MB,
      onDevice: true,
      synced: true,
      bbox: [7.9, 46.4, 8.1, 46.6],
    });

    expect(row.redownloadable).toBe(false);
  });

  it('refuses to rename an account-only custom area', () => {
    // The rename this flag gates is the LOCAL one, and there is no local
    // record to write to — the editor would take a name and drop it.
    const row = rowFor({
      id: 'custom-a1',
      name: 'Ridge',
      bytes: 0,
      onDevice: false,
      synced: true,
      bbox: [7.9, 46.4, 8.1, 46.6],
    });

    expect(row.renameable).toBe(false);
  });

  it('still renames a custom area that IS here', () => {
    const row = rowFor({
      id: 'custom-a1',
      name: 'Ridge',
      bytes: 12 * MB,
      onDevice: true,
      synced: true,
      bbox: [7.9, 46.4, 8.1, 46.6],
    });

    expect(row.renameable).toBe(true);
  });

  it('sorts an account-only row by its NAME, like every other row (SNOW-832)', () => {
    // It used to sort last, and that fell out of largest-first rather than
    // from a rule: an account-only row carries 0 bytes. SNOW-832 orders by
    // name, so it now sits wherever its name puts it — inside its own
    // basemap's group, alongside the areas this device does hold. That is
    // the intended reading: the group is "areas under this base map", and
    // whether each one is HERE is what the row itself says (dimmed, no
    // size, "not downloaded here"), not what its position says.
    const rows = core.manageRows(
      [
        { id: 'region-b', name: 'B', bytes: 5 * MB, onDevice: true, synced: true },
        { id: 'region-a', name: 'A', bytes: 0, onDevice: false, synced: true, regionId: 'A' },
      ],
      { isCustomAreaId: isCustomAreaId },
    );

    expect(rows.map((r) => r.id)).toEqual(['region-a', 'region-b']);
  });
});

describe('reconcileAreas without an account list is unchanged (SNOW-749)', () => {
  // Three real paths reach this function with no account list, and all
  // three are permanent: an ANONYMOUS visitor (the endpoint 403s and
  // `accountAreas()` answers []), an OFFLINE device (it does not call the
  // network at all), and a failed or timed-out read (it swallows and
  // answers [] rather than rejecting — nothing downstream may wait on it).
  //
  // The output on those paths must be behaviourally identical to the
  // pre-SNOW-749 function, and this block is what says so. It was
  // originally written for a fourth path, the `download_sync` rollout flag
  // being off; that flag was dropped before merge on query cost, and the
  // invariant survives it untouched because it was never really about the
  // flag — it is about every way the account can legitimately have nothing
  // to say.
  const recorded = [
    { id: 'region-ch-4115', name: 'Verbier', bytes: 40 * MB, savedAt: '2026-08-01T00:00:00.000Z' },
  ];

  it('produces the same list for absent, empty and undefined account lists', () => {
    const withNothing = core.reconcileAreas(recorded, ['region-orphan'], {});
    const withEmpty = core.reconcileAreas(recorded, ['region-orphan'], {}, []);
    const withUndefined = core.reconcileAreas(recorded, ['region-orphan'], {}, undefined);

    expect(withEmpty).toEqual(withNothing);
    expect(withUndefined).toEqual(withNothing);
  });

  it('reports everything as on this device and nothing as synced', () => {
    const areas = core.reconcileAreas(recorded, ['region-orphan'], {});

    for (const area of areas) {
      expect(area.onDevice).toBe(true);
      expect(area.synced).toBe(false);
    }
  });

  it('leaves the rows the sheet renders exactly as they were', () => {
    const areas = core.reconcileAreas(recorded, [], {});
    const rows = core.manageRows(areas, { isCustomAreaId: (id) => id.indexOf('custom-') === 0 });

    expect(rows).toHaveLength(1);
    expect(rows[0].label).toBe('Verbier');
    expect(rows[0].size).toBe(core.formatMegabytes(40 * MB));
    expect(rows[0].orphaned).toBe(false);
    // And no re-download affordance, because there is nothing to fetch.
    expect(rows[0].redownloadable).toBe(false);
  });
});

// ---------------------------------------------------------------------------
// SNOW-692: the ground a row describes reaches the sheet
//
// The slope check derives its URL list from these two fields. If either is
// dropped anywhere along the chain the derivation returns [], which
// `missingRenderDependencies` reads as "nothing missing" — so the check
// silently does nothing and every area keeps reporting complete. That is
// exactly how an earlier version of this failed review, so it is pinned
// here rather than left to the surface tests.
// ---------------------------------------------------------------------------

describe('manageRows carries the ground a slope check derives from', () => {
  it('keeps a region row z row spans', () => {
    const rows = core.manageRows(
      [{ id: 'region-CH-4115', bytes: 1, savedAt: 'x', onDevice: true, z: { 10: { 363: [532, 533] } } }],
      {},
    );
    expect(rows[0].z).toEqual({ 10: { 363: [532, 533] } });
  });

  it('keeps a custom row its bbox AND its band', () => {
    // The band is the half that is easy to drop: a custom area has no `z`,
    // so without it the blob cannot be rebuilt and the row is unjudgeable.
    const rows = core.manageRows(
      [
        {
          id: 'custom-abc',
          bytes: 1,
          savedAt: 'x',
          onDevice: true,
          bbox: [7.2, 46.05, 7.35, 46.15],
          band: [10, 14],
        },
      ],
      {},
    );
    expect(rows[0].bbox).toEqual([7.2, 46.05, 7.35, 46.15]);
    expect(rows[0].band).toEqual([10, 14]);
  });

  it('normalises a record that carries neither to null, never undefined', () => {
    // A pre-SNOW-583 record has bbox and no z. Null is the value the
    // derivation tests for; undefined would read the same here but not in
    // a record round-tripped through JSON.
    const rows = core.manageRows([{ id: 'region-CH-1', bytes: 1, savedAt: 'x', onDevice: true }], {});
    expect(rows[0].z).toBeNull();
    expect(rows[0].band).toBeNull();
  });
});

describe('the terrain-data flag travels to the row (SNOW-1072)', () => {
  it('carries a recorded area its flag, and reads absence as false', () => {
    const areas = core.reconcileAreas(
      [
        { id: 'region-CH-4115', bytes: 1, savedAt: 'x', terrain: true },
        { id: 'region-CH-2101', bytes: 1, savedAt: 'x' },
      ],
      ['region-CH-4115', 'region-CH-2101'],
      {},
      [],
    );

    expect(areas.find((a) => a.id === 'region-CH-4115').terrain).toBe(true);
    expect(areas.find((a) => a.id === 'region-CH-2101').terrain).toBe(false);
  });

  it('carries an account-only row the account\'s own choice', () => {
    // "Download here" repeats it, so another device fetches the same
    // tile families the first one did.
    const areas = core.reconcileAreas([], [], {}, [
      {
        area_id: 'region-CH-4115',
        kind: 'region',
        region_id: 'CH-4115',
        bbox: null,
        basemap_key: '',
        name: '',
        terrain: true,
        created_at: '2026-07-01T00:00:00.000Z',
      },
    ]);

    expect(areas[0].onDevice).toBe(false);
    expect(areas[0].terrain).toBe(true);
  });

  it('keeps the flag through manageRows', () => {
    const rows = core.manageRows(
      [{ id: 'region-CH-4115', bytes: 1, savedAt: 'x', onDevice: true, terrain: true }],
      {},
    );
    expect(rows[0].terrain).toBe(true);
  });
});

describe('when an area\'s content was fetched travels to the row (SNOW-1139)', () => {
  const AT = '2026-10-12T07:00:00.000Z';

  it('carries a recorded area its contentAt, and reads absence as empty', () => {
    const areas = core.reconcileAreas(
      [
        { id: 'region-CH-4115', bytes: 1, savedAt: 'x', contentAt: AT },
        { id: 'region-CH-2101', bytes: 1, savedAt: 'x' },
      ],
      ['region-CH-4115', 'region-CH-2101'],
      {},
      [],
    );

    expect(areas.find((a) => a.id === 'region-CH-4115').contentAt).toBe(AT);
    expect(areas.find((a) => a.id === 'region-CH-2101').contentAt).toBe('');
  });

  it('keeps it through manageRows for a row on this device', () => {
    const rows = core.manageRows([{ id: 'region-CH-4115', bytes: 1, contentAt: AT }], {});
    expect(rows[0].contentAt).toBe(AT);
  });

  it('drops it for an orphan and an account-only row, which hold no content here', () => {
    const rows = core.manageRows(
      [
        { id: 'region-CH-4115', bytes: 1, orphaned: true, contentAt: AT },
        { id: 'region-CH-2101', bytes: 0, onDevice: false, contentAt: AT },
      ],
      {},
    );
    for (const row of rows) expect(row.contentAt).toBe('');
  });
});

describe('a drop zone on the account stays a drop zone (SNOW-1136)', () => {
  const isCustomAreaId = (id) => String(id).startsWith('custom-');
  const accountRow = (overrides) => ({
    area_id: 'custom-d1',
    kind: 'CUSTOM',
    region_id: '',
    bbox: [7.9, 46.4, 8.1, 46.6],
    basemap_key: 'openfreemap_liberty',
    name: 'Drop zone 3',
    terrain: false,
    shape: 'CIRCLE',
    created_at: '2026-07-01T00:00:00.000Z',
    ...overrides,
  });

  it('reads an account row\'s circle back as a drop zone', () => {
    const areas = core.reconcileAreas([], [], {}, [accountRow()]);

    expect(areas[0].onDevice).toBe(false);
    expect(areas[0].type).toBe('dropzone');
  });

  it('leaves a box as an ordinary custom area', () => {
    const areas = core.reconcileAreas([], [], {}, [accountRow({ shape: 'BOX' })]);
    expect(areas[0].type).toBeUndefined();

    // An older server that sends no shape at all reads the same way.
    const legacy = core.reconcileAreas([], [], {}, [accountRow({ shape: undefined })]);
    expect(legacy[0].type).toBeUndefined();
  });

  it('labels the account-only row "Drop zone" through manageRows', () => {
    const areas = core.reconcileAreas([], [], {}, [
      accountRow(),
      accountRow({ area_id: 'custom-c1', shape: 'BOX', name: 'Ridge' }),
    ]);
    const rows = core.manageRows(areas, { isCustomAreaId });

    expect(rows.find((row) => row.id === 'custom-d1').kind).toBe('dropzone');
    expect(rows.find((row) => row.id === 'custom-c1').kind).toBe('custom');
  });

  it('carries the stored name onto the row, \'\' when never renamed', () => {
    const areas = core.reconcileAreas([], [], {}, [
      accountRow(),
      accountRow({ area_id: 'custom-c1', shape: 'BOX', name: '' }),
    ]);
    const rows = core.manageRows(areas, {
      isCustomAreaId,
      unnamedLabel: () => 'Custom area',
    });

    expect(rows.find((row) => row.id === 'custom-d1').storedName).toBe('Drop zone 3');
    const unnamed = rows.find((row) => row.id === 'custom-c1');
    expect(unnamed.storedName).toBe('');
    expect(unnamed.label).toBe('Custom area');
  });
});
