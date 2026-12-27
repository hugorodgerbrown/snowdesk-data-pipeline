/*
 * static/js/route_draw_core.js — the pure half of drawing a route on the
 * map (SNOW-1256).
 *
 * Everything route_draw.js decides that needs no DOM and no map: the list
 * of waypoints and its two edits, the straight-line length the panel shows
 * before the server has answered, the guide the map draws under the cursor,
 * the panel's figures line, and the draft kept on the device.
 *
 * A WAYPOINT is `[lon, lat]`, GeoJSON axis order, rounded to six decimal
 * places (about 0.1 m) — the shape routes:draw_preview and
 * routes:create_drawn take, and the precision apps/routes/services/drawn.py
 * keeps. The server re-validates every list it is sent; the checks here
 * exist so the device never stores or posts a list it already knows the
 * server will refuse.
 *
 * A TAP is one press that added to the line (SNOW-1277). With snapping
 * off a tap adds one waypoint; snapped to swisstopo's network it adds the
 * whole leg along it, dozens of points. The draft keeps the index of each
 * tap's last point, so Undo takes back a whole leg and the map marks the
 * taps rather than every vertex of a routed leg.
 *
 * Exports (frozen `self.pwaRouteDrawCore`):
 *
 *   DRAFT_KEY                       — the localStorage key of the draft
 *   MAX_WAYPOINTS                   — the most points a draft may hold
 *   savable(points)                 — whether an account would take the line
 *   addPoint(points, lon, lat)      — a new list with one more point
 *   undo(points)                    — a new list without the last point
 *   addLeg(points, taps, leg)       — the line and taps with one more leg
 *   undoLeg(points, taps)           — the line and taps without the last leg
 *   lengthM(points)                 — the straight-line length, metres
 *   formatKm(metres)                — "5.4" (one decimal place)
 *   durationParts(seconds)          — {hours, minutes} of an estimate
 *   statsParts(props, points)       — the figures the panel shows, as data
 *   guideCollection(points, cursor, options) — the map's taps, guide line,
 *                                     next leg and snap ring
 *   serialiseDraft(points, name, taps, tag) — the draft as a string to store
 *   parseDraft(raw)                 — a stored draft back, or null
 *   ROUTE_CREATE_KIND               — the mutation-queue `kind` of a save
 *   mintKey()                       — a fresh Idempotency-Key
 *   createOperation(url, csrf, points, name, key) — the save, as the
 *                                     mutation queue takes it
 *   draftState(draft, principal, row, ack) — what a stored draft is now
 *   pointsBounds(points)            — [w, s, e, n] of a list of points
 *   bodyFingerprint(points, name)   — a short hash of the body a save sends
 *   forgetDraftFor(key, storage)    — remove the stored draft if it is the
 *                                     save with this key
 *   NETWORK_COLOUR                  — the snap-to network's own colour
 *   NETWORK_OVERVIEW_MINZOOM        — the zoom the network is drawn from
 *   NETWORK_DETAIL_MINZOOM          — the zoom it is loaded and snapped from
 *   networkMode(zoom, follow)       — which network the map draws, if any
 *   snapAvailable(zoom)             — whether a tap can snap at this zoom
 *   networkPaint()                  — the network's core and halo paint
 *   profileBuilding(state)          — whether the profile is being built
 *
 * SAVING OFFLINE (SNOW-1262). A save carries an Idempotency-Key the device
 * mints, and the draft is TAGGED with it before the request goes out, so
 * the draft and the queued row can never disagree about which save they
 * are. The draft also carries the account it was drawn under. On every
 * load `draftState` reads the draft against the queue and its
 * acknowledgements:
 *
 *   'none'     — no draft;
 *   'foreign'  — drawn under ANOTHER SIGNED-IN account: discard it;
 *   'hidden'   — stamped with an account, and no account is signed in
 *                (signed out, session expired) or it is not known yet
 *                (IndexedDB not ready): keep it untouched, but neither
 *                show it nor let it be edited — it is someone's, and that
 *                someone may be back;
 *   'landed'   — its save was acknowledged: the route exists, clear it;
 *   'queued'   — its save is still in the queue: show it, not editable;
 *   'failed'   — its save was refused for good: untag it (the key moves to
 *                `failed`, so Edit and Discard can find it) and let the
 *                drawer edit it again;
 *   'unsent'   — tagged, but neither row nor acknowledgement: the request
 *                may or may not have reached the server. Keep the draft and
 *                its key, editable. A re-save of the UNCHANGED draft sends
 *                the same key, so within the server's 24 h window it answers
 *                with the route it made rather than making a second; a
 *                re-save after an edit mints a new key (the tag's `sent`
 *                fingerprint no longer matches the body), because the server
 *                refuses an old key with a different body;
 *   'draft'    — an ordinary untagged draft.
 */

// @ts-check

(function () {
  'use strict';

  /** Where the draft waits between visits, and across a sign-in. */
  const DRAFT_KEY = 'snowdesk.route-draft';

  /** The most points a draft may hold while it is drawn. */
  const MAX_WAYPOINTS = 20000;

  /** What a route may hold and measure: gpx.py's MAX_POINTS and drawn.py's
   *  MAX_DRAWN_DISTANCE_M, which `clean_waypoints` refuses a line over. */
  const MAX_SAVED_POINTS = 2000;
  const MAX_SAVED_DISTANCE_M = 100000;

  /** Two points closer than this are one (drawn.py's _COINCIDENT_M). */
  const COINCIDENT_M = 0.5;

  const EARTH_RADIUS_M = 6371008.8;

  // SNOW-1319: the snap-to network has a colour nothing else in draw mode
  // uses — the draft is magenta, SAC's tours blue, lifts red, the
  // basemap's paths black and its streams light blue — and is solid, so
  // it never reads as one of the basemap's dashed trails. Hugo,
  // 30 Oct 2026: "It's only by seeing the snap-to circle that you can tell."
  const NETWORK_COLOUR = '#d97706';
  const NETWORK_HALO_COLOUR = '#ffffff';
  // SNOW-1322: the network is drawn from the zoom the SAC tours are
  // (ski_tours_core.js MINZOOM), thinned, and loaded per view and snapped
  // to from z12, where a 24 px snap reach is under a kilometre.
  const NETWORK_OVERVIEW_MINZOOM = 9;
  const NETWORK_DETAIL_MINZOOM = 12;

  /**
   * @typedef {[number, number]} Waypoint
   * @typedef {{type: 'FeatureCollection', features: Array<Object>}} FeatureCollection
   */

  /**
   * Round one ordinate to six decimal places.
   *
   * @param {number} value
   * @returns {number}
   */
  function round6(value) {
    return Math.round(value * 1e6) / 1e6;
  }

  /**
   * Whether a value is a usable `[lon, lat]` pair.
   *
   * @param {any} point
   * @returns {boolean}
   */
  function isWaypoint(point) {
    return (
      Array.isArray(point) &&
      point.length >= 2 &&
      typeof point[0] === 'number' &&
      typeof point[1] === 'number' &&
      Number.isFinite(point[0]) &&
      Number.isFinite(point[1]) &&
      point[0] >= -180 && point[0] <= 180 &&
      point[1] >= -90 && point[1] <= 90
    );
  }

  /**
   * The great-circle distance between two waypoints, in metres.
   *
   * @param {Waypoint} a
   * @param {Waypoint} b
   * @returns {number}
   */
  function haversineM(a, b) {
    const toRad = Math.PI / 180;
    const dLat = (b[1] - a[1]) * toRad;
    const dLon = (b[0] - a[0]) * toRad;
    const h =
      Math.sin(dLat / 2) ** 2 +
      Math.cos(a[1] * toRad) * Math.cos(b[1] * toRad) * Math.sin(dLon / 2) ** 2;
    return 2 * EARTH_RADIUS_M * Math.asin(Math.min(1, Math.sqrt(h)));
  }

  /**
   * A new list with one more waypoint at the end — or the same list when
   * the point is not a coordinate, lands on the last one, or the list is
   * full.
   *
   * @param {Array<Waypoint>} points
   * @param {number} lon
   * @param {number} lat
   * @returns {Array<Waypoint>}
   */
  function addPoint(points, lon, lat) {
    /** @type {Waypoint} */
    const point = [round6(lon), round6(lat)];
    if (!isWaypoint(point)) return points;
    if (points.length >= MAX_WAYPOINTS) return points;
    const last = points[points.length - 1];
    if (last && haversineM(last, point) < COINCIDENT_M) return points;
    return points.concat([point]);
  }

  /**
   * A new list without the last waypoint.
   *
   * @param {Array<Waypoint>} points
   * @returns {Array<Waypoint>}
   */
  function undo(points) {
    return points.slice(0, -1);
  }

  /**
   * Every index of a list: the taps of a line drawn one point per tap.
   *
   * @param {Array<any>} points
   * @returns {Array<number>}
   */
  function everyIndex(points) {
    return points.map(function (_point, index) {
      return index;
    });
  }

  /**
   * The line and its taps with one more leg on the end.
   *
   * Each of the leg's points is added as `addPoint` would add it, so a
   * point on the last one is dropped and the list never passes
   * MAX_WAYPOINTS. A leg that adds nothing is no tap.
   *
   * @param {Array<Waypoint>} points
   * @param {Array<number>} taps
   * @param {Array<Waypoint>} leg The points the tap adds, in order.
   * @returns {{points: Array<Waypoint>, taps: Array<number>}}
   */
  function addLeg(points, taps, leg) {
    let next = points;
    (leg || []).forEach(function (point) {
      next = addPoint(next, point[0], point[1]);
    });
    if (next === points) return { points: points, taps: taps };
    return { points: next, taps: taps.concat([next.length - 1]) };
  }

  /**
   * The line and its taps without the last leg: back to the tap before.
   *
   * @param {Array<Waypoint>} points
   * @param {Array<number>} taps
   * @returns {{points: Array<Waypoint>, taps: Array<number>}}
   */
  function undoLeg(points, taps) {
    if (taps.length <= 1) return { points: [], taps: [] };
    const kept = taps.slice(0, -1);
    return { points: points.slice(0, kept[kept.length - 1] + 1), taps: kept };
  }

  /**
   * The straight-line length along the waypoints, in metres.
   *
   * @param {Array<Waypoint>} points
   * @returns {number}
   */
  function lengthM(points) {
    let total = 0;
    for (let i = 1; i < points.length; i += 1) total += haversineM(points[i - 1], points[i]);
    return total;
  }

  /**
   * Whether an account would take the line (drawn.py `clean_waypoints`). A
   * guest's Save asks here, since no server sees the line until they sign
   * in, when one that was too long would be refused and lost.
   *
   * @param {Array<Waypoint>} points
   * @returns {boolean}
   */
  function savable(points) {
    return (
      points.length >= 2 &&
      points.length <= MAX_SAVED_POINTS &&
      lengthM(points) <= MAX_SAVED_DISTANCE_M
    );
  }

  /**
   * A distance in kilometres to one decimal place.
   *
   * @param {number} metres
   * @returns {string}
   */
  function formatKm(metres) {
    return (Math.max(metres, 0) / 1000).toFixed(1);
  }

  /**
   * A duration split the way an estimate is quoted: whole hours and the
   * minutes left over, the minutes zero-padded once there are hours
   * ("4 h 10"). The caller words it, from its strings template.
   *
   * @param {number} seconds
   * @returns {{hours: number, minutes: string}}
   */
  function durationParts(seconds) {
    const total = Math.round(Math.max(seconds, 0) / 60);
    const hours = Math.floor(total / 60);
    const rest = total % 60;
    return { hours: hours, minutes: hours > 0 ? String(rest).padStart(2, '0') : String(rest) };
  }

  /**
   * The figures the panel shows, as data for the caller to word.
   *
   * Before the server has answered (no `props`), the length is the
   * straight-line one the device can work out; afterwards it is the
   * server's. Climb, descent and the estimate are only ever the server's,
   * and null when the ground under the line is not modelled.
   *
   * @param {?Object<string, any>} props A preview Feature's properties, or null.
   * @param {Array<Waypoint>} points The waypoints the panel is showing.
   * @returns {{count: number, distanceM: number, ascentM: ?number, descentM: ?number, estimateS: ?number, terrain: boolean}}
   */
  function statsParts(props, points) {
    /** @type {Object<string, any>} */
    const p = props || {};
    const number = (/** @type {any} */ value) =>
      typeof value === 'number' && Number.isFinite(value) ? value : null;
    const distance = number(p.distance_m);
    const ascent = number(p.ascent_m);
    const descent = number(p.descent_m);
    return {
      count: points.length,
      distanceM: distance === null ? lengthM(points) : distance,
      ascentM: ascent,
      descentM: descent,
      estimateS: number(p.estimate_s),
      // A sampled preview carries `slope`; one outside the model does not.
      terrain: Boolean(props && p.slope),
    };
  }

  /**
   * What the map draws under the cursor: each tap as a dot, the line
   * through the points, and — while a cursor position is known — a dashed
   * segment from the last point to it, so the next leg can be seen before
   * it is added. When the cursor is near enough the network to snap, a
   * ring marks where the tap would land and the dashed segment goes there.
   *
   * @param {Array<Waypoint>} points
   * @param {?Waypoint} cursor The cross or the mouse, or null.
   * @param {{taps?: ?Array<number>, snap?: ?Waypoint}} [options] Which
   *   points are taps (every one, when not given), and the snapped place.
   * @returns {FeatureCollection}
   */
  function guideCollection(points, cursor, options) {
    const opts = options || {};
    const taps = opts.taps || everyIndex(points);
    /** @type {Array<Object>} */
    const features = taps
      .filter(function (index) {
        return index >= 0 && index < points.length;
      })
      .map(function (index) {
        return {
          type: 'Feature',
          geometry: { type: 'Point', coordinates: points[index] },
          properties: { role: 'waypoint', first: index === 0 },
        };
      });
    if (points.length >= 2) {
      features.push({
        type: 'Feature',
        geometry: { type: 'LineString', coordinates: points },
        properties: { role: 'line' },
      });
    }
    const snap = opts.snap && isWaypoint(opts.snap) ? opts.snap : null;
    const target = snap || (cursor && isWaypoint(cursor) ? cursor : null);
    const last = points[points.length - 1];
    if (last && target) {
      features.push({
        type: 'Feature',
        geometry: { type: 'LineString', coordinates: [last, target] },
        properties: { role: 'pending' },
      });
    }
    if (snap) {
      features.push({
        type: 'Feature',
        geometry: { type: 'Point', coordinates: snap },
        properties: { role: 'snap' },
      });
    }
    return { type: 'FeatureCollection', features: features };
  }

  /** The `kind` route_draw.js queues a save under (SNOW-1262). */
  const ROUTE_CREATE_KIND = 'route-create';

  /**
   * @typedef {{key?: ?string, failed?: ?string, principal?: ?string, sent?: ?string}} DraftTag
   */

  /**
   * The draft as the string kept in localStorage.
   *
   * @param {Array<Waypoint>} points
   * @param {string} name
   * @param {Array<number>} [taps] The taps; every point when not given.
   * @param {DraftTag} [tag] SNOW-1262: the save's Idempotency-Key while it
   *   may be in flight (`key`), the fingerprint of the body sent under it
   *   (`sent`, kept only with a key), the key of a save refused for good
   *   (`failed`), and the account the draft was drawn under (`principal`).
   * @returns {string}
   */
  function serialiseDraft(points, name, taps, tag) {
    /** @type {Object<string, any>} */
    const value = {
      v: 1,
      points: points,
      name: name || '',
      taps: taps || everyIndex(points),
    };
    if (tag && typeof tag.key === 'string' && tag.key) value.key = tag.key;
    if (tag && typeof tag.failed === 'string' && tag.failed) value.failed = tag.failed;
    if (tag && typeof tag.principal === 'string' && tag.principal) value.principal = tag.principal;
    if (tag && typeof tag.sent === 'string' && tag.sent && value.key) value.sent = tag.sent;
    return JSON.stringify(value);
  }

  /**
   * A fresh Idempotency-Key: a UUID where the browser has one, a random hex
   * string where it does not (the mutation queue's own fallback).
   *
   * @returns {string}
   */
  function mintKey() {
    if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
      return crypto.randomUUID();
    }
    let out = 'draw-';
    for (let i = 0; i < 32; i += 1) out += Math.floor(Math.random() * 16).toString(16);
    return out;
  }

  /**
   * A save, as window.pwaMutationQueue.enqueue takes it — and, online, as
   * route_draw.js posts it directly (the same url, headers and body, plus
   * the key as the Idempotency-Key header).
   *
   * @param {string} url routes:create_drawn.
   * @param {string} csrf The page's CSRF token.
   * @param {Array<Waypoint>} points
   * @param {string} name
   * @param {string} key The Idempotency-Key the draft is tagged with.
   * @returns {{method: string, url: string, headers: Object<string, string>,
   *   body: string, idempotencyKey: string, kind: string}}
   */
  function createOperation(url, csrf, points, name, key) {
    return {
      method: 'POST',
      url: url,
      // Accept: JSON, so a refusal Django answers outside the view (a CSRF
      // failure) says which it is in a body the queue can keep.
      headers: { 'Content-Type': 'application/json', Accept: 'application/json', 'X-CSRFToken': csrf },
      body: JSON.stringify({ points: points, name: name }),
      idempotencyKey: key,
      kind: ROUTE_CREATE_KIND,
    };
  }

  /**
   * What a stored draft is now, read against the queue (SNOW-1262). See
   * the module header for the seven answers.
   *
   * A draft with no account on it — drawn signed out, or stored before
   * SNOW-1262 — belongs to whoever is signed in now, so a drawer who signs
   * in to save keeps the line they drew. A draft stamped with an account is
   * never shown to anyone else, signed in or not — but it is DESTROYED only
   * when a different account is signed in. Signed out, an expired session
   * or a principal not yet known leaves it stored and hidden ('hidden'):
   * a session that lapsed must not cost the owner the line they drew.
   *
   * @param {?{key?: ?string, principal?: ?string}} draft A parsed draft.
   * @param {?string|undefined} principal The account signed in now: null
   *   for none, undefined when it cannot be known yet.
   * @param {?{status: string}} row The queued row with the draft's key.
   * @param {?Object} ack The acknowledgement for the draft's key.
   * @returns {'none'|'foreign'|'hidden'|'landed'|'queued'|'failed'|'unsent'|'draft'}
   */
  function draftState(draft, principal, row, ack) {
    if (!draft) return 'none';
    if (draft.principal && !principal) return 'hidden';
    if (draft.principal && draft.principal !== principal) return 'foreign';
    if (!draft.key) return 'draft';
    if (ack) return 'landed';
    if (row) return row.status === 'failed' ? 'failed' : 'queued';
    return 'unsent';
  }

  /**
   * A short fingerprint of the body a save sends — the points and the name
   * exactly as createOperation encodes them (SNOW-1262). The draft keeps it
   * beside its key: core/idempotency.py refuses an old key with a different
   * body (a bare 409), so a draft edited since its key was sent needs a new
   * key, and an unchanged one must keep the old key to be deduplicated. A
   * 32-bit FNV-1a over the JSON: it only has to tell "the same body" from
   * "an edited one" on one device.
   *
   * @param {Array<Waypoint>} points
   * @param {string} name
   * @returns {string}
   */
  function bodyFingerprint(points, name) {
    const text = JSON.stringify({ points: points, name: name });
    let hash = 0x811c9dc5;
    for (let i = 0; i < text.length; i += 1) {
      hash ^= text.charCodeAt(i);
      hash = Math.imul(hash, 0x01000193) >>> 0;
    }
    return hash.toString(16).padStart(8, '0') + ':' + text.length;
  }

  /**
   * Remove the stored draft when it is the save with this Idempotency-Key —
   * tagged with it as in flight (`key`) or as refused (`failed`) — and
   * leave any other draft alone (SNOW-1262). The one place that knows the
   * draft's storage key and shape, for the two Discards: route_draw.js's,
   * and routes.js's when draw mode is not on the page (the route_drawing
   * flag off), which used to delete the queued row and leave its draft to
   * come back once drawing was switched on again.
   *
   * @param {string} key The discarded save's Idempotency-Key.
   * @param {?Storage} [storage] Where the draft is kept; localStorage.
   * @returns {boolean} Whether a draft was removed.
   */
  function forgetDraftFor(key, storage) {
    try {
      const store = storage || localStorage;
      const draft = parseDraft(store.getItem(DRAFT_KEY));
      if (!key || !draft || (draft.key !== key && draft.failed !== key)) return false;
      store.removeItem(DRAFT_KEY);
      return true;
    } catch (_err) {
      return false;
    }
  }

  /**
   * The bounding box of a list of points, `[west, south, east, north]` —
   * the shape `Route.bounds` has, so a route still waiting to sync can be
   * framed as a saved one is. Null for an empty list.
   *
   * @param {Array<Waypoint>} points
   * @returns {?Array<number>}
   */
  function pointsBounds(points) {
    if (!points || points.length === 0) return null;
    let west = Infinity;
    let south = Infinity;
    let east = -Infinity;
    let north = -Infinity;
    points.forEach(function (point) {
      west = Math.min(west, point[0]);
      east = Math.max(east, point[0]);
      south = Math.min(south, point[1]);
      north = Math.max(north, point[1]);
    });
    return [west, south, east, north];
  }

  /**
   * Whether a stored tap list fits its points: rising, from the first
   * point to the last.
   *
   * @param {any} taps
   * @param {number} count
   * @returns {boolean}
   */
  function tapsFit(taps, count) {
    if (!Array.isArray(taps) || taps.length === 0) return false;
    if (taps[0] !== 0 || taps[taps.length - 1] !== count - 1) return false;
    return taps.every(function (tap, i) {
      return Number.isInteger(tap) && (i === 0 || tap > taps[i - 1]);
    });
  }

  /**
   * A stored draft back, or null for anything that is not one — a stale
   * shape, a hand-edited value, a list with a bad point in it. A draft
   * with no points is no draft. A draft from before SNOW-1277, or with a
   * tap list that does not fit, has a tap at every point.
   *
   * @param {?string} raw
   * @returns {?{points: Array<Waypoint>, name: string, taps: Array<number>,
   *   key: ?string, failed: ?string, principal: ?string, sent: ?string}}
   */
  function parseDraft(raw) {
    if (typeof raw !== 'string' || !raw) return null;
    let value;
    try {
      value = JSON.parse(raw);
    } catch (_err) {
      return null;
    }
    if (!value || value.v !== 1 || !Array.isArray(value.points)) return null;
    if (value.points.length === 0 || value.points.length > MAX_WAYPOINTS) return null;
    if (!value.points.every(isWaypoint)) return null;
    /** @type {Array<Waypoint>} */
    const points = value.points.map(function (/** @type {Array<number>} */ point) {
      return /** @type {Waypoint} */ ([point[0], point[1]]);
    });
    /** @param {any} field */
    const text = function (field) {
      return typeof field === 'string' && field ? field : null;
    };
    return {
      points: points,
      name: typeof value.name === 'string' ? value.name : '',
      taps: tapsFit(value.taps, points.length) ? value.taps.slice() : everyIndex(points),
      key: text(value.key),
      failed: text(value.failed),
      principal: text(value.principal),
      sent: text(value.sent),
    };
  }

  /**
   * Which of swisstopo's networks draw mode shows (SNOW-1322).
   *
   * Hugo, 30 Oct 2026: "the Swisstopo routes should appear at the same
   * zoom as the SAC. And if the user toggles the snap option they should
   * appear". So nothing while "Snap to known ski routes" is off; from z9 the
   * whole network, thinned ('overview'); from z12 the full-detail lines
   * loaded for the view, which a tap snaps to ('detail').
   *
   * @param {number} zoom - The map's zoom.
   * @param {boolean} follow - Whether "Snap to known ski routes" is on.
   * @returns {'none'|'overview'|'detail'}
   */
  function networkMode(zoom, follow) {
    if (!follow || !(zoom >= NETWORK_OVERVIEW_MINZOOM)) return 'none';
    return zoom >= NETWORK_DETAIL_MINZOOM ? 'detail' : 'overview';
  }

  /**
   * Whether a tap can snap to the network at `zoom` (SNOW-1324).
   *
   * Hugo, 30 Oct 2026: "When zoomed out beyond snap level the toggle
   * should disable, and there should be messaging to tell the user they
   * have to zoom in in order to snap."
   *
   * @param {number} zoom
   * @returns {boolean}
   */
  function snapAvailable(zoom) {
    return zoom >= NETWORK_DETAIL_MINZOOM;
  }

  /**
   * The paint of swisstopo's network under a draft (SNOW-1319, SNOW-1322).
   *
   * From z12, where a tap snaps to it, a line to aim at: a solid amber
   * core on a white halo. Further out nothing snaps, so it is thin and
   * faint with no halo — Hugo, 30 Oct 2026: "we should reduce the opacity
   * of the network at 9-11, so it pops when you get to 12." Hidden, not
   * repainted, while following is off. 0.6 rather than the scoped 0.4:
   * at 0.4 the thinned lines all but vanished into the winter basemap at
   * z10.
   *
   * @returns {{core: Object<string, any>, halo: Object<string, any>}}
   */
  function networkPaint() {
    /** @param {number} below @param {number} from */
    const stepped = function (below, from) {
      return ['step', ['zoom'], below, NETWORK_DETAIL_MINZOOM, from];
    };
    return {
      core: {
        'line-color': NETWORK_COLOUR,
        'line-width': stepped(1.5, 2.5),
        'line-opacity': stepped(0.6, 1),
      },
      halo: {
        'line-color': NETWORK_HALO_COLOUR,
        'line-width': 5,
        'line-opacity': stepped(0, 0.9),
      },
    };
  }

  /**
   * Whether the panel should say the profile is being built (SNOW-1321).
   *
   * Hugo, 30 Oct 2026: "it should say 'Building profile' in the blank
   * space - so the user is aware." True from the moment a line of two or
   * more points changes until its preview is drawn: through the debounce
   * and the request alike. Offline no request is made, so nothing is
   * being built.
   *
   * @param {{count: number, fresh: boolean, waiting: boolean, online: boolean}} s
   *   `waiting` is a preview timer pending or a request in flight.
   * @returns {boolean}
   */
  function profileBuilding(s) {
    return s.count >= 2 && !s.fresh && s.waiting && s.online;
  }

  self.pwaRouteDrawCore = Object.freeze({
    DRAFT_KEY: DRAFT_KEY,
    MAX_WAYPOINTS: MAX_WAYPOINTS,
    savable: savable,
    addPoint: addPoint,
    undo: undo,
    addLeg: addLeg,
    undoLeg: undoLeg,
    lengthM: lengthM,
    formatKm: formatKm,
    durationParts: durationParts,
    statsParts: statsParts,
    guideCollection: guideCollection,
    serialiseDraft: serialiseDraft,
    parseDraft: parseDraft,
    ROUTE_CREATE_KIND: ROUTE_CREATE_KIND,
    mintKey: mintKey,
    createOperation: createOperation,
    draftState: draftState,
    pointsBounds: pointsBounds,
    bodyFingerprint: bodyFingerprint,
    forgetDraftFor: forgetDraftFor,
    NETWORK_COLOUR: NETWORK_COLOUR,
    NETWORK_OVERVIEW_MINZOOM: NETWORK_OVERVIEW_MINZOOM,
    NETWORK_DETAIL_MINZOOM: NETWORK_DETAIL_MINZOOM,
    networkMode: networkMode,
    snapAvailable: snapAvailable,
    networkPaint: networkPaint,
    profileBuilding: profileBuilding,
  });
})();
