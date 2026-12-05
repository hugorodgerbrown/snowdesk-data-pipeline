/*
 * static/js/map_weather_core.js — pure helpers for the map Weather overlay
 * (SNOW-761).
 *
 * `installWeatherLayer` in map.js needs a real MapLibre `map`, so it isn't
 * unit-tested directly — but nothing it does on a scrubber date change has
 * anything to do with MapLibre. It is a pure transform from the days-keyed
 * GeoJSON payload (`/api/weather.geojson`) onto the flat
 * `icon`/`label` feature properties a symbol layer's data-driven
 * expressions (`['get', 'icon']`, `['get', 'label']`) can read. That lives
 * here so it is covered by `tests/js/test_map_weather_core.js`, following
 * the same split as `choropleth_core.js` / `scrubber_core.js`.
 *
 * Because the payload carries the WHOLE forecast window, map.js never
 * re-fetches on `snowdesk:date-changed` — it re-projects the already-fetched
 * FeatureCollection in memory and calls `source.setData()`.
 *
 * Three things this module owns that the old one did not:
 *
 *   1. THE ICON IS SERVED, NOT DERIVED. Each day in the feed carries its
 *      `icon` filename beside the WMO `code` and the day's max temperature
 *      (SNOW-1343). The code → icon table is the weather service's
 *      (`apps/ingest/normalise/weather_icons.py`), which stores each
 *      forward day's bucket; the server turns it into a filename. This
 *      module used to carry a mirror of that table, held to it by a parity
 *      test — one table now, so nothing to drift. A day with no `icon`
 *      falls back to `'cloudy.svg'`, the server's own neutral default.
 *
 *      Where the set draws a day/night pair the server always serves the
 *      DAY variant. A map symbol summarises a whole calendar day — a daily
 *      maximum temperature and a daily condition — so switching every
 *      station on the map to night icons because the reader happens to be
 *      up late says something about the reader, not about the day. The
 *      server-rendered panels, which show one place at a time, still make
 *      the day/night call (`is_day`).
 *
 *   2. THE LABEL IS THE SYMBOL, CAPTIONED. The WMO condition icon leads,
 *      the temperature sits under it, and the station's ground elevation
 *      sits under that as a second line behind an elevation mark
 *      (`formatElevation`, `elevationMarkFor`): two degrees at 1500 m and
 *      two degrees at 3000 m describe different weeks, and on a map showing
 *      both at once the number alone misleads. It is `Location.elevation_m`,
 *      not the freezing level, which has never been on the map. A station
 *      with no resolved elevation shows the temperature alone. Elevation
 *      also drives the cluster collapse below.
 *
 *   3. CLUSTERING COLLAPSES TO THE LOWEST STATION, and it is a pure
 *      transform here rather than MapLibre `clusterProperties`. MapLibre's
 *      cluster accumulators do `min`/`max` on numbers but have no argmin —
 *      "the icon belonging to the lowest member" is not expressible as a
 *      cluster property at all. Lowest, not nearest-to-centre, because the
 *      valley station is the one a reader recognises and the one whose
 *      freezing level actually decides whether it is raining where they
 *      parked. One exception: a resort's own point outranks every point
 *      that is not one, so zooming out never swaps a resort a reader looks
 *      for by name (Zermatt) for an unnamed region centroid below it.
 *
 * Deliberately dependency-free: every export is a pure function of its
 * arguments, no module-scope state, no MapLibre/DOM reference.
 *
 * Attached to `window` (not `self`) — like `scrubber_core.js`, every
 * consumer is a page script; there is no service-worker context to share
 * with.
 *
 * Public API — attached to `window.pwaWeatherCore`:
 *
 *   formatElevation(elevationM)
 *     The station's ground elevation as the label's second line.
 *
 *   formatElevationBreak(elevationM) / elevationMarkFor(elevationM)
 *     The line break before it, and the id of the mark that says the
 *     metre value is a height — both empty when there is no elevation.
 *     Separate properties because a `format` section cannot be inserted
 *     into the middle of another one; see formatElevationBreak.
 *
 *   formatTemp(tmax)
 *     The day's max temperature → the label's caption, e.g. `'4°'`.
 *     Returns `''` when there is no finite reading, so MapLibre draws the
 *     symbol alone rather than a stray character.
 *   projectFeatureForDate(feature, dateKey)
 *   projectFeatureCollectionForDate(featureCollection, dateKey)
 *     Project the `days` dict onto flat `icon`/`label` properties for one
 *     date. A feature with no entry for `dateKey` projects to `icon: ''`,
 *     which the layer's own filter drops entirely.
 *   forecastWindowDates(featureCollection)
 *   isDateInForecastWindow(dateKey, featureCollection)
 *     The payload's date coverage, and membership in it.
 *   iconFilenamesForPayload(featureCollection)
 *     The exact set of icon filenames the payload needs rasterised, so a
 *     re-register after a basemap `setStyle` never decodes an icon nothing
 *     draws.
 *   collapseToLowest(featureCollection, radiusDegrees, dateKey)
 *     Cluster overlapping stations and keep the LOWEST of each — see (3).
 *   markResortPins(featureCollection, resortCollection)
 *     Flag the stations that stand on a drawn resort pin, so the layer
 *     sets the symbol beside the pin and a tap opens the resort rather
 *     than a second sheet for the same place; name every resort's
 *     station, drawn or not.
 */

(function () {
  'use strict';

  // The server's own neutral default, for a day served without an icon.
  var DEFAULT_ICON = 'cloudy.svg';

  // The registered MapLibre image id of the elevation mark. Declared here
  // rather than in map.js because the projection below writes it into every
  // feature and the layer reads it back — the two have to agree on the
  // string, and this module is the one both of them already import.
  var ELEVATION_MARK_ID = 'weather-elevation-mark';

  /**
   * A feed day → its weather SVG basename.
   *
   * The server names the file (SNOW-1343); this only guards against a day
   * without one, so a malformed entry still draws a neutral symbol.
   *
   * @param {{icon?: string}|null|undefined} day
   * @returns {string} e.g. `'light_snow.svg'`, `'clear-day.svg'`;
   *   `'cloudy.svg'` for a day with no icon.
   */
  function iconForDay(day) {
    var icon = day && day.icon;
    return typeof icon === 'string' && icon !== '' ? icon : DEFAULT_ICON;
  }

  /**
   * The temperature alone, as its own label line.
   *
   * Its own field rather than part of a combined string, so the layer can
   * hold it down with `font-scale` while the inline symbol grows with
   * `text-size`. That is how the icon leads without a bold face — one is
   * not guaranteed by whatever glyph endpoint the active basemap uses.
   *
   * @param {number|null|undefined} tmax Day's max temperature, °C.
   * @returns {string} e.g. `'21°'`, or `''` when there is no reading.
   */
  function formatTemp(tmax) {
    if (typeof tmax !== 'number' || !Number.isFinite(tmax)) return '';
    return Math.round(tmax) + '°';
  }

  /**
   * The station's ground elevation, as the label's second line.
   *
   * NO LEADING NEWLINE — see `formatElevationBreak`, which owns it. The
   * break used to live in this string, until the elevation gained a mark
   * that has to sit BETWEEN the break and the value; a section cannot be
   * inserted into the middle of another section's text.
   *
   * @param {number|null|undefined} elevationM Station elevation, metres.
   * @returns {string} e.g. `'3328 m'`, or `''` when unresolved.
   */
  function formatElevation(elevationM) {
    if (typeof elevationM !== 'number' || !Number.isFinite(elevationM)) return '';
    return Math.round(elevationM) + ' m';
  }

  /**
   * The line break before the elevation — its own label property.
   *
   * A `format` expression is fixed at style time: there is no way to add or
   * drop a section per feature, so every section renders for every symbol
   * and the only lever is what each one CONTAINS. A station with no
   * resolved elevation therefore has to contribute an empty break, an
   * empty mark and an empty value — three empty strings, which render as
   * nothing — rather than three sections the layer could omit. Put the
   * break in the value instead and the empty case leaves a blank second
   * line, which shifts the whole label off the point it is labelling.
   *
   * @param {number|null|undefined} elevationM Station elevation, metres.
   * @returns {string} `'\n'`, or `''` when there is no elevation to break for.
   */
  function formatElevationBreak(elevationM) {
    return formatElevation(elevationM) === '' ? '' : '\n';
  }

  /**
   * The mark that says the metre value is a HEIGHT, not a distance.
   *
   * Returns an image id for the layer's inline `image` section, or `''`
   * when there is no elevation — an empty id draws nothing, the same
   * mechanism `icon` uses for a day with no reading.
   *
   * @param {number|null|undefined} elevationM Station elevation, metres.
   * @returns {string} The registered image id, or `''`.
   */
  function elevationMarkFor(elevationM) {
    return formatElevation(elevationM) === '' ? '' : ELEVATION_MARK_ID;
  }

  /**
   * Project one Feature's `days[dateKey]` entry onto flat properties.
   *
   * @param {{type: string, geometry: Object, properties: Object}} feature
   * @param {string} dateKey ISO date, e.g. `'2026-08-30'`.
   * @returns {{type: string, geometry: Object, properties: Object}} A new
   *   Feature — the input is never mutated.
   */
  function projectFeatureForDate(feature, dateKey) {
    var properties = (feature && feature.properties) || {};
    var days = properties.days || {};
    var day = days[dateKey] || null;
    var newProperties = Object.assign({}, properties, {
      icon: day ? iconForDay(day) : '',
      label_temp: day ? formatTemp(day.tmax) : '',
      label_break: day ? formatElevationBreak(properties.elevation_m) : '',
      elev_mark: day ? elevationMarkFor(properties.elevation_m) : '',
      label_elev: day ? formatElevation(properties.elevation_m) : '',
      // Filled in by markResortPins for a station on a resort pin.
      label_name: '',
    });
    return Object.assign({}, feature, { properties: newProperties });
  }

  /**
   * Project every Feature in a FeatureCollection for one date.
   *
   * @param {{type: string, features: Array<Object>}|null|undefined} featureCollection
   * @param {string} dateKey ISO date, e.g. `'2026-08-30'`.
   * @returns {{type: string, features: Array<Object>}} A new
   *   FeatureCollection — the input is never mutated.
   */
  function projectFeatureCollectionForDate(featureCollection, dateKey) {
    var features = (featureCollection && featureCollection.features) || [];
    return {
      type: 'FeatureCollection',
      features: features.map(function (feature) {
        return projectFeatureForDate(feature, dateKey);
      }),
    };
  }

  /**
   * The sorted, deduplicated union of every date key across every feature.
   *
   * @param {{type: string, features: Array<Object>}|null|undefined} featureCollection
   * @returns {string[]} Ascending ISO date strings.
   */
  function forecastWindowDates(featureCollection) {
    var features = (featureCollection && featureCollection.features) || [];
    var seen = Object.create(null);
    for (var i = 0; i < features.length; i++) {
      var days = (features[i].properties && features[i].properties.days) || {};
      var keys = Object.keys(days);
      for (var j = 0; j < keys.length; j++) {
        seen[keys[j]] = true;
      }
    }
    return Object.keys(seen).sort();
  }

  /**
   * True when `dateKey` is inside the payload's forecast window.
   *
   * @param {string} dateKey ISO date, e.g. `'2026-08-30'`.
   * @param {{type: string, features: Array<Object>}|null|undefined} featureCollection
   * @returns {boolean}
   */
  function isDateInForecastWindow(dateKey, featureCollection) {
    return forecastWindowDates(featureCollection).indexOf(dateKey) !== -1;
  }

  /**
   * The sorted, deduplicated set of icon filenames the payload references.
   *
   * @param {{type: string, features: Array<Object>}|null|undefined} featureCollection
   * @returns {string[]} Sorted icon filenames, e.g. `['clear-day.svg', ...]`.
   */
  function iconFilenamesForPayload(featureCollection) {
    var features = (featureCollection && featureCollection.features) || [];
    var seen = Object.create(null);
    for (var i = 0; i < features.length; i++) {
      var days = (features[i].properties && features[i].properties.days) || {};
      var keys = Object.keys(days);
      for (var j = 0; j < keys.length; j++) {
        var day = days[keys[j]];
        if (day) seen[iconForDay(day)] = true;
      }
    }
    return Object.keys(seen).sort();
  }

  /**
   * Read a feature's elevation for the "which is lowest" comparison.
   *
   * A station with no resolved elevation sorts as infinitely high, so it
   * only ever wins a cluster it is alone in. That is deliberate: an
   * unresolved elevation is missing data, and letting it beat a station
   * whose height we actually know would collapse the cluster onto the one
   * pin that cannot label itself.
   *
   * @param {Object} feature
   * @returns {number}
   */
  function elevationOf(feature) {
    var value = feature && feature.properties && feature.properties.elevation_m;
    return typeof value === 'number' && Number.isFinite(value)
      ? value
      : Infinity;
  }

  /**
   * Whether a station is a resort's own point — the feed names the resort
   * it is the pin of (``resort_name``), empty for any other point.
   *
   * @param {Object} feature
   * @returns {boolean}
   */
  function isResortPoint(feature) {
    var properties = (feature && feature.properties) || {};
    return !!properties.resort_name;
  }

  /**
   * Whether a station has a reading for one day.
   *
   * @param {Object} feature
   * @param {string} dateKey ISO date.
   * @returns {boolean}
   */
  function hasDay(feature, dateKey) {
    var days = (feature && feature.properties && feature.properties.days) || {};
    return !!days[dateKey];
  }

  /**
   * Collapse overlapping stations to the lowest one in each cluster.
   *
   * A station with a reading for the shown day outranks one without, and
   * then a resort's own point outranks every point that is not one: the lowest
   * resort point wins a cluster that holds any, and the lowest point wins
   * one that holds none.
   *
   * Single-linkage clustering on a square grid of side `radiusDegrees`,
   * walked in input order: each feature joins the first existing cluster
   * whose representative is within the radius on both axes, or starts one.
   * That is O(n·clusters) rather than O(n²) and, more importantly, it is
   * DETERMINISTIC — the same payload always collapses the same way, so the
   * map does not reshuffle its pins between two identical renders.
   *
   * Degrees, not metres: the caller derives the radius from the current
   * zoom, where a degree of longitude is the unit the viewport is already
   * expressed in. At Alpine latitudes a degree of longitude is about 0.7 of
   * a degree of latitude, so a square in degrees is a slightly wide
   * rectangle on the ground — which does not matter for a legibility
   * heuristic and costs a trigonometric call per comparison to fix.
   *
   * A non-positive radius disables clustering entirely and returns every
   * feature, which is what the caller passes above the zoom where symbols
   * stop colliding.
   *
   * @param {{type: string, features: Array<Object>}|null|undefined} featureCollection
   * @param {number} radiusDegrees Cluster half-width, in degrees.
   * @param {?string=} dateKey The day shown. When given, a station with a
   *   reading for it outranks one without, whatever their standing.
   * @returns {{type: string, features: Array<Object>}} A new
   *   FeatureCollection carrying one feature per cluster — the lowest
   *   resort point, else the lowest member. Inputs are never mutated.
   */
  function collapseToLowest(featureCollection, radiusDegrees, dateKey) {
    // A point with a reading for the day outranks one without, which the
    // layer would drop: a cluster is never blanked by its winner. Then a
    // resort's own point outranks any point that is not one, so a merge
    // never hides the station a reader is looking for by name — Zermatt's
    // symbol, not an unnamed region centroid lower down the valley. Among
    // points of the same standing the lowest still wins.
    function outranks(feature, incumbent) {
      if (dateKey) {
        var featureHasDay = hasDay(feature, dateKey);
        var incumbentHasDay = hasDay(incumbent, dateKey);
        if (featureHasDay !== incumbentHasDay) return featureHasDay;
      }
      var featureIsResort = isResortPoint(feature);
      var incumbentIsResort = isResortPoint(incumbent);
      if (featureIsResort !== incumbentIsResort) return featureIsResort;
      return elevationOf(feature) < elevationOf(incumbent);
    }
    var features = (featureCollection && featureCollection.features) || [];
    if (!(radiusDegrees > 0)) {
      return { type: 'FeatureCollection', features: features.slice() };
    }
    var winners = [];
    for (var i = 0; i < features.length; i++) {
      var feature = features[i];
      var coordinates =
        (feature && feature.geometry && feature.geometry.coordinates) || null;
      if (!coordinates) continue;
      var lon = coordinates[0];
      var lat = coordinates[1];
      var joined = false;
      for (var j = 0; j < winners.length; j++) {
        var winner = winners[j];
        if (
          Math.abs(lon - winner.lon) <= radiusDegrees &&
          Math.abs(lat - winner.lat) <= radiusDegrees
        ) {
          if (outranks(feature, winner.feature)) {
            // The anchor stays where the cluster was first seeded; only the
            // feature it stands for changes. Moving the anchor to each new
            // winner would let a cluster drift across the map as it grows.
            winner.feature = feature;
          }
          joined = true;
          break;
        }
      }
      if (!joined) {
        winners.push({ lon: lon, lat: lat, feature: feature });
      }
    }
    return {
      type: 'FeatureCollection',
      features: winners.map(function (winner) {
        return winner.feature;
      }),
    };
  }

  /**
   * The key two features share when they stand on the same point.
   *
   * Five decimal places is about a metre — both feeds read the coordinate
   * off the same ``Location`` row, so a shared point matches exactly and
   * the rounding only absorbs float formatting, never a near neighbour.
   *
   * @param {Object} feature
   * @returns {string|null} The key, or null for a feature with no point.
   */
  function pointKey(feature) {
    var coordinates =
      (feature && feature.geometry && feature.geometry.coordinates) || null;
    if (!coordinates) return null;
    return coordinates[0].toFixed(5) + ',' + coordinates[1].toFixed(5);
  }

  /**
   * Flag every station that stands on a resort pin, and name the resort.
   *
   * A resort's pin IS a station — ``Resort.location`` is the Location its
   * weather hangs off (SNOW-1144) — so every resort pin has a symbol on
   * exactly the same point, and a symbol centred there buries the pin. The
   * layer reads `at_resort` to set the symbol beside the pin instead, and
   * the map's tap reads `resort_id` / `resort_name` to open the resort
   * rather than a second, station-only sheet for the same place. The
   * second row of the symbol leads with the resort's name.
   *
   * A station on a resort pin that is NOT drawn — the feed names its
   * resort in `resort_name` — is labelled with the name too, so every
   * resort's weather reads as that resort's, saved or not. It keeps
   * `at_resort: false`: with no pin on the map it centres on its own point
   * and a tap opens its weather. Every other feature gets `at_resort:
   * false` and empty strings, so the layer's `case` never meets a missing
   * value.
   *
   * @param {{type: string, features: Array<Object>}|null|undefined} featureCollection
   *   The weather features, already projected.
   * @param {{type: string, features: Array<Object>}|null|undefined} resortCollection
   *   The resort pins drawn on the map, or null when none are.
   * @returns {{type: string, features: Array<Object>}} A new
   *   FeatureCollection — neither input is mutated.
   */
  function markResortPins(featureCollection, resortCollection) {
    var features = (featureCollection && featureCollection.features) || [];
    var resorts = (resortCollection && resortCollection.features) || [];
    var pins = Object.create(null);
    for (var i = 0; i < resorts.length; i++) {
      var key = pointKey(resorts[i]);
      // First wins: a Location several resorts are pinned to is drawn as
      // one pin, and the tap opens the same resort that pin would.
      if (key && !pins[key]) pins[key] = resorts[i].properties || {};
    }
    return {
      type: 'FeatureCollection',
      features: features.map(function (feature) {
        var drawn = pins[pointKey(feature)] || null;
        var own = feature.properties || {};
        // A resort pin that is not drawn (not saved, SNOW-1504) still has
        // its weather here: the feed names the resort, so the symbol is
        // labelled the same way. It stays centred on its point — there is
        // no pin to step aside for — and keeps the weather-detail tap.
        var resort = drawn
          || (own.resort_name ? { id: own.resort_id, name: own.resort_name } : null);
        var properties = Object.assign({}, own, {
          at_resort: drawn !== null,
          resort_id: resort && resort.id != null ? String(resort.id) : '',
          resort_name: (resort && resort.name) || '',
        });
        // The symbol is the resort's own weather, so its second row leads
        // with the resort's name, ahead of the height: `Arolla · 1984 m`.
        // No mountain mark: it is there to stop a bare "1300 m" reading as
        // a distance, and beside a resort's name the height is implied.
        // No trailing space after the dot either — the layer's own gap
        // section after the (now empty) mark supplies it.
        // That is also the only place the name can go: resorts-label sits
        // under the pin, and a symbol beside the pin takes that space in
        // collision and knocks the name out. With no elevation the row is
        // the name alone. A day with no reading is left as it is — the
        // layer's filter drops that feature anyway.
        if (resort !== null && properties.icon && resort.name) {
          var hasElevation = properties.label_elev !== '';
          properties.label_break = '\n';
          properties.label_name = hasElevation ? resort.name + ' ·' : resort.name;
          properties.elev_mark = '';
        }
        return Object.assign({}, feature, { properties: properties });
      }),
    };
  }

  /**
   * Read the server-resolved ``?weather=<short_id>`` arrival (SNOW-1603).
   *
   * ``apps.map.views._weather_deep_link`` renders the point a link names as
   * ``#map-weather-deep-link`` (``json_script``), so the map can fly to it
   * and open its sheet without the weather overlay being loaded. Anything
   * else in that element, or no element, answers null and the map opens as
   * it otherwise would.
   *
   * @param {?Element} el - The ``#map-weather-deep-link`` element, or null.
   * @returns {?{shortId: string, lngLat: Array<number>}} The point, or null.
   */
  function readWeatherDeepLink(el) {
    if (!el) return null;
    var payload;
    try {
      payload = JSON.parse(el.textContent || '');
    } catch (_) {
      return null;
    }
    if (!payload || typeof payload !== 'object') return null;
    var shortId = payload.short_id;
    var lng = payload.lng;
    var lat = payload.lat;
    if (typeof shortId !== 'string' || !shortId) return null;
    if (typeof lng !== 'number' || typeof lat !== 'number') return null;
    if (!isFinite(lng) || !isFinite(lat)) return null;
    return { shortId: shortId, lngLat: [lng, lat] };
  }

  window.pwaWeatherCore = Object.freeze({
    formatTemp: formatTemp,
    formatElevation: formatElevation,
    formatElevationBreak: formatElevationBreak,
    elevationMarkFor: elevationMarkFor,
    ELEVATION_MARK_ID: ELEVATION_MARK_ID,
    projectFeatureForDate: projectFeatureForDate,
    projectFeatureCollectionForDate: projectFeatureCollectionForDate,
    forecastWindowDates: forecastWindowDates,
    isDateInForecastWindow: isDateInForecastWindow,
    iconFilenamesForPayload: iconFilenamesForPayload,
    collapseToLowest: collapseToLowest,
    markResortPins: markResortPins,
    readWeatherDeepLink: readWeatherDeepLink,
  });
})();
