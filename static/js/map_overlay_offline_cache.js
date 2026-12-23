/*
 * static/js/map_overlay_offline_cache.js — Offline read cache for the map's
 * favourites / community-reports / routes overlays (SNOW-492; routes
 * added by SNOW-687).
 *
 * Companion to favourites_offline.js (SNOW-418), same shape: a write-through
 * cache keyed into IndexedDB (``data:map_overlays``, ``db.js`` schema v4) on
 * every successful overlay fetch, and a read-back on a failed one so the map
 * can still install the overlay while offline. Unlike favourites_offline.js
 * this file does not hook DOM/HTMX events itself — ``map.js``'s
 * ``ensureOverlayLoaded`` calls ``putOverlay`` / ``getOverlay`` directly
 * around its own fetch, because the map's overlay toggles are plain fetch()
 * calls, not HTMX swaps.
 *
 * Storage shape
 * -------------
 * One row per resource: ``{ key, geojson, cached_at, principal }``, keyed by
 * ``resource`` (``'favourites'``, ``'community_reports'``, ``'weather'``,
 * ``'routes'``, ``'trip_lines'`` (SNOW-1731) or, since SNOW-1320, ``'ski_summits'`` — search's SAC summit
 * list, which is not GeoJSON but rides in the same ``geojson`` field). Expiry is a caller concern, not enforced here — favourites
 * and routes never expire (both are the user's own stored data, changed only
 * by the user); community reports apply the existing 48h age-opacity horizon
 * at read-back time (see ``withCommunityReportsAgeOpacity`` in map.js), so
 * ``cached_at`` is recorded only for observability, not as a store-level
 * cutoff.
 *
 * ``principal`` (SNOW-493) partitions **account-specific** rows by the
 * signed-in account — ``window.pwaDb.context().user_id``, normalised to
 * ``null`` for anonymous sessions — so a cached favourites row from one
 * account can never be read back after a different account signs in on the
 * same browser. Only resources in ``PRINCIPAL_SCOPED`` (``favourites`` and,
 * since SNOW-687, ``routes``) carry and validate a ``principal``.
 * ``community_reports`` and ``weather`` are public data with no account
 * binding, so neither is partitioned (nor is ``ski_summits``): a report cached while signed in must stay
 * readable after logout, and an anonymous report after login — tying it to a
 * principal would wrongly hide public data across an account change.
 *
 * No exports beyond ``window.pwaMapOverlayCache`` — every call site in
 * map.js reaches this via that global.
 */

(function () {
  'use strict';

  const STORE = 'data:map_overlays';

  // SNOW-493: resources whose cached rows are partitioned by the signed-in
  // account. Only account-specific data belongs here — favourites are a
  // user's own saved locations, and SNOW-687's routes are the user's own
  // uploaded tracks, which is if anything a stronger case: a GPX track is a
  // record of where somebody actually went, and it must not read back into
  // a different account's session on a shared browser.
  // ``community_reports`` is public and is intentionally absent, so it
  // round-trips across sign-in/sign-out.
  // SNOW-1731: and ``trip_lines``, every line of the reader's trips — where
  // they went, or are going, which is theirs as much as a route is.
  const PRINCIPAL_SCOPED = new Set(['favourites', 'routes', 'trip_lines']);

  /**
   * True when ``window.pwaDb`` is present and the app is not in the
   * terminal Reset Required state. Every DB access in this file is guarded
   * by this check first, mirroring favourites_offline.js.
   *
   * @returns {boolean}
   */
  function dbReady() {
    return (
      typeof window.pwaDb === 'object' && !window.pwaDb.isResetRequired()
    );
  }

  /**
   * The current principal — the ``<meta name="pwa-user-id">`` value read
   * via ``window.pwaDb.context().user_id``, normalised so an empty string /
   * ``undefined`` reads as ``null`` (anonymous). Mirrors
   * ``mutation_queue.js``'s ``_currentPrincipal()``. Guarded end to end:
   * returns ``null`` on any throw, or when ``window.pwaDb`` isn't available.
   *
   * @returns {string|null}
   */
  function _currentPrincipal() {
    try {
      if (typeof window.pwaDb !== 'object') return null;
      const userId = window.pwaDb.context().user_id;
      return userId === undefined || userId === '' ? null : userId;
    } catch (_e) {
      return null;
    }
  }

  /**
   * Write-through: cache the given GeoJSON payload for ``resource``. Best
   * effort — never throws, so a broken cache write can't break the overlay
   * fetch it rides on.
   *
   * @param {string} resource - ``'favourites'``, ``'community_reports'``,
   *   ``'weather'``, ``'routes'`` or ``'ski_summits'``
   * @param {object} geojson - the fetched FeatureCollection
   * @returns {Promise<void>}
   */
  async function putOverlay(resource, geojson) {
    if (!dbReady() || !resource || !geojson) return;
    try {
      const record = {
        key: resource,
        geojson,
        cached_at: new Date().toISOString(),
      };
      // Only stamp a principal on account-specific resources; public
      // resources (community_reports) stay principal-free so they read
      // back regardless of who is signed in.
      if (PRINCIPAL_SCOPED.has(resource)) {
        record.principal = _currentPrincipal();
      }
      await window.pwaDb.put(STORE, record);
    } catch (_e) {
      // Non-fatal — the cache is best-effort.
    }
  }

  /**
   * SNOW-1418: the same read as ``getOverlay``, keeping apart the two
   * answers it folds into ``null``. ``{ geojson }`` means the store
   * answered — ``geojson`` is ``null`` when nothing is cached for this
   * reader (absent, or another principal's row). ``null`` means the store
   * could not be read (no ``pwaDb``, Reset Required, or a throw), so the
   * Downloads inventory keeps its stage reading rather than calling every
   * stamped route or report missing.
   *
   * @param {string} resource
   * @returns {Promise<{ geojson: object | null } | null>}
   */
  async function readOverlay(resource) {
    if (!dbReady() || !resource) return null;
    try {
      const record = await window.pwaDb.get(STORE, resource);
      // SNOW-812: this read returns null three ways — nothing cached, a
      // row cached under a different principal (SNOW-493's account-switch
      // guard), and a throw. Offline they are indistinguishable to the
      // caller and all of them look like "the overlay just isn't there".
      // `principalMatch: false` is the one that surprises people: the row
      // IS on the device, it just belongs to another session.
      const principalMatch =
        !PRINCIPAL_SCOPED.has(resource) || record?.principal === _currentPrincipal();
      window.pwaDebugLog?.record('idb', 'overlay.read', {
        store: STORE,
        key: resource,
        found: !!(record && record.geojson),
        principalScoped: PRINCIPAL_SCOPED.has(resource),
        principalMatch,
        cachedAt: (record && record.cached_at) || null,
      });
      if (!record || !record.geojson || !principalMatch) return { geojson: null };
      return { geojson: record.geojson };
    } catch (_e) {
      window.pwaDebugLog?.record('idb', 'overlay.read', {
        store: STORE,
        key: resource,
        error: true,
      });
      return null;
    }
  }

  /**
   * Read back the cached GeoJSON payload for ``resource``, or ``null`` if
   * nothing is cached or the DB isn't ready. For account-specific
   * resources (``PRINCIPAL_SCOPED``, i.e. favourites and routes) also
   * returns ``null`` when the cached row belongs to a different principal
   * than the one currently signed in (SNOW-493) — a row with no
   * ``principal`` at all (written before that fix) never matches, so it
   * can't leak across an account switch either. Public resources
   * (community_reports) skip the principal check entirely and read back for
   * any session.
   *
   * @param {string} resource - ``'favourites'``, ``'community_reports'``,
   *   ``'weather'``, ``'routes'`` or ``'ski_summits'``
   * @returns {Promise<object | null>}
   */
  async function getOverlay(resource) {
    const read = await readOverlay(resource);
    return read ? read.geojson : null;
  }

  Object.defineProperty(window, 'pwaMapOverlayCache', {
    value: Object.freeze({ putOverlay, getOverlay, readOverlay }),
    writable: false,
    configurable: false,
  });
})();
