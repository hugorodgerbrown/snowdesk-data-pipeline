/*
 * static/js/rest_zones_core.js — the pure half of the "Wildlife rest zones"
 * map layer (SNOW-1384, behind the `route_drawing` flag).
 *
 * The zones are /api/rest-zones.geojson: FOEN's polygons for one rectangle,
 * each carrying whether it is legally binding (`binding`) and whether its
 * protected period covers the map's day (`in_force`, decided on the server
 * from `?d=`). rest_zones.js draws them and opens a sheet on a tap; this
 * module holds what that needs and touches neither the DOM nor the map.
 *
 * HOW A ZONE IS DRAWN. A binding zone is filled and outlined in red, a
 * recommended one in amber, more faintly. A zone out of its period is
 * drawn too, muted, so a reader planning a later day still sees where it
 * is. Every zone keeps a fill, faint or not: a tap anywhere inside one is
 * what opens it, and MapLibre answers a tap only from what a layer paints.
 *
 * ONE ZONE OPEN (Hugo, 2026-12-04). The zone whose sheet is open is lit
 * and every other zone fades, the rule a selected route follows
 * (route_drawing_core.js `selectionPaint`, which applies the fade). The
 * open zone is drawn at its in-force strength even out of its period, so
 * it stands out from the faded zones round it; the sheet says whether it
 * is protected that day. Only the zones fade: routes and tours stay as
 * they are, and an open route never fades the zones, which are binding.
 * A leader joins the sheet to the zone (sheet_leader.js), to where it was
 * tapped or, when the sheet covers that, to its outline nearest there
 * (`leaderPoints`).
 *
 * Exports (frozen `self.pwaRestZonesCore`):
 *
 *   MINZOOM              — the zoom the zones are drawn and loaded from
 *   MAX_SPAN_DEG         — the widest rectangle the endpoint answers
 *   LOAD_PAD_DEG         — how far past the view a load reaches
 *   SWISS_BOX            — the rectangle every zone sits inside
 *   clip(bounds)         — the part of a view over SWISS_BOX, or null
 *   loadBox(bounds)      — the rectangle to load for a view, or null
 *   covers(box, bounds)  — whether a loaded rectangle holds a view
 *   dataUrl(base, box, date) — the endpoint URL for a rectangle and a day
 *   fillPaint()          — the fill layer's paint
 *   linePaint()          — the outline layer's paint
 *   selectionLayers(fillId, lineId) — the two layers as `selectionPaint`
 *                          takes them, with the open zone's lit opacities
 *   pickZone(features)   — the zone a tap opens, or null
 *   leaderPoints(tap, geometry, max) — where the sheet's leader may end,
 *                          best first: the tap, then every outline point,
 *                          nearest it first
 */

// @ts-check

(function () {
  'use strict';

  /** From here the zones are drawn, loaded and tapped (z10, Hugo, 3 Nov 2026). */
  const MINZOOM = 10;

  /**
   * The widest rectangle the endpoint answers, in degrees each way: enough
   * for SWISS_BOX padded, so the staff "Tune the overlays" panel can draw
   * every zone at once from z4. Mirrors REST_ZONES_MAX_SPAN_DEG (api.py).
   */
  const MAX_SPAN_DEG = 5.0;

  /**
   * Switzerland's extent with a margin, west, south, east, north: FOEN's
   * zones are all inside it, so a load never needs to reach past it.
   *
   * @type {Readonly<[number, number, number, number]>}
   */
  const SWISS_BOX = Object.freeze([5.8, 45.7, 10.6, 47.9]);

  /** A load reaches this far past each edge of the view, in degrees. */
  const LOAD_PAD_DEG = 0.05;

  // MapLibre paint cannot read a CSS custom property, so the colours are
  // literals here. Red for a zone the law closes, amber for one FOEN only
  // asks walkers to keep out of. Mirrored as --color-rest-binding and
  // --color-rest-recommended in src/css/main.css for the map legend's key.
  const BINDING_COLOUR = '#c62828';
  const RECOMMENDED_COLOUR = '#e08a00';

  /**
   * @typedef {[number, number, number, number]} Box
   * @typedef {{id?: (string|number), properties?: ?Object<string, any>}} ZoneFeature
   */

  /**
   * The rectangle to load for a view: padded on every side, so a small pan
   * needs no new request, and rounded outward to the pad, so two near views
   * ask the same URL. The padding gives way first when the view is near the
   * endpoint's limit; a view wider than the limit loads nothing.
   *
   * @param {Box} bounds The view, west, south, east, north.
   * @returns {?Box}
   */
  function loadBox(bounds) {
    const fits = (/** @type {Box} */ b) =>
      b[2] - b[0] <= MAX_SPAN_DEG && b[3] - b[1] <= MAX_SPAN_DEG;
    for (const [step, pad] of [[LOAD_PAD_DEG, 1], [LOAD_PAD_DEG, 0], [0.001, 0]]) {
      const down = (/** @type {number} */ v) => Math.floor(v / step - pad) * step;
      const up = (/** @type {number} */ v) => Math.ceil(v / step + pad) * step;
      const round = (/** @type {number} */ v) => Math.round(v * 1000) / 1000;
      /** @type {Box} */
      const box = [
        round(down(bounds[0])),
        round(down(bounds[1])),
        round(up(bounds[2])),
        round(up(bounds[3])),
      ];
      if (fits(box)) return box;
    }
    return null;
  }

  /**
   * The part of a view over SWISS_BOX, or null when the view misses it.
   * What is loaded, and what a loaded rectangle must cover, is this part.
   *
   * @param {Box} bounds The view, west, south, east, north.
   * @returns {?Box}
   */
  function clip(bounds) {
    /** @type {Box} */
    const box = [
      Math.max(bounds[0], SWISS_BOX[0]),
      Math.max(bounds[1], SWISS_BOX[1]),
      Math.min(bounds[2], SWISS_BOX[2]),
      Math.min(bounds[3], SWISS_BOX[3]),
    ];
    return box[0] < box[2] && box[1] < box[3] ? box : null;
  }

  /**
   * Whether a loaded rectangle holds the whole of a view.
   *
   * @param {?Box} box What was loaded, or null.
   * @param {Box} bounds The view.
   * @returns {boolean}
   */
  function covers(box, bounds) {
    return !!box
      && box[0] <= bounds[0] && box[1] <= bounds[1]
      && box[2] >= bounds[2] && box[3] >= bounds[3];
  }

  /**
   * The endpoint URL for one rectangle on one day.
   *
   * @param {string} base api:rest_zones_geojson.
   * @param {Box} box The rectangle.
   * @param {?string} date The map's day, YYYY-MM-DD; omitted, the server
   *   answers for today.
   * @returns {string}
   */
  function dataUrl(base, box, date) {
    const sep = base.includes('?') ? '&' : '?';
    const day = date ? '&d=' + encodeURIComponent(date) : '';
    return base + sep + 'bbox=' + box.join(',') + day;
  }

  /** Fill opacity in force: a binding zone stronger than a recommended one. */
  const FILL_BINDING = 0.22;
  const FILL_RECOMMENDED = 0.12;
  /** Fill opacity out of its period: faint, never zero (a tap needs paint). */
  const FILL_OUT_OF_PERIOD = 0.06;
  /** Outline opacity in force, and out of its period. */
  const LINE_IN_FORCE = 0.9;
  const LINE_OUT_OF_PERIOD = 0.35;

  /** @returns {any} The colour expression: red when binding, else amber. */
  function colour() {
    return ['case', ['==', ['get', 'binding'], true], BINDING_COLOUR, RECOMMENDED_COLOUR];
  }

  /**
   * The fill: a binding zone in force the strongest, a recommended zone
   * fainter, and either one out of its period fainter still.
   *
   * @returns {Object<string, any>}
   */
  function fillPaint() {
    return {
      'fill-color': colour(),
      'fill-opacity': ['case', ['!=', ['get', 'in_force'], true], FILL_OUT_OF_PERIOD, inForceFill()],
    };
  }

  /** @returns {any} The fill opacity of a zone in force. */
  function inForceFill() {
    return ['case', ['==', ['get', 'binding'], true], FILL_BINDING, FILL_RECOMMENDED];
  }

  /**
   * The outline: solid and opaque in force, faded out of its period.
   *
   * @returns {Object<string, any>}
   */
  function linePaint() {
    return {
      'line-color': colour(),
      'line-width': ['interpolate', ['linear'], ['zoom'], MINZOOM, 1, 15, 2.5],
      'line-opacity': ['case', ['==', ['get', 'in_force'], true], LINE_IN_FORCE, LINE_OUT_OF_PERIOD],
    };
  }

  /**
   * The fill and outline layers as route_drawing_core.js `selectionPaint`
   * takes them: their own paint, which every zone but the open one fades
   * from, and `lit`, the open zone's opacities, those of a zone in force.
   *
   * @param {string} fillId The fill layer's id.
   * @param {string} lineId The outline layer's id.
   * @returns {Array<{id: string, type: string, paint: Object<string, any>, lit: Object<string, any>}>}
   */
  function selectionLayers(fillId, lineId) {
    return [
      { id: fillId, type: 'fill', paint: fillPaint(), lit: { 'fill-opacity': inForceFill() } },
      { id: lineId, type: 'line', paint: linePaint(), lit: { 'line-opacity': LINE_IN_FORCE } },
    ];
  }

  /**
   * The zone a tap opens: the topmost one under it. queryRenderedFeatures
   * answers topmost first, and a zone's outline and fill both answer for
   * the same zone. Keyed on `properties.uuid`: MapLibre drops a Feature's
   * string id, so the source promotes the uuid property instead.
   *
   * @param {?Array<ZoneFeature>} features What the tap landed on.
   * @returns {?ZoneFeature}
   */
  function pickZone(features) {
    if (!Array.isArray(features)) return null;
    for (const feature of features) {
      if (feature && feature.properties && feature.properties.uuid) return feature;
    }
    return null;
  }

  /**
   * Every vertex of a zone's Polygon or MultiPolygon, holes included.
   *
   * @param {?{type: string, coordinates: any}} geometry
   * @returns {Array<Array<number>>} [lng, lat] pairs.
   */
  function vertices(geometry) {
    if (!geometry || !Array.isArray(geometry.coordinates)) return [];
    let polygons = [];
    if (geometry.type === 'Polygon') polygons = [geometry.coordinates];
    else if (geometry.type === 'MultiPolygon') polygons = geometry.coordinates;
    /** @type {Array<Array<number>>} */
    const out = [];
    for (const polygon of polygons) {
      for (const ring of polygon || []) {
        for (const point of ring || []) {
          if (Array.isArray(point) && point.length >= 2) out.push([point[0], point[1]]);
        }
      }
    }
    return out;
  }

  /**
   * Where the zone sheet's leader may end, best first: where the zone was
   * tapped, then the points of its outline, nearest that first, so a tap
   * the sheet opens over still has a point of the same zone to go to.
   * The whole outline is offered, not only its neighbourhood of the tap: a
   * sheet can cover every vertex near the tap and leave the zone's far
   * side in view (Codex on #1857). It is sorted once, when the zone opens.
   * Distances are on the ground, the longitude scaled by the latitude.
   *
   * @param {?Array<number>} tap The tap's [lng, lat], or null.
   * @param {?{type: string, coordinates: any}} geometry The zone's.
   * @param {number} [max] How many outline points to offer; all of them
   *   when unset.
   * @returns {Array<Array<number>>}
   */
  function leaderPoints(tap, geometry, max) {
    const limit = typeof max === 'number' ? max : Infinity;
    const outline = vertices(geometry);
    if (!tap) return outline.slice(0, limit);
    const scale = Math.cos((tap[1] * Math.PI) / 180);
    /** @param {Array<number>} p */
    const away = (p) => ((p[0] - tap[0]) * scale) ** 2 + (p[1] - tap[1]) ** 2;
    const nearest = outline
      .map((p) => ({ p, d: away(p) }))
      .sort((a, b) => a.d - b.d)
      .slice(0, limit)
      .map((entry) => entry.p);
    return [tap].concat(nearest);
  }

  self.pwaRestZonesCore = Object.freeze({
    MINZOOM: MINZOOM,
    SWISS_BOX: SWISS_BOX,
    clip: clip,
    MAX_SPAN_DEG: MAX_SPAN_DEG,
    LOAD_PAD_DEG: LOAD_PAD_DEG,
    BINDING_COLOUR: BINDING_COLOUR,
    RECOMMENDED_COLOUR: RECOMMENDED_COLOUR,
    loadBox: loadBox,
    covers: covers,
    dataUrl: dataUrl,
    fillPaint: fillPaint,
    linePaint: linePaint,
    selectionLayers: selectionLayers,
    pickZone: pickZone,
    leaderPoints: leaderPoints,
  });
})();
