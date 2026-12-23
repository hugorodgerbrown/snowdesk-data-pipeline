/*
 * static/js/route_legs_core.js — drawing a saved route as its legs and the
 * transitions between them (SNOW-1017).
 *
 * SNOW-910 painted each owned route in 25 m slope-class segments. On a real
 * track that is a textured line, and the reader had to zoom in to learn
 * anything from it. This module is what replaced it: one LineString per
 * leg, a climb or a descent, and one numbered point at each transition.
 * The reasoning is docs/decisions/legs-not-slope-classes-on-the-map.md.
 *
 * THE GEOMETRY IS THE ROUTE'S OWN. Each wire leg (apps/routes/services/
 * leg_wire.py) carries two index pairs: `from`/`to` into the slope
 * record's segments, which the cursor and the rails are keyed on, and
 * `point_from`/`point_to` into the feature's own coordinates — the stored
 * vertices, merged with the slope record's boundaries when the server has
 * terrain heights for them (SNOW-1043) — which is what a leg is sliced out
 * of here. The feature's coordinates rather than the
 * slope record's 25 m points, because an unsampled route has no slope
 * record and still has legs — a leg is a fact about the geometry. Adjacent
 * legs SHARE their seam point, so the lines meet with no gap.
 *
 * A PENDING ROUTE IS CUT LIKE ANY OTHER (SNOW-1218). A followed share
 * was drawn as one teal dash saying "this one is not yours yet" until
 * 2026-10-24; now a shared route reads exactly as the sharer's does, and
 * the panel's Save is what says it is not yours yet. A pending route has
 * no `uuid` — a non-owner is never handed one — so its features carry
 * the share's `token` instead, and a tap resolves back to it by that.
 *
 * A ROUTE WHOSE LEGS CANNOT ALL BE SLICED DRAWS FLAT. An overlay payload
 * cached before SNOW-1017 carries `legs` without point indices. map.js's
 * flat-line filter tests the presence of `legs`, so such a route would
 * leave the flat line and draw no legs — invisible. `withDrawableLegs`
 * is the answer: the copy of the payload handed to the `routes` source
 * has `legs` removed from any route `hasDrawableLegs` rejects, so the
 * flat line keeps it. `legCollection` and `transitionCollection` apply
 * the same test, so a route is drawn one way or the other, never both
 * and never neither.
 *
 * Hex literals rather than CSS variables: MapLibre paint properties take
 * literal colours and cannot reference a custom property. Each names the
 * token it mirrors, the convention `route_slope_core.js` follows.
 *
 * Every function here is pure.
 *
 * Exports (frozen `self.pwaRouteLegsCore`):
 *
 *   LEG_CLIMB_COLOUR          — a climbing leg's line
 *   LEG_DESCENT_COLOUR        — a descending leg's line
 *   SAC_CLIMB_COLOUR          — an SAC tour's way up, and its climbing legs
 *   SAC_DESCENT_COLOUR        — an SAC tour's way down, and its descending legs
 *   legCollection(fc)         — one LineString per leg,
 *                               `{uuid | token, i, climbing}`
 *   transitionCollection(fc)  — one Point per transition,
 *                               `{uuid | token, n, climbing}`
 *   slopeSegmentCollection(fc) — every slope-class segment off a lift,
 *                               tagged with its leg's `i` and `climbing`
 *   hasDrawableLegs(f)        — whether every leg of a route can be sliced
 *   withDrawableLegs(fc)      — the payload with undrawable `legs` removed,
 *                               for the flat line's source; a kept line
 *                               with gaps as a MultiLineString
 *   breaksOf(properties)      — a kept line's gaps, vertex indices (SNOW-1732)
 *   gapsOf(slope)             — the slope segments standing for them
 *   splitAtBreaks(coords, breaks) — the coordinates, one line per stretch
 *
 * ## A kept line with gaps (SNOW-1732)
 *
 * A route an owner kept several windows of is one line with gaps: its
 * Feature carries `breaks`, the index of each stretch's first vertex
 * after a gap, and its `slope` carries `gaps`, the one segment standing
 * for each. Nothing is drawn across a gap: the flat line's source holds
 * the stretches as a MultiLineString (`withDrawableLegs`), each leg lies on
 * one stretch already (the server cuts them per stretch), and a gap's
 * slope segment is left out (`slopeSegmentCollection`). A line with no
 * `breaks` is drawn exactly as before.
 */

// @ts-check

(function () {
  'use strict';

  /**
   * A climbing leg's colour. Mirrors `--color-route-rail-climb` in
   * `src/css/main.css`, so a leg on the map is the colour of the same leg
   * on the rail below it. Slate since SNOW-1019, which swapped the two to
   * match the rail mockup; the climb stays DASHED, which is the cue for a
   * reader who cannot tell the colours apart.
   */
  const LEG_CLIMB_COLOUR = '#64748b';

  /**
   * A descending leg's colour. Mirrors `--color-route-rail-descent` in
   * `src/css/main.css`.
   */
  const LEG_DESCENT_COLOUR = '#c026d3';

  /**
   * An SAC tour's climbing colour, before it is saved (SNOW-1307). Mirrors
   * `--color-sac-climb`. SAC's own blue, so a reader's routes stand out
   * from the tours layer under them rather than drowning in it.
   */
  const SAC_CLIMB_COLOUR = '#1d4ed8';

  /**
   * An SAC tour's descending colour, before it is saved (SNOW-1307).
   * Mirrors `--color-sac-descent`.
   */
  const SAC_DESCENT_COLOUR = '#38bdf8';

  /**
   * One leg as it arrives on the wire. Every field is optional because it
   * arrives from a feature property and is checked rather than trusted.
   *
   * @typedef {object} WireLeg
   * @property {number} [i] The leg's 1-based number.
   * @property {number} [from] Its first slope segment, inclusive.
   * @property {number} [to] Its last slope segment, inclusive.
   * @property {boolean} [climbing] Whether it gains height.
   * @property {number} [point_from] Its first coordinate index.
   * @property {number} [point_to] Its last coordinate index, inclusive.
   */

  /**
   * @typedef {{type: string, features: Array<object>}} FeatureCollection
   */

  /**
   * An empty FeatureCollection, which is what every fallback has to be:
   * `setData` throws on a null.
   *
   * @returns {FeatureCollection}
   */
  function empty() {
    return { type: 'FeatureCollection', features: [] };
  }

  /**
   * Whether a value is a usable, non-negative integer index.
   *
   * @param {*} value The value to test.
   * @returns {boolean}
   */
  function isIndex(value) {
    return Number.isInteger(value) && value >= 0;
  }

  /**
   * Read a property that may arrive JSON-encoded: MapLibre hands a
   * feature's nested properties back as strings.
   *
   * @param {*} value
   * @returns {*} The parsed value, or null when it will not parse.
   */
  function parsed(value) {
    if (typeof value !== 'string') return value;
    try {
      return JSON.parse(value);
    } catch {
      return null;
    }
  }

  /**
   * A kept line's gaps (SNOW-1732): the index of each stretch's first
   * vertex after a gap, ascending; empty for a line with none.
   *
   * @param {*} properties A route feature's properties.
   * @returns {Array<number>}
   */
  function breaksOf(properties) {
    const breaks = parsed(properties && properties.breaks);
    if (!Array.isArray(breaks)) return [];
    return breaks.filter((b) => Number.isInteger(b) && b > 0).sort((a, b) => a - b);
  }

  /**
   * The slope segments standing for a kept line's gaps (SNOW-1732), which
   * hold no ground and are never drawn.
   *
   * @param {*} slope A route's wire `slope`, possibly JSON-encoded.
   * @returns {Array<number>}
   */
  function gapsOf(slope) {
    const record = parsed(slope);
    const gaps = record && record.gaps;
    return Array.isArray(gaps) ? gaps.filter((g) => Number.isInteger(g) && g >= 0) : [];
  }

  /**
   * A line's coordinates cut at its gaps: one line per stretch of two
   * points or more (SNOW-1732).
   *
   * @param {Array<*>} coordinates The line.
   * @param {Array<number>} breaks Its gaps, from `breaksOf`.
   * @returns {Array<Array<*>>} The stretches; the whole line when it has
   *   no gap.
   */
  function splitAtBreaks(coordinates, breaks) {
    if (!Array.isArray(coordinates)) return [];
    if (!breaks || !breaks.length) return [coordinates];
    const edges = [0, ...breaks.filter((b) => b < coordinates.length), coordinates.length];
    const parts = [];
    for (let i = 0; i + 1 < edges.length; i += 1) {
      const part = coordinates.slice(edges[i], edges[i + 1]);
      if (part.length >= 2) parts.push(part);
    }
    return parts;
  }

  /**
   * A route feature with its LineString cut at its gaps (SNOW-1732), or
   * the feature itself when it has none.
   *
   * @param {*} feature One route feature.
   * @returns {*}
   */
  function withStretches(feature) {
    const geometry = feature && feature.geometry;
    if (!geometry || geometry.type !== 'LineString') return feature;
    const breaks = breaksOf(feature.properties);
    if (!breaks.length) return feature;
    return Object.assign({}, feature, {
      geometry: {
        type: 'MultiLineString',
        coordinates: splitAtBreaks(geometry.coordinates, breaks),
      },
    });
  }

  /**
   * Whether every leg of one route feature can be sliced from its
   * coordinates.
   *
   * All or nothing: a route drawn with one leg missing would show a gap
   * that reads as a break in the track. `false` for a route with no legs
   * at all, and for any leg whose `point_from`/`point_to` are missing,
   * not integers, out of order or past the end of the geometry.
   *
   * @param {?{geometry?: any, properties?: any}} feature One route feature.
   * @returns {boolean}
   */
  function hasDrawableLegs(feature) {
    const properties = (feature && feature.properties) || {};
    const legs = properties.legs;
    const coordinates = feature && feature.geometry && feature.geometry.coordinates;
    if (!Array.isArray(legs) || !legs.length || !Array.isArray(coordinates)) return false;
    return legs.every((leg) => Boolean(leg) && slices(leg, coordinates));
  }

  /**
   * The routes payload with `legs` removed from every route whose legs
   * cannot be drawn.
   *
   * For the `routes` source only, whose flat-line filter tests the
   * presence of `legs`: a route that keeps the key there must be one the
   * leg layers draw. A shallow copy — the features that change are new
   * objects with new `properties`, the rest are the originals — so the
   * caller's payload, which the rail reads its legs from, is untouched.
   *
   * @param {?{features?: Array<any>}} geojson The routes FeatureCollection.
   * @returns {?{features?: Array<any>}} The copy, or `geojson` itself when
   *   it holds no features.
   */
  function withDrawableLegs(geojson) {
    if (!geojson || !Array.isArray(geojson.features)) return geojson;
    return Object.assign({}, geojson, {
      features: geojson.features.map((feature) => {
        const properties = feature && feature.properties;
        if (!properties || !('legs' in properties) || hasDrawableLegs(feature)) {
          // SNOW-1732: the flat line and its casing join no two stretches.
          return withStretches(feature);
        }
        const stripped = Object.assign({}, properties);
        delete stripped.legs;
        return withStretches(Object.assign({}, feature, { properties: stripped }));
      }),
    });
  }

  /**
   * What a route's drawn features carry to name it: its `uuid`, or a
   * pending share's `token` — which has no uuid, because a non-owner is
   * never handed one. Never both.
   *
   * @param {any} properties A route feature's properties.
   * @returns {{uuid?: string, token?: string}}
   */
  function routeIdentity(properties) {
    if (properties.uuid) return { uuid: String(properties.uuid) };
    if (properties.token) return { token: String(properties.token) };
    return {};
  }

  /**
   * The routes that carry legs, with the pieces each reader needs.
   *
   * @param {?{features?: Array<any>}} geojson The routes FeatureCollection.
   * @returns {Array<{identity: {uuid?: string, token?: string},
   *   coordinates: Array<Array<number>>, legs: Array<WireLeg>,
   *   lifts: Array<Array<number>>, sampled: boolean}>} `identity` is the
   *   route's `uuid`, or a pending share's `token`; `lifts` its rides'
   *   coordinate spans; `sampled` is whether the route has slope segments
   *   to draw.
   */
  function leggedRoutes(geojson) {
    const features = (geojson && geojson.features) || [];
    const routes = [];
    for (let i = 0; i < features.length; i += 1) {
      const feature = features[i] || {};
      const properties = feature.properties || {};
      if (!hasDrawableLegs(feature)) continue;
      const coordinates = feature.geometry.coordinates;
      const slopeCore = self.pwaRouteSlopeCore;
      routes.push({
        identity: routeIdentity(properties),
        coordinates: coordinates,
        legs: properties.legs,
        lifts: liftSpans(properties, coordinates.length),
        sampled: !!(slopeCore && slopeCore.segmentFeatures
          && slopeCore.segmentFeatures(feature).length),
      });
    }
    return routes;
  }

  /**
   * A route's lift rides as coordinate spans, `[point_from, point_to]`,
   * in order; none when `route_lifts_core.js` is not loaded.
   *
   * @param {any} properties A route feature's properties.
   * @param {number} count How many coordinates the route has.
   * @returns {Array<Array<number>>}
   */
  function liftSpans(properties, count) {
    const liftsCore = self.pwaRouteLiftsCore;
    if (!liftsCore || !liftsCore.ranges) return [];
    return liftsCore.ranges(properties)
      .filter((/** @type {any} */ lift) => isIndex(lift.point_from) && isIndex(lift.point_to)
        && lift.point_from < lift.point_to && lift.point_to < count)
      .map((/** @type {any} */ lift) => [lift.point_from, lift.point_to])
      .sort((/** @type {Array<number>} */ a, /** @type {Array<number>} */ b) => a[0] - b[0]);
  }

  /**
   * The parts of `coordinates[first..last]` off every lift ride.
   *
   * A ride is drawn as its own teal line (route_drawing_core.js
   * `liftLayers`), so the leg line stops at the bottom station and starts
   * again at the top one. Each part keeps at least one segment.
   *
   * @param {Array<*>} coordinates The route's coordinates.
   * @param {number} first The leg's first coordinate.
   * @param {number} last The leg's last coordinate, inclusive.
   * @param {Array<Array<number>>} lifts The route's `liftSpans`.
   * @returns {Array<Array<*>>} The parts, possibly none.
   */
  function offLift(coordinates, first, last, lifts) {
    const parts = [];
    let start = first;
    for (const [from, to] of lifts) {
      if (to <= start || from >= last) continue;
      if (from > start) parts.push(coordinates.slice(start, from + 1));
      start = Math.max(start, to);
    }
    if (start < last) parts.push(coordinates.slice(start, last + 1));
    return parts;
  }

  /**
   * Whether a wire leg's point indices slice a line out of `coordinates`.
   *
   * @param {WireLeg} leg The leg.
   * @param {Array<*>} coordinates The route's coordinates.
   * @returns {boolean}
   */
  function slices(leg, coordinates) {
    return isIndex(leg.point_from)
      && isIndex(leg.point_to)
      && /** @type {number} */ (leg.point_from) < /** @type {number} */ (leg.point_to)
      && /** @type {number} */ (leg.point_to) < coordinates.length;
  }

  /**
   * One LineString per leg of every route.
   *
   * Sliced `coordinates[point_from..point_to]`, both ends inclusive, so a
   * leg's last coordinate is the next leg's first. Properties are the
   * owning route's `uuid`, or a pending share's `token` — a tap on a leg
   * resolves back to its route —
   * the leg's number `i`, and `climbing`, which picks the layer. `sampled: true`
   * marks a leg whose route has slope segments to draw: from z14 the map
   * paints those instead of the leg's core, and a leg without the flag
   * keeps its core at every zoom, so a route the sampler has not reached
   * does not lose its line.
   *
   * @param {?{features?: Array<any>}} geojson The routes FeatureCollection.
   * @returns {FeatureCollection} The legs, possibly none.
   */
  function legCollection(geojson) {
    const out = empty();
    const routes = leggedRoutes(geojson);
    for (let r = 0; r < routes.length; r += 1) {
      const route = routes[r];
      for (let j = 0; j < route.legs.length; j += 1) {
        const leg = route.legs[j] || {};
        if (!slices(leg, route.coordinates)) continue;
        const parts = offLift(
          route.coordinates,
          /** @type {number} */ (leg.point_from),
          /** @type {number} */ (leg.point_to),
          route.lifts,
        );
        if (!parts.length) continue;
        out.features.push({
          type: 'Feature',
          geometry: parts.length === 1
            ? { type: 'LineString', coordinates: parts[0] }
            : { type: 'MultiLineString', coordinates: parts },
          properties: Object.assign(
            { i: leg.i, climbing: leg.climbing === true },
            route.identity,
            route.sampled ? { sampled: true } : {},
          ),
        });
      }
    }
    return out;
  }

  /**
   * One numbered Point at each transition of every route.
   *
   * A transition is where leg 2 onwards starts, so a route with n legs has
   * n − 1 markers numbered 1 to n − 1 in track order, and a single-leg
   * route has none. Each carries the owning route's `uuid` (or a pending
   * share's `token`) and the
   * `climbing` flag of the leg it opens, which colours the marker.
   *
   * @param {?{features?: Array<any>}} geojson The routes FeatureCollection.
   * @returns {FeatureCollection} The markers, possibly none.
   */
  function transitionCollection(geojson) {
    const out = empty();
    const routes = leggedRoutes(geojson);
    for (let r = 0; r < routes.length; r += 1) {
      const route = routes[r];
      let n = 0;
      for (let j = 1; j < route.legs.length; j += 1) {
        const leg = route.legs[j] || {};
        n += 1;
        if (!isIndex(leg.point_from)) continue;
        const point = route.coordinates[/** @type {number} */ (leg.point_from)];
        if (!Array.isArray(point) || point.length < 2) continue;
        out.features.push({
          type: 'Feature',
          geometry: { type: 'Point', coordinates: [point[0], point[1]] },
          properties: Object.assign(
            { n: n, climbing: leg.climbing === true },
            route.identity,
          ),
        });
      }
    }
    return out;
  }

  /**
   * The slope-class segments of every route, each tagged with the
   * number (`i`) and `climbing` flag of the leg it lies in.
   *
   * What the map paints a route's core with from ROUTE_SLOPE_MINZOOM
   * (docs/decisions/legs-not-slope-classes-on-the-map.md, 2026-09-30).
   *
   * A route drawn FLAT — no legs, or legs `hasDrawableLegs` rejects —
   * gets neither `climbing` nor `i` on its segments: it has no leg to tag
   * them with.
   *
   * The segments are `route_slope_core.js`'s: `segmentFeatures` emits one
   * feature per entry of `slope.angles`, in order, so a segment's position
   * in its output IS its sample index — the index space the legs' `from`
   * and `to` are in.
   *
   * Empty when `route_slope_core.js` is not loaded: the classes are an
   * addition to the leg lines, and a missing core should cost them only.
   *
   * A gap's segment (`slope.gaps`, SNOW-1732) is left out: it joins two
   * stretches of a kept line across ground nobody kept.
   *
   * A segment on a lift ride (`lift_ranges`, SNOW-994) is left out: the
   * steepness of the ground under a gondola says nothing about the ride,
   * so a lift keeps the look it has below z14, its leg line with the teal
   * lift line over it, at every zoom. Every segment is kept when
   * `route_lifts_core.js` is not loaded.
   *
   * @param {?{features?: Array<any>}} geojson The routes FeatureCollection.
   * @returns {FeatureCollection} The segments, possibly none.
   */
  function slopeSegmentCollection(geojson) {
    const out = empty();
    const slopeCore = self.pwaRouteSlopeCore;
    if (!slopeCore || !slopeCore.segmentFeatures) return out;
    const liftsCore = self.pwaRouteLiftsCore;
    const features = (geojson && geojson.features) || [];
    for (let r = 0; r < features.length; r += 1) {
      const properties = (features[r] && features[r].properties) || {};
      /** @type {Array<WireLeg>} */
      const legs = Array.isArray(properties.legs) && hasDrawableLegs(features[r])
        ? properties.legs
        : [];
      const lifts = liftsCore && liftsCore.ranges ? liftsCore.ranges(properties) : [];
      // SNOW-1732: a gap's segment holds no ground, and is not drawn.
      const gaps = gapsOf(properties.slope);
      const segments = slopeCore.segmentFeatures(features[r]);
      for (let index = 0; index < segments.length; index += 1) {
        if (lifts.length && liftsCore.rangeAt(lifts, index)) continue;
        if (gaps.includes(index)) continue;
        const segment = segments[index];
        const leg = legs.find(
          (candidate) => candidate
            && typeof candidate.from === 'number'
            && typeof candidate.to === 'number'
            && candidate.from <= index
            && index <= candidate.to,
        );
        out.features.push({
          type: 'Feature',
          geometry: segment.geometry,
          properties: Object.assign(
            {},
            segment.properties,
            leg ? { i: leg.i, climbing: leg.climbing === true } : {},
          ),
        });
      }
    }
    return out;
  }

  self.pwaRouteLegsCore = Object.freeze({
    LEG_CLIMB_COLOUR: LEG_CLIMB_COLOUR,
    LEG_DESCENT_COLOUR: LEG_DESCENT_COLOUR,
    SAC_CLIMB_COLOUR: SAC_CLIMB_COLOUR,
    SAC_DESCENT_COLOUR: SAC_DESCENT_COLOUR,
    legCollection: legCollection,
    transitionCollection: transitionCollection,
    slopeSegmentCollection: slopeSegmentCollection,
    hasDrawableLegs: hasDrawableLegs,
    withDrawableLegs: withDrawableLegs,
    breaksOf: breaksOf,
    gapsOf: gapsOf,
    splitAtBreaks: splitAtBreaks,
  });
})();
