// @ts-check
/*
 * static/js/map_edit_places_core.js — the pure half of the map's place
 * review (SNOW-1616, /map/?edit=places). Published as
 * window.pwaEditPlacesCore.
 *
 * The review shows every place candidate still to decide as a dot coloured
 * by its band (New, Possibly a resort, Likely already a resort; those
 * scoring 90+ are left out by the server) and, for a candidate matched to a
 * resort that has a pin, a leader line from the dot to that pin. Tapping a
 * dot opens its sheet; a decision takes the dot off the map, and an Undo
 * puts it back. static/js/map_edit_places.js is the DOM, map and fetch half.
 *
 * Nothing here touches the DOM, the map, fetch or module-level state, which
 * is what makes it importable under jsdom (tests/js/test_map_edit_places_core.js).
 *
 *   BANDS                        The three bands the queue holds.
 *   BAND_TOKENS                  Each band's colour token, in src/css/main.css.
 *   bandColours(read)            Each band's colour, read off the root style.
 *   dotColour(colours)           The dots' circle-color expression.
 *   dots(features)               The dots' FeatureCollection.
 *   leaders(features)            The leader lines' FeatureCollection.
 *   resortPins(features)         One ring per matched resort with a pin.
 *   withoutFeature(features, id) The queue with one candidate decided.
 *   withFeature(features, f)     The queue with one candidate put back.
 *   findFeature(features, id)    One candidate by uuid.
 *   detail(properties, strings)  The sheet's text for one candidate.
 *   counterText(template, counts, locale)
 *                                "2,412 to review · 312 approved · 307 dropped".
 *   fill(template, values)       %(name)s substitution.
 *
 * Coordinate-ordering reminder: GeoJSON and the pin are [lng, lat].
 */
(function mapEditPlacesCoreInit() {
  'use strict';

  /** The bands the queue holds; MATCHED (90+) never reaches the map. */
  const BANDS = Object.freeze(['NEW', 'POSSIBLE', 'LIKELY']);

  /**
   * Each band's colour token. A new place reads as good news, a possible
   * resort as a warning and a likely one as the strongest signal to drop.
   */
  const BAND_TOKENS = Object.freeze({
    NEW: '--color-status-success-text',
    POSSIBLE: '--color-status-warning-text',
    LIKELY: '--color-status-error-text',
  });

  /** What each band reads as when a token cannot be read (MapLibre paint). */
  const FALLBACK_COLOURS = Object.freeze({
    NEW: '#065f46',
    POSSIBLE: '#92400e',
    LIKELY: '#991b1b',
  });

  /**
   * @typedef {{type: 'Feature', geometry: {type: string, coordinates: any}, properties: Record<string, any>}} Feature
   * @typedef {{to_review: number, approved: number, dropped: number}} Counts
   */

  /**
   * Each band's colour, read through `read` (a custom property's value off
   * the root's computed style), its fallback where the token is unset.
   *
   * @param {(token: string) => string} read
   * @returns {Record<string, string>}
   */
  function bandColours(read) {
    /** @type {Record<string, string>} */
    const out = {};
    for (const band of BANDS) {
      const token = BAND_TOKENS[/** @type {keyof typeof BAND_TOKENS} */ (band)];
      const value = String(read(token) || '').trim();
      out[band] = value || FALLBACK_COLOURS[/** @type {keyof typeof FALLBACK_COLOURS} */ (band)];
    }
    return out;
  }

  /**
   * The dots' `circle-color`: each feature's band, matched to its colour.
   *
   * @param {Record<string, string>} colours
   * @returns {any[]}
   */
  function dotColour(colours) {
    /** @type {any[]} */
    const expression = ['match', ['get', 'band']];
    for (const band of BANDS) expression.push(band, colours[band]);
    expression.push(colours.NEW);
    return expression;
  }

  /**
   * The dots, one per candidate still in the queue.
   *
   * @param {Feature[]} features
   * @returns {{type: 'FeatureCollection', features: Feature[]}}
   */
  function dots(features) {
    return { type: 'FeatureCollection', features: features.slice() };
  }

  /**
   * The leader lines, from each dot to its matched resort's pin; none for a
   * candidate with no match or whose resort has no pin.
   *
   * @param {Feature[]} features
   * @returns {{type: 'FeatureCollection', features: Feature[]}}
   */
  function leaders(features) {
    /** @type {Feature[]} */
    const lines = [];
    for (const feature of features) {
      const resort = feature.properties && feature.properties.matched_resort;
      const pin = resort && resort.pin;
      if (!Array.isArray(pin) || pin.length !== 2) continue;
      lines.push({
        type: 'Feature',
        geometry: { type: 'LineString', coordinates: [feature.geometry.coordinates.slice(0, 2), pin.slice()] },
        properties: { uuid: feature.properties.uuid, band: feature.properties.band },
      });
    }
    return { type: 'FeatureCollection', features: lines };
  }

  /**
   * The resort end of every leader line, once per resort: a ring marks where
   * the lines meet, since the map draws no resort pin of its own in this mode.
   *
   * @param {Feature[]} features
   * @returns {{type: 'FeatureCollection', features: Feature[]}}
   */
  function resortPins(features) {
    /** @type {Map<string, Feature>} */
    const seen = new Map();
    for (const feature of features) {
      const resort = feature.properties && feature.properties.matched_resort;
      const pin = resort && resort.pin;
      if (!Array.isArray(pin) || pin.length !== 2) continue;
      const key = String(resort.slug || pin.join(','));
      if (seen.has(key)) continue;
      seen.set(key, {
        type: 'Feature',
        geometry: { type: 'Point', coordinates: pin.slice() },
        properties: { slug: resort.slug || '', name: resort.name || '' },
      });
    }
    return { type: 'FeatureCollection', features: [...seen.values()] };
  }

  /**
   * One candidate, by uuid.
   *
   * @param {Feature[]} features
   * @param {string} uuid
   * @returns {Feature | null}
   */
  function findFeature(features, uuid) {
    return features.find((feature) => feature.properties && feature.properties.uuid === uuid) || null;
  }

  /**
   * The queue with one candidate decided: it leaves the map.
   *
   * @param {Feature[]} features
   * @param {string} uuid
   * @returns {Feature[]}
   */
  function withoutFeature(features, uuid) {
    return features.filter((feature) => !(feature.properties && feature.properties.uuid === uuid));
  }

  /**
   * The queue with one candidate put back, in the server's order (by name,
   * then OSM id); a candidate already in it is not added twice.
   *
   * @param {Feature[]} features
   * @param {Feature} feature
   * @returns {Feature[]}
   */
  function withFeature(features, feature) {
    const rest = withoutFeature(features, feature.properties.uuid);
    rest.push(feature);
    /** @param {Feature} f */
    const key = (f) => [String(f.properties.name || ''), String(f.properties.osm_id || '')];
    return rest.sort((a, b) => {
      const [nameA, idA] = key(a);
      const [nameB, idB] = key(b);
      if (nameA !== nameB) return nameA < nameB ? -1 : 1;
      if (idA !== idB) return idA < idB ? -1 : 1;
      return 0;
    });
  }

  /**
   * A translated string with its `%(name)s` placeholders filled.
   *
   * @param {string} template
   * @param {Record<string, any>} values
   * @returns {string}
   */
  function fill(template, values) {
    return String(template || '').replace(/%\((\w+)\)s/g, (match, key) =>
      Object.prototype.hasOwnProperty.call(values, key) ? String(values[key]) : match,
    );
  }

  /**
   * What the sheet says about one candidate.
   *
   * @param {Record<string, any>} properties The candidate's queue row.
   * @param {{none: string, 'no-match': string, match: string}} strings
   * @returns {{name: string, band: string, settlement: string, region: string, lift: string, altNames: string, match: string, noPin: boolean}}
   */
  function detail(properties, strings) {
    const resort = properties.matched_resort;
    const altNames = Array.isArray(properties.alt_names) ? properties.alt_names.filter(Boolean) : [];
    const region = [properties.region_name, properties.region_id ? `(${properties.region_id})` : '']
      .filter(Boolean)
      .join(' ');
    return {
      name: String(properties.name || ''),
      band: String(properties.band_label || ''),
      settlement: String(properties.settlement_label || properties.settlement || ''),
      region: region,
      lift: String(properties.nearest_lift || ''),
      altNames: altNames.length ? altNames.join(', ') : strings.none,
      match: resort ? fill(strings.match, { resort: resort.name, score: properties.match_score }) : strings['no-match'],
      noPin: !!resort && !Array.isArray(resort.pin),
    };
  }

  /**
   * The queue's counter, its numbers grouped for the page's language.
   *
   * @param {string} template "%(to_review)s to review · …"
   * @param {Counts} counts
   * @param {string} [locale]
   * @returns {string}
   */
  function counterText(template, counts, locale) {
    const format = new Intl.NumberFormat(locale || undefined);
    return fill(template, {
      to_review: format.format(Number(counts.to_review) || 0),
      approved: format.format(Number(counts.approved) || 0),
      dropped: format.format(Number(counts.dropped) || 0),
    });
  }

  self.pwaEditPlacesCore = Object.freeze({
    BANDS,
    BAND_TOKENS,
    bandColours,
    dotColour,
    dots,
    leaders,
    resortPins,
    findFeature,
    withoutFeature,
    withFeature,
    fill,
    detail,
    counterText,
  });
})();
