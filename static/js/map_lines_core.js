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
 *   tripLineFilters(layers, tripUuid)
 *                                 — `[layer id, filter]` per trip-lines layer
 *   kindsDrawn(routes, tripLines) — which kinds have a line, for the key
 *   tripLineBounds(tripLines, tripUuid)
 *                                 — one trip's line's bounds, to frame it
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
   * The filter for each trip-lines layer: its own, less the selected trip,
   * whose own layers draw it while its sheet is open.
   *
   * @param {Array<LayerDef>} layers The trip-lines layers as installed.
   * @param {?string} tripUuid The selected trip's uuid, or null.
   * @returns {Array<[string, any]>}
   */
  function tripLineFilters(layers, tripUuid) {
    /** @type {Array<[string, any]>} */
    const out = [];
    for (const layer of layers || []) {
      out.push([
        layer.id,
        tripUuid
          ? both(layer.filter, ['!=', ['get', 'trip_uuid'], String(tripUuid)])
          : layer.filter || null,
      ]);
    }
    return out;
  }

  /**
   * Which kinds have a line on the map at rest, for the key: Planned and
   * Recorded from the trip lines, Other from every route not hidden (a
   * pending share included).
   *
   * @param {?FeatureCollection} routes The routes payload.
   * @param {?FeatureCollection} tripLines The trip lines payload.
   * @returns {{planned: boolean, recorded: boolean, other: boolean}}
   */
  function kindsDrawn(routes, tripLines) {
    const trips = (tripLines && tripLines.features) || [];
    /** @param {string} kind */
    const has = (kind) => trips.some((f) => !!(f && f.properties && f.properties.kind === kind));
    return {
      planned: has('planned'),
      recorded: has('recorded'),
      other: restCollection(routes).features.length > 0,
    };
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

  self.pwaMapLinesCore = Object.freeze({
    NEVER: NEVER,
    emptyCollection: emptyCollection,
    tripLinesData: tripLinesData,
    hiddenAtRest: hiddenAtRest,
    restCollection: restCollection,
    identityMatch: identityMatch,
    routeFilters: routeFilters,
    tripLineFilters: tripLineFilters,
    kindsDrawn: kindsDrawn,
    tripLineBounds: tripLineBounds,
  });
})();
