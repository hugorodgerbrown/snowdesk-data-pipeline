/*
 * static/js/explorer_core.js — the GPX Explorer's arithmetic and glue
 * (SNOW-1540, SNOW-1545).
 *
 * gpx.snowdesk.info draws one uploaded track on Snowdesk's basemap, with its
 * profile under it. Everything here is reused from the trip page rather than
 * written again: the route is drawn by `route_drawing_core.js` and
 * `route_legs_core.js`, the profile by `route_profile.js`, the cursor is
 * `route_cursor_core.js`'s and its place on the line
 * `route_cursor_map_core.js`'s. This module holds only what the explorer
 * adds to them, as pure functions or DOM wiring jsdom can observe, so it is
 * tested in tests/js/test_explorer_core.js. `explorer.js` owns MapLibre
 * and htmx and calls in here.
 *
 * ## Leg colours at every zoom
 *
 * The shared drawing turns a route's leg cores transparent from
 * ROUTE_SLOPE_MINZOOM (z14), and draws its slope classes there instead —
 * but only for a feature whose `sampled` property is true
 * (`legCoreOpacity`). The explorer draws a track, not a terrain reading, so
 * every feature it builds carries `sampled: false` and its slope-segment
 * collection is empty: the legs keep their slate and fuchsia at every zoom,
 * and the core needs no option for it. The `slope` record still reaches
 * the profile and the cursor, which index by it.
 *
 * ## The supported area
 *
 * The map never zooms out past Snowdesk's supported area (`max_bounds` in
 * the payload, `SUPPORTED_AREA_BOUNDS` on the server, `MAX_BOUNDS` in
 * map.js). A track outside it is still drawn, so the bounds the map is held
 * to are the area grown to take the track in (`maxBoundsFor`).
 *
 * ## The cursor
 *
 * A press or a drag on the profile places a point, as on the trip page
 * (`trip_route_profile.js`): the index goes through one
 * `pwaRouteCursorCore` cursor, the profile draws it, and it is announced as
 * an `explorer:route-cursor` event on the document, `{index}`, which
 * `explorer.js` draws on the line — the trip page's `trip:route-cursor`
 * pattern, under the explorer's own name.
 *
 * ## The day breakdown (SNOW-1545)
 *
 * A recorded day's lift rides are drawn as the map page draws them —
 * `route_lifts_core.js`'s `liftCollection` into the drawing's own lift
 * layers, a thin teal line with a ring at each station — and its stops as
 * an amber ring each, from the Feature's `timing_summary`. Each row of the
 * breakdown (templates/explorer/partials/_leg_list.html) is a button
 * holding its place in the payload's `breakdown`; `bindLegList` turns a
 * press into the row, or null when the pressed row is pressed again, and
 * `highlightData` into the stretch of the map line it covers (its
 * `point_from`..`point_to` vertices) or the stop's place, drawn in its own
 * source over everything else.
 *
 * ## Exports (frozen `self.pwaExplorerCore`)
 *
 *   ROUTE_PREFIX, CURSOR_SOURCE, CURSOR_EVENT
 *   STOPS_SOURCE, HIGHLIGHT_SOURCE, STOP_COLOUR, HIGHLIGHT_COLOUR
 *   SWAPPED_ERROR_STATUSES       — the upload's statuses that carry a fragment
 *   readPayload(doc, id)         → the parsed json_script payload, or null
 *   fitBoundsFor(bounds)         → [[w, s], [e, n]], or null
 *   maxBoundsFor(area, bounds)   → the area, grown to take in the track
 *   drawingCollection(feature)   → the route, as the drawing reads it
 *   drawingSourceData(feature)   → the five sources' data, `sampled: false`
 *   installRoute(map, feature)   → adds the sources and the drawing's layers
 *   cursorFeature(feature, index) → the profile's point on the line, or null
 *   cursorSourceData(point)      → the cursor source's data
 *   nextDropState(state, event)  → the drop zone's next state
 *   dropLabel(state, strings)    → its label
 *   keepsFile(status)            → whether the input keeps its file (SNOW-1542)
 *   bindScrub(view, lane, cursor, doc) → wires the profile to the cursor
 *   stopSourceData(feature)      → the stops, a Point each (SNOW-1545)
 *   liftSourceData(feature)      → the rides and stations (SNOW-1545)
 *   highlightData(feature, row)  → a row's stretch, or a stop's place
 *   highlightBounds(data)        → [[w, s], [e, n]] round it, or null
 *   highlightRow(map, view, feature, row, padding?) → highlights both, or clears
 *   bindLegList(root, rows, onSelect) → wires the breakdown's buttons
 */

// @ts-check

(function () {
  'use strict';

  /** The prefix the shared drawing names the explorer's sources with. */
  const ROUTE_PREFIX = 'explorer-route';

  /** The source and layer the profile's point is drawn from. */
  const CURSOR_SOURCE = 'explorer-route-cursor';

  /** The document event a placed point is announced as. */
  const CURSOR_EVENT = 'explorer:route-cursor';

  /** SNOW-1545: the source and layer a recorded day's stops are drawn from. */
  const STOPS_SOURCE = 'explorer-route-stops';

  /** SNOW-1545: the source a breakdown row's highlight is drawn from. */
  const HIGHLIGHT_SOURCE = 'explorer-route-highlight';

  /** Mirrors `--color-route-stop` in src/css/main.css, for MapLibre. */
  const STOP_COLOUR = '#d97706';

  /** Mirrors `--color-text-1`: the highlight's ink, over every leg colour. */
  const HIGHLIGHT_COLOUR = '#1a1916';

  /**
   * The upload's failures, each of which answers with the error fragment
   * (apps/explorer/views.py): no file or not a GPX file, too large, too
   * many at once. htmx swaps no 4xx by default.
   */
  const SWAPPED_ERROR_STATUSES = Object.freeze([400, 413, 429]);

  /**
   * The landing's backdrop: a still, blurred view over Verbier behind the
   * drop zone, before any file is drawn. The example day is skied there.
   */
  const BACKDROP_VIEW = Object.freeze({ center: Object.freeze([7.2286, 46.0963]), zoom: 12.2 });

  /**
   * @typedef {{type: string, features: Array<any>}} FeatureCollection
   * @typedef {'idle'|'over'|'busy'} DropState
   * @typedef {'dragenter'|'dragleave'|'drop'|'request'|'settle'} DropEvent
   */

  /** @returns {FeatureCollection} */
  function empty() {
    return { type: 'FeatureCollection', features: [] };
  }

  /**
   * Read and parse a json_script payload.
   *
   * @param {Document} doc
   * @param {string} id The element's id.
   * @returns {?Object<string, any>} The payload, or null.
   */
  function readPayload(doc, id) {
    const el = doc.getElementById(id);
    if (!el) return null;
    try {
      const parsed = JSON.parse(el.textContent || 'null');
      return parsed && typeof parsed === 'object' ? parsed : null;
    } catch (_err) {
      return null;
    }
  }

  /**
   * Whether a value is a flat bbox of four finite numbers.
   *
   * @param {any} bounds
   * @returns {boolean}
   */
  function isBbox(bounds) {
    return Array.isArray(bounds) && bounds.length === 4
      && bounds.every((value) => typeof value === 'number' && isFinite(value));
  }

  /**
   * Reshape a flat `[w, s, e, n]` bbox into the nested pair MapLibre takes.
   *
   * @param {any} bounds
   * @returns {?Array<Array<number>>}
   */
  function fitBoundsFor(bounds) {
    if (!isBbox(bounds)) return null;
    return [[bounds[0], bounds[1]], [bounds[2], bounds[3]]];
  }

  /**
   * The bounds the map is held to: the supported area, grown to take in
   * the track when it leaves it, so a track outside is still drawn.
   *
   * @param {any} area The supported area, `[w, s, e, n]`.
   * @param {any} bounds The track's, `[w, s, e, n]`.
   * @returns {?Array<Array<number>>} Nested, or null without an area.
   */
  function maxBoundsFor(area, bounds) {
    if (!isBbox(area)) return null;
    if (!isBbox(bounds)) return fitBoundsFor(area);
    return [
      [Math.min(area[0], bounds[0]), Math.min(area[1], bounds[1])],
      [Math.max(area[2], bounds[2]), Math.max(area[3], bounds[3])],
    ];
  }

  /**
   * The route as the drawing reads it: its `slope` left off, so no slope
   * segment is cut from it, and `sampled: false`.
   *
   * @param {?Object<string, any>} feature The payload's route Feature.
   * @returns {FeatureCollection}
   */
  function drawingCollection(feature) {
    const coordinates = feature && feature.geometry && feature.geometry.coordinates;
    if (!Array.isArray(coordinates) || coordinates.length < 2) return empty();
    const properties = Object.assign({}, (feature && feature.properties) || {});
    delete properties.slope;
    properties.sampled = false;
    return {
      type: 'FeatureCollection',
      features: [Object.assign({}, feature, { properties: properties })],
    };
  }

  /**
   * Mark every feature of a collection `sampled: false`.
   *
   * @param {FeatureCollection} collection
   * @returns {FeatureCollection}
   */
  function unsampled(collection) {
    return {
      type: 'FeatureCollection',
      features: (collection.features || []).map((feature) => Object.assign({}, feature, {
        properties: Object.assign({}, feature.properties || {}, { sampled: false }),
      })),
    };
  }

  /**
   * The five sources' data, from the shared drawing, for the explorer:
   * every feature `sampled: false` and no slope segments, so the legs keep
   * their colours at every zoom.
   *
   * @param {?Object<string, any>} feature The payload's route Feature.
   * @returns {{route: FeatureCollection, legs: FeatureCollection,
   *   slopes: FeatureCollection, transitions: FeatureCollection,
   *   endpoints: FeatureCollection}}
   */
  function drawingSourceData(feature) {
    const drawing = self.pwaRouteDrawingCore;
    const collection = drawingCollection(feature);
    const data = drawing ? drawing.sourceData(collection) : {
      route: collection, legs: empty(), slopes: empty(), transitions: empty(), endpoints: empty(),
    };
    return {
      route: unsampled(data.route),
      legs: unsampled(data.legs),
      slopes: empty(),
      transitions: unsampled(data.transitions),
      endpoints: unsampled(data.endpoints),
    };
  }

  /**
   * Add the route's sources and the shared drawing's layers to a map.
   *
   * The drawing's own `install` builds its sources from the collection;
   * the explorer hands it the data instead, so the slope segments stay
   * empty. Idempotent, guarded on the route source.
   *
   * @param {any} map A MapLibre map.
   * @param {?Object<string, any>} feature The payload's route Feature.
   * @returns {?Object<string, string>} The source ids, or null without the drawing.
   */
  function installRoute(map, feature) {
    const drawing = self.pwaRouteDrawingCore;
    if (!drawing) return null;
    // SNOW-1545: a `lifts` source too, so the drawing adds its lift layers.
    const sources = Object.assign({}, drawing.sourceIds(ROUTE_PREFIX), {
      lifts: ROUTE_PREFIX + '-lifts',
    });
    if (map.getSource(sources.route)) return sources;
    drawing.ensureMarkerImages(map);
    const data = Object.assign({}, drawingSourceData(feature), {
      lifts: liftSourceData(feature),
    });
    for (const key of /** @type {Array<'route'|'legs'|'slopes'|'transitions'|'endpoints'|'lifts'>} */ (Object.keys(data))) {
      map.addSource(sources[key], { type: 'geojson', data: data[key] });
    }
    const options = {
      prefix: ROUTE_PREFIX,
      sources: sources,
      textFont: drawing.styleTextFont(map.getStyle ? map.getStyle() : null),
    };
    for (const layer of drawing.lineLayers(options).concat(drawing.markLayers(options))) {
      map.addLayer(layer);
    }
    map.addSource(STOPS_SOURCE, { type: 'geojson', data: stopSourceData(feature) });
    map.addSource(HIGHLIGHT_SOURCE, { type: 'geojson', data: empty() });
    for (const layer of dayLayers()) map.addLayer(layer);
    return sources;
  }

  /**
   * SNOW-1545: the stops' rings and the highlight's line and dot, over
   * the drawing's layers.
   *
   * @returns {Array<Object<string, any>>}
   */
  function dayLayers() {
    return [
      {
        id: STOPS_SOURCE,
        type: 'circle',
        source: STOPS_SOURCE,
        paint: {
          'circle-color': '#ffffff',
          'circle-radius': ['interpolate', ['linear'], ['zoom'], 6, 2.5, 12, 4, 16, 6],
          'circle-stroke-color': STOP_COLOUR,
          'circle-stroke-width': 2.5,
        },
      },
      {
        id: HIGHLIGHT_SOURCE,
        type: 'line',
        source: HIGHLIGHT_SOURCE,
        filter: ['==', ['geometry-type'], 'LineString'],
        layout: { 'line-cap': 'round', 'line-join': 'round' },
        paint: {
          'line-color': HIGHLIGHT_COLOUR,
          'line-opacity': 0.55,
          'line-width': ['interpolate', ['linear'], ['zoom'], 6, 5, 12, 8, 16, 12],
        },
      },
      {
        id: HIGHLIGHT_SOURCE + '-point',
        type: 'circle',
        source: HIGHLIGHT_SOURCE,
        filter: ['==', ['geometry-type'], 'Point'],
        paint: {
          'circle-color': STOP_COLOUR,
          'circle-radius': 8,
          'circle-stroke-color': HIGHLIGHT_COLOUR,
          'circle-stroke-width': 2,
        },
      },
    ];
  }

  /**
   * A recorded day's stops, a Point each, from the Feature's
   * `timing_summary` (SNOW-1545). Empty for an untimed file.
   *
   * @param {?Object<string, any>} feature The payload's route Feature.
   * @returns {FeatureCollection}
   */
  function stopSourceData(feature) {
    const summary = feature && feature.properties && feature.properties.timing_summary;
    /** @type {Array<any>} */
    const stops = summary && Array.isArray(summary.stops) ? summary.stops : [];
    return {
      type: 'FeatureCollection',
      features: stops
        .filter((stop) => stop && isFinite(stop.lon) && isFinite(stop.lat))
        .map((stop) => ({
          type: 'Feature',
          geometry: { type: 'Point', coordinates: [stop.lon, stop.lat] },
          properties: { duration_s: stop.duration_s },
        })),
    };
  }

  /**
   * A recorded day's lift rides and their stations, as the map page draws
   * them (`route_lifts_core.js`'s `liftCollection`, SNOW-1545).
   *
   * @param {?Object<string, any>} feature The payload's route Feature.
   * @returns {FeatureCollection}
   */
  function liftSourceData(feature) {
    const lifts = self.pwaRouteLiftsCore;
    if (!lifts || !feature) return empty();
    return lifts.liftCollection({ type: 'FeatureCollection', features: [feature] });
  }

  /**
   * What a breakdown row highlights on the map (SNOW-1545): its stretch of
   * the line, `coordinates[point_from..point_to]`, or a stop's place.
   *
   * @param {?Object<string, any>} feature The payload's route Feature.
   * @param {?Object<string, any>} row A payload `breakdown` row; null clears.
   * @returns {FeatureCollection}
   */
  function highlightData(feature, row) {
    if (!row) return empty();
    if (row.kind === 'stop') {
      if (!isFinite(row.lon) || !isFinite(row.lat)) return empty();
      return {
        type: 'FeatureCollection',
        features: [{
          type: 'Feature',
          geometry: { type: 'Point', coordinates: [row.lon, row.lat] },
          properties: { kind: 'stop' },
        }],
      };
    }
    const coordinates = (feature && feature.geometry && feature.geometry.coordinates) || [];
    const first = row.point_from;
    const last = row.point_to;
    if (!Number.isInteger(first) || !Number.isInteger(last) || first < 0) return empty();
    const line = coordinates.slice(first, last + 1);
    if (line.length < 2) return empty();
    return {
      type: 'FeatureCollection',
      features: [{
        type: 'Feature',
        geometry: { type: 'LineString', coordinates: line },
        properties: { kind: row.kind },
      }],
    };
  }

  /**
   * The bounds round a highlight, for the map to fit, or null when there
   * is nothing to fit (a stop is a point: the map pans to it instead).
   *
   * @param {FeatureCollection} data A `highlightData` result.
   * @returns {?Array<Array<number>>}
   */
  function highlightBounds(data) {
    const feature = data && data.features && data.features[0];
    if (!feature || feature.geometry.type !== 'LineString') return null;
    const coordinates = feature.geometry.coordinates;
    const lons = coordinates.map((/** @type {Array<number>} */ c) => c[0]);
    const lats = coordinates.map((/** @type {Array<number>} */ c) => c[1]);
    return [[Math.min(...lons), Math.min(...lats)], [Math.max(...lons), Math.max(...lats)]];
  }

  /**
   * Highlight one breakdown row on the map and the profile, or clear both
   * with a null row (SNOW-1545).
   *
   * A line row sets the highlight source to its stretch of the line and
   * fits the map round it, and bands its segments on the profile; a stop
   * row sets the source to its Point, pans to it, and marks its pause
   * mark active on the profile.
   *
   * @param {any} map A MapLibre map, or null before it has loaded.
   * @param {?{highlight: function(Object): void, clearHighlight: function(): void}} view
   *   The profile view, or null.
   * @param {?Object<string, any>} feature The payload's route Feature.
   * @param {?Object<string, any>} row A payload `breakdown` row; null clears.
   * @param {number} [padding] Pixels round a fitted stretch.
   */
  function highlightRow(map, view, feature, row, padding) {
    if (view) {
      if (!row) view.clearHighlight();
      else if (row.kind === 'stop') view.highlight({ stop: row });
      else view.highlight({ from: row.from, to: row.to });
    }
    const source = map && map.getSource(HIGHLIGHT_SOURCE);
    if (!source) return;
    const data = highlightData(feature, row);
    source.setData(data);
    const bounds = highlightBounds(data);
    if (bounds) {
      map.fitBounds(bounds, { padding: padding || 40, maxZoom: 15 });
    } else if (data.features.length) {
      map.easeTo({ center: data.features[0].geometry.coordinates });
    }
  }

  /**
   * Wire the breakdown's row buttons (SNOW-1545): a press selects its row
   * and marks it pressed, a press on the pressed row clears it.
   *
   * @param {ParentNode} root The `[data-explorer-breakdown]` element.
   * @param {Array<Object<string, any>>} rows The payload's `breakdown`.
   * @param {function(?Object<string, any>): void} onSelect Called with the
   *   row selected, or null when cleared.
   * @returns {function(): void} Unbinds the buttons.
   */
  function bindLegList(root, rows, onSelect) {
    const buttons = Array.from(root.querySelectorAll('button[data-leg-index]'));
    /** @type {?Element} */
    let pressed = null;

    /** @param {Event} event */
    function onClick(event) {
      const button = /** @type {Element} */ (event.currentTarget);
      const row = rows[Number(button.getAttribute('data-leg-index'))];
      if (!row) return;
      const clearing = pressed === button;
      buttons.forEach((other) => other.setAttribute('aria-pressed', 'false'));
      pressed = clearing ? null : button;
      if (pressed) pressed.setAttribute('aria-pressed', 'true');
      onSelect(clearing ? null : row);
    }

    buttons.forEach((button) => button.addEventListener('click', onClick));
    return () => buttons.forEach((button) => button.removeEventListener('click', onClick));
  }

  /** An unsampled route's share midpoints, worked out once per feature. */
  const MIDPOINTS = new WeakMap();

  /**
   * The profile's point as a place on the line, or null.
   *
   * Converted as the trip page converts it (trip_map.js): on a sampled
   * track by its slope record's segments, otherwise by equal shares of the
   * line out of the count the profile used.
   *
   * @param {?Object<string, any>} feature The payload's route Feature.
   * @param {?number} index The profile's sample index; null for none.
   * @returns {?Object<string, any>} A Point Feature, or null.
   */
  function cursorFeature(feature, index) {
    const core = self.pwaRouteCursorMapCore;
    if (!core || !feature || index === null || index === undefined) return null;
    const props = feature.properties || {};
    const coordinates = (feature.geometry && feature.geometry.coordinates) || [];
    if (core.sampleCount(props.slope)) {
      return core.cursorPoint(props.slope, index, coordinates);
    }
    const legs = Array.isArray(props.legs) ? props.legs : [];
    const last = legs.length ? legs[legs.length - 1] : null;
    if (!last || !Number.isInteger(last.to)) return null;
    let midpoints = MIDPOINTS.get(feature);
    if (!midpoints) {
      midpoints = core.shareMidpoints(coordinates, last.to + 1);
      MIDPOINTS.set(feature, midpoints);
    }
    const middle = midpoints[index];
    if (!middle) return null;
    return {
      type: 'Feature',
      geometry: { type: 'Point', coordinates: middle },
      properties: { index: index },
    };
  }

  /**
   * The cursor source's data for a point, or the empty collection.
   *
   * @param {?Object<string, any>} point
   * @returns {FeatureCollection}
   */
  function cursorSourceData(point) {
    return { type: 'FeatureCollection', features: point ? [point] : [] };
  }

  /**
   * The options the backdrop map is built with: the Verbier view, and no
   * way to move it or to tab to it. It is scenery: the drop zone is the
   * page.
   *
   * @param {HTMLElement} container The `[data-explorer-backdrop]` element.
   * @param {string|Object} style The resolved basemap style.
   * @returns {Object} MapLibre `Map` options.
   */
  function backdropOptions(container, style) {
    return {
      container: container,
      style: style,
      center: BACKDROP_VIEW.center.slice(),
      zoom: BACKDROP_VIEW.zoom,
      interactive: false,
      keyboard: false,
      attributionControl: { compact: true },
      fadeDuration: 0,
    };
  }

  /**
   * The drop zone's next state.
   *
   * Idle until a file is dragged over it; back to idle when it leaves;
   * busy from the drop (or a chosen file's request) until htmx settles.
   * A drag over a busy zone does not change it.
   *
   * @param {DropState} state
   * @param {DropEvent} event
   * @returns {DropState}
   */
  function nextDropState(state, event) {
    if (event === 'request' || event === 'drop') return 'busy';
    if (event === 'settle') return 'idle';
    if (state === 'busy') return 'busy';
    if (event === 'dragenter') return 'over';
    return 'idle';
  }

  /**
   * The drop zone's label in a state.
   *
   * @param {DropState} state
   * @param {Object<string, string>} strings The explorer's strings.
   * @returns {string}
   */
  function dropLabel(state, strings) {
    return strings['drop-' + state] || strings['drop-idle'] || '';
  }

  /**
   * Whether the file input keeps its file once an upload has answered
   * (SNOW-1542).
   *
   * A drawn result's "Open this route in Snowdesk" submits the drop zone's
   * own form, so the file must still be on the input. After a failure there
   * is no such button, and the input is cleared so the same file chosen
   * again still fires `change` and posts.
   *
   * @param {?number|undefined} status The upload's HTTP status.
   * @returns {boolean} True for a drawn result (200).
   */
  function keepsFile(status) {
    return status === 200;
  }

  /**
   * Wire a drawn profile to the cursor: a press places the point, a drag
   * moves it, and each change is drawn on the profile and announced as
   * CURSOR_EVENT for the map.
   *
   * @param {{cursor: function(?number): void, indexAt: function(number): ?number}} view
   *   A `pwaRouteProfile` view.
   * @param {Element} lane The view's lane.
   * @param {{setIndex: function(?number): void, subscribe: function(function({index: ?number}): void): function(): void}} cursor
   *   A `pwaRouteCursorCore` cursor.
   * @param {Document} doc Where the event is dispatched.
   * @returns {function(): void} Unsubscribes the cursor.
   */
  function bindScrub(view, lane, cursor, doc) {
    const unsubscribe = cursor.subscribe((state) => {
      view.cursor(state.index);
      doc.dispatchEvent(new CustomEvent(CURSOR_EVENT, { detail: { index: state.index } }));
    });
    /** @type {?number} */
    let held = null;

    /** @param {number} clientX */
    function follow(clientX) {
      const index = view.indexAt(clientX);
      if (index !== null) cursor.setIndex(index);
    }

    lane.addEventListener('pointerdown', (event) => {
      const press = /** @type {PointerEvent} */ (event);
      if (press.isPrimary === false || press.button !== 0) return;
      held = press.pointerId;
      if (lane.setPointerCapture) {
        try {
          lane.setPointerCapture(press.pointerId);
        } catch (_err) {
          // A synthetic or already-released pointer cannot be captured.
        }
      }
      follow(press.clientX);
    });
    lane.addEventListener('pointermove', (event) => {
      const move = /** @type {PointerEvent} */ (event);
      if (held === move.pointerId) follow(move.clientX);
    });
    for (const type of ['pointerup', 'pointercancel', 'lostpointercapture']) {
      lane.addEventListener(type, (event) => {
        if (held === /** @type {PointerEvent} */ (event).pointerId) held = null;
      });
    }
    /** @type {HTMLElement} */ (lane).style.cursor = 'ew-resize';
    return unsubscribe;
  }

  self.pwaExplorerCore = Object.freeze({
    ROUTE_PREFIX: ROUTE_PREFIX,
    CURSOR_SOURCE: CURSOR_SOURCE,
    CURSOR_EVENT: CURSOR_EVENT,
    SWAPPED_ERROR_STATUSES: SWAPPED_ERROR_STATUSES,
    BACKDROP_VIEW: BACKDROP_VIEW,
    backdropOptions: backdropOptions,
    readPayload: readPayload,
    fitBoundsFor: fitBoundsFor,
    maxBoundsFor: maxBoundsFor,
    drawingCollection: drawingCollection,
    drawingSourceData: drawingSourceData,
    installRoute: installRoute,
    cursorFeature: cursorFeature,
    cursorSourceData: cursorSourceData,
    nextDropState: nextDropState,
    dropLabel: dropLabel,
    keepsFile: keepsFile,
    bindScrub: bindScrub,
    STOPS_SOURCE: STOPS_SOURCE,
    HIGHLIGHT_SOURCE: HIGHLIGHT_SOURCE,
    STOP_COLOUR: STOP_COLOUR,
    HIGHLIGHT_COLOUR: HIGHLIGHT_COLOUR,
    stopSourceData: stopSourceData,
    liftSourceData: liftSourceData,
    highlightData: highlightData,
    highlightBounds: highlightBounds,
    highlightRow: highlightRow,
    bindLegList: bindLegList,
  });
})();
