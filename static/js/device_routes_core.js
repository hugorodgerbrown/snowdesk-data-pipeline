// @ts-check
/*
 * static/js/device_routes_core.js — the rules for a guest's saved routes
 * (SNOW-1761, docs/decisions/a-guests-saves-live-on-the-device.md).
 *
 * A row, in the `data:device_routes` store (db.js):
 *
 *   {id, kind, ref, name, points, track, feature, build, saved_at, claimed_by}
 *
 * `kind` is "tour" (an SAC tour, `ref` its swisstopo uuid), "line" (drawn on
 * the map, `points` its waypoints) or "file" (a GPX file, SNOW-1762, `track`
 * the server's signed reading of it, which nothing here can open). `feature`
 * is the GeoJSON Feature the server describes the route with, so the map, the profile and the
 * list need nothing else, with or without a signal. `build` is the app
 * version it was described for: "" for a line the server has not seen yet,
 * and a row whose build is not today's is described again.
 *
 * Pure: no storage, no DOM, no network.
 */
(function deviceRoutesCoreInit() {
  'use strict';

  /**
   * @typedef {{type: string, geometry: any, properties: Record<string, any>}} Feature
   * @typedef {{
   *   id: string, kind: 'tour'|'line'|'file', ref: string, name: string,
   *   points: number[][], track?: string, feature: Feature, build: string,
   *   saved_at: number, claimed_by: ?string,
   * }} DeviceRoute
   * @typedef {{id: string, now: number, build: string}} Stamp
   */

  const NAME_MAX = 100;

  // What `tour_properties` (apps/routes/services/ski_tours.py) says of a
  // tour. On a saved copy it sits under `sac`, as the server's own
  // `_with_sac` puts it.
  const TOUR_KEYS = [
    'tour_uuid', 'tour_name', 'target_name', 'target_altitude_m', 'grade',
    'sac_time', 'sac_time_s', 'sac_url', 'down',
  ];
  // What only an unsaved tour or draft says.
  const UNSAVED_KEYS = ['tour', 'terrain_pending', 'draft'];

  /**
   * The rows a guest sees: those no account has started to take.
   *
   * @param {DeviceRoute[]} rows
   * @returns {DeviceRoute[]} Newest first, as an account's are.
   */
  function guestRows(rows) {
    return rows
      .filter((row) => row.claimed_by === null)
      .sort((a, b) => b.saved_at - a.saved_at);
  }

  /**
   * @param {DeviceRoute[]} rows
   * @param {string} uuid A tour's.
   * @returns {?DeviceRoute}
   */
  function heldTour(rows, uuid) {
    return rows.find((row) => row.kind === 'tour' && row.ref === uuid) || null;
  }

  /**
   * @param {Feature} feature An unsaved tour's, from `routes:ski_tour_feature`.
   * @param {Stamp} stamp
   * @returns {DeviceRoute}
   */
  function tourRow(feature, stamp) {
    const props = feature.properties;
    return {
      id: stamp.id,
      kind: 'tour',
      ref: String(props.tour_uuid || ''),
      name: String(props.name || ''),
      points: [],
      feature: feature,
      // Its terrain is still to be read: ask again next time.
      build: props.terrain_pending ? '' : stamp.build,
      saved_at: stamp.now,
      claimed_by: null,
    };
  }

  /**
   * @param {{points: number[][], name: string, feature: ?Feature,
   *   distance_m: number, bounds: ?number[]}} line `feature` is the
   *   preview's, or null when the server has not seen the line.
   * @param {Stamp} stamp
   * @returns {DeviceRoute}
   */
  function lineRow(line, stamp) {
    return {
      id: stamp.id,
      kind: 'line',
      ref: '',
      name: line.name,
      points: line.points,
      feature: line.feature || {
        type: 'Feature',
        geometry: { type: 'LineString', coordinates: line.points },
        properties: {
          distance_m: line.distance_m,
          ascent_m: null,
          descent_m: null,
          bounds: line.bounds,
          provenance: { kind: 'drawn' },
        },
      },
      build: line.feature ? stamp.build : '',
      saved_at: stamp.now,
      claimed_by: null,
    };
  }

  /**
   * @param {{feature: Feature, track: string}} answer `routes:device_file`'s.
   * @param {Stamp} stamp
   * @returns {DeviceRoute}
   */
  function fileRow(answer, stamp) {
    return {
      id: stamp.id,
      kind: 'file',
      ref: '',
      name: String(answer.feature.properties.name || '').slice(0, NAME_MAX),
      points: [],
      track: answer.track,
      feature: answer.feature,
      build: stamp.build,
      saved_at: stamp.now,
      claimed_by: null,
    };
  }

  /**
   * The row for a file already kept: the server reads one file one way.
   *
   * @param {DeviceRoute[]} rows
   * @param {string} track
   * @returns {?DeviceRoute}
   */
  function heldTrack(rows, track) {
    return rows.find((row) => row.kind === 'file' && row.track === track) || null;
  }

  /**
   * The Feature the map draws: the one `routes:geojson` gives an account
   * for the same route, with the row's id for its uuid and `on_device`.
   *
   * @param {DeviceRoute} row
   * @returns {Feature}
   */
  function mapFeature(row) {
    /** @type {Record<string, any>} */
    const props = { ...row.feature.properties };
    /** @type {Record<string, any>} */
    const sac = {};
    for (const key of TOUR_KEYS) {
      if (key in props) sac[key] = props[key];
      delete props[key];
    }
    for (const key of UNSAVED_KEYS) delete props[key];
    if (row.kind === 'tour') props.sac = sac;
    return {
      type: 'Feature',
      geometry: row.feature.geometry,
      properties: {
        ...props,
        uuid: row.id,
        on_device: true,
        planned: false,
        name: row.name,
      },
    };
  }

  /**
   * @param {DeviceRoute[]} rows
   * @param {Feature[]} [others] Features from elsewhere, drawn as well.
   * @returns {{type: string, features: Feature[]}}
   */
  function feedOf(rows, others) {
    return { type: 'FeatureCollection', features: rows.map(mapFeature).concat(others || []) };
  }

  /**
   * The row with a new name, cut to what an account's holds.
   *
   * @param {DeviceRoute} row
   * @param {string} name
   * @returns {DeviceRoute}
   */
  function renamed(row, name) {
    return { ...row, name: name.trim().slice(0, NAME_MAX) };
  }

  /**
   * The row as the server has now described it. Its name is the reader's.
   *
   * @param {DeviceRoute} row
   * @param {?Feature} feature Null when the tour is gone: what is held stays.
   * @param {string} build
   * @returns {DeviceRoute}
   */
  function described(row, feature, build) {
    return { ...row, feature: feature || row.feature, build: build };
  }

  /**
   * What the import endpoint reads: what the route was made from.
   *
   * @param {DeviceRoute} row
   * @param {string} account
   * @returns {object}
   */
  function payload(row, account) {
    /** @type {Record<string, object>} */
    const from = {
      tour: { ref: row.ref },
      line: { points: row.points },
      file: { track: row.track },
    };
    return { kind: row.kind, name: row.name, account: account, ...from[row.kind] };
  }

  /**
   * What to do with a row the server has answered about.
   *
   * @param {number} status
   * @param {string} error The answer's own code. The idempotency layer
   *   answers 409 too, for a save still being made.
   * @returns {'moved'|'full'|'refused'|'later'}
   */
  function moveOutcome(status, error) {
    if (status >= 200 && status < 300) return 'moved';
    if (status === 409 && error === 'route_limit_reached') return 'full';
    if (status === 400 || status === 404) return 'refused';
    return 'later';
  }

  /**
   * Which row a rename or delete address names, or "".
   *
   * @param {string} template An address with `__UUID__` in it.
   * @param {string} path
   * @returns {string}
   */
  function idIn(template, path) {
    const [head, tail] = (template || '').split('__UUID__');
    if (!head || tail === undefined || !path.startsWith(head) || !path.endsWith(tail)) return '';
    const id = path.slice(head.length, path.length - tail.length);
    return id.includes('/') ? '' : id;
  }

  /**
   * The figures under a route's name: "12.3km · 850m ↑ · 850m ↓", and only
   * those known. An unknown climb is not a flat one.
   *
   * @param {Record<string, any>} props A Feature's.
   * @param {Record<string, string>} words `km`, `up` and `down`, each with
   *   `%(value)s`.
   * @returns {string}
   */
  function figures(props, words) {
    const parts = [words.km.replace('%(value)s', ((props.distance_m || 0) / 1000).toFixed(1))];
    if (Number.isFinite(props.ascent_m)) {
      parts.push(words.up.replace('%(value)s', String(Math.round(props.ascent_m))));
    }
    if (Number.isFinite(props.descent_m)) {
      parts.push(words.down.replace('%(value)s', String(Math.round(props.descent_m))));
    }
    return parts.join(' · ');
  }

  self.pwaDeviceRoutesCore = Object.freeze({
    guestRows: guestRows,
    heldTour: heldTour,
    tourRow: tourRow,
    lineRow: lineRow,
    fileRow: fileRow,
    heldTrack: heldTrack,
    mapFeature: mapFeature,
    feedOf: feedOf,
    renamed: renamed,
    described: described,
    payload: payload,
    moveOutcome: moveOutcome,
    idIn: idIn,
    figures: figures,
  });
})();
