/*
 * static/js/terrain_filter_core.js — the pure half of the map's terrain
 * filter (SNOW-978).
 *
 * The filter highlights ground by aspect, slope angle and elevation. Its
 * tiles do not carry a picture: each pixel of a terrain-class tile
 * (published by the snowdesk-tiles repo, SNOW-987) carries three FACTS
 * about the ground under it, and the device turns those into colour for
 * whatever filter the reader has set. So a filter change repaints from
 * tiles already held, with no network, and the server never learns what
 * anyone is filtering for.
 *
 * THE PIXEL CONTRACT (opaque 256 px PNG, alpha always 255):
 *
 *   R, G  — height in whole metres, uint16 big-endian (R is the high byte).
 *   B     — octant << 5 | band, where
 *             octant: N=0, NE=1 … NW=7, N covering 337.5–22.5° — the same
 *                     split as apps/core/geo.py's octant_for;
 *             band:   floor(slope / 5), 0..17.
 *           B = 254 — level ground: no aspect, R/G still hold the height.
 *           B = 255 — no data, R = G = 0.
 *
 * A tile with no data at all, or a zoom outside 12–14, answers HTTP 204.
 *
 * THE CLASSIFIER RETURNS A PALETTE INDEX, NOT A BOOLEAN, and it is handed
 * the tile and the pixel's coordinates as well as the decoded cell. Nothing
 * in this ticket needs either, but SNOW-979 plugs a four-state palette and
 * per-region clipping into exactly this seam, and a boolean predicate would
 * have to be torn out to do it. The palette here has three entries:
 *
 *   0 — transparent: the ground does not match (and level ground never does);
 *   1 — the match tint, see-through so contours and hillshade still read;
 *   2 — the no-data hatch, drawn from pixel coordinates so blank never has
 *       to mean "no data".
 *
 * TWO MODES (SNOW-1073). The filter's `mode` picks the classifier and the
 * palette together:
 *
 *   'match' — the three-entry palette above: matching ground in one tint.
 *   'slope' — "colour by slope class": SLOPE_PALETTE paints each matching
 *             pixel by its 5° band on the 30/35/40/45/50+ ramp
 *             (slope_classes_core.js's CLASSES). This is the map's slope
 *             layer; it replaced swisstopo's pre-rendered raster, so the
 *             slope colours come from the same terrain model as the route
 *             line and the point card. The aspect, slope-range and
 *             elevation settings mask it exactly as they mask the tint.
 *
 * SNOW-1194 added a third, 'bulletin' ("By bulletin"), and 2026-10-23 took
 * it out again: the bulletins' own terrain is not a filter the reader sets
 * but the bulletin drawn another way, so it became its own layers-menu row,
 * now "Highlight problem terrain" (bulletin_terrain_core.js; map.js's
 * pwaBulletinTerrain). A stored 'bulletin' now reads back as 'match', with
 * the reader's own settings intact; map.js carries its switch over first.
 *
 * An absent or unknown mode is 'match', so a filter stored before the mode
 * existed reads back as it always did.
 *
 * Lives outside `map.js` for the usual reason: `map.js` is one file of IIFEs
 * that jsdom cannot import, and an off-by-one in an octant or band boundary
 * would paint the wrong slopes without any error anywhere.
 *
 * Reads `self.pwaSlopeClassesCore` and `self.pwaTerrainCoverage` at parse
 * time, so slope_classes_core.js and terrain_coverage.js must load first.
 *
 * COVERAGE (SNOW-1459). The class tiles reach the Alps beyond Switzerland,
 * cut from our Mapterhorn copy wherever a national survey exists. Where
 * they reach is terrain_coverage.js's OUTLINE, a polygon: `coversPoint` and
 * `tileInCoverage` test it, so a 204 inside it (ground only the 30 m global
 * model covers, never shown as gentle ground) is hatched and one outside it
 * is nothing. COVERAGE_BOUNDS is the outline's bbox, for where a box is the
 * right tool: a MapLibre source's `bounds` and a cheap prefilter.
 * SWISS_BOUNDS is swissALTI3D's own box, for what has not widened: where
 * 3D opens without the beyond-Switzerland flag, and the elevation tiles a
 * download pins.
 *
 * Every function here is pure.
 *
 * Exports (frozen `self.pwaTerrainFilterCore`):
 *
 *   OCTANTS / MIN_ZOOM / DRAW_MIN_ZOOM / MAX_ZOOM / TILE_SIZE
 *   COVERAGE_BOUNDS / SWISS_BOUNDS
 *   SLOPE_LADDER / ELEVATION_STEP_M / ELEVATION_MAX_M / B_LEVEL / B_NODATA
 *   PALETTE_INDEX / PALETTE / HATCH_PERIOD / HATCH_WIDTH / PROTOCOL
 *   MODES / SLOPE_PALETTE_INDEX / SLOPE_PALETTE / SLOPE_RASTER_ALPHA
 *   DEFAULT_FILTER
 *   decodeCell(r, g, b, out?)
 *   createFilterClassifier(filter)  → (cell, px, py, tile) => paletteIndex
 *   createSlopeClassifier(filter)   → the same, into SLOPE_PALETTE
 *   createClassifier(filter) / paletteFor(filter) — picked by filter.mode
 *   paintTile(src, out, classify, palette, tile)
 *   noDataTile()
 *   coversPoint(lng, lat) / tileInCoverage(z, x, y)
 *   availability({zoom, lng, lat})  → 'ok' | 'zoom-in' | 'out-of-coverage'
 *   normaliseFilter(raw) / parseFilter(text) / serialiseFilter(filter)
 *   filterHash(filter)
 *   summarise(filter, strings, options?)
 *   ELEVATION_LIST_MIN_M / ELEVATION_LIST_MAX_M (SNOW-1109)
 *   slopeClassRange(filter) / tapSlopeClass(filter, index)
 *   elevationOptions(filter, which) / elevationBand(filter)
 *   tileUrl(template, z, x, y) / protocolTileUrl(hash) / parseProtocolUrl(url)
 *   createTileCache(limit)
 */

// @ts-check

(function () {
  'use strict';

  /**
   * @typedef {object} TerrainFilter
   * @property {'match'|'slope'} mode What a matching pixel is painted
   *   with: the match tint, or its slope class.
   * @property {ReadonlyArray<number>} aspects Octants that match, 0 (N) … 7 (NW), sorted.
   * @property {number} minSlope Lowest matching slope, a SLOPE_LADDER value.
   * @property {number|null} maxSlope Exclusive upper slope, or null for none.
   * @property {number|null} minElevation Lowest matching height (m), or null.
   * @property {number|null} maxElevation Highest matching height (m), or null.
   */

  /**
   * @typedef {object} Cell
   * @property {'data'|'level'|'nodata'} kind What the pixel says.
   * @property {number} height Height in whole metres (0 for no data).
   * @property {number} octant 0 (N) … 7 (NW); -1 when there is no aspect.
   * @property {number} band floor(slope / 5); -1 when there is no aspect.
   */

  /**
   * @typedef {object} TileCoord
   * @property {number} z Zoom.
   * @property {number} x Column.
   * @property {number} y Row.
   */

  /**
   * @typedef {object} PaletteEntry
   * @property {string} id Name of the state.
   * @property {ReadonlyArray<number>} rgba Straight (unpremultiplied) RGBA, 0–255.
   * @property {string} [token] The `@theme` token the legend paints with.
   * @property {string} [hex] That token's value, for a drift test.
   * @property {boolean} [hatch] Paint only on the hatch's stroke pixels.
   * @property {boolean} [hatchBack] Run those strokes the other way (135°),
   *   for a second hatch that must not read as the no-data one (SNOW-979).
   */

  /** @typedef {(cell: Cell, px: number, py: number, tile: TileCoord) => number} Classifier */

  /** The eight octants, by index — the order SNOW-1063's aspect wheel uses. */
  const OCTANTS = Object.freeze(['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW']);

  /**
   * The zoom range the tiles exist at. The origin answers 204 outside it;
   * MapLibre overzooms the z14 tile above, which is exact for a nearest-
   * neighbour raster of facts.
   */
  const MIN_ZOOM = 12;
  const MAX_ZOOM = 14;
  const TILE_SIZE = 256;

  /**
   * The map zoom Steep terrain draws from — one below the tiles' MIN_ZOOM.
   * The tiles are 256 px, so at map zoom 11 MapLibre is already reading
   * z12 tiles at their own resolution; nothing is stretched. Hugo,
   * 3 Nov 2026: it reads well from there. map.js gives it to the layer as
   * its minzoom and to the zoom control's scale as the terrain_filter
   * gate, so the two never disagree again.
   */
  const DRAW_MIN_ZOOM = 11;

  /**
   * swissALTI3D's bbox, `[west, south, east, north]` — the box the
   * snowdesk-tiles build lists swissALTI3D squares over, and until SNOW-1459
   * the class tiles' whole coverage. It still bounds what has not widened:
   * where 3D opens without the beyond-Switzerland flag, and the elevation
   * tiles a download pins. bin/build-terrain-coverage restates it.
   */
  const SWISS_BOUNDS = Object.freeze([5.9503666, 45.7213375, 10.4998461, 47.8216742]);

  /**
   * The class tiles' coverage outline (SNOW-1459): terrain_coverage.js's
   * polygons, each outer ring first and its holes after.
   *
   * @type {ReadonlyArray<ReadonlyArray<ReadonlyArray<ReadonlyArray<number>>>>}
   */
  const OUTLINE = self.pwaTerrainCoverage.OUTLINE;

  /**
   * The outline's bbox, `[west, south, east, north]`. It keeps MapLibre
   * from requesting tiles nowhere near the survey, and prefilters the
   * polygon test; the polygon decides.
   */
  const COVERAGE_BOUNDS = self.pwaTerrainCoverage.OUTLINE_BBOX;

  /**
   * Each outline polygon's outer-ring bbox, so a point tests only the
   * polygons whose box holds it.
   *
   * @type {ReadonlyArray<ReadonlyArray<number>>}
   */
  const OUTLINE_BOXES = Object.freeze(OUTLINE.map((polygon) => {
    let west = Infinity;
    let south = Infinity;
    let east = -Infinity;
    let north = -Infinity;
    for (const [lng, lat] of polygon[0]) {
      if (lng < west) west = lng;
      if (lng > east) east = lng;
      if (lat < south) south = lat;
      if (lat > north) north = lat;
    }
    return Object.freeze([west, south, east, north]);
  }));

  /** The slope thresholds a reader can pick, in degrees. */
  const SLOPE_LADDER = Object.freeze([30, 35, 40, 45, 50]);

  /** Width of one slope band, and the highest band the contract allows. */
  const BAND_DEG = 5;
  const MAX_BAND = 17;

  /** The elevation band's step and ceiling, in metres. */
  const ELEVATION_STEP_M = 100;
  const ELEVATION_MAX_M = 4800;

  /**
   * The sheet's elevation lists (SNOW-1109): the heights a reader picks
   * from, and the scale the sheet's mountain is drawn against. Narrower
   * than the 0–4,800 m the filter accepts, because a bound under 1,000 m
   * or over 4,500 m changes nothing in Switzerland's avalanche terrain; a
   * stored value outside it is still kept, never rewritten.
   */
  const ELEVATION_LIST_MIN_M = 1000;
  const ELEVATION_LIST_MAX_M = 4500;

  /** The two reserved blue-channel values. */
  const B_LEVEL = 254;
  const B_NODATA = 255;

  const PALETTE_INDEX = Object.freeze({ NONE: 0, MATCH: 1, NODATA: 2 });

  /**
   * The no-data hatch: a 45° stroke where `(px + py) % PERIOD < WIDTH`.
   * PERIOD divides TILE_SIZE, so the strokes run on across tile seams.
   */
  const HATCH_PERIOD = 8;
  const HATCH_WIDTH = 2;

  /**
   * Parse `#rrggbb` into three channels.
   *
   * @param {string} hex A six-digit hex colour.
   * @returns {number[]} `[r, g, b]`.
   */
  function hexChannels(hex) {
    const n = parseInt(hex.slice(1), 16);
    return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
  }

  const MATCH_HEX = '#2563eb';
  const NODATA_HEX = '#475569';

  /**
   * What each palette index paints. The match tint is about 45% opaque so
   * the basemap's contours and hillshade read through it; the hatch's
   * strokes are stronger because they cover only a quarter of the area.
   * `token`/`hex` tie each colour to `src/css/main.css`, which the legend
   * and the sheet's key paint from — a Vitest test asserts they agree.
   *
   * @type {ReadonlyArray<PaletteEntry>}
   */
  const PALETTE = Object.freeze([
    Object.freeze({ id: 'none', rgba: Object.freeze([0, 0, 0, 0]) }),
    Object.freeze({
      id: 'match',
      token: '--color-terrain-match',
      hex: MATCH_HEX,
      rgba: Object.freeze([...hexChannels(MATCH_HEX), 115]),
    }),
    Object.freeze({
      id: 'nodata',
      token: '--color-terrain-nodata',
      hex: NODATA_HEX,
      rgba: Object.freeze([...hexChannels(NODATA_HEX), 170]),
      hatch: true,
    }),
  ]);

  /**
   * The two modes, the default first: 'match' paints matching ground in
   * one tint, 'slope' paints it by slope class.
   */
  const MODES = Object.freeze(['match', 'slope']);

  const SLOPE_PALETTE_INDEX = Object.freeze({ NONE: 0, NODATA: 1, FIRST_CLASS: 2 });

  /**
   * The slope classes' alpha. swisstopo's raster was drawn at 0.6 layer
   * opacity under the danger choropleth (SNOW-691), and readers know the
   * ramp at that strength; here the translucency is in the pixels, so 0.6
   * of 255.
   */
  const SLOPE_RASTER_ALPHA = 153;

  /**
   * What the slope mode paints: transparent, the same no-data hatch as the
   * match palette, then one entry per slope class, gentlest first. The
   * classes are slope_classes_core.js's, so the map, the legend and a
   * route's slope-coloured core share one ramp.
   *
   * @type {ReadonlyArray<PaletteEntry>}
   */
  const SLOPE_PALETTE = Object.freeze([
    PALETTE[PALETTE_INDEX.NONE],
    PALETTE[PALETTE_INDEX.NODATA],
    ...self.pwaSlopeClassesCore.CLASSES.map((/** @type {*} */ klass) => Object.freeze({
      id: klass.id,
      token: klass.token,
      hex: klass.hex,
      rgba: Object.freeze([...hexChannels(klass.hex), SLOPE_RASTER_ALPHA]),
    })),
  ]);

  /**
   * Band → SLOPE_PALETTE index, for every band the contract allows. A band
   * below the first class (under 30°) maps to NONE; the classifier never
   * reaches it, because the lowest slope a reader can pick is 30°.
   *
   * @type {ReadonlyArray<number>}
   */
  const SLOPE_INDEX_BY_BAND = Object.freeze(Array.from({ length: 18 }, (_unused, band) => {
    const deg = band * 5;
    const classes = self.pwaSlopeClassesCore.CLASSES;
    for (let i = classes.length - 1; i >= 0; i -= 1) {
      if (deg >= classes[i].from) return SLOPE_PALETTE_INDEX.FIRST_CLASS + i;
    }
    return SLOPE_PALETTE_INDEX.NONE;
  }));

  /** @type {Readonly<TerrainFilter>} */
  const DEFAULT_FILTER = Object.freeze({
    mode: 'match',
    aspects: Object.freeze([0, 1, 2, 3, 4, 5, 6, 7]),
    minSlope: 30,
    maxSlope: null,
    minElevation: null,
    maxElevation: null,
  });

  /** The custom protocol MapLibre fetches painted tiles through. */
  const PROTOCOL = 'terrainfilter';

  /**
   * Decode one pixel into the facts it carries.
   *
   * @param {number} r Red: the height's high byte.
   * @param {number} g Green: the height's low byte.
   * @param {number} b Blue: octant << 5 | band, or 254 / 255.
   * @param {Cell} [out] An object to write into, so a tile's 65,536 pixels
   *   need not allocate 65,536 objects.
   * @returns {Cell} The cell.
   */
  function decodeCell(r, g, b, out) {
    const cell = out || { kind: 'nodata', height: 0, octant: -1, band: -1 };
    if (b === B_NODATA) {
      cell.kind = 'nodata';
      cell.height = 0;
      cell.octant = -1;
      cell.band = -1;
      return cell;
    }
    cell.height = r * 256 + g;
    if (b === B_LEVEL) {
      cell.kind = 'level';
      cell.octant = -1;
      cell.band = -1;
      return cell;
    }
    cell.kind = 'data';
    cell.octant = b >> 5;
    cell.band = b & 31;
    return cell;
  }

  /**
   * Snap a height to the elevation step, inside the allowed range.
   *
   * @param {*} value A candidate height.
   * @returns {number|null} The snapped height, or null for anything unusable.
   */
  function normaliseElevation(value) {
    if (value === null || value === undefined || value === '') return null;
    const n = Number(value);
    if (!Number.isFinite(n)) return null;
    const snapped = Math.round(n / ELEVATION_STEP_M) * ELEVATION_STEP_M;
    if (snapped < 0 || snapped > ELEVATION_MAX_M) return null;
    return snapped;
  }

  /**
   * Validate a filter, falling back field by field to the defaults.
   *
   * An empty aspect list is VALID — it is what a reader gets by switching
   * every aspect off, and it matches nothing. A maximum slope at or below
   * the minimum, or a maximum height at or below the minimum, is dropped.
   * An absent or unknown mode is 'match'.
   *
   * @param {*} raw Anything — usually a parsed JSON blob.
   * @returns {TerrainFilter} A filter safe to classify with.
   */
  function normaliseFilter(raw) {
    const src = raw && typeof raw === 'object' ? raw : {};
    const mode = MODES.includes(src.mode) ? src.mode : DEFAULT_FILTER.mode;
    let aspects = [...DEFAULT_FILTER.aspects];
    if (Array.isArray(src.aspects)) {
      const valid = src.aspects.filter(
        (/** @type {*} */ a) => Number.isInteger(a) && a >= 0 && a < OCTANTS.length,
      );
      if (valid.length === src.aspects.length) {
        aspects = [...new Set(/** @type {number[]} */ (valid))].sort((a, b) => a - b);
      }
    }
    const minSlope = SLOPE_LADDER.includes(src.minSlope) ? src.minSlope : DEFAULT_FILTER.minSlope;
    const maxSlope = SLOPE_LADDER.includes(src.maxSlope) && src.maxSlope > minSlope
      ? src.maxSlope
      : null;
    const minElevation = normaliseElevation(src.minElevation);
    let maxElevation = normaliseElevation(src.maxElevation);
    if (minElevation !== null && maxElevation !== null && maxElevation <= minElevation) {
      maxElevation = null;
    }
    return { mode, aspects, minSlope, maxSlope, minElevation, maxElevation };
  }

  /**
   * Read a stored filter. Anything unparseable yields the defaults.
   *
   * @param {string|null|undefined} text The stored JSON.
   * @returns {TerrainFilter} The filter.
   */
  function parseFilter(text) {
    if (typeof text !== 'string' || !text) return normaliseFilter(null);
    try {
      return normaliseFilter(JSON.parse(text));
    } catch {
      return normaliseFilter(null);
    }
  }

  /**
   * Serialise a filter for storage, in a fixed key order.
   *
   * @param {*} filter The filter.
   * @returns {string} JSON.
   */
  function serialiseFilter(filter) {
    const f = normaliseFilter(filter);
    return JSON.stringify({
      mode: f.mode,
      aspects: f.aspects,
      minSlope: f.minSlope,
      maxSlope: f.maxSlope,
      minElevation: f.minElevation,
      maxElevation: f.maxElevation,
    });
  }

  /**
   * A short, URL-safe identity for a filter — the `v` that makes MapLibre
   * treat a repainted tile as a new one.
   *
   * The slope mode adds a trailing `-s`, so switching mode repaints; the
   * match mode's hash is unchanged from before the mode existed.
   *
   * @param {*} filter The filter.
   * @returns {string} e.g. `ff-30--2400-`, or `ff-30--2400--s` in slope mode.
   */
  function filterHash(filter) {
    const f = normaliseFilter(filter);
    const mask = f.aspects.reduce((acc, a) => acc | (1 << a), 0);
    const part = (/** @type {number|null} */ v) => (v === null ? '' : String(v));
    const parts = [
      mask.toString(16).padStart(2, '0'),
      String(f.minSlope),
      part(f.maxSlope),
      part(f.minElevation),
      part(f.maxElevation),
    ];
    if (f.mode === 'slope') parts.push('s');
    return parts.join('-');
  }

  /**
   * Build the per-pixel classifier for one filter.
   *
   * The filter is resolved ONCE here — an aspect bitmask and a band range —
   * so the per-pixel function is a handful of integer comparisons.
   *
   * Slope bands are 5° wide and every ladder value is a multiple of 5, so
   * "at least 35°" is exactly "band ≥ 7" and "under 45°" exactly "band < 9".
   *
   * @param {*} filter The filter (normalised here).
   * @returns {Classifier} `(cell, px, py, tile) => paletteIndex`.
   */
  function createFilterClassifier(filter) {
    const f = normaliseFilter(filter);
    const mask = f.aspects.reduce((acc, a) => acc | (1 << a), 0);
    const loBand = f.minSlope / BAND_DEG;
    const hiBand = f.maxSlope === null ? MAX_BAND : f.maxSlope / BAND_DEG - 1;
    const loHeight = f.minElevation === null ? -Infinity : f.minElevation;
    const hiHeight = f.maxElevation === null ? Infinity : f.maxElevation;
    return function classify(cell, _px, _py, _tile) {
      if (cell.kind === 'nodata') return PALETTE_INDEX.NODATA;
      if (cell.kind === 'level') return PALETTE_INDEX.NONE;
      if ((mask & (1 << cell.octant)) === 0) return PALETTE_INDEX.NONE;
      if (cell.band < loBand || cell.band > hiBand) return PALETTE_INDEX.NONE;
      if (cell.height < loHeight || cell.height > hiHeight) return PALETTE_INDEX.NONE;
      return PALETTE_INDEX.MATCH;
    };
  }

  /**
   * Build the per-pixel classifier for the slope-class mode.
   *
   * The same masks as createFilterClassifier — aspect, slope range,
   * elevation — so the sheet's settings narrow the slope layer exactly as
   * they narrow the tint; a pixel that passes is painted by its band's
   * class rather than the match tint. Level ground is never painted, and
   * no-data is hatched, as in the match mode.
   *
   * @param {*} filter The filter (normalised here; its mode is ignored).
   * @returns {Classifier} `(cell, px, py, tile) => SLOPE_PALETTE index`.
   */
  function createSlopeClassifier(filter) {
    const f = normaliseFilter(filter);
    const mask = f.aspects.reduce((acc, a) => acc | (1 << a), 0);
    const loBand = f.minSlope / BAND_DEG;
    const hiBand = f.maxSlope === null ? MAX_BAND : f.maxSlope / BAND_DEG - 1;
    const loHeight = f.minElevation === null ? -Infinity : f.minElevation;
    const hiHeight = f.maxElevation === null ? Infinity : f.maxElevation;
    return function classify(cell, _px, _py, _tile) {
      if (cell.kind === 'nodata') return SLOPE_PALETTE_INDEX.NODATA;
      if (cell.kind === 'level') return SLOPE_PALETTE_INDEX.NONE;
      if ((mask & (1 << cell.octant)) === 0) return SLOPE_PALETTE_INDEX.NONE;
      if (cell.band < loBand || cell.band > hiBand) return SLOPE_PALETTE_INDEX.NONE;
      if (cell.height < loHeight || cell.height > hiHeight) return SLOPE_PALETTE_INDEX.NONE;
      return SLOPE_INDEX_BY_BAND[cell.band] ?? SLOPE_PALETTE_INDEX.NONE;
    };
  }

  /**
   * The classifier for a filter's mode.
   *
   * @param {*} filter The filter.
   * @returns {Classifier}
   */
  function createClassifier(filter) {
    const f = normaliseFilter(filter);
    return f.mode === 'slope' ? createSlopeClassifier(f) : createFilterClassifier(f);
  }

  /**
   * The palette that goes with createClassifier(filter).
   *
   * @param {*} filter The filter.
   * @returns {ReadonlyArray<PaletteEntry>}
   */
  function paletteFor(filter) {
    return normaliseFilter(filter).mode === 'slope' ? SLOPE_PALETTE : PALETTE;
  }

  /**
   * Whether a pixel lies on one of the hatch's strokes.
   *
   * @param {number} px Column within the tile.
   * @param {number} py Row within the tile.
   * @param {boolean} [back] The 135° hatch rather than the 45° one.
   * @returns {boolean}
   */
  function onHatch(px, py, back) {
    if (back) return (((px - py) % HATCH_PERIOD) + HATCH_PERIOD) % HATCH_PERIOD < HATCH_WIDTH;
    return (px + py) % HATCH_PERIOD < HATCH_WIDTH;
  }

  /**
   * Paint a decoded class tile into RGBA for one classifier.
   *
   * @param {Uint8ClampedArray} src The class tile's RGBA pixels.
   * @param {Uint8ClampedArray} out Where to write; same length as `src`.
   * @param {Classifier} classify From createFilterClassifier, or
   *   bulletin_terrain_core.js's indexClassifier (SNOW-1194).
   * @param {ReadonlyArray<PaletteEntry>} palette Index → colour.
   * @param {TileCoord} tile The tile being painted.
   * @returns {Uint8ClampedArray} `out`.
   */
  function paintTile(src, out, classify, palette, tile) {
    const size = Math.round(Math.sqrt(src.length / 4));
    /** @type {Cell} */
    const cell = { kind: 'nodata', height: 0, octant: -1, band: -1 };
    for (let py = 0; py < size; py += 1) {
      for (let px = 0; px < size; px += 1) {
        const i = (py * size + px) * 4;
        decodeCell(src[i], src[i + 1], src[i + 2], cell);
        const entry = palette[classify(cell, px, py, tile)] || palette[0];
        const rgba = entry.hatch && !onHatch(px, py, entry.hatchBack) ? palette[0].rgba : entry.rgba;
        out[i] = rgba[0];
        out[i + 1] = rgba[1];
        out[i + 2] = rgba[2];
        out[i + 3] = rgba[3];
      }
    }
    return out;
  }

  /**
   * A class tile with no data anywhere — what a 204 inside coverage stands
   * for, so it goes through the same classifier as any other tile.
   *
   * @returns {Uint8ClampedArray} TILE_SIZE² RGBA pixels, every B = 255.
   */
  function noDataTile() {
    const data = new Uint8ClampedArray(TILE_SIZE * TILE_SIZE * 4);
    for (let i = 0; i < data.length; i += 4) {
      data[i + 2] = B_NODATA;
      data[i + 3] = 255;
    }
    return data;
  }

  /**
   * Even-odd: whether a point is inside one closed ring.
   *
   * @param {ReadonlyArray<ReadonlyArray<number>>} ring
   * @param {number} x Longitude.
   * @param {number} y Latitude.
   * @returns {boolean}
   */
  function inRing(ring, x, y) {
    let inside = false;
    for (let i = 0, j = ring.length - 1; i < ring.length; j = i, i += 1) {
      const xi = ring[i][0];
      const yi = ring[i][1];
      const xj = ring[j][0];
      const yj = ring[j][1];
      if ((yi > y) !== (yj > y) && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) inside = !inside;
    }
    return inside;
  }

  /**
   * Whether a point falls inside the class tiles' coverage outline
   * (SNOW-1459): inside an outer ring and none of its holes. The bbox
   * prefilter turns away most of the map at four comparisons.
   *
   * @param {number} lng Longitude in degrees.
   * @param {number} lat Latitude in degrees.
   * @returns {boolean}
   */
  function coversPoint(lng, lat) {
    if (!Number.isFinite(lng) || !Number.isFinite(lat)) return false;
    const [west, south, east, north] = COVERAGE_BOUNDS;
    if (lng < west || lng > east || lat < south || lat > north) return false;
    for (let i = 0; i < OUTLINE.length; i += 1) {
      const box = OUTLINE_BOXES[i];
      if (lng < box[0] || lng > box[2] || lat < box[1] || lat > box[3]) continue;
      const [outer, ...holes] = OUTLINE[i];
      if (inRing(outer, lng, lat) && !holes.some((hole) => inRing(hole, lng, lat))) return true;
    }
    return false;
  }

  /** Tiles already answered, by `z/x/y`; downloads ask thousands at once. */
  const tileCoverage = new Map();
  const TILE_COVERAGE_LIMIT = 65536;

  /**
   * Whether a tile's centre falls inside the coverage outline — the test
   * for whether a 204 means "no data here" (hatched) or "outside the
   * survey", and for which class tiles a download prices and pins. The
   * outline beyond Switzerland is a union of z12 tiles, so for the z12–14
   * class tiles the centre decides exactly what an overlap test would,
   * without a tile that merely touches the edge counting. Remembered per
   * tile, since a download walks the same tiles more than once.
   *
   * @param {number} z Zoom.
   * @param {number} x Column.
   * @param {number} y Row.
   * @returns {boolean}
   */
  function tileInCoverage(z, x, y) {
    const key = z + '/' + x + '/' + y;
    const known = tileCoverage.get(key);
    if (known !== undefined) return known;
    const n = 2 ** z;
    const lng = ((x + 0.5) / n) * 360 - 180;
    const lat = (Math.atan(Math.sinh(Math.PI * (1 - (2 * (y + 0.5)) / n))) * 180) / Math.PI;
    const covered = coversPoint(lng, lat);
    if (tileCoverage.size >= TILE_COVERAGE_LIMIT) tileCoverage.clear();
    tileCoverage.set(key, covered);
    return covered;
  }

  /**
   * Whether the filter can show anything where the map is looking.
   *
   * Coverage is asked first: zooming in does not help outside the survey.
   *
   * @param {{zoom: number, lng: number, lat: number}} view The camera.
   * @returns {'ok'|'zoom-in'|'out-of-coverage'}
   */
  function availability(view) {
    if (!coversPoint(view.lng, view.lat)) return 'out-of-coverage';
    if (!(view.zoom >= DRAW_MIN_ZOOM)) return 'zoom-in';
    return 'ok';
  }

  /**
   * Substitute `%(name)s` placeholders.
   *
   * @param {string} template The string.
   * @param {Object<string, string|number>} values Replacements.
   * @returns {string}
   */
  function fill(template, values) {
    return String(template).replace(/%\((\w+)\)s/g, (_m, key) =>
      key in values ? String(values[key]) : '');
  }

  /**
   * The filter in words, for the legend (long) or the menu row (short).
   *
   * Aspects, slope angle, elevation — the mode is not named (SNOW-1109).
   * Long: "N, NE, NW · 35°+ · above 2,400 m". Short: "3 aspects · 35°+ ·
   * above 2,400 m". The elevation part is left out when both bounds are null.
   *
   * @param {*} filter The filter.
   * @param {Object<string, string>} strings The sheet's strings — see
   *   terrain_filter_sheet.js for the keys and their English fallbacks.
   * @param {{short?: boolean, formatNumber?: (n: number) => string}} [options]
   * @returns {string}
   */
  function summarise(filter, strings, options) {
    const f = normaliseFilter(filter);
    const opts = options || {};
    const num = opts.formatNumber || ((/** @type {number} */ n) => n.toLocaleString('en-GB'));
    const parts = [];
    if (f.aspects.length === OCTANTS.length) {
      parts.push(strings['aspects-all']);
    } else if (f.aspects.length === 0) {
      parts.push(strings['aspects-none']);
    } else if (opts.short) {
      parts.push(f.aspects.length === 1
        ? strings['aspects-one']
        : fill(strings['aspects-count'], { count: f.aspects.length }));
    } else {
      parts.push(f.aspects.map((a) => strings[`compass-${a}`] || OCTANTS[a]).join(', '));
    }
    parts.push(f.maxSlope === null
      ? fill(strings['slope-min'], { min: f.minSlope })
      : fill(strings['slope-range'], { min: f.minSlope, max: f.maxSlope }));
    const lo = f.minElevation;
    const hi = f.maxElevation;
    if (lo !== null && hi !== null) {
      parts.push(fill(strings['elevation-range'], { min: num(lo), max: num(hi) }));
    } else if (lo !== null) {
      parts.push(fill(strings['elevation-above'], { min: num(lo) }));
    } else if (hi !== null) {
      parts.push(fill(strings['elevation-below'], { max: num(hi) }));
    }
    // A middle dot between parts — a glyph, not a word, so not a string.
    return parts.join(' · ');
  }

  /**
   * The slope ramp's selected classes, as indexes into SLOPE_LADDER.
   *
   * Class i covers SLOPE_LADDER[i] up to the next rung; the last class
   * (index 4, 50°+) has no top, which the filter writes as maxSlope null.
   *
   * @param {*} filter The filter.
   * @returns {{lo: number, hi: number}} First and last selected class.
   */
  function slopeClassRange(filter) {
    const f = normaliseFilter(filter);
    const last = SLOPE_LADDER.length - 1;
    const lo = SLOPE_LADDER.indexOf(f.minSlope);
    const hi = f.maxSlope === null ? last : SLOPE_LADDER.indexOf(f.maxSlope) - 1;
    return { lo, hi };
  }

  /**
   * The slope range after a tap on one class of the sheet's ramp.
   *
   * A class outside the range extends the range to it. An end class
   * removes itself, unless it is the only class selected. An interior
   * class collapses the range to that class alone.
   *
   * @param {*} filter The filter before the tap.
   * @param {number} index The class tapped, 0 (30–35°) … 4 (50°+).
   * @returns {{minSlope: number, maxSlope: number|null}}
   */
  function tapSlopeClass(filter, index) {
    const last = SLOPE_LADDER.length - 1;
    const i = Math.max(0, Math.min(last, Math.trunc(Number(index)) || 0));
    let { lo, hi } = slopeClassRange(filter);
    // The only class selected stays selected: an empty range is not a filter.
    if (i < lo) {
      lo = i;
    } else if (i > hi) {
      hi = i;
    } else if (lo !== hi) {
      if (i === lo) {
        lo += 1;
      } else if (i === hi) {
        hi -= 1;
      } else {
        lo = i;
        hi = i;
      }
    }
    return {
      minSlope: SLOPE_LADDER[lo],
      maxSlope: hi === last ? null : SLOPE_LADDER[hi + 1],
    };
  }

  /**
   * The heights one of the sheet's elevation lists offers.
   *
   * 'min' ("Above") runs up from ELEVATION_LIST_MIN_M to 100 m under the
   * set maximum; 'max' ("Below") runs down from ELEVATION_LIST_MAX_M to
   * 100 m over the set minimum. A stored value of the list's own bound
   * that falls outside 1,000–4,500 m is kept, in order, so opening the
   * sheet never rewrites it.
   *
   * @param {*} filter The filter.
   * @param {'min'|'max'} which Which list.
   * @returns {number[]} Ascending for 'min', descending for 'max'.
   */
  function elevationOptions(filter, which) {
    const f = normaliseFilter(filter);
    /** @type {number[]} */
    const values = [];
    if (which === 'min') {
      const top = f.maxElevation === null
        ? ELEVATION_LIST_MAX_M
        : Math.min(ELEVATION_LIST_MAX_M, f.maxElevation - ELEVATION_STEP_M);
      for (let v = ELEVATION_LIST_MIN_M; v <= top; v += ELEVATION_STEP_M) values.push(v);
      if (f.minElevation !== null && !values.includes(f.minElevation)) {
        values.push(f.minElevation);
      }
      return values.sort((a, b) => a - b);
    }
    const bottom = f.minElevation === null
      ? ELEVATION_LIST_MIN_M
      : Math.max(ELEVATION_LIST_MIN_M, f.minElevation + ELEVATION_STEP_M);
    for (let v = ELEVATION_LIST_MAX_M; v >= bottom; v -= ELEVATION_STEP_M) values.push(v);
    if (f.maxElevation !== null && !values.includes(f.maxElevation)) {
      values.push(f.maxElevation);
    }
    return values.sort((a, b) => b - a);
  }

  /**
   * Where the elevation band sits on the sheet's mountain.
   *
   * Fractions of the ELEVATION_LIST_MIN_M–ELEVATION_LIST_MAX_M scale
   * measured down from the peak: 0 is the peak, 1 the base. An open bound
   * runs to its edge; a bound outside the scale is clamped onto it.
   *
   * @param {*} filter The filter.
   * @returns {{top: number, bottom: number}}
   */
  function elevationBand(filter) {
    const f = normaliseFilter(filter);
    const span = ELEVATION_LIST_MAX_M - ELEVATION_LIST_MIN_M;
    const fraction = (/** @type {number} */ m) =>
      Math.max(0, Math.min(1, (ELEVATION_LIST_MAX_M - m) / span));
    return {
      top: f.maxElevation === null ? 0 : fraction(f.maxElevation),
      bottom: f.minElevation === null ? 1 : fraction(f.minElevation),
    };
  }

  /**
   * Fill an XYZ template.
   *
   * @param {string} template e.g. `https://…/{z}/{x}/{y}.png`.
   * @param {number} z Zoom.
   * @param {number} x Column.
   * @param {number} y Row.
   * @returns {string}
   */
  function tileUrl(template, z, x, y) {
    return template
      .replace('{z}', String(z))
      .replace('{x}', String(x))
      .replace('{y}', String(y));
  }

  /**
   * The template MapLibre's source requests painted tiles through. The
   * hash changes with the filter, so a repaint is a new URL and never a
   * stale tile from MapLibre's own cache.
   *
   * @param {string} hash From filterHash().
   * @returns {string}
   */
  function protocolTileUrl(hash) {
    return `${PROTOCOL}://{z}/{x}/{y}?v=${encodeURIComponent(hash)}`;
  }

  /**
   * Read the tile coordinates back out of a protocol URL.
   *
   * @param {string} url e.g. `terrainfilter://13/4262/2905?v=ff-30----`.
   * @returns {TileCoord|null}
   */
  function parseProtocolUrl(url) {
    const m = /^terrainfilter:\/\/(\d+)\/(\d+)\/(\d+)(?:[?#]|$)/.exec(String(url));
    if (!m) return null;
    return { z: Number(m[1]), x: Number(m[2]), y: Number(m[3]) };
  }

  /**
   * A small least-recently-used map, for the decoded class tiles a filter
   * change repaints from.
   *
   * @param {number} limit Most entries kept.
   * @returns {{get: (key: string) => *, set: (key: string, value: *) => void, size: () => number}}
   */
  function createTileCache(limit) {
    /** @type {Map<string, *>} */
    const entries = new Map();
    return {
      get(key) {
        if (!entries.has(key)) return undefined;
        const value = entries.get(key);
        entries.delete(key);
        entries.set(key, value);
        return value;
      },
      set(key, value) {
        entries.delete(key);
        entries.set(key, value);
        while (entries.size > limit) {
          const oldest = entries.keys().next().value;
          if (oldest === undefined) break;
          entries.delete(oldest);
        }
      },
      size() {
        return entries.size;
      },
    };
  }

  self.pwaTerrainFilterCore = Object.freeze({
    OCTANTS: OCTANTS,
    MIN_ZOOM: MIN_ZOOM,
    DRAW_MIN_ZOOM: DRAW_MIN_ZOOM,
    MAX_ZOOM: MAX_ZOOM,
    TILE_SIZE: TILE_SIZE,
    COVERAGE_BOUNDS: COVERAGE_BOUNDS,
    SWISS_BOUNDS: SWISS_BOUNDS,
    SLOPE_LADDER: SLOPE_LADDER,
    ELEVATION_STEP_M: ELEVATION_STEP_M,
    ELEVATION_MAX_M: ELEVATION_MAX_M,
    B_LEVEL: B_LEVEL,
    B_NODATA: B_NODATA,
    PALETTE_INDEX: PALETTE_INDEX,
    PALETTE: PALETTE,
    HATCH_PERIOD: HATCH_PERIOD,
    HATCH_WIDTH: HATCH_WIDTH,
    PROTOCOL: PROTOCOL,
    MODES: MODES,
    SLOPE_PALETTE_INDEX: SLOPE_PALETTE_INDEX,
    SLOPE_PALETTE: SLOPE_PALETTE,
    SLOPE_RASTER_ALPHA: SLOPE_RASTER_ALPHA,
    DEFAULT_FILTER: DEFAULT_FILTER,
    decodeCell: decodeCell,
    createFilterClassifier: createFilterClassifier,
    createSlopeClassifier: createSlopeClassifier,
    createClassifier: createClassifier,
    paletteFor: paletteFor,
    paintTile: paintTile,
    noDataTile: noDataTile,
    coversPoint: coversPoint,
    tileInCoverage: tileInCoverage,
    availability: availability,
    normaliseFilter: normaliseFilter,
    parseFilter: parseFilter,
    serialiseFilter: serialiseFilter,
    filterHash: filterHash,
    summarise: summarise,
    ELEVATION_LIST_MIN_M: ELEVATION_LIST_MIN_M,
    ELEVATION_LIST_MAX_M: ELEVATION_LIST_MAX_M,
    slopeClassRange: slopeClassRange,
    tapSlopeClass: tapSlopeClass,
    elevationOptions: elevationOptions,
    elevationBand: elevationBand,
    tileUrl: tileUrl,
    protocolTileUrl: protocolTileUrl,
    parseProtocolUrl: parseProtocolUrl,
    createTileCache: createTileCache,
  });
})();
