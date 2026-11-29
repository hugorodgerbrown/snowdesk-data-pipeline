// @ts-check
/*
 * static/js/map_layer_tuning_core.js — the pure half of the staff panel that
 * tunes the map's overlays up and down, on /map/ ("?" menu → Tune the
 * overlays). Published as window.pwaMapLayerTuningCore.
 *
 * A staff tool for clean screenshots (a flier, a deck): the route stronger,
 * the danger terrain quieter, the base map faded back. Nothing here is seen
 * by any other reader, and nothing is stored but on the staff member's own
 * device. static/js/map_layer_tuning.js is the DOM and map half.
 *
 * A TUNING is one number per FIELDS entry: a strength in % of the map as
 * drawn (100 is untouched), the base map's fade in % (0 is none) and one
 * switch that smooths the terrain cells. `normaliseTuning` clamps anything
 * read back from storage to that shape.
 *
 * A STRENGTH SCALES WHAT THE MAP DREW; IT DOES NOT REPLACE IT. The map keeps
 * setting these paint properties itself (the Bulletin opacity step repaints
 * the danger fill and problem terrain, a route opened on the rail dims the
 * others, a basemap swap reinstalls every layer). So `reconcile` remembers,
 * per layer and property, the value the map last drew (the base) and the
 * value it wrote over it. A current value that is not what it wrote means
 * the map has moved it: that becomes the new base, and the strength is
 * applied to it. A value back at its default restores the base and is
 * forgotten. Equality alone cannot see a map write that lands on the very
 * value written over it (a Bulletin step of 25 % under a 50 % strength
 * both make 0.25), so map_layer_tuning.js also `forget`s a property the
 * map writes itself, and every property of a layer the map adds. See docs/decisions/staff-overlay-tuning-scales-the-map-paint.md.
 *
 * A zoom `interpolate` or `step` must stay the outermost expression, so a
 * strength goes inside each of its outputs (route_drawing_core.js's
 * `selectedOpacity` does the same).
 *
 * A "FROM ZOOM" is the zoom a mark first shows at: the layer's minzoom,
 * moved by `reconcileZoom` with the same base-keeping as the paint.
 *
 * THE BASE MAP FADE is a white background layer (FADE_LAYER_ID) laid
 * directly under the lowest overlay this panel tunes (`fadeAnchor`), so it
 * washes out the base map, its relief and its labels and nothing above.
 */
(function mapLayerTuningCoreInit() {
  'use strict';

  /** Where map_layer_tuning.js keeps the tuning on this device. */
  const STORAGE_KEY = 'snowdesk.map.layerTuning';

  /** The background layer that fades the base map. */
  const FADE_LAYER_ID = 'staff-layer-tuning-fade';

  /** The fade's colour: a white wash, as print reads best. */
  const FADE_COLOUR = '#ffffff';

  /**
   * The panel's values: `kind` is a strength (% of as drawn), the fade (%)
   * or a switch; `min`/`max` bound the slider and `normaliseTuning`.
   */
  const FIELDS = Object.freeze([
    Object.freeze({ name: 'basemapFade', kind: 'fade', min: 0, max: 90, initial: 0 }),
    Object.freeze({ name: 'problemTerrain', kind: 'strength', min: 0, max: 300, initial: 100 }),
    Object.freeze({ name: 'steepTerrain', kind: 'strength', min: 0, max: 200, initial: 100 }),
    Object.freeze({ name: 'dangerFill', kind: 'strength', min: 0, max: 300, initial: 100 }),
    Object.freeze({ name: 'regionLines', kind: 'strength', min: 0, max: 200, initial: 100 }),
    Object.freeze({ name: 'routeLine', kind: 'strength', min: 0, max: 200, initial: 100 }),
    Object.freeze({ name: 'routeCasing', kind: 'strength', min: 0, max: 200, initial: 100 }),
    Object.freeze({ name: 'routeHalo', kind: 'strength', min: 0, max: 200, initial: 100 }),
    Object.freeze({ name: 'routeWidth', kind: 'strength', min: 50, max: 300, initial: 100 }),
    Object.freeze({ name: 'pins', kind: 'strength', min: 0, max: 200, initial: 100 }),
    Object.freeze({ name: 'labels', kind: 'strength', min: 0, max: 200, initial: 100 }),
    Object.freeze({ name: 'smoothTerrain', kind: 'switch', min: 0, max: 1, initial: false }),
    // The zoom each mark first shows at (a layer's minzoom), in half zooms;
    // `initial` is the zoom map.js draws it from. The terrain cannot come in
    // before z11: its tiles start at z12 (terrain_filter_core MIN_ZOOM), and
    // 256 px tiles are asked for from z11.
    Object.freeze({ name: 'terrainFrom', kind: 'zoom', min: 11, max: 16, initial: 11 }),
    Object.freeze({ name: 'dangerLevelsFrom', kind: 'zoom', min: 6, max: 16, initial: 10 }),
    Object.freeze({ name: 'routeNumbersFrom', kind: 'zoom', min: 6, max: 16, initial: 11 }),
    Object.freeze({ name: 'routeEndsFrom', kind: 'zoom', min: 6, max: 16, initial: 10 }),
    Object.freeze({ name: 'resortNamesFrom', kind: 'zoom', min: 6, max: 16, initial: 10 }),
    Object.freeze({ name: 'favouriteNamesFrom', kind: 'zoom', min: 6, max: 16, initial: 8 }),
  ]);

  /** @type {Readonly<Record<string, number|boolean>>} */
  const TUNING_DEFAULTS = Object.freeze(
    Object.fromEntries(FIELDS.map((field) => [field.name, field.initial])),
  );

  /** The opacity paint properties a strength scales, by layer type. */
  const OPACITY_PAINT = Object.freeze({
    raster: ['raster-opacity'],
    fill: ['fill-opacity'],
    line: ['line-opacity'],
    circle: ['circle-opacity', 'circle-stroke-opacity'],
    symbol: ['icon-opacity', 'text-opacity'],
  });

  /** The three prefixes saved, trip and tour routes are drawn under (map.js). */
  const ROUTE = '(?:routes|trip-route|ski-tour-route)';
  const ROUTE_LINE = new RegExp(`^${ROUTE}-(?:line|leg-climb|leg-descent|slope-line|slope-unknown)$`);
  const ROUTE_CASING = new RegExp(`^${ROUTE}-(?:line-casing|leg-casing)$`);
  const ROUTE_HALO = new RegExp(`^${ROUTE}-(?:line-halo|leg-halo)$`);

  /**
   * What each value tunes: the layers it matches by id, the paint
   * properties it writes on each and how it changes the map's own value.
   *
   * @type {ReadonlyArray<{field: string, match: RegExp, properties: (type: string) => string[], transform: (base: any, value: any) => any}>}
   */
  const TARGETS = Object.freeze([
    ['problemTerrain', /^bulletin-terrain-raster$/],
    ['steepTerrain', /^terrain-filter-raster$/],
    ['dangerFill', /^regions-(?:fill|subgrade)$/],
    [
      'regionLines',
      /^(?:regions-(?:edge|line|line-unsupported|line-selected)|sub-regions-line|major-regions-line|bulletin-groupings-line)$/,
    ],
    ['routeLine', ROUTE_LINE],
    ['routeCasing', ROUTE_CASING],
    ['routeHalo', ROUTE_HALO],
    [
      'pins',
      /^(?:resorts-pin|favourites-pin|community-reports-(?:clusters|cluster-count|halo|point|glyph|age)|weather-point)$/,
    ],
    [
      'labels',
      /^(?:regions-label|regions-level-label|sub-regions-label|major-regions-label|resorts-label|favourites-label)$/,
    ],
  ].map(([field, match]) => Object.freeze({
    field: /** @type {string} */ (field),
    match: /** @type {RegExp} */ (match),
    properties: (/** @type {string} */ type) => OPACITY_PAINT[/** @type {keyof typeof OPACITY_PAINT} */ (type)] || [],
    // Every property a strength scales here is an opacity, at most 1.
    transform: (/** @type {any} */ base, /** @type {any} */ value) => scale(base, Number(value) / 100, 1),
  })).concat([
    Object.freeze({
      field: 'routeWidth',
      match: new RegExp(`${ROUTE_LINE.source}|${ROUTE_CASING.source}|${ROUTE_HALO.source}`),
      properties: (/** @type {string} */ type) => (type === 'line' ? ['line-width'] : []),
      transform: (/** @type {any} */ base, /** @type {any} */ value) => scale(base, Number(value) / 100),
    }),
    Object.freeze({
      // The cells are categorical, which is why the map draws them nearest
      // (map.js); smoothed, they read better in print.
      field: 'smoothTerrain',
      match: /^(?:bulletin-terrain-raster|terrain-filter-raster)$/,
      properties: (/** @type {string} */ type) => (type === 'raster' ? ['raster-resampling'] : []),
      transform: (/** @type {any} */ base, /** @type {any} */ on) => (on === true ? 'linear' : base),
    }),
  ]));

  /**
   * Whether an expression reads the zoom as its input.
   *
   * @param {any} value
   * @returns {boolean}
   */
  function isZoomCurve(value) {
    if (!Array.isArray(value)) return false;
    const input = value[0] === 'step' ? value[1] : value[0] === 'interpolate' ? value[2] : null;
    return Array.isArray(input) && input.length === 1 && input[0] === 'zoom';
  }

  /**
   * A paint value scaled by a factor: a number multiplied, a zoom curve's
   * outputs each scaled, any other expression wrapped in a `*`. Unset is
   * MapLibre's default, 1, for every property a strength scales.
   *
   * A number is held at `limit`: MapLibre rejects an opacity over 1 as an
   * invalid style, and the map answers a style error by falling back to its
   * offline basemap (map_sprite_notice.js). An expression it clamps itself.
   *
   * @param {any} base
   * @param {number} factor
   * @param {number} [limit] The largest value the property takes.
   * @returns {any}
   */
  function scale(base, factor, limit = Infinity) {
    const value = base === undefined || base === null ? 1 : base;
    if (typeof value === 'number') return Math.min(limit, Math.round(value * factor * 10000) / 10000);
    if (isZoomCurve(value)) {
      const out = value.slice();
      // A step's outputs sit at 2, 4, …; an interpolate's at 4, 6, ….
      const first = value[0] === 'step' ? 2 : 4;
      for (let i = first; i < out.length; i += 2) out[i] = scale(out[i], factor, limit);
      return out;
    }
    return ['*', factor, value];
  }

  /**
   * A stored or half-typed tuning, as one whole tuning: each value clamped
   * to its field and rounded; anything missing or unreadable is the default.
   *
   * @param {any} raw
   * @returns {Record<string, number|boolean>}
   */
  function normaliseTuning(raw) {
    const source = raw && typeof raw === 'object' ? raw : {};
    /** @type {Record<string, number|boolean>} */
    const out = {};
    for (const field of FIELDS) {
      const value = source[field.name];
      if (field.kind === 'switch') {
        out[field.name] = value === true;
        continue;
      }
      const n = Number(value);
      // A zoom moves in halves, a strength or the fade in whole %.
      const rounded = field.kind === 'zoom' ? Math.round(n * 2) / 2 : Math.round(n);
      out[field.name] = value === null || value === undefined || value === '' || !Number.isFinite(n)
        ? field.initial
        : Math.min(field.max, Math.max(field.min, rounded));
    }
    return out;
  }

  /**
   * Whether two paint values are the same value.
   *
   * @param {any} a
   * @param {any} b
   * @returns {boolean}
   */
  const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

  /**
   * The paint writes that bring the map to a tuning.
   *
   * `memory` maps `"<layer id>|<property>"` to `{base, applied}`: what the
   * map drew before the tuning and what was written over it. It is updated
   * in place, and a layer that is no longer on the map is dropped from it.
   *
   * @param {Array<{id: string, type: string}>} layers The map's layers.
   * @param {(id: string, property: string) => any} read The current value.
   * @param {Readonly<Record<string, number|boolean>>} tuning
   * @param {Map<string, {base: any, applied: any}>} memory
   * @returns {Array<[string, string, any]>} `[layer id, property, value]`.
   */
  function reconcile(layers, read, tuning, memory) {
    /** @type {Array<[string, string, any]>} */
    const writes = [];
    const seen = new Set();
    for (const target of TARGETS) {
      const value = tuning[target.field];
      const initial = TUNING_DEFAULTS[target.field];
      for (const layer of layers) {
        if (!target.match.test(layer.id)) continue;
        for (const property of target.properties(layer.type)) {
          const key = `${layer.id}|${property}`;
          seen.add(key);
          const current = read(layer.id, property);
          const known = memory.get(key);
          const base = known && same(current, known.applied) ? known.base : current;
          const wanted = value === initial || value === undefined ? base : target.transform(base, value);
          if (!same(current, wanted)) writes.push([layer.id, property, wanted]);
          if (value === initial || value === undefined) memory.delete(key);
          else memory.set(key, { base, applied: wanted });
        }
      }
    }
    for (const key of [...memory.keys()]) {
      // reconcileZoom keeps its own keys.
      if (!seen.has(key) && !key.endsWith('|minzoom')) memory.delete(key);
    }
    return writes;
  }

  /**
   * Which layers each "from zoom" moves: their minzoom becomes the value.
   *
   * @type {ReadonlyArray<{field: string, match: RegExp}>}
   */
  const ZOOM_TARGETS = Object.freeze([
    Object.freeze({ field: 'terrainFrom', match: /^(?:bulletin-terrain-raster|terrain-filter-raster)$/ }),
    Object.freeze({ field: 'dangerLevelsFrom', match: /^regions-level-label$/ }),
    Object.freeze({ field: 'routeNumbersFrom', match: new RegExp(`^${ROUTE}-(?:transitions|transition-labels)$`) }),
    Object.freeze({ field: 'routeEndsFrom', match: new RegExp(`^${ROUTE}-endpoints$`) }),
    Object.freeze({ field: 'resortNamesFrom', match: /^resorts-label$/ }),
    Object.freeze({ field: 'favouriteNamesFrom', match: /^favourites-label$/ }),
  ]);

  /**
   * The zoom ranges that bring the map to a tuning's "from zoom" values,
   * kept in `memory` under `"<layer id>|minzoom"` exactly as `reconcile`
   * keeps paint: the minzoom the map drew is the base, a map change to it
   * re-bases, and a value back at its default puts the base back.
   *
   * @param {Array<{id: string, minzoom?: number, maxzoom?: number}>} layers
   * @param {Readonly<Record<string, number|boolean>>} tuning
   * @param {Map<string, {base: any, applied: any}>} memory
   * @returns {Array<[string, number, number]>} `[layer id, minzoom, maxzoom]`
   *   for `map.setLayerZoomRange`.
   */
  function reconcileZoom(layers, tuning, memory) {
    /** @type {Array<[string, number, number]>} */
    const writes = [];
    for (const target of ZOOM_TARGETS) {
      const value = tuning[target.field];
      const initial = TUNING_DEFAULTS[target.field];
      for (const layer of layers) {
        if (!target.match.test(layer.id)) continue;
        const key = `${layer.id}|minzoom`;
        const current = typeof layer.minzoom === 'number' ? layer.minzoom : 0;
        const known = memory.get(key);
        const base = known && known.applied === current ? known.base : current;
        const atDefault = value === initial || typeof value !== 'number';
        const wanted = atDefault ? base : value;
        if (wanted !== current) {
          writes.push([layer.id, wanted, typeof layer.maxzoom === 'number' ? layer.maxzoom : 24]);
        }
        if (atDefault) memory.delete(key);
        else memory.set(key, { base, applied: wanted });
      }
    }
    return writes;
  }

  /**
   * Forget what was known of a layer's property, or of all its properties:
   * the map has written it itself, so its current value is the new base.
   *
   * @param {Map<string, {base: any, applied: any}>} memory
   * @param {string} id
   * @param {string} [property]
   */
  function forget(memory, id, property) {
    if (property !== undefined) {
      memory.delete(`${id}|${property}`);
      return;
    }
    for (const key of [...memory.keys()]) if (key.startsWith(`${id}|`)) memory.delete(key);
  }

  /**
   * The layer the fade goes directly under: the lowest layer, in paint
   * order, that a strength tunes. Null when none is on the map, so nothing
   * is faded rather than everything.
   *
   * @param {string[]} order The map's layer ids, bottom first.
   * @returns {?string}
   */
  function fadeAnchor(order) {
    for (const id of order) {
      if (id === FADE_LAYER_ID) continue;
      if (TARGETS.some((target) => target.match.test(id))) return id;
    }
    return null;
  }

  /**
   * The fade's background-opacity for a tuning, 0..1.
   *
   * @param {Readonly<Record<string, number|boolean>>} tuning
   * @returns {number}
   */
  function fadeOpacity(tuning) {
    return Math.min(0.9, Math.max(0, Number(tuning.basemapFade) / 100 || 0));
  }

  self.pwaMapLayerTuningCore = Object.freeze({
    STORAGE_KEY,
    FADE_LAYER_ID,
    FADE_COLOUR,
    FIELDS,
    TUNING_DEFAULTS,
    TARGETS,
    scale,
    normaliseTuning,
    reconcile,
    forget,
    ZOOM_TARGETS,
    reconcileZoom,
    fadeAnchor,
    fadeOpacity,
  });
})();
