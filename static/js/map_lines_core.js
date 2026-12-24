/*
 * static/js/map_lines_core.js — every line on one map, at rest and selected
 * (SNOW-1731).
 *
 * The map draws every line the reader has at once: their trips' lines from
 * `/trips/lines.geojson` (Recorded, solid green, and Planned, dashed blue)
 * and their routes from the routes feed (Other, the route colour). At REST
 * a line is one flat stroke in its kind's look (route_drawing_core.js
 * `kindLineLayers` and the routes' own flat line). Only the SELECTED line,
 * the one whose sheet is open, draws its legs, slope classes, transitions,
 * lift rides and end markers: colour now says the kind, so the detail that
 * also speaks in colour is kept for the one line being read
 * (docs/decisions/every-line-is-on-the-map.md).
 *
 * This module decides what each layer shows, and touches neither the map
 * nor the DOM: map.js asks it for a filter per layer whenever the selection
 * or the data changes, and applies them.
 *
 * ## The rules
 *
 *   - A route a Planned trip was planned from (`planned: true` on the
 *     routes feed) is the trip's line, so it is not drawn at rest. It stays
 *     in the routes feed, so a `?route=` arrival or the trip route picker
 *     can still select it, and it draws when selected.
 *   - The routes' flat line and casing draw every route at rest, legs or
 *     not, apart from the selected one; the selected route draws flat only
 *     when it has no drawable legs.
 *   - The routes' detail layers draw the selected route alone, and nothing
 *     while no route is selected. The risk marks are left to their own
 *     source: every route is rated, so its sheet's profile has its bands,
 *     but map.js leaves a hidden route's marks out of the source unless it
 *     is the selected one (restCollection with the selection).
 *   - A trip's line at rest is filtered out while that trip is selected:
 *     its own `trip-route-*` layers draw it then.
 *   - SNOW-1742: a Recorded line, its casing and its lift rides draw only
 *     on their own day, and only with Conditions on and Your season
 *     ticked (`recordedDay`); Planned lines draw at rest whatever the day
 *     (docs/decisions/recorded-days-show-on-their-own-day.md).
 *
 * ## Exports (frozen `self.pwaMapLinesCore`)
 *
 *   NEVER                         — a filter no feature passes
 *   emptyCollection()             — an empty FeatureCollection
 *   tripLinesData(payload)        — the trip lines source's data
 *   hiddenAtRest(feature)         — a planned-from route
 *   restCollection(collection, selection)
 *                                 — the routes payload less hidden routes,
 *                                   the selected one kept
 *   identityMatch(selection)      — the selected route's feature test
 *   routeFilters(layers, prefix, selection)
 *                                 — `[layer id, filter]` per routes layer
 *   recordedDay({dated, enabled, date})
 *                                 — the day whose recording draws, or null
 *                                   (SNOW-1742)
 *   tripLineFilters(layers, tripUuid, day)
 *                                 — `[layer id, filter]` per trip-lines layer
 *   kindsDrawn(routes, tripLines, day)
 *                                 — which kinds have a line, for the key
 *   recordedDayFigures(tripLines, day)
 *                                 — the day's recorded length and descent,
 *                                   for the key (SNOW-1742)
 *   keepFiguresWhole(text)        — the key's line, broken only after a
 *                                   " · " (SNOW-1742)
 *   tripLineBounds(tripLines, tripUuid)
 *                                 — one trip's line's bounds, to frame it
 *   segmentDistance2(p, a, b)     — squared screen distance, point to segment
 *   lineKey(feature)              — which line a tapped feature belongs to
 *   pickLine(hits, point, project, isOpen)
 *                                 — the line a tap opens (SNOW-1735)
 *   OPEN_MARGIN_PX, TIE_PX        — pickLine's tuning constants
 *
 * ## Which line a tap opens (SNOW-1735)
 *
 * A tap's box can hold several lines where they run together. The line
 * nearest the tap, in screen px, opens. The open line (the one whose sheet
 * is up) keeps the tap unless another is more than OPEN_MARGIN_PX nearer,
 * so a tap on it where others run alongside places its point rather than
 * swapping lines. Lines within TIE_PX of the nearest tie, and the one
 * drawn on top (first in the hits) takes the tap: where two lie exactly on
 * top of each other, the one the reader sees opens.
 */

// @ts-check

(function () {
  'use strict';

  /**
   * A filter no feature passes, written so MapLibre reads it as an
   * expression. `['==', 1, 0]` is not one: a three-item comparison with no
   * array operand is the legacy filter syntax, whose key must be a string,
   * so `setFilter` raised a style error ("filter[1]: string expected,
   * number found") and the map swapped in its offline fallback style, over
   * and over, freezing the lines as drawn.
   */
  const NEVER = Object.freeze(['boolean', false]);

  /**
   * @typedef {{type?: string, geometry?: any, properties?: ?Object<string, any>}} Feature
   * @typedef {{type: string, features: Array<Feature>}} FeatureCollection
   * @typedef {{uuid?: ?string, token?: ?string}} Selection
   * @typedef {{id: string, filter?: any}} LayerDef
   */

  /**
   * An empty FeatureCollection — `setData` throws on a null.
   *
   * @returns {FeatureCollection}
   */
  function emptyCollection() {
    return { type: 'FeatureCollection', features: [] };
  }

  /**
   * The trip lines source's data: the feed's payload when it is one, else
   * an empty collection (a 403, an error body, nothing cached).
   *
   * @param {any} payload What `/trips/lines.geojson` answered.
   * @returns {FeatureCollection}
   */
  function tripLinesData(payload) {
    if (!payload || !Array.isArray(payload.features)) return emptyCollection();
    return { type: 'FeatureCollection', features: payload.features };
  }

  /**
   * Whether a routes Feature is kept off the map at rest: a route one of
   * the reader's Planned trips was planned from.
   *
   * @param {?Feature} feature
   * @returns {boolean}
   */
  function hiddenAtRest(feature) {
    return !!(feature && feature.properties && feature.properties.planned === true);
  }

  /**
   * The routes payload less the routes hidden at rest, for what is built
   * from every route drawn (the risk marks). A hidden route that is the
   * selection stays: it draws while its sheet is open, and so do its marks.
   *
   * @param {?FeatureCollection} collection
   * @param {?Selection} [selection] What the route panel has open.
   * @returns {FeatureCollection}
   */
  function restCollection(collection, selection) {
    if (!collection || !Array.isArray(collection.features)) return emptyCollection();
    const selected = selection && selection.uuid ? String(selection.uuid) : null;
    return Object.assign({}, collection, {
      features: collection.features.filter(
        (feature) => !hiddenAtRest(feature)
          || (selected !== null && String((feature.properties || {}).uuid) === selected),
      ),
    });
  }

  /**
   * The test that is true of the selected route's features: by its uuid,
   * or a pending share's token. Null for no selection, and for a selection
   * that names no route (a trip's or a tour's line, `{}`).
   *
   * @param {?Selection} selection
   * @returns {?Array<any>}
   */
  function identityMatch(selection) {
    if (selection && selection.uuid) return ['==', ['get', 'uuid'], String(selection.uuid)];
    if (selection && selection.token) return ['==', ['get', 'token'], String(selection.token)];
    return null;
  }

  /**
   * Join a layer's own filter to a test, either of which may be missing.
   *
   * @param {any} base
   * @param {Array<any>} test
   * @returns {Array<any>}
   */
  function both(base, test) {
    return base ? ['all', base, test] : test;
  }

  /**
   * The filter for each of the routes overlay's layers, for a selection.
   *
   * The flat line and casing (and an SAC halo, were one installed) draw
   * every route at rest that is not hidden and not selected, and the
   * selected one when it has no legs to draw. The risk marks keep their own
   * filter. Every other layer (legs, slope classes, transitions, end
   * markers, lift rides) draws the selected route alone, on top of its own
   * filter, or nothing with no route selected.
   *
   * @param {Array<LayerDef>} layers The routes layers as installed, each
   *   with the filter it was installed with.
   * @param {string} prefix Their id prefix (`routes`).
   * @param {?Selection} selection What the route panel has open.
   * @returns {Array<[string, any]>} `[layer id, filter]` for `setFilter`;
   *   a null filter clears it.
   */
  function routeFilters(layers, prefix, selection) {
    const match = identityMatch(selection);
    const rest = ['!=', ['get', 'planned'], true];
    const flat = match
      ? ['any', ['all', rest, ['!', match]], ['all', match, ['!', ['has', 'legs']]]]
      : rest;
    const flatIds = [prefix + '-line', prefix + '-line-casing', prefix + '-line-halo'];
    /** @type {Array<[string, any]>} */
    const out = [];
    for (const layer of layers || []) {
      if (flatIds.includes(layer.id)) {
        out.push([layer.id, flat]);
      } else if (layer.id === prefix + '-risk') {
        out.push([layer.id, layer.filter || null]);
      } else {
        out.push([layer.id, match ? both(layer.filter, match) : NEVER]);
      }
    }
    return out;
  }

  /**
   * The day whose recordings the map draws (SNOW-1742): the date row's day,
   * while Conditions is on and the Your season row is ticked; null
   * otherwise, and while no day is known.
   *
   * @param {{dated: boolean, enabled: boolean, date: ?string}} state
   *   `dated` is Conditions on (or the map has no modes); `enabled` the
   *   row's tick; `date` the date row's ISO day.
   * @returns {?string}
   */
  function recordedDay(state) {
    if (!state || !state.dated || !state.enabled) return null;
    return typeof state.date === 'string' && state.date ? state.date : null;
  }

  /**
   * Whether a trip-lines layer draws a recorded day's line: the recorded
   * line, its casing, or its lift rides. Told by the layer's id suffix,
   * as `kindLineLayers` names them.
   *
   * @param {string} id
   * @returns {boolean}
   */
  function isRecordedLayer(id) {
    return /-(recorded|recorded-casing|lift)$/.test(String(id));
  }

  /**
   * The filter for each trip-lines layer: its own, less the selected trip,
   * whose own layers draw it while its sheet is open.
   *
   * SNOW-1742: the recorded line, its casing and its lift rides draw only
   * the features of `day`, and nothing when `day` is null; the planned
   * line and its casing keep their own filter. Each call replaces the
   * filter, so a day change leaves nothing of the last day behind.
   *
   * @param {Array<LayerDef>} layers The trip-lines layers as installed.
   * @param {?string} tripUuid The selected trip's uuid, or null.
   * @param {?string} [day] The day whose recordings draw (`recordedDay`).
   * @returns {Array<[string, any]>}
   */
  function tripLineFilters(layers, tripUuid, day) {
    /** @type {Array<[string, any]>} */
    const out = [];
    for (const layer of layers || []) {
      let filter = layer.filter || null;
      if (isRecordedLayer(layer.id)) {
        if (!day) {
          out.push([layer.id, NEVER]);
          continue;
        }
        filter = both(filter, ['==', ['get', 'date'], String(day)]);
      }
      out.push([
        layer.id,
        tripUuid ? both(filter, ['!=', ['get', 'trip_uuid'], String(tripUuid)]) : filter,
      ]);
    }
    return out;
  }

  /**
   * Which kinds have a line on the map at rest, for the key: Planned and
   * Recorded from the trip lines, Other from every route not hidden (a
   * pending share included).
   *
   * SNOW-1742: Recorded counts only the lines of `day`, the one day whose
   * recordings draw; none when it is null.
   *
   * @param {?FeatureCollection} routes The routes payload.
   * @param {?FeatureCollection} tripLines The trip lines payload.
   * @param {?string} [day] The day whose recordings draw (`recordedDay`).
   * @returns {{planned: boolean, recorded: boolean, other: boolean}}
   */
  function kindsDrawn(routes, tripLines, day) {
    const trips = (tripLines && tripLines.features) || [];
    /** @param {string} kind */
    const has = (kind) => trips.some((f) => !!(f && f.properties && f.properties.kind === kind
      && (kind !== 'recorded' || (!!day && f.properties.date === day))));
    return {
      planned: has('planned'),
      recorded: has('recorded'),
      other: restCollection(routes).features.length > 0,
    };
  }

  /**
   * The figures the key gives a recorded day (SNOW-1742): its length and
   * descent, summed over the day's recorded lines (not their lift rides).
   * An unknown descent on any of them leaves the day's descent unknown.
   *
   * @param {?FeatureCollection} tripLines The trip lines payload.
   * @param {?string} day The day whose recordings draw (`recordedDay`).
   * @returns {?{date: string, distance_m: number, descent_m: ?number}}
   *   Null when the day has no recording, or no day draws.
   */
  function recordedDayFigures(tripLines, day) {
    if (!day || !tripLines || !Array.isArray(tripLines.features)) return null;
    let found = false;
    let distance = 0;
    /** @type {?number} */
    let descent = 0;
    for (const feature of tripLines.features) {
      const props = (feature && feature.properties) || {};
      if (props.kind !== 'recorded' || props.role !== 'line' || props.date !== day) continue;
      found = true;
      distance += Number(props.distance_m) || 0;
      const drop = props.descent_m;
      descent = descent === null || typeof drop !== 'number' || !Number.isFinite(drop)
        ? null
        : descent + drop;
    }
    return found ? { date: day, distance_m: distance, descent_m: descent } : null;
  }

  // The key's figure separator, and the space that keeps a figure whole.
  const FIGURE_SEPARATOR = ' · ';
  const NO_BREAK_SPACE = '\u00a0';

  /**
   * Keep each " · "-separated figure of the key's Your season line on one
   * line (SNOW-1742): the spaces inside a figure become no-break spaces,
   * and so does the one before each "·", so a narrow screen breaks the
   * line only after a separator. A line with no separator (a translation
   * that drops it) is returned as it is. The template filter
   * `keep_figures_whole` (apps/public/templatetags/components.py) is its
   * twin, for the key's previews.
   *
   * @param {string} text The line, such as "Your season · Sun 21 Dec · 22.8 km".
   * @returns {string}
   */
  function keepFiguresWhole(text) {
    const line = String(text || '');
    if (!line.includes(FIGURE_SEPARATOR)) return line;
    return line
      .split(FIGURE_SEPARATOR)
      .map((part) => part.replace(/ /g, NO_BREAK_SPACE))
      .join(`${NO_BREAK_SPACE}· `);
  }

  /**
   * The bounds of one trip's line at rest, every Feature of it (its line
   * and its lift rides), for framing it when its sheet cannot be read.
   *
   * @param {?FeatureCollection} tripLines The trip lines payload.
   * @param {?string} tripUuid The trip's uuid.
   * @returns {?Array<number>} `[west, south, east, north]`, or null when
   *   the payload holds no point of that trip.
   */
  function tripLineBounds(tripLines, tripUuid) {
    if (!tripUuid || !tripLines || !Array.isArray(tripLines.features)) return null;
    let west = Infinity;
    let south = Infinity;
    let east = -Infinity;
    let north = -Infinity;
    /** @param {any} node */
    const visit = (node) => {
      if (!Array.isArray(node)) return;
      if (typeof node[0] === 'number' && typeof node[1] === 'number') {
        west = Math.min(west, node[0]);
        east = Math.max(east, node[0]);
        south = Math.min(south, node[1]);
        north = Math.max(north, node[1]);
        return;
      }
      node.forEach(visit);
    };
    for (const feature of tripLines.features) {
      const props = (feature && feature.properties) || {};
      if (String(props.trip_uuid) !== String(tripUuid)) continue;
      visit(feature.geometry && feature.geometry.coordinates);
    }
    return Number.isFinite(west) ? [west, south, east, north] : null;
  }

  /**
   * The squared distance, px, from a point to a segment.
   *
   * Moved here from ski_tours_core.js (SNOW-1735): the SAC tours' nearest
   * line and every other line's tap measure the same way.
   *
   * @param {{x: number, y: number}} p
   * @param {{x: number, y: number}} a
   * @param {{x: number, y: number}} b
   * @returns {number}
   */
  function segmentDistance2(p, a, b) {
    const dx = b.x - a.x;
    const dy = b.y - a.y;
    const length2 = dx * dx + dy * dy;
    const t = length2 ? Math.max(0, Math.min(1, ((p.x - a.x) * dx + (p.y - a.y) * dy) / length2)) : 0;
    const x = a.x + t * dx - p.x;
    const y = a.y + t * dy - p.y;
    return x * x + y * y;
  }

  /** The open line keeps a tap unless another is more than this nearer, px. */
  const OPEN_MARGIN_PX = 4;

  /** Lines this near the nearest one tie, and the one drawn on top wins, px. */
  const TIE_PX = 2;

  /**
   * @typedef {Feature & {layer?: ?{id?: string}}} TapHit
   */

  /**
   * Which line a tapped feature belongs to, so the pieces one line is
   * drawn in (tiles, legs, slope classes, lift rides) count once.
   *
   * The open trip's and the open tour's layers draw one line each and
   * carry no uuid, so they are told by their layer. A trip's line at rest
   * carries the trip's uuid; a route its uuid, or a pending share's token.
   *
   * @param {?TapHit} feature
   * @returns {?string} The line's key, or null for a feature naming none.
   */
  function lineKey(feature) {
    if (!feature) return null;
    const layerId = (feature.layer && feature.layer.id) || '';
    if (layerId.startsWith('trip-route-')) return 'trip-route';
    if (layerId.startsWith('ski-tour-route-')) return 'tour-route';
    const props = feature.properties || {};
    if (props.trip_uuid) return 'trip:' + String(props.trip_uuid);
    if (props.uuid) return 'route:' + String(props.uuid);
    if (props.token) return 'token:' + String(props.token);
    return null;
  }

  /**
   * The screen distance, px, from a point to the nearest part of a
   * feature's line, every part of a MultiLineString measured.
   *
   * @param {?TapHit} feature
   * @param {{x: number, y: number}} point
   * @param {(point: Array<number>) => {x: number, y: number}} project
   * @returns {number} Infinity for a feature with no line to measure.
   */
  function lineDistance(feature, point, project) {
    const g = feature && feature.geometry;
    if (!g || !Array.isArray(g.coordinates)) return Infinity;
    const parts = g.type === 'MultiLineString' ? g.coordinates
      : g.type === 'LineString' ? [g.coordinates] : [];
    let best = Infinity;
    for (const part of parts) {
      if (!Array.isArray(part) || !part.length) continue;
      const pts = part.map(project);
      for (let i = 0; i < pts.length; i++) {
        const d = segmentDistance2(point, pts[i], pts[Math.min(i + 1, pts.length - 1)]);
        if (d < best) best = d;
      }
    }
    return Math.sqrt(best);
  }

  /**
   * The line a tap opens, from what the tap's box hit (SNOW-1735).
   *
   * Queued routes are passed through: they are drawn, not opened. The
   * pieces of one line count once. One line is the answer without any
   * measuring. Otherwise each line's screen distance from the tap is
   * measured: the open line wins unless another is more than
   * OPEN_MARGIN_PX nearer; with no open line hit, the nearest wins, and
   * lines within TIE_PX of it go to the one drawn on top.
   *
   * @param {Array<TapHit>} hits The line features the tap's box hit,
   *   topmost first (MapLibre's own order).
   * @param {{x: number, y: number}} point The tap, screen px.
   * @param {(point: Array<number>) => {x: number, y: number}} project A
   *   coordinate to screen px.
   * @param {(hit: TapHit) => boolean} isOpen Whether a feature belongs
   *   to the open line.
   * @returns {?TapHit} The winning line's topmost feature, or null.
   */
  function pickLine(hits, point, project, isOpen) {
    /** @type {Map<string, {first: TapHit, features: Array<TapHit>, open: boolean}>} */
    const lines = new Map();
    let anon = 0;
    for (const feature of hits || []) {
      if (!feature || (feature.properties && feature.properties.queued)) continue;
      const key = lineKey(feature) || 'anon:' + String(anon++);
      let line = lines.get(key);
      if (!line) {
        line = { first: feature, features: [], open: false };
        lines.set(key, line);
      }
      line.features.push(feature);
      if (!line.open && isOpen(feature)) line.open = true;
    }
    const all = Array.from(lines.values());
    if (!all.length) return null;
    if (all.length === 1) return all[0].first;

    const measured = all.map((line) => ({
      line: line,
      d: Math.min(...line.features.map((f) => lineDistance(f, point, project))),
    }));
    const nearestD = Math.min(...measured.map((m) => m.d));
    if (!Number.isFinite(nearestD)) {
      const open = all.find((line) => line.open);
      return (open || all[0]).first;
    }
    const open = measured.find((m) => m.line.open);
    if (open && !(nearestD < open.d - OPEN_MARGIN_PX)) return open.line.first;
    const winner = measured.find((m) => m.d <= nearestD + TIE_PX);
    return winner ? winner.line.first : all[0].first;
  }

  self.pwaMapLinesCore = Object.freeze({
    NEVER: NEVER,
    emptyCollection: emptyCollection,
    tripLinesData: tripLinesData,
    hiddenAtRest: hiddenAtRest,
    restCollection: restCollection,
    identityMatch: identityMatch,
    routeFilters: routeFilters,
    recordedDay: recordedDay,
    tripLineFilters: tripLineFilters,
    kindsDrawn: kindsDrawn,
    recordedDayFigures: recordedDayFigures,
    keepFiguresWhole: keepFiguresWhole,
    tripLineBounds: tripLineBounds,
    segmentDistance2: segmentDistance2,
    OPEN_MARGIN_PX: OPEN_MARGIN_PX,
    TIE_PX: TIE_PX,
    lineKey: lineKey,
    pickLine: pickLine,
  });
})();
