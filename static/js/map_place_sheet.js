/*
 * static/js/map_place_sheet.js — the place sheet a resort or pin tap opens
 * (SNOW-1100; a resort's on every width since SNOW-1161, a saved pin's
 * since SNOW-1519).
 *
 * A tap on a resort pin or a saved pin opened a 320px popup anchored above
 * it, which on a phone covered the ground around
 * the place the reader had asked about. On a phone the tap now opens
 * #place-sheet at HALF (every kind since SNOW-1524) — the header (the
 * place's tile, kind, name, one detail line and its action), then the
 * bulletin and the day's weather — over a map it leaves room on; dragging
 * up reveals the region's problems and the links onward (FULL), and down
 * leaves the header alone (PEEK). The detents are SNOW-1097's, bound by
 * `window.MapSheet.attach` because the partial declares them.
 *
 * A RESORT OPENS HERE ON A DESKTOP TOO (SNOW-1161). There the sheet is the
 * inset panel `_overlay_sheet.html` draws at `sm` and up, with no detents.
 * The resort popup map.js anchored there described a resort a third way —
 * no danger, no weather, a third Save control — and was retired; see
 * docs/decisions/the-map-opens-a-resort-in-the-sheet.md.
 *
 * A SAVED PIN OPENS HERE ON A DESKTOP TOO (SNOW-1519). Its desktop popup
 * showed the name, the saved time and ×, and nothing else; the sheet has
 * the same "…" menu the phone's has. So this module answers for every kind
 * it can load — a resort, a saved pin, the reader's location — at every
 * width, and declines anything else.
 *
 * map.js decides which surface a tap opens and calls
 * `window.pwaPlaceSheet.open({kind, id, name, createdAt})`; this module
 * fetches the body (apps/map/place_sheet.py) for the day the map is
 * showing and paints it. A newer open drops an older answer.
 *
 * Every open and every close, by any route, dispatches
 * `snowdesk:place-sheet-changed` (detail `{kind, id}`, or null on a close),
 * so map.js can drop the one resort pin it drew for a sheet the reader has
 * moved off (SNOW-1504).
 *
 * THE ACTIONS. A resort's Save star is favourites.js's own [data-resort-star]
 * handler, unchanged; this module turns the star at once (the create is
 * queued, possibly offline).
 *
 * A RESORT'S STAR IS PAINTED HERE (SNOW-1318). The body names nobody, so
 * one copy serves every reader and a download keeps it for offline; it
 * renders the star as a disabled outline beside a hidden sign-in link.
 * `paintStar` reads the reader's pinned resorts from map.js
 * (`window.pwaFavouritedResorts`, the favourites feed, offline from the
 * overlay cache): a reader who cannot save gets the link; a signed-in one
 * gets the star, filled or not, once the feed is read — until then it
 * stays the disabled outline. It is repainted whenever map.js announces
 * `snowdesk:favourited-resorts-changed` and on `snowdesk:favourites-changed`,
 * so a resort's body is no longer re-read when the favourites change; a
 * saved pin's still is. OFFLINE, a resort's sheet is the one a download
 * kept for that day ('public-partial'); a day it did not take says so.
 * If the feed cannot be read at all (network and overlay cache both
 * fail), the star is enabled unfilled rather than left disabled for ever.
 *
 * A saved pin's "…" menu carries the panel row's items: Share hands
 * the server-composed "<name> - <what3words link>" to window.pwaShare, as
 * the panel does; Rename edits the name in place through
 * window.pwaRowRenameCommit, as the panel does; Delete confirms and posts,
 * then closes the sheet. Each change announces `snowdesk:favourites-changed`,
 * which is what makes the map and the panel re-read the list.
 *
 * OFFLINE (SNOW-1313), a saved pin's sheet is the one a download kept for
 * the reader and that day: the request carries the map's day (`?d=`), and
 * the service worker answers it from the copy stamped for whoever is signed
 * in ('private-partial' in basemap_cache_core.js). A day the device does not
 * hold falls back to the pin's name and saved time, which the map holds
 * without a request, and says the day is not
 * downloaded.
 *
 * "FULL FORECAST" OPENS THE MAP'S WEATHER SHEET (SNOW-1313), online and
 * offline alike: the link names the borrowed point's short id, and a click
 * opens `window.pwaWeatherDetail` for that point on the map's current day
 * rather than navigating — the same day the download dated the weather
 * sheet with, so offline it finds the saved one. The `href` is the no-JS
 * fallback.
 *
 * YOUR LOCATION (SNOW-1395). map_geolocate.js opens a third kind,
 * `{kind: 'location', lat, lon, altitude}`, when the reader taps the blue
 * locate-me dot — on every width, as a resort's, and at HALF. The body is
 * read for the fix on the map's day (place_sheet.location_sheet_partial,
 * `no-store`: nothing keeps where the reader stood). Its star saves the
 * spot as a dropped pin: this module turns it, favourites.js queues the
 * same create the favourites panel's form posts. OFFLINE — or when the
 * read outlasts LOCATION_BUDGET_MS — it still opens: the device's own
 * altitude reading (when it gave one) and a line saying the rest needs a
 * connection (Hugo, 3 Nov 2026: degrade gracefully).
 *
 * CONDITIONS ON OR OFF. The Conditions switch changes the map, not the
 * sheet (Hugo, 30 Nov 2026: "the toggle is the map, not the data"). The
 * sheet reads the map's day and shows the same body either way, and a
 * mode change asks for nothing. SNOW-1422's Terrain Today row, which read
 * today and stood in for the day's sections, is gone.
 *
 * SUGGESTIONS (SNOW-1610). A listed place's facts carry an Add
 * ([data-suggest-toggle]) that opens the inline form under it, and so does
 * "Not a ski village?". The body arrives over fetch, so htmx never sees the
 * form: its submit is taken here, posted with `HX-Request: true` (the view
 * is @require_htmx), and on success the sheet re-reads its body, where the
 * suggestion now shows as the reader's own. A refusal toasts the server's
 * translated message. A signed-out reader's Add is the sign-in link, bound
 * to the live map url as `next` as the star's is.
 *
 * PAUSED DURING PLAYBACK (SNOW-1239). While the timeline plays the sheet
 * stays open under a "Playback in progress" band
 * (window.pwaSheetPlayback, sheet_playback_core.js), fetches nothing for
 * its frames, and loads once, for the day playback stopped on, when it
 * stops. A newer ask, and every close, aborts the one in flight.
 */

(function placeSheetInit() {
  'use strict';

  const sheet = document.getElementById('place-sheet');
  const mapEl = document.getElementById('map');
  const playback = window.pwaSheetPlayback;
  if (!sheet || !mapEl || !window.MapSheet || !playback) return;

  const RESORT_URL = mapEl.dataset.resortSheetUrl || '';
  const FAVOURITE_URL = mapEl.dataset.favouriteSheetUrl || '';
  const LOCATION_URL = mapEl.dataset.locationSheetUrl || '';
  // SNOW-1608: a listed place's body, keyed on its short id.
  const PLACE_URL = mapEl.dataset.placeSheetUrl || '';
  const NIL_UUID = '00000000-0000-0000-0000-000000000000';

  const STRINGS = self.pwaStrings.read('place-sheet-strings-template', {
    loading: 'Loading place details…',
    failed: 'Place details are unavailable offline.',
    'share-copied': 'Copied.',
    'share-failed': 'Could not share this pin.',
    'rename-failed': 'Could not rename this pin — please try again.',
    'delete-failed': 'Could not delete this pin — please try again.',
    notDownloaded: "This day isn't downloaded for offline use.",
    unreachable: "Couldn't load this.",
    retry: 'Try again',
    'location-title': 'Your location',
    'location-offline': 'The bulletin and weather need a connection.',
    'location-saved': 'Saved as a pin.',
    'location-save-failed': 'Could not save this spot on this device — please try again.',
    'place-saved': 'Saved.',
    'place-save-failed': 'Could not save this place on this device — please try again.',
    'suggest-sent': 'Thanks — staff will check it.',
    'suggest-failed': 'Could not send this — please try again.',
  });

  // SNOW-1313: the header the service worker's offline-miss 504 carries
  // (`OFFLINE_MISS_HEADER` in sw.js; map_region_sheet.js holds a third copy).
  const OFFLINE_MISS_HEADER = 'X-SW-Offline-Miss';

  // SNOW-1395: how long the "Your location" read may take before the sheet
  // paints what the device knows — the worker's own navigation budget.
  const LOCATION_BUDGET_MS = 5000;

  // One request in flight: a newer open supersedes it, and a close by any
  // route (onTeardown) aborts it.
  const guard = playback.createGuard();
  // SNOW-1239: a reload the sheet skipped while the timeline played, to
  // make once when it stops.
  let pendingRefresh = false;

  /**
   * Say which place the sheet now shows, or that it shows none (SNOW-1504).
   *
   * map.js draws the resort the reader asked for while its sheet is the one
   * open, and drops it when the sheet moves to another place or closes.
   *
   * @param {?{kind: string, id: string}} which The place now open, or null.
   * @returns {void}
   */
  const announcePlace = (which) => {
    document.dispatchEvent(new CustomEvent('snowdesk:place-sheet-changed', {
      detail: which ? { kind: which.kind, id: String(which.id) } : null,
    }));
  };

  const controller = window.MapSheet.attach(sheet, {
    onTeardown: () => {
      guard.invalidate();
      pendingRefresh = false;
      playback.markPaused(sheet, false);
      // A close by any route — the ×, Escape, a drag below peek, another
      // overlay opening — not only close() below.
      announcePlace(null);
    },
  });
  const toast = window.MapSheet.toast || function () {};

  // The path favourites:save_place serves (the star's data-save-url).
  const PLACE_SAVE_PATH = '/favourites/partials/place/save/';
  /** @type {?{kind: string, id: string, name?: string, createdAt?: string,
   *   lat?: number, lon?: number, altitude?: ?number}} */
  let place = null;
  /** @type {?string} */
  let dateKey = null;

  /**
   * Replace the sheet's body with a heading and an optional line, both
   * marked as PEEK, and an optional note under them.
   *
   * @param {string} title
   * @param {string} [line]
   * @param {string} [note] SNOW-1313: "this day isn't downloaded".
   * @returns {void}
   */
  const paintLines = (title, line, note, retry = false) => {
    const wrap = document.createElement('div');
    wrap.setAttribute('data-sheet-peek', '');
    wrap.className = 'px-2';
    const h = document.createElement('p');
    h.className = title ? 'truncate text-base font-semibold text-text-1' : 'text-sm text-text-2';
    h.textContent = title || line || '';
    wrap.appendChild(h);
    if (title && line) {
      const p = document.createElement('p');
      p.className = 'text-meta text-text-2';
      p.textContent = line;
      wrap.appendChild(p);
    }
    if (note) {
      const n = document.createElement('p');
      n.className = 'mt-2 text-sm text-text-2';
      n.setAttribute('data-testid', retry ? 'place-sheet-unreachable' : 'place-sheet-not-downloaded');
      n.textContent = note;
      wrap.appendChild(n);
    }
    if (retry) {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'mt-2 text-sm font-semibold text-text-1 underline';
      button.setAttribute('data-sheet-retry', '');
      button.textContent = STRINGS.retry;
      wrap.appendChild(button);
    }
    sheet.replaceChildren(wrap);
  };

  /**
   * Paint a resort body's Save star from the reader's pinned resorts
   * (SNOW-1318).
   *
   * Without map.js's accessor the star stays as rendered, a disabled
   * outline. With it, the star is painted once the feed is read — filled
   * with its uuid when saved, filled and still disabled while a save is
   * queued. A guest's feed comes from the device (SNOW-1760).
   * Unread, it asks for the feed, which announces itself when it lands.
   *
   * @returns {void}
   */
  const paintStar = () => {
    const resorts = window.pwaFavouritedResorts;
    const star = /** @type {?HTMLButtonElement} */ (sheet.querySelector('[data-resort-star]'));
    if (!resorts || !star) return;
    const state = resorts.stateFor(star.getAttribute('data-resort-slug') || '');
    if (!state) {
      star.disabled = true;
      // A feed that lands announces itself and repaints. One that cannot be
      // read (network and overlay cache both failed) leaves no state: the
      // star is enabled as an outline then, so a tap saves through
      // favourites.js, which re-asks — not a disabled outline for ever.
      Promise.resolve(resorts.load())
        .catch(() => {})
        .then(() => {
          if (!star.isConnected || resorts.stateFor(star.getAttribute('data-resort-slug') || '')) return;
          star.disabled = false;
        });
      return;
    }
    const favourited = !!state.favourited;
    const queued = favourited && !state.uuid;
    star.setAttribute('data-favourited', favourited ? 'true' : 'false');
    star.setAttribute('data-favourite-uuid', state.uuid || '');
    star.setAttribute('aria-pressed', favourited ? 'true' : 'false');
    const label = star.getAttribute(favourited ? 'data-label-remove' : 'data-label-save') || '';
    if (label) {
      star.setAttribute('aria-label', label);
      star.setAttribute('title', label);
    }
    star.querySelector('svg')?.setAttribute('fill', favourited ? 'currentColor' : 'none');
    if (queued) star.setAttribute('aria-busy', 'true');
    else star.removeAttribute('aria-busy');
    star.disabled = queued;
  };

  /**
   * Fill a listed place's star when a guest has saved it (SNOW-1760). The
   * server renders an account's; it cannot know a guest's, whose saves are
   * on the device.
   *
   * @returns {Promise<void>}
   */
  const paintPlaceStar = async () => {
    const star = /** @type {?HTMLButtonElement} */ (sheet.querySelector('[data-place-star]'));
    const saved = window.pwaSavedPlaces;
    if (!star || !saved?.onDevice()) return;
    const shortId = star.getAttribute('data-short-id');
    const row = (await saved.list()).find(
      (/** @type {any} */ each) => each.kind === 'place' && each.ref === shortId,
    );
    if (!row || !star.isConnected) return;
    star.setAttribute('data-favourited', 'true');
    star.setAttribute('data-favourite-uuid', row.id);
    star.setAttribute('data-delete-url', saved.removeUrl(row.id));
    star.setAttribute('aria-pressed', 'true');
    const label = star.getAttribute('data-label-remove') || '';
    star.setAttribute('aria-label', label);
    star.setAttribute('title', label);
    star.querySelector('svg')?.setAttribute('fill', 'currentColor');
  };

  /** @returns {string} The body's URL for the open place, or "". */
  const urlFor = () => {
    if (!place) return '';
    let url = '';
    /** @type {Array<string>} */
    const query = [];
    if (place.kind === 'resort' && RESORT_URL) {
      url = RESORT_URL.replace('__SLUG__', encodeURIComponent(place.id));
    } else if (place.kind === 'favourite' && FAVOURITE_URL) {
      url = FAVOURITE_URL.replace(NIL_UUID, encodeURIComponent(place.id));
    } else if (place.kind === 'place' && PLACE_URL) {
      url = PLACE_URL.replace('__SHORTID__', encodeURIComponent(place.id));
    } else if (place.kind === 'location' && LOCATION_URL && isFinite(place.lat) && isFinite(place.lon)) {
      url = LOCATION_URL;
      query.push('lat=' + encodeURIComponent(String(place.lat)));
      query.push('lon=' + encodeURIComponent(String(place.lon)));
      if (typeof place.altitude === 'number' && isFinite(place.altitude)) {
        query.push('alt=' + encodeURIComponent(String(Math.round(place.altitude))));
      }
      // SNOW-1728: the class is rated by the slope the map paints by.
      const riskSlope = window.pwaRiskSlope;
      if (riskSlope) {
        query.push('slope=' + (riskSlope.within40m() ? 'radius' : 'point'));
        query.push('gentle=' + (riskSlope.gentle() ? '1' : '0'));
      }
    }
    if (url && dateKey) query.push('d=' + encodeURIComponent(dateKey));
    return url && query.length ? url + '?' + query.join('&') : url;
  };

  /**
   * The offline "Your location" body: the device's altitude as the title
   * when it gave one, and a line saying the rest needs a connection.
   *
   * @param {{altitude?: ?number}} which
   * @returns {void}
   */
  const paintLocationOffline = (which) => {
    const altitude = which && typeof which.altitude === 'number' && isFinite(which.altitude)
      ? Math.round(which.altitude).toLocaleString('en-GB') + '\u00a0m'
      : '';
    paintLines(altitude || STRINGS['location-title'], STRINGS['location-offline']);
  };

  /**
   * Fetch and paint the body for the open place. Over a plain fetch rather
   * than htmx.ajax so a response that lost the race to a newer tap can be
   * dropped before it paints; the body is server-rendered with autoescaping
   * on, the grounds every sheet on the map injects HTML on.
   *
   * @returns {Promise<void>}
   */
  const load = () => {
    const url = urlFor();
    if (!url) return Promise.resolve();
    const ask = guard.begin();
    const current = place;
    if (!sheet.querySelector('[data-testid="place-sheet-body"]')) {
      paintLines(current && current.name ? current.name : '', STRINGS.loading);
    }
    // SNOW-1395: the reader's fix is fetched past the worker (`network`,
    // never cached), so nothing else bounds it. A stalled radio paints the
    // offline fallback once the budget runs out; a late answer still
    // replaces it (docs/decisions/bounded-offline-read-paths.md).
    let painted = false;
    const budget = current && current.kind === 'location'
      ? setTimeout(() => {
          if (!painted && ask.isCurrent() && controller.isOpen()) paintLocationOffline(current);
        }, LOCATION_BUDGET_MS)
      : 0;
    const settled = () => {
      painted = true;
      clearTimeout(budget);
    };
    // SNOW-1760: a guest's own pin is drawn from what the device posts.
    return (window.pwaSavedPlaces?.request ?? fetch)(url, {
      headers: { 'HX-Request': 'true' },
      credentials: 'same-origin',
      signal: ask.signal,
    })
      .then((resp) => {
        settled();
        if (!resp.ok) {
          const err = new Error('place sheet ' + resp.status);
          // SNOW-1313: offline, and the device holds no sheet for this pin
          // on this day.
          err.notDownloaded = resp.headers?.get(OFFLINE_MISS_HEADER) === '1';
          throw err;
        }
        return resp.text();
      })
      .then((html) => {
        if (!ask.isCurrent() || !controller.isOpen()) return;
        sheet.innerHTML = html;
        paintStar();
        paintPlaceStar();
        // SNOW-1610: a place's signed-out Add links name the live map url as
        // `next` (SNOW-903); the server cannot, answering for a fragment.
        sheet.querySelectorAll('[data-suggest-signin]').forEach((link) => {
          const signIn = /** @type {HTMLAnchorElement} */ (link);
          window.snowdeskSigninCta?.bindNext?.(signIn, signIn.dataset.signinUrl);
        });
      })
      .catch((err) => {
        settled();
        if (!ask.isCurrent() || !controller.isOpen() || playback.isAbort(err)) return;
        // Online, a failure is the server's or the route's — a slow answer
        // the worker cut at its budget, or a 5xx — never a missing download:
        // the sheet says it could not load and offers a retry (21 Dec 2026).
        const notDownloaded = !!(err && err.notDownloaded);
        const unreachable = !notDownloaded
          && !(typeof navigator !== 'undefined' && navigator.onLine === false);
        // Offline, a saved pin still has what the map holds for it: its name
        // and when it was saved, both on the feature the map holds.
        if (current && current.kind === 'favourite') {
          const saved = window.snowdeskMapFormat?.relativeTime?.(current.createdAt || '') || '';
          if (unreachable) {
            paintLines(current.name || '', saved, STRINGS.unreachable, true);
            return;
          }
          const note = notDownloaded ? STRINGS.notDownloaded : '';
          paintLines(current.name || '', saved || (note ? '' : STRINGS.failed), note);
          return;
        }
        // SNOW-1395: the reader's own fix is never kept offline; say what
        // the device knows without the network.
        if (current && current.kind === 'location') {
          paintLocationOffline(current);
          return;
        }
        // SNOW-1318: a resort's sheet is kept by a download for each day it
        // took; a day it did not take says so, under the resort's name.
        // SNOW-1608: a listed place keeps its name offline.
        if (unreachable && current && (current.kind === 'place' || current.kind === 'resort')) {
          paintLines(current.name || '', '', STRINGS.unreachable, true);
          return;
        }
        if (current && current.kind === 'place') {
          paintLines(current.name || '', STRINGS.failed);
          return;
        }
        if (current && current.kind === 'resort' && notDownloaded) {
          paintLines(current.name || '', '', STRINGS.notDownloaded);
          return;
        }
        paintLines('', STRINGS.failed);
      });
  };

  /**
   * Whether this sheet answers for a kind of place: the four kinds `load`
   * can read, on every width (SNOW-1161, SNOW-1395, SNOW-1519; a listed
   * place, SNOW-1608).
   *
   * @param {?{kind: string}} which
   * @returns {boolean}
   */
  const takes = (which) =>
    !!which && (which.kind === 'resort' || which.kind === 'location'
      || which.kind === 'favourite' || which.kind === 'place');

  /**
   * Open the sheet for one place.
   *
   * `lngLat`, when map.js knows it, is the place's [lng, lat] for the leader
   * line from the sheet to it (sheet_leader.js, Hugo, 24 Oct 2026).
   *
   * @param {{kind: string, id: string, name?: string, createdAt?: string,
   *   lngLat?: Array<number>}} next
   * @returns {boolean} Whether the sheet took the tap.
   */
  const open = (next) => {
    if (!next || !next.id || !takes(next)) return false;
    const switching = controller.isOpen();
    const sameKind = !!place && place.kind === next.kind;
    place = next;
    announcePlace(next);
    document.dispatchEvent(new CustomEvent('snowdesk:sheet-leader-point'));
    if (playback.isPlaying()) {
      // SNOW-1239: opened during playback, the band alone, and the body
      // when the timeline stops.
      guard.invalidate();
      pendingRefresh = true;
      sheet.replaceChildren();
      playback.markPaused(sheet, true);
    } else {
      // FROM ONE PLACE TO THE NEXT THE SHEET STAYS UP (Hugo, 27 Oct 2026).
      // It used to empty to a loading line and grow again when the body
      // landed, so it bobbed between every two resorts. The old body stays,
      // dimmed, under the new place's name until the new one replaces it.
      if (switching) controller.pending({ keep: sameKind ? renameHeading(next) : null });
      load();
    }
    if (!controller.isOpen()) {
      // Every kind opens at HALF, the surface's `initial` (SNOW-1524; a
      // saved pin opened at PEEK until then): a tap shows what it asked
      // for — the bulletin and the day's weather — at once.
      controller.open({ awaiting: !playback.isPlaying() });
    }
    return true;
  };

  /**
   * Put the next place's name in the open body's heading at once, so the
   * sheet says where the reader tapped while the rest of it is fetched.
   *
   * @param {{name?: string}} next
   * @returns {?Element} The heading, or null when there is no name or none
   *   to write it in.
   */
  const renameHeading = (next) => {
    const heading = sheet.querySelector('[data-testid="place-sheet-body"] h2[data-row-label]');
    if (!heading || !next.name) return null;
    heading.textContent = next.name;
    heading.setAttribute('title', next.name);
    return heading;
  };

  /** @returns {void} */
  const close = () => {
    guard.invalidate();
    place = null;
    // An open sheet announces from its teardown; a closed one here.
    if (controller.isOpen()) controller.close();
    else announcePlace(null);
  };

  // ---- the actions -------------------------------------------------------

  /**
   * The CSRF token for a write: the page's own cookie first, then the one
   * the body's delete form carries.
   *
   * SNOW-1313: the body may be a copy the service worker kept from a
   * download, and the token rendered into it then is stale once the
   * session's token rotates (a sign-in, even back into the same account).
   * The cookie is the session's current one.
   *
   * @returns {string}
   */
  const csrfToken = () => {
    const cookie = self.pwaCsrf.token();
    if (cookie) return cookie;
    const input = sheet.querySelector('input[name="csrfmiddlewaretoken"]');
    return input ? /** @type {HTMLInputElement} */ (input).value : '';
  };

  const announceChanged = () => {
    document.dispatchEvent(new CustomEvent('snowdesk:favourites-changed'));
  };

  /**
   * SNOW-1395: save the reader's fix as a dropped pin — the favourites
   * panel's own create (favourites.js), queued so it survives a dead
   * radio, with the same optimistic pending pin on the map.
   *
   * @param {HTMLButtonElement} star The location sheet's star.
   * @returns {void}
   */
  const saveLocation = (star) => {
    // favourites.js owns the write (a document listener, which runs after
    // this one) — the same queued create the favourites panel's form posts.
    // Turn the star now, since the create is queued, but only when the
    // queue can take it: on a device that cannot, nothing is saved.
    if (!window.MapSheet.canQueueMutations?.() || !window.pwaMutationQueue) {
      toast(STRINGS['location-save-failed']);
      return;
    }
    star.setAttribute('aria-pressed', 'true');
    star.querySelector('svg')?.setAttribute('fill', 'currentColor');
    // After this click has reached favourites.js's document listener.
    setTimeout(() => { star.disabled = true; }, 0);
    toast(STRINGS['location-saved']);
  };

  /**
   * SNOW-1608: save a listed place, or unsave it. A save is queued
   * (`pwaMutationQueue`, as every create is) with the place's short id, so it
   * survives a dead radio, and the map draws the pending pin at once; the
   * queue announces the change once it lands, which re-reads the body. An
   * unsave is the favourite's own online delete, as a resort's star does.
   *
   * @param {HTMLButtonElement} star The place sheet's star.
   * @returns {void}
   */
  const togglePlace = (star) => {
    if (star.getAttribute('data-favourited') === 'true') {
      const url = star.getAttribute('data-delete-url') || '';
      if (!url) return;
      star.disabled = true;
      (window.pwaSavedPlaces?.request ?? fetch)(url, {
        method: 'POST',
        headers: { 'HX-Request': 'true', 'X-CSRFToken': csrfToken() },
        credentials: 'same-origin',
      })
        .then((resp) => {
          if (!resp.ok) throw new Error('place delete ' + resp.status);
          announceChanged();
        })
        .catch(() => {
          star.disabled = false;
          toast(STRINGS['delete-failed']);
        });
      return;
    }
    const url = star.getAttribute('data-save-url') || '';
    if (!url || !window.MapSheet.canQueueMutations?.() || !window.pwaMutationQueue) {
      toast(STRINGS['place-save-failed']);
      return;
    }
    const lat = parseFloat(star.getAttribute('data-lat') || '');
    const lon = parseFloat(star.getAttribute('data-lon') || '');
    const name = star.getAttribute('data-place-name') || '';
    (window.pwaSavedPlaces ?? window.pwaMutationQueue)
      .enqueue({
        method: 'POST',
        url: url,
        headers: {
          'Content-Type': 'application/x-www-form-urlencoded',
          // favourite_save_place is @require_htmx; the replay is a plain fetch.
          'HX-Request': 'true',
        },
        body: new URLSearchParams({
          csrfmiddlewaretoken: csrfToken(),
          short_id: star.getAttribute('data-short-id') || '',
        }).toString(),
      }, { name: name, lat: lat, lon: lon })
      .catch(() => {});
    if (isFinite(lat) && isFinite(lon)) {
      document.dispatchEvent(new CustomEvent('snowdesk:favourite-pending', {
        detail: { lat: lat, lon: lon, name: name },
      }));
    }
    star.setAttribute('data-favourited', 'true');
    star.setAttribute('aria-pressed', 'true');
    star.querySelector('svg')?.setAttribute('fill', 'currentColor');
    star.disabled = true;
    toast(STRINGS['place-saved']);
  };

  /**
   * SNOW-1610: open or close a fact's inline suggestion form, and put the
   * caret in its first field when it opens.
   *
   * @param {HTMLElement} toggle The Add (or "Not a ski village?") button.
   * @returns {void}
   */
  const toggleSuggest = (toggle) => {
    const form = document.getElementById(toggle.getAttribute('aria-controls') || '');
    if (!form || !sheet.contains(form)) return;
    const opening = form.hidden;
    form.hidden = !opening;
    toggle.setAttribute('aria-expanded', opening ? 'true' : 'false');
    if (opening) {
      const first = /** @type {?HTMLInputElement} */ (
        form.querySelector('input:not([type="hidden"])'));
      first?.focus();
    }
  };

  /**
   * SNOW-1610: send a suggestion, then re-read the sheet so it shows as the
   * reader's own; a refusal toasts the server's message.
   *
   * @param {HTMLFormElement} form The inline suggestion form.
   * @returns {void}
   */
  const sendSuggestion = (form) => {
    const button = /** @type {?HTMLButtonElement} */ (form.querySelector('button[type="submit"]'));
    if (button) button.disabled = true;
    const body = new URLSearchParams();
    new FormData(form).forEach((value, key) => body.append(key, String(value)));
    fetch(form.getAttribute('action') || '', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/x-www-form-urlencoded',
        'HX-Request': 'true',
        'X-CSRFToken': csrfToken(),
      },
      credentials: 'same-origin',
      body: body.toString(),
    })
      .then((resp) => {
        if (resp.ok) {
          toast(STRINGS['suggest-sent']);
          return load();
        }
        return Promise.resolve(resp.json ? resp.json() : {})
          .catch(() => ({}))
          .then((data) => {
            if (button) button.disabled = false;
            toast((data && data.message) || STRINGS['suggest-failed']);
          });
      })
      .catch(() => {
        if (button) button.disabled = false;
        toast(STRINGS['suggest-failed']);
      });
  };

  sheet.addEventListener('click', (ev) => {
    const target = /** @type {HTMLElement} */ (ev.target);

    // The "Try again" under a sheet that could not load online.
    if (target.closest?.('[data-sheet-retry]')) {
      ev.preventDefault();
      // During playback the retry waits for the stop, as every other read does.
      if (playback.isPlaying()) {
        pendingRefresh = true;
        return;
      }
      load();
      return;
    }

    const suggestToggle = /** @type {?HTMLElement} */ (target.closest?.('[data-suggest-toggle]'));
    if (suggestToggle) {
      ev.preventDefault();
      toggleSuggest(suggestToggle);
      return;
    }

    const placeStar = /** @type {?HTMLButtonElement} */ (target.closest?.('[data-place-star]'));
    if (placeStar) {
      ev.preventDefault();
      if (!placeStar.disabled) togglePlace(placeStar);
      return;
    }

    const locationStar = /** @type {?HTMLButtonElement} */ (target.closest?.('[data-location-star]'));
    if (locationStar) {
      ev.preventDefault();
      if (!locationStar.disabled) saveLocation(locationStar);
      return;
    }

    // A resort's star: favourites.js owns the write (a document listener,
    // which runs after this one). Turn the star now, since the create is
    // queued — but only when that handler will queue it (on a device that
    // cannot, it toasts and saves nothing). The star stays disabled until
    // map.js reads the saved favourite back and `paintStar` gives it its
    // uuid (SNOW-1318), so a second tap cannot queue a second create.
    const star = /** @type {?HTMLButtonElement} */ (target.closest?.('[data-resort-star]'));
    if (star && star.getAttribute('data-favourited') !== 'true') {
      if (!window.MapSheet.canQueueMutations?.()) return;
      star.setAttribute('aria-pressed', 'true');
      star.setAttribute('aria-busy', 'true');
      star.querySelector('svg')?.setAttribute('fill', 'currentColor');
      // After this click has reached favourites.js's document listener.
      setTimeout(() => { star.disabled = true; }, 0);
      return;
    }

    // SNOW-1313: "Full forecast" opens the borrowed point's weather sheet
    // on the map's own day, in place, rather than navigating to its page —
    // the request the download dated the saved sheet with, so it answers
    // offline too. Without the weather sheet's module the link navigates.
    // A modified click (a new tab) is the reader asking for the page.
    const forecast = target.closest?.('[data-forecast-short-id]');
    const modified = ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.altKey;
    if (forecast && window.pwaWeatherDetail && !modified) {
      const shortId = forecast.getAttribute('data-forecast-short-id');
      if (shortId) {
        ev.preventDefault();
        window.pwaWeatherDetail.open(shortId, dateKey || undefined);
        return;
      }
    }

    const share = target.closest?.('[data-favourite-share]');
    if (share) {
      const text = share.getAttribute('data-favourite-share-text');
      if (!text || !window.pwaShare) return;
      window.pwaTelemetry?.emit('map.favourite.shared', {});
      window.pwaShare
        .shareOrCopy(text, undefined, 'text')
        .then((outcome) => {
          if (outcome === 'copied') toast(STRINGS['share-copied']);
          else if (outcome === 'failed') toast(STRINGS['share-failed']);
        })
        .catch(() => toast(STRINGS['share-failed']));
      return;
    }

    if (target.closest?.('[data-row-rename]') && window.pwaRowRenameCommit) {
      const holder = document.querySelector('[data-favourite-rename-url-template]');
      window.pwaRowRenameCommit.handleClick(ev, {
        uuidAttribute: 'data-favourite-rename',
        urlTemplate: holder ? holder.getAttribute('data-favourite-rename-url-template') : '',
        csrfToken: csrfToken,
        // The announcement re-reads the body (the listener below).
        onCommitted: announceChanged,
        onFailed: () => toast(STRINGS['rename-failed']),
      });
    }
  });

  // Delete is the row menu's htmx form, but htmx never processed this body
  // (it arrives over fetch), so the submit is taken here: confirm with the
  // form's own question, post, then close — the pin is gone.
  sheet.addEventListener('submit', (ev) => {
    const form = /** @type {HTMLFormElement} */ (ev.target);
    if (form.matches && form.matches('[data-place-suggest-form]')) {
      ev.preventDefault();
      sendSuggestion(form);
      return;
    }
    if (!form.matches || !form.matches('[data-row-remove]')) return;
    ev.preventDefault();
    const question = form.getAttribute('hx-confirm');
    if (question && !window.confirm(question)) return;
    (window.pwaSavedPlaces?.request ?? fetch)(form.getAttribute('hx-post') || '', {
      method: 'POST',
      headers: { 'HX-Request': 'true', 'X-CSRFToken': csrfToken() },
      credentials: 'same-origin',
    })
      .then((resp) => {
        if (!resp.ok) throw new Error('delete failed');
        window.pwaTelemetry?.emit('map.favourite.deleted', {});
        announceChanged();
        close();
      })
      .catch(() => toast(STRINGS['delete-failed']));
  });

  // SNOW-1608: a queued place save the server refused for good (the 409 at
  // the favourites cap, say) saved nothing. Announce the change, as
  // favourites.js does for a refused pin, so map.js re-reads the favourites
  // and drops the pending dot, and an open place sheet re-reads its body and
  // gives the star back.
  document.addEventListener('pwa:mutation-failed-permanent', (ev) => {
    const detail = /** @type {CustomEvent} */ (ev).detail || {};
    const url = String(detail.url || '');
    if (url.indexOf(PLACE_SAVE_PATH) === -1) return;
    toast(STRINGS['place-save-failed']);
    document.dispatchEvent(new CustomEvent('snowdesk:favourites-changed'));
  });

  // A pin changes elsewhere: re-read — when the timeline stops, if it is
  // playing. A resort's body says nothing about the favourites (SNOW-1318),
  // so its star is repainted instead — now, and again when map.js has read
  // the change (`snowdesk:favourited-resorts-changed`, below).
  document.addEventListener('snowdesk:favourites-changed', () => {
    if (!controller.isOpen() || !place) return;
    if (place.kind === 'resort') {
      paintStar();
      return;
    }
    // SNOW-1395: the body says nothing about the favourites; re-reading it
    // would only turn a just-saved star back to an outline.
    if (place.kind === 'location') return;
    if (playback.isPlaying()) {
      pendingRefresh = true;
      return;
    }
    load();
  });

  // SNOW-1728: the reader changed the slope the risk colours are rated by,
  // which the "Your location" body explains.
  document.addEventListener('snowdesk:risk-slope-changed', () => {
    if (!controller.isOpen() || !place || place.kind !== 'location') return;
    if (playback.isPlaying()) {
      pendingRefresh = true;
      return;
    }
    load();
  });

  // SNOW-1318: map.js has read the favourites (its feed landed, a refetch
  // after a save or a removal, or a star queued offline): repaint the star.
  document.addEventListener('snowdesk:favourited-resorts-changed', () => {
    if (!controller.isOpen() || !place || place.kind !== 'resort') return;
    paintStar();
  });

  document.addEventListener('snowdesk:date-changed', (ev) => {
    const detail = /** @type {CustomEvent} */ (ev).detail || {};
    dateKey = detail.date || null;
    if (!controller.isOpen()) return;
    // SNOW-1239: a timelapse frame during playback only records the day.
    if (!playback.shouldReload(detail.source, playback.isPlaying())) {
      pendingRefresh = true;
      guard.invalidate();
      playback.markPaused(sheet, true);
      return;
    }
    // A day picked by hand ends playback; it arrives before the stop, so
    // the stop that follows has nothing left to load.
    pendingRefresh = false;
    playback.markPaused(sheet, false);
    load();
  });

  // SNOW-1239: playback starting pauses the open sheet; stopping lifts the
  // band and loads the day it stopped on, once.
  document.addEventListener('snowdesk:timelapse-state', (ev) => {
    if (!controller.isOpen() || !place) return;
    if (/** @type {CustomEvent} */ (ev).detail?.playing) {
      guard.invalidate();
      pendingRefresh = true;
      playback.markPaused(sheet, true);
      return;
    }
    playback.markPaused(sheet, false);
    if (!pendingRefresh) return;
    pendingRefresh = false;
    load();
  });

  window.pwaPlaceSheet = Object.freeze({
    open: open,
    close: close,
    /** @returns {?Array<number>} The open place's [lng, lat], or null. */
    point: () => (controller.isOpen() && place && Array.isArray(place.lngLat)
      ? place.lngLat
      : null),
    isOpen: () => controller.isOpen(),
    /**
     * What the open sheet was opened with, so it can be opened again once a
     * panel that covered it closes (phone_tabs.js, SNOW-1759).
     *
     * @returns {?{kind: string, id: string, name?: string, lngLat?: number[]}}
     */
    current: () => (controller.isOpen() && place ? { ...place } : null),
    /** Rest the phone sheet at a detent (SNOW-1231's walkthrough). */
    detent: (name) => controller.detent(name),
  });
}());
