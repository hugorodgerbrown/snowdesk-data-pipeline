/*
 * tests/js/test_offline_audit_core.js — Vitest unit tests for
 * static/js/offline_audit_core.js (SNOW-907).
 *
 * The report exists because a user was told, by every surface that had an
 * opinion, that their device was ready for a journey it was not. So the
 * cases here are almost entirely the ones where a naive reading says yes:
 * a map page cached under another account, an area whose tiles are all
 * present and whose TileJSON is not, a record with no bucket, and every
 * reading the browser can simply refuse to take.
 *
 * Two properties worth stating up front, because most of the file is
 * checking them:
 *
 *   - the row list is FIXED and answers are Yes/No, so a device with
 *     nothing stored produces the same rows as a device with everything;
 *   - an absence is never upgraded into a Yes. `unknown` is a state, and
 *     it counts towards neither figure in the tally.
 */

import { beforeAll, describe, expect, it } from 'vitest';

let core;
let journey;

/** Readings with every capability in its healthiest state. */
function healthy(overrides) {
  return Object.assign(
    {
      now: '2026-09-11T08:00:00.000Z',
      online: true,
      serviceWorker: { supported: true, registered: true, controlled: true },
      storage: { usage: 50 * 1024 * 1024, quota: 500 * 1024 * 1024, persisted: true },
      shellEntries: [
        { url: 'https://snowdesk.info/map/', isPage: true, principal: 'anonymous' },
        {
          url: 'https://snowdesk.info/ch-4115/verbier/2026-02-16/',
          isPage: true,
          principal: 'anonymous',
        },
        { url: 'https://snowdesk.info/static/js/map.abc.js', isPage: false },
        { url: 'https://snowdesk.info/static/css/output.abc.css', isPage: false },
        // SNOW-914: the URLs the map's COLD OPEN asks for, which is what
        // the rows are answered against — any other day's ratings, or any
        // other country's outlines, are a cache miss and a blank map.
        {
          url: 'https://snowdesk.info/api/ratings/?d=2026-09-11&country=ch',
          isPage: false,
        },
        {
          url: 'https://snowdesk.info/api/regions.geojson?country=ch',
          isPage: false,
        },
        // SNOW-1312: the region's sheet, saved by its download for the day.
        {
          url: 'https://snowdesk.info/partials/region-sheet/ch-4115/?d=2026-09-11',
          isPage: false,
        },
      ],
      currentPrincipal: null,
      mapPath: '/map/',
      // SNOW-912: what the cached map page boots from. A healthy device
      // holds every one of them; the row is answered against this list,
      // not against "is any script cached".
      mapDependencies: [
        'https://snowdesk.info/static/js/map.abc.js',
        'https://snowdesk.info/static/css/output.abc.css',
      ],
      // SNOW-914: the day the cached page will boot on, off its own
      // ``data-today``. The ratings entry above is that day's.
      mapDay: '2026-09-11',
      areas: [
        {
          id: 'base-openfreemap',
          kind: 'base',
          basemapKey: 'openfreemap',
          name: 'overview',
          deps: [],
          bucketPresent: true,
          entries: ['https://t/4/1/1.pbf'],
        },
        {
          id: 'region-ch-4115',
          kind: 'region',
          name: 'Martigny',
          basemapKey: 'openfreemap',
          bytes: 12 * 1024 * 1024,
          deps: ['https://t/style.json', 'https://t/source.json'],
          // SNOW-926: content fetched on the same calendar day as `now`,
          // which is what makes this fixture healthy on the perishable
          // half too. An area with no stamp is not broken — it is the
          // pre-SNOW-924 state — but it does carry a caveat, and this
          // fixture is the baseline every other test reads a delta from.
          contentAt: '2026-09-11T07:00:00.000Z',
          bucketPresent: true,
          entries: [
            'https://t/style.json',
            'https://t/source.json',
            'https://t/12/1/1.pbf',
          ],
        },
      ],
      stores: { 'data:favourites': 3 },
      // SNOW-914: rows, not keys. `favourites` and `routes` are
      // account-scoped, so their stamp has to match `currentPrincipal`
      // (null here) or the reader refuses them; an empty FeatureCollection
      // is readable and still draws nothing.
      overlays: {
        favourites: { features: 2, principal: null },
        community_reports: { features: 3 },
        weather: { features: 4 },
        routes: { features: 1, principal: null },
      },
      // SNOW-950: each panel's cached rows, stamped with the account they
      // were cached for — this fixture's principal is null (anonymous), so
      // the row reads back.
      panelRows: { observations: { principal: null, rows: 2 } },
      mutations: { count: 0 },
      dbAvailable: true,
    },
    overrides || {},
  );
}

/** One row from a built report, by id. */
function row(report, id) {
  let found = null;
  report.sections.forEach((section) => {
    section.checks.forEach((check) => {
      if (check.id === id) found = check;
    });
  });
  return found;
}

/** Every row id in paint order. */
function ids(report) {
  return report.sections.flatMap((section) => section.checks.map((check) => check.id));
}

/**
 * SNOW-1308: one area's answer, which is its `/offline/` panel's map
 * stage now rather than a report row. The tile reading is passed as
 * verified, so what is under test is `areaState` — the same rule the row
 * answered from.
 */
function areaAnswer(area) {
  return journey.mapStage(area, true);
}

/** SNOW-1308: the panels for a set of readings. */
function panels(readings, t) {
  return journey.buildPanels(readings, t || {}, { canFetch: true });
}

beforeAll(async () => {
  await import('../../static/js/offline_audit_core.js');
  await import('../../static/js/offline_journey_core.js');
  core = window.pwaOfflineAuditCore;
  journey = window.pwaOfflineJourneyCore;
});

describe('the row list', () => {
  it('is the same fixed set whether the device holds everything or nothing', () => {
    // The property the whole readout rests on: a table that changes shape
    // with what happens to be stored cannot be scanned, cannot be compared
    // between runs, and cannot be painted before anything is read.
    const full = ids(core.buildReport(healthy({ areas: [] }), {}));
    const empty = ids(core.buildReport({}, {}));
    expect(empty).toEqual(full);
    core.ROW_IDS.forEach((id) => expect(empty).toContain(id));
  });

  it('answers every row Yes, No or a dash — never a count', () => {
    const report = core.buildReport(healthy(), {
      'answer-yes': 'Yes',
      'answer-no': 'No',
      'answer-unknown': '—',
    });
    report.sections.forEach((section) => {
      section.checks.forEach((check) => {
        expect(['Yes', 'No', '—']).toContain(check.value);
      });
    });
  });

  it('paints a waiting skeleton with the same rows and no answers', () => {
    const pending = core.pendingReport({ 'answer-pending': '…' });
    expect(pending.pending).toBe(true);
    expect(ids(pending)).toEqual(core.ROW_IDS.slice());
    pending.sections.forEach((section) => {
      section.checks.forEach((check) => {
        expect(check.status).toBe('pending');
        expect(check.value).toBe('…');
      });
    });
  });
});

describe('the downloads', () => {
  // SNOW-1308: the report's "Map downloads" section moved to the
  // `/offline/` panels — one per area, above the report. What each row
  // used to say, the panel says; these cases hold it there.
  it('lists no download in the report at all', () => {
    const report = core.buildReport(healthy(), {});
    expect(report.sections.map((section) => section.id)).not.toContain('downloads');
    expect(ids(report).some((id) => id.indexOf('area:') === 0)).toBe(false);
    expect(ids(report)).not.toContain('no-downloads');
  });

  it('gets one named panel per download, regions first', () => {
    // A single row saying the map draws is no use to someone whose
    // Verbier download is the broken one, so every download gets its own
    // panel, with the kind riding in the label rather than a heading.
    const list = panels(
      healthy({
        areas: [
          { id: 'c2', kind: 'custom', name: 'Area 2', deps: [], bucketPresent: true, entries: ['a'] },
          {
            id: 'c1',
            kind: 'custom',
            type: 'dropzone',
            name: 'La Chaux',
            deps: [],
            bucketPresent: true,
            entries: ['a'],
          },
          { id: 'r1', kind: 'region', name: 'Martigny', deps: [], bucketPresent: true, entries: ['a'] },
        ],
      }),
    );
    expect(list.map((panel) => [panel.name, panel.kind])).toEqual([
      ['Martigny', 'region'],
      ['La Chaux', 'dropzone'],
      ['Area 2', 'custom'],
    ]);
  });

  it('names an unrenamed custom area by its ordinal, not its id (SNOW-1133)', () => {
    const list = panels(
      healthy({
        areas: [
          {
            id: 'custom-9b1e',
            kind: 'custom',
            name: '',
            ordinal: 3,
            deps: [],
            bucketPresent: true,
            entries: ['a'],
          },
        ],
      }),
      { 'default-custom-name': 'Custom area %(n)s' },
    );
    expect(list[0].name).toBe('Custom area 3');
  });

  it('still says there is no map when nothing is downloaded', () => {
    // The row is gone; the verdict it fed is not — whether the map has
    // ground to draw is still the report's to say.
    const report = core.buildReport(healthy({ areas: [], selectedBasemap: null }), {});
    expect(report.verdict.text).toBe('verdict-no-map');
    expect(panels(healthy({ areas: [] }))).toEqual([]);
  });

  it('answers No for an area whose tiles are there and whose TileJSON is not', () => {
    // SNOW-843's whole bug class: without it MapLibre cannot learn a
    // single tile URL, so a perfect pinned tile set is unreachable.
    const answer = areaAnswer({
      id: 'r1',
      kind: 'region',
      name: 'Martigny',
      deps: ['https://t/style.json', 'https://t/source.json'],
      bucketPresent: true,
      entries: ['https://t/style.json', 'https://t/1/1/1.pbf'],
    });
    expect(answer).toEqual({ status: 'no', reason: 'incomplete' });
  });

  it('answers No for a record whose bucket is gone', () => {
    const answer = areaAnswer({
      id: 'r1',
      kind: 'region',
      name: 'M',
      deps: [],
      bucketPresent: false,
      entries: [],
    });
    expect(answer.reason).toBe('missing');
  });

  it('leaves a pre-SNOW-844 record unknown rather than claiming either way', () => {
    const answer = areaAnswer({
      id: 'r1',
      kind: 'region',
      name: 'M',
      deps: [],
      bucketPresent: true,
      entries: ['a'],
    });
    expect(answer.status).toBe('unknown');
  });

  it('keeps the shared overview off the panels entirely', () => {
    // Stored, real, and not a place the user chose: it is answered as
    // half of the basemap's own row rather than as a download.
    expect(panels(healthy()).map((panel) => panel.id)).toEqual(['region-ch-4115']);
  });
});

describe("an area's content age (SNOW-926)", () => {
  /** `healthy()` with one region area, overridden. */
  function withArea(overrides) {
    return healthy({
      areas: [
        {
          id: 'r1',
          kind: 'region',
          name: 'Martigny',
          basemapKey: 'openfreemap',
          deps: ['https://t/style.json'],
          bucketPresent: true,
          entries: ['https://t/style.json', 'https://t/12/1/1.pbf'],
          ...overrides,
        },
      ],
    });
  }

  const STRINGS = {
    'group-content-stale-lead': 'Stale inside %(effects)s.',
    'group-content-stale-remedy': 'Refresh %(count)s.',
    'group-content-never-lead': 'Nothing saved inside %(effects)s.',
    'group-content-never-remedy': 'Download %(count)s.',
  };

  // SNOW-1308: an area's content age is its panel's second stage now —
  // "Bulletins and weather" — and, on the panel, a No: the panel's
  // question is whether the area is ready, and yesterday's bulletin is
  // not. The map stage keeps its own answer, which is the caveat-on-a-Yes
  // SNOW-926 drew between the two halves.
  it('answers Yes for an area whose content is from today', () => {
    const [panel] = panels(withArea({ contentAt: '2026-09-11T06:00:00.000Z' }), STRINGS);

    expect(panel.stages.conditions).toEqual({ status: 'yes' });
  });

  it('answers No for content three days old, and leaves the map stage alone', () => {
    // THE point of the reading. An area can go from complete to
    // incomplete overnight with nothing deleted and nothing broken, and
    // the map half must not read as broken for it.
    const readings = withArea({ contentAt: '2026-09-08T06:00:00.000Z' });
    const [panel] = panels(readings, STRINGS);

    expect(panel.stages.conditions).toEqual({ status: 'no', reason: 'stale' });
    expect(areaAnswer(readings.areas[0]).status).toBe('yes');
    expect(panel.contentAt).toBe('2026-09-08T06:00:00.000Z');
  });

  it('answers No for an area with tiles and no content at all', () => {
    // Every area on every device on the day SNOW-924 shipped.
    const [panel] = panels(withArea({}), STRINGS);

    expect(panel.stages.conditions).toEqual({ status: 'no', reason: 'never' });
  });

  it('says nothing about content for an area whose tiles do not verify', () => {
    // The map stage is already saying something stronger.
    const readings = withArea({ entries: ['https://t/12/1/1.pbf'], contentAt: null });
    const [panel] = panels(readings, STRINGS);

    expect(areaAnswer(readings.areas[0])).toEqual({ status: 'no', reason: 'incomplete' });
    expect(panel.stages.conditions.status).toBe('unknown');
  });

  it('says nothing about content for the shared base layer', () => {
    // It is the world's zoomed-out ground rather than a place, so it has
    // no boundary and no content half. It is also not a row here at all.
    const areas = healthy().areas;
    const base = areas.filter((area) => area.kind === 'base')[0];

    expect(core.areaContentState(base, '2026-09-11T08:00:00.000Z')).toBe('none');
  });

  it('measures calendar days in the reader\'s zone, not elapsed hours', () => {
    // What the question asks is "does this device hold TODAY's bulletin".
    // Content fetched at 23:00 last night is a day behind by 07:00, and
    // content fetched at 06:00 this morning is not — an elapsed-hours
    // window gets both of those wrong.
    const yesterday = new Date('2026-09-11T08:00:00.000Z');
    yesterday.setDate(yesterday.getDate() - 1);
    yesterday.setHours(23, 0, 0, 0);
    const thisMorning = new Date('2026-09-11T08:00:00.000Z');
    thisMorning.setHours(6, 0, 0, 0);
    const area = withArea({}).areas[0];

    expect(
      core.areaContentState(
        { ...area, contentAt: yesterday.toISOString() },
        thisMorning.toISOString(),
      ),
    ).toBe('stale');
    expect(
      core.areaContentState(
        { ...area, contentAt: thisMorning.toISOString() },
        new Date(thisMorning.getTime() + 60 * 60 * 1000).toISOString(),
      ),
    ).toBe('fresh');
  });

  it('reads an unparseable stamp as nothing to say, not as stale', () => {
    // A corrupt field is not evidence of anything, and a caveat drawn
    // from one is the false reading this panel cannot afford.
    const area = withArea({ contentAt: 'not a date' }).areas[0];

    expect(core.areaContentState(area, '2026-09-11T08:00:00.000Z')).toBe('none');
  });

  it('dates each stale area on its own panel, and the report says none of it', () => {
    // The report folded every stale area into one summary sentence; each
    // panel now carries its own area's day (SNOW-1139's dated note, painted
    // by offline_journey.js from `contentAt`).
    const area = (id, name, contentAt) => ({
      id,
      kind: 'region',
      name,
      basemapKey: 'openfreemap',
      deps: ['https://t/style.json'],
      bucketPresent: true,
      entries: ['https://t/style.json', 'https://t/12/1/1.pbf'],
      contentAt,
    });
    const readings = healthy({
      areas: [
        area('r1', 'Martigny', '2026-09-08T06:00:00.000Z'),
        area('r2', 'Zermatt', '2026-09-07T06:00:00.000Z'),
      ],
    });

    const list = panels(readings, STRINGS);
    const report = core.buildReport(readings, STRINGS);

    expect(list.map((panel) => [panel.name, panel.stages.conditions.reason, panel.contentAt])).toEqual([
      ['Martigny', 'stale', '2026-09-08T06:00:00.000Z'],
      ['Zermatt', 'stale', '2026-09-07T06:00:00.000Z'],
    ]);
    expect(report.summary).not.toContain('Martigny');
  });

  it('offers Sync now on a stale area (SNOW-925)', () => {
    const [stale] = panels(withArea({ contentAt: '2026-09-08T06:00:00.000Z' }), STRINGS);

    expect(stale.canSync).toBe(true);
    expect(stale.verdict).toBe('refresh');
  });

  it('offers it on an area that is already fresh (SNOW-951)', () => {
    // A user about to lose signal who has asked for this area: "fresh" is
    // an inference from a stamp, and a press that silently does nothing is
    // the failure they took the action to rule out.
    const [fresh] = panels(withArea({ contentAt: '2026-09-11T06:00:00.000Z' }), STRINGS);

    expect(fresh.canSync).toBe(true);
  });

  it('offers nothing on an area whose TILES do not verify', () => {
    // The boundary of what a page with no map can honestly offer: the
    // tile half needs the loaded basemap style. Its verdict sends the
    // reader to the map instead.
    const [broken] = panels(
      withArea({ entries: ['https://t/12/1/1.pbf'], contentAt: null }),
      STRINGS,
    );

    expect(broken.canSync).toBe(false);
    expect(broken.verdict).toBe('open-map');
  });

  it('carries neither field on a report row', () => {
    const check = row(core.buildReport(healthy(), {}), 'app-opens');

    expect(check.areaId).toBeUndefined();
    expect(check.completable).toBeUndefined();
  });

  it('adds no row to the report', () => {
    const stale = core.buildReport(
      withArea({ contentAt: '2026-09-08T06:00:00.000Z' }),
      STRINGS,
    );
    const fresh = core.buildReport(
      withArea({ contentAt: '2026-09-11T06:00:00.000Z' }),
      STRINGS,
    );

    expect(ids(stale)).toEqual(ids(fresh));
  });
});

describe('the basemap rows', () => {
  it('rolls the downloads up into one row per style, in THE MAP', () => {
    // The question the per-area rows cannot reach: WHICH map style will I
    // actually see. A device could hold a complete Swisstopo download and
    // be sitting on OpenFreeMap, and nothing said so.
    const report = core.buildReport(healthy(), {
      'basemap-openfreemap': 'OpenFreeMap',
      'row-basemap': '%(name)s basemap',
    });
    const map = report.sections.filter((section) => section.id === 'map')[0];
    expect(map.checks.map((check) => check.id)).toContain('basemap:openfreemap');
    expect(row(report, 'basemap:openfreemap').label).toBe('OpenFreeMap basemap');
    expect(row(report, 'basemap:openfreemap').status).toBe('yes');
  });

  it('answers No when the style itself is not saved, tiles or not', () => {
    // SNOW-843: without the style document and each source's TileJSON,
    // MapLibre cannot learn a single tile URL, so a perfect pinned tile
    // set renders nothing.
    const report = core.buildReport(
      healthy({
        areas: [
          {
            id: 'base-x',
            kind: 'base',
            basemapKey: 'x',
            deps: [],
            bucketPresent: true,
            entries: ['https://t/4/1/1.pbf'],
          },
          {
            id: 'r1',
            kind: 'region',
            name: 'M',
            basemapKey: 'x',
            deps: ['https://t/style.json'],
            bucketPresent: true,
            entries: ['https://t/12/1/1.pbf'],
          },
        ],
      }),
      {},
    );
    expect(row(report, 'basemap:x').reason).toBe('style');
  });

  it('answers Yes, with a caveat, when the style is saved but the base layer is not', () => {
    // A deliberate reversal of SNOW-856's answer, not a regression of it.
    //
    // The row used to read No here, and it was reported from staging over
    // a device drawing Martigny, Sion and Gstaad on screen at that moment:
    // a complete Martigny-Verbier download, no pinned base layer, and a
    // panel saying "Swisstopo (CH) basemap: No". A reader shown that
    // concludes the app has no map.
    //
    // The base layer still matters and is still said — as a note on a
    // Yes. What it cannot be is a row: every label for it either reaches
    // for zoom jargon or claims something ("the complete map") no device
    // ever has, since a basemap is never downloaded in full, and a row
    // whose answer can only be No is not a question worth asking.
    const report = core.buildReport(
      healthy({
        areas: [
          {
            id: 'r1',
            kind: 'region',
            name: 'M',
            basemapKey: 'x',
            deps: ['https://t/style.json'],
            bucketPresent: true,
            entries: ['https://t/style.json', 'https://t/12/1/1.pbf'],
          },
        ],
      }),
      {
        'note-basemap-downloads-only': 'outside your downloads %(name)s is not saved',
        'notes-sentence': 'Also worth knowing: %(notes)s.',
      },
    );

    const basemap = row(report, 'basemap:x');
    expect(basemap.status).toBe('yes');
    expect(basemap.reason).toBe('downloads-only');
    // The caveat still reaches the reader, in the one place a row has no
    // room for: the summary.
    expect(report.summary).toContain('outside your downloads');
  });

  it('still answers No when the style itself is missing', () => {
    // The guard on the reversal above: the map genuinely does not draw
    // without its style document, and that No must survive.
    const report = core.buildReport(
      healthy({
        areas: [
          {
            id: 'base-x',
            kind: 'base',
            name: 'overview',
            basemapKey: 'x',
            deps: [],
            bucketPresent: true,
            entries: ['https://t/4/1/1.pbf'],
          },
        ],
      }),
      {},
    );
    expect(row(report, 'basemap:x').status).toBe('no');
    expect(row(report, 'basemap:x').reason).toBe('style');
  });

  it('does not list a basemap the device holds nothing for and is not using', () => {
    // The other half of the staging report. A base-layer record whose
    // bucket is empty — a warm started and never finished — earned a row
    // reading "OpenFreeMap basemap: No" beside the reader's own style,
    // about a map they were not looking at and had nothing stored for.
    // Two Nos under THE MAP is how the panel came to suggest there was no
    // basemap at all.
    const report = core.buildReport(
      healthy({
        selectedBasemap: 'x',
        areas: [
          {
            id: 'r1',
            kind: 'region',
            name: 'M',
            basemapKey: 'x',
            deps: ['https://t/style.json'],
            bucketPresent: true,
            entries: ['https://t/style.json', 'https://t/12/1/1.pbf'],
          },
          {
            id: 'base-ghost',
            kind: 'base',
            name: 'overview',
            basemapKey: 'ghost',
            deps: [],
            bucketPresent: false,
            bucketReadable: true,
            entries: [],
          },
        ],
      }),
      {},
    );

    expect(row(report, 'basemap:ghost')).toBeNull();
    expect(row(report, 'basemap:x')).not.toBeNull();
  });

  it('still lists the style on screen even when nothing is stored for it', () => {
    // The reverse guard: a reader looking at a style their device holds
    // nothing for is exactly who needs to be told (SNOW-913).
    const report = core.buildReport(
      healthy({ selectedBasemap: 'nothing-here', areas: [] }),
      {},
    );
    expect(row(report, 'basemap:nothing-here')).not.toBeNull();
  });

  it('answers unknown, not No, when the bucket did not come back', () => {
    const report = core.buildReport(
      healthy({
        selectedBasemap: 'x',
        areas: [
          {
            id: 'r1',
            kind: 'region',
            name: 'M',
            basemapKey: 'x',
            deps: ['https://t/style.json'],
            bucketPresent: false,
            bucketReadable: false,
            entries: [],
          },
        ],
      }),
      {},
    );
    expect(row(report, 'basemap:x').status).toBe('unknown');
  });
});

describe('the verdict', () => {
  it('passes a device that holds everything', () => {
    const report = core.buildReport(healthy(), {});
    expect(report.verdict.status).toBe('ok');
  });

  it('refuses the all-clear when a row could not be read at all', () => {
    // An unknown is not a Yes. A device whose IndexedDB would not open
    // has not been checked, whatever the rest of the table says.
    const report = core.buildReport(healthy({ dbAvailable: false }), {});
    expect(report.verdict.status).toBe('warn');
    expect(report.verdict.text).toBe('verdict-unchecked');
  });

  it('refuses the all-clear when anything at all answers No', () => {
    // "Everything you need is here" over a table with six Nos in it is
    // the exact species of reassurance this whole feature exists to stop
    // being given.
    const report = core.buildReport(
      healthy({
        overlays: {
          favourites: { features: 2, principal: null },
          community_reports: { features: 3 },
          routes: { features: 1, principal: null },
        },
      }),
      {},
    );
    expect(row(report, 'weather').status).toBe('no');
    expect(report.verdict.status).toBe('warn');
    expect(report.verdict.text).toBe('verdict-partial');
  });

  it('fails when the map page was never cached', () => {
    const report = core.buildReport(healthy({ shellEntries: [] }), {});
    expect(report.verdict.status).toBe('fail');
    expect(row(report, 'app-opens').reason).toBe('absent');
    expect(row(report, 'app-opens').status).toBe('blocked');
  });

  it('fails DIFFERENTLY when the cached page belongs to another account', () => {
    // The reported journey. Every other surface says the region is
    // downloaded and it is; the page the region would be drawn on is in
    // the cache and the worker will refuse to serve it, silently.
    const report = core.buildReport(
      healthy({
        shellEntries: [
          { url: 'https://snowdesk.info/map/', isPage: true, principal: 'acct-aaa' },
        ],
        currentPrincipal: 'acct-bbb',
      }),
      {},
    );
    expect(row(report, 'app-opens').reason).toBe('principal');
    expect(report.verdict.text).toBe('verdict-other-account');
  });

  it('names both sides of a principal mismatch in the copied text', () => {
    // The verdict hides the row's note, so the text has to say whose copy
    // it is and who the device thinks is signed in (staging, 2026-11-03).
    const report = core.buildReport(
      healthy({
        shellEntries: [
          {
            url: 'https://snowdesk.info/map/',
            isPage: true,
            principal: '1234abcd-0000-0000-0000-000000000000',
          },
        ],
        currentPrincipal: null,
      }),
      {},
    );
    expect(row(report, 'app-opens').stamped).toBe('1234abcd');
    expect(row(report, 'app-opens').current).toBe('anonymous');
    expect(core.reportText(report, {})).toContain(
      '      saved for: 1234abcd, signed in: anonymous',
    );
  });

  it('fails when there is no worker, ahead of everything below it', () => {
    const report = core.buildReport(
      healthy({
        serviceWorker: { supported: true, registered: false, controlled: false },
        shellEntries: [],
      }),
      {},
    );
    expect(report.verdict.text).toBe('verdict-no-worker');
  });

  it('warns rather than fails when the app opens but nothing is downloaded', () => {
    const report = core.buildReport(healthy({ areas: [] }), {});
    expect(report.verdict.status).toBe('warn');
  });

  it('warns when every download is broken, which is not the same as none', () => {
    const report = core.buildReport(
      healthy({
        areas: [
          {
            id: 'r1',
            kind: 'region',
            name: 'M',
            deps: ['https://t/a.json'],
            bucketPresent: true,
            entries: ['https://t/1.pbf'],
          },
        ],
      }),
      {},
    );
    expect(report.verdict.text).toBe('verdict-downloads-broken');
  });
});

describe('the rows that answer about what the user will see', () => {
  // SNOW-914/915. Each of these read Yes on a device that would have shown
  // the user nothing — the panel disagreeing with the screen, which is the
  // only way it loses its value.

  it('refuses ratings cached for a day other than the one the page opens on', () => {
    // The journey this app is for: open it at home on Tuesday, open it on
    // the mountain on Wednesday. The boot fetch asks for the cached page's
    // own `data-today` and `_staleWhileRevalidate` matches exact URLs, so
    // last week's feed paints nothing — under a green row.
    const report = core.buildReport(
      healthy({
        shellEntries: [
          { url: 'https://snowdesk.info/map/', isPage: true, principal: 'anonymous' },
          { url: 'https://snowdesk.info/static/js/map.abc.js', isPage: false },
          { url: 'https://snowdesk.info/static/css/output.abc.css', isPage: false },
          {
            url: 'https://snowdesk.info/api/ratings/?d=2026-09-02&country=ch',
            isPage: false,
          },
        ],
      }),
      {},
    );

    expect(row(report, 'danger-ratings').status).toBe('no');
  });

  it('accepts the feed for the day the cached page will open on', () => {
    expect(row(core.buildReport(healthy(), {}), 'danger-ratings').status).toBe('yes');
  });

  it('answers unknown for ratings when the page names no day', () => {
    const report = core.buildReport(healthy({ mapDay: null }), {});

    expect(row(report, 'danger-ratings').status).toBe('unknown');
  });

  it('refuses region outlines cached for another country', () => {
    const report = core.buildReport(
      healthy({
        shellEntries: [
          { url: 'https://snowdesk.info/map/', isPage: true, principal: 'anonymous' },
          { url: 'https://snowdesk.info/static/js/map.abc.js', isPage: false },
          { url: 'https://snowdesk.info/static/css/output.abc.css', isPage: false },
          {
            url: 'https://snowdesk.info/api/regions.geojson?country=fr',
            isPage: false,
          },
        ],
      }),
      {},
    );

    expect(row(report, 'region-shapes').status).toBe('no');
  });

  it('does not count the Help page as a bulletin', () => {
    // SNOW-915: every public page is cached by the visit that renders it,
    // and the row counted all of them. Reading Help once told the user
    // their bulletins were saved.
    const report = core.buildReport(
      healthy({
        shellEntries: [
          { url: 'https://snowdesk.info/map/', isPage: true, principal: 'anonymous' },
          { url: 'https://snowdesk.info/help/', isPage: true, principal: 'anonymous' },
          { url: 'https://snowdesk.info/privacy/', isPage: true, principal: 'anonymous' },
          { url: 'https://snowdesk.info/trips/', isPage: true, principal: 'anonymous' },
          { url: 'https://snowdesk.info/static/js/map.abc.js', isPage: false },
        ],
      }),
      {},
    );

    expect(row(report, 'bulletins').status).toBe('no');
  });

  it('counts a bulletin in each of its three URL forms', () => {
    // /<region_id>/, /<region_id>/<slug>/ and /<region_id>/<slug>/<date>/,
    // all served by bulletin_detail.
    for (const path of ['/ch-4115/', '/ch-4115/verbier/', '/ch-4115/verbier/2026-02-16/']) {
      const report = core.buildReport(
        healthy({
          shellEntries: [
            { url: 'https://snowdesk.info/map/', isPage: true, principal: 'anonymous' },
            { url: `https://snowdesk.info${path}`, isPage: true, principal: 'anonymous' },
            { url: 'https://snowdesk.info/static/js/map.abc.js', isPage: false },
          ],
        }),
        {},
      );

      expect(row(report, 'bulletins').status, path).toBe('yes');
    }
  });

  it('lists the region sheets a download saved (SNOW-1312)', () => {
    const report = core.buildReport(healthy(), {});

    expect(row(report, 'region-sheets').status).toBe('yes');
    // Under "Your content", beside the bulletins.
    const content = report.sections.find((section) => section.id === 'content');
    expect(content.checks.map((check) => check.id)).toContain('region-sheets');
  });

  it('says No for a downloaded area with no region sheet saved (SNOW-1312)', () => {
    const entries = healthy().shellEntries.filter(
      (entry) => !entry.url.includes('/partials/region-sheet/'),
    );
    const report = core.buildReport(
      healthy({ shellEntries: entries }),
      { 'note-no-region-sheets': 'no sheets' },
    );

    expect(row(report, 'region-sheets').status).toBe('no');
    expect(row(report, 'region-sheets').note).toBe('no sheets');
  });

  it('claims nothing about region sheets with nothing downloaded (SNOW-1312)', () => {
    const report = core.buildReport(
      healthy({
        shellEntries: [],
        areas: healthy().areas.filter((area) => area.kind === 'base'),
      }),
      {},
    );

    expect(row(report, 'region-sheets').status).toBe('unknown');
  });

  it('classifies a saved fragment as a partial, not a page (SNOW-1312)', () => {
    expect(core.classifyEntry('https://snowdesk.info/partials/region-sheet/ch-4115/?d=2026-01-06'))
      .toBe('partial');
  });

  it('refuses an overlay stamped for another account', () => {
    // `getOverlay` returns null for it, so the row IS on the device and
    // invisible — the map draws nothing and the panel said Yes.
    const report = core.buildReport(
      healthy({
        currentPrincipal: 'acct-1',
        overlays: { routes: { features: 4, principal: 'acct-2' } },
      }),
      {},
    );

    expect(row(report, 'routes').status).toBe('no');
    expect(row(report, 'routes').reason).toBe('principal');
  });

  it('answers Yes for routes from the panel store alone (SNOW-950)', () => {
    // The routes panel caches its own rows (static/js/routes_offline.js),
    // so a device holding them has routes to read whatever the map overlay
    // holds — the same reading the reports row takes from its own panel.
    const report = core.buildReport(
      healthy({
        overlays: { community_reports: { features: 3 } },
        panelRows: { routes: { principal: null, rows: 1 } },
      }),
      {},
    );

    expect(row(report, 'routes').status).toBe('yes');
  });

  it('does not let another account’s overlay pass as a panel row', () => {
    // The panel store is principal-partitioned too, so a device with
    // neither a readable overlay nor a routes row still answers No — and
    // for the reason that names the cause.
    const report = core.buildReport(
      healthy({
        currentPrincipal: 'acct-1',
        overlays: { routes: { features: 4, principal: 'acct-2' } },
        panelRows: { observations: { principal: null, rows: 2 } },
      }),
      {},
    );

    expect(row(report, 'routes').status).toBe('no');
    expect(row(report, 'routes').reason).toBe('principal');
  });

  it('refuses a routes panel row cached under another account', () => {
    // The panel store is partitioned exactly as the overlays are:
    // routes_offline.js compares the stored principal untouched and hands
    // this session nothing, so counting the row would put the report and
    // the panel back in disagreement — the other way round from the fault
    // SNOW-950 fixed.
    const report = core.buildReport(
      healthy({
        currentPrincipal: 'acct-1',
        overlays: { community_reports: { features: 3 } },
        panelRows: { routes: { principal: 'acct-2', rows: 1 } },
      }),
      {},
    );

    expect(row(report, 'routes').status).toBe('no');
  });

  it('refuses an observations panel row cached under another account', () => {
    const report = core.buildReport(
      healthy({
        currentPrincipal: 'acct-1',
        overlays: {},
        panelRows: { observations: { principal: 'acct-2', rows: 1 } },
      }),
      {},
    );

    expect(row(report, 'reports').status).toBe('no');
  });

  it('refuses a panel row carrying no principal at all', () => {
    // A row written before SNOW-661 stamped one belongs to nobody, and the
    // panel's own read refuses it for the anonymous reader too.
    const report = core.buildReport(
      healthy({
        overlays: { community_reports: { features: 3 } },
        panelRows: { routes: { rows: 1 } },
      }),
      {},
    );

    expect(row(report, 'routes').status).toBe('no');
  });

  it('answers unknown for a routes panel row that lists nothing', () => {
    // The idle warm stores a successful list response for a user with no
    // routes, and its body is the empty clause alone. That is the panel's
    // ``features: 0``: readable, and not something to read — so unknown
    // with the empty note, not Yes, and not the No an absent overlay
    // alone would have given.
    const report = core.buildReport(
      healthy({
        overlays: { community_reports: { features: 3 } },
        panelRows: { routes: { principal: null, rows: 0 } },
      }),
      {},
    );

    expect(row(report, 'routes').status).toBe('unknown');
    expect(row(report, 'routes').reason).toBe('empty');
    expect(row(report, 'routes').note).toBe('note-empty-routes');
  });

  it('answers unknown for an observations panel row that lists nothing', () => {
    const report = core.buildReport(
      healthy({
        overlays: {},
        panelRows: { observations: { principal: null, rows: 0 } },
      }),
      {},
    );

    expect(row(report, 'reports').status).toBe('unknown');
    expect(row(report, 'reports').reason).toBe('empty');
  });

  it('lets a readable overlay outrank an empty panel row', () => {
    // The map overlay draws four routes; the panel's cached list happens
    // to be older and empty. Something IS there to see offline.
    const report = core.buildReport(
      healthy({
        overlays: { routes: { features: 4, principal: null } },
        panelRows: { routes: { principal: null, rows: 0 } },
      }),
      {},
    );

    expect(row(report, 'routes').status).toBe('yes');
  });

  it('reads a panel row with no row count as nothing to count on', () => {
    // ``rows`` is null when the collector could not parse the body, and a
    // body it could not parse is not one the panel can paint either.
    const report = core.buildReport(
      healthy({
        overlays: {},
        panelRows: { routes: { principal: null, rows: null } },
      }),
      {},
    );

    expect(row(report, 'routes').status).toBe('no');
  });

  it('answers unknown for an overlay that is readable and empty', () => {
    // Nothing stored because there is nothing to store. Not Yes (nothing
    // will appear) and not No (nothing is broken).
    const report = core.buildReport(
      healthy({ overlays: { weather: { features: 0 } } }),
      {},
    );

    expect(row(report, 'weather').status).toBe('unknown');
    expect(row(report, 'weather').reason).toBe('empty');
  });

  it('counts an empty overlay towards neither side of the tally', () => {
    const report = core.buildReport(
      healthy({ overlays: { weather: { features: 0 } } }),
      {},
    );

    const weather = row(report, 'weather');
    expect(weather.status).not.toBe('yes');
    expect(weather.status).not.toBe('no');
  });

  it('asks the app-opens row for scripts and the looks-right row for styles', () => {
    // Two rows, two consequences: an app that opens unstyled is ugly and
    // usable, where one that does not open is neither. Folding them
    // together would block the verdict over a missing stylesheet.
    const report = core.buildReport(
      healthy({
        shellEntries: [
          { url: 'https://snowdesk.info/map/', isPage: true, principal: 'anonymous' },
          { url: 'https://snowdesk.info/static/js/map.abc.js', isPage: false },
        ],
      }),
      {},
    );

    expect(row(report, 'app-opens').status).toBe('yes');
    expect(row(report, 'app-looks-right').status).toBe('no');
  });

  it('does not call the app styled because some other page’s CSS is cached', () => {
    // `fileCounts(r).style > 0` was "is any CSS cached", which the settings
    // page's own stylesheet makes true on the very device reading this.
    const report = core.buildReport(
      healthy({
        shellEntries: [
          { url: 'https://snowdesk.info/map/', isPage: true, principal: 'anonymous' },
          { url: 'https://snowdesk.info/static/js/map.abc.js', isPage: false },
          { url: 'https://snowdesk.info/static/css/settings.abc.css', isPage: false },
        ],
      }),
      {},
    );

    expect(row(report, 'app-looks-right').status).toBe('no');
  });
});

describe('resolving which basemap is on screen (SNOW-913)', () => {
  // The map resolves a stored preference against the catalogue it actually
  // renders and falls back to the deployed default. The report has to do
  // the same, or it labels a style "on screen" that the map will not show —
  // which is the failure this whole ticket is about, one level down.
  const CATALOGUE = {
    keys: ['ign_plan', 'swisstopo_winter'],
    fallback: 'ign_plan',
  };

  it('reads the catalogue and the default out of a cached page', () => {
    const html = [
      '<div id="map" data-default-basemap-key="ign_plan"></div>',
      '<button class="basemap-menu-item" data-basemap-key="ign_plan"></button>',
      '<button class="basemap-menu-item" data-basemap-key="swisstopo_winter"></button>',
      '<button class="basemap-menu-item" data-basemap-key="swisstopo_winter"></button>',
    ].join('\n');

    // SNOW-1058: the catalogue also carries each key's style URL now, and
    // these buttons carry none — so `urls` is empty, not missing.
    expect(core.pageBasemaps(html)).toEqual(Object.assign({}, CATALOGUE, { urls: {} }));
  });

  it('keeps a stored choice the catalogue still offers', () => {
    expect(core.resolveBasemap(CATALOGUE, 'swisstopo_winter', null)).toBe(
      'swisstopo_winter',
    );
  });

  it('drops a stored choice the catalogue no longer offers', () => {
    // A style removed from the picker leaves its preference behind in
    // localStorage, and map.js quietly falls back to the default — so the
    // stale key is precisely NOT what the reader is looking at.
    expect(core.resolveBasemap(CATALOGUE, 'retired_style', null)).toBe(
      'ign_plan',
    );
    // SNOW-1615: OpenFreeMap is such a style; a stored choice of it opens
    // the default, and the report says so.
    expect(core.resolveBasemap(CATALOGUE, 'openfreemap_liberty', null)).toBe(
      'ign_plan',
    );
  });

  it('falls back to the host page’s default when the catalogue has no own', () => {
    expect(core.resolveBasemap({ keys: ['a'], fallback: null }, 'gone', 'ign_plan')).toBe(
      'ign_plan',
    );
  });

  it('trusts the stored choice when there is no catalogue to check it against', () => {
    // No cached page means no catalogue — and the page being absent is
    // already the blocking row above.
    expect(core.resolveBasemap(null, 'swisstopo_winter', 'ign_plan')).toBe(
      'swisstopo_winter',
    );
  });

  it('names nothing when nothing is stored, offered or defaulted', () => {
    expect(core.resolveBasemap(null, null, null)).toBeNull();
  });
});

describe('the basemap rows (SNOW-913)', () => {
  // The report has to answer about the style the reader is LOOKING AT. It
  // used to roll up only what the device had stored, so someone who had
  // switched to Swisstopo was told about OpenFreeMap — a row naming a
  // basemap they were not using, and none for the one they were.
  const COPY = {
    'row-basemap': '%(name)s basemap',
    'row-basemap-current': '%(name)s basemap (on screen)',
    'basemap-swisstopo_winter': 'Swisstopo (CH)',
    'basemap-openfreemap': 'OpenFreeMap',
  };

  /** The basemap rows, in the order the report paints them. */
  function basemapRows(report) {
    const rows = [];
    report.sections.forEach((section) => {
      section.checks.forEach((check) => {
        if (check.id.indexOf('basemap:') === 0) rows.push(check);
      });
    });
    return rows;
  }

  it('names the basemap on screen even with nothing stored for it', () => {
    // The field report exactly: switched to Swisstopo, whose wide-band warm
    // never completed, so no record for it exists anywhere on the device.
    const report = core.buildReport(
      healthy({ selectedBasemap: 'swisstopo_winter' }),
      COPY,
    );

    const rows = basemapRows(report);
    expect(rows[0].label).toBe('Swisstopo (CH) basemap (on screen)');
    expect(rows[0].status).toBe('no');
  });

  it('puts it first, ahead of a basemap the device merely holds bytes for', () => {
    const report = core.buildReport(
      healthy({ selectedBasemap: 'swisstopo_winter' }),
      COPY,
    );

    expect(basemapRows(report).map((check) => check.id)).toEqual([
      'basemap:swisstopo_winter',
      'basemap:openfreemap',
    ]);
  });

  it('leaves the stored-but-unselected one plainly labelled', () => {
    // Both rows saying "X basemap" would give the reader no way to tell
    // which one is theirs, which is the whole failure being fixed.
    const report = core.buildReport(
      healthy({ selectedBasemap: 'swisstopo_winter' }),
      COPY,
    );

    expect(basemapRows(report)[1].label).toBe('OpenFreeMap basemap');
  });

  it('does not duplicate a selected basemap the device also holds', () => {
    const report = core.buildReport(
      healthy({ selectedBasemap: 'openfreemap' }),
      COPY,
    );

    const rows = basemapRows(report);
    expect(rows).toHaveLength(1);
    expect(rows[0].label).toBe('OpenFreeMap basemap (on screen)');
  });

  it('claims no current basemap where neither choice nor default is known', () => {
    // static/offline.html: a static file, no server to name the deployed
    // default, and nobody has opened the picker. An omission, not a guess.
    const report = core.buildReport(healthy({ selectedBasemap: null }), COPY);

    const rows = basemapRows(report);
    expect(rows.map((check) => check.id)).toEqual(['basemap:openfreemap']);
    expect(rows[0].label).toBe('OpenFreeMap basemap');
  });
});

describe('the app-opens row', () => {
  it('ignores the query string, as the worker does', () => {
    // map.js writes ?d=YYYY-MM-DD with history.replaceState while the
    // user scrubs; those URLs are never fetched and never cached, and
    // _networkFirstFallback matches with ignoreSearch before giving up.
    const report = core.buildReport(
      healthy({
        shellEntries: [
          {
            url: 'https://snowdesk.info/map/?d=2026-02-16',
            isPage: true,
            principal: 'anonymous',
          },
          { url: 'https://snowdesk.info/static/js/a.js', isPage: false },
          { url: 'https://snowdesk.info/static/css/a.css', isPage: false },
        ],
        mapDependencies: [
          'https://snowdesk.info/static/js/a.js',
          'https://snowdesk.info/static/css/a.css',
        ],
      }),
      {},
    );
    expect(row(report, 'app-opens').status).toBe('yes');
  });

  it('judges the copy this account is served, not the oldest under the path', () => {
    // Android, staging, 2026-11-03: a /map/?… link cached for another
    // principal sat first in the cache, and a fresh /map/ saved behind it
    // still read "belongs to another account". The worker serves any copy
    // under the path that matches (_searchlessMatch), so this one opens.
    const report = core.buildReport(
      healthy({
        currentPrincipal: 'acct-uuid-a',
        shellEntries: [
          { url: 'https://snowdesk.info/map/?r=CH-4115', isPage: true, principal: 'anonymous' },
          { url: 'https://snowdesk.info/map/', isPage: true, principal: 'acct-uuid-a' },
          { url: 'https://snowdesk.info/static/js/a.js', isPage: false },
        ],
        mapDependencies: ['https://snowdesk.info/static/js/a.js'],
      }),
      {},
    );
    expect(row(report, 'app-opens').status).toBe('yes');
  });

  it('judges the bare page ahead of an older query copy this account is served', () => {
    // 30 Nov 2026: a /map/?… copy saved before 5 Nov sat first in the
    // cache, stamped for the same account. The worker serves the bare
    // page first when it matches (_searchlessMatch), so that is the app.
    const entries = [
      { url: 'https://snowdesk.info/map/?d=2026-11-01', isPage: true, principal: 'acct-uuid-a' },
      { url: 'https://snowdesk.info/map/', isPage: true, principal: 'acct-uuid-a' },
    ];
    expect(core.mapPageEntry(entries, '/map/', 'acct-uuid-a')).toBe(entries[1]);
  });

  it('judges a query copy when the bare page belongs to another account', () => {
    const entries = [
      { url: 'https://snowdesk.info/map/', isPage: true, principal: 'acct-uuid-b' },
      { url: 'https://snowdesk.info/map/?r=CH-4115', isPage: true, principal: 'acct-uuid-a' },
    ];
    expect(core.mapPageEntry(entries, '/map/', 'acct-uuid-a')).toBe(entries[1]);
    expect(core.mapPageEntry([], '/map/', 'acct-uuid-a')).toBeNull();
  });

  it('names the searchless page when no copy belongs to this account', () => {
    const report = core.buildReport(
      healthy({
        currentPrincipal: 'acct-uuid-a',
        shellEntries: [
          { url: 'https://snowdesk.info/map/?r=CH-4115', isPage: true, principal: 'unknown' },
          { url: 'https://snowdesk.info/map/', isPage: true, principal: 'anonymous' },
        ],
      }),
      {},
    );
    expect(row(report, 'app-opens').reason).toBe('principal');
    expect(row(report, 'app-opens').stamped).toBe('anonymous');
  });

  it('refuses a page whose own modules are not cached', () => {
    // The false green this row existed to prevent and did not. A device
    // holding the HTML and none of the JavaScript it boots from opens to
    // a blank frame, which to the person holding the phone is a page that
    // did not open — and the row used to pass on a count of ANY cached
    // script, which the two precached audit modules make true everywhere.
    const report = core.buildReport(
      healthy({
        shellEntries: [
          { url: 'https://snowdesk.info/map/', isPage: true, principal: 'anonymous' },
          { url: 'https://snowdesk.info/static/js/offline_audit.js', isPage: false },
          { url: 'https://snowdesk.info/static/js/offline_audit_core.js', isPage: false },
        ],
        mapDependencies: ['https://snowdesk.info/static/js/map.abc.js'],
      }),
      {},
    );
    expect(row(report, 'app-opens').status).toBe('blocked');
    expect(row(report, 'app-opens').reason).toBe('scripts');
    expect(row(report, 'app-opens').missing).toEqual(['https://snowdesk.info/static/js/map.abc.js']);
  });

  it('names the cause and the missing scripts in the copied text', () => {
    // A pasted "No" could not say whether the page or a script was the
    // gap (staging, Android, 2026-11-03).
    const report = core.buildReport(
      healthy({
        shellEntries: [{ url: 'https://snowdesk.info/map/', isPage: true, principal: 'anonymous' }],
        mapDependencies: ['https://snowdesk.info/static/bundles/map.bundle.abc.js'],
      }),
      {},
    );
    const text = core.reportText(report, {});
    expect(text).toMatch(/\[blocked\] .*: .* \(scripts\)/);
    expect(text).toContain('      missing: /static/bundles/map.bundle.abc.js');
  });

  it('refuses a page whose body could not be read', () => {
    // Unreadable is not verified. No rather than unknown, because warming
    // overwrites the entry — so the remedy this report offers still
    // applies, and a reader told No and given a working button is better
    // served than one told Yes about a page nobody could check.
    const report = core.buildReport(healthy({ mapDependencies: null }), {});

    expect(row(report, 'app-opens').status).toBe('blocked');
    expect(row(report, 'app-opens').reason).toBe('unreadable');
  });

  it('answers unknown for a page that names nothing on a device holding nothing', () => {
    // `missingFrom`'s rule, applied to a page instead of an area: an empty
    // claim is not a pass. The same three-row resolution the download rows
    // answer to.
    const report = core.buildReport(
      healthy({
        shellEntries: [
          { url: 'https://snowdesk.info/map/', isPage: true, principal: 'anonymous' },
        ],
        mapDependencies: [],
      }),
      {},
    );

    expect(row(report, 'app-opens').status).toBe('unknown');
  });

  it('refuses an entry with no stamp at all', () => {
    // Written before SNOW-624, or by a path that did not stamp. The
    // worker will never serve it, so reporting it as saved would be the
    // same lie pointing the other way.
    const report = core.buildReport(
      healthy({
        shellEntries: [{ url: 'https://snowdesk.info/map/', isPage: true, principal: null }],
      }),
      {},
    );
    expect(row(report, 'app-opens').status).toBe('blocked');
  });

  it("treats a null current principal as 'anonymous'", () => {
    expect(core.principalMatches('anonymous', null)).toBe(true);
    expect(core.principalMatches('unknown', 'unknown')).toBe(false);
  });
});

describe('degraded readings', () => {
  it('builds a report from nothing at all rather than throwing', () => {
    const report = core.buildReport(undefined, undefined);
    expect(report.sections.length).toBeGreaterThan(0);
    expect(report.verdict.status).toBe('fail');
  });

  it('reports an unreadable database as unknown, never as No', () => {
    const report = core.buildReport(healthy({ dbAvailable: false }), {});
    ['saved-places', 'routes', 'reports', 'weather'].forEach((id) => {
      expect(row(report, id).status).toBe('unknown');
    });
  });

  it("a guest's own saves are saved places, with nothing cached (SNOW-1760)", () => {
    const places = (stores) => row(core.buildReport(healthy({ overlays: {}, stores }), {}), 'saved-places').status;
    expect(places({ 'data:favourites': 0, 'data:device_saves': 2 })).toBe('yes');
    expect(places({ 'data:favourites': 0, 'data:device_saves': 0 })).not.toBe('yes');
  });
});

describe('the tally', () => {
  it('counts Yes and No, and leaves unknown out of both', () => {
    // A reading that could not be taken is not a capability this device
    // has or lacks, and counting it either way would be a claim the
    // report cannot support.
    const counts = core.countChecks([
      {
        id: 'a',
        title: 'a',
        checks: [
          { id: '1', label: '', value: '', status: 'yes' },
          { id: '2', label: '', value: '', status: 'no' },
          { id: '3', label: '', value: '', status: 'blocked' },
          { id: '4', label: '', value: '', status: 'unknown' },
          { id: '5', label: '', value: '', status: 'pending' },
        ],
      },
    ]);
    // SNOW-1059: the total used to be 5 here — every "—" read as a No.
    expect(counts).toEqual({ total: 3, yes: 1, no: 2 });
  });

  it('gives a total of answered rows only, as the report paints it', () => {
    // The staging case: an empty saved-places reading answers "—", and the
    // line must read "n of (rows - 1)", not "n of rows".
    const report = core.buildReport(healthy({ dbAvailable: false }), {});
    const rows = report.sections.flatMap((section) => section.checks);
    const answered = rows.filter((check) => ['yes', 'no', 'blocked'].includes(check.status));
    expect(rows.some((check) => check.status === 'unknown')).toBe(true);
    expect(report.counts.total).toBe(answered.length);
    expect(report.counts.total).toBeLessThan(rows.length);
  });
});

describe('the summary paragraph', () => {
  const COPY = {
    'note-no-routes': 'none of your routes has been loaded here',
    'effect-ratings': 'will show no danger ratings',
    'effect-shapes': 'will draw no region outlines',
    'group-open-map-lead': 'Without a signal the app %(effects)s.',
    'group-open-map-remedy': 'Opening the map once while connected fixes %(count)s.',
    'note-not-persisted': 'downloads are not protected from browser cleanup',
    'note-no-weather': 'the weather overlay has not been opened here',
    'notes-sentence': 'Also worth knowing: %(notes)s.',
    'list-pair': '%(first)s and %(last)s',
    'list-join': '%(first)s, %(rest)s',
    'count-one': 'it',
    'count-two': 'both',
    'count-many': 'all of them',
  };

  it('says one shared remedy once, however many capabilities share it', () => {
    // The whole reason the rows lost their explanations. Two Nos with one
    // fix used to print that fix twice and leave the reader to notice it
    // was the same one.
    const report = core.buildReport(
      healthy({
        shellEntries: [
          { url: 'https://snowdesk.info/map/', isPage: true, principal: 'anonymous' },
          { url: 'https://snowdesk.info/a.js', isPage: false },
          { url: 'https://snowdesk.info/a.css', isPage: false },
        ],
        mapDependencies: ['https://snowdesk.info/a.js', 'https://snowdesk.info/a.css'],
      }),
      COPY,
    );

    expect(report.summary).toContain(
      'Without a signal the app will show no danger ratings and will draw no region outlines.',
    );
    expect(report.summary).toContain('Opening the map once while connected fixes both.');
  });

  it('says nothing at all under a verdict that names a blocking failure', () => {
    // Nothing below a blocked critical row is reachable, so nothing below
    // it is worth advising on. A device with no service worker was being
    // told to open the map once while connected to fix its styling — true
    // in the abstract, useless in the specific.
    const report = core.buildReport(
      healthy({
        serviceWorker: { supported: true, registered: false, controlled: false },
      }),
      COPY,
    );
    expect(report.verdict.status).toBe('fail');
    expect(report.summary).toBe('');
  });

  it('never repeats what the verdict already said', () => {
    // The verdict names the primary failure; saying it again three lines
    // later is how a summary starts reading like an error log.
    const report = core.buildReport(
      healthy({
        overlays: {
          favourites: { features: 2, principal: null },
          community_reports: { features: 3 },
          routes: { features: 1, principal: null },
        },
      }),
      Object.assign({}, COPY, { 'verdict-partial': 'Not everything is here.' }),
    );
    expect(report.verdict.text).toBe('Not everything is here.');
    expect(report.summary).not.toContain('Not everything is here');
    expect(report.summary).toContain('the weather overlay has not been opened here');
  });

  it('is empty when the verdict is the whole truth', () => {
    const report = core.buildReport(healthy(), COPY);
    expect(report.verdict.status).toBe('ok');
    expect(report.summary).toBe('');
  });

  it('caps the loose clauses, so the paragraph never becomes an inventory', () => {
    // Every No contributing a clause produced a six-line run-on — which
    // is what the table already is, and what this paragraph exists not to
    // be. The rest are one line up, spelled out, in the log.
    const report = core.buildReport({ dbAvailable: true, stores: {} }, COPY);
    const clauses = (report.summary.match(/,/g) || []).length;
    expect(clauses).toBeLessThanOrEqual(2);
  });
});

describe('prose helpers', () => {
  const T = { 'list-pair': '%(first)s and %(last)s', 'list-join': '%(first)s, %(rest)s' };

  it.each([
    [[], ''],
    [['a'], 'a'],
    [['a', 'b'], 'a and b'],
    [['a', 'b', 'c'], 'a, b and c'],
  ])('joins %s', (items, expected) => {
    expect(core.joinList(items, T)).toBe(expected);
  });

  it('keeps the space after the comma, which a bare separator could not', () => {
    // `pwaStrings.read` collapses and trims every value it reads back, so
    // a separator of ", " arrives as "," and the list runs together. The
    // space survives here because it is in the middle of a template.
    expect(core.joinList(['a', 'b', 'c'], T)).toContain(', ');
  });

  it('quantifies a shared remedy by how many things it fixes', () => {
    const t = {
      'count-one': 'it',
      'count-two': 'both',
      'count-many': 'all of them',
    };
    expect(core.quantify(1, t)).toBe('it');
    expect(core.quantify(2, t)).toBe('both');
    expect(core.quantify(4, t)).toBe('all of them');
  });
});

describe('missingFrom', () => {
  // The same contract as pwaBasemapDownloadCore.missingRenderDependencies,
  // which this deliberately restates rather than imports — see the
  // function's own docstring. These are the cases both must agree on.
  it('answers [] for an empty list, which means unknown and not a pass', () => {
    expect(core.missingFrom([], ['a'])).toEqual([]);
  });

  it('preserves order and deduplicates', () => {
    expect(core.missingFrom(['b', 'a', 'b'], new Set(['a']))).toEqual(['b']);
  });

  it('ignores non-string entries rather than reporting them missing', () => {
    expect(core.missingFrom(['a', null, ''], ['a'])).toEqual([]);
  });
});

describe('entry classification', () => {
  it.each([
    ['https://snowdesk.info/', 'page'],
    ['https://snowdesk.info/ch-4115/martigny/', 'page'],
    ['https://snowdesk.info/static/js/map.abc123.js', 'script'],
    ['https://snowdesk.info/static/css/output.abc.css', 'style'],
    ['https://snowdesk.info/api/ratings/?country=CH', 'feed'],
    ['https://snowdesk.info/static/fonts/x.woff2', 'font'],
    ['https://snowdesk.info/static/icons/pwa/icon-192.png', 'image'],
  ])('classifies %s as %s', (url, expected) => {
    expect(core.classifyEntry(url)).toBe(expected);
  });
});

describe('the text form', () => {
  it('leads with the verdict and the tally, then the whole log', () => {
    const report = core.buildReport(healthy(), {});
    const text = core.reportText(report, {
      url: 'https://snowdesk.info/account/settings/',
    });
    expect(text).toContain(report.verdict.text);
    expect(text).toContain('available offline');
    // A row's label, from the log. (An area name was asserted here until
    // SNOW-1308 moved the per-area rows to the panels.)
    expect(text).toContain(row(report, 'app-opens').label);
    // Spelled out rather than coloured: a pasted report has no CSS, and
    // this is the only way the data leaves the device.
    expect(text).toContain('[yes]');
  });
});

// SNOW-1487: what each area's last sync did not finish is in the copy.
describe('the sync steps in the text form', () => {
  const area = (name, steps) => ({
    id: 'custom-' + name,
    kind: 'custom',
    name: name,
    deps: [],
    verified: { at: '2026-09-11T07:00:00.000Z', map: 'yes', steps: steps },
  });

  it('lists each step with its reason, its counts and the space it needed', () => {
    const r = healthy();
    r.areas = r.areas.concat([
      area('Verbier', [
        { step: 'basemap', reason: 'network', done: 212, total: 528, neededMb: 30, freeMb: null },
        { step: 'terrain', reason: 'budget', done: 0, total: 40, neededMb: 12, freeMb: 3 },
      ]),
      area('Zermatt', []),
    ]);
    const report = core.buildReport(r, {});
    const text = core.reportText(report, {});

    expect(report.areaSteps).toEqual([{ name: 'Verbier', steps: expect.any(Array) }]);
    expect(text).toContain('## sync steps that did not finish');
    expect(text).toContain('  Verbier: basemap network 212/528 (needs 30 MB)');
    expect(text).toContain('  Verbier: terrain budget 0/40 (needs 12 MB, 3 MB free)');
    expect(text).not.toContain('Zermatt:');
  });

  it('adds no section when every sync finished', () => {
    const text = core.reportText(core.buildReport(healthy(), {}), {});
    expect(text).not.toContain('sync steps');
  });

  it('writes a stopped step with nothing measured as its name and reason', () => {
    expect(core.stepLine({ step: 'content', reason: 'interrupted', done: 0, total: 0 })).toBe(
      'content interrupted',
    );
  });
});

describe('the missing line', () => {
  it('lists paths and counts what it leaves out', () => {
    const urls = Array.from({ length: 12 }, (_, i) => `https://snowdesk.info/static/js/m${i}.js`);
    const line = core.missingLine(urls);
    expect(line.startsWith('/static/js/m0.js, /static/js/m1.js')).toBe(true);
    expect(line).toContain('/static/js/m9.js and 2 more');
    expect(line).not.toContain('m10');
  });

  it('is empty when nothing is missing', () => {
    expect(core.missingLine([])).toBe('');
    expect(core.missingLine(undefined)).toBe('');
  });
});

describe('byte formatting', () => {
  it.each([
    [0, '—'],
    [512, '512 B'],
    [2048, '2 KB'],
    [5 * 1024 * 1024, '5.0 MB'],
    [50 * 1024 * 1024, '50 MB'],
    [null, '—'],
  ])('formats %s as %s', (input, expected) => {
    expect(core.formatBytes(input)).toBe(expected);
  });
});

describe('readings that could not be taken', () => {
  /*
   * The collector is time-bounded (see `bounded` in offline_audit.js),
   * which turns a device whose storage hangs into a device with missing
   * readings. The rule those readings meet here is the report's oldest
   * one: an absence of evidence is `unknown`, never a No.
   *
   * It matters more here than anywhere else in the file. "The app will
   * not open without a signal" is the loudest thing this panel can say,
   * and saying it over an app that opens perfectly well — because a read
   * overran on a busy phone — would cost the report every bit of the
   * credibility it exists to earn.
   */

  it('answers every cache-read row unknown when Cache Storage did not answer', () => {
    const report = core.buildReport(
      healthy({ cachesReadable: false, shellEntries: [], mapDependencies: null }),
      {},
    );

    [
      'app-opens',
      'app-looks-right',
      'danger-ratings',
      'region-shapes',
      'bulletins',
    ].forEach((id) => {
      expect(row(report, id).status).toBe('unknown');
    });
    // And it must not read as an all-clear either: unknowns downgrade the
    // verdict, they do not pass.
    expect(report.verdict.status).not.toBe('ok');
  });

  it('costs only the page rows when the listing was fine and a page was not', () => {
    // The narrower flag. A `match` or a body that did not come back says
    // nothing about the boot feeds, which are answered from the entry
    // URLs alone — blanking those too would turn one unread body into
    // five dashes.
    const report = core.buildReport(healthy({ shellPartial: true }), {});

    expect(row(report, 'app-opens').status).toBe('unknown');
    expect(row(report, 'bulletins').status).toBe('unknown');
    expect(row(report, 'danger-ratings').status).toBe('yes');
    expect(row(report, 'region-shapes').status).toBe('yes');
  });

  it('does not accuse a download of being gone when its bucket did not answer', () => {
    // The worst false negative available: "nothing is stored, download it
    // again" about 200 MB the user chose on purpose and still has.
    const report = core.buildReport(
      healthy({
        areas: [
          {
            id: 'region-ch-4115',
            kind: 'region',
            name: 'Martigny',
            basemapKey: 'openfreemap',
            deps: ['https://t/style.json'],
            bucketPresent: false,
            bucketReadable: false,
            entries: [],
          },
        ],
      }),
      {},
    );

    // SNOW-1308: the area's answer is its panel's map stage now.
    expect(report.sections.length).toBeGreaterThan(0);
    const area = areaAnswer({
      id: 'region-ch-4115',
      kind: 'region',
      deps: ['https://t/style.json'],
      bucketPresent: false,
      bucketReadable: false,
      entries: [],
    });
    expect(area.status).toBe('unknown');
    expect(area.reason).toBe('unreadable');
    // And the panel's verdict is "Can't tell", never a remedy.
    const [panel] = panels(
      healthy({
        areas: [
          {
            id: 'region-ch-4115',
            kind: 'region',
            name: 'Martigny',
            deps: ['https://t/style.json'],
            bucketPresent: false,
            bucketReadable: false,
            entries: [],
          },
        ],
      }),
    );
    expect(panel.verdict).toBe('unknown');
  });

  it('still calls a genuinely empty bucket missing', () => {
    // The guard above must not swallow the finding the feature was built
    // for: a bucket that was read, and is empty, is a broken download.
    const report = core.buildReport(
      healthy({
        areas: [
          {
            id: 'region-ch-4115',
            kind: 'region',
            name: 'Martigny',
            basemapKey: 'openfreemap',
            deps: ['https://t/style.json'],
            bucketPresent: false,
            bucketReadable: true,
            entries: [],
          },
        ],
      }),
      {},
    );

    expect(report.sections.length).toBeGreaterThan(0);
    expect(
      areaAnswer({
        id: 'region-ch-4115',
        kind: 'region',
        deps: ['https://t/style.json'],
        bucketPresent: false,
        bucketReadable: true,
        entries: [],
      }).reason,
    ).toBe('missing');
  });

  it('says in the summary why some rows are dashes', () => {
    const report = core.buildReport(
      healthy({
        cachesReadable: false,
        shellEntries: [],
        mapDependencies: null,
        degraded: { timedOut: ['caches.keys'], latched: true },
      }),
      { 'note-storage-slow': 'storage stopped answering' },
    );

    // Leading, not appended: a reader who does not know the report is
    // partial reads a partial report as a complete one.
    expect(report.summary.indexOf('storage stopped answering')).toBe(0);
  });

  it('carries what did not answer into the copied report', () => {
    // The only route this evidence has off a phone with no devtools.
    const report = core.buildReport(
      healthy({
        degraded: { timedOut: ['indexeddb.open', 'caches.keys'], latched: true },
      }),
      {},
    );

    const text = core.reportText(report, {});
    expect(text).toContain('indexeddb.open');
    expect(text).toContain('caches.keys');
  });
});

describe('a collection that threw', () => {
  /*
   * `run()` is called unawaited from a click handler, so a throw was an
   * unhandled rejection nobody on a phone could see, and the panel kept
   * its skeleton and its "Checking…" for ever. It now paints a report
   * about the failure — which means the report must not diagnose a device
   * it never read.
   */

  it('answers nothing at all rather than guessing', () => {
    const report = core.buildReport({ failure: 'TypeError: boom' }, {});

    report.sections.forEach((section) => {
      section.checks.forEach((check) => {
        expect(check.status).toBe('unknown');
      });
    });
  });

  it('does not tell a working device its offline support is missing', () => {
    // The specific danger: with no readings, `serviceWorker` is absent and
    // the row would otherwise have read "offline mode has not been set up
    // on this device" — a confident, wrong diagnosis of a worker that is
    // running, produced by a check that never ran.
    const report = core.buildReport(
      { failure: 'TypeError: boom' },
      { 'verdict-failed': 'could not run' },
    );

    expect(row(report, 'offline-support').status).toBe('unknown');
    expect(report.verdict.status).toBe('fail');
    expect(report.verdict.text).toBe('could not run');
  });

  it('names the failure in the copied report', () => {
    const report = core.buildReport({ failure: 'TypeError: boom' }, {});

    expect(core.reportText(report, {})).toContain('TypeError: boom');
  });
});

describe('the network-use row and the lock-out it diagnoses (SNOW-922)', () => {
  /*
   * The reading this block is about was collected from the day the report
   * shipped and consumed by nothing. The consequence was precise: a
   * device stranded by the account menu's Offline mode switch got a
   * report that never mentioned the mode, and a verdict telling it to
   * "open the map once while connected" — the one action that mode makes
   * impossible, since the worker refuses the network whatever the radio
   * is doing.
   *
   * It was also misread in the other direction. The row above this one
   * was labelled "Offline mode is on" and answers from
   * `serviceWorker.controlled`, so its green Yes read as confirmation of
   * the switch. It is `offline-support` now, and the switch has its own
   * row.
   */

  it('answers Yes when nothing is stopping the app calling the server', () => {
    const report = core.buildReport(healthy({ networkMode: 'auto' }), {});
    expect(row(report, 'network-use').status).toBe('yes');
  });

  it('treats a device that has never set a mode as auto', () => {
    // A missing row genuinely means nobody has ever changed the mode.
    const report = core.buildReport(healthy({ networkMode: null }), {});
    expect(row(report, 'network-use').status).toBe('yes');
  });

  it('answers unknown rather than Yes when the database would not open', () => {
    // The standing rule: a reading that could not be taken is `unknown`.
    // An unreadable database cannot tell "never set" from "set to
    // forced", and the second of those is the state this row exists for.
    const report = core.buildReport(healthy({ dbAvailable: false, networkMode: null }), {});
    expect(row(report, 'network-use').status).toBe('unknown');
  });

  it('tells the user’s own mode apart from the worker’s latch', () => {
    // Two states, two remedies: one is a switch to press, the other lifts
    // itself when a probe finds a route. They never share a clause.
    // SNOW-1483: both are information, never a No.
    const forced = core.buildReport(healthy({ networkMode: 'offline-forced' }), {});
    expect(row(forced, 'network-use').status).toBe('info');
    expect(row(forced, 'network-use').reason).toBe('forced');
    expect(row(forced, 'network-use').value).toBe('answer-info-forced');

    const latched = core.buildReport(healthy({ networkMode: 'offline' }), {});
    expect(row(latched, 'network-use').status).toBe('info');
    expect(row(latched, 'network-use').reason).toBe('latched');
    expect(row(latched, 'network-use').value).toBe('answer-info-latched');
  });

  it('is not critical: a forced mode over a saved app is working as asked', () => {
    // The point of the mode. Someone who turned it on deliberately, on a
    // device whose app is saved, is getting what they wanted — so the
    // verdict must not call it a failure, nor anything short of the
    // all-clear (SNOW-1483, Hugo's plane test of 8 Nov 2026: "13 of 14").
    const auto = core.buildReport(healthy({ networkMode: 'auto' }), {});
    expect(auto.verdict.text).toBe('verdict-ok');
    for (const mode of ['offline-forced', 'offline']) {
      const report = core.buildReport(healthy({ networkMode: mode }), {});
      expect(row(report, 'network-use').status).toBe('info');
      expect(report.verdict).toEqual(auto.verdict);
      // Said, never counted: the tally is the one without the row.
      expect(report.counts).toEqual({ total: auto.counts.total - 1, yes: auto.counts.yes - 1, no: 0 });
    }
  });

  it('keeps the mode’s sentence in the summary, as information', () => {
    const report = core.buildReport(healthy({ networkMode: 'offline-forced' }), {
      'notes-sentence': 'Also worth knowing: %(notes)s.',
      'note-network-forced': 'Offline mode is on',
    });
    expect(report.summary).toContain('Offline mode is on');
  });

  it('names the forced mode as the blocker when the app is not saved either', () => {
    // The trap, and the whole reason for this block. Both halves have to
    // be true: no network by instruction AND no page to open instead.
    const report = core.buildReport(
      healthy({
        networkMode: 'offline-forced',
        shellEntries: [],
        mapDependencies: null,
      }),
      { 'verdict-forced-lockout': 'switch it off' },
    );

    expect(row(report, 'app-opens').status).toBe('blocked');
    expect(report.verdict.status).toBe('fail');
    expect(report.verdict.text).toBe('switch it off');
  });

  it('does not give that verdict for a merely latched worker', () => {
    // A latch is the worker's own guess from three read-path timeouts,
    // and it lifts itself. Telling the reader to press a switch for it
    // would be advice for a state that may already be gone.
    const report = core.buildReport(
      healthy({ networkMode: 'offline', shellEntries: [], mapDependencies: null }),
      { 'verdict-no-page': 'open the map once while connected' },
    );

    expect(report.verdict.text).toBe('open the map once while connected');
  });

  it('still prefers the no-worker verdict, which nothing below is reachable past', () => {
    const report = core.buildReport(
      healthy({
        networkMode: 'offline-forced',
        serviceWorker: { supported: true, registered: false, controlled: false },
        shellEntries: [],
        mapDependencies: null,
      }),
      { 'verdict-no-worker': 'not set up yet' },
    );

    expect(report.verdict.text).toBe('not set up yet');
  });
});

describe('the passive browsing cache (SNOW-1058)', () => {
  /*
   * Reported from staging: `/offline/` said "there is no map to show" and
   * "Swisstopo (CH) map (on screen): No" while the map was drawing
   * Swisstopo offline behind it. The report looked for a style only in
   * the DOWNLOAD buckets, and the map was drawing from
   * `snowdesk-basemap-v1`, the cache browsing fills.
   *
   * The gate is the style AND at least one of its tiles. The style alone
   * draws a background and nothing else (SNOW-722), so it stays a No.
   */
  const SWISSTOPO = 'https://vectortiles.geo.admin.ch/styles/ch.swisstopo.basemap-winter.vt/style.json';
  const TILEJSON = 'https://vectortiles.geo.admin.ch/tiles/ch.swisstopo.base.vt/v1.0.0/tiles.json';
  const STYLE = {
    version: 8,
    sources: {
      base: { type: 'vector', url: TILEJSON },
      relief: {
        type: 'raster-dem',
        tiles: ['https://terrain.example/dem/{z}/{x}/{y}.png'],
      },
      places: { type: 'geojson', data: 'https://snowdesk.info/api/places.geojson' },
    },
  };
  const TILEJSONS = {
    [TILEJSON]: {
      tiles: [
        'https://vectortiles0.geo.admin.ch/tiles/ch.swisstopo.base.vt/v1.0.0/{z}/{x}/{y}.pbf',
        'https://vectortiles1.geo.admin.ch/tiles/ch.swisstopo.base.vt/v1.0.0/{z}/{x}/{y}.pbf',
      ],
    },
  };
  const COPY = {
    'basemap-swisstopo_winter': 'Swisstopo (CH)',
    'note-basemap-browsed-only': 'the %(name)s map is only what you have browsed',
    'note-basemap-style-only': 'only the %(name)s map style is saved',
    'note-basemap-unstyled': 'the %(name)s map style is not saved',
    'note-basemap-downloads-only': 'outside your downloads the %(name)s map is browsed',
    'notes-sentence': 'Also worth knowing: %(notes)s.',
  };

  /** No downloads, on Swisstopo, with the passive cache reading `state`. */
  function browsing(state, overrides) {
    return healthy(
      Object.assign(
        {
          selectedBasemap: 'swisstopo_winter',
          areas: [],
          browsed: { swisstopo_winter: state },
        },
        overrides || {},
      ),
    );
  }

  describe('pageBasemaps', () => {
    it('reads each picker button’s style URL', () => {
      const html = [
        '<div id="map" data-default-basemap-key="ign_plan"></div>',
        '<button type="button" data-basemap-key="ign_plan"',
        '  data-basemap-url="https://tiles.openfreemap.org/styles/liberty?v=1&amp;x=2"',
        '  aria-checked="false"></button>',
        `<button data-basemap-key="swisstopo_winter" data-basemap-url="${SWISSTOPO}"></button>`,
      ].join('\n');

      expect(core.pageBasemaps(html).urls).toEqual({
        // Unescaped: the attribute's `&amp;` is not the URL the map fetched.
        ign_plan: 'https://tiles.openfreemap.org/styles/liberty?v=1&x=2',
        swisstopo_winter: SWISSTOPO,
      });
    });

    it('ignores a swatch that carries a key and no URL', () => {
      // The downloads sheet's colour swatches carry `data-basemap-key` and
      // nothing else; a swatch is not a catalogue entry, and must not
      // shadow the picker button that is.
      const html = [
        '<span data-group-swatch data-basemap-key="swisstopo_winter"></span>',
        `<button data-basemap-key="swisstopo_winter" data-basemap-url="${SWISSTOPO}"></button>`,
        '<span data-basemap-key="ign_plan"></span>',
      ].join('\n');

      const catalogue = core.pageBasemaps(html);
      expect(catalogue.urls).toEqual({ swisstopo_winter: SWISSTOPO });
      expect(catalogue.keys).toEqual(['swisstopo_winter', 'ign_plan']);
    });
  });

  describe('tileTemplatesForStyle', () => {
    it('takes a source’s inline tiles, cut at the first placeholder', () => {
      expect(
        core.tileTemplatesForStyle(
          { sources: { r: { type: 'raster', tiles: ['https://a.example/r/{z}/{x}/{y}.png'] } } },
          {},
        ),
      ).toEqual(['https://a.example/r/']);
    });

    it('reads a TileJSON-declared source through its cached TileJSON, every host', () => {
      expect(core.tileTemplatesForStyle(STYLE, TILEJSONS, SWISSTOPO)).toEqual([
        'https://vectortiles0.geo.admin.ch/tiles/ch.swisstopo.base.vt/v1.0.0/',
        'https://vectortiles1.geo.admin.ch/tiles/ch.swisstopo.base.vt/v1.0.0/',
        'https://terrain.example/dem/',
      ]);
    });

    it('falls back to the source’s site when its tiles cannot be resolved', () => {
      // basemap.at's ESRI root.json: the source `url` is the service root,
      // relative to the style, and map.js builds the tile path itself.
      const style = { sources: { esri: { type: 'vector', url: '../../' } } };
      const tileJsons = { '../../': { name: 'not a TileJSON' } };
      expect(
        core.tileTemplatesForStyle(
          style,
          tileJsons,
          'https://mapsneu.wien.gv.at/basemapvectorneu/root.json',
        ),
      ).toEqual(['site:wien.gv.at/']);
    });

    it('falls back to the site when the TileJSON is not cached at all', () => {
      expect(core.tileTemplatesForStyle(STYLE, {}, SWISSTOPO)).toEqual([
        'site:geo.admin.ch/tiles/ch.swisstopo.base.vt/v1.0.0/',
        'https://terrain.example/dem/',
      ]);
    });

    it('returns nothing for a style with no tile sources', () => {
      expect(core.tileTemplatesForStyle({ sources: {} }, {})).toEqual([]);
      expect(core.tileTemplatesForStyle(null, {})).toEqual([]);
    });
  });

  describe('browsedState', () => {
    const TILE = 'https://vectortiles1.geo.admin.ch/tiles/ch.swisstopo.base.vt/v1.0.0/9/267/180.pbf';

    it('counts a sibling tile host when the TileJSON is not cached (site fallback)', () => {
      // The reviewer's case: the TileJSON sits on `vectortiles`, the tiles
      // on `vectortiles0`-`4`. An exact-origin fallback read this as
      // style-only — a confident No over a map that draws.
      expect(core.browsedState(STYLE, {}, [SWISSTOPO, TILE], SWISSTOPO)).toBe('tiles');
    });

    it('keeps the site fallback to its source’s directory, not the whole domain', () => {
      // Codex on #1025: other swisstopo rasters are on geo.admin.ch too, and
      // their tiles can sit in the same passive cache — the slope overlay's
      // did until SNOW-1073 removed it, and a device that viewed it may
      // still hold some. With the TileJSON missing, a domain-only fallback
      // read one of them as Swisstopo ground.
      const raster =
        'https://wmts.geo.admin.ch/1.0.0/ch.swisstopo.pixelkarte-farbe/default/current/3857/14/8500/5800.jpeg';
      expect(core.browsedState(STYLE, {}, [SWISSTOPO, raster], SWISSTOPO)).toBe('style-only');
    });

    it('does not read a terrain-class tile as the basemap sharing its host (SNOW-1072)', () => {
      // tiles.snowdesk-data.info serves the self-hosted OpenFreeMap basemap
      // and the terrain filter's class tiles side by side. A class tile is
      // tile-shaped, and a download that includes terrain data pins them;
      // only the directory keeps one from passing as basemap ground.
      const selfHosted = 'https://tiles.snowdesk-data.info/styles/liberty';
      const style = {
        sources: {
          openmaptiles: {
            type: 'vector',
            tiles: ['https://tiles.snowdesk-data.info/tiles/20260906/{z}/{x}/{y}.mvt'],
          },
        },
      };
      const classTile = 'https://tiles.snowdesk-data.info/terrain-class/v2/14/8512/5820.png';
      expect(core.browsedState(style, {}, [selfHosted, classTile], selfHosted)).toBe('style-only');
    });

    it('keeps the site fallback to its own site', () => {
      const other = 'https://tiles.openfreemap.org/planet/20260906_080001_pt/9/267/180.pbf';
      expect(core.browsedState(STYLE, {}, [SWISSTOPO, other], SWISSTOPO)).toBe('style-only');
    });

    it('is `tiles` with the style and one of its tiles cached', () => {
      expect(core.browsedState(STYLE, TILEJSONS, [SWISSTOPO, TILEJSON, TILE], SWISSTOPO)).toBe(
        'tiles',
      );
    });

    it('is `style-only` with the style and none of its tiles', () => {
      expect(core.browsedState(STYLE, TILEJSONS, [SWISSTOPO, TILEJSON], SWISSTOPO)).toBe(
        'style-only',
      );
    });

    it('is `none` with no style', () => {
      expect(core.browsedState(null, {}, [TILE], SWISSTOPO)).toBe('none');
    });

    it('counts a tile that carries a query string', () => {
      expect(
        core.browsedState(STYLE, TILEJSONS, [SWISSTOPO, `${TILE}?key=abc`], SWISSTOPO),
      ).toBe('tiles');
    });

    it('does not count a tile from another basemap’s host', () => {
      // The cache is shared by every style the user has previewed. A
      // cached OpenFreeMap tile is not a Swisstopo map.
      const other = 'https://tiles.openfreemap.org/planet/20260101/9/267/180.pbf';
      expect(core.browsedState(STYLE, TILEJSONS, [SWISSTOPO, other], SWISSTOPO)).toBe(
        'style-only',
      );
    });

    it('does not count a document on the tile host as a tile', () => {
      // A sprite or a glyph range on the same host has no numeric triple.
      const sprite = 'https://vectortiles0.geo.admin.ch/tiles/ch.swisstopo.base.vt/v1.0.0/sprite@2x.png';
      expect(core.browsedState(STYLE, TILEJSONS, [SWISSTOPO, sprite], SWISSTOPO)).toBe(
        'style-only',
      );
    });
  });

  describe('the basemap row', () => {
    it('answers Yes, with the browsed caveat, when the cache holds tiles', () => {
      const basemap = row(core.buildReport(browsing('tiles'), COPY), 'basemap:swisstopo_winter');
      expect(basemap.status).toBe('yes');
      expect(basemap.reason).toBe('browsed-only');
      expect(basemap.note).toBe('the Swisstopo (CH) map is only what you have browsed');
    });

    it('answers No when only the style was browsed', () => {
      const basemap = row(
        core.buildReport(browsing('style-only'), COPY),
        'basemap:swisstopo_winter',
      );
      expect(basemap.status).toBe('no');
      expect(basemap.reason).toBe('style-only');
      expect(basemap.note).toBe('only the Swisstopo (CH) map style is saved');
    });

    it('answers No, as before, when nothing was browsed', () => {
      const basemap = row(core.buildReport(browsing('none'), COPY), 'basemap:swisstopo_winter');
      expect(basemap.status).toBe('no');
      expect(basemap.reason).toBe('style');
    });

    it('answers unknown, not No, when the cache read did not come back', () => {
      const basemap = row(core.buildReport(browsing(null), COPY), 'basemap:swisstopo_winter');
      expect(basemap.status).toBe('unknown');
    });

    it('still lets a ready download win over the browsing cache', () => {
      const report = core.buildReport(
        healthy({
          selectedBasemap: 'openfreemap',
          browsed: { openfreemap: 'style-only' },
        }),
        COPY,
      );
      expect(row(report, 'basemap:openfreemap').status).toBe('yes');
      expect(row(report, 'basemap:openfreemap').reason).toBeUndefined();
    });

    it('leaves the downloads-only caveat as it was', () => {
      const report = core.buildReport(
        healthy({
          selectedBasemap: 'x',
          browsed: { x: 'tiles' },
          areas: [
            {
              id: 'r1',
              kind: 'region',
              name: 'M',
              basemapKey: 'x',
              deps: ['https://t/style.json'],
              bucketPresent: true,
              entries: ['https://t/style.json', 'https://t/12/1/1.pbf'],
            },
          ],
        }),
        COPY,
      );
      expect(row(report, 'basemap:x').status).toBe('yes');
      expect(row(report, 'basemap:x').reason).toBe('downloads-only');
    });

    it('still answers unknown when a download bucket did not come back', () => {
      // The ordering is preserved: an unread download is unknown before
      // the browsing cache is consulted at all.
      const report = core.buildReport(
        healthy({
          selectedBasemap: 'x',
          browsed: { x: 'none' },
          areas: [
            {
              id: 'r1',
              kind: 'region',
              name: 'M',
              basemapKey: 'x',
              deps: ['https://t/style.json'],
              bucketPresent: false,
              bucketReadable: false,
              entries: [],
            },
          ],
        }),
        COPY,
      );
      expect(row(report, 'basemap:x').status).toBe('unknown');
    });
  });

  describe('the verdict', () => {
    it('says the map shows what was browsed, and names the download', () => {
      const report = core.buildReport(browsing('tiles'), COPY);
      expect(report.verdict.status).toBe('warn');
      expect(report.verdict.text).toBe('verdict-browsed-only');
    });

    it('does not restate the caveat in the summary under it', () => {
      const report = core.buildReport(browsing('tiles'), COPY);
      expect(report.summary).not.toContain('only what you have browsed');
    });

    it('keeps "no map to show" when only the style was browsed', () => {
      const report = core.buildReport(browsing('style-only'), COPY);
      expect(report.verdict.text).toBe('verdict-no-map');
      // Not covered by the verdict, so the row's own clause still reaches
      // the reader.
      expect(report.summary).toContain('only the Swisstopo (CH) map style is saved');
    });

    it('keeps "no map to show" when nothing was browsed', () => {
      expect(core.buildReport(browsing('none'), COPY).verdict.text).toBe('verdict-no-map');
    });

    it('keeps "no map to show" when the browsed basemap is not the one on screen', () => {
      const report = core.buildReport(
        browsing('none', { browsed: { swisstopo_winter: 'none', ign_plan: 'tiles' } }),
        COPY,
      );
      expect(report.verdict.text).toBe('verdict-no-map');
    });
  });

  it('answers the staging screenshot: nothing downloaded, Swisstopo browsed, Offline mode on', () => {
    const report = core.buildReport(browsing('tiles', { networkMode: 'offline-forced' }), {
      'verdict-browsed-only':
        "The map shows what you have looked at, but nothing is downloaded. Download the map to ensure it isn't overwritten or deleted.",
    });

    expect(row(report, 'basemap:swisstopo_winter').status).toBe('yes');
    expect(row(report, 'app-opens').status).toBe('yes');
    expect(report.verdict.text).toBe(
      "The map shows what you have looked at, but nothing is downloaded. Download the map to ensure it isn't overwritten or deleted.",
    );
  });
});

// SNOW-1138: the report and the Manage downloads sheet read the same
// device two ways. They used to disagree in two places — an orphaned
// bucket the sheet lists as "Incomplete" was invisible here, and an area
// downloaded with terrain data read Yes here while its class tiles were
// missing and the sheet said Incomplete.
describe('agreeing with the Manage downloads sheet (SNOW-1138)', () => {
  const STRINGS = {
    'note-area-orphaned':
      '%(name)s is an unfinished download taking up space, so remove it from the map’s Manage downloads sheet',
    'note-area-incomplete':
      '%(name)s will not draw until you sync it from the map’s Manage downloads sheet',
    'notes-sentence': 'Also, %(notes)s.',
  };
  const CLASS_TILES = ['https://terrain/12/1/1.png', 'https://terrain/12/1/2.png'];

  /** The healthy fixture's region, with overrides. */
  function region(overrides) {
    return Object.assign({}, healthy().areas[1], overrides || {});
  }

  it('lists an orphaned bucket as a No that says to remove it', () => {
    const report = core.buildReport(
      healthy({
        areas: healthy().areas.concat([
          {
            id: 'region-CH-9999',
            kind: 'region',
            type: 'custom',
            orphaned: true,
            name: '',
            basemapKey: null,
            deps: [],
            bucketPresent: true,
            entries: ['https://t/12/9/9.pbf'],
          },
        ]),
      }),
      STRINGS,
    );
    // SNOW-1308: on its own panel, not a report row. Named by its id, as
    // on the sheet; a No; and no Sync — there is no record to sync from.
    expect(ids(report)).not.toContain('area:region-CH-9999');
    const orphan = panels(
      healthy({
        areas: [
          {
            id: 'region-CH-9999',
            kind: 'region',
            type: 'custom',
            orphaned: true,
            name: '',
            basemapKey: null,
            deps: [],
            bucketPresent: true,
            entries: ['https://t/12/9/9.pbf'],
          },
        ],
      }),
    )[0];
    expect(orphan.name).toBe('region-CH-9999');
    expect(orphan.orphaned).toBe(true);
    expect(orphan.stages.map).toEqual({ status: 'no', reason: 'orphaned' });
    expect(orphan.canSync).toBe(false);
  });

  it('never rolls an orphan up into a basemap row', () => {
    const orphanOnly = core.buildReport(
      healthy({
        areas: [
          {
            id: 'custom-x',
            kind: 'custom',
            orphaned: true,
            name: '',
            basemapKey: null,
            deps: [],
            bucketPresent: true,
            entries: ['https://t/12/9/9.pbf'],
          },
        ],
        selectedBasemap: null,
      }),
      STRINGS,
    );
    expect(ids(orphanOnly).filter((id) => id.indexOf('basemap:') === 0)).toEqual([]);
  });

  it('flags an opted-in area whose terrain-class tiles are missing', () => {
    const report = core.buildReport(
      healthy({
        areas: [healthy().areas[0], region({ terrain: true, terrainTiles: CLASS_TILES })],
      }),
      STRINGS,
    );
    expect(report.sections.length).toBeGreaterThan(0);
    // SNOW-1308: the panel's map stage, and its verdict sends the reader to
    // the map's Manage downloads sheet, where class tiles can be fetched.
    const area = region({ terrain: true, terrainTiles: CLASS_TILES });
    expect(areaAnswer(area)).toEqual({ status: 'no', reason: 'incomplete' });
    expect(panels(healthy({ areas: [area] }))[0].verdict).toBe('open-map');
  });

  it('still reads Yes once every class tile is there', () => {
    const area = region({ terrain: true, terrainTiles: CLASS_TILES });
    area.entries = area.entries.concat(CLASS_TILES);
    const report = core.buildReport(
      healthy({ areas: [healthy().areas[0], area] }),
      STRINGS,
    );
    expect(report.sections.length).toBeGreaterThan(0);
    expect(areaAnswer(area).status).toBe('yes');
  });

  it('judges the class tiles even when the record names no dependencies', () => {
    // The sheet appends the class tiles to whatever the three-row rule
    // yields, including its empty UNKNOWN case — they are derived from the
    // ground, not read off `deps`.
    const state = core.areaState(
      region({ deps: [], terrain: true, terrainTiles: CLASS_TILES, entries: ['https://t/12/1/1.pbf'] }),
    );
    expect(state.status).toBe('incomplete');
  });

  it('makes no claim about class tiles it could not derive', () => {
    // Null is static/offline.html, or a deployment with no terrain filter:
    // the area is judged on everything else, exactly as before.
    const report = core.buildReport(
      healthy({
        areas: [healthy().areas[0], region({ terrain: true, terrainTiles: null })],
      }),
      STRINGS,
    );
    expect(report.sections.length).toBeGreaterThan(0);
    expect(areaAnswer(region({ terrain: true, terrainTiles: null })).status).toBe('yes');
  });

  // SNOW-1478: an area holding more than one map is judged on every map.
  it('reads incomplete while a second map lacks a recorded document', () => {
    const area = region({
      basemaps: [
        { key: 'swisstopo_winter', deps: region().deps },
        { key: 'ign_plan', deps: ['https://ofm.example/style.json'] },
      ],
    });
    expect(core.areaState(area).status).toBe('incomplete');
    area.entries = area.entries.concat(['https://ofm.example/style.json']);
    expect(core.areaState(area).status).toBe('ready');
  });

  it('reads a record with no list from its own deps, as before', () => {
    expect(core.areaState(region({ basemaps: null })).status).toBe(core.areaState(region()).status);
  });

  // SNOW-1453: the elevation tiles ride on the same flag, on the same terms.
  const ELEVATION_TILES = ['https://dem/7/66/45.webp', 'https://dem/10/532/360.webp'];

  it('reads incomplete while an elevation tile is missing', () => {
    const area = region({ terrain: true, terrainTiles: [], elevationTiles: ELEVATION_TILES });
    expect(core.areaState(area).status).toBe('incomplete');
    expect(areaAnswer(area)).toEqual({ status: 'no', reason: 'incomplete' });
  });

  it('reads Yes once every elevation tile is there', () => {
    const area = region({ terrain: true, terrainTiles: [], elevationTiles: ELEVATION_TILES });
    area.entries = area.entries.concat(ELEVATION_TILES);
    expect(core.areaState(area).status).toBe('ready');
  });

  it('makes no claim about elevation tiles it could not derive', () => {
    // Null is a reader with no 3D view, whose map pins none.
    expect(core.areaState(region({ terrain: true, elevationTiles: null })).status).toBe('ready');
  });
});

describe('which cached urls need a matching stamp (SNOW-1308 review)', () => {
  it.each([
    ['https://snowdesk.info/trips/11111111-1111-4111-8111-111111111111/', true],
    ['https://snowdesk.info/trips/11111111-1111-4111-8111-111111111111/route.geojson', true],
    [
      'https://snowdesk.info/partials/place-sheet/favourite/22222222-2222-4222-8222-222222222222/?d=2026-09-11',
      true,
    ],
    ['https://snowdesk.info/api/weather/W1/detail/?date=2026-09-11', false],
    ['https://snowdesk.info/partials/region-sheet/ch-4115/?d=2026-09-11', false],
  ])('%s → %s', (url, expected) => {
    expect(core.isPrincipalScoped(url)).toBe(expected);
  });
});

// SNOW-1582: the last download of each area, from its own log, is in the copy.
describe('the downloads section in the text form', () => {
  const run = (overrides) => ({
    id: 7,
    areaId: 'region-CH-4115',
    kind: 'region',
    name: 'Martigny-Verbier',
    startedAt: '2026-11-29T10:00:00.000Z',
    endedAt: '2026-11-29T10:02:00.000Z',
    outcome: 'failed',
    stages: [
      { stage: 'plan', planned: 1, ok: 1, failed: 0, reason: null, failures: [] },
      { stage: 'warm', planned: 520, ok: 519, failed: 1, reason: 'other', failures: [] },
    ],
    failures: [
      { stage: 'warm', path: '/api/ski-tours/abc/feature/', status: 404, kind: 'not-found', detail: 'status' },
    ],
    ...(overrides || {}),
  });

  it('lists the latest run of each area: its stages, each failure, its kind and path', () => {
    const r = healthy();
    r.downloadRuns = [run({ id: 3, outcome: 'ok', failures: [] }), run()];
    const report = core.buildReport(r, {});
    const text = core.reportText(report, {});

    expect(report.lastDownloads).toHaveLength(1);
    expect(report.lastDownloads[0].run.id).toBe(7);
    expect(text).toContain('## last download of each area');
    expect(text).toContain('  Martigny-Verbier: region failed, started 2026-11-29T10:00:00.000Z');
    expect(text).toContain('    plan: 1 of 1');
    expect(text).toContain('    warm: 519 of 520, 1 failed (other)');
    expect(text).toContain('      warm not-found 404 /api/ski-tours/abc/feature/');
  });

  it('adds no section for a device with no download log', () => {
    const text = core.reportText(core.buildReport(healthy(), {}), {});
    expect(text).not.toContain('last download');
  });

  it('never copies a query string', () => {
    const r = healthy();
    r.downloadRuns = [
      run({ failures: [{ stage: 'content-plan', path: '/api/area-items/?bbox=1,2', status: 503, kind: 'server' }] }),
    ];
    const text = core.reportText(core.buildReport(r, {}), {});
    expect(text).toContain('content-plan server 503 /api/area-items/');
    expect(text).not.toContain('bbox');
  });
});
