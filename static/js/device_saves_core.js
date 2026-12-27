// @ts-check
/*
 * static/js/device_saves_core.js — the rules for a guest's saved places
 * (SNOW-1760, docs/decisions/a-guests-saves-live-on-the-device.md).
 *
 * A guest saves from the same controls as anyone. Those controls call the
 * favourites URLs with the bodies they always sent; device_saves.js answers
 * on the device instead of the server, and this module says how: what a
 * request asks for, what it does to the saved rows, and what the map draws
 * with no signal. Pure: no storage, no DOM, no network.
 *
 * A row, in the `data:device_saves` store (db.js):
 *
 *   {id, kind, ref, name, lat, lon, saved_at, claimed_by,
 *    region_id, region_name, height_m, resolved}
 *
 * `kind` is "pin", "resort", "place" or "region". `ref` is the resort's
 * slug, the place's short id or the region's id, and "" for a pin.
 * `saved_at` is milliseconds. `claimed_by` is null for a guest's row, and
 * the account a sign-in started moving it to otherwise. The last four are
 * what the server answered about it once, `resolved` saying that it did.
 */
(function deviceSavesCoreInit() {
  'use strict';

  /**
   * @typedef {{
   *   id: string, kind: string, ref: string, name: string,
   *   lat: ?number, lon: ?number, saved_at: number, claimed_by: ?string,
   *   region_id: string, region_name: string, height_m: ?number,
   *   resolved: boolean,
   * }} DeviceSave
   * @typedef {{
   *   act: 'save'|'toggle'|'rename'|'remove', kind?: string, ref?: string,
   *   id?: string, name?: string, lat?: ?number, lon?: ?number,
   * }} Write
   * @typedef {{name?: string, lat?: ?number, lon?: ?number}} About What the
   *   control knows of the place it saves, for a list drawn with no signal.
   * @typedef {{
   *   create: string, resortCreate: string, placeSave: string,
   *   regionToggle: string, rename: string, remove: string,
   * }} WriteUrls
   * @typedef {{
   *   status: number, body: ?object, put: ?DeviceSave, drop: ?DeviceSave,
   * }} Outcome
   */

  const NAME_MAX = 100;
  // Two pins this close (0.1 m) are one pin saved twice, as the server says.
  const SAME_POINT_DEG = 1e-6;

  /**
   * The variable part of an address made from a template, or null.
   *
   * @param {string} template A path holding `token` once.
   * @param {string} token
   * @param {string} path
   * @returns {?string}
   */
  function partOf(template, token, path) {
    if (!template) return null;
    const at = template.indexOf(token);
    if (at < 0) return null;
    const head = template.slice(0, at);
    const tail = template.slice(at + token.length);
    if (path.length <= head.length + tail.length) return null;
    if (!path.startsWith(head) || !path.endsWith(tail)) return null;
    const part = path.slice(head.length, path.length - tail.length);
    if (part.includes('/')) return null;
    try {
      return decodeURIComponent(part);
    } catch (_err) {
      return null;
    }
  }

  /**
   * @param {?string} value
   * @returns {?number}
   */
  function coordinate(value) {
    if (value === null || value.trim() === '') return null;
    const number = Number(value);
    return Number.isFinite(number) ? number : null;
  }

  /**
   * What a POST to a favourites URL asks for, or null when it is not one of
   * the writes a device answers.
   *
   * @param {WriteUrls} urls
   * @param {string} path The request's path.
   * @param {URLSearchParams} fields Its form fields.
   * @returns {?Write}
   */
  function readWrite(urls, path, fields) {
    if (path === urls.create) {
      return {
        act: 'save',
        kind: 'pin',
        ref: '',
        name: fields.get('name') || '',
        lat: coordinate(fields.get('lat')),
        lon: coordinate(fields.get('lon')),
      };
    }
    if (path === urls.resortCreate) {
      return { act: 'save', kind: 'resort', ref: fields.get('resort_slug') || '' };
    }
    if (path === urls.placeSave) {
      return { act: 'save', kind: 'place', ref: fields.get('short_id') || '' };
    }
    const region = partOf(urls.regionToggle, 'XX-0000', path);
    if (region) return { act: 'toggle', kind: 'region', ref: region };
    const renamed = partOf(urls.rename, '__UUID__', path);
    if (renamed) return { act: 'rename', id: renamed, name: fields.get('name') || '' };
    const removed = partOf(urls.remove, '__UUID__', path);
    if (removed) return { act: 'remove', id: removed };
    return null;
  }

  /**
   * The rows a guest sees: those no account has started to take.
   *
   * @param {DeviceSave[]} rows
   * @returns {DeviceSave[]} Newest first, as an account's are.
   */
  function guestRows(rows) {
    return rows
      .filter((row) => row.claimed_by === null)
      .sort((a, b) => b.saved_at - a.saved_at);
  }

  /**
   * The row that already holds what is being saved, or null.
   *
   * @param {DeviceSave[]} rows
   * @param {string} kind
   * @param {string} ref
   * @param {?number} [lat]
   * @param {?number} [lon]
   * @returns {?DeviceSave}
   */
  function find(rows, kind, ref, lat, lon) {
    return (
      rows.find((row) => {
        if (row.kind !== kind) return false;
        if (kind !== 'pin') return row.ref === ref;
        if (typeof lat !== 'number' || typeof lon !== 'number') return false;
        if (row.lat === null || row.lon === null) return false;
        return (
          Math.abs(row.lat - lat) <= SAME_POINT_DEG && Math.abs(row.lon - lon) <= SAME_POINT_DEG
        );
      }) || null
    );
  }

  /**
   * @param {number} status
   * @param {?object} [body]
   * @returns {Outcome}
   */
  function answer(status, body) {
    return { status: status, body: body || null, put: null, drop: null };
  }

  /**
   * @param {Write} write
   * @param {About} about
   * @param {string} id
   * @param {number} now
   * @returns {DeviceSave}
   */
  function rowFor(write, about, id, now) {
    const pin = write.kind === 'pin';
    const known = pin ? write : about;
    return {
      id: id,
      kind: write.kind || '',
      ref: write.ref || '',
      name: (known.name || '').trim().slice(0, NAME_MAX),
      lat: Number.isFinite(known.lat) ? (known.lat ?? null) : null,
      lon: Number.isFinite(known.lon) ? (known.lon ?? null) : null,
      saved_at: now,
      claimed_by: null,
      region_id: '',
      region_name: '',
      height_m: null,
      resolved: false,
    };
  }

  /**
   * @param {DeviceSave[]} rows
   * @param {Write} write
   * @param {{about?: About, id: string, now: number, limit: number}} context
   * @returns {Outcome}
   */
  function save(rows, write, context) {
    if (write.kind === 'pin') {
      if (typeof write.lat !== 'number' || Math.abs(write.lat) > 90) return answer(400);
      if (typeof write.lon !== 'number' || Math.abs(write.lon) > 180) return answer(400);
    } else if (!write.ref) {
      return answer(400);
    }
    const held = find(rows, write.kind || '', write.ref || '', write.lat, write.lon);
    if (held) return answer(200, { uuid: held.id });
    if (rows.length >= context.limit) return answer(409);
    const row = rowFor(write, context.about || {}, context.id, context.now);
    return { status: 200, body: { uuid: row.id }, put: row, drop: null };
  }

  /**
   * What a write does to a guest's rows, and the answer to give: the status
   * and body the server gives an account for the same request.
   *
   * @param {DeviceSave[]} rows `guestRows`'s answer.
   * @param {Write} write
   * @param {{about?: About, id: string, now: number, limit: number}} context
   *   `id` is a fresh uuid, used only for a new row.
   * @returns {Outcome}
   */
  function apply(rows, write, context) {
    if (write.act === 'save') return save(rows, write, context);
    if (write.act === 'toggle') {
      const pinned = find(rows, 'region', write.ref || '');
      if (pinned) return { status: 200, body: { pinned: false }, put: null, drop: pinned };
      const outcome = save(rows, write, context);
      return outcome.put ? { ...outcome, body: { pinned: true } } : outcome;
    }
    const row = rows.find((each) => each.id === write.id);
    if (!row) return answer(404);
    if (write.act === 'remove') return { status: 200, body: null, put: null, drop: row };
    const name = (write.name || '').trim();
    if (name.length > NAME_MAX) return answer(400);
    return { status: 200, body: null, put: { ...row, name: name }, drop: null };
  }

  /**
   * What the server is told of some rows (apps/favourites/device.py). The
   * account a row is moving to stays here.
   *
   * @param {DeviceSave[]} rows
   * @returns {string}
   */
  function payload(rows) {
    return JSON.stringify(
      rows.map((row) => ({
        id: row.id,
        kind: row.kind,
        ref: row.ref,
        name: row.name,
        lat: row.lat,
        lon: row.lon,
        saved_at: row.saved_at,
        region_id: row.region_id,
        height_m: row.height_m,
        resolved: row.resolved,
      }))
    );
  }

  /**
   * The rows changed by what a feed says of them: their names, where they
   * are, their regions and heights, so each is looked up once.
   *
   * @param {DeviceSave[]} rows
   * @param {any} feed `favourites:device_feed`'s answer.
   * @returns {DeviceSave[]} The changed ones, to store.
   */
  function learn(rows, feed) {
    const facts = (feed && feed.facts) || {};
    /** @type {Map<string, number[]>} */
    const points = new Map();
    for (const feature of (feed && feed.features) || []) {
      points.set(feature.properties?.uuid, feature.geometry?.coordinates || []);
    }
    const changed = [];
    for (const row of rows) {
      const fact = facts[row.id];
      if (!fact || row.resolved) continue;
      const [lon, lat] = points.get(row.id) || [];
      const pin = row.kind === 'pin';
      changed.push({
        ...row,
        name: pin ? row.name : fact.name || row.name,
        lat: pin || typeof lat !== 'number' ? row.lat : lat,
        lon: pin || typeof lon !== 'number' ? row.lon : lon,
        region_id: fact.region_id || '',
        region_name: fact.region_name || '',
        height_m: typeof fact.height_m === 'number' ? fact.height_m : null,
        resolved: true,
      });
    }
    return changed;
  }

  /**
   * The map feed as the device alone can draw it: the shape
   * `favourites:geojson` answers with.
   *
   * @param {DeviceSave[]} rows
   * @returns {{type: string, features: object[]}}
   */
  function feedOf(rows) {
    const placed = rows.filter((row) => row.lat !== null && row.lon !== null);
    return {
      type: 'FeatureCollection',
      features: placed.map((row) => {
        const resort = row.kind === 'resort';
        return {
          type: 'Feature',
          geometry: { type: 'Point', coordinates: [row.lon, row.lat] },
          properties: {
            uuid: row.id,
            name: row.name,
            created_at: new Date(row.saved_at).toISOString(),
            kind: row.kind,
            short_id: row.kind === 'place' ? row.ref : null,
            resort_slug: resort ? row.ref : null,
            resort_name: resort ? row.name : null,
            resort_region_id: resort ? row.region_id || null : null,
            resort_region_name: resort ? row.region_name || null : null,
            region_id: row.region_id || null,
            region_name: row.region_name || null,
          },
        };
      }),
    };
  }

  /**
   * The names a list shows with no signal, A to Z.
   *
   * @param {DeviceSave[]} rows
   * @param {'saved'|'places'|'regions'} list Everything; what "Your places"
   *   holds; or the regions "Your regions" does.
   * @param {string} unnamed What a pin with no name is called.
   * @returns {string[]}
   */
  function namesFor(rows, list, unnamed) {
    /** @type {string[]} */
    const names = [];
    for (const row of rows) {
      if (list === 'regions') {
        if (row.kind === 'region') names.push(row.name || row.ref);
        else if (row.kind === 'resort' && row.region_name) names.push(row.region_name);
      } else if (list === 'saved' || row.kind !== 'region') {
        names.push(row.name || (row.kind === 'pin' ? unnamed : row.ref));
      }
    }
    return [...new Set(names)].sort((a, b) => a.localeCompare(b));
  }

  /**
   * What becomes of a row after the server answers its move into an account.
   *
   * @param {number} status
   * @param {boolean} json Whether the answer is JSON: the idempotency
   *   layer's own 409, "ask again", is; the limit's is a page of HTML.
   * @returns {'moved'|'refused'|'full'|'later'} `later` leaves it for the
   *   next page load: a passing fault, or a session that has ended.
   */
  function moveOutcome(status, json) {
    if (status >= 200 && status < 300) return 'moved';
    if (status === 409 && !json) return 'full';
    if (status === 400 || status === 404) return 'refused';
    return 'later';
  }

  self.pwaDeviceSavesCore = Object.freeze({
    readWrite: readWrite,
    guestRows: guestRows,
    find: find,
    apply: apply,
    payload: payload,
    learn: learn,
    feedOf: feedOf,
    namesFor: namesFor,
    moveOutcome: moveOutcome,
  });
})();
