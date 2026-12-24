/*
 * static/js/explorer_core.js — the GPX Explorer's arithmetic and glue
 * (SNOW-1540, SNOW-1545).
 *
 * gpx.snowdesk.info draws one uploaded track on Snowdesk's basemap, with its
 * profile under it. Everything here is reused from the trip page rather than
 * written again: the route is drawn by `route_drawing_core.js` and
 * `route_legs_core.js`, the profile by `route_profile.js`. This module holds
 * only what the explorer adds to them, as pure functions or DOM wiring jsdom
 * can observe, so it is tested in tests/js/test_explorer_core.js.
 * `explorer.js` owns MapLibre and htmx and calls in here.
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
 * the profile, which indexes by it.
 *
 * ## The supported area
 *
 * The map never zooms out past Snowdesk's supported area (`max_bounds` in
 * the payload, `SUPPORTED_AREA_BOUNDS` on the server, `MAX_BOUNDS` in
 * map.js). A track outside it is still drawn, so the bounds the map is held
 * to are the area grown to take the track in (`maxBoundsFor`).
 *
 * ## Selecting a leg (Hugo's mockup, 23 Nov 2026)
 *
 * The page reads the day as legs: lifts, climbs and descents. A recorded
 * day's lift rides are drawn as the map page draws them —
 * `route_lifts_core.js`'s `liftCollection` into the drawing's own lift
 * layers. Stops are neither drawn nor selectable.
 *
 * A tap on the profile (`bindProfilePick`) gives a segment index, and
 * `legAtSegment` the leg it falls in; a tap on the map gives the nearest
 * stretch of the line (`nearestSegment`, within `MAP_PICK_TOLERANCE_PX`),
 * and `legAtLineSegment` its leg. Either goes to one `createLegSelection`: a second
 * tap on the selected leg clears it. A selection is highlighted on both
 * (`highlightRow`: its `point_from`..`point_to` stretch of the line, and a
 * band over its `from`..`to` segments). On the map, as on the profile and
 * the timeline, the selected leg keeps its kind's colour, drawn wider on a
 * white edge, and the rest of the route fades (`fadeRoute`, Hugo, 24 Nov).
 * Its card is shown under the
 * profile (`showLegCard`). The camera never moves. From the keyboard the
 * profile takes focus and the arrow keys move leg by leg
 * (`bindProfileKeys`); Escape clears.
 *
 * ## Exports (frozen `self.pwaExplorerCore`)
 *
 *   ROUTE_PREFIX, HIGHLIGHT_SOURCE, MARK_COLOUR, LEG_COLOURS, MAP_PICK_TOLERANCE_PX
 *   SWAPPED_ERROR_STATUSES       — the upload's statuses that carry a fragment
 *   readPayload(doc, id)         → the parsed json_script payload, or null
 *   fitBoundsFor(bounds)         → [[w, s], [e, n]], or null
 *   maxBoundsFor(area, bounds)   → the area, grown to take in the track
 *   drawingCollection(feature)   → the route, as the drawing reads it
 *   drawingSourceData(feature)   → the five sources' data, `sampled: false`
 *   installRoute(map, feature)   → adds the sources and the drawing's layers
 *   collapseAttribution(map)     → starts the map's credits folded away
 *   nextDropState(state, event)  → the drop zone's next state
 *   dropLabel(state, strings)    → its label
 *   keepsFile(status)            → whether the input keeps its file (SNOW-1542)
 *   liftSourceData(feature)      → the rides and stations (SNOW-1545)
 *   highlightData(feature, row)  → a leg's stretch of the line
 *   highlightRow(map, view, feature, row) → highlights both, or clears
 *   fadeRoute(map, faded)        → fades the route under a selection, or restores it
 *   scaledOpacity(value, factor) → an opacity, or its expression, scaled
 *   legAtSegment(rows, index)    → the leg under a profile segment
 *   legAtLineSegment(rows, i)    → the leg a stretch of the line falls in
 *   nearestSegment(points, tap, tolerance) → the stretch nearest a tap
 *   createLegSelection(onChange) → the one selected leg
 *   showLegCard(root, index)     → shows a leg's card, or the hint
 *   bindProfilePick(view, lane, onIndex) → a tap on the profile
 *   stepLeg(rows, current, step) → the leg the arrow keys move to
 *   bindProfileKeys(lane, rows, selection, label) → the keyboard's way to the legs
 *   saveFile(file, doc)          → saves the file the browser holds
 *   showCard(root, target)       → shows a leg's or a stop's card, or the hint
 *   leaderPaths(x, height)       → the leader band's curved outline and edges
 *   blockAt(blocks, t)           → the timeline block at a second of the day
 *   positionAt(block, t)         → where on the profile and the line it is
 *   pointOnLine(coordinates, v)  → the [lon, lat] at a fractional vertex
 *   markData(point)              → the map's playhead or stop mark
 *   elapsedLabel(seconds)        → "02h19m", time since the start beside Play
 *   clockLabel(clockS, offsetS)  → "12:38"
 *   timelineTicks(clockS, totalS, step) → the hour ticks under the timeline
 *   drawTimeline(svg, blocks, totalS, layout) → the timeline's blocks, drawn
 *   timelineLayout(blocks, totalS, stopW) → each block's x and width, by the
 *                                  clock or with the stops squeezed
 *   squeezedStopWidth(barPx)     → a squeezed stop's width, in viewBox units
 *   mixLayout(from, to, f)       → a layout part way between two
 *   placeTimeline(rects, layout) → moves the drawn blocks to a layout
 *   timelineX(layout, blocks, t) → where a second of the day falls on the bar
 *   skipStop(blocks, t)          → a second in a stop moved on to its end
 *   movingSeconds(blocks, t)     → the legs' seconds up to a second of the day
 *   clockAtMoving(blocks, m)     → the second of the day at a moving time
 *   lastLegEnd(blocks)           → where the day's last leg ends
 *   createPlayback(options)      → the day played in PLAY_MS
 *   nextMinLeg(current, step)    → the staff "Smallest leg" control's next value
 *   trimWindow(rows, blocks, startedAt, current, end) → the window left once
 *                                  the first or last leg goes (SNOW-1560)
 *   trimKeep(action, index, count) → the legs an edit in the leg's ⋯ menu keeps
 *   keepWindow(rows, blocks, startedAt, current, keepFrom, keepTo) → the
 *                                  window those legs span
 *   createTrim(fields)           → the trim's state, its Undo and its fields
 *   bindFreshFile(input, onFresh) → tells a newly chosen file from a re-post
 *   confirmStartAgain(message)   → whether the visitor confirms Start again
 *   movesFocus(event)            → whether a key press is keyboard navigation
 *
 * ## Trimming the first or last leg (SNOW-1560)
 *
 * "Remove from the route" on the first or last leg's card cuts the day to
 * the window of time the other legs span (`trimWindow`): from the start
 * of the second leg's first block, or to the end of the second-to-last
 * leg's last block. The timeline's seconds count from the drawn file's
 * own start (`payload.started_at`), which a trim moves, so the window is
 * worked out afresh from each result and the side not being cut is kept
 * from the window before. `createTrim` holds the window and the legs
 * taken off each end, with an Undo stack of whole states, and writes
 * them to the drop zone form's hidden `trim_*` fields; the page then
 * posts the file again. A file chosen afresh clears it
 * (`bindFreshFile`), and so does Start again.
 *
 * ## Isolating a leg (Hugo, 24 Nov 2026)
 *
 * The leg's ⋯ menu offers more than one leg at a time: the first or last
 * leg's "Delete this leg" and "Delete all other legs", and a middle leg's
 * "Delete previous legs" and "Delete subsequent legs". Each keeps one run
 * of legs (`trimKeep`), so the route is always cut from its ends and stays
 * one piece; `keepWindow` turns that run into a window of time, and
 * `createTrim().cut` takes however many legs it drops off each end in one
 * step, so one Undo puts them all back.
 *
 * ## Skip stops (Hugo, 24 Nov 2026)
 *
 * The toggle beside Play squeezes every stop on the timeline to a sliver
 * about SQUEEZED_STOP_PX wide and widens the legs to fill the bar
 * (`timelineLayout` with a stop width), so the day without its stops shows
 * before Play. The clock ticks follow the legs (`timelineTicks`' `at`).
 * Play then runs the legs back to back (`skipStop`), the head crossing the
 * bar in PLAY_MS as before, and the readout counts moving time
 * (`movingSeconds`) to match the squeezed bar.
 */

// @ts-check

(function () {
  'use strict';

  /** The prefix the shared drawing names the explorer's sources with. */
  const ROUTE_PREFIX = 'explorer-route';

  /** SNOW-1545: the source a selected leg's highlight is drawn from. */
  const HIGHLIGHT_SOURCE = 'explorer-route-highlight';

  /** The white edge a selected leg is drawn on, under HIGHLIGHT_SOURCE. */
  const HIGHLIGHT_HALO = HIGHLIGHT_SOURCE + '-halo';

  /** Mirrors `--color-text-1`: the ink of the playhead's dot and a stop's mark. */
  const MARK_COLOUR = '#1a1916';

  /**
   * Each kind's colour, as the drawing paints its legs and lifts: a selected
   * leg is drawn in its own (Hugo, 24 Nov 2026). Mirrors `--color-route-lift`,
   * `--color-route-rail-climb` and `--color-route-rail-descent`.
   */
  const LEG_COLOURS = Object.freeze({ lift: '#0d9488', climb: '#64748b', descent: '#c026d3' });

  /** How strongly the rest of the route shows while a leg is selected. */
  const FADE_OPACITY = 0.3;

  /** The opacity paint properties a faded layer scales, by layer type. */
  const FADED_PAINT = Object.freeze({
    line: ['line-opacity'],
    circle: ['circle-opacity', 'circle-stroke-opacity'],
  });

  /** Each map's opacities from before the fade: [layer id, property, value]. */
  const unfaded = new WeakMap();

  /** The source the playhead's dot, or a selected stop's mark, is drawn from. */
  const MARK_SOURCE = 'explorer-route-mark';

  /** The layers the selection draws itself, which never fade. */
  const DAY_LAYER_IDS = [HIGHLIGHT_HALO, HIGHLIGHT_SOURCE, MARK_SOURCE];

  /** How long Play takes over the whole day, in milliseconds. */
  const PLAY_MS = 30000;

  /** How near a tap on the map must land to a leg's line, in pixels. */
  const MAP_PICK_TOLERANCE_PX = 16;

  /**
   * The upload's failures, each of which answers with the error fragment
   * (apps/explorer/views.py): no file or not a track file, too large, too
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
    // Hugo's mockup (23 Nov 2026): the legs alone. The drawing's
    // changeover dots and their labels are left out; the start and the
    // finish stay.
    const marks = drawing.markLayers(options).filter(
      (/** @type {{source?: string}} */ layer) => layer.source !== sources.transitions,
    );
    for (const layer of drawing.lineLayers(options).concat(marks)) {
      map.addLayer(layer);
    }
    map.addSource(HIGHLIGHT_SOURCE, { type: 'geojson', data: empty() });
    map.addSource(MARK_SOURCE, { type: 'geojson', data: empty() });
    for (const layer of dayLayers()) map.addLayer(layer);
    return sources;
  }

  /**
   * The selected leg's highlight over the drawing's layers: the leg in its
   * kind's colour, solid and wider than the route, on a white edge.
   *
   * @returns {Array<Object<string, any>>}
   */
  function dayLayers() {
    const layout = { 'line-cap': 'round', 'line-join': 'round' };
    return [
      {
        id: HIGHLIGHT_HALO,
        type: 'line',
        source: HIGHLIGHT_SOURCE,
        layout: layout,
        paint: {
          'line-color': '#ffffff',
          'line-width': ['interpolate', ['linear'], ['zoom'], 6, 8, 12, 11, 16, 15],
        },
      },
      {
        id: HIGHLIGHT_SOURCE,
        type: 'line',
        source: HIGHLIGHT_SOURCE,
        layout: layout,
        paint: {
          'line-color': [
            'match', ['get', 'kind'],
            'lift', LEG_COLOURS.lift,
            'climb', LEG_COLOURS.climb,
            LEG_COLOURS.descent,
          ],
          'line-width': ['interpolate', ['linear'], ['zoom'], 6, 4, 12, 6, 16, 9],
        },
      },
      {
        // The playhead, or a selected stop: a solid ink dot ringed in
        // white, unlike the drawing's hollow start and finish marks.
        id: MARK_SOURCE,
        type: 'circle',
        source: MARK_SOURCE,
        paint: {
          'circle-radius': 7,
          'circle-color': MARK_COLOUR,
          'circle-stroke-color': '#ffffff',
          'circle-stroke-width': 3,
        },
      },
    ];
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
   * What a leg highlights on the map (SNOW-1545): its stretch of the
   * line, `coordinates[point_from..point_to]`. A stop highlights nothing.
   *
   * @param {?Object<string, any>} feature The payload's route Feature.
   * @param {?Object<string, any>} row A payload `breakdown` row; null clears.
   * @returns {FeatureCollection}
   */
  function highlightData(feature, row) {
    if (!row || row.kind === 'stop') return empty();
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
   * Highlight one leg on the map and the profile, or clear both with a
   * null row (SNOW-1545).
   *
   * The leg's stretch of the line goes in the highlight source and its
   * segments are banded on the profile. The camera never
   * moves: the whole route stays on screen, and only the visitor zooms
   * (Hugo, 23 Nov).
   *
   * @param {any} map A MapLibre map, or null before it has loaded.
   * @param {?{highlight: function(Object): void, clearHighlight: function(): void}} view
   *   The profile view, or null.
   * @param {?Object<string, any>} feature The payload's route Feature.
   * @param {?Object<string, any>} row A payload `breakdown` row; null clears.
   */
  function highlightRow(map, view, feature, row) {
    if (view) {
      if (!row) view.clearHighlight();
      else view.highlight({ from: row.from, to: row.to, kind: row.kind });
    }
    const source = map && map.getSource(HIGHLIGHT_SOURCE);
    if (!source) return;
    source.setData(highlightData(feature, row));
    fadeRoute(map, Boolean(row));
  }

  /**
   * An opacity scaled by `factor`: a number, or the numeric outputs of a
   * `step`, `case` or `interpolate` expression, whose zoom input must stay
   * at the top level. Unset is MapLibre's default of 1; any other
   * expression is returned as it is.
   *
   * @param {any} value The paint property's value.
   * @param {number} factor The scale.
   * @returns {any}
   */
  function scaledOpacity(value, factor) {
    if (value === undefined || value === null) return factor;
    if (typeof value === 'number') return value * factor;
    if (!Array.isArray(value)) return value;
    const out = value.slice();
    const scale = (/** @type {number} */ i) => { out[i] = scaledOpacity(out[i], factor); };
    if (out[0] === 'step') {
      for (let i = 2; i < out.length; i += 2) scale(i);
    } else if (out[0] === 'case') {
      for (let i = 2; i < out.length - 1; i += 2) scale(i);
      scale(out.length - 1);
    } else if (out[0] === 'interpolate') {
      for (let i = 4; i < out.length; i += 2) scale(i);
    }
    return out;
  }

  /**
   * Fade the route's own layers while a leg is selected, or put back the
   * opacities they had before (Hugo, 24 Nov 2026: one rule on the map, the
   * profile and the timeline). The selection's layers never fade.
   *
   * @param {any} map A MapLibre map, or null.
   * @param {boolean} faded Whether a leg is selected.
   */
  function fadeRoute(map, faded) {
    if (!map || typeof map.getStyle !== 'function') return;
    const saved = unfaded.get(map);
    if (!faded) {
      if (!saved) return;
      for (const [id, property, value] of saved) {
        if (map.getLayer(id)) map.setPaintProperty(id, property, value);
      }
      unfaded.delete(map);
      return;
    }
    if (saved) return;
    const style = map.getStyle();
    /** @type {Array<[string, string, any]>} */
    const before = [];
    for (const layer of (style && style.layers) || []) {
      if (!layer.id.startsWith(ROUTE_PREFIX) || DAY_LAYER_IDS.includes(layer.id)) continue;
      for (const property of FADED_PAINT[/** @type {'line'|'circle'} */ (layer.type)] || []) {
        const value = map.getPaintProperty(layer.id, property);
        before.push([layer.id, property, value]);
        map.setPaintProperty(layer.id, property, scaledOpacity(value, FADE_OPACITY));
      }
    }
    unfaded.set(map, before);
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
   * Start a map's compact attribution folded to its ⓘ (Hugo, 23 Nov 2026:
   * open, it covered the map and did not look as if it could be hidden).
   *
   * MapLibre opens a compact attribution the first time it has credits to
   * show, once a source's metadata arrives, and folds it on the first drag.
   * This folds it as soon as it opens, the way that drag does, and then lets
   * go, so a tap on the ⓘ still opens it.
   *
   * @param {{getContainer: function(): HTMLElement, on: function(string, Function): void, off: function(string, Function): void}} map
   */
  function collapseAttribution(map) {
    var container = map.getContainer();
    function fold() {
      var credits = container.querySelector('.maplibregl-ctrl-attrib.maplibregl-compact');
      if (!credits) return;
      credits.classList.remove('maplibregl-compact-show');
      map.off('styledata', fold);
      map.off('sourcedata', fold);
    }
    map.on('styledata', fold);
    map.on('sourcedata', fold);
    fold();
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
   * The leg a profile segment falls in, or null.
   *
   * @param {Array<Object<string, any>>} rows The payload's `breakdown`.
   * @param {?number} index A profile segment index (`view.indexAt`).
   * @returns {?Object<string, any>} The lift, climb or descent row.
   */
  function legAtSegment(rows, index) {
    if (!Number.isInteger(index)) return null;
    const at = /** @type {number} */ (index);
    return rows.find((row) => row && row.kind !== 'stop' && row.from <= at && at <= row.to) || null;
  }

  /**
   * The leg a stretch of the map's line falls in, or null: the segment
   * from vertex `i` to vertex `i + 1`, inside a row's
   * `point_from`..`point_to`.
   *
   * @param {Array<Object<string, any>>} rows The payload's `breakdown`.
   * @param {?number} i The segment's first vertex.
   * @returns {?Object<string, any>} The lift, climb or descent row.
   */
  function legAtLineSegment(rows, i) {
    if (!Number.isInteger(i)) return null;
    const at = /** @type {number} */ (i);
    return rows.find(
      (row) => row && row.kind !== 'stop' && row.point_from <= at && at < row.point_to,
    ) || null;
  }

  /**
   * The segment of the line nearest a tap, by its first vertex, or null
   * when none passes within `tolerance` pixels. Measured to the segment,
   * not its ends: a lift is one long straight segment between stations.
   *
   * @param {Array<{x: number, y: number}>} points The line's vertices,
   *   projected to the map's pixels, in order.
   * @param {{x: number, y: number}} tap Where the tap landed.
   * @param {number} tolerance How far off the line a tap may land.
   * @returns {?number} The segment's first vertex.
   */
  function nearestSegment(points, tap, tolerance) {
    let best = null;
    let bestDistance = tolerance * tolerance;
    for (let i = 0; i + 1 < points.length; i += 1) {
      const a = points[i];
      const b = points[i + 1];
      const dx = b.x - a.x;
      const dy = b.y - a.y;
      const length = dx * dx + dy * dy;
      const t = length > 0
        ? Math.max(0, Math.min(1, ((tap.x - a.x) * dx + (tap.y - a.y) * dy) / length))
        : 0;
      const ex = a.x + t * dx - tap.x;
      const ey = a.y + t * dy - tap.y;
      const distance = ex * ex + ey * ey;
      if (distance <= bestDistance) {
        best = i;
        bestDistance = distance;
      }
    }
    return best;
  }

  /**
   * The page's one selected leg: `select` picks a row, or clears it when
   * it is the one already selected, and `clear` drops it. Each change is
   * passed to `onChange`, the row or null.
   *
   * @param {function(?Object<string, any>): void} onChange
   * @returns {{select: function(?Object<string, any>): void, clear: function(): void, current: function(): ?Object<string, any>}}
   */
  function createLegSelection(onChange) {
    /** @type {?Object<string, any>} */
    let current = null;
    return {
      select(row) {
        const next = row && row !== current ? row : null;
        if (next === current) return;
        current = next;
        onChange(current);
      },
      clear() {
        if (!current) return;
        current = null;
        onChange(null);
      },
      current() {
        return current;
      },
    };
  }

  /**
   * Show one leg's card under the profile and hide the others, or show the
   * hint with none.
   *
   * @param {ParentNode} root The `[data-explorer-legs]` element.
   * @param {?number} index The row's place in the payload's `breakdown`.
   */
  function showLegCard(root, index) {
    showCard(root, index === null ? null : { leg: index });
  }


  /**
   * Wire a tap on the profile to the leg under it: a click on the lane
   * passes the segment there to `onIndex`.
   *
   * @param {{indexAt: function(number): ?number}} view A `pwaRouteProfile` view.
   * @param {Element} lane The view's lane.
   * @param {function(?number): void} onIndex
   * @returns {function(): void} Unbinds the lane.
   */
  function bindProfilePick(view, lane, onIndex) {
    /** @param {Event} event */
    function onClick(event) {
      onIndex(view.indexAt(/** @type {MouseEvent} */ (event).clientX));
    }
    lane.addEventListener('click', onClick);
    /** @type {HTMLElement} */ (lane).style.cursor = 'pointer';
    return () => lane.removeEventListener('click', onClick);
  }

  /**
   * The leg the arrow keys move to from the selected one: the next lift,
   * climb or descent for `+1`, the previous for `-1`, the first or last
   * when none is selected. Stops are skipped.
   *
   * @param {Array<Object<string, any>>} rows The payload's `breakdown`.
   * @param {?Object<string, any>} current The selected row, or null.
   * @param {number} step +1 or -1.
   * @returns {?Object<string, any>} The row to select, or null with no legs.
   */
  function stepLeg(rows, current, step) {
    const legs = rows.filter((row) => row && row.kind !== 'stop');
    if (!legs.length) return null;
    const at = current ? legs.indexOf(current) : -1;
    if (at === -1) return step > 0 ? legs[0] : legs[legs.length - 1];
    return legs[Math.min(legs.length - 1, Math.max(0, at + step))];
  }

  /**
   * Make the profile's lane the keyboard's way to the legs: it takes
   * focus, the arrow keys move the selection leg by leg, and Escape
   * clears it. The leg's card is announced as it changes.
   *
   * @param {Element} lane The profile view's lane.
   * @param {Array<Object<string, any>>} rows The payload's `breakdown`.
   * @param {{select: function(?Object<string, any>): void, clear: function(): void, current: function(): ?Object<string, any>}} selection
   * @param {string} label The lane's accessible name, from the page's strings.
   * @returns {function(): void} Unbinds the lane.
   */
  function bindProfileKeys(lane, rows, selection, label) {
    lane.setAttribute('tabindex', '0');
    if (label) lane.setAttribute('aria-label', label);
    /** @param {Event} event */
    function onKey(event) {
      const key = /** @type {KeyboardEvent} */ (event).key;
      if (key === 'Escape') {
        selection.clear();
        return;
      }
      const step = key === 'ArrowRight' || key === 'ArrowDown' ? 1
        : key === 'ArrowLeft' || key === 'ArrowUp' ? -1 : 0;
      if (!step) return;
      event.preventDefault();
      const next = stepLeg(rows, selection.current(), step);
      if (next && next !== selection.current()) selection.select(next);
    }
    lane.addEventListener('keydown', onKey);
    return () => lane.removeEventListener('keydown', onKey);
  }

  /**
   * Save a file the browser holds, under its own name. Nothing is sent:
   * the link points at an object URL, released once it is followed.
   *
   * @param {?Blob & {name?: string}} file The file input's file.
   * @param {Document} doc
   * @returns {boolean} False when there was no file to save.
   */
  function saveFile(file, doc) {
    if (!file) return false;
    const url = URL.createObjectURL(file);
    const link = doc.createElement('a');
    link.href = url;
    link.download = file.name || 'route.gpx';
    doc.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 0);
    return true;
  }

  /**
   * Show one leg's or one stop's card and hide the others, or show the
   * hint with neither.
   *
   * @param {ParentNode} root The `[data-explorer-legs]` element.
   * @param {?{leg?: number, stop?: number}} target A `breakdown` index as
   *   `leg`, a timeline block index as `stop`, or null.
   */
  function showCard(root, target) {
    let shown = false;
    /** @type {Array<[string, 'leg' | 'stop']>} */
    const kinds = [
      ['data-leg-card', 'leg'],
      ['data-stop-card', 'stop'],
    ];
    for (const [attr, key] of kinds) {
      const index = target ? target[key] : undefined;
      const want = Number.isInteger(index) ? String(index) : null;
      root.querySelectorAll('[' + attr + ']').forEach((card) => {
        const match = want !== null && card.getAttribute(attr) === want;
        /** @type {HTMLElement} */ (card).hidden = !match;
        if (match) shown = true;
      });
    }
    const hint = /** @type {?HTMLElement} */ (root.querySelector('[data-explorer-leg-hint]'));
    if (hint) hint.hidden = shown;
  }

  /**
   * The leader band's outline and its two edges as SVG paths, each edge an
   * S-curve from the profile down to the timeline (Hugo, 24 Nov 2026: the
   * curved band reads better than straight lines). Both ends of a curve
   * leave vertically, so the band meets the profile and the bar square on.
   *
   * @param {Array<number>} x The band's x positions, 0 to 1000: the top's
   *   left and right, then the bottom's left and right.
   * @param {number} height The leader's height in its viewBox.
   * @returns {{band: string, edges: Array<string>}} Path data.
   */
  function leaderPaths(x, height) {
    const mid = height / 2;
    /** @param {number|string} top @param {number|string} bottom */
    const down = (top, bottom) => 'C' + top + ' ' + mid + ' ' + bottom + ' ' + mid + ' ' + bottom + ' ' + height;
    /** @param {number|string} bottom @param {number|string} top */
    const up = (bottom, top) => 'C' + bottom + ' ' + mid + ' ' + top + ' ' + mid + ' ' + top + ' 0';
    return {
      band: 'M' + x[0] + ' 0 L' + x[1] + ' 0 ' + down(x[1], x[3]) + ' L' + x[2] + ' ' + height + ' ' + up(x[2], x[0]) + ' Z',
      edges: [
        'M' + x[0] + ' 0 ' + down(x[0], x[2]),
        'M' + x[1] + ' 0 ' + down(x[1], x[3]),
      ],
    };
  }

  /**
   * The band from a leg's stretch on the profile down to its blocks on the
   * timeline (Hugo, 23 Nov 2026: leader lines for the selected leg only).
   *
   * The profile spreads its segments evenly across its width
   * (route_rail_core.js `legSpan`), so a leg's top edge is its segments'
   * share of `sampleCount`; the bottom edge runs from its first block's
   * start to its last block's end, in the day's seconds.
   *
   * @param {?{from: number, to: number}} row The selected leg, or null.
   * @param {number} leg Its index in the breakdown.
   * @param {Array<{start_s: number, duration_s: number, leg: ?number}>} blocks
   * @param {number} sampleCount The profile's segments.
   * @param {number} totalS The day's length, seconds.
   * @param {function(number): number} [at] Where a second of the day falls
   *   on the bar, 0 to 1, as the timeline is laid out; by the clock if left out.
   * @returns {?{top: Array<number>, bottom: Array<number>}} Fractions of the
   *   width, 0 to 1; null with no leg, no blocks of it or no scale.
   */
  function leaderBand(row, leg, blocks, sampleCount, totalS, at) {
    if (!row || !(sampleCount > 0) || !(totalS > 0)) return null;
    var mine = (blocks || []).filter(function (block) { return block.leg === leg; });
    if (!mine.length) return null;
    var start = Math.min.apply(null, mine.map(function (b) { return b.start_s; }));
    var end = Math.max.apply(null, mine.map(function (b) { return b.start_s + b.duration_s; }));
    /** @param {number} n */
    var clamp = function (n) { return Math.min(Math.max(n, 0), 1); };
    return {
      top: [clamp(row.from / sampleCount), clamp((row.to + 1) / sampleCount)],
      bottom: at ? [clamp(at(start)), clamp(at(end))] : [clamp(start / totalS), clamp(end / totalS)],
    };
  }

  /**
   * The timeline block under a second of the day: the last whose start is
   * at or before it.
   *
   * @param {Array<{start_s: number, duration_s: number}>} blocks
   * @param {number} t Seconds since the day's start.
   * @returns {number} The block's index; -1 with no blocks.
   */
  function blockAt(blocks, t) {
    if (!blocks.length) return -1;
    for (let i = 0; i < blocks.length; i++) {
      if (t < blocks[i].start_s + blocks[i].duration_s) return i;
    }
    return blocks.length - 1;
  }

  /**
   * Where a block is at a second of the day, assuming an even pace through
   * it: a fractional profile segment and a fractional line vertex. A stop
   * stays where it is.
   *
   * @param {{kind: string, start_s: number, duration_s: number, from: number, to: number, point_from: number, point_to: number}} block
   * @param {number} t Seconds since the day's start.
   * @returns {{segment: number, vertex: number}}
   */
  function positionAt(block, t) {
    if (block.kind === 'stop' || block.duration_s <= 0) {
      return { segment: block.from, vertex: block.point_from };
    }
    const f = Math.min(Math.max((t - block.start_s) / block.duration_s, 0), 1);
    return {
      segment: block.from + f * (block.to - block.from),
      vertex: block.point_from + f * (block.point_to - block.point_from),
    };
  }

  /**
   * The point a fractional vertex index falls on, between its two vertices.
   *
   * @param {Array<Array<number>>} coordinates The route's coordinates.
   * @param {number} vertex A fractional index into them.
   * @returns {?Array<number>} `[lon, lat]`, or null off the line.
   */
  function pointOnLine(coordinates, vertex) {
    if (!coordinates.length || !(vertex >= 0)) return null;
    const i = Math.min(Math.floor(vertex), coordinates.length - 1);
    const j = Math.min(i + 1, coordinates.length - 1);
    const f = vertex - i;
    return [
      coordinates[i][0] + (coordinates[j][0] - coordinates[i][0]) * f,
      coordinates[i][1] + (coordinates[j][1] - coordinates[i][1]) * f,
    ];
  }

  /**
   * The map's mark: one point, or none.
   *
   * @param {?Array<number>} point `[lon, lat]`, or null to clear.
   * @returns {FeatureCollection}
   */
  function markData(point) {
    if (!point) return empty();
    return {
      type: 'FeatureCollection',
      features: [{ type: 'Feature', geometry: { type: 'Point', coordinates: point }, properties: {} }],
    };
  }

  /**
   * Time since the day's start, as the readout beside Play shows it:
   * hours and minutes, both two digits, so in the fixed-width face the
   * readout never changes width during Play (Hugo, 24 Nov 2026: seconds
   * are pointless and made it jump).
   *
   * @param {number} seconds
   * @returns {string} "HHhMMm", such as "01h33m".
   */
  function elapsedLabel(seconds) {
    const total = Math.floor(Math.max(seconds, 0));
    const pad = (/** @type {number} */ n) => String(n).padStart(2, '0');
    return pad(Math.floor(total / 3600)) + 'h' + pad(Math.floor(total / 60) % 60) + 'm';
  }

  /**
   * A time of day, a number of seconds after the day's local start.
   *
   * @param {number} clockS The start, in seconds past local midnight.
   * @param {number} offsetS Seconds after the start.
   * @returns {string} "H:MM".
   */
  function clockLabel(clockS, offsetS) {
    const minutes = Math.round((clockS + offsetS) / 60);
    return (Math.floor(minutes / 60) % 24) + ':' + String(minutes % 60).padStart(2, '0');
  }

  /**
   * The timeline's ticks: the start, each whole hour (or every other one,
   * on a narrow screen) clear of the two ends, and the end.
   *
   * @param {number} clockS The start, in seconds past local midnight.
   * @param {number} totalS The day's length.
   * @param {number} stepH Hours between ticks: 1, or 2 when narrow.
   * @param {function(number): number} [at] Where a second after the start
   *   falls on the bar, 0 to 1; by the clock if left out. With the stops
   *   squeezed, a tick too close to the one before it is dropped too.
   * @returns {Array<{at: number, label: string}>} `at` is a share of the bar, 0 to 1.
   */
  function timelineTicks(clockS, totalS, stepH, at) {
    if (!(totalS > 0)) return [];
    const place = at || ((/** @type {number} */ offset) => offset / totalS);
    const clear = 0.06 * stepH;
    const ticks = [{ at: 0, label: clockLabel(clockS, 0) }];
    let last = 0;
    for (let h = Math.ceil(clockS / 3600); h * 3600 < clockS + totalS; h++) {
      if (h % stepH) continue;
      const offset = h * 3600 - clockS;
      const x = place(offset);
      if (x > clear && 1 - x > clear && x - last >= clear) {
        ticks.push({ at: x, label: clockLabel(clockS, offset) });
        last = x;
      }
    }
    ticks.push({ at: 1, label: clockLabel(clockS, totalS) });
    return ticks;
  }

  /** The gap between two blocks on the timeline, in its viewBox units. */
  const BLOCK_GAP = 1.5;

  /**
   * A squeezed stop's drawn width, in pixels (Hugo, 24 Nov 2026: "down to
   * a single pixel (ish)").
   */
  const SQUEEZED_STOP_PX = 2;

  /**
   * A squeezed stop's width in the timeline's 1000-wide viewBox, gap
   * included, for a bar `barPx` wide on screen.
   *
   * @param {number} barPx The bar's width on screen.
   * @returns {number} Viewbox units.
   */
  function squeezedStopWidth(barPx) {
    return (SQUEEZED_STOP_PX * 1000) / (barPx > 0 ? barPx : 1000) + BLOCK_GAP;
  }

  /**
   * Each block's place on the timeline, 0 to 1000. By the clock with no
   * `stopW`; with one, every stop is `stopW` wide and the legs share the
   * rest by their seconds (Skip stops). A day with no legs, or too many
   * stops to fit, stays by the clock.
   *
   * @param {Array<{kind: string, start_s: number, duration_s: number}>} blocks
   * @param {number} totalS The day's length.
   * @param {?number} [stopW] A squeezed stop's width, or null.
   * @returns {Array<{x: number, w: number}>} In the blocks' order.
   */
  function timelineLayout(blocks, totalS, stopW) {
    let moving = 0;
    let stops = 0;
    blocks.forEach((block) => {
      if (block.kind === 'stop') stops++;
      else moving += block.duration_s;
    });
    const width = stopW && stopW > 0 ? stopW : 0;
    const room = 1000 - stops * width;
    if (!width || !(moving > 0) || !(room > 0)) {
      const scale = totalS > 0 ? 1000 / totalS : 0;
      return blocks.map((block) => ({ x: block.start_s * scale, w: block.duration_s * scale }));
    }
    let x = 0;
    return blocks.map((block) => {
      const w = block.kind === 'stop' ? width : (block.duration_s * room) / moving;
      const place = { x: x, w: w };
      x += w;
      return place;
    });
  }

  /**
   * A layout part way from one to another, for the squeeze's animation.
   *
   * @param {Array<{x: number, w: number}>} from
   * @param {Array<{x: number, w: number}>} to
   * @param {number} f 0 is `from`, 1 is `to`.
   * @returns {Array<{x: number, w: number}>}
   */
  function mixLayout(from, to, f) {
    return from.map((a, i) => ({ x: a.x + (to[i].x - a.x) * f, w: a.w + (to[i].w - a.w) * f }));
  }

  /**
   * Move the drawn blocks to a layout, each a little narrower than its
   * place so a gap shows between two.
   *
   * @param {Array<Element>} rects The blocks' rects, as `drawTimeline` drew them.
   * @param {Array<{x: number, w: number}>} layout
   */
  function placeTimeline(rects, layout) {
    rects.forEach((rect, i) => {
      rect.setAttribute('x', layout[i].x.toFixed(2));
      rect.setAttribute('width', Math.max(layout[i].w - BLOCK_GAP, 1.5).toFixed(2));
    });
  }

  /**
   * Where a second of the day falls on the bar, 0 to 1000, in a layout: in
   * its block, at its share of the block's seconds.
   *
   * @param {Array<{x: number, w: number}>} layout
   * @param {Array<{start_s: number, duration_s: number}>} blocks
   * @param {number} t Seconds since the day's start.
   * @returns {number}
   */
  function timelineX(layout, blocks, t) {
    const i = blockAt(blocks, t);
    if (i < 0) return 0;
    const block = blocks[i];
    const f = block.duration_s > 0 ? Math.min(Math.max((t - block.start_s) / block.duration_s, 0), 1) : 0;
    return layout[i].x + f * layout[i].w;
  }

  /**
   * A second of the day with the stops skipped: one inside a stop moves on
   * to the stop's end, the next leg's start.
   *
   * @param {Array<{kind: string, start_s: number, duration_s: number}>} blocks
   * @param {number} t Seconds since the day's start.
   * @returns {number}
   */
  function skipStop(blocks, t) {
    let next = t;
    for (let i = blockAt(blocks, next); i >= 0 && i < blocks.length; i++) {
      const block = blocks[i];
      const end = block.start_s + block.duration_s;
      if (block.kind !== 'stop' || next >= end) break;
      next = end;
    }
    return next;
  }

  /**
   * The legs' seconds from the day's start up to `t`: the time the readout
   * counts while the stops are skipped.
   *
   * @param {Array<{kind: string, start_s: number, duration_s: number}>} blocks
   * @param {number} t Seconds since the day's start.
   * @returns {number}
   */
  function movingSeconds(blocks, t) {
    return blocks.reduce((sum, block) => {
      if (block.kind === 'stop') return sum;
      return sum + Math.min(Math.max(t - block.start_s, 0), block.duration_s);
    }, 0);
  }

  /**
   * The second of the day at which the legs have run `moving` seconds: in
   * the leg that holds it, so a moving time at a stop's start falls at the
   * next leg's start. Null once the legs are done.
   *
   * @param {Array<{kind: string, start_s: number, duration_s: number}>} blocks
   * @param {number} moving The legs' seconds since the day's start.
   * @returns {?number}
   */
  function clockAtMoving(blocks, moving) {
    let sum = 0;
    for (const block of blocks) {
      if (block.kind === 'stop') continue;
      if (moving < sum + block.duration_s) return block.start_s + Math.max(moving - sum, 0);
      sum += block.duration_s;
    }
    return null;
  }

  /**
   * Where the day's last leg ends, in seconds since its start: the end of
   * Play with the stops skipped, ahead of any stop the day ends in.
   *
   * @param {Array<{kind: string, start_s: number, duration_s: number}>} blocks
   * @returns {number} 0 with no legs.
   */
  function lastLegEnd(blocks) {
    let end = 0;
    blocks.forEach((block) => {
      if (block.kind !== 'stop') end = Math.max(end, block.start_s + block.duration_s);
    });
    return end;
  }

  /**
   * Draw the timeline's blocks into its SVG (a 1000-wide viewBox): a leg in
   * its colour, a stop hatched (`.explorer-timeline-block`, main.css), at
   * their places in `layout`, or by the clock.
   *
   * @param {Element} svg The `[data-explorer-timeline-bar]` element.
   * @param {Array<{kind: string, start_s: number, duration_s: number}>} blocks
   * @param {number} totalS The day's length.
   * @param {Array<{x: number, w: number}>} [layout] From `timelineLayout`.
   * @returns {Array<Element>} The block rects, in the blocks' order.
   */
  function drawTimeline(svg, blocks, totalS, layout) {
    const ns = 'http://www.w3.org/2000/svg';
    svg.querySelectorAll('[data-timeline-block]').forEach((el) => el.remove());
    const rects = blocks.map((block, i) => {
      const rect = svg.ownerDocument.createElementNS(ns, 'rect');
      const stop = block.kind === 'stop';
      rect.setAttribute('y', stop ? '4' : '0');
      rect.setAttribute('height', stop ? '22' : '30');
      rect.setAttribute('rx', '2');
      rect.setAttribute('class', 'explorer-timeline-block');
      rect.setAttribute('data-kind', block.kind);
      rect.setAttribute('data-timeline-block', String(i));
      svg.appendChild(rect);
      return rect;
    });
    placeTimeline(rects, layout || timelineLayout(blocks, totalS, null));
    return rects;
  }

  /**
   * The day played back, `totalS` seconds in `playMs` milliseconds, one
   * frame at a time. Play from the end starts again; the end pauses.
   *
   * `step`, if given, works out each frame's second from the last one and
   * the milliseconds between them, in place of the even `totalS / playMs`:
   * Skip stops paces the legs alone and jumps each stop.
   *
   * @param {{totalS: number, playMs?: number, onFrame: function(number): void,
   *   onState?: function(boolean): void, raf?: function(FrameRequestCallback): number,
   *   cancel?: function(number): void, step?: function(number, number): number}} options
   * @returns {{play: function(): void, pause: function(): void, toggle: function(): void,
   *   playing: function(): boolean, reset: function(): void, time: function(): number,
   *   seek: function(number): void}}
   */
  function createPlayback(options) {
    const raf = options.raf || ((cb) => requestAnimationFrame(cb));
    const cancel = options.cancel || ((id) => cancelAnimationFrame(id));
    const rate = options.totalS / (options.playMs || PLAY_MS);
    const step = options.step || ((/** @type {number} */ at, /** @type {number} */ ms) => at + ms * rate);
    let t = 0;
    let playing = false;
    /** @type {?number} */
    let last = null;
    let frameId = 0;
    /** @param {number} now */
    function frame(now) {
      if (!playing) return;
      t = Math.min(step(t, last === null ? 0 : now - last), options.totalS);
      last = now;
      options.onFrame(t);
      if (t >= options.totalS) {
        pause();
        return;
      }
      frameId = raf(frame);
    }
    function play() {
      if (playing) return;
      if (t >= options.totalS) t = 0;
      playing = true;
      last = null;
      if (options.onState) options.onState(true);
      frameId = raf(frame);
    }
    function pause() {
      if (!playing) return;
      playing = false;
      cancel(frameId);
      if (options.onState) options.onState(false);
    }
    return {
      play: play,
      pause: pause,
      toggle() {
        if (playing) pause();
        else play();
      },
      playing() {
        return playing;
      },
      reset() {
        pause();
        t = 0;
      },
      time() {
        return t;
      },
      /** @param {number} at */
      seek(at) {
        t = Math.min(Math.max(at, 0), options.totalS);
      },
    };
  }

  /** The largest smallest-leg height the control asks for, as the server's MIN_LEG_MAX_M. */
  var MIN_LEG_MAX_M = 500;

  /**
   * The staff "Smallest leg" control's next value (Hugo, 23 Nov 2026): one
   * step on, never below 0 or above MIN_LEG_MAX_M.
   *
   * @param {number} current The height now, in metres.
   * @param {number} step The button's step, such as 5 or -5.
   * @returns {number} The next height, a whole number of metres.
   */
  function nextMinLeg(current, step) {
    var next = Math.round((Number(current) || 0) + step);
    return Math.min(Math.max(next, 0), MIN_LEG_MAX_M);
  }

  /**
   * @typedef {{start_s: number, duration_s: number, leg: ?number}} TimelineBlock
   * @typedef {{from: ?string, to: ?string}} TrimSpan
   * @typedef {{from: ?string, to: ?string, startLegs: number, endLegs: number}} TrimState
   */

  /**
   * The window of time left once the day's first or last leg is removed
   * (SNOW-1560).
   *
   * @param {Array<Object>} rows The payload's `breakdown`: the legs.
   * @param {Array<TimelineBlock>} blocks The payload's timeline blocks,
   *   each with its leg's index in `rows` (null for a stop).
   * @param {?string} startedAt The payload's `started_at`, which the
   *   blocks' seconds count from.
   * @param {?TrimSpan} current The window in force, or null: its other
   *   side is kept.
   * @param {'start'|'end'} end Which end's leg goes.
   * @returns {?{from: string, to: string}} The next window, as ISO
   *   instants; null with one leg left, no timeline or no start.
   */
  function trimWindow(rows, blocks, startedAt, current, end) {
    const count = Array.isArray(rows) ? rows.length : 0;
    if (end === 'start') return keepWindow(rows, blocks, startedAt, current, 1, count - 1);
    if (end === 'end') return keepWindow(rows, blocks, startedAt, current, 0, count - 2);
    return null;
  }

  /**
   * The run of legs an edit in the leg's ⋯ menu keeps (Hugo, 24 Nov
   * 2026). Every edit cuts from the ends, so what is left is one piece.
   *
   * @param {string} action "self" (the first or last leg goes), "others"
   *   (every other leg goes), "before" (the legs before it go) or "after"
   *   (the legs after it go).
   * @param {number} index The leg's place in the breakdown.
   * @param {number} count How many legs the day has.
   * @returns {?{from: number, to: number}} The first and last legs kept;
   *   null for an edit that keeps nothing, removes nothing, or would cut
   *   the middle out of the day.
   */
  function trimKeep(action, index, count) {
    if (!Number.isInteger(index) || !Number.isInteger(count)) return null;
    if (count < 2 || index < 0 || index >= count) return null;
    const last = count - 1;
    /** @type {?{from: number, to: number}} */
    let keep = null;
    if (action === 'self' && index === 0) keep = { from: 1, to: last };
    else if (action === 'self' && index === last) keep = { from: 0, to: last - 1 };
    else if (action === 'others') keep = { from: index, to: index };
    else if (action === 'before') keep = { from: index, to: last };
    else if (action === 'after') keep = { from: 0, to: index };
    if (!keep || (keep.from === 0 && keep.to === last)) return null;
    return keep;
  }

  /**
   * The window of time a run of legs spans (Hugo, 24 Nov 2026): from the
   * first kept leg's first block to the last kept leg's last block. An
   * end that is not cut keeps the window in force there, or the day's own
   * start or end.
   *
   * @param {Array<Object>} rows The payload's `breakdown`: the legs.
   * @param {Array<TimelineBlock>} blocks The payload's timeline blocks.
   * @param {?string} startedAt The payload's `started_at`.
   * @param {?TrimSpan} current The window in force, or null.
   * @param {number} keepFrom The first leg kept, an index in `rows`.
   * @param {number} keepTo The last leg kept.
   * @returns {?{from: string, to: string}} The window, as ISO instants;
   *   null when the run is not a strict part of the day, or there is no
   *   timeline or no start.
   */
  function keepWindow(rows, blocks, startedAt, current, keepFrom, keepTo) {
    if (!Array.isArray(rows) || rows.length < 2) return null;
    if (!Number.isInteger(keepFrom) || !Number.isInteger(keepTo)) return null;
    if (keepFrom < 0 || keepTo >= rows.length || keepFrom > keepTo) return null;
    if (keepFrom === 0 && keepTo === rows.length - 1) return null;
    if (!Array.isArray(blocks) || !blocks.length || !startedAt) return null;
    const t0 = Date.parse(startedAt);
    if (!Number.isFinite(t0)) return null;
    /** @param {number} s */
    const at = (s) => new Date(t0 + s * 1000).toISOString();
    const kept = blocks.filter((block) => block.leg !== null && block.leg !== undefined
      && /** @type {number} */ (block.leg) >= keepFrom
      && /** @type {number} */ (block.leg) <= keepTo);
    if (!kept.length) return null;
    const last = blocks[blocks.length - 1];
    const final = kept[kept.length - 1];
    return {
      from: keepFrom > 0
        ? at(kept[0].start_s)
        : (current && current.from) || at(blocks[0].start_s),
      to: keepTo < rows.length - 1
        ? at(final.start_s + final.duration_s)
        : (current && current.to) || at(last.start_s + last.duration_s),
    };
  }

  /** @returns {TrimState} */
  function untrimmed() {
    return { from: null, to: null, startLegs: 0, endLegs: 0 };
  }

  /**
   * The trim's state (SNOW-1560): the window, the legs taken off each
   * end, and an Undo stack of whole states, written to the drop zone
   * form's hidden fields on every change.
   *
   * @param {{from?: ?HTMLInputElement, to?: ?HTMLInputElement, startLegs?: ?HTMLInputElement, endLegs?: ?HTMLInputElement}} fields
   */
  function createTrim(fields) {
    let state = untrimmed();
    /** @type {Array<TrimState>} */
    let stack = [];

    function isTrimmed() {
      return state.startLegs + state.endLegs > 0;
    }

    function write() {
      const on = isTrimmed();
      /** @type {Array<[keyof TrimState, string]>} */
      const values = [
        ['from', on ? state.from || '' : ''],
        ['to', on ? state.to || '' : ''],
        ['startLegs', on ? String(state.startLegs) : ''],
        ['endLegs', on ? String(state.endLegs) : ''],
      ];
      for (const [key, value] of values) {
        const field = fields[key];
        if (field) field.value = value;
      }
    }

    return {
      /**
       * Take one more leg off an end, to the window `trimWindow` gave.
       *
       * @param {?{from: string, to: string}} next The window.
       * @param {'start'|'end'} end Which end.
       * @returns {boolean} False, and nothing changed, with no window.
       */
      remove(next, end) {
        if (end !== 'start' && end !== 'end') return false;
        return this.cut(next, end === 'start' ? 1 : 0, end === 'end' ? 1 : 0);
      },
      /**
       * Take any number of legs off either end in one step, to the window
       * `keepWindow` gave (Hugo, 24 Nov 2026): one Undo puts them all back.
       *
       * @param {?{from: string, to: string}} next The window.
       * @param {number} startLegs Legs taken off the start.
       * @param {number} endLegs Legs taken off the end.
       * @returns {boolean} False, and nothing changed, with no window or
       *   no leg taken off.
       */
      cut(next, startLegs, endLegs) {
        if (!next || !Number.isInteger(startLegs) || !Number.isInteger(endLegs)) return false;
        if (startLegs < 0 || endLegs < 0 || startLegs + endLegs === 0) return false;
        stack.push(state);
        state = {
          from: next.from,
          to: next.to,
          startLegs: state.startLegs + startLegs,
          endLegs: state.endLegs + endLegs,
        };
        write();
        return true;
      },
      /**
       * Put the last removed leg back.
       *
       * @returns {boolean} False with nothing to undo.
       */
      undo() {
        const previous = stack.pop();
        if (!previous) return false;
        state = previous;
        write();
        return true;
      },
      /** Forget the trim and its Undo, and empty the fields. */
      clear() {
        state = untrimmed();
        stack = [];
        write();
      },
      /** @returns {TrimState} A copy of the state in force. */
      state() {
        return Object.assign({}, state);
      },
      isTrimmed: isTrimmed,
    };
  }

  /**
   * Tell a file the visitor chose from the page posting the same file
   * again (SNOW-1560): a new file must not inherit the last one's trim.
   *
   * @param {HTMLInputElement} input The drop zone's file input.
   * @param {function(): void} onFresh Called on a change the page did not make.
   * @returns {{repost: function(): void, unbind: function(): void}} `repost`
   *   posts the file again, through the form's `change`, without onFresh.
   */
  function bindFreshFile(input, onFresh) {
    let reposting = false;
    const onChange = () => {
      if (!reposting) onFresh();
    };
    input.addEventListener('change', onChange);
    return {
      repost() {
        reposting = true;
        try {
          input.dispatchEvent(new Event('change', { bubbles: true }));
        } finally {
          reposting = false;
        }
      },
      unbind() {
        input.removeEventListener('change', onChange);
      },
    };
  }

  /**
   * Ask, with the browser's own dialog, before Start again clears the
   * day (Hugo, 24 Nov 2026): it throws away the file on the page and any
   * trim, which only the visitor's copy can bring back.
   *
   * @param {string} message The dialog's text.
   * @returns {boolean} True to go ahead; also true where the browser has
   *   no `confirm` to ask with.
   */
  function confirmStartAgain(message) {
    if (typeof self.confirm !== 'function') return true;
    return self.confirm(message);
  }

  /** The keys that move about the page, and so show the focus ring. */
  const FOCUS_KEYS = new Set(['Tab', 'ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End']);

  /**
   * Whether a key press is the keyboard moving about the page, so the
   * profile's focus ring should show (Hugo, 24 Nov 2026). A shortcut
   * held with Cmd, Ctrl or Alt, such as a screenshot's, is not.
   *
   * @param {KeyboardEvent} event
   * @returns {boolean}
   */
  function movesFocus(event) {
    if (event.metaKey || event.ctrlKey || event.altKey) return false;
    return FOCUS_KEYS.has(event.key);
  }

  self.pwaExplorerCore = Object.freeze({
    ROUTE_PREFIX: ROUTE_PREFIX,
    MAP_PICK_TOLERANCE_PX: MAP_PICK_TOLERANCE_PX,
    SWAPPED_ERROR_STATUSES: SWAPPED_ERROR_STATUSES,
    BACKDROP_VIEW: BACKDROP_VIEW,
    backdropOptions: backdropOptions,
    collapseAttribution: collapseAttribution,
    readPayload: readPayload,
    fitBoundsFor: fitBoundsFor,
    maxBoundsFor: maxBoundsFor,
    drawingCollection: drawingCollection,
    drawingSourceData: drawingSourceData,
    installRoute: installRoute,
    nextDropState: nextDropState,
    dropLabel: dropLabel,
    keepsFile: keepsFile,
    HIGHLIGHT_SOURCE: HIGHLIGHT_SOURCE,
    HIGHLIGHT_HALO: HIGHLIGHT_HALO,
    MARK_COLOUR: MARK_COLOUR,
    LEG_COLOURS: LEG_COLOURS,
    FADE_OPACITY: FADE_OPACITY,
    fadeRoute: fadeRoute,
    scaledOpacity: scaledOpacity,
    liftSourceData: liftSourceData,
    highlightData: highlightData,
    highlightRow: highlightRow,
    legAtSegment: legAtSegment,
    legAtLineSegment: legAtLineSegment,
    nearestSegment: nearestSegment,
    createLegSelection: createLegSelection,
    showLegCard: showLegCard,
    bindProfilePick: bindProfilePick,
    stepLeg: stepLeg,
    bindProfileKeys: bindProfileKeys,
    saveFile: saveFile,
    MARK_SOURCE: MARK_SOURCE,
    PLAY_MS: PLAY_MS,
    showCard: showCard,
    blockAt: blockAt,
    leaderBand: leaderBand,
    leaderPaths: leaderPaths,
    positionAt: positionAt,
    pointOnLine: pointOnLine,
    markData: markData,
    elapsedLabel: elapsedLabel,
    clockLabel: clockLabel,
    timelineTicks: timelineTicks,
    drawTimeline: drawTimeline,
    SQUEEZED_STOP_PX: SQUEEZED_STOP_PX,
    squeezedStopWidth: squeezedStopWidth,
    timelineLayout: timelineLayout,
    mixLayout: mixLayout,
    placeTimeline: placeTimeline,
    timelineX: timelineX,
    skipStop: skipStop,
    movingSeconds: movingSeconds,
    clockAtMoving: clockAtMoving,
    lastLegEnd: lastLegEnd,
    createPlayback: createPlayback,
    MIN_LEG_MAX_M: MIN_LEG_MAX_M,
    nextMinLeg: nextMinLeg,
    trimWindow: trimWindow,
    trimKeep: trimKeep,
    keepWindow: keepWindow,
    createTrim: createTrim,
    bindFreshFile: bindFreshFile,
    confirmStartAgain: confirmStartAgain,
    movesFocus: movesFocus,
  });
})();
