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
 * A TUNING is one value per FIELDS entry: an opacity from 0 to 100 % (null
 * is the map as drawn, and the panel shows the map's own level), the route
 * width in % of as drawn, the base map's fade in % (0 is none), a "from
 * zoom" per mark and one switch that smooths the terrain cells.
 * `normaliseTuning` clamps anything read back from storage to that shape.
 *
 * AN OPACITY IS ABSOLUTE (Hugo, 29 Nov 2026: "I want opacity to go from 0
 * to 100 so I can tune elements in and out"). `setLevel` brings each
 * output of a zoom curve to the level, so 40 % reads 40 % at every zoom,
 * and scales any per-feature `case` inside it so its strongest output is
 * the level: a selected region still reads over its neighbours.
 *
 * THE TUNING IS APPLIED TO WHAT THE MAP DREW; IT DOES NOT REPLACE IT. The
 * map keeps setting these paint properties itself (the Bulletin opacity step repaints
 * the danger fill and problem terrain, a route opened on the rail dims the
 * others, a basemap swap reinstalls every layer). So `reconcile` remembers,
 * per layer and property, the value the map last drew (the base) and the
 * value it wrote over it. A current value that is not what it wrote means
 * the map has moved it: that becomes the new base, and the tuning is
 * applied to it. A value back at its default restores the base and is
 * forgotten. Equality alone cannot see a map write that lands on the very
 * value written over it (a Bulletin step of 25 % under a 25 % opacity
 * both make 0.25), so map_layer_tuning.js also `forget`s a property the
 * map writes itself, and every property of a layer the map adds.
 * See docs/decisions/staff-overlay-tuning-scales-the-map-paint.md.
 *
 * A zoom `interpolate` or `step` must stay the outermost expression, so a
 * level or a scale goes inside each of its outputs (route_drawing_core.js's
 * `selectedOpacity` does the same).
 *
 * A "FROM ZOOM" is the zoom a mark first shows at: the layer's minzoom,
 * moved by `reconcileZoom` with the same base-keeping as the paint. The
 * zoom control's own gates follow through `gateZooms`.
 *
 * THE BASE MAP FADE is a white background layer (FADE_LAYER_ID) laid
 * directly under the lowest overlay this panel tunes (`fadeAnchor`), so it
 * washes out the base map, its relief and its labels and nothing above.
 */
(function mapLayerTuningCoreInit() {
  'use strict';

  /** Where map_layer_tuning.js keeps the tuning on this device. */
  // v2: the opacities became absolute (they were % of as drawn, to 300).
  const STORAGE_KEY = 'snowdesk.map.layerTuning.v2';

  /** The background layer that fades the base map. */
  const FADE_LAYER_ID = 'staff-layer-tuning-fade';

  /** The fade's colour: a white wash, as print reads best. */
  const FADE_COLOUR = '#ffffff';

  /**
   * The panel's values: `kind` is an opacity (absolute %), a strength (%
   * of as drawn), the fade (%), a zoom or a switch; `min`/`max` bound the slider and `normaliseTuning`.
   */
  const FIELDS = Object.freeze([
    Object.freeze({ name: 'basemapFade', kind: 'fade', min: 0, max: 90, initial: 0 }),
    // An opacity is absolute, 0..100 %; null is the map as drawn, and the
    // panel then shows the map's own value (`drawnLevel`).
    ...['problemTerrain', 'steepTerrain', 'dangerFill', 'regionLines', 'routeLine', 'routeCasing', 'routeHalo']
      .map((name) => Object.freeze({ name, kind: 'opacity', min: 0, max: 100, initial: null })),
    Object.freeze({ name: 'routeWidth', kind: 'strength', min: 50, max: 300, initial: 100 }),
    ...['pins', 'labels'].map((name) => Object.freeze({ name, kind: 'opacity', min: 0, max: 100, initial: null })),
    Object.freeze({ name: 'smoothTerrain', kind: 'switch', min: 0, max: 1, initial: false }),
    // The zoom each mark first shows at (a layer's minzoom), in half zooms;
    // `initial` is the zoom map.js draws it from. The terrain cannot come in
    // before z11: its tiles start at z12 (terrain_filter_core MIN_ZOOM), and
    // 256 px tiles are asked for from z11.
    //
    // The first five are the zoom control's own gates (window.pwaZoomGates,
    // map.js): `gates` names the keys whose zoom follows the slider, so the
    // scale and the map's own rules (the region tap, the danger fill's
    // drop-out under problem terrain) move with the layers. The terrain is
    // only loaded from z11, so its slider can only move it later. Every
    // other zoom reaches the map's own minimum (z4), for staff to see where
    // each mark stops being readable (Hugo, 2 Dec 2026): the rest zones
    // clip each load to Switzerland, the tours' overview already holds
    // every tour, and the rest are minzooms over data already loaded.
    Object.freeze({
      name: 'terrainFrom', kind: 'zoom', min: 11, max: 16, initial: 11,
      gates: Object.freeze(['terrain_filter', 'problem_terrain']),
    }),
    Object.freeze({
      name: 'routeSlopesFrom', kind: 'zoom', min: 4, max: 16, initial: 14,
      gates: Object.freeze(['route_slopes']),
    }),
    Object.freeze({
      name: 'restZonesFrom', kind: 'zoom', min: 4, max: 16, initial: 10,
      gates: Object.freeze(['rest_zones']),
    }),
    Object.freeze({
      name: 'skiToursFrom', kind: 'zoom', min: 4, max: 16, initial: 9,
      gates: Object.freeze(['ski_routes']),
    }),
    Object.freeze({
      // An upper bound: a tap selects a region up to this zoom.
      name: 'regionSelectUpTo', kind: 'zoom', min: 4, max: 16, initial: 10,
      gates: Object.freeze(['region_select']),
    }),
    Object.freeze({ name: 'dangerLevelsFrom', kind: 'zoom', min: 4, max: 16, initial: 10 }),
    Object.freeze({ name: 'routeNumbersFrom', kind: 'zoom', min: 4, max: 16, initial: 11 }),
    Object.freeze({ name: 'routeEndsFrom', kind: 'zoom', min: 4, max: 16, initial: 10 }),
    Object.freeze({ name: 'resortNamesFrom', kind: 'zoom', min: 4, max: 16, initial: 10 }),
    Object.freeze({ name: 'favouriteNamesFrom', kind: 'zoom', min: 4, max: 16, initial: 8 }),
    // SNOW-1616: the place review's dots and leader lines (?edit=places),
    // drawn from z9 by map_edit_places.js. Its row renders on that page only.
    Object.freeze({ name: 'editPlacesFrom', kind: 'zoom', min: 4, max: 16, initial: 9 }),
  ]);

  /** @type {Readonly<Record<string, number|boolean|null>>} */
  const TUNING_DEFAULTS = Object.freeze(
    Object.fromEntries(FIELDS.map((field) => [field.name, field.initial])),
  );

  /** The opacity paint properties an opacity field sets, by layer type. */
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
  const ROUTE_LIFT = new RegExp(`^${ROUTE}-(?:lift|lift-pylons|lift-stations)$`);

  /** @typedef {Readonly<Record<string, number|boolean|null>>} Tuning */

  /**
   * An opacity field's value as a 0..1 level, or null for as drawn.
   *
   * @param {any} value
   * @returns {?number}
   */
  const levelOf = (value) => (typeof value === 'number' ? value / 100 : null);

  /**
   * An opacity field's level as a share of the map's dimming: null for as
   * drawn, else the level times `dimmed` (1 when nothing is dimmed).
   *
   * @param {any} value
   * @param {number} dimmed
   * @returns {?number}
   */
  const dimmedLevel = (value, dimmed) => {
    const target = levelOf(value);
    return target === null ? null : Math.round(target * dimmed * 10000) / 10000;
  };

  /** @type {(type: string) => string[]} */
  const opacityPaint = (type) => OPACITY_PAINT[/** @type {keyof typeof OPACITY_PAINT} */ (type)] || [];

  /**
   * What each value tunes: the layers it matches by id, the paint
   * properties it writes on each and how it changes the map's own value.
   *
   * `also` names further fields the transform reads. `opacity` marks the
   * target whose layers `drawnLevel` reads the field's value from. `dims`
   * marks a route's opacities, which the map dims to SELECTION_FADE while
   * another route is open (route_drawing_core.selectionPaint): `reconcile`
   * hands their transform the share of its undimmed level the map is
   * drawing, so an absolute level keeps that dimming.
   *
   * @type {ReadonlyArray<{field: string, also?: ReadonlyArray<string>, opacity?: boolean, dims?: boolean, match: RegExp, properties: (type: string) => string[], transform: (base: any, value: any, tuning: Tuning, dimmed: number) => any}>}
   */
  const TARGETS = Object.freeze(/** @type {any[]} */ ([
    ['problemTerrain', /^bulletin-terrain-raster$/],
    ['steepTerrain', /^terrain-filter-raster$/],
    ['dangerFill', /^regions-(?:fill|subgrade)$/],
    [
      'regionLines',
      /^(?:regions-(?:edge|line|line-unsupported|line-selected)|sub-regions-line|major-regions-line|bulletin-groupings-line)$/,
    ],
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
    opacity: true,
    match: /** @type {RegExp} */ (match),
    properties: opacityPaint,
    transform: (/** @type {any} */ base, /** @type {any} */ value) => setLevel(base, levelOf(value)),
  }))).concat([
    Object.freeze({
      // A leg's core gives way to the slope classes through a zoom `step`
      // at ROUTE_SLOPE_MINZOOM (route_drawing_core.legCoreOpacity), not a
      // minzoom, so "Route slope angle" moves that step's threshold too.
      field: 'routeLine',
      also: Object.freeze(['routeSlopesFrom']),
      opacity: true,
      dims: true,
      match: ROUTE_LINE,
      properties: opacityPaint,
      transform: (/** @type {any} */ base, /** @type {any} */ value, /** @type {Tuning} */ tuning, /** @type {number} */ dimmed) => setLevel(
        retarget(base, TUNING_DEFAULTS.routeSlopesFrom, tuning.routeSlopesFrom),
        dimmedLevel(value, dimmed),
      ),
    }),
    // "Route line" fades the whole route (Hugo, 29 Nov 2026: at 0 the grey
    // casing stayed). The casing, the halo and the lifts are held to the
    // line's level as a share of their own: their own value, or as drawn.
    ...[['routeCasing', ROUTE_CASING], ['routeHalo', ROUTE_HALO]].map(([field, match]) => Object.freeze({
      field: /** @type {string} */ (field),
      also: Object.freeze(['routeLine']),
      opacity: true,
      dims: true,
      match: /** @type {RegExp} */ (match),
      properties: opacityPaint,
      transform: (/** @type {any} */ base, /** @type {any} */ value, /** @type {Tuning} */ tuning, /** @type {number} */ dimmed) => scale(
        setLevel(base, dimmedLevel(value, dimmed)),
        levelOf(tuning.routeLine) ?? 1,
        1,
      ),
    })),
    Object.freeze({
      field: 'routeLine',
      match: ROUTE_LIFT,
      properties: opacityPaint,
      transform: (/** @type {any} */ base, /** @type {any} */ value) => scale(base, levelOf(value) ?? 1, 1),
    }),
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
   * MapLibre's default, 1, for every property scaled here.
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
    if (factor === 1) return base;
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
   * How strong a paint value reads, 0..1: a number as it is, unset as 1, a
   * zoom curve at `zoom` (an interpolate taken linearly between its stops),
   * a `case` or `match` at its strongest output, a product multiplied out.
   * With no zoom, a zoom curve is read at its strongest output.
   *
   * @param {any} value
   * @param {number} [zoom]
   * @returns {number}
   */
  function level(value, zoom) {
    if (value === undefined || value === null) return 1;
    if (typeof value === 'number') return value;
    if (!Array.isArray(value)) return 1;
    if (isZoomCurve(value)) {
      const first = value[0] === 'step' ? 2 : 4;
      if (typeof zoom !== 'number') {
        let peak = 0;
        for (let i = first; i < value.length; i += 2) peak = Math.max(peak, level(value[i]));
        return peak;
      }
      if (value[0] === 'step') {
        let out = value[2];
        for (let i = 3; i < value.length; i += 2) if (zoom >= value[i]) out = value[i + 1];
        return level(out);
      }
      if (zoom <= value[3]) return level(value[4]);
      for (let i = 5; i < value.length; i += 2) {
        if (zoom <= value[i]) {
          const t = (zoom - value[i - 2]) / (value[i] - value[i - 2]);
          return level(value[i - 1]) + t * (level(value[i + 1]) - level(value[i - 1]));
        }
      }
      return level(value[value.length - 1]);
    }
    if (value[0] === '*') return value.slice(1).reduce((n, part) => n * level(part, zoom), 1);
    /** @type {any[]} */
    let outputs = [];
    if (value[0] === 'case') outputs = value.filter((_part, i) => i > 0 && (i % 2 === 0 || i === value.length - 1));
    else if (value[0] === 'match') outputs = value.filter((_part, i) => i > 2 && (i % 2 === 1 || i === value.length - 1));
    else return 1;
    return outputs.reduce((peak, part) => Math.max(peak, level(part, zoom)), 0);
  }

  /**
   * A paint value brought to an absolute level, 0..1: a zoom curve has each
   * of its outputs brought there, so the level holds at every zoom; any
   * other value is scaled so its strongest output is the level, which keeps
   * the map's own steps within it (a selected region over its neighbours, a
   * route opened on the rail over the rest). A value the map draws at 0
   * stays at 0: that is the map's choice (a layer switched off, a region
   * whose slopes are painted), not the panel's. Null leaves it as drawn.
   *
   * @param {any} base
   * @param {?number} target
   * @returns {any}
   */
  function setLevel(base, target) {
    if (target === null) return base;
    if (isZoomCurve(base)) {
      const out = base.slice();
      const first = base[0] === 'step' ? 2 : 4;
      for (let i = first; i < out.length; i += 2) out[i] = setLevel(out[i], target);
      return out;
    }
    const peak = level(base);
    if (!(peak > 0)) return base;
    return scale(base, target / peak, 1);
  }

  /**
   * A zoom `step` with its threshold at `from` moved to `to`; anything else
   * as it is. Its other thresholds stay put, so a move past one is held
   * just short of it.
   *
   * @param {any} value
   * @param {any} from
   * @param {any} to
   * @returns {any}
   */
  function retarget(value, from, to) {
    if (typeof to !== 'number' || to === from || !isZoomCurve(value) || value[0] !== 'step') return value;
    const out = value.slice();
    for (let i = 3; i < out.length; i += 2) {
      if (out[i] !== from) continue;
      const below = i > 3 ? out[i - 2] : -Infinity;
      const above = i + 2 < out.length ? out[i + 2] : Infinity;
      out[i] = Math.min(above - 0.01, Math.max(below + 0.01, to));
    }
    return out;
  }

  /**
   * A stored or half-typed tuning, as one whole tuning: each value clamped
   * to its field and rounded; anything missing or unreadable is the default.
   *
   * @param {any} raw
   * @returns {Record<string, number|boolean|null>}
   */
  function normaliseTuning(raw) {
    const source = raw && typeof raw === 'object' ? raw : {};
    /** @type {Record<string, number|boolean|null>} */
    const out = {};
    for (const field of FIELDS) {
      const value = source[field.name];
      if (field.kind === 'switch') {
        out[field.name] = value === true;
        continue;
      }
      const n = Number(value);
      if (field.kind === 'opacity' && (value === null || value === undefined || value === '' || !Number.isFinite(n))) {
        out[field.name] = null;
        continue;
      }
      // A zoom moves in halves, anything else in whole %.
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
   * @param {Readonly<Record<string, number|boolean|null>>} tuning
   * @param {Map<string, {base: any, applied: any}>} memory
   * @returns {Array<[string, string, any]>} `[layer id, property, value]`.
   */
  function reconcile(layers, read, tuning, memory) {
    /** @type {Array<[string, string, any]>} */
    const writes = [];
    const seen = new Set();
    for (const target of TARGETS) {
      const value = tuning[target.field];
      const atDefault = [target.field, ...(target.also || [])].every(
        (name) => tuning[name] === undefined || tuning[name] === TUNING_DEFAULTS[name],
      );
      for (const layer of layers) {
        if (!target.match.test(layer.id)) continue;
        for (const property of target.properties(layer.type)) {
          const key = `${layer.id}|${property}`;
          seen.add(key);
          const current = read(layer.id, property);
          const known = memory.get(key);
          const base = known && same(current, known.applied) ? known.base : current;
          let dimmed = 1;
          if (target.dims) {
            // The strongest this property has been drawn, kept through the
            // map's own writes (`forget` drops only the property's own key):
            // a route drawn under it now is dimmed by the map.
            const peakKey = `${key}|peak`;
            seen.add(peakKey);
            const drawnNow = level(base);
            const peak = Math.max(drawnNow, Number((memory.get(peakKey) || {}).base) || 0);
            memory.set(peakKey, { base: peak, applied: null });
            dimmed = peak > 0 ? drawnNow / peak : 1;
          }
          const wanted = atDefault
            ? base
            : target.transform(base, value === undefined ? TUNING_DEFAULTS[target.field] : value, tuning, dimmed);
          if (!same(current, wanted)) writes.push([layer.id, property, wanted]);
          if (atDefault) memory.delete(key);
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
   * Which layers each "from zoom" moves. Each layer's minzoom moves by the
   * slider's distance from its default, so a group whose layers start at
   * different zooms (the SAC tours from z9, their names from z10) keeps its
   * steps.
   *
   * @type {ReadonlyArray<{field: string, match: RegExp}>}
   */
  const ZOOM_TARGETS = Object.freeze([
    Object.freeze({ field: 'terrainFrom', match: /^(?:bulletin-terrain-raster|terrain-filter-raster)$/ }),
    Object.freeze({ field: 'routeSlopesFrom', match: new RegExp(`^${ROUTE}-(?:slope-line|slope-unknown)$`) }),
    Object.freeze({ field: 'restZonesFrom', match: /^rest-zones-(?:fill|line)$/ }),
    Object.freeze({ field: 'skiToursFrom', match: /^ski-tours-(?:line|line-down|summit|summit-label)$/ }),
    Object.freeze({ field: 'dangerLevelsFrom', match: /^regions-level-label$/ }),
    Object.freeze({ field: 'routeNumbersFrom', match: new RegExp(`^${ROUTE}-(?:transitions|transition-labels)$`) }),
    Object.freeze({ field: 'routeEndsFrom', match: new RegExp(`^${ROUTE}-endpoints$`) }),
    Object.freeze({ field: 'resortNamesFrom', match: /^resorts-label$/ }),
    Object.freeze({ field: 'favouriteNamesFrom', match: /^favourites-label$/ }),
    Object.freeze({ field: 'editPlacesFrom', match: /^edit_places_(?:dots|leaders|resorts)$/ }),
  ]);

  /**
   * The zoom ranges that bring the map to a tuning's "from zoom" values,
   * kept in `memory` under `"<layer id>|minzoom"` exactly as `reconcile`
   * keeps paint: the minzoom the map drew is the base, a map change to it
   * re-bases, and a value back at its default puts the base back.
   *
   * @param {Array<{id: string, minzoom?: number, maxzoom?: number}>} layers
   * @param {Readonly<Record<string, number|boolean|null>>} tuning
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
        const wanted = atDefault
          ? base
          : Math.max(0, Math.min(24, base + /** @type {number} */ (value) - /** @type {number} */ (initial)));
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
   * The zoom control's gates as the tuning moves them, for
   * window.pwaZoomGates.tune: a key at its default is null, which puts the
   * map's own zoom back.
   *
   * @param {Readonly<Record<string, number|boolean|null>>} tuning
   * @returns {Record<string, ?number>}
   */
  function gateZooms(tuning) {
    /** @type {Record<string, ?number>} */
    const out = {};
    for (const field of FIELDS) {
      const gates = /** @type {any} */ (field).gates;
      if (!gates) continue;
      const value = tuning[field.name];
      const zoom = typeof value === 'number' && value !== field.initial ? value : null;
      for (const key of gates) out[key] = zoom;
    }
    return out;
  }

  /**
   * The level, in whole %, the map draws an opacity field's layers at, at
   * `zoom`: what the panel shows for a field left as drawn. Read from the
   * first of its layers on the map, from the value the map drew rather than
   * one the tuning wrote. Null when none of its layers is on the map.
   *
   * @param {string} field
   * @param {Array<{id: string, type: string}>} layers The map's layers.
   * @param {(id: string, property: string) => any} read The current value.
   * @param {number} zoom
   * @param {Map<string, {base: any, applied: any}>} memory
   * @returns {?number}
   */
  function drawnLevel(field, layers, read, zoom, memory) {
    for (const target of TARGETS) {
      if (target.field !== field || !target.opacity) continue;
      for (const layer of layers) {
        if (!target.match.test(layer.id)) continue;
        const property = target.properties(layer.type)[0];
        if (!property) continue;
        const current = read(layer.id, property);
        const known = memory.get(`${layer.id}|${property}`);
        const base = known && same(current, known.applied) ? known.base : current;
        return Math.round(Math.min(1, Math.max(0, level(base, zoom))) * 100);
      }
    }
    return null;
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
   * order, that the panel tunes. Null when none is on the map, so nothing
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
   * @param {Readonly<Record<string, number|boolean|null>>} tuning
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
    level,
    setLevel,
    drawnLevel,
    normaliseTuning,
    reconcile,
    forget,
    ZOOM_TARGETS,
    reconcileZoom,
    retarget,
    gateZooms,
    fadeAnchor,
    fadeOpacity,
  });
})();
