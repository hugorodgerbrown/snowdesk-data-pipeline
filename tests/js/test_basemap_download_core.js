/*
 * tests/js/test_basemap_download_core.js — Vitest unit tests for
 * static/js/basemap_download_core.js (SNOW-521 rework; SNOW-522 adds the
 * client-side tile-math port for the custom-area download).
 *
 * Covers ``rangesToTileURLs`` (expanding a full basemap_download blob's
 * ``z`` tile-index ranges into ``{z}/{x}/{y}`` URLs) — the one pure
 * function left after SNOW-521's per-region rework moved tile enumeration
 * and byte-estimate arithmetic server-side
 * (``apps/regions/services/basemap_tiles.py``), and now the oracle the
 * whole download path is checked against, since SNOW-615 deleted
 * ``centreTileURL`` as dead — plus, from SNOW-522,
 * ``lonLatToTile``/``tileRangesForBBox``/``tileCount``/``centreTile``/
 * ``buildBlob``, a deliberate re-port of that same Python module's pure
 * functions for the custom-area control (a user-drawn bbox has no stable
 * ID to precompute against server-side — see the JS module's header for
 * the full rationale).
 *
 * SNOW-566 adds ``budgetScaleForBBox`` — the frame-sizing solve, which
 * unlike everything else here is client-only and has no Python twin to
 * stay honest against. Its tests are property-shaped rather than
 * golden-vector-shaped, because the properties ARE the fix: the frame
 * juddered because the size it was given moved with the box's alignment
 * to the tile grid, so what has to be asserted is that the answer now
 * depends on the box's SIZE alone, changes smoothly with it, and still
 * never buys more tiles than the ceiling allows.
 *
 * The ``describe('buildBlob (golden vector)', ...)`` block below is the
 * JS twin of ``tests/regions/services/test_basemap_tiles.py``'s
 * ``test_build_blob_golden_vector_matches_js_twin`` — same bbox, same
 * band, same hand-checked expected ranges/count/mb/centre_tile. Keeping
 * both assertions in one place each, cross-referencing the other by
 * name, is how a re-port with no compiler/typechecker link between the
 * two languages stays honest against drift.
 *
 * SNOW-843 adds the tile-source group at the end — a basemap is one or
 * more vector SOURCES, each served from one or more hosts MapLibre
 * round-robins between, so every function here that builds or reads a tile
 * URL takes a source spec rather than a template string. Those tests are
 * written against MapLibre's own selection rule and against the tile
 * indices from the offline trace that reported the bug, so they fail if
 * either the rule or our reading of it drifts.
 *
 * SNOW-569 and the tile-grid rework that followed it add the geometry
 * helpers behind the on-map download progress grid —
 * ``bboxPolygon``/``tileBounds``/``gridZoomFor``/``tileGridPlan``. Like
 * ``budgetScaleForBBox`` these are client-only
 * with no Python twin, and their tests are likewise property-shaped. The
 * load-bearing properties: ``tileBounds`` inverts ``lonLatToTile`` and
 * tiles a zoom level seamlessly; the grid is drawn at the band's DEEPEST
 * zoom, so a square is a real tile and the scale is the same whatever the
 * area's size; a plan's per-cell totals partition the run exactly (so a
 * cell's countdown hits zero when its tiles land, and not before); each
 * cell's URLs are contiguous (the ordering is the whole reason the grid
 * fills one square at a time); and the plan's URL SET matches
 * ``rangesToTileURLs`` — the grid reorders the download without changing
 * what it caches.
 *
 * SNOW-570 adds ``blobFullyCached`` (originally ``downloadedIds``, a
 * multi-entry form dropped in SNOW-583 once its only callers each check
 * one blob at a time) — the pure half of "is this download actually
 * available offline?". Its load-bearing property is that it requires a
 * blob's WHOLE tile set, not just its centre tile: the two download
 * shapes share one cache, one band and one URL template, so a download
 * that merely crosses an area caches some of that area's tiles (its
 * centre one included) without covering it. It is also per-template,
 * which is what makes the answer change when the basemap does.
 *
 * SNOW-844 adds ``missingRenderDependencies`` — the OTHER half of that
 * same question, and the half nothing asked: a bucket full of tiles still
 * renders nothing without the style JSON, each vector source's TileJSON
 * and the sprite. Kept a separate function from ``blobFullyCached``
 * (whose tests below are untouched) because the two answers drive
 * different states — see its own docstring.
 *
 * SNOW-583 adds ``zoomRows`` — the accessor that lets every consumer of a
 * blob's ``z`` (``rangesToTileURLs``, ``tileCount``, ``tileGridPlan``,
 * ``blobFullyCached``) handle both shapes a zoom level's entry can now be:
 * ``buildBlob``'s 4-int rectangle (custom area; also what a region
 * response served from its stale window can still be — SNOW-902) or a clipped region blob's ``{"<y>": [xmin, xmax]}`` row-span
 * map (``apps.regions.services.basemap_tiles.build_region_blob``).
 *
 * SNOW-868 adds the per-basemap price at the end — a tile is not one size
 * across every style, and the single 50 KB figure the estimate spent on
 * all of them was OpenFreeMap's. Those tests are guards as much as
 * assertions: each constant is checked against the measured worst-region
 * p99 it has to clear, with the measurement in the comment, so a later
 * "tidy up these numbers" edit fails loudly rather than quietly turning
 * the readout's "up to N MB" back into something that is not an upper
 * bound.
 *
 * `basemap_download_core.js` is a plain IIFE that assigns a frozen
 * `self.pwaBasemapDownloadCore` — jsdom's global is `window`, which is
 * also `self` in a window context, so importing it for side effects is
 * enough (no service-worker environment or MapLibre instance needed).
 */

import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

import { describe, expect, it } from 'vitest';

import '../../static/js/basemap_download_core.js';
import '../../static/js/swisstopo_extent.js';
// SNOW-1473: the gate the core copies, to hold the two equal.
import '../../static/js/beyond_switzerland_core.js';
// SNOW-1459: the class tiles' outline, for the coverage-predicate tests.
import '../../static/js/slope_classes_core.js';
import '../../static/js/terrain_coverage.js';
import '../../static/js/terrain_filter_core.js';

const core = self.pwaBasemapDownloadCore;

const TEMPLATE = 'https://tiles.example.com/{z}/{x}/{y}.pbf';

describe('rangesToTileURLs', () => {
  it('expands a single-tile range at one zoom level', () => {
    const blob = { z: { '10': [5, 5, 3, 3] } };
    expect(rangesToTileURLs_sorted(blob)).toEqual([
      'https://tiles.example.com/10/5/3.pbf',
    ]);
  });

  it('expands every tile in a multi-tile range', () => {
    const blob = { z: { '8': [0, 1, 0, 1] } };
    expect(rangesToTileURLs_sorted(blob)).toEqual([
      'https://tiles.example.com/8/0/0.pbf',
      'https://tiles.example.com/8/0/1.pbf',
      'https://tiles.example.com/8/1/0.pbf',
      'https://tiles.example.com/8/1/1.pbf',
    ]);
  });

  it('covers every zoom level in the z map', () => {
    const blob = { z: { '10': [5, 5, 3, 3], '11': [10, 10, 6, 6] } };
    expect(rangesToTileURLs_sorted(blob)).toEqual([
      'https://tiles.example.com/10/5/3.pbf',
      'https://tiles.example.com/11/10/6.pbf',
    ]);
  });

  it('returns [] for a falsy template', () => {
    const blob = { z: { '10': [5, 5, 3, 3] } };
    expect(core.rangesToTileURLs('', blob)).toEqual([]);
    expect(core.rangesToTileURLs(null, blob)).toEqual([]);
  });

  it('returns [] for a falsy blob or a blob with no z key', () => {
    expect(core.rangesToTileURLs(TEMPLATE, null)).toEqual([]);
    expect(core.rangesToTileURLs(TEMPLATE, {})).toEqual([]);
  });

  it('expands a clipped region blob row-map, not just a rectangle', () => {
    // SNOW-583: a region blob's z entry is {"<y>": [xmin, xmax]}, not the
    // 4-int rectangle a custom-area blob uses — this is the shape
    // /api/region-basemap-tiles/ now serves for a region.
    const blob = { z: { 14: { 5815: [8510, 8511], 5820: [8515, 8515] } } };
    expect(rangesToTileURLs_sorted(blob)).toEqual([
      'https://tiles.example.com/14/8510/5815.pbf',
      'https://tiles.example.com/14/8511/5815.pbf',
      'https://tiles.example.com/14/8515/5820.pbf',
    ]);
  });

  // Sorted for deterministic assertion order — object key iteration order
  // for numeric-string keys is insertion order in every engine Vitest
  // runs under, but sorting removes any doubt.
  function rangesToTileURLs_sorted(blob) {
    return [...core.rangesToTileURLs(TEMPLATE, blob)].sort();
  }
});

describe('lonLatToTile', () => {
  it('null island always lands on the exact centre tile', () => {
    for (const z of [1, 5, 8, 10, 14]) {
      expect(core.lonLatToTile(0.0, 0.0, z)).toEqual([2 ** (z - 1), 2 ** (z - 1)]);
    }
  });

  it('collapses to a single tile at zoom 0', () => {
    expect(core.lonLatToTile(0.0, 0.0, 0)).toEqual([0, 0]);
    expect(core.lonLatToTile(-179.0, 46.0, 0)).toEqual([0, 0]);
  });

  it('the west antimeridian is always tile column 0', () => {
    for (const z of [1, 4, 10]) {
      const [x] = core.lonLatToTile(-180.0, 0.0, z);
      expect(x).toBe(0);
    }
  });
});

describe('tileRangesForBBox', () => {
  it('covers every zoom in the requested band, min<=max on both axes', () => {
    const bbox = [7.0, 46.0, 8.0, 47.0];
    const ranges = core.tileRangesForBBox(bbox, 8, 12);
    expect(Object.keys(ranges).sort()).toEqual(['10', '11', '12', '8', '9'].sort());
    for (const [xmin, xmax, ymin, ymax] of Object.values(ranges)) {
      expect(xmin).toBeLessThanOrEqual(xmax);
      expect(ymin).toBeLessThanOrEqual(ymax);
    }
  });

  it('clamps the east-edge index to 2**z - 1, never 2**z', () => {
    const bbox = [179.0, -1.0, 180.0, 1.0];
    const ranges = core.tileRangesForBBox(bbox, 4, 4);
    const [xmin, xmax] = ranges['4'];
    expect(xmax).toBe(2 ** 4 - 1);
    expect(xmin).toBeLessThanOrEqual(xmax);
  });
});

describe('tileCount', () => {
  it('sums (xmax-xmin+1) * (ymax-ymin+1) across every zoom', () => {
    const ranges = { '8': [10, 12, 5, 6], '9': [20, 20, 10, 10] };
    // z=8: (12-10+1) * (6-5+1) = 3 * 2 = 6
    // z=9: (20-20+1) * (10-10+1) = 1 * 1 = 1
    expect(core.tileCount(ranges)).toBe(7);
  });

  it('sums row spans for a clipped region blob z map too', () => {
    // SNOW-583: row_tile_count's JS counterpart — via zoomRows, the same
    // function serves both shapes.
    const z = { 10: { 5: [1, 3], 6: [2, 2] }, 11: { 10: [0, 0] } };
    // z=10: (3-1+1) + (2-2+1) = 3 + 1 = 4
    // z=11: (0-0+1) = 1
    expect(core.tileCount(z)).toBe(5);
  });
});

describe('centreTile', () => {
  it('a bbox symmetric around (0, 0) centres on the exact grid centre', () => {
    const bbox = [-1.0, -1.0, 1.0, 1.0];
    for (const z of [8, 14]) {
      expect(core.centreTile(bbox, z)).toEqual({ z, x: 2 ** (z - 1), y: 2 ** (z - 1) });
    }
  });
});

describe('buildBlob (golden vector)', () => {
  // Twin of tests/regions/services/test_basemap_tiles.py's
  // test_build_blob_golden_vector_matches_js_twin — same bbox/band,
  // hand-checked against a real build_blob() run. See this file's module
  // docstring for why the pairing matters.
  const bbox = [7.0, 46.0, 7.2, 46.2];
  const [minZ, maxZ] = core.MICRO_BAND;

  it('matches the hand-checked shape and values', () => {
    const blob = core.buildBlob(bbox, minZ, maxZ);
    expect(blob).toEqual({
      band: [10, 14],
      count: 205,
      // 205 tiles at WORST_CASE_BYTES_PER_TILE (50 KB) = 11 MB, plus
      // DOWNLOAD_DOCUMENTS_MB for the style, sprite and promoted glyphs a
      // run writes beside its tiles.
      mb: 13,
      over_ceiling: false,
      centre_tile: { z: 14, x: 8515, y: 5822 },
      z: {
        '10': [531, 532, 363, 364],
        '11': [1063, 1064, 726, 728],
        '12': [2127, 2129, 1453, 1457],
        '13': [4255, 4259, 2907, 2914],
        '14': [8510, 8519, 5815, 5828],
      },
    });
  });

  it('flags over_ceiling for a near-continental bbox', () => {
    const hugeBbox = [-10.0, 30.0, 20.0, 60.0];
    const blob = core.buildBlob(hugeBbox, minZ, maxZ);
    expect(blob.over_ceiling).toBe(true);
    expect(blob.mb).toBeGreaterThan(core.DOWNLOAD_CEILING_MB);
  });
});

describe('budgetScaleForBBox', () => {
  const [minZ, maxZ] = core.MICRO_BAND;
  const scaleFor = (bbox) => core.budgetScaleForBBox(bbox, minZ, maxZ);
  const mbFor = (bbox) => core.buildBlob(bbox, minZ, maxZ).mb;

  // Web Mercator y (a fraction of the world, 0 at the north pole) for a
  // latitude, and its inverse. The map's framing rectangle is a fixed box
  // of SCREEN pixels, so shrinking or moving it scales/translates its
  // footprint in these units, not in degrees of latitude — the helpers
  // below let the tests model that faithfully. ``worldYToLat`` is checked
  // against the module's own projection in the first test rather than
  // taken on trust.
  const latToWorldY = (lat) => {
    const rad = (lat * Math.PI) / 180;
    return (1 - Math.log(Math.tan(rad) + 1 / Math.cos(rad)) / Math.PI) / 2;
  };
  const worldYToLat = (y) => {
    const n = Math.PI * (1 - 2 * y);
    return (180 / Math.PI) * Math.atan(0.5 * (Math.exp(n) - Math.exp(-n)));
  };

  /**
   * ``bbox`` scaled about its centre by ``scale`` — the footprint the
   * framing rectangle covers once map.js has shrunk it by that factor.
   */
  const scaled = (bbox, scale) => {
    const [west, south, east, north] = bbox;
    const midLon = (west + east) / 2;
    const halfLon = ((east - west) / 2) * scale;
    const midY = (latToWorldY(south) + latToWorldY(north)) / 2;
    const halfY = ((latToWorldY(south) - latToWorldY(north)) / 2) * scale;
    return [
      midLon - halfLon,
      worldYToLat(midY + halfY),
      midLon + halfLon,
      worldYToLat(midY - halfY),
    ];
  };

  /** A box ``spanLon`` x ``spanY`` (world units) centred on (lon, lat). */
  const boxAt = (lon, lat, spanLon, spanY) => [
    lon - spanLon / 2,
    worldYToLat(latToWorldY(lat) + spanY / 2),
    lon + spanLon / 2,
    worldYToLat(latToWorldY(lat) - spanY / 2),
  ];

  it('models the same projection the tile math floors', () => {
    // Guards the local helpers above: a latitude round-tripped through
    // worldYToLat must land in the tile the module itself computes.
    for (const y of [0.2, 0.33, 0.5, 0.67]) {
      const [, tileY] = core.lonLatToTile(0, worldYToLat(y), 14);
      expect(tileY).toBe(Math.floor(y * 2 ** 14));
    }
  });

  it('leaves a box that already fits alone', () => {
    const bbox = [7.0, 46.0, 7.2, 46.2];
    expect(mbFor(bbox)).toBeLessThan(core.DOWNLOAD_CEILING_MB);
    expect(scaleFor(bbox)).toBe(1);
  });

  it('keeps an oversized box under the ceiling once scaled', () => {
    const bbox = [-10.0, 30.0, 20.0, 60.0];
    const scale = scaleFor(bbox);
    expect(scale).toBeLessThan(1);
    expect(mbFor(scaled(bbox, scale))).toBeLessThanOrEqual(core.DOWNLOAD_CEILING_MB);
  });

  it('spends most of the budget rather than shrinking to nothing', () => {
    // The model bounds the tile count from above, so the box it sizes
    // leaves a little headroom unspent — a few percent, not a third.
    const bbox = [-10.0, 30.0, 20.0, 60.0];
    expect(mbFor(scaled(bbox, scaleFor(bbox)))).toBeGreaterThan(
      0.85 * core.DOWNLOAD_CEILING_MB,
    );
  });

  it('gives the same answer wherever an identically-sized box sits', () => {
    // The judder regression (SNOW-566): buildBlob's floored tile indices
    // make its count jump by a whole row or column as a box crosses the
    // grid, so a size derived by searching against that count wobbled as
    // the user panned. Same box, 40 positions, one answer.
    // Asserted as the width the frame is actually given — the answer is
    // only ever consumed as a pixel size, and comparing it that way keeps
    // the round-trip noise of building 40 test boxes out of the assertion.
    const widths = new Set();
    for (let i = 0; i < 40; i++) {
      const bbox = boxAt(6.0 + i * 0.017, 46.5 + i * 0.011, 6.0, 0.02);
      widths.add(Math.round(1000 * scaleFor(bbox)));
    }
    expect(widths.size).toBe(1);
    expect([...widths][0]).toBeLessThan(1000);
  });

  it('shrinks smoothly and monotonically as the box grows', () => {
    // The other half of the judder: zooming out grows the footprint
    // continuously, so the scale must fall continuously with it. A step
    // function would show up here as a jump between neighbouring spans.
    let previous = null;
    for (let i = 0; i < 200; i++) {
      // ~1% growth per step, from comfortably under the ceiling to far over.
      const spanLon = 0.5 * 1.01 ** i;
      const scale = scaleFor(boxAt(8.0, 46.5, spanLon, spanLon / 250));
      if (previous !== null) {
        expect(scale).toBeLessThanOrEqual(previous);
        // A 1% bigger box is never more than 1% more capped.
        expect(previous - scale).toBeLessThan(0.011 * previous);
      }
      previous = scale;
    }
    // SNOW-631: halving WORST_CASE_BYTES_PER_TILE halves mb at any given
    // tile count, so the scale needed to fit the same box under the
    // ceiling grows by roughly sqrt(2) — this floor moved with it.
    expect(previous).toBeLessThan(0.3);
  });

  it('returns a usable factor for a degenerate box', () => {
    expect(scaleFor([7.0, 46.0, 7.0, 46.0])).toBe(1);
  });
});

describe('MICRO_BAND / WORST_CASE_BYTES_PER_TILE / DOWNLOAD_CEILING_MB', () => {
  it('mirror the Python module-level constants', () => {
    expect(core.MICRO_BAND).toEqual([10, 14]);
    expect(core.WORST_CASE_BYTES_PER_TILE).toBe(50 * 1024);
    expect(core.DOWNLOAD_DOCUMENTS_MB).toBe(2);
    expect(core.DOWNLOAD_CEILING_MB).toBe(200);
  });
});

/*
 * SNOW-568 — the storage pre-flight. Also client-only (no Python twin);
 * its job is to refuse a download that cannot fit BEFORE the run spends
 * a few hundred fetches finding out.
 */
describe('circleBlob', () => {
  const [minZ, maxZ] = core.MICRO_BAND;
  const lat = 46.0961;
  const lon = 7.2286;
  const radiusKm = 10;

  it('fetches fewer tiles than the bounding box it fits in', () => {
    // A circle is pi/4 of its box, so this is the whole point of clipping:
    // roughly a fifth of the tiles a box download spent were corners the
    // user never selected.
    const latD = radiusKm / 111.32;
    const lonD = radiusKm / (111.32 * Math.cos((lat * Math.PI) / 180));
    const box = core.buildBlob([lon - lonD, lat - latD, lon + lonD, lat + latD], minZ, maxZ);
    const circle = core.circleBlob(lat, lon, radiusKm, minZ, maxZ);
    expect(circle.count).toBeLessThan(box.count);
    // Not a savage crop either — a clip that lost half the area would mean
    // the geometry is wrong, not tight.
    expect(circle.count).toBeGreaterThan(box.count * 0.6);
  });

  it('writes row spans every consumer already understands', () => {
    // Row spans are the shape a REGION download uses to clip to a boundary,
    // which is why nothing downstream needed changing.
    const blob = core.circleBlob(lat, lon, radiusKm, minZ, maxZ);
    const rows = blob.z[String(maxZ)];
    expect(Array.isArray(rows)).toBe(false);
    const spans = Object.values(rows);
    expect(spans.length).toBeGreaterThan(1);
    // A circle's rows are not all the same width; a rectangle's are.
    const widths = spans.map(([xmin, xmax]) => xmax - xmin);
    expect(new Set(widths).size).toBeGreaterThan(1);
    // Widest through the middle, narrowest at the ends.
    expect(Math.max(...widths)).toBe(widths[Math.floor(widths.length / 2)]);
  });

  it('agrees with tileCount and the URL list it produces', () => {
    const blob = core.circleBlob(lat, lon, radiusKm, minZ, maxZ);
    expect(core.tileCount(blob.z)).toBe(blob.count);
    const urls = core.rangesToTileURLs([['https://tiles.example/{z}/{x}/{y}.pbf']], blob);
    expect(urls.length).toBe(blob.count);
  });

  it('carries the same shape as buildBlob, ceiling included', () => {
    const blob = core.circleBlob(lat, lon, radiusKm, minZ, maxZ, 1);
    expect(blob.band).toEqual([minZ, maxZ]);
    expect(blob.centre_tile).toEqual(core.centreTile([lon, lat, lon, lat], maxZ));
    expect(blob.over_ceiling).toBe(true);
    expect(core.circleBlob(lat, lon, radiusKm, minZ, maxZ, 8000).over_ceiling).toBe(false);
  });

  it('grows with the radius', () => {
    const small = core.circleBlob(lat, lon, 2, minZ, maxZ);
    const large = core.circleBlob(lat, lon, 20, minZ, maxZ);
    expect(large.count).toBeGreaterThan(small.count);
  });
});

/*
 * SNOW-1136: a drop zone's account row carries its bbox and `shape:
 * 'circle'`, nothing more — the centre and radius are read back off the
 * box, which is map_drop_zone.js's `circleBBox` of them.
 */
describe('circleBlobForBBox', () => {
  const [minZ, maxZ] = core.MICRO_BAND;
  const lat = 46.0961;
  const lon = 7.2286;
  const radiusKm = 10;
  const latD = radiusKm / 111.32;
  const lonD = radiusKm / (111.32 * Math.cos((lat * Math.PI) / 180));
  const bbox = [lon - lonD, lat - latD, lon + lonD, lat + latD];

  it('fetches exactly the circle the drop zone fetched', () => {
    const restored = core.circleBlobForBBox(bbox, minZ, maxZ);
    const dropped = core.circleBlob(lat, lon, radiusKm, minZ, maxZ);
    expect(restored.count).toBe(dropped.count);
    expect(restored.z).toEqual(dropped.z);
  });

  it('is not the box around it', () => {
    const restored = core.circleBlobForBBox(bbox, minZ, maxZ);
    expect(restored.count).toBeLessThan(core.buildBlob(bbox, minZ, maxZ).count);
  });

  it('passes the ceiling through', () => {
    expect(core.circleBlobForBBox(bbox, minZ, maxZ, 1).over_ceiling).toBe(true);
  });
});

describe('deviceCeilingMb', () => {
  const MB = 1024 * 1024;

  it('is the largest download hasStorageHeadroom will pass', () => {
    // The two are inverses, and this is the property that matters: the
    // frame a user is offered and the pre-flight that accepts it must
    // never disagree about what fits.
    const estimate = { quota: 1000 * MB, usage: 137 * MB };
    const ceiling = core.deviceCeilingMb(estimate);
    expect(core.hasStorageHeadroom(estimate, ceiling)).toBe(true);
    expect(core.hasStorageHeadroom(estimate, ceiling + 1)).toBe(false);
  });

  it('grows with the device, past any constant', () => {
    // The point of the whole change: a roomy device is not held to
    // 200 MB because that number was once written down.
    expect(core.deviceCeilingMb({ quota: 64 * 1024 * MB, usage: 0 })).toBeGreaterThan(
      core.DOWNLOAD_CEILING_MB
    );
  });

  it('shrinks as the device fills', () => {
    const empty = core.deviceCeilingMb({ quota: 1000 * MB, usage: 0 });
    const full = core.deviceCeilingMb({ quota: 1000 * MB, usage: 900 * MB });
    expect(full).toBeLessThan(empty);
  });

  it('falls back to the constant when the device will not say', () => {
    // An unknown device gets the old fixed ceiling — never an unbounded
    // one, which is the failure that would matter.
    expect(core.deviceCeilingMb(null)).toBe(core.DOWNLOAD_CEILING_MB);
    expect(core.deviceCeilingMb({})).toBe(core.DOWNLOAD_CEILING_MB);
    expect(core.deviceCeilingMb({ quota: 0, usage: 0 })).toBe(core.DOWNLOAD_CEILING_MB);
  });

  it('never returns zero on a full device', () => {
    // A ceiling of 0 would make every surface that reads it grow a second
    // empty state; the quota pre-flight is where "no room" is said.
    expect(core.deviceCeilingMb({ quota: 1000 * MB, usage: 1000 * MB })).toBe(1);
  });
});

describe('buildBlob ceiling', () => {
  const [minZ, maxZ] = core.MICRO_BAND;
  // ~2 x 1.5 degrees — a few hundred MB at the current rate, so it is over
  // a 200 MB ceiling and well under a device-sized one.
  const bbox = [7.0, 46.0, 9.0, 47.5];

  it('measures over_ceiling against the ceiling it is given', () => {
    expect(core.buildBlob(bbox, minZ, maxZ, 200).over_ceiling).toBe(true);
    expect(core.buildBlob(bbox, minZ, maxZ, 8000).over_ceiling).toBe(false);
  });

  it('falls back to the constant when given none', () => {
    expect(core.buildBlob(bbox, minZ, maxZ).over_ceiling).toBe(
      core.buildBlob(bbox, minZ, maxZ, core.DOWNLOAD_CEILING_MB).over_ceiling
    );
  });

  it('lets budgetScaleForBBox draw a bigger box on a bigger ceiling', () => {
    const tight = core.budgetScaleForBBox(bbox, minZ, maxZ, 1, 200);
    const roomy = core.budgetScaleForBBox(bbox, minZ, maxZ, 1, 8000);
    expect(tight).toBeLessThan(1);
    expect(roomy).toBeGreaterThan(tight);
  });
});

describe('hasStorageHeadroom', () => {
  const MB = 1024 * 1024;

  it('allows a download that fits well inside the remaining quota', () => {
    // 1 GB free, half of it claimable, 200 MB wanted.
    expect(core.hasStorageHeadroom({ quota: 1000 * MB, usage: 0 }, 200)).toBe(true);
  });

  it('refuses a download larger than the remaining quota', () => {
    expect(core.hasStorageHeadroom({ quota: 1000 * MB, usage: 900 * MB }, 200)).toBe(false);
  });

  it('refuses a download that would fit only by claiming ALL the headroom', () => {
    // 300 MB free and 200 MB wanted: it would "fit", but only by leaving
    // the origin at its quota, where the browser starts evicting — and
    // the freshly-downloaded area is the first thing to go.
    expect(core.hasStorageHeadroom({ quota: 1000 * MB, usage: 700 * MB }, 200)).toBe(false);
  });

  it('is exact at the headroom boundary', () => {
    const free = 400 * MB; // 200 MB claimable at STORAGE_HEADROOM_FACTOR 0.5
    expect(core.hasStorageHeadroom({ quota: free, usage: 0 }, 200)).toBe(true);
    expect(core.hasStorageHeadroom({ quota: free, usage: 0 }, 201)).toBe(false);
  });

  it('claims exactly STORAGE_HEADROOM_FACTOR of what is left', () => {
    // Stated against the constant rather than the 0.5 baked into the
    // cases above, so retuning the factor fails here (where it is a
    // deliberate change) and not in five unrelated assertions.
    const free = 1000 * MB;
    const claimable = (free * core.STORAGE_HEADROOM_FACTOR) / MB;
    expect(core.hasStorageHeadroom({ quota: free, usage: 0 }, claimable)).toBe(true);
    expect(core.hasStorageHeadroom({ quota: free, usage: 0 }, claimable + 1)).toBe(false);
  });

  it('allows the download when the estimate is unusable', () => {
    // An unknown quota must never block a download that would have
    // worked — _warmCache's own QuotaExceededError handling is the
    // backstop for the case where it in fact would not have.
    expect(core.hasStorageHeadroom(null, 200)).toBe(true);
    expect(core.hasStorageHeadroom(undefined, 200)).toBe(true);
    expect(core.hasStorageHeadroom({}, 200)).toBe(true);
    expect(core.hasStorageHeadroom({ quota: 0, usage: 0 }, 200)).toBe(true);
    expect(core.hasStorageHeadroom({ quota: NaN, usage: 0 }, 200)).toBe(true);
    expect(core.hasStorageHeadroom({ quota: 1000 * MB }, 200)).toBe(true);
  });

  it('allows a download with no meaningful size', () => {
    expect(core.hasStorageHeadroom({ quota: 100 * MB, usage: 99 * MB }, 0)).toBe(true);
    expect(core.hasStorageHeadroom({ quota: 100 * MB, usage: 99 * MB }, NaN)).toBe(true);
  });
});

/*
 * SNOW-583: one accessor for a blob's z, whichever shape it arrived in.
 * A custom-area blob's z is still buildBlob's 4-int rectangle; a region
 * blob fetched from /api/region-basemap-tiles/ is now a row-span map
 * (apps.regions.services.basemap_tiles.build_region_blob), and a response
 * served from the stale window can still hand back the old rectangle
 * (SNOW-902) — zoomRows is what makes every consumer below
 * (rangesToTileURLs, tileCount, tileGridPlan, blobFullyCached) handle
 * both without knowing which one it got.
 */
describe('zoomRows', () => {
  it('expands a 4-int rectangle into one identical span per row', () => {
    expect(core.zoomRows([5, 7, 3, 4])).toEqual({
      '3': [5, 7],
      '4': [5, 7],
    });
  });

  it('collapses a single-row rectangle to one row', () => {
    expect(core.zoomRows([5, 5, 3, 3])).toEqual({ '3': [5, 5] });
  });

  it('returns a row-map object exactly as given', () => {
    const rows = { '3': [5, 6], '5': [5, 5] };
    expect(core.zoomRows(rows)).toBe(rows);
  });

  it('returns {} for a falsy entry', () => {
    expect(core.zoomRows(undefined)).toEqual({});
    expect(core.zoomRows(null)).toEqual({});
  });
});

/*
 * SNOW-570 — the "is this download actually available offline?" question,
 * widened by SNOW-583 (blobFullyCached replaces the old downloadedIds/
 * _bboxFullyCached pair now that its only two callers — the per-region and
 * custom-area done-probes — each check ONE blob rather than a list of
 * regions; the "Downloaded areas" overlay's per-region ring that needed
 * the list form is gone).
 *
 * The load-bearing property is FULL coverage, not a centre-tile proxy:
 * both download shapes write to one pinned cache over the same band with
 * the same template, so their tiles are indistinguishable strings, and a
 * download whose frame merely crosses an area caches some of that area's
 * tiles — including, often, its centre one — without covering it.
 */
describe('blobFullyCached', () => {
  const BAND = [10, 11];
  // Small enough that a whole download is a handful of tiles, so a test can
  // hold the entire cached set and remove one tile from it by hand.
  const BBOX = [7.0, 46.0, 7.2, 46.2];

  /**
   * A ``build_blob``-shaped blob for ``bbox``/``band`` — built with the
   * module's own tile math rather than hand-listed indices, so what these
   * tests are about is the membership logic on top of it.
   *
   * @param {number[]} bbox
   * @param {number[]} band
   * @returns {Object}
   */
  function blobFor(bbox, band = BAND) {
    return core.buildBlob(bbox, band[0], band[1]);
  }

  /** Every tile URL ``blobFor(bbox, band)`` fetches. */
  function urlsFor(bbox, band = BAND) {
    return core.rangesToTileURLs(TEMPLATE, blobFor(bbox, band));
  }

  it('reports true when every tile is cached', () => {
    expect(core.blobFullyCached(TEMPLATE, blobFor(BBOX), urlsFor(BBOX))).toBe(true);
  });

  it('reports false when tiles are only partly cached', () => {
    // One tile short is not downloaded. This is the whole point: the area
    // cannot be used offline, so it must not read as available.
    const partial = urlsFor(BBOX).slice(1);
    expect(core.blobFullyCached(TEMPLATE, blobFor(BBOX), partial)).toBe(false);
  });

  it('reports true for a blob wholly contained in a larger cached set', () => {
    // Whoever cached the tiles, if all of them are there the area
    // genuinely IS available offline.
    const containing = [6.5, 45.5, 8.0, 47.0];
    expect(core.blobFullyCached(TEMPLATE, blobFor(BBOX), urlsFor(containing))).toBe(true);
  });

  it('accepts an array as well as a Set', () => {
    expect(core.blobFullyCached(TEMPLATE, blobFor(BBOX), urlsFor(BBOX))).toBe(true);
    expect(core.blobFullyCached(TEMPLATE, blobFor(BBOX), new Set(urlsFor(BBOX)))).toBe(true);
  });

  it("checks the blob's OWN tiles, not a wider default band", () => {
    // There is no separate band argument to get wrong — a blob built over
    // a narrow band is checked against exactly its own z.
    const narrow = blobFor(BBOX, [10, 10]);
    expect(core.blobFullyCached(TEMPLATE, narrow, urlsFor(BBOX, [10, 10]))).toBe(true);
    // Only the z10 tiles cached does not satisfy the wider micro band.
    expect(core.blobFullyCached(TEMPLATE, blobFor(BBOX), urlsFor(BBOX, [10, 10]))).toBe(false);
  });

  it('is false for a falsy template, blob, or a blob with no z', () => {
    const cached = urlsFor(BBOX);
    expect(core.blobFullyCached('', blobFor(BBOX), cached)).toBe(false);
    expect(core.blobFullyCached(null, blobFor(BBOX), cached)).toBe(false);
    expect(core.blobFullyCached(TEMPLATE, null, cached)).toBe(false);
    expect(core.blobFullyCached(TEMPLATE, {}, cached)).toBe(false);
  });

  it('is false when nothing is cached', () => {
    expect(core.blobFullyCached(TEMPLATE, blobFor(BBOX), new Set())).toBe(false);
  });

  it('is per-basemap: the same cache answers differently per template', () => {
    // The whole reason the overlay changes when you switch basemap. Tiles
    // cached from one origin say nothing about another.
    const cached = urlsFor(BBOX);
    expect(core.blobFullyCached(TEMPLATE, blobFor(BBOX), cached)).toBe(true);
    expect(
      core.blobFullyCached('https://other.example.com/{z}/{x}/{y}.pbf', blobFor(BBOX), cached),
    ).toBe(false);
  });

  it('accepts a clipped row-map z, not just a rectangle', () => {
    // SNOW-583: a region blob's z is {"<y>": [xmin, xmax]}, not the 4-int
    // rectangle buildBlob produces — the dual-shape contract this function
    // has to honour via zoomRows.
    const blob = { z: { 10: { 363: [531, 532] } } };
    const urls = core.rangesToTileURLs(TEMPLATE, blob);
    expect(core.blobFullyCached(TEMPLATE, blob, urls)).toBe(true);
    expect(core.blobFullyCached(TEMPLATE, blob, urls.slice(1))).toBe(false);
  });
});

/*
 * SNOW-844: the second half of "is this download actually available
 * offline?". `blobFullyCached` above answers only for TILES, and every
 * surface asked it alone — so an area whose style JSON, source TileJSON or
 * sprite is not in its bucket read `done` and came up blank offline. This
 * function names what is missing, because the repair fetches exactly that
 * list and nothing else.
 */
describe('missingRenderDependencies', () => {
  const STYLE = 'https://tiles.example.com/styles/winter/style.json';
  const TILEJSON = 'https://tiles.example.com/tiles/base/tiles.json';
  const SPRITE = 'https://tiles.example.com/sprites/winter.json';
  const DEPS = [STYLE, TILEJSON, SPRITE];

  it('returns the subset that is absent, in the order given', () => {
    expect(core.missingRenderDependencies(DEPS, [SPRITE])).toEqual([STYLE, TILEJSON]);
  });

  it('returns nothing when every dependency is present', () => {
    expect(core.missingRenderDependencies(DEPS, DEPS)).toEqual([]);
  });

  it('accepts an array as well as a Set, like blobFullyCached', () => {
    expect(core.missingRenderDependencies(DEPS, new Set(DEPS))).toEqual([]);
    expect(core.missingRenderDependencies(DEPS, new Set([STYLE]))).toEqual([
      TILEJSON,
      SPRITE,
    ]);
  });

  it('reports nothing for an empty or unusable dependency list', () => {
    // "Nothing was claimed", NOT "nothing is missing" — the UNKNOWN case a
    // legacy record with no stored `deps` lands in. A caller must never
    // paint that as a fault; see the three-row resolution rule in the
    // decision doc.
    expect(core.missingRenderDependencies([], [])).toEqual([]);
    expect(core.missingRenderDependencies(null, [])).toEqual([]);
    expect(core.missingRenderDependencies(undefined, DEPS)).toEqual([]);
  });

  it('reports every dependency when nothing at all is cached', () => {
    expect(core.missingRenderDependencies(DEPS, new Set())).toEqual(DEPS);
  });

  it('deduplicates, and skips entries that are not URLs', () => {
    // The live list is assembled by concatenation (style + sprite + one
    // TileJSON per vector source), and two sources of one basemap can name
    // the same document — a repair must not fetch it twice.
    const repeated = [TILEJSON, TILEJSON, '', null, STYLE];
    expect(core.missingRenderDependencies(repeated, new Set())).toEqual([TILEJSON, STYLE]);
  });
});

describe('bboxPolygon', () => {
  it('closes the ring on the south-west corner', () => {
    const polygon = core.bboxPolygon([7, 46, 8, 47]);
    expect(polygon.type).toBe('Polygon');
    expect(polygon.coordinates[0]).toEqual([
      [7, 46],
      [8, 46],
      [8, 47],
      [7, 47],
      [7, 46],
    ]);
  });
});

describe('tileBounds', () => {
  it('covers the whole world at zoom 0', () => {
    const [west, south, east, north] = core.tileBounds(0, 0, 0);
    expect(west).toBeCloseTo(-180, 9);
    expect(east).toBeCloseTo(180, 9);
    // Web Mercator's own latitude limit, not the poles.
    expect(north).toBeCloseTo(85.0511287798066, 6);
    expect(south).toBeCloseTo(-85.0511287798066, 6);
  });

  it('puts north above south and east above west', () => {
    const [west, south, east, north] = core.tileBounds(14, 8501, 5820);
    expect(east).toBeGreaterThan(west);
    expect(north).toBeGreaterThan(south);
  });

  it('inverts lonLatToTile — the tile containing a point covers it', () => {
    // The Valais point the rest of this suite uses. Projecting it forward
    // and the resulting index back must bracket the original position;
    // that round trip is the whole contract between the two functions.
    const lon = 7.5;
    const lat = 46.25;
    for (const z of [10, 12, 14]) {
      const [x, y] = core.lonLatToTile(lon, lat, z);
      const [west, south, east, north] = core.tileBounds(z, x, y);
      expect(lon).toBeGreaterThanOrEqual(west);
      expect(lon).toBeLessThan(east);
      expect(lat).toBeGreaterThan(south);
      expect(lat).toBeLessThanOrEqual(north);
    }
  });

  it('tiles a zoom level edge to edge with no gap or overlap', () => {
    // Neighbouring tiles must share an edge exactly, or the grid would
    // render hairline seams between its squares.
    const left = core.tileBounds(12, 2140, 1440);
    const right = core.tileBounds(12, 2141, 1440);
    const below = core.tileBounds(12, 2140, 1441);
    expect(right[0]).toBeCloseTo(left[2], 12);
    expect(below[3]).toBeCloseTo(left[1], 12);
  });
});

describe('cachedTilesFromURLs', () => {
  const T = 'https://tiles.example.com/{z}/{x}/{y}.pbf';

  it('reads tile indices back out of cached URLs', () => {
    const urls = [
      'https://tiles.example.com/14/8501/5820.pbf',
      'https://tiles.example.com/14/8502/5820.pbf',
    ];
    expect(core.cachedTilesFromURLs(T, urls)).toEqual([
      { z: 14, x: 8501, y: 5820 },
      { z: 14, x: 8502, y: 5820 },
    ]);
  });

  it('round-trips whatever rangesToTileURLs produced', () => {
    // The overlay's honesty rests on this pair being exact inverses: the
    // cache holds the URLs one wrote, and the overlay draws what the other
    // reads back.
    const blob = { z: { 12: [2140, 2142, 1440, 1441] } };
    const urls = core.rangesToTileURLs(T, blob);
    const tiles = core.cachedTilesFromURLs(T, urls);
    expect(tiles).toHaveLength(urls.length);
    expect(new Set(tiles.map((t) => `${t.z}/${t.x}/${t.y}`))).toEqual(
      new Set(urls.map((u) => u.replace('https://tiles.example.com/', '').replace('.pbf', ''))),
    );
  });

  it('keeps only the requested zoom', () => {
    const urls = core.rangesToTileURLs(T, { z: { 10: [5, 5, 3, 3], 14: [80, 81, 48, 48] } });
    expect(core.cachedTilesFromURLs(T, urls, 14)).toHaveLength(2);
    expect(core.cachedTilesFromURLs(T, urls, 10)).toEqual([{ z: 10, x: 5, y: 3 }]);
  });

  it('ignores URLs from another basemap', () => {
    // Per-template is the point: tiles cached for one origin genuinely are
    // not cached for another, so the overlay must empty on a basemap swap.
    const urls = [
      'https://tiles.example.com/14/8501/5820.pbf',
      'https://other.example.net/14/8501/5820.pbf',
      'https://tiles.example.com/style.json',
    ];
    expect(core.cachedTilesFromURLs(T, urls)).toEqual([{ z: 14, x: 8501, y: 5820 }]);
  });

  it('honours the template’s own placeholder order', () => {
    // An ESRI VectorTileServer source is {z}/{y}/{x}; reading that as
    // {z}/{x}/{y} would draw every square transposed.
    const esri = 'https://esri.example.com/tile/{z}/{y}/{x}.pbf';
    expect(core.cachedTilesFromURLs(esri, ['https://esri.example.com/tile/14/5820/8501.pbf']))
      .toEqual([{ z: 14, x: 8501, y: 5820 }]);
  });

  it('is empty for a falsy or malformed template', () => {
    expect(core.cachedTilesFromURLs('', ['https://tiles.example.com/14/1/1.pbf'])).toEqual([]);
    expect(core.cachedTilesFromURLs(T, null)).toEqual([]);
    // No placeholders at all — nothing to read back.
    expect(core.cachedTilesFromURLs('https://tiles.example.com/a.pbf', ['x'])).toEqual([]);
  });
});

describe('gridZoomFor', () => {
  it('picks the deepest level in the blob', () => {
    // The band's detail floor, so a grid square is a real tile rather
    // than an arbitrary aggregate of them.
    expect(core.gridZoomFor({ z: { 10: [0, 1, 0, 1], 14: [0, 15, 0, 15] } })).toBe(14);
    expect(core.gridZoomFor({ z: { 11: [0, 1, 0, 1], 12: [0, 3, 0, 3] } })).toBe(12);
  });

  it('does not depend on how many tiles a level holds', () => {
    // A one-tile deepest level still wins: consistency of SCALE across
    // downloads is the property, not a target square count.
    expect(core.gridZoomFor({ z: { 10: [0, 9, 0, 9], 14: [7, 7, 7, 7] } })).toBe(14);
  });

  it('returns null for a blob with nothing to draw', () => {
    expect(core.gridZoomFor(null)).toBeNull();
    expect(core.gridZoomFor({})).toBeNull();
    expect(core.gridZoomFor({ z: {} })).toBeNull();
  });
});

describe('tileGridPlan', () => {
  const TEMPLATE = 'https://tiles.example/{z}/{x}/{y}.pbf';

  // z10 is one tile; z11 is the 2x2 beneath it — so the grid is drawn at
  // z11 (the deepest) and the z10 tile is SHALLOWER than the grid, which
  // is the interesting cell-assignment case. Small enough to reason about
  // position by position.
  const BLOB = { z: { 10: [536, 536, 358, 358], 11: [1072, 1073, 716, 717] } };

  it('accounts for every tile exactly once', () => {
    const plan = core.tileGridPlan(TEMPLATE, BLOB);
    expect(plan.gridZ).toBe(11);
    expect(plan.urls).toHaveLength(core.tileCount(BLOB.z));
    expect(new Set(plan.urls).size).toBe(plan.urls.length);
    // Per-cell totals are a partition of the run, which is what lets a
    // cell's countdown reach zero exactly when its tiles have landed.
    const summed = plan.cells.reduce((acc, cell) => acc + cell.total, 0);
    expect(summed).toBe(plan.urls.length);
  });

  it('groups each cell’s URLs together', () => {
    // The ordering IS the feature: a cell whose tiles were scattered
    // through the run could not light up until the run had nearly
    // finished. Every cell's indices must form one contiguous block.
    const plan = core.tileGridPlan(TEMPLATE, BLOB);
    const firstSeen = new Map();
    let previous = null;
    plan.cellOfURL.forEach((cellIndex, i) => {
      if (previous !== null && cellIndex !== previous) {
        expect(firstSeen.has(cellIndex)).toBe(false);
      }
      if (!firstSeen.has(cellIndex)) firstSeen.set(cellIndex, i);
      previous = cellIndex;
    });
    expect(firstSeen.size).toBe(plan.cells.length);
  });

  it('assigns a tile shallower than the grid to one cell only', () => {
    // The z10 tile spans all four z11 cells. Counting it once — against
    // the north-westmost — is what keeps the totals a partition; letting
    // it credit all four would light squares over ground whose own z11
    // tile had not been fetched.
    const plan = core.tileGridPlan(TEMPLATE, BLOB);
    expect(plan.cells).toHaveLength(4);
    const totals = plan.cells.map((cell) => cell.total);
    expect(totals.filter((t) => t === 2)).toHaveLength(1);
    expect(totals.filter((t) => t === 1)).toHaveLength(3);
    // Located by its indices rather than its position in the list — the
    // sweep order is a separate decision (see the ordering test) and this
    // assertion is about WHICH cell owns the coarse tile, not when it is
    // reached.
    const minX = Math.min(...plan.cells.map((c) => c.x));
    const minY = Math.min(...plan.cells.map((c) => c.y));
    const northWest = plan.cells.find((c) => c.x === minX && c.y === minY);
    expect(northWest.total).toBe(2);
  });

  it('keeps every cell inside the grid zoom’s own tile range', () => {
    // A coarse tile floors to a wider grid, so it starts west and north of
    // the area it was fetched for and its north-westmost fine cell can sit
    // outside the download's footprint. Unclamped, that drew a lattice of
    // stray squares off the edge of the area — squares over ground the run
    // does not cover.
    const blob = { z: { 10: [536, 536, 358, 358], 14: [8580, 8590, 5740, 5750] } };
    const plan = core.tileGridPlan(TEMPLATE, blob);
    const [xmin, xmax, ymin, ymax] = blob.z[14];
    for (const cell of plan.cells) {
      expect(cell.x).toBeGreaterThanOrEqual(xmin);
      expect(cell.x).toBeLessThanOrEqual(xmax);
      expect(cell.y).toBeGreaterThanOrEqual(ymin);
      expect(cell.y).toBeLessThanOrEqual(ymax);
    }
    // Still a partition — clamping folds the coarse tile onto an edge
    // cell rather than dropping it.
    expect(plan.cells.reduce((a, c) => a + c.total, 0)).toBe(core.tileCount(blob.z));
  });

  it('fills bottom-up, starting at the south-west corner', () => {
    // Bottom-up to match the download roundel's own fill. Tile y grows
    // southward, so "bottom row first" is DESCENDING y — getting that
    // backwards is the easy mistake, and it inverts the animation.
    const plan = core.tileGridPlan(TEMPLATE, BLOB);
    const ys = plan.cells.map((cell) => cell.y);
    expect(ys).toEqual([...ys].sort((a, b) => b - a));
    // Asserted in degrees too, so the test still means "south-west first"
    // even if the tile-index convention is ever revisited.
    expect(plan.cells[0].bbox[1]).toBe(Math.min(...plan.cells.map((c) => c.bbox[1])));
    expect(plan.cells[0].bbox[0]).toBe(Math.min(...plan.cells.map((c) => c.bbox[0])));
  });

  it('alternates row direction, so the sweep never jumps back', () => {
    // Boustrophedon: west-to-east, then east-to-west, and so on. A plain
    // raster scan restarts each row at the west edge, jumping the width of
    // the area — which reads as a repeating wipe rather than one rising
    // fill. Needs a grid wider than two columns to be meaningful, so this
    // builds its own 4x3 blob rather than using BLOB.
    const blob = { z: { 12: [2140, 2143, 1440, 1442] } };
    const plan = core.tileGridPlan(TEMPLATE, blob);
    expect(plan.cells).toHaveLength(12);

    const rows = [];
    for (const cell of plan.cells) {
      if (!rows.length || rows[rows.length - 1].y !== cell.y) {
        rows.push({ y: cell.y, xs: [] });
      }
      rows[rows.length - 1].xs.push(cell.x);
    }
    // Each row is visited exactly once — a row appearing twice would mean
    // the sweep left and came back.
    expect(rows).toHaveLength(3);
    expect(rows[0].xs).toEqual([2140, 2141, 2142, 2143]);
    expect(rows[1].xs).toEqual([2143, 2142, 2141, 2140]);
    expect(rows[2].xs).toEqual([2140, 2141, 2142, 2143]);

    // The property the alternation exists for: consecutive cells are
    // always neighbours, never a jump across the area.
    for (let i = 1; i < plan.cells.length; i++) {
      const dx = Math.abs(plan.cells[i].x - plan.cells[i - 1].x);
      const dy = Math.abs(plan.cells[i].y - plan.cells[i - 1].y);
      expect(dx + dy).toBe(1);
    }
  });

  it('gives each cell the bbox of its own tile', () => {
    const plan = core.tileGridPlan(TEMPLATE, BLOB);
    for (const cell of plan.cells) {
      expect(cell.bbox).toEqual(core.tileBounds(plan.gridZ, cell.x, cell.y));
    }
  });

  it('emits the same URL set as rangesToTileURLs, reordered', () => {
    // The download must be unaffected by the grid: same tiles, different
    // order. Anything else would mean the grid changed what gets cached.
    const plan = core.tileGridPlan(TEMPLATE, BLOB);
    const flat = core.rangesToTileURLs(TEMPLATE, BLOB);
    expect([...plan.urls].sort()).toEqual([...flat].sort());
  });

  it('returns null when there is nothing to draw', () => {
    expect(core.tileGridPlan(TEMPLATE, null)).toBeNull();
    expect(core.tileGridPlan(TEMPLATE, { z: {} })).toBeNull();
    expect(core.tileGridPlan('', BLOB)).toBeNull();
  });

  it('snaps a coarse tile to the nearest PRESENT grid row (SNOW-583)', () => {
    // A clipped region blob's grid rows are no longer necessarily
    // contiguous in y (a concave boundary can leave a gap between two
    // present rows) — the old single rectangular clamp would leave a
    // coarse tile's cy unclamped whenever it fell inside the OLD min/max
    // range but on a row that is, in a clipped blob, simply absent, and
    // crash looking up that row's span. Rows present at y=0 and y=10
    // (gap 1-9); the z10 tile's NW corner floors/scales to y=4 — closer
    // to 0 (distance 4) than to 10 (distance 6) — and to x=200, west of
    // row 0's own [201, 205] span, so BOTH steps of the clamp are
    // exercised: row first, then x within that row.
    const blob = {
      z: {
        10: [50, 50, 1, 1],
        12: { 0: [201, 205], 10: [201, 205] },
      },
    };
    const plan = core.tileGridPlan(TEMPLATE, blob);
    expect(plan.gridZ).toBe(12);
    // The coarse tile lands on row 0 (nearest), clamped to x=201 (row 0's
    // own western edge) — not the unclamped (200, 4) a single rectangular
    // clamp would have produced, which is not one of this grid's cells.
    expect(plan.cells.some((c) => c.x === 201 && c.y === 0)).toBe(true);
    expect(plan.cells.every((c) => c.y === 0 || c.y === 10)).toBe(true);
    // Still a partition — every tile in the blob is accounted for exactly
    // once, the coarse one included.
    expect(plan.cells.reduce((a, c) => a + c.total, 0)).toBe(core.tileCount(blob.z));
  });
});

/*
 * SNOW-586 — area identity and the standing byte-budget arithmetic that
 * replaced the pinned cache's old entry-count FIFO trim. See the module
 * header's "third client-only group" note.
 */

describe('regionIdForArea (12 Nov 2026)', () => {
  it('reads the region id back out of a region area id', () => {
    expect(core.regionIdForArea(core.areaIdForRegion('CH-4115'))).toBe('CH-4115');
  });

  it("answers '' for any other id", () => {
    expect(core.regionIdForArea('custom-0f3c')).toBe('');
    expect(core.regionIdForArea(core.CUSTOM_AREA_ID)).toBe('');
    expect(core.regionIdForArea('')).toBe('');
    expect(core.regionIdForArea(undefined)).toBe('');
  });
});

describe('areaIdForRegion / pinnedCacheName', () => {
  it('prefixes a region id', () => {
    expect(core.areaIdForRegion('CH-4115')).toBe('region-CH-4115');
  });

  it('round-trips through pinnedCacheName under the shared prefix', () => {
    const areaId = core.areaIdForRegion('CH-4115');
    expect(core.pinnedCacheName(areaId)).toBe(core.PINNED_CACHE_PREFIX + areaId);
    expect(core.pinnedCacheName(areaId).startsWith(core.PINNED_CACHE_PREFIX)).toBe(true);
  });

  it('CUSTOM_AREA_ID also round-trips', () => {
    expect(core.pinnedCacheName(core.CUSTOM_AREA_ID)).toBe(
      core.PINNED_CACHE_PREFIX + 'custom',
    );
  });
});

describe('planEviction', () => {
  const MB = 1024 * 1024;
  const BUDGET = 500 * MB;

  it('evicts nothing when the run already fits', () => {
    const areas = [{ id: 'a', bytes: 100 * MB, savedAt: '2026-01-01T00:00:00Z' }];
    const plan = core.planEviction(areas, { id: 'b', bytes: 50 * MB }, BUDGET);
    expect(plan).toEqual({
      fits: true,
      impossible: false,
      evict: [],
      projectedBytes: 150 * MB,
    });
  });

  it('evicts oldest areas first until the run fits', () => {
    const areas = [
      { id: 'a', bytes: 200 * MB, savedAt: '2026-01-03T00:00:00Z' },
      { id: 'b', bytes: 200 * MB, savedAt: '2026-01-01T00:00:00Z' },
      { id: 'c', bytes: 50 * MB, savedAt: '2026-01-02T00:00:00Z' },
    ];
    // Standing 450 MB + 100 MB incoming = 550 MB > 500 MB budget. Evicting
    // 'b' (oldest) alone frees 200 MB, landing at 350 MB — under budget.
    const plan = core.planEviction(areas, { id: 'd', bytes: 100 * MB }, BUDGET);
    expect(plan.impossible).toBe(false);
    expect(plan.fits).toBe(false);
    expect(plan.evict).toEqual(['b']);
    expect(plan.projectedBytes).toBe(350 * MB);
  });

  it('evicts more than one area, oldest first, when one is not enough', () => {
    const areas = [
      { id: 'a', bytes: 250 * MB, savedAt: '2026-01-01T00:00:00Z' },
      { id: 'b', bytes: 250 * MB, savedAt: '2026-01-02T00:00:00Z' },
    ];
    // Standing 500 MB + 300 MB incoming = 800 MB. Evicting only 'a' (the
    // oldest) leaves 550 MB, still over budget, so 'b' has to go too.
    const plan = core.planEviction(areas, { id: 'c', bytes: 300 * MB }, BUDGET);
    expect(plan.evict).toEqual(['a', 'b']);
    expect(plan.projectedBytes).toBe(300 * MB);
  });

  it('a re-download of an existing area frees its own bytes first', () => {
    // 'a' is being re-downloaded at a new size. Its OLD 400 MB must not
    // count against the new run, or every re-download would evict itself.
    const areas = [{ id: 'a', bytes: 400 * MB, savedAt: '2026-01-01T00:00:00Z' }];
    const plan = core.planEviction(areas, { id: 'a', bytes: 450 * MB }, BUDGET);
    expect(plan).toEqual({
      fits: true,
      impossible: false,
      evict: [],
      projectedBytes: 450 * MB,
    });
  });

  it('reports impossible for a run larger than the whole budget, evicting nothing', () => {
    const areas = [{ id: 'a', bytes: 10 * MB, savedAt: '2026-01-01T00:00:00Z' }];
    const plan = core.planEviction(areas, { id: 'b', bytes: 600 * MB }, BUDGET);
    expect(plan).toEqual({
      fits: false,
      impossible: true,
      evict: [],
      projectedBytes: 10 * MB,
    });
  });

  it('breaks a savedAt tie by id, deterministically', () => {
    const areas = [
      { id: 'z', bytes: 300 * MB, savedAt: '2026-01-01T00:00:00Z' },
      { id: 'a', bytes: 300 * MB, savedAt: '2026-01-01T00:00:00Z' },
    ];
    const plan = core.planEviction(areas, { id: 'c', bytes: 100 * MB }, BUDGET);
    // 'a' sorts before 'z' as the tiebreak, so it is evicted first.
    expect(plan.evict).toEqual(['a']);
  });

  it('treats a missing bytes/savedAt as zero/unset rather than throwing', () => {
    const areas = [{ id: 'a', savedAt: '2026-01-01T00:00:00Z' }];
    const plan = core.planEviction(areas, { id: 'b', bytes: 10 * MB }, BUDGET);
    expect(plan.fits).toBe(true);
    expect(plan.projectedBytes).toBe(10 * MB);
  });

  it('treats an empty areas list as an empty standing total', () => {
    const plan = core.planEviction([], { id: 'a', bytes: 10 * MB }, BUDGET);
    expect(plan).toEqual({
      fits: true,
      impossible: false,
      evict: [],
      projectedBytes: 10 * MB,
    });
  });
});

describe('tile sources — several sources, several hosts (SNOW-843)', () => {
  // The real shape this ticket exists for: the swisstopo winter style
  // declares two vector sources, each served from five hosts.
  const HOSTS = [0, 1, 2, 3, 4].map((n) => `https://vectortiles${n}.geo.admin.ch`);
  const RELIEF = HOSTS.map((h) => `${h}/tiles/relief.vt/{z}/{x}/{y}.pbf`);
  const BASE = HOSTS.map((h) => `${h}/tiles/base.vt/{z}/{x}/{y}.pbf`);
  const SOURCES = [RELIEF, BASE];
  /** One tile at z14. (8522 + 5829) % 5 === 1, so MapLibre asks host 1. */
  const ONE_TILE = { z: { 14: [8522, 8522, 5829, 5829] } };

  describe('tileSources', () => {
    it('reads a bare template string as one source with one host', () => {
      // The shape every download record written before this ticket holds.
      expect(core.tileSources(TEMPLATE)).toEqual([[TEMPLATE]]);
    });

    it('takes the nested shape as given, dropping empty sources', () => {
      expect(core.tileSources([RELIEF, [], BASE])).toEqual([RELIEF, BASE]);
    });

    it('reads a flat list as one single-host source each', () => {
      expect(core.tileSources(['a', 'b'])).toEqual([['a'], ['b']]);
    });

    it('answers nothing for anything unusable', () => {
      expect(core.tileSources(null)).toEqual([]);
      expect(core.tileSources('')).toEqual([]);
      expect(core.tileSources({})).toEqual([]);
      expect(core.tileSources([[], [null, 3]])).toEqual([]);
    });
  });

  describe('tileURLs', () => {
    it("picks each source's host the way MapLibre does", () => {
      // MapLibre: urls[(x + y) % urls.length] — CanonicalTileID.url in
      // static/js/maplibre-gl.min.js. Written out here rather than derived,
      // so this asserts the rule and not our restatement of it. The tiles
      // are the ones from the SNOW-843 offline trace, whose hosts the
      // service worker's own log named.
      expect(core.tileURLs([RELIEF], 14, 8522, 5828)[0]).toContain('vectortiles0.');
      expect(core.tileURLs([RELIEF], 14, 8522, 5829)[0]).toContain('vectortiles1.');
      expect(core.tileURLs([RELIEF], 14, 8520, 5827)[0]).toContain('vectortiles2.');
      expect(core.tileURLs([RELIEF], 14, 8521, 5827)[0]).toContain('vectortiles3.');
      expect(core.tileURLs([RELIEF], 14, 8521, 5828)[0]).toContain('vectortiles4.');
    });

    it('emits one URL per source, in style order', () => {
      expect(core.tileURLs(SOURCES, 14, 8522, 5829)).toEqual([
        'https://vectortiles1.geo.admin.ch/tiles/relief.vt/14/8522/5829.pbf',
        'https://vectortiles1.geo.admin.ch/tiles/base.vt/14/8522/5829.pbf',
      ]);
    });

    it('leaves a single-host source alone', () => {
      expect(core.tileURLs([[TEMPLATE]], 14, 8522, 5829)).toEqual([
        'https://tiles.example.com/14/8522/5829.pbf',
      ]);
    });
  });

  describe('tileSourcesKey', () => {
    it('reads a legacy string and its normalised form as the same basemap', () => {
      // What keeps an area downloaded before this ticket, under a
      // single-source basemap, still matching that basemap afterwards.
      expect(core.tileSourcesKey(TEMPLATE)).toBe(core.tileSourcesKey([[TEMPLATE]]));
    });

    it('separates two different source sets', () => {
      expect(core.tileSourcesKey(SOURCES)).not.toBe(core.tileSourcesKey([RELIEF]));
    });

    it("answers '' for an unresolved style, which matches nothing", () => {
      expect(core.tileSourcesKey(null)).toBe('');
      expect(core.tileSourcesKey(null)).not.toBe(core.tileSourcesKey(SOURCES));
    });
  });

  describe('rangesToTileURLs', () => {
    it('fetches every source of every tile', () => {
      expect(core.rangesToTileURLs(SOURCES, ONE_TILE)).toEqual([
        'https://vectortiles1.geo.admin.ch/tiles/relief.vt/14/8522/5829.pbf',
        'https://vectortiles1.geo.admin.ch/tiles/base.vt/14/8522/5829.pbf',
      ]);
    });
  });

  describe('blobFullyCached', () => {
    it('is false while one source of a tile is missing', () => {
      const all = core.rangesToTileURLs(SOURCES, ONE_TILE);
      expect(core.blobFullyCached(SOURCES, ONE_TILE, all)).toBe(true);
      // Relief down, base absent — hillshade with no roads or labels, which
      // is not the area being available offline.
      expect(core.blobFullyCached(SOURCES, ONE_TILE, all.slice(0, 1))).toBe(false);
    });

    it('is false when the tiles are cached under another host', () => {
      // The original bug, stated as an assertion: every tile pinned under
      // host 0, none of them at the host MapLibre asks for.
      const wrongHost = core
        .rangesToTileURLs(SOURCES, ONE_TILE)
        .map((url) => url.replace('vectortiles1.', 'vectortiles0.'));
      expect(core.blobFullyCached(SOURCES, ONE_TILE, wrongHost)).toBe(false);
    });
  });

  describe('cachedTilesFromURLs', () => {
    it('counts a tile only when every source holds it', () => {
      const all = core.rangesToTileURLs(SOURCES, ONE_TILE);
      expect(core.cachedTilesFromURLs(SOURCES, all, 14)).toEqual([
        { z: 14, x: 8522, y: 5829 },
      ]);
      expect(core.cachedTilesFromURLs(SOURCES, all.slice(0, 1), 14)).toEqual([]);
    });

    it('reads a tile once, not once per host it could have come from', () => {
      const all = core.rangesToTileURLs([RELIEF], ONE_TILE);
      expect(core.cachedTilesFromURLs([RELIEF], all, 14)).toHaveLength(1);
    });
  });

  describe('tileGridPlan', () => {
    it("counts every source in a cell's total, so the grid fills honestly", () => {
      const plan = core.tileGridPlan(SOURCES, ONE_TILE);
      expect(plan.urls).toHaveLength(2);
      // Both URLs belong to the one cell — a square is a patch of ground,
      // and the ground is not covered until every layer over it is down.
      expect(plan.cellOfURL).toEqual([0, 0]);
      expect(plan.cells[0].total).toBe(2);
    });
  });

  describe('sourceScaledMb', () => {
    it("charges one estimate per source, at that basemap's own price", () => {
      // SOURCES is a two-source swisstopo spec, so SNOW-868 prices it at
      // 96 KB a tile a source rather than the blob's own 50 KB. With no
      // tile count to recompute from, only the TILE half of `mb` scales:
      // (50 - 2) * 2 * 96/50 rounds up to 185 MB of tiles, plus the
      // documents allowance once — not once per source, which is what the
      // old `mb * sources` charged.
      expect(core.sourceScaledMb(50, SOURCES)).toBe(187);
      // A SINGLE-source NATIONAL style still costs more than the fallback,
      // which is why the old `count <= 1` early return had to become an
      // unresolved-spec test: (50 - 2) * 96/50 -> 93, plus the documents.
      expect(core.sourceScaledMb(50, [RELIEF])).toBe(95);
    });

    it('leaves the estimate alone when the style is unresolved', () => {
      // An unknown basemap must not inflate an estimate on a guess.
      expect(core.sourceScaledMb(50, null)).toBe(50);
    });
  });

  describe('budgetScaleForBBox', () => {
    it('sizes a smaller frame for a two-source basemap', () => {
      const bbox = [7.0, 46.0, 8.0, 47.0];
      const [minZ, maxZ] = core.MICRO_BAND;
      const one = core.budgetScaleForBBox(bbox, minZ, maxZ, 1);
      const two = core.budgetScaleForBBox(bbox, minZ, maxZ, 2);
      expect(two).toBeLessThan(one);
      // The default is the single-source answer, which is what the golden
      // vector above asserts.
      expect(core.budgetScaleForBBox(bbox, minZ, maxZ)).toBe(one);
    });

    it('still fits the ceiling at the size it allows', () => {
      const bbox = [7.0, 46.0, 8.0, 47.0];
      const [minZ, maxZ] = core.MICRO_BAND;
      // The frame is sized at the SAME price the estimate charges it at —
      // size at 50 KB while pricing at 96 and every frame the control lets
      // you draw is over the ceiling, which latches Download off for good
      // (see budgetScaleForBBox's own note).
      const bytesPerTile = core.bytesPerTileForSources(SOURCES);
      const scale = core.budgetScaleForBBox(bbox, minZ, maxZ, 2, undefined, bytesPerTile);
      const width = (bbox[2] - bbox[0]) * scale;
      const height = (bbox[3] - bbox[1]) * scale;
      const cx = (bbox[0] + bbox[2]) / 2;
      const cy = (bbox[1] + bbox[3]) / 2;
      const blob = core.buildBlob(
        [cx - width / 2, cy - height / 2, cx + width / 2, cy + height / 2],
        minZ,
        maxZ,
      );
      expect(core.sourceScaledMb(blob.mb, SOURCES, blob.count)).toBeLessThanOrEqual(
        core.DOWNLOAD_CEILING_MB,
      );
    });
  });
});

describe('bytes per tile, per basemap (SNOW-868)', () => {
  // Real tile-source specs, in the shape `activeBasemapTileSources` hands
  // over. Only the HOST is load-bearing here — that is what the price is
  // resolved from, deliberately, rather than the basemap picker (see
  // `basemapKeyForTileSources`).
  const SWISSTOPO = [0, 1, 2, 3, 4].flatMap((n) => [
    [`https://vectortiles${n}.geo.admin.ch/tiles/relief.vt/{z}/{x}/{y}.pbf`],
    [`https://vectortiles${n}.geo.admin.ch/tiles/base.vt/{z}/{x}/{y}.pbf`],
  ]);
  const SWISSTOPO_TWO_SOURCE = [
    ['https://vectortiles0.geo.admin.ch/tiles/relief.vt/{z}/{x}/{y}.pbf'],
    ['https://vectortiles1.geo.admin.ch/tiles/base.vt/{z}/{x}/{y}.pbf'],
  ];
  const IGN = [['https://data.geopf.fr/tms/1.0.0/PLAN.IGN/{z}/{x}/{y}.pbf']];
  const BASEMAP_AT = [['https://mapsneu.wien.gv.at/basemapv/bmapv/{z}/{x}/{y}.pbf']];
  // OpenFreeMap's origin is deployment-dependent — staging self-hosts at
  // tiles.snowdesk-data.info — so there is no host to match on and it
  // resolves through the fallback, which is its own measured figure.
  const OPENFREEMAP = [['https://tiles.snowdesk-data.info/planet/{z}/{x}/{y}.pbf']];

  describe('basemapKeyForTileSources', () => {
    it('resolves each national basemap from its host', () => {
      expect(core.basemapKeyForTileSources(SWISSTOPO)).toBe('swisstopo_winter');
      expect(core.basemapKeyForTileSources(IGN)).toBe('ign_plan');
      expect(core.basemapKeyForTileSources(BASEMAP_AT)).toBe('basemap_at');
    });

    it('names no basemap for a host it does not know, OpenFreeMap included', () => {
      expect(core.basemapKeyForTileSources(OPENFREEMAP)).toBe('');
      expect(core.basemapKeyForTileSources(null)).toBe('');
    });
  });

  describe('bytesPerTileForSources', () => {
    it("falls back to OpenFreeMap's own measured figure", () => {
      // The fallback IS the default basemap's price (mean 25.2 KB a tile,
      // worst-region p99 34.7), which is why an unmatched host is not a
      // guess — it is the figure the whole estimate was calibrated on.
      expect(core.bytesPerTileForSources(OPENFREEMAP)).toBe(
        core.WORST_CASE_BYTES_PER_TILE,
      );
      // SNOW-1615: no longer a map choice, so a leftover legacy key is
      // priced by the same fallback, which is its own measured figure.
      expect(core.bytesPerTileForBasemap('openfreemap_liberty')).toBe(
        core.WORST_CASE_BYTES_PER_TILE,
      );
    });
  });

  describe('sourceScaledMb', () => {
    it('prices a thousand tiles per basemap', () => {
      // Written out rather than derived, so this asserts the arithmetic and
      // not our restatement of it. 1,000 tiles at each basemap's own figure,
      // times its source count, plus DOWNLOAD_DOCUMENTS_MB once.
      const mb = 51; // what buildBlob would have said on its own
      expect(core.sourceScaledMb(mb, SWISSTOPO_TWO_SOURCE, 1000)).toBe(190);
      expect(core.sourceScaledMb(mb, IGN, 1000)).toBe(96);
      expect(core.sourceScaledMb(mb, BASEMAP_AT, 1000)).toBe(143);
      expect(core.sourceScaledMb(mb, OPENFREEMAP, 1000)).toBe(51);
    });

    it('is exactly a no-op for a single-source basemap at the fallback price', () => {
      // The fallback is buildBlob's OWN arithmetic, so re-pricing a blob it
      // built must return the number it already carries — an estimate that
      // moved here would be this seam inventing megabytes.
      const blob = core.buildBlob([7.0, 46.0, 7.2, 46.2], 10, 12);
      expect(core.sourceScaledMb(blob.mb, OPENFREEMAP, blob.count)).toBe(blob.mb);
      expect(core.sourceScaledMb(blob.mb, OPENFREEMAP)).toBe(blob.mb);
    });

    it('leaves the estimate alone when the style is unresolved', () => {
      // Unchanged rule, narrower test: an unresolved SPEC never inflates an
      // estimate on a guess. A single-source national style is no longer
      // covered by it — those cost more than the fallback and are priced.
      expect(core.sourceScaledMb(42, [])).toBe(42);
      expect(core.sourceScaledMb(42, null)).toBe(42);
    });

    it('charges the documents allowance once, not once per source', () => {
      // The bug the count-based path fixes: `mb * sources` multiplied
      // DOWNLOAD_DOCUMENTS_MB too, so a two-source style was charged 4 MB of
      // style, sprite and TileJSON it fetches one copy of.
      expect(core.sourceScaledMb(2, SWISSTOPO_TWO_SOURCE, 0)).toBe(
        core.DOWNLOAD_DOCUMENTS_MB,
      );
    });

    it('stays above what a real swisstopo download actually wrote', () => {
      // Both figures are OBSERVED, not modelled. The 400-tile sample was
      // fetched from the real hosts over the real CH tile mix and averaged
      // 60.8 KB a tile a source; the Ybrig region download's own trace
      // reported 59.9 KB across 474 URLs. "Up to N MB" is only a promise if
      // the estimate clears both.
      const sampleMb = (400 * 2 * 60.8 * 1024) / (1024 * 1024);
      expect(core.sourceScaledMb(22, SWISSTOPO_TWO_SOURCE, 400)).toBeGreaterThan(
        sampleMb,
      );
      const ybrigMb = (474 * 59.9 * 1024) / (1024 * 1024);
      expect(core.sourceScaledMb(14, SWISSTOPO_TWO_SOURCE, 237)).toBeGreaterThan(
        ybrigMb,
      );
    });
  });

  describe('BYTES_PER_TILE_BY_BASEMAP', () => {
    it('keeps every constant above its measured worst-region p99', () => {
      // A download averages hundreds of tiles, so what the constant has to
      // bound is a DOWNLOAD's mean rather than the fattest tile. Bootstrapped
      // from the 400-tile sample at the real CH region sizes (min 56 tiles,
      // median 181, max 2,816), the worst case is the SMALLEST region:
      // OpenFreeMap 34.7 KB, swisstopo 85.5 KB per source. This is why 72 KB
      // was rejected for swisstopo despite clearing the 60.8 KB mean — a
      // small region would have exceeded it about 1% of the time. Do not
      // "tidy" these downwards without re-measuring; this assertion is what
      // makes that fail loudly.
      // SNOW-1615: OpenFreeMap left the table with the picker; its
      // measured figure now prices the OSM tile past the border.
      expect(core.BEYOND_OSM_BYTES_PER_TILE).toBeGreaterThan(34.7 * 1024);
      expect(core.BYTES_PER_TILE_BY_BASEMAP.swisstopo_winter).toBeGreaterThan(
        85.5 * 1024,
      );
      // The two swisstopo styles differ in paint, not in tile sources, which
      // is also why the host cannot tell them apart — see
      // `basemapKeyForTileSources` on the key being a pricing representative.
      expect(core.BYTES_PER_TILE_BY_BASEMAP.swisstopo_light).toBe(
        core.BYTES_PER_TILE_BY_BASEMAP.swisstopo_winter,
      );
    });

    it('prices only the maps the picker offers (SNOW-1615)', () => {
      expect(Object.keys(core.BYTES_PER_TILE_BY_BASEMAP).sort()).toEqual([
        'basemap_at',
        'ign_plan',
        'swisstopo_light',
        'swisstopo_winter',
      ]);
    });

    it('keeps the two PROVISIONAL constants above their crude samples', () => {
      // IGN and basemap.at have no stratified sample behind them — only CH
      // region geometry exists in the local fixture — so these come from a
      // four-point sample (IGN ~52 KB, basemap.at ~85 KB, the latter with a
      // 782 KB z10 tile in it) scaled by the CH worst-region factor. They are
      // generous rather than accurate, and this guards the direction.
      expect(core.BYTES_PER_TILE_BY_BASEMAP.ign_plan).toBeGreaterThan(52 * 1024);
      expect(core.BYTES_PER_TILE_BY_BASEMAP.basemap_at).toBeGreaterThan(85 * 1024);
    });
  });
});

// ---------------------------------------------------------------------------
// SNOW-847: glyph enumeration
//
// The expression walk is the whole point of these tests. The bug this
// ticket fixes is silent in both directions — a fontstack missed ships an
// area with no labels for those layers, and a non-font string collected
// (an operator name, a property read) puts a URL in the record's `deps`
// that no repair can ever satisfy. The swisstopo shape below is taken from
// the live winter style, where two of the five stacks appear ONLY inside a
// `["match", ["get", "class"], …]`.
// ---------------------------------------------------------------------------

describe('styleFontstacks', () => {
  it('reads a plain text-font array', () => {
    const style = {
      layers: [{ layout: { 'text-font': ['Frutiger Neue Regular'] } }],
    };
    expect(core.styleFontstacks(style)).toEqual(['Frutiger Neue Regular']);
  });

  it('finds a fontstack that appears only inside a match expression', () => {
    // The swisstopo case, verbatim in shape: without the literal walk these
    // two stacks are invisible and towns and lake elevations lose their
    // labels offline.
    const style = {
      layers: [
        {
          layout: {
            'text-font': [
              'match',
              ['get', 'class'],
              'town',
              ['literal', ['Frutiger Neue Medium']],
              'lake_elevation',
              ['literal', ['Frutiger Neue Condensed Medium']],
              ['literal', ['Frutiger Neue Regular']],
            ],
          },
        },
      ],
    };
    expect(core.styleFontstacks(style)).toEqual([
      'Frutiger Neue Condensed Medium',
      'Frutiger Neue Medium',
      'Frutiger Neue Regular',
    ]);
  });

  it('never collects an operator name or a property read as a font', () => {
    // The inverse failure: an earlier version of this walk returned
    // `class`, `lake_elevation` and `town` alongside the real fonts,
    // because it descended into `["get", …]` and took its operand.
    const style = {
      layers: [
        {
          layout: {
            'text-font': ['match', ['get', 'class'], 'town', ['literal', ['Arial Bold']], ['literal', ['Arial Regular']]],
          },
        },
      ],
    };
    const stacks = core.styleFontstacks(style);
    expect(stacks).toEqual(['Arial Bold', 'Arial Regular']);
    for (const name of ['class', 'town', 'get', 'match', 'literal']) {
      expect(stacks).not.toContain(name);
    }
  });

  it('deduplicates across layers and sorts, so a run records a stable list', () => {
    const style = {
      layers: [
        { layout: { 'text-font': ['Noto Sans Regular'] } },
        { layout: { 'text-font': ['Noto Sans Bold', 'Noto Sans Regular'] } },
        { layout: { 'text-font': ['Noto Sans Italic'] } },
      ],
    };
    expect(core.styleFontstacks(style)).toEqual([
      'Noto Sans Bold',
      'Noto Sans Italic',
      'Noto Sans Regular',
    ]);
  });

  it('answers [] for a style with no layers, no layout or no labels', () => {
    expect(core.styleFontstacks(null)).toEqual([]);
    expect(core.styleFontstacks({})).toEqual([]);
    expect(core.styleFontstacks({ layers: [{}] })).toEqual([]);
    expect(core.styleFontstacks({ layers: [{ layout: {} }] })).toEqual([]);
  });
});

describe('glyphURLs', () => {
  const style = {
    glyphs: 'https://vectortiles.geo.admin.ch/fonts/{fontstack}/{range}.pbf',
    layers: [{ layout: { 'text-font': ['Frutiger Neue Regular'] } }],
  };

  it('is the cross product of the style fontstacks and the fixed ranges', () => {
    const urls = core.glyphURLs(style);
    expect(urls).toHaveLength(core.GLYPH_RANGES.length);
    expect(urls[0]).toBe(
      'https://vectortiles.geo.admin.ch/fonts/Frutiger%20Neue%20Regular/0-255.pbf',
    );
  });

  it('percent-encodes the fontstack, matching what MapLibre requests', () => {
    // A pinned entry keyed on an unencoded URL is one nothing ever looks
    // up, so the area reads complete and still renders unlabelled.
    for (const url of core.glyphURLs(style)) {
      expect(url).toContain('Frutiger%20Neue%20Regular');
      expect(url).not.toContain('Frutiger Neue Regular');
    }
  });

  it('covers 8192-8447, the range the 2026-09-08 staging trace caught missing', () => {
    // The regression this ticket's range set exists for: the originally
    // proposed 0-1023 set would not have fetched it.
    expect(core.GLYPH_RANGES).toContain('8192-8447');
    expect(core.glyphURLs(style)).toContain(
      'https://vectortiles.geo.admin.ch/fonts/Frutiger%20Neue%20Regular/8192-8447.pbf',
    );
  });

  it('answers [] for a style with no glyphs template', () => {
    // UNKNOWN, never "no glyphs needed" — the probe reads an empty list as
    // no claim.
    expect(core.glyphURLs({ layers: style.layers })).toEqual([]);
    expect(core.glyphURLs(null)).toEqual([]);
  });
});

/* -------------------------------------------------------------------- *
 * SNOW-924: what an area's boundary contains.
 *
 * The contract these are all about: inside the boundary, everything;
 * outside, whatever happens to be there. Under-fetching is the only
 * defect, so every test below is checking that the selection is big
 * enough rather than that it is tight.
 *
 * SNOW-953 moved the SELECTION to the server — the rectangle predicates
 * and the sweep over 149 real CH boundaries that used to sit here now
 * live in `tests/regions/services/test_area_content.py` and
 * `tests/map/test_area_content_api.py`. What stays is the geometry a
 * client still derives (`featureBBox`, `areaBBox`) and the urls it
 * composes from the server's answer (`areaContentURLs`).
 * -------------------------------------------------------------------- */

describe('featureBBox', () => {
  // Moved here from map.js by SNOW-924, so its coverage moves with it. The
  // flat [w, s, e, n] is this file's convention throughout; map.js keeps a
  // one-line adapter for MapLibre's nested pair.

  it('bounds a Polygon', () => {
    const feature = {
      geometry: { type: 'Polygon', coordinates: [[[7, 46], [8, 46], [8, 47], [7, 47], [7, 46]]] },
    };
    expect(core.featureBBox(feature)).toEqual([7, 46, 8, 47]);
  });

  it('bounds a MultiPolygon across all its parts', () => {
    // The case a Polygon-only walk gets wrong: the second part is what sets
    // the eastern and northern edges.
    const feature = {
      geometry: {
        type: 'MultiPolygon',
        coordinates: [
          [[[7, 46], [7.5, 46], [7.5, 46.5], [7, 46.5], [7, 46]]],
          [[[9, 47], [10, 47], [10, 48], [9, 48], [9, 47]]],
        ],
      },
    };
    expect(core.featureBBox(feature)).toEqual([7, 46, 10, 48]);
  });

  it('says "cannot say" rather than guessing, for geometry it cannot read', () => {
    expect(core.featureBBox(null)).toBe(null);
    expect(core.featureBBox({})).toBe(null);
    expect(core.featureBBox({ geometry: { type: 'Point', coordinates: [7, 46] } })).toBe(null);
    expect(core.featureBBox({ geometry: { type: 'Polygon', coordinates: [] } })).toBe(null);
  });
});

describe('areaBBox', () => {
  it('takes a custom area at its stored box', () => {
    // Preferred over deriving from `z`: the stored box is the ground the
    // user framed, where the derived one is the tiles it landed on.
    expect(core.areaBBox({ bbox: [7, 46, 7.2, 46.2] })).toEqual([7, 46, 7.2, 46.2]);
  });

  it('derives a region area from its tile rows, having no stored box', () => {
    // SNOW-583 replaced a region record's bbox with `z`. The derived box
    // must contain the tiles, which is what makes it safe to select
    // against — checked here by round-tripping a known bbox through
    // buildBlob and back.
    const bbox = [7.0, 46.0, 7.2, 46.2];
    const blob = core.buildBlob(bbox, ...core.MICRO_BAND);
    const derived = core.areaBBox({ z: blob.z });

    expect(derived).not.toBe(null);
    // Tile edges bound the request, so the derived box is a superset —
    // never tighter than what was asked for on any side.
    expect(derived[0]).toBeLessThanOrEqual(bbox[0]);
    expect(derived[1]).toBeLessThanOrEqual(bbox[1]);
    expect(derived[2]).toBeGreaterThanOrEqual(bbox[2]);
    expect(derived[3]).toBeGreaterThanOrEqual(bbox[3]);
  });

  it('reads the clipped row-span shape as well as the rectangle one', () => {
    // Both blob shapes go through `zoomRows`, so a server-clipped region
    // resolves like a locally-built rectangle.
    const rows = core.areaBBox({ z: { 14: { 5815: [8510, 8511], 5820: [8515, 8515] } } });
    const rect = core.areaBBox({ z: { 14: [8510, 8515, 5815, 5820] } });
    expect(rows).toEqual(rect);
  });

  it('has nothing to say about a record carrying neither', () => {
    expect(core.areaBBox(null)).toBe(null);
    expect(core.areaBBox({})).toBe(null);
    expect(core.areaBBox({ z: {} })).toBe(null);
  });
});

describe('areaContentURLs', () => {
  // SNOW-953: the SELECTION moved to `/api/area-content/`, so what is left
  // here is composition — the urls, over the answer the server gives. The
  // rectangle rule those tests used to exercise is now
  // `apps/regions/services/area_content.py`'s, with its own golden vector
  // and its own superset sweep over all 149 real CH boundaries in
  // `tests/map/test_area_content_api.py`.
  const REGIONS = [
    { id: 'CH-1111', slug: 'inside' },
    { id: 'CH-2222', slug: 'straddles' },
  ];
  const DAYS = ['2026-01-06'];

  it('lowercases the region id in the url', () => {
    // `bulletin_detail` is wrapped in `@lowercase_region_id` and 301s a
    // mixed-case one — a redirect the worker would cache as the entry for
    // a url nothing ever requests again.
    const plan = core.areaContentURLs({ regions: [REGIONS[0]], days: DAYS });

    expect(plan.bulletinUrls).toEqual(['/ch-1111/inside/2026-01-06/']);
  });

  it('takes one url per region per day', () => {
    const plan = core.areaContentURLs({
      regions: REGIONS,
      days: ['2026-01-06', '2026-01-07'],
    });

    expect(plan.bulletinUrls).toEqual([
      '/ch-1111/inside/2026-01-06/',
      '/ch-1111/inside/2026-01-07/',
      '/ch-2222/straddles/2026-01-06/',
      '/ch-2222/straddles/2026-01-07/',
    ]);
  });

  it('yields nothing for an answer naming no region', () => {
    const plan = core.areaContentURLs({ regions: [], days: DAYS });

    expect(plan.bulletinUrls).toEqual([]);
  });

  it('skips a region the answer gave no slug for', () => {
    // A url cannot be built without one, and `/ch-3333/undefined/…` is a
    // 404 the worker would cache.
    const plan = core.areaContentURLs({ regions: [{ id: 'CH-3333' }], days: DAYS });

    expect(plan.bulletinUrls).toEqual([]);
  });

  it('takes one UNDATED weather sheet per location inside', () => {
    // Not one per day, and that is correctness rather than thrift: `?date=`
    // selects which Weather ROW the page reads and only today's exists, so
    // a url per day would cache six "no weather was recorded here" pages
    // out of every seven. The forward days live inside that row. See
    // docs/decisions/weather-day-picker-is-a-selector-not-navigation.md.
    const plan = core.areaContentURLs({
      weather: [{ short_id: 'AAAAAAAAAAA' }, { short_id: 'AAAAAAAAAAA' }],
      days: ['2026-01-06', '2026-01-07'],
      weatherDetailTemplate: '/api/weather/__SHORTID__/detail/',
    });

    expect(plan.weatherDetailUrls).toEqual(['/api/weather/AAAAAAAAAAA/detail/']);
  });

  it('yields no weather at all without a template to build one from', () => {
    const plan = core.areaContentURLs({
      weather: [{ short_id: 'AAAAAAAAAAA' }],
      days: DAYS,
    });

    expect(plan.weatherDetailUrls).toEqual([]);
  });

  it('survives an answer that is missing either list', () => {
    const plan = core.areaContentURLs({ days: DAYS });

    expect(plan).toEqual({
      bulletinUrls: [],
      weatherDetailUrls: [],
      regionSheetUrls: [],
      resortSheetUrls: [],
      ratingsUrls: [],
      subdivisionsUrls: [],
      problemTerrainUrls: [],
    });
  });

  it('dates each sheet with the download day when one is named (SNOW-965)', () => {
    // The map's sheet always asks with the map's day, and the worker serves
    // a sheet offline only on an exact match — so the warmed url has to be
    // the one the map reads.
    const plan = core.areaContentURLs({
      weather: [{ short_id: 'AAAAAAAAAAA' }],
      days: ['2026-01-05', '2026-01-06'],
      weatherDetailTemplate: '/api/weather/__SHORTID__/detail/',
      weatherDay: '2026-01-06',
    });

    expect(plan.weatherDetailUrls).toEqual([
      '/api/weather/AAAAAAAAAAA/detail/?date=2026-01-06',
    ]);
  });
});

describe('areaContentURLs — region sheets and dated ratings (SNOW-1312)', () => {
  const SHEET = '/partials/region-sheet/XX-0000/';
  const DAYS = ['2026-01-06', '2026-01-07'];

  it("takes the map's region sheet per region and day, lowercased, `d` first", () => {
    const plan = core.areaContentURLs({
      regions: [
        { id: 'CH-1111', slug: 'inside' },
        { id: 'ch-1111', slug: 'inside' },
        { id: 'FR-01', slug: 'chablais' },
      ],
      days: DAYS,
      regionSheetTemplate: SHEET,
    });

    expect(plan.regionSheetUrls).toEqual([
      '/partials/region-sheet/ch-1111/?d=2026-01-06',
      '/partials/region-sheet/ch-1111/?d=2026-01-07',
      '/partials/region-sheet/fr-01/?d=2026-01-06',
      '/partials/region-sheet/fr-01/?d=2026-01-07',
    ]);
    // Two spellings of one region are one region, for its bulletins too.
    expect(plan.bulletinUrls).toHaveLength(4);
  });

  it('takes no region sheet without days or without a template', () => {
    const regions = [{ id: 'CH-1111', slug: 'inside' }];

    expect(core.areaContentURLs({ regions, days: [], regionSheetTemplate: SHEET })
      .regionSheetUrls).toEqual([]);
    expect(core.areaContentURLs({ regions, days: DAYS }).regionSheetUrls).toEqual([]);
  });

  it("takes the dated ratings feed per day in map.js's boot order", () => {
    const plan = core.areaContentURLs({ days: DAYS, ratingsUrl: '/api/ratings/' });

    expect(plan.ratingsUrls).toEqual([
      '/api/ratings/?d=2026-01-06&country=ch',
      '/api/ratings/?d=2026-01-07&country=ch',
    ]);
    expect(core.areaContentURLs({ days: [], ratingsUrl: '/api/ratings/' }).ratingsUrls)
      .toEqual([]);
  });

  it('takes the dated sub-level feed per day beside the ratings (SNOW-1529)', () => {
    const plan = core.areaContentURLs({
      days: DAYS,
      ratingsUrl: '/api/ratings/',
      subdivisionsUrl: '/api/rating-subdivisions/',
    });

    expect(plan.subdivisionsUrls).toEqual([
      '/api/rating-subdivisions/?d=2026-01-06&country=ch',
      '/api/rating-subdivisions/?d=2026-01-07&country=ch',
    ]);
    expect(core.areaContentURLs({ days: DAYS }).subdivisionsUrls).toEqual([]);
  });

  it('dedupes a repeated day', () => {
    const plan = core.areaContentURLs({
      regions: [{ id: 'CH-1111', slug: 'inside' }],
      days: ['2026-01-06', '2026-01-06'],
      regionSheetTemplate: SHEET,
      ratingsUrl: '/api/ratings/',
    });

    expect(plan.regionSheetUrls).toEqual(['/partials/region-sheet/ch-1111/?d=2026-01-06']);
    expect(plan.ratingsUrls).toEqual(['/api/ratings/?d=2026-01-06&country=ch']);
  });
});

describe('areaContentURLs — resort sheets (SNOW-1318)', () => {
  const SHEET = '/partials/place-sheet/resort/__SLUG__/';
  const DAYS = ['2026-01-06', '2026-01-07'];

  it("takes each resort's place sheet per day, deduplicated, `d` on the url", () => {
    const plan = core.areaContentURLs({
      resorts: [{ slug: 'verbier' }, { slug: 'verbier' }, { slug: 'saas-fee' }, {}, null],
      days: DAYS,
      resortSheetTemplate: SHEET,
    });

    expect(plan.resortSheetUrls).toEqual([
      '/partials/place-sheet/resort/verbier/?d=2026-01-06',
      '/partials/place-sheet/resort/verbier/?d=2026-01-07',
      '/partials/place-sheet/resort/saas-fee/?d=2026-01-06',
      '/partials/place-sheet/resort/saas-fee/?d=2026-01-07',
    ]);
  });

  it('takes no resort sheet without days or without a template', () => {
    const resorts = [{ slug: 'verbier' }];

    expect(core.areaContentURLs({ resorts, days: [], resortSheetTemplate: SHEET })
      .resortSheetUrls).toEqual([]);
    expect(core.areaContentURLs({ resorts, days: DAYS }).resortSheetUrls).toEqual([]);
  });

  it('builds the url map_place_sheet.js asks with', () => {
    expect(core.resortSheetURL(SHEET, 'verbier', '2026-01-06')).toBe(
      '/partials/place-sheet/resort/verbier/?d=2026-01-06',
    );
  });
});

describe('forwardContentDays (SNOW-1312)', () => {
  it('runs from today to the last published day, never before today', () => {
    expect(core.forwardContentDays('2026-01-06', '2026-01-07')).toEqual([
      '2026-01-06',
      '2026-01-07',
    ]);
  });

  it('is today alone without a later ceiling', () => {
    expect(core.forwardContentDays('2026-01-06')).toEqual(['2026-01-06']);
    expect(core.forwardContentDays('2026-01-06', '2026-01-04')).toEqual(['2026-01-06']);
    expect(core.forwardContentDays('2026-01-06', 'garbage')).toEqual(['2026-01-06']);
  });

  it('adds a forward day on screen, and never a past one', () => {
    expect(core.forwardContentDays('2026-01-06', '2026-01-06', '2026-01-09')).toEqual([
      '2026-01-06',
      '2026-01-09',
    ]);
    expect(core.forwardContentDays('2026-01-06', '2026-01-07', '2026-01-05')).toEqual([
      '2026-01-06',
      '2026-01-07',
    ]);
  });

  it("keys its days in the region sheet's own dateKey format", () => {
    // The sheet asks with the scrubber's `YYYY-MM-DD` key, and the warmed
    // url is only found offline if the two agree.
    for (const day of core.forwardContentDays('2026-03-30', '2026-04-01')) {
      expect(day).toMatch(/^\d{4}-\d{2}-\d{2}$/);
    }
    expect(core.forwardContentDays('2026-03-30', '2026-04-01')).toEqual([
      '2026-03-30',
      '2026-03-31',
      '2026-04-01',
    ]);
  });

  it('is empty for an unreadable today', () => {
    expect(core.forwardContentDays('')).toEqual([]);
    expect(core.forwardContentDays(null)).toEqual([]);
  });
});

describe('areaItemURLs (SNOW-965)', () => {
  const TEMPLATES = {
    tripPage: '/trips/__UUID__/',
    tripRoute: '/trips/__UUID__/route.geojson',
    weatherDetail: '/api/weather/__SHORTID__/detail/',
    weatherDay: '2026-01-06',
  };
  const ITEMS = {
    trips: [{ uuid: 'aaaa-1' }, { uuid: 'bbbb-2' }],
    pins: [
      { uuid: 'pin-1', forecast: { short_id: 'OUTSIDE0001' } },
      { uuid: 'pin-2', forecast: null },
      { uuid: 'pin-3', forecast: { short_id: 'OUTSIDE0001' } },
    ],
  };

  it("composes each trip's page and route, then each borrowed sheet", () => {
    expect(core.areaItemURLs(ITEMS, TEMPLATES)).toEqual([
      '/trips/aaaa-1/',
      '/trips/aaaa-1/route.geojson',
      '/trips/bbbb-2/',
      '/trips/bbbb-2/route.geojson',
      '/api/weather/OUTSIDE0001/detail/?date=2026-01-06',
    ]);
  });

  it('never repeats a url the area-content plan already holds', () => {
    // A pin inside the area usually borrows a point that is also inside it,
    // and the area-content plan already names that sheet.
    const urls = core.areaItemURLs(ITEMS, TEMPLATES, [
      '/api/weather/OUTSIDE0001/detail/?date=2026-01-06',
    ]);

    expect(urls).not.toContain('/api/weather/OUTSIDE0001/detail/?date=2026-01-06');
    expect(urls).toHaveLength(4);
  });

  it('drops only the group whose template is missing', () => {
    const noPage = core.areaItemURLs(ITEMS, { ...TEMPLATES, tripPage: '' });
    const noWeather = core.areaItemURLs(ITEMS, { ...TEMPLATES, weatherDetail: undefined });

    expect(noPage).toEqual([
      '/trips/aaaa-1/route.geojson',
      '/trips/bbbb-2/route.geojson',
      '/api/weather/OUTSIDE0001/detail/?date=2026-01-06',
    ]);
    expect(noWeather.some((url) => url.startsWith('/api/weather/'))).toBe(false);
    expect(noWeather).toHaveLength(4);
  });

  it('survives an answer that is missing either list, or none at all', () => {
    expect(core.areaItemURLs(null, TEMPLATES)).toEqual([]);
    expect(core.areaItemURLs({}, TEMPLATES)).toEqual([]);
    expect(core.areaItemURLs({ trips: [{}], pins: [{}] }, TEMPLATES)).toEqual([]);
  });

  describe("each pin's own place sheet (SNOW-1313)", () => {
    const SHEET = '/partials/place-sheet/favourite/00000000-0000-0000-0000-000000000000/';
    const WITH_SHEET = { ...TEMPLATES, favouriteSheet: SHEET };

    it('adds the sheet per pin on the day, and still the forecast it borrows from outside the box', () => {
      const urls = core.areaItemURLs({ pins: ITEMS.pins }, WITH_SHEET);

      expect(urls).toEqual([
        '/partials/place-sheet/favourite/pin-1/?d=2026-01-06',
        // The borrowed point lies outside the box; area-content never named it.
        '/api/weather/OUTSIDE0001/detail/?date=2026-01-06',
        '/partials/place-sheet/favourite/pin-2/?d=2026-01-06',
        '/partials/place-sheet/favourite/pin-3/?d=2026-01-06',
      ]);
    });

    it('adds no sheet without a template, a day or a uuid', () => {
      const noTemplate = core.areaItemURLs({ pins: ITEMS.pins }, TEMPLATES);
      const noDay = core.areaItemURLs({ pins: ITEMS.pins }, { ...WITH_SHEET, weatherDay: '' });
      const noUuid = core.areaItemURLs({ pins: [{ forecast: null }] }, WITH_SHEET);

      for (const urls of [noTemplate, noDay]) {
        expect(urls.some((url) => url.startsWith('/partials/'))).toBe(false);
      }
      expect(noUuid).toEqual([]);
    });

    it("favouriteSheetURL is the map's own request, and needs a day", () => {
      expect(core.favouriteSheetURL(SHEET, 'pin-1', '2026-10-30')).toBe(
        '/partials/place-sheet/favourite/pin-1/?d=2026-10-30',
      );
      expect(core.favouriteSheetURL(SHEET, 'pin-1', '')).toBeNull();
      expect(core.favouriteSheetURL('/partials/place-sheet/favourite/__UUID__/', 'pin-1', '2026-10-30'))
        .toBeNull();
    });
  });
});

describe('areaItemExpectation and stampContentRecord (SNOW-1308)', () => {
  const TEMPLATES = {
    tripPage: '/trips/__UUID__/',
    tripRoute: '/trips/__UUID__/route.geojson',
    weatherDetail: '/api/weather/__SHORTID__/detail/',
    weatherDay: '2026-01-06',
    favouriteSheet: '/partials/place-sheet/favourite/00000000-0000-0000-0000-000000000000/',
  };
  const ITEMS = {
    trips: [{ uuid: 'trip-1', name: 'Saturday tour' }, { name: 'no uuid' }],
    pins: [
      { uuid: 'pin-1', name: 'Hut', forecast: { short_id: 'OUT1' } },
      { uuid: 'pin-2', forecast: null },
    ],
  };

  it('keeps each item by name with its own urls', () => {
    expect(core.areaItemExpectation(ITEMS, TEMPLATES)).toEqual({
      trips: [
        {
          uuid: 'trip-1',
          name: 'Saturday tour',
          urls: ['/trips/trip-1/', '/trips/trip-1/route.geojson'],
        },
      ],
      pins: [
        {
          uuid: 'pin-1',
          name: 'Hut',
          urls: [
            '/partials/place-sheet/favourite/pin-1/?d=2026-01-06',
            '/api/weather/OUT1/detail/?date=2026-01-06',
          ],
        },
        { uuid: 'pin-2', name: '', urls: ['/partials/place-sheet/favourite/pin-2/?d=2026-01-06'] },
      ],
    });
  });

  it('is the composition areaItemURLs fetches, so the two cannot drift', () => {
    const expected = core.areaItemExpectation(ITEMS, TEMPLATES);
    const flat = [...expected.trips, ...expected.pins].flatMap((item) => item.urls);
    expect(core.areaItemURLs(ITEMS, TEMPLATES)).toEqual(flat);
  });

  it('a successful sync stamps contentAt and the expectation, and clears the flag', () => {
    const expectation = core.areaItemExpectation(ITEMS, TEMPLATES);
    const next = core.stampContentRecord(
      { id: 'custom-a', contentIncomplete: true },
      true,
      expectation,
      '2026-01-06T08:00:00.000Z',
    );
    expect(next).toEqual({
      id: 'custom-a',
      contentAt: '2026-01-06T08:00:00.000Z',
      // No principal on the expectation, so none on the stamp.
      items: { ...expectation, principal: null },
    });
    expect('contentIncomplete' in next).toBe(false);
  });

  it('attributes the names only when the answer is the page\'s account', () => {
    // `X-Snowdesk-Principal` against the page's `pwa-user-id`: agreeing,
    // disagreeing (a sign-in in another tab), and absent (anonymous).
    const expectation = core.areaItemExpectation(ITEMS, TEMPLATES);

    expect(core.attestedExpectation(expectation, 'acct-A', 'acct-A').principal).toBe('acct-A');
    expect(core.attestedExpectation(expectation, 'acct-B', 'acct-A').principal).toBe('');
    expect(core.attestedExpectation(expectation, '', 'acct-A').principal).toBe('');
    expect(core.attestedExpectation(expectation, null, '').principal).toBe('');
    expect(core.attestedExpectation(null, 'acct-A', 'acct-A')).toBeNull();
  });

  it("stamps the syncing session's principal with the names (SNOW-1308 review)", () => {
    // Not the area's own: an area A downloaded can be synced by B, and the
    // names written are B's.
    const expectation = { ...core.areaItemExpectation(ITEMS, TEMPLATES), principal: 'acct-B' };
    const next = core.stampContentRecord({ id: 'a', principal: 'acct-A' }, true, expectation, 'x');

    expect(next.principal).toBe('acct-A');
    expect(next.items.principal).toBe('acct-B');
  });

  it('a sync that did not ask for items leaves the old expectation alone', () => {
    const old = { trips: [], pins: [] };
    const next = core.stampContentRecord({ id: 'a', items: old }, true, null, 'x');
    expect(next.items).toBe(old);
  });

  it('a short sync flags the record and touches neither stamp', () => {
    const entry = { id: 'a', contentAt: 'old', items: { trips: [], pins: [] } };
    const next = core.stampContentRecord(entry, false, { trips: [{ uuid: 'n' }], pins: [] });
    expect(next).toEqual({ ...entry, contentIncomplete: true });
  });
});

describe('areaContentURLs — the problem-terrain feed (SNOW-1379)', () => {
  const DAYS = ['2026-01-06', '2026-01-07'];
  const SWISS = [{ id: 'CH-4115', slug: 'martigny-verbier' }];
  const FRENCH = [{ id: 'FR-01', slug: 'chablais' }];

  it('takes one url per forward day for a terrain area inside CH', () => {
    const plan = core.areaContentURLs({ regions: SWISS, days: DAYS, terrain: true });

    expect(plan.problemTerrainUrls).toEqual([
      '/api/problem-terrain/?d=2026-01-06',
      '/api/problem-terrain/?d=2026-01-07',
    ]);
  });

  it('takes it once per day however many Swiss regions the area holds', () => {
    const plan = core.areaContentURLs({
      regions: [...SWISS, { id: 'CH-4116', slug: 'next-door' }, ...FRENCH],
      days: ['2026-01-06', '2026-01-06'],
      terrain: true,
    });

    expect(plan.problemTerrainUrls).toEqual(['/api/problem-terrain/?d=2026-01-06']);
  });

  it('takes none without terrain tiles', () => {
    expect(core.areaContentURLs({ regions: SWISS, days: DAYS }).problemTerrainUrls).toEqual([]);
    expect(
      core.areaContentURLs({ regions: SWISS, days: DAYS, terrain: false }).problemTerrainUrls,
    ).toEqual([]);
  });

  it('takes none for an area with no region in a terrain country', () => {
    const plan = core.areaContentURLs({ regions: FRENCH, days: DAYS, terrain: true });

    expect(plan.problemTerrainUrls).toEqual([]);
    expect(core.areaContentURLs({ days: DAYS, terrain: true }).problemTerrainUrls).toEqual([]);
  });

  it('takes none without days', () => {
    expect(
      core.areaContentURLs({ regions: SWISS, days: [], terrain: true }).problemTerrainUrls,
    ).toEqual([]);
  });

  it("is the url map.js's refreshBulletinTerrainDay fetches, byte for byte", () => {
    // The worker answers 'public-json' on an exact url, so a warmed copy
    // under any other spelling would never be found offline.
    const source = readFileSync(resolve(__dirname, '../../static/js/map.js'), 'utf8');
    const match = /fetch\(`(\/api\/problem-terrain\/[^`]*)`/.exec(source);
    expect(match).not.toBeNull();
    const day = '2026-01-06';
    const mapUrl = match[1].replace('${encodeURIComponent(date)}', encodeURIComponent(day));

    expect(core.problemTerrainURL(day)).toBe(mapUrl);
  });
});

describe('withProblemTerrain and its stamp (SNOW-1379)', () => {
  const URLS = ['/api/problem-terrain/?d=2026-01-06'];

  it('adds the urls to an expectation, and makes one from nothing', () => {
    const things = { trips: [], pins: [], principal: 'acct-A' };

    expect(core.withProblemTerrain(things, URLS)).toEqual({ ...things, problemTerrain: URLS });
    expect(core.withProblemTerrain(null, URLS)).toEqual({ problemTerrain: URLS });
    expect(core.withProblemTerrain(null, undefined)).toEqual({ problemTerrain: [] });
  });

  it('stamps the urls with the things', () => {
    const expectation = core.withProblemTerrain({ trips: [], pins: [], principal: 'p' }, URLS);
    const next = core.stampContentRecord({ id: 'a' }, true, expectation, 'x');

    expect(next.items).toEqual({ trips: [], pins: [], principal: 'p', problemTerrain: URLS });
  });

  it('stamps them alone after a signed-out sync, keeping the things already held', () => {
    const old = { trips: [{ uuid: 't' }], pins: [], principal: 'p' };
    const next = core.stampContentRecord(
      { id: 'a', items: old },
      true,
      core.withProblemTerrain(null, URLS),
      'x',
    );

    expect(next.items).toEqual({ ...old, problemTerrain: URLS });
  });

  it('a short sync stamps none', () => {
    const entry = { id: 'a', contentAt: 'old' };
    const next = core.stampContentRecord(entry, false, core.withProblemTerrain(null, URLS));

    expect(next).toEqual({ ...entry, contentIncomplete: true });
  });
});

describe('weatherDetailURL (SNOW-965)', () => {
  it('is undated without a day and dated with one', () => {
    const template = '/api/weather/__SHORTID__/detail/';

    expect(core.weatherDetailURL(template, 'AAAAAAAAAAA')).toBe(
      '/api/weather/AAAAAAAAAAA/detail/',
    );
    expect(core.weatherDetailURL(template, 'AAAAAAAAAAA', '2026-01-06')).toBe(
      '/api/weather/AAAAAAAAAAA/detail/?date=2026-01-06',
    );
  });
});

/* -------------------------------------------------------------------- *
 * SNOW-1072: the terrain-class tiles the terrain filter paints from.
 *
 * The one overlay tile family a download pins since SNOW-1073 removed the
 * swisstopo slope raster (the slope layer paints from these now), and an
 * opt-in one:
 * the functions here are pure, and whether a download calls them at all is
 * the area's `terrain` flag, decided by the caller. What has to hold here
 * is the superset rule every tile family follows — inside the area and the
 * tileset's own coverage and band, every tile the filter can ask for is
 * listed — and that the URL is the one the filter's own fetch builds.
 * -------------------------------------------------------------------- */

describe('terrainClassTileURLs', () => {
  const TEMPLATE = 'https://tiles.snowdesk-data.info/terrain-class/v2/{z}/{x}/{y}.png';
  // A coverage rectangle (swissALTI3D's box, terrain_filter_core.js's
  // SWISS_BOUNDS) and the band, restated rather than imported so a change
  // there shows up here as a deliberate edit. The outline the live callers
  // add (SNOW-1459) is tested below.
  const COVERAGE = [5.9503666, 45.7213375, 10.4998461, 47.8216742];
  const MIN_Z = 12;
  const MAX_Z = 14;
  // Verbier, inside the coverage.
  const BBOX = [7.2, 46.05, 7.3, 46.12];

  it('builds the URL the filter fetches, three substitutions on the template', () => {
    const blob = { z: { 12: { 1455: [2130, 2131] } } };
    expect(core.terrainClassTileURLs(TEMPLATE, blob, COVERAGE, MIN_Z, MAX_Z)).toEqual([
      'https://tiles.snowdesk-data.info/terrain-class/v2/12/2130/1455.png',
      'https://tiles.snowdesk-data.info/terrain-class/v2/12/2131/1455.png',
    ]);
  });

  it('pins z12-14 only, out of a z10-14 download band', () => {
    const blob = core.buildBlob(BBOX, 10, 14);
    const urls = core.terrainClassTileURLs(TEMPLATE, blob, COVERAGE, MIN_Z, MAX_Z);
    const zooms = new Set(urls.map((url) => Number(url.split('/').slice(-3)[0])));
    expect([...zooms].sort()).toEqual([12, 13, 14]);
  });

  it('drops tiles outside the tileset coverage', () => {
    // x=2200 at z12 is ~13.4°E, east of the coverage's 10.5°E edge.
    const inside = { z: { 12: { 1455: [2130, 2130] } } };
    const outside = { z: { 12: { 1455: [2200, 2200] } } };
    expect(core.terrainClassTileURLs(TEMPLATE, inside, COVERAGE, MIN_Z, MAX_Z)).toHaveLength(1);
    expect(core.terrainClassTileURLs(TEMPLATE, outside, COVERAGE, MIN_Z, MAX_Z)).toEqual([]);
  });

  it('lists every tile the filter can ask for inside the area (the superset rule)', () => {
    // The filter's source asks for z12-14 tiles over the visible ground,
    // bounded by the coverage rectangle. Inside the area, each of those
    // must be pinned — under-fetching is the only defect.
    const blob = core.buildBlob(BBOX, 10, 14);
    const pinned = new Set(core.terrainClassTileURLs(TEMPLATE, blob, COVERAGE, MIN_Z, MAX_Z));
    const ranges = core.tileRangesForBBox(BBOX, MIN_Z, MAX_Z);
    let checked = 0;
    for (const [zKey, [xmin, xmax, ymin, ymax]] of Object.entries(ranges)) {
      for (let x = xmin; x <= xmax; x += 1) {
        for (let y = ymin; y <= ymax; y += 1) {
          const url = TEMPLATE.replace('{z}', zKey)
            .replace('{x}', String(x))
            .replace('{y}', String(y));
          expect(pinned.has(url)).toBe(true);
          checked += 1;
        }
      }
    }
    expect(checked).toBeGreaterThan(0);
  });

  // SNOW-1138: the per-record rule, moved here from the map module so the
  // /offline/ report applies the one the Manage downloads sheet does.
  it('derives an area record’s class tiles from its z, or its bbox and band', () => {
    const z = { 12: { 1455: [2130, 2131] } };
    expect(
      core.areaTerrainClassTileURLs({ terrain: true, z }, TEMPLATE, COVERAGE, MIN_Z, MAX_Z),
    ).toEqual(core.terrainClassTileURLs(TEMPLATE, { z }, COVERAGE, MIN_Z, MAX_Z));
    expect(
      core.areaTerrainClassTileURLs(
        { terrain: true, bbox: BBOX, band: [10, 14] },
        TEMPLATE,
        COVERAGE,
        MIN_Z,
        MAX_Z,
      ),
    ).toEqual(
      core.terrainClassTileURLs(TEMPLATE, core.buildBlob(BBOX, 10, 14), COVERAGE, MIN_Z, MAX_Z),
    );
  });

  it('derives nothing for an area without the opt-in, a template or any ground', () => {
    const z = { 12: { 1455: [2130, 2131] } };
    expect(core.areaTerrainClassTileURLs({ z }, TEMPLATE, COVERAGE, MIN_Z, MAX_Z)).toEqual([]);
    expect(core.areaTerrainClassTileURLs({ terrain: true, z }, '', COVERAGE, MIN_Z, MAX_Z)).toEqual(
      [],
    );
    expect(core.areaTerrainClassTileURLs({ terrain: true }, TEMPLATE, COVERAGE, MIN_Z, MAX_Z)).toEqual(
      [],
    );
    expect(core.areaTerrainClassTileURLs(null, TEMPLATE, COVERAGE, MIN_Z, MAX_Z)).toEqual([]);
  });

  it('answers [] without a template, a blob or any ranges', () => {
    const blob = { z: { 12: { 1455: [2130, 2130] } } };
    expect(core.terrainClassTileURLs('', blob, COVERAGE, MIN_Z, MAX_Z)).toEqual([]);
    expect(core.terrainClassTileURLs(TEMPLATE, null, COVERAGE, MIN_Z, MAX_Z)).toEqual([]);
    expect(core.terrainClassTileURLs(TEMPLATE, {}, COVERAGE, MIN_Z, MAX_Z)).toEqual([]);
  });

  it('rebuilds the same set from a custom area bbox + band', () => {
    // What a run fetches and what a later probe derives must be one list.
    const fetched = core.terrainClassTileURLs(
      TEMPLATE,
      core.buildBlob(BBOX, 10, 14),
      COVERAGE,
      MIN_Z,
      MAX_Z,
    );
    const derived = core.terrainClassTileURLs(
      TEMPLATE,
      core.buildBlob(BBOX, 10, 14),
      COVERAGE,
      MIN_Z,
      MAX_Z,
    );
    expect(derived).toEqual(fetched);
  });

  it('keeps a tile that straddles the coverage edge, since it carries data inside', () => {
    // Overlap, not containment: clipping to fully-contained tiles would
    // leave an unpainted margin all round a border region. x=2115 at z12
    // spans ~5.89-5.98°E, across the coverage's 5.95°E western edge.
    const blob = { z: { 12: { 1455: [2115, 2115] } } };
    expect(core.terrainClassTileURLs(TEMPLATE, blob, COVERAGE, MIN_Z, MAX_Z)).toHaveLength(1);
  });

  it('handles the clipped row-span shape as well as a rectangle', () => {
    // A region blob's rows are per-y spans (SNOW-583) and need not be
    // contiguous; `zoomRows` normalises both, and the walk goes through it.
    const rect = { z: { 12: [2130, 2131, 1455, 1456] } };
    const spans = { z: { 12: { 1455: [2130, 2131], 1456: [2130, 2131] } } };
    expect(core.terrainClassTileURLs(TEMPLATE, rect, COVERAGE, MIN_Z, MAX_Z).sort()).toEqual(
      core.terrainClassTileURLs(TEMPLATE, spans, COVERAGE, MIN_Z, MAX_Z).sort(),
    );
  });

  it('is the only overlay family left: slopeTileURLs went with the raster (SNOW-1073)', () => {
    expect(core.slopeTileURLs).toBeUndefined();
  });
});

describe('terrainClassTileCount / terrainClassMb', () => {
  const COVERAGE = [5.9503666, 45.7213375, 10.4998461, 47.8216742];
  const BBOX = [7.2, 46.05, 7.3, 46.12];

  it('counts what terrainClassTileURLs lists', () => {
    const blob = core.buildBlob(BBOX, 10, 14);
    expect(core.terrainClassTileCount(blob, COVERAGE, 12, 14)).toBe(
      core.terrainClassTileURLs('t/{z}/{x}/{y}', blob, COVERAGE, 12, 14).length,
    );
  });

  it('prices a tile at TERRAIN_CLASS_BYTES_PER_TILE, rounded up to the MB', () => {
    expect(core.TERRAIN_CLASS_BYTES_PER_TILE).toBe(88 * 1024);
    // ~130 tiles (CH-4115) is ~11 MB, rounded up.
    expect(core.terrainClassMb(130)).toBe(12);
    expect(core.terrainClassMb(1)).toBe(1);
  });

  it('is 0 for no tiles, so a download without terrain adds nothing', () => {
    expect(core.terrainClassMb(0)).toBe(0);
    expect(core.terrainClassMb(NaN)).toBe(0);
  });
});

// SNOW-1728: the 40 m slope tiles, priced apart and clipped to Swiss ground.
describe('terrainMsaMb / swissTileTest (SNOW-1728)', () => {
  it('prices a tile at TERRAIN_MSA_BYTES_PER_TILE, rounded up to the MB', () => {
    expect(core.TERRAIN_MSA_BYTES_PER_TILE).toBe(32 * 1024);
    expect(core.terrainMsaMb(130)).toBe(5);
    expect(core.terrainMsaMb(0)).toBe(0);
    expect(core.terrainMsaMb(NaN)).toBe(0);
  });

  it('holds a tile that touches the outline and no other', () => {
    // One z12 tile's worth of ground, by a corner inside tile 12/2130/1455.
    const [west, , , north] = core.tileBounds(12, 2130, 1455);
    const d = 0.002;
    const extent = [[[
      [west - 1, north - d], [west + d, north - d], [west + d, north + 1], [west - 1, north + 1],
      [west - 1, north - d],
    ]]];
    const holds = core.swissTileTest(extent);
    expect(holds(12, 2130, 1455)).toBe(true);
    expect(holds(12, 2129, 1454)).toBe(true);
    expect(holds(12, 2131, 1455)).toBe(false);
    expect(holds(12, 2130, 1456)).toBe(false);
    // Asked again, the same answer from memory.
    expect(holds(12, 2131, 1455)).toBe(false);
  });

  it('is null without an outline, so the rectangle alone decides', () => {
    expect(core.swissTileTest(null)).toBeNull();
    expect(core.swissTileTest([])).toBeNull();
  });
});

// SNOW-1459: the class tiles reach the Alps as an outline, so every list
// and price takes terrain_filter_core's tileInCoverage after the rectangle;
// the elevation tiles stay on swissALTI3D's box.
describe('the class tiles\' coverage outline (SNOW-1459)', () => {
  const terrain = self.pwaTerrainFilterCore;
  const TEMPLATE = 't/{z}/{x}/{y}';
  const DEM = 'd/{z}/{x}/{y}';
  const ZILLERTAL = [11.8, 47.1, 11.9, 47.2];
  const MILAN = [9.15, 45.43, 9.23, 45.5];
  const classTiles = (blob, coverage) => core.terrainClassTileURLs(
    TEMPLATE, blob, terrain.COVERAGE_BOUNDS, terrain.MIN_ZOOM, terrain.MAX_ZOOM, coverage,
  );

  it('lists and prices an Austrian area\'s class tiles, and none of its elevation tiles', () => {
    const blob = core.buildBlob(ZILLERTAL, 10, 14);
    const urls = classTiles(blob, terrain.tileInCoverage);
    expect(urls.length).toBeGreaterThan(0);
    expect(urls).toEqual(classTiles(blob));
    expect(core.terrainClassTileCount(
      blob, terrain.COVERAGE_BOUNDS, terrain.MIN_ZOOM, terrain.MAX_ZOOM, terrain.tileInCoverage,
    )).toBe(urls.length);
    expect(core.elevationTileURLs(DEM, blob, terrain.SWISS_BOUNDS)).toEqual([]);
    expect(core.areaElevationTileURLs(
      { terrain: true, bbox: ZILLERTAL, band: [10, 14], basemapKey: 'swisstopo_winter' },
      DEM,
      terrain.SWISS_BOUNDS,
    )).toEqual([]);
  });

  it('lists, prices and derives nothing inside the bbox but outside the outline', () => {
    const blob = core.buildBlob(MILAN, 10, 14);
    expect(classTiles(blob).length).toBeGreaterThan(0);
    expect(classTiles(blob, terrain.tileInCoverage)).toEqual([]);
    expect(core.terrainClassTileCount(
      blob, terrain.COVERAGE_BOUNDS, terrain.MIN_ZOOM, terrain.MAX_ZOOM, terrain.tileInCoverage,
    )).toBe(0);
    expect(core.areaTerrainClassTileURLs(
      { terrain: true, bbox: MILAN, band: [10, 14] },
      TEMPLATE,
      terrain.COVERAGE_BOUNDS,
      terrain.MIN_ZOOM,
      terrain.MAX_ZOOM,
      terrain.tileInCoverage,
    )).toEqual([]);
  });

  it('passes the outline through an area record\'s rows', () => {
    const z = { 12: { 1455: [2130, 2131] } };
    const none = () => false;
    expect(core.areaTerrainClassTileURLs(
      { terrain: true, z }, TEMPLATE, terrain.COVERAGE_BOUNDS, 12, 14, none,
    )).toEqual([]);
    expect(core.areaTerrainClassTileURLs(
      { terrain: true, z }, TEMPLATE, terrain.COVERAGE_BOUNDS, 12, 14,
    )).toHaveLength(2);
  });

  it('asks the outline only of tiles the rectangle lets through', () => {
    const asked = [];
    const blob = { z: { 12: { 1455: [2100, 2130] } } };
    core.terrainClassTileCount(blob, [5.9, 45.7, 6.0, 47.8], 12, 14, (z, x, y) => {
      asked.push(x);
      return true;
    });
    expect(asked.length).toBeGreaterThan(0);
    expect(asked.length).toBeLessThan(31);
  });
});

describe('terrainScaledBytesPerTile', () => {
  it('leaves the basemap price alone without terrain data', () => {
    expect(core.terrainScaledBytesPerTile(96 * 1024, 2, false)).toBe(96 * 1024);
  });

  it('adds the class tile, spread over the sources the frame multiplies by', () => {
    const per = core.terrainScaledBytesPerTile(96 * 1024, 2, true);
    expect(per * 2).toBe(96 * 1024 * 2 + core.TERRAIN_CLASS_BYTES_PER_TILE);
  });

  it('shrinks the frame budgetScaleForBBox allows once terrain is on', () => {
    // The ceiling has to hold the class tiles too.
    const bbox = [6.5, 45.9, 8.5, 46.9];
    const without = core.budgetScaleForBBox(bbox, 10, 14, 1, 200, 50 * 1024);
    const withTerrain = core.budgetScaleForBBox(
      bbox,
      10,
      14,
      1,
      200,
      core.terrainScaledBytesPerTile(50 * 1024, 1, true),
    );
    expect(withTerrain).toBeLessThan(without);
  });

  // SNOW-1453: elevation rides on terrain data where the page pins it.
  it('adds the elevation tile’s share of the band when elevation is pinned too', () => {
    const per = core.terrainScaledBytesPerTile(96 * 1024, 2, true, true);
    expect(per * 2).toBeCloseTo(
      96 * 1024 * 2 + core.TERRAIN_CLASS_BYTES_PER_TILE + core.ELEVATION_BYTES_PER_TILE / 3,
    );
    // Without terrain data there is no elevation to charge.
    expect(core.terrainScaledBytesPerTile(96 * 1024, 2, false, true)).toBe(96 * 1024);
  });

  // SNOW-1728: one 40 m slope tile per class tile, so charged as one is.
  it('adds the 40 m slope tile when it is pinned too', () => {
    const per = core.terrainScaledBytesPerTile(96 * 1024, 2, true, false, true);
    expect(per * 2).toBe(
      96 * 1024 * 2 + core.TERRAIN_CLASS_BYTES_PER_TILE + core.TERRAIN_MSA_BYTES_PER_TILE,
    );
    expect(core.terrainScaledBytesPerTile(96 * 1024, 2, false, false, true)).toBe(96 * 1024);
  });

  it('keeps a frame drawn up to the ceiling under it with elevation on', () => {
    // The charge is per frame tile; what the elevation really costs is its
    // own tile count. At the ceiling the first must cover the second.
    const bbox = [7.0, 46.0, 7.4, 46.3];
    const blob = core.buildBlob(bbox, 10, 14);
    const charged = core.tileCount(blob.z) * core.ELEVATION_BYTES_PER_TILE / 3;
    const real = core.elevationTileCount(blob, null) * core.ELEVATION_BYTES_PER_TILE;
    expect(charged).toBeGreaterThan(real);
  });
});

/* -------------------------------------------------------------------- *
 * SNOW-1453: the elevation tiles the 3D map draws its terrain from,
 * pinned with terrain data so 3D works offline in a downloaded area.
 * -------------------------------------------------------------------- */

describe('elevationTileURLs / elevationTileCount / elevationMb (SNOW-1453)', () => {
  const DEM = 'https://tiles.snowdesk-data.info/dem/2026-11/{z}/{x}/{y}.webp';
  // terrain_filter_core.js's SWISS_BOUNDS, restated as the class tests do.
  const COVERAGE = [5.9503666, 45.7213375, 10.4998461, 47.8216742];
  // Verbier, inside the coverage.
  const BBOX = [7.2, 46.05, 7.3, 46.12];
  const zoomOf = (url) => Number(url.split('/').slice(-3)[0]);

  it('pins the z10-13 band out of a z10-14 download, and its z7-9 parents', () => {
    const urls = core.elevationTileURLs(DEM, core.buildBlob(BBOX, 10, 14), COVERAGE);
    const zooms = [...new Set(urls.map(zoomOf))].sort((a, b) => a - b);
    expect(zooms).toEqual([7, 8, 9, 10, 11, 12, 13]);
    expect(core.ELEVATION_BAND).toEqual([10, 13]);
    expect(core.ELEVATION_PARENT_MIN_ZOOM).toBe(7);
  });

  it('adds each z10 tile’s parents once, shallowest first', () => {
    // Two z10 tiles side by side share every parent above z10 here.
    const blob = { z: { 10: { 360: [532, 533] } } };
    expect(core.elevationTileURLs('d/{z}/{x}/{y}', blob, COVERAGE)).toEqual([
      'd/7/66/45',
      'd/8/133/90',
      'd/9/266/180',
      'd/10/532/360',
      'd/10/533/360',
    ]);
  });

  it('builds the URL the 3D loader asks for (map_3d_core.tileUrl)', async () => {
    await import('../../static/js/map_3d_core.js');
    const blob = { z: { 13: { 2885: [4262, 4262] } } };
    const tile = { z: 13, x: 4262, y: 2885 };
    expect(core.elevationTileURLs(DEM, blob, COVERAGE)).toContain(
      self.pwaMap3dCore.tileUrl(DEM, tile),
    );
  });

  it('drops tiles outside the elevation coverage, parents included', () => {
    // x=550 at z10 is ~13.4°E, east of the coverage's 10.5°E edge.
    const outside = { z: { 10: { 360: [550, 550] } } };
    expect(core.elevationTileURLs(DEM, outside, COVERAGE)).toEqual([]);
    expect(core.elevationTileCount(outside, COVERAGE)).toBe(0);
  });

  it('counts what elevationTileURLs lists', () => {
    const blob = core.buildBlob(BBOX, 10, 14);
    expect(core.elevationTileCount(blob, COVERAGE)).toBe(
      core.elevationTileURLs(DEM, blob, COVERAGE).length,
    );
  });

  it('answers [] without a template or ground', () => {
    expect(core.elevationTileURLs('', core.buildBlob(BBOX, 10, 14), COVERAGE)).toEqual([]);
    expect(core.elevationTileURLs(DEM, null, COVERAGE)).toEqual([]);
    expect(core.elevationTileCount({}, COVERAGE)).toBe(0);
  });

  it('prices a tile at 192 KiB, above the 125-195 KB sample, rounded up to the MB', () => {
    expect(core.ELEVATION_BYTES_PER_TILE).toBe(192 * 1024);
    // A median Swiss region's ~60 tiles are ~11.5 MB charged.
    expect(core.elevationMb(60)).toBe(12);
    expect(core.elevationMb(1)).toBe(1);
    expect(core.elevationMb(0)).toBe(0);
    expect(core.elevationMb(NaN)).toBe(0);
  });

  it('derives an area’s elevation tiles from its z, or its bbox and band, on its terrain flag', () => {
    const z = { 10: { 360: [532, 533] } };
    const on3d = { terrain: true, basemapKey: 'swisstopo_winter' };
    expect(core.areaElevationTileURLs({ ...on3d, z }, DEM, COVERAGE)).toEqual(
      core.elevationTileURLs(DEM, { z }, COVERAGE),
    );
    expect(
      core.areaElevationTileURLs({ ...on3d, bbox: BBOX, band: [10, 14] }, DEM, COVERAGE),
    ).toEqual(core.elevationTileURLs(DEM, core.buildBlob(BBOX, 10, 14), COVERAGE));
    // Gated on terrain data, a template and some ground.
    expect(core.areaElevationTileURLs({ basemapKey: 'swisstopo_winter', z }, DEM, COVERAGE)).toEqual([]);
    expect(core.areaElevationTileURLs({ ...on3d, z }, '', COVERAGE)).toEqual([]);
    expect(core.areaElevationTileURLs(on3d, DEM, COVERAGE)).toEqual([]);
    expect(core.areaElevationTileURLs(null, DEM, COVERAGE)).toEqual([]);
  });

  it('expects none of an area on a basemap other than the 3D one (SNOW-1453 review)', () => {
    const z = { 10: { 360: [532, 533] } };
    expect(core.ELEVATION_BASEMAP_KEY).toBe('swisstopo_winter');
    expect(core.elevationBasemap('swisstopo_winter')).toBe(true);
    expect(core.elevationBasemap('ign_plan')).toBe(false);
    expect(core.elevationBasemap(null)).toBe(false);
    expect(
      core.areaElevationTileURLs({ terrain: true, basemapKey: 'ign_plan', z }, DEM, COVERAGE),
    ).toEqual([]);
    expect(core.areaElevationTileURLs({ terrain: true, z }, DEM, COVERAGE)).toEqual([]);
  });
});

describe('elevationAreaBoxes (SNOW-1453)', () => {
  const DEM = 'https://tiles.snowdesk-data.info/dem/2026-11/{z}/{x}/{y}.webp';
  const OLD = 'https://tiles.snowdesk-data.info/dem/2025-11/{z}/{x}/{y}.webp';
  const BBOX = [7.2, 46.05, 7.3, 46.12];

  const ON_3D = 'swisstopo_winter';

  it('answers the box of each area stamped with today’s template', () => {
    const region = { terrain: true, elevation: DEM, basemapKey: ON_3D, z: { 10: { 360: [532, 532] } } };
    const custom = { terrain: true, elevation: DEM, basemapKey: ON_3D, bbox: BBOX, band: [10, 14] };
    expect(core.elevationAreaBoxes([region, custom], DEM)).toEqual([
      core.areaBBox(region),
      BBOX,
    ]);
  });

  it('leaves out a stamped area on a basemap other than the 3D one (SNOW-1453 review)', () => {
    const elsewhere = { terrain: true, elevation: DEM, basemapKey: 'ign_plan', bbox: BBOX, band: [10, 14] };
    const keyless = { terrain: true, elevation: DEM, bbox: BBOX, band: [10, 14] };
    expect(core.elevationAreaBoxes([elsewhere, keyless], DEM)).toEqual([]);
  });

  it('leaves out an area with no stamp, or one from an older template', () => {
    const unstamped = { terrain: true, bbox: BBOX, band: [10, 14] };
    const stale = { terrain: true, elevation: OLD, bbox: BBOX, band: [10, 14] };
    expect(core.elevationAreaBoxes([unstamped, stale, null], DEM)).toEqual([]);
  });

  it('answers [] without a template or records', () => {
    const custom = { terrain: true, elevation: DEM, basemapKey: ON_3D, bbox: BBOX, band: [10, 14] };
    expect(core.elevationAreaBoxes([custom], '')).toEqual([]);
    expect(core.elevationAreaBoxes(null, DEM)).toEqual([]);
  });
});

describe('SAC tours and community reports in an area (SNOW-1417)', () => {
  const span = (box) => [box[2] - box[0], box[3] - box[1]];

  describe('tourBoxes', () => {
    it('answers one box, rounded outward, for an area under the cap', () => {
      expect(core.tourBoxes([7.0004, 46.0006, 7.2001, 46.1999])).toEqual([[7.0, 46.0, 7.201, 46.2]]);
    });

    it('cuts a wide area into boxes each under the cap that cover it edge to edge', () => {
      const bbox = [6.8, 45.8, 8.1, 46.4];
      const boxes = core.tourBoxes(bbox);

      expect(boxes.length).toBe(6); // three columns, two rows
      for (const box of boxes) {
        const [w, h] = span(box);
        expect(w).toBeLessThan(0.5);
        expect(h).toBeLessThan(0.5);
      }
      expect(Math.min(...boxes.map((b) => b[0]))).toBe(6.8);
      expect(Math.max(...boxes.map((b) => b[2]))).toBe(8.1);
      expect(Math.min(...boxes.map((b) => b[1]))).toBe(45.8);
      expect(Math.max(...boxes.map((b) => b[3]))).toBe(46.4);
      // Neighbours share an edge, so nothing falls between them.
      expect(boxes[0][2]).toBe(boxes[1][0]);
      expect(boxes[0][3]).toBe(boxes[3][1]);
    });

    it('keeps a box exactly at the cap under it, after rounding', () => {
      for (const box of core.tourBoxes([7.0, 46.0, 7.5, 46.5])) {
        expect(span(box)[0]).toBeLessThan(0.5);
        expect(span(box)[1]).toBeLessThan(0.5);
      }
    });

    it('answers nothing for an unreadable or empty rectangle', () => {
      expect(core.tourBoxes(null)).toEqual([]);
      expect(core.tourBoxes([7, 46, 7])).toEqual([]);
      expect(core.tourBoxes([7, 46, 7, 46])).toEqual([]);
      expect(core.tourBoxes([7, 46, NaN, 47])).toEqual([]);
    });

    it('writes the url ski_tours.js asks for', () => {
      expect(core.tourBoxURL('/api/ski-tours.geojson', [7, 46, 7.25, 46.2])).toBe(
        '/api/ski-tours.geojson?bbox=7,46,7.25,46.2',
      );
    });
  });

  describe('tourPlan', () => {
    const templates = {
      feature: '/routes/ski-tours/__UUID__/feature.json',
      terrain: '/routes/ski-tours/__UUID__/terrain.json',
    };
    const tour = (uuid, name) => ({ properties: { kind: 'tour', uuid, name } });
    const summit = { id: 's1', properties: { kind: 'summit', key: 's1' } };

    it('lists each tour once, with its two files, across boxes', () => {
      const plan = core.tourPlan(
        [
          { features: [tour('u1', 'Pigne'), summit, tour('u1', 'Pigne')] },
          { features: [tour('u1', 'Pigne'), tour('u2', 'Rosablanche')] },
        ],
        templates,
      );

      expect(plan).toEqual({
        tours: [
          {
            uuid: 'u1',
            name: 'Pigne',
            urls: ['/routes/ski-tours/u1/feature.json', '/routes/ski-tours/u1/terrain.json'],
          },
          {
            uuid: 'u2',
            name: 'Rosablanche',
            urls: ['/routes/ski-tours/u2/feature.json', '/routes/ski-tours/u2/terrain.json'],
          },
        ],
        short: false,
      });
    });

    it('is short when a box failed or came back malformed, keeping the rest', () => {
      const plan = core.tourPlan([null, { nope: true }, { features: [tour('u1', 'A')] }], templates);

      expect(plan.short).toBe(true);
      expect(plan.tours.map((t) => t.uuid)).toEqual(['u1']);
    });

    it('is short when a box was truncated, though its tours are kept', () => {
      const plan = core.tourPlan([{ features: [tour('u1', 'A')], truncated: true }], templates);

      expect(plan.short).toBe(true);
      expect(plan.tours.length).toBe(1);
    });
  });

  describe('reportsInBox', () => {
    const report = (id, lon, lat, at) => ({
      geometry: { coordinates: [lon, lat] },
      properties: { submission: id, observed_at: at },
    });

    it('keeps the reports inside, edges included, and the newest time among them', () => {
      const feed = {
        features: [
          report('in', 7.1, 46.1, '2026-01-05T09:00:00Z'),
          report('edge', 7.2, 46.0, '2026-01-06T09:00:00Z'),
          report('out', 7.3, 46.1, '2026-01-07T09:00:00Z'),
          { geometry: { coordinates: [7.1, 46.1] }, properties: {} },
        ],
      };

      expect(core.reportsInBox(feed, [7.0, 46.0, 7.2, 46.2])).toEqual({
        ids: ['in', 'edge'],
        newestAt: '2026-01-06T09:00:00Z',
      });
    });

    it('answers an empty list for an area with none, and null for an unreadable feed', () => {
      expect(core.reportsInBox({ features: [] }, [7, 46, 7.2, 46.2])).toEqual({
        ids: [],
        newestAt: null,
      });
      expect(core.reportsInBox(null, [7, 46, 7.2, 46.2])).toBeNull();
      expect(core.reportsInBox({ features: [] }, null)).toBeNull();
    });
  });

  describe('withPublicItems and the stamp', () => {
    const tours = [{ uuid: 'u1', name: 'Pigne', urls: ['/routes/ski-tours/u1/feature.json'] }];
    const extras = {
      tours,
      tourBoxes: ['/api/ski-tours.geojson?bbox=7,46,7.2,46.2'],
      reports: { ids: ['r1'], newestAt: '2026-01-06T09:00:00Z' },
      reportsAt: '2026-01-06T10:00:00Z',
    };

    it('puts the tours and reports on the expectation', () => {
      expect(core.withPublicItems({ trips: [], pins: [] }, extras)).toEqual({
        trips: [],
        pins: [],
        tours,
        tourBoxes: extras.tourBoxes,
        reports: [{ id: 'r1' }],
        reportsNewestAt: '2026-01-06T09:00:00Z',
        reportsAt: '2026-01-06T10:00:00Z',
      });
    });

    it('leaves off what this sync did not read', () => {
      expect(core.withPublicItems(null, {})).toEqual({});
    });

    it("stamps them beside a signed-in reader's things", () => {
      const expectation = core.withPublicItems(
        { trips: [{ uuid: 't' }], pins: [], principal: 'acct-A', problemTerrain: [] },
        extras,
      );
      const next = core.stampContentRecord({ id: 'a' }, true, expectation, 'x');

      expect(next.items).toEqual({
        trips: [{ uuid: 't' }],
        pins: [],
        principal: 'acct-A',
        problemTerrain: [],
        tours,
        tourBoxes: extras.tourBoxes,
        reports: [{ id: 'r1' }],
        reportsNewestAt: '2026-01-06T09:00:00Z',
        reportsAt: '2026-01-06T10:00:00Z',
      });
    });

    it("stamps them for a signed-out sync, keeping the account's things", () => {
      const old = { trips: [{ uuid: 't' }], pins: [], principal: 'acct-A' };
      const next = core.stampContentRecord(
        { id: 'a', items: old },
        true,
        core.withPublicItems(null, extras),
        'x',
      );

      expect(next.items.trips).toEqual([{ uuid: 't' }]);
      expect(next.items.principal).toBe('acct-A');
      expect(next.items.tours).toEqual(tours);
      expect(next.items.reports).toEqual([{ id: 'r1' }]);
    });

    it('keeps the tours a signed-in sync did not read', () => {
      const old = { trips: [], pins: [], principal: 'acct-A', tours, tourBoxes: ['x'] };
      const next = core.stampContentRecord(
        { id: 'a', items: old },
        true,
        { trips: [{ uuid: 'n' }], pins: [], principal: 'acct-A' },
        'x',
      );

      expect(next.items.trips).toEqual([{ uuid: 'n' }]);
      expect(next.items.tours).toEqual(tours);
      expect(next.items.tourBoxes).toEqual(['x']);
    });
  });
});

describe('routes and resorts in an area (SNOW-1418)', () => {
  const BOX = [7, 46, 7.2, 46.2];
  const line = (uuid, coords, type = 'LineString') => ({
    type: 'Feature',
    geometry: { type, coordinates: coords },
    properties: { uuid },
  });

  describe('routesInBox', () => {
    it('keeps a route any of whose vertices is inside, edge-inclusive, once', () => {
      const feed = {
        features: [
          line('in', [[6.9, 45.9], [7.1, 46.1]]),
          line('edge', [[7.2, 46.2], [7.5, 46.5]]),
          line('out', [[8, 47], [8.1, 47.1]]),
          line('multi', [[[8, 47], [8.1, 47.1]], [[7.05, 46.05], [7.06, 46.06]]], 'MultiLineString'),
          line('in', [[7.1, 46.1], [7.11, 46.11]]),
          { type: 'Feature', geometry: { type: 'Point', coordinates: [7.1, 46.1] }, properties: { uuid: 'pt' } },
          line('', [[7.1, 46.1], [7.11, 46.11]]),
        ],
      };
      expect(core.routesInBox(feed, BOX)).toEqual([
        { uuid: 'in' },
        { uuid: 'edge' },
        { uuid: 'multi' },
      ]);
    });

    it('keeps a route that crosses the box with no vertex inside it', () => {
      const small = [7.5, 46.0, 7.51, 46.01];
      const feed = {
        features: [
          line('across', [[7.49, 46.005], [7.52, 46.005]]),
          line('diagonal', [[7.49, 45.99], [7.52, 46.02]]),
          line('beside', [[7.49, 46.02], [7.52, 46.02]]),
          line('corner-miss', [[7.49, 46.0], [7.5, 45.99]]),
          line('dot', [[7.505, 46.005]]),
        ],
      };
      expect(core.routesInBox(feed, small)).toEqual([
        { uuid: 'across' },
        { uuid: 'diagonal' },
        { uuid: 'dot' },
      ]);
    });

    it('is null for an unreadable feed or box, and empty for none inside', () => {
      expect(core.routesInBox(null, BOX)).toBeNull();
      expect(core.routesInBox({ features: 'x' }, BOX)).toBeNull();
      expect(core.routesInBox({ features: [] }, [1, 2])).toBeNull();
      expect(core.routesInBox({ features: [] }, BOX)).toEqual([]);
    });
  });

  describe('resortItems', () => {
    const template = '/partials/place-sheet/resort/__SLUG__/';

    it('gives each resort once, with a sheet per day', () => {
      const out = core.resortItems(
        [{ slug: 'verbier' }, { slug: 'verbier' }, {}, { slug: 'nendaz' }],
        template,
        ['2026-01-06', '2026-01-07'],
      );
      expect(out.map((resort) => resort.slug)).toEqual(['verbier', 'nendaz']);
      expect(out[0].urls).toEqual([
        core.resortSheetURL(template, 'verbier', '2026-01-06'),
        core.resortSheetURL(template, 'verbier', '2026-01-07'),
      ]);
    });

    it('gives no urls without a template, and null without a list', () => {
      expect(core.resortItems([{ slug: 'verbier' }], '', ['2026-01-06'])).toEqual([
        { slug: 'verbier', urls: [] },
      ]);
      expect(core.resortItems(undefined, template, [])).toBeNull();
    });
  });

  describe('the stamp', () => {
    const resorts = [{ slug: 'verbier', urls: ['/r/verbier/'] }];

    it('carries the resorts as a public field', () => {
      const expectation = core.withPublicItems(null, { resorts });
      expect(expectation).toEqual({ resorts });
      const next = core.stampContentRecord({ id: 'a' }, true, expectation, 'x');
      expect(next.items).toEqual({ resorts });
    });

    it("writes the reader's routes beside their trips and pins", () => {
      const next = core.stampContentRecord(
        { id: 'a' },
        true,
        { trips: [], pins: [], routes: [{ uuid: 'r' }], principal: 'acct-A', resorts },
        'x',
      );
      expect(next.items).toEqual({
        trips: [],
        pins: [],
        routes: [{ uuid: 'r' }],
        principal: 'acct-A',
        resorts,
      });
    });

    it('keeps the routes through a signed-out sync, and drops them when a signed-in one read none', () => {
      const old = { trips: [], pins: [], routes: [{ uuid: 'r' }], principal: 'acct-A' };
      const signedOut = core.stampContentRecord(
        { id: 'a', items: old },
        true,
        core.withPublicItems(null, { resorts }),
        'x',
      );
      expect(signedOut.items.routes).toEqual([{ uuid: 'r' }]);
      expect(signedOut.items.resorts).toEqual(resorts);

      const unread = core.stampContentRecord(
        { id: 'a', items: old },
        true,
        { trips: [], pins: [], principal: 'acct-B' },
        'x',
      );
      expect(unread.items.routes).toBeUndefined();
    });
  });
});

// ---------------------------------------------------------------------------
// SNOW-1478 — which maps a download saves, and from what
// ---------------------------------------------------------------------------

describe('basemapsForGround (SNOW-1478)', () => {
  const EXTENT = self.pwaSwisstopoExtent.EXTENT;
  const COUNTRIES = {
    swisstopo_winter: ['ch'],
    ign_plan: ['fr'],
    basemap_at: ['at'],
  };
  const box = (lng, lat, d = 0.05) => [lng - d, lat - d, lng + d, lat + d];
  const VERBIER = box(7.23, 46.1);
  const CHAMONIX = box(6.87, 45.92);
  const GENEVA_BORDER = [6.0, 46.1, 6.3, 46.3];

  it('saves Swisstopo for a Swiss region whatever is on screen', () => {
    for (const active of ['basemap_at', 'swisstopo_winter', 'ign_plan', null]) {
      expect(core.basemapsForGround({ country: 'CH' }, active, COUNTRIES, EXTENT)).toEqual([
        'swisstopo_winter',
      ]);
    }
    expect(core.basemapsForGround({ country: 'li' }, 'ign_plan', COUNTRIES, EXTENT)).toEqual([
      'swisstopo_winter',
    ]);
  });

  it('saves the map on screen for a foreign region it covers', () => {
    expect(core.basemapsForGround({ country: 'FR' }, 'ign_plan', COUNTRIES, EXTENT)).toEqual([
      'ign_plan',
    ]);
    expect(core.basemapsForGround({ country: 'AT' }, 'basemap_at', COUNTRIES, EXTENT)).toEqual([
      'basemap_at',
    ]);
  });

  it('falls back to the Winter map for a foreign region the map on screen does not cover', () => {
    // SNOW-1615: the fallback was OpenFreeMap until it left the picker.
    expect(core.FALLBACK_BASEMAP_KEY).toBe('swisstopo_winter');
    expect(core.FALLBACK_BASEMAP_KEY).toBe(core.ELEVATION_BASEMAP_KEY);
    expect(core.basemapsForGround({ country: 'AT' }, 'ign_plan', COUNTRIES, EXTENT)).toEqual([
      'swisstopo_winter',
    ]);
    // An Italian region with IGN (FR) on screen (After 5 of the scope).
    expect(core.basemapsForGround({ country: 'IT' }, 'ign_plan', COUNTRIES, EXTENT)).toEqual([
      'swisstopo_winter',
    ]);
    // Swisstopo on screen over foreign ground: never empty (Codex, scope review).
    expect(
      core.basemapsForGround({ country: 'FR' }, 'swisstopo_winter', COUNTRIES, EXTENT),
    ).toEqual(['swisstopo_winter']);
  });

  it('places drawn ground inside, outside and across the border', () => {
    expect(core.groundInSwitzerland(VERBIER, EXTENT)).toBe('inside');
    expect(core.groundInSwitzerland(CHAMONIX, EXTENT)).toBe('outside');
    expect(core.groundInSwitzerland(GENEVA_BORDER, EXTENT)).toBe('cross');
    expect(core.groundInSwitzerland(null, EXTENT)).toBeNull();
    expect(core.groundInSwitzerland([1, 2, 3], EXTENT)).toBeNull();
    expect(core.groundInSwitzerland(VERBIER, null)).toBeNull();
  });

  it('saves Swisstopo, then the foreign map, for a box across the border', () => {
    expect(
      core.basemapsForGround(
        { bbox: GENEVA_BORDER, countries: ['CH', 'fr'] },
        'ign_plan',
        COUNTRIES,
        EXTENT,
      ),
    ).toEqual(['swisstopo_winter', 'ign_plan']);
    // The Winter map on screen draws both sides itself, so it is saved once.
    expect(
      core.basemapsForGround({ bbox: GENEVA_BORDER }, 'swisstopo_winter', COUNTRIES, EXTENT),
    ).toEqual(['swisstopo_winter']);
  });

  it('never saves the Winter map twice across the border (SNOW-1615)', () => {
    // basemap.at on screen over a French box: the fallback is the Winter
    // map, which is Swisstopo's side too, so the list holds it once.
    expect(
      core.basemapsForGround(
        { bbox: GENEVA_BORDER, countries: ['fr'] },
        'basemap_at',
        COUNTRIES,
        EXTENT,
      ),
    ).toEqual(['swisstopo_winter']);
    expect(core.basemapsForGround({ bbox: GENEVA_BORDER }, 'ign_plan', COUNTRIES, EXTENT)).toEqual([
      'swisstopo_winter',
    ]);
  });

  it('saves Swisstopo alone for a box inside, and never over a box outside', () => {
    expect(
      core.basemapsForGround({ bbox: VERBIER }, 'ign_plan', COUNTRIES, EXTENT),
    ).toEqual(['swisstopo_winter']);
    expect(
      core.basemapsForGround({ bbox: CHAMONIX }, 'basemap_at', COUNTRIES, EXTENT),
    ).toEqual(['swisstopo_winter']);
  });

  it('keeps the map on screen for a box only where it covers every foreign country', () => {
    // Codex on PR #1542: a drawn box names no country, so IGN over Austria
    // must not stand.
    const TYROL = [11.2, 47.1, 11.4, 47.3];
    expect(
      core.basemapsForGround({ bbox: TYROL, countries: ['at'] }, 'ign_plan', COUNTRIES, EXTENT),
    ).toEqual(['swisstopo_winter']);
    expect(
      core.basemapsForGround({ bbox: TYROL, countries: ['at'] }, 'basemap_at', COUNTRIES, EXTENT),
    ).toEqual(['basemap_at']);
    expect(core.basemapsForGround({ bbox: TYROL }, 'basemap_at', COUNTRIES, EXTENT)).toEqual([
      'swisstopo_winter',
    ]);
    expect(
      core.basemapsForGround(
        { bbox: GENEVA_BORDER, countries: ['fr', 'it'] },
        'ign_plan',
        COUNTRIES,
        EXTENT,
      ),
    ).toEqual(['swisstopo_winter']);
  });

  it('keeps the map on screen for ground it cannot place', () => {
    expect(core.basemapsForGround({}, 'ign_plan', COUNTRIES, EXTENT)).toEqual(['ign_plan']);
    expect(core.basemapsForGround(null, null, COUNTRIES, EXTENT)).toEqual(['swisstopo_winter']);
  });
});

describe('countriesForBBox (SNOW-1478)', () => {
  const square = (country, w, s, e, n) => ({
    type: 'Feature',
    properties: { country },
    geometry: { type: 'Polygon', coordinates: [[[w, s], [e, s], [e, n], [w, n], [w, s]]] },
  });
  const features = [
    square('CH', 7.0, 46.0, 7.3, 46.2),
    square('FR', 6.8, 45.9, 7.0, 46.1),
    square('AT', 11.0, 47.0, 11.5, 47.5),
    { type: 'Feature', properties: {}, geometry: null },
  ];

  it('names each country whose regions a box meets, once, lower case', () => {
    expect(core.countriesForBBox([6.9, 46.0, 7.1, 46.1], features)).toEqual(['ch', 'fr']);
    expect(core.countriesForBBox([11.2, 47.1, 11.4, 47.3], features)).toEqual(['at']);
  });

  it('names none for open ground or an unusable box', () => {
    expect(core.countriesForBBox([1, 1, 2, 2], features)).toEqual([]);
    expect(core.countriesForBBox(null, features)).toEqual([]);
    expect(core.countriesForBBox([1, 2, 3], features)).toEqual([]);
    expect(core.countriesForBBox([6.9, 46.0, 7.1, 46.1], null)).toEqual([]);
  });
});

describe('recordBasemaps (SNOW-1478)', () => {
  it('reads a legacy record as one entry from its own fields', () => {
    expect(
      core.recordBasemaps({ basemapKey: 'ign_plan', template: 'T', deps: ['d'] }),
    ).toEqual([{ key: 'ign_plan', template: 'T', deps: ['d'] }]);
    expect(core.recordBasemaps({ template: 'T' })).toEqual([{ key: null, template: 'T', deps: [] }]);
    expect(core.recordBasemaps({})).toEqual([]);
    expect(core.recordBasemaps(null)).toEqual([]);
  });

  it('reads the basemaps list first, primary first', () => {
    const record = {
      basemapKey: 'swisstopo_winter',
      template: [['s']],
      deps: ['sd'],
      basemaps: [
        { key: 'swisstopo_winter', template: [['s']], deps: ['sd'] },
        { key: 'basemap_at', template: [['o']] },
      ],
    };
    expect(core.recordBasemaps(record)).toEqual([
      { key: 'swisstopo_winter', template: [['s']], deps: ['sd'] },
      { key: 'basemap_at', template: [['o']], deps: [] },
    ]);
    expect(core.recordHoldsBasemaps(record, ['swisstopo_winter'])).toBe(true);
    expect(core.recordHoldsBasemaps(record, ['swisstopo_winter', 'ign_plan'])).toBe(false);
    expect(core.recordHoldsBasemaps({ basemapKey: 'ign_plan' }, ['swisstopo_winter'])).toBe(
      false,
    );
  });
});

describe('a basemap from its documents (SNOW-1478)', () => {
  const STYLE_URL = 'https://vectortiles.example.invalid/styles/winter/style.json';
  /** A cut of swisstopo's winter style: two TileJSON-backed sources and a raster. */
  const style = {
    version: 8,
    sprite: 'https://vectortiles.example.invalid/styles/winter/sprite/sprite',
    glyphs: 'https://vectortiles.example.invalid/fonts/{fontstack}/{range}.pbf',
    sources: {
      relief: { type: 'vector', url: '../../tiles/relief/tiles.json' },
      base: { type: 'vector', url: 'https://vectortiles.example.invalid/tiles/base/tiles.json' },
      hill: { type: 'raster', tiles: ['https://x.invalid/{z}/{x}/{y}.png'] },
    },
    layers: [
      { id: 'label', type: 'symbol', source: 'base', layout: { 'text-font': ['Frutiger Neue Regular'] } },
    ],
  };
  const tileJsons = {
    relief: { tiles: ['https://vt0.example.invalid/relief/{z}/{x}/{y}.pbf', 'https://vt1.example.invalid/relief/{z}/{x}/{y}.pbf'] },
    base: { tiles: ['https://vt0.example.invalid/base/{z}/{x}/{y}.pbf'] },
  };

  it('reads the tile sources a live map would, one list per vector source in style order', () => {
    expect(core.tileSourcesFromStyleDocuments(style, tileJsons)).toEqual([
      tileJsons.relief.tiles,
      tileJsons.base.tiles,
    ]);
    expect(core.tileSourcesFromStyleDocuments(style, {})).toBeNull();
    expect(core.tileSourcesFromStyleDocuments(null, tileJsons)).toBeNull();
  });

  it('leaves out a source drawn through a page-side protocol', () => {
    const withClip = {
      ...style,
      sources: { ...style.sources, osm: { type: 'vector', tiles: ['osmclip://{z}/{x}/{y}'] } },
    };
    expect(core.tileSourcesFromStyleDocuments(withClip, tileJsons)).toEqual([
      tileJsons.relief.tiles,
      tileJsons.base.tiles,
    ]);
  });

  it('leaves out the contour source too, so a download pins no contour tile (SNOW-1533)', () => {
    const withContours = {
      ...style,
      sources: { ...style.sources, 'beyond-contours': { type: 'vector', tiles: ['dem-contours://{z}/{x}/{y}'], minzoom: 11, maxzoom: 14 } },
    };
    expect(core.tileSourcesFromStyleDocuments(withContours, tileJsons)).toEqual(
      core.tileSourcesFromStyleDocuments(style, tileJsons),
    );
    expect(core.isFetchableTileTemplate('dem-contours://{z}/{x}/{y}')).toBe(false);
  });

  it('calls only http(s) and page-relative templates fetchable', () => {
    expect(core.isFetchableTileTemplate('https://vt0.example.invalid/{z}/{x}/{y}.pbf')).toBe(true);
    expect(core.isFetchableTileTemplate('HTTP://vt0.example.invalid/{z}/{x}/{y}.pbf')).toBe(true);
    expect(core.isFetchableTileTemplate('/tiles/{z}/{x}/{y}.pbf')).toBe(true);
    expect(core.isFetchableTileTemplate('osmclip://{z}/{x}/{y}')).toBe(false);
    expect(core.isFetchableTileTemplate('alpinerelief://{z}/{x}/{y}')).toBe(false);
    expect(core.isFetchableTileTemplate('')).toBe(false);
    expect(core.isFetchableTileTemplate(null)).toBe(false);
  });

  it('lists the style document itself first, then sprites, TileJSON and glyphs', () => {
    const deps = core.renderDependencyUrlsFromStyle(STYLE_URL, style);
    expect(deps[0]).toBe(STYLE_URL);
    expect(deps).toContain('https://vectortiles.example.invalid/styles/winter/sprite/sprite@2x.png');
    expect(deps).toContain('https://vectortiles.example.invalid/tiles/relief/tiles.json');
    expect(deps).toContain('https://vectortiles.example.invalid/tiles/base/tiles.json');
    expect(deps.slice(-core.GLYPH_RANGES.length)).toEqual(core.glyphURLs(style));
    expect(core.renderDependencyUrlsFromStyle('', style)).toEqual([]);
  });

  it('cuts the glyph prefix at the first placeholder', () => {
    expect(core.glyphPrefixFromStyle(style)).toBe('https://vectortiles.example.invalid/fonts/');
    expect(core.glyphPrefixFromStyle({})).toBe('');
  });

  it('prices a map by key at its own sources and per-tile figure', () => {
    const swiss = core.basemapScaledMb(1, 'swisstopo_winter', 100);
    const ign = core.basemapScaledMb(1, 'ign_plan', 100);
    expect(swiss).toBe(
      Math.ceil((100 * 2 * core.BYTES_PER_TILE_BY_BASEMAP.swisstopo_winter) / (1024 * 1024)) +
        core.DOWNLOAD_DOCUMENTS_MB,
    );
    expect(ign).toBeLessThan(swiss);
    expect(core.basemapSourceCount('ign_plan')).toBe(1);
  });
});

describe("the Winter map's part past the border (SNOW-1473)", () => {
  const EXTENT = self.pwaSwisstopoExtent.EXTENT;
  const COUNTRIES = {
    swisstopo_winter: ['ch'],
    ign_plan: ['fr'],
    basemap_at: ['at'],
  };
  const OSM = 'https://tiles.example.invalid/planet/build-a/{z}/{x}/{y}.pbf';
  const DEM = 'https://dem.example.invalid/dem/{z}/{x}/{y}.png';
  const AWS = 'https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png';
  const DEPS = ['https://tiles.example.invalid/styles/liberty', 'https://tiles.example.invalid/planet'];
  const part = (extra) => ({
    osm: { template: OSM, deps: DEPS },
    relief: { primary: DEM, fallback: AWS, fallbackCells: [] },
    contours: true,
    overview: { osmBand: [0, 7], reliefBand: [6, 7] },
    ...(extra || {}),
  });
  const box = (lng, lat, d = 0.02) => [lng - d, lat - d, lng + d, lat + d];
  const CHAMONIX = box(6.87, 45.92);
  const VERBIER = box(7.23, 46.1);
  const PYRENEES = box(0.5, 42.7);
  /** A blob over a box at z12-13 only, small enough to reason about. */
  const blobOver = (bbox, minZ = 12, maxZ = 13) => ({ z: core.tileRangesForBBox(bbox, minZ, maxZ) });
  const cellCount = (blob) => core.tileCount(blob.z);

  describe('BEYOND_GATE', () => {
    it("is beyond_switzerland_core's ALPINE_GATE", () => {
      expect(core.BEYOND_GATE).toEqual(self.pwaBeyondSwitzerlandCore.ALPINE_GATE);
    });

    it("names alpine_relief_core's second source for the relief", async () => {
      await import('../../static/js/alpine_relief_core.js');
      expect(core.BEYOND_RELIEF_FALLBACK).toBe(self.pwaAlpineReliefCore.DEM_FALLBACK_TILE_URL);
    });

    it('names the overview by the Winter map, and every other key by itself', () => {
      expect(core.pickerBasemapKey('swisstopo_winter-beyond')).toBe('swisstopo_winter');
      expect(core.pickerBasemapKey('ign_plan')).toBe('ign_plan');
      expect(core.pickerBasemapKey('')).toBe('');
      expect(core.pickerBasemapKey(null)).toBe('');
    });

    it('files the overview under its own base layer', () => {
      expect(core.areaIdForBaseLayer(core.BEYOND_OVERVIEW_ID)).toBe('base-swisstopo_winter-beyond');
      expect(core.isBaseLayerAreaId('base-swisstopo_winter-beyond')).toBe(true);
      expect(core.baseLayerBasemapKey('base-swisstopo_winter-beyond')).toBe(core.BEYOND_OVERVIEW_ID);
      expect(core.BEYOND_OSM_BAND).toEqual([0, 7]);
      expect(core.BEYOND_RELIEF_BAND).toEqual([6, 7]);
      expect(core.BEYOND_AREA_BAND).toEqual(core.MICRO_BAND);
    });
  });

  describe('basemapsForGround past the border', () => {
    it.each([
      ['a French region', { country: 'FR' }, 'swisstopo_winter', ['swisstopo_winter']],
      ['an Austrian region', { country: 'AT' }, 'swisstopo_winter', ['swisstopo_winter']],
      ['an Italian region', { country: 'IT' }, 'swisstopo_winter', ['swisstopo_winter']],
      ['a Swiss region', { country: 'CH' }, 'swisstopo_winter', ['swisstopo_winter']],
      ['a box past the border', { bbox: CHAMONIX }, 'swisstopo_winter', ['swisstopo_winter']],
      ['a box across the border', { bbox: [6.0, 46.1, 6.3, 46.3] }, 'swisstopo_winter', ['swisstopo_winter']],
      ['a French region under IGN', { country: 'FR' }, 'ign_plan', ['ign_plan']],
      ['an Austrian region under basemap.at', { country: 'AT' }, 'basemap_at', ['basemap_at']],
      ['an Italian region under IGN', { country: 'IT' }, 'ign_plan', ['swisstopo_winter']],
      ['a box across the border under IGN', { bbox: [6.0, 46.1, 6.3, 46.3], countries: ['fr'] }, 'ign_plan', [
        'swisstopo_winter',
        'ign_plan',
      ]],
      ['a Swiss region under IGN', { country: 'CH' }, 'ign_plan', ['swisstopo_winter']],
    ])('saves the right maps for %s', (_label, ground, active, expected) => {
      expect(core.basemapsForGround(ground, active, COUNTRIES, EXTENT)).toEqual(expected);
    });

    it('needs no option to save the Winter map alone past the border (SNOW-1615)', () => {
      // The old `{beyond}` option is gone; passing it changes nothing.
      expect(core.basemapsForGround({ country: 'FR' }, 'swisstopo_winter', COUNTRIES, EXTENT, { beyond: false })).toEqual([
        'swisstopo_winter',
      ]);
    });
  });

  describe('beyondApplies', () => {
    it('applies to Winter alone past or across the border', () => {
      expect(core.beyondApplies({ country: 'FR' }, ['swisstopo_winter'], EXTENT)).toBe(true);
      expect(core.beyondApplies({ bbox: [6.0, 46.1, 6.3, 46.3] }, ['swisstopo_winter'], EXTENT)).toBe(true);
      // SNOW-1615: an Italian region saved on the Winter fallback, IGN on screen.
      expect(core.beyondApplies({ country: 'IT' }, ['swisstopo_winter'], EXTENT)).toBe(true);
    });

    it('never applies inside Switzerland, or with another map saved', () => {
      expect(core.beyondApplies({ country: 'CH' }, ['swisstopo_winter'], EXTENT)).toBe(false);
      expect(core.beyondApplies({ bbox: VERBIER }, ['swisstopo_winter'], EXTENT)).toBe(false);
      expect(core.beyondApplies({ country: 'FR' }, ['ign_plan'], EXTENT)).toBe(false);
      expect(
        core.beyondApplies({ bbox: [6.0, 46.1, 6.3, 46.3] }, ['swisstopo_winter', 'ign_plan'], EXTENT),
      ).toBe(false);
      expect(core.beyondApplies({}, ['swisstopo_winter'], EXTENT)).toBe(false);
    });
  });

  describe('tileWhollyInside', () => {
    const tileAt = (lng, lat, z) => [z, ...core.lonLatToTile(lng, lat, z)];

    it('is true for a tile deep inside Switzerland', () => {
      expect(core.tileWhollyInside(...tileAt(7.23, 46.1, 12), EXTENT)).toBe(true);
      expect(core.tileWhollyInside(...tileAt(8.5, 46.8, 10), EXTENT)).toBe(true);
    });

    it('is false past the border, on it, over an enclave, or with no extent', () => {
      expect(core.tileWhollyInside(...tileAt(6.87, 45.92, 12), EXTENT)).toBe(false);
      // Geneva's border with France.
      expect(core.tileWhollyInside(...tileAt(6.12, 46.18, 10), EXTENT)).toBe(false);
      // Campione d'Italia, a hole in the extent.
      expect(core.tileWhollyInside(...tileAt(8.97, 45.97, 10), EXTENT)).toBe(false);
      expect(core.tileWhollyInside(...tileAt(7.23, 46.1, 12), null)).toBe(false);
      expect(core.tileWhollyInside(0, 0, 0, EXTENT)).toBe(false);
    });

    it("is true for a child of a tile that is, as the parent's ground holds the child's", () => {
      const [z, x, y] = tileAt(8.5, 46.8, 10);
      expect(core.tileWhollyInside(z + 1, x * 2 + 1, y * 2, EXTENT)).toBe(true);
    });
  });

  describe('beyondAreaUrls', () => {
    it('lists an OSM tile and a relief tile for every cell past the border', () => {
      const blob = blobOver(CHAMONIX);
      const urls = core.beyondAreaUrls(part(), blob, EXTENT, core.BEYOND_GATE);
      expect(urls.osm).toHaveLength(cellCount(blob));
      expect(urls.osm.every((url) => url.startsWith('https://tiles.example.invalid/planet/build-a/'))).toBe(true);
      expect(urls.relief).toHaveLength(cellCount(blob));
      const [first] = urls.relief;
      expect(first.url.startsWith('https://dem.example.invalid/dem/')).toBe(true);
      expect(first.fallback.startsWith('https://s3.amazonaws.com/')).toBe(true);
      expect(first.url.endsWith(`/${first.cell}.png`)).toBe(true);
      expect(first.fallback.endsWith(`/${first.cell}.png`)).toBe(true);
      expect(urls.deps).toEqual(DEPS);
    });

    it('skips the OSM tile for a cell wholly inside, and keeps its relief', () => {
      const blob = blobOver(VERBIER);
      const urls = core.beyondAreaUrls(part(), blob, EXTENT, core.BEYOND_GATE);
      expect(urls.osm).toEqual([]);
      expect(urls.relief).toHaveLength(cellCount(blob));
      expect(urls.contours).toEqual([]);
    });

    it('lists each contour cell and its eight neighbours, ours only, deduplicated', () => {
      const z = 13;
      const [x, y] = core.lonLatToTile(6.87, 45.92, z);
      const blob = { z: { [z]: [x, x + 1, y, y] } };
      const urls = core.beyondAreaUrls(part(), blob, EXTENT, core.BEYOND_GATE);
      // Two cells side by side: a 4 by 3 block.
      expect(urls.contours).toHaveLength(12);
      expect(new Set(urls.contours).size).toBe(12);
      expect(urls.contours).toContain(`https://dem.example.invalid/dem/${z}/${x - 1}/${y - 1}.png`);
      expect(urls.contours).toContain(`https://dem.example.invalid/dem/${z}/${x + 2}/${y + 1}.png`);
      expect(urls.contours.some((url) => url.includes('amazonaws'))).toBe(false);
    });

    it('lists no contours with contours off, below z11, or outside the gate', () => {
      expect(core.beyondAreaUrls(part({ contours: false }), blobOver(CHAMONIX), EXTENT, core.BEYOND_GATE).contours).toEqual([]);
      expect(core.beyondAreaUrls(part(), blobOver(CHAMONIX, 10, 10), EXTENT, core.BEYOND_GATE).contours).toEqual([]);
      const pyrenees = core.beyondAreaUrls(part(), blobOver(PYRENEES), EXTENT, core.BEYOND_GATE);
      expect(pyrenees.contours).toEqual([]);
      expect(pyrenees.osm.length).toBeGreaterThan(0);
    });

    it('reads only the area band, and nothing from a part it cannot read', () => {
      const z9 = core.tileRangesForBBox(CHAMONIX, 9, 9);
      expect(core.beyondAreaUrls(part(), { z: z9 }, EXTENT, core.BEYOND_GATE).relief).toEqual([]);
      const empty = { osm: [], relief: [], contours: [], deps: [] };
      expect(core.beyondAreaUrls({ osm: {} }, blobOver(CHAMONIX), EXTENT, core.BEYOND_GATE)).toEqual(empty);
      expect(core.beyondAreaUrls(part(), null, EXTENT, core.BEYOND_GATE)).toEqual(empty);
    });
  });

  describe('beyondExpectedUrls', () => {
    it('rebuilds a mix of our relief and AWS from fallbackCells', () => {
      const blob = blobOver(CHAMONIX);
      const all = core.beyondAreaUrls(part(), blob, EXTENT, core.BEYOND_GATE);
      const fell = all.relief[0];
      const expected = core.beyondExpectedUrls(
        part({ relief: { primary: DEM, fallback: AWS, fallbackCells: [fell.cell] } }),
        blob,
        EXTENT,
        core.BEYOND_GATE,
      );
      expect(expected).toContain(fell.fallback);
      expect(expected).not.toContain(all.relief[1].fallback);
      expect(expected).toContain(all.relief[1].url);
      // The primary of a fallen-back cell is still wanted where it is a
      // contour tile, which the contour worker reads from ours alone.
      expect(expected).toEqual(expect.arrayContaining([...all.osm, ...all.contours, ...DEPS]));
      expect(new Set(expected).size).toBe(expected.length);
    });

    it('reads the stored template, so a rotated build id leaves a stored area whole', () => {
      const blob = blobOver(CHAMONIX);
      const stored = core.beyondExpectedUrls(part(), blob, EXTENT, core.BEYOND_GATE);
      const today = core.beyondExpectedUrls(
        part({ osm: { template: OSM.replace('build-a', 'build-b'), deps: DEPS } }),
        blob,
        EXTENT,
        core.BEYOND_GATE,
      );
      expect(stored.some((url) => url.includes('build-a'))).toBe(true);
      expect(stored.some((url) => url.includes('build-b'))).toBe(false);
      expect(today).not.toEqual(stored);
    });

    it('expects nothing of no part, and is unknown for one it cannot read', () => {
      expect(core.beyondExpectedUrls(undefined, blobOver(CHAMONIX), EXTENT, core.BEYOND_GATE)).toEqual([]);
      expect(core.beyondExpectedUrls({ osm: {} }, blobOver(CHAMONIX), EXTENT, core.BEYOND_GATE)).toBeNull();
      expect(core.beyondExpectedUrls(part(), null, EXTENT, core.BEYOND_GATE)).toBeNull();
      expect(core.beyondExpectedUrls(part(), blobOver(CHAMONIX), null, core.BEYOND_GATE)).toBeNull();
    });
  });

  describe('beyondOverviewPlan', () => {
    it("covers the gate's box at the stored bands, from the stored part alone", () => {
      const plan = core.beyondOverviewPlan(part(), core.BEYOND_GATE, EXTENT);
      expect(plan.bbox).toEqual([5.0, 43.7, 16.6, 48.3]);
      const osmZooms = new Set(plan.osm.map((url) => url.split('/build-a/')[1].split('/')[0]));
      expect([...osmZooms].sort((a, b) => a - b)).toEqual(['0', '1', '2', '3', '4', '5', '6', '7']);
      const reliefZooms = new Set(plan.relief.map((entry) => entry.cell.split('/')[0]));
      expect([...reliefZooms].sort()).toEqual(['6', '7']);
      expect(plan.relief.every((entry) => entry.fallback.startsWith('https://s3.amazonaws.com/'))).toBe(true);
      expect(plan.deps).toEqual(DEPS);
      const ranges = core.tileRangesForBBox(plan.bbox, 0, 7);
      expect(plan.osm.length).toBeLessThanOrEqual(core.tileCount(ranges));
    });

    it('reads a narrower stored band, and refuses a part it cannot read', () => {
      const plan = core.beyondOverviewPlan(
        part({ overview: { osmBand: [7, 7], reliefBand: [7, 7] } }),
        core.BEYOND_GATE,
        EXTENT,
      );
      expect(plan.relief.every((entry) => entry.cell.startsWith('7/'))).toBe(true);
      expect(core.beyondOverviewPlan({ osm: {} }, core.BEYOND_GATE, EXTENT)).toBeNull();
      expect(core.beyondOverviewPlan(part(), [], EXTENT)).toBeNull();
    });
  });

  describe('pricing', () => {
    it('prices a cell at an OpenStreetMap tile, an elevation tile and the contour ring', () => {
      // SNOW-1615: the OSM tile keeps the 50 KB it was priced at while
      // OpenFreeMap was the fallback map; the fallback moving to the
      // Winter map must not reprice the part past the border.
      const osm = core.BEYOND_OSM_BYTES_PER_TILE;
      expect(osm).toBe(50 * 1024);
      expect(osm).not.toBe(core.bytesPerTileForBasemap(core.FALLBACK_BASEMAP_KEY));
      expect(core.beyondBytesPerCell(false)).toBe(osm + core.ELEVATION_BYTES_PER_TILE);
      expect(core.beyondBytesPerCell(true)).toBe(
        osm + core.ELEVATION_BYTES_PER_TILE * (1 + core.BEYOND_RING_SHARE),
      );
      expect(core.beyondScaledMb(0, true)).toBe(0);
      expect(core.beyondScaledMb(1000, false)).toBe(Math.ceil((1000 * core.beyondBytesPerCell(false)) / 1048576));
    });

    it('charges the Swiss sources little over ground wholly past the border', () => {
      const outside = core.beyondDownloadPerCell('outside', true);
      const cross = core.beyondDownloadPerCell('cross', true);
      expect(outside).toBe(2 * core.BEYOND_SWISS_OUTSIDE_BYTES_PER_TILE + core.beyondBytesPerCell(true));
      expect(cross).toBe(2 * core.bytesPerTileForBasemap('swisstopo_winter') + core.beyondBytesPerCell(true));
      expect(outside).toBeLessThan(cross);
    });
  });

  it('never lists a protocol template as fetchable', () => {
    for (const url of ['osmclip://{z}/{x}/{y}', 'alpinerelief://{z}/{x}/{y}', 'dem-contours://{z}/{x}/{y}']) {
      expect(core.isFetchableTileTemplate(url)).toBe(false);
    }
  });

  it('carries the part on a recorded Winter entry, and none on a legacy one', () => {
    const record = {
      basemaps: [
        { key: 'swisstopo_winter', template: [['s']], deps: [], beyond: part() },
        { key: 'ign_plan', template: [['o']], deps: [] },
      ],
    };
    const [winter, ofm] = core.recordBasemaps(record);
    expect(winter.beyond).toEqual(part());
    expect('beyond' in ofm).toBe(false);
    expect('beyond' in core.recordBasemaps({ basemapKey: 'swisstopo_winter', template: 'T' })[0]).toBe(false);
  });

  it('carries what the run knew of the part, and nothing on an unstamped entry', () => {
    const stamp = { flag: true, active: 'ign_plan' };
    const [winter, ofm] = core.recordBasemaps({
      basemaps: [
        { key: 'swisstopo_winter', template: [['s']], deps: [], beyondChecked: stamp },
        { key: 'ign_plan', template: [['o']], deps: [] },
      ],
    });
    expect(winter.beyondChecked).toEqual(stamp);
    expect('beyondChecked' in ofm).toBe(false);
  });
});
