/*
 * static/js/map_region_sheet.js — the region sheet a selection opens
 * (SNOW-1098; on every width since SNOW-1173).
 *
 * Tapping a region selected it and showed nothing about it: the popup that
 * used to answer the tap covered the terrain the reader had just tapped, and
 * SNOW-895 removed it. On a phone the tap now opens #region-sheet — name,
 * danger level and the "…" menu at the top, at HALF since SNOW-1524 so the
 * tap shows the day's bulletin at once; dragging up reveals the rest of it
 * (FULL), and down leaves the title row (PEEK). The detents themselves are SNOW-1097's, bound by
 * `window.MapSheet.attach` because the partial declares them.
 *
 * WHEN IT OPENS. For every selection, on every width — a tap, a search
 * pick, a pinned region, a deep link (Hugo, 16 Oct for the phone; 21 Oct,
 * SNOW-1173, for the desktop). The region chip is not drawn on any width
 * (map.css hides the ribbon; on a desktop search, at the top-left, names
 * the selection instead), so the sheet is the surface that says what is
 * selected. At `sm` and up the same sheet is the inset panel the place and
 * weather sheets already are (no detents, see
 * docs/decisions/sheet-detents-are-phone-only.md); the chip's dropdown,
 * which carried a second copy of the region's summary, is gone. A desktop
 * region tap used to open
 * nothing while a resort or weather tap opened this panel, which read as
 * two different maps.
 *
 * THE RIBBON STAYS IN THE DOM, undrawn on every width since SNOW-1173,
 * because the proxies in the sheet's header press its pin and download
 * roundels, which keep owning the verbs. The root carries
 * `data-region-sheet` while the sheet is open.
 *
 * WHILE IT IS OPEN it follows the map: another region selected (by any
 * route) repaints it for that region at the detent it is resting at, a date
 * change repaints it for the new day, and deselecting the region closes it.
 *
 * SAVE AND DOWNLOAD IN ITS HEADER'S "…" MENU ARE PROXIES for the two
 * roundels in the ribbon header (#map-region-pin-control,
 * #map-download-control); SNOW-1524 moved them from two roundels into the
 * menu, beside Share (design-system rule 5). A press presses the roundel,
 * and the item follows the roundel whenever it changes: whether it can be
 * pressed, its title and its state attribute, and Save's label while the
 * region is saved (`mirror`). Each verb keeps
 * one owner (map_region_panel.js and map_region_download.js), so the
 * sheet's Save cannot disagree with the header's star. Share hands over
 * the region's evergreen page (the body's `data-share-url`) through
 * window.pwaShare.
 *
 * THE PEEK PAINTS AT ONCE, AND A BODY IS FETCHED ONCE (2026-10-19). Every
 * selection used to wait on a round trip before the peek said anything,
 * though its name, the day's level and the day are already on the page,
 * and every look at the same region fetched the same body again. Now:
 *
 *   - the peek row is cloned from `#region-sheet-peek-template` (the same
 *     partial the body renders, `_region_sheet_peek.html`) and filled from
 *     the selection event and `window.pwaRegionLevel`, so a tap shows the
 *     region at once, offline too; the body then replaces it without the
 *     row moving;
 *   - a fetched body is kept in memory by its URL (region and day) for
 *     BODY_TTL_MS, so going back to a region, or scrubbing back to a day,
 *     paints it with no request. The view sends a matching Cache-Control
 *     (apps/map/region_sheet.py), so the browser's own cache answers a
 *     reload: a past day's body for a day, today's for ten minutes, because
 *     bulletins are amended during the day.
 *
 * PAUSED DURING PLAYBACK (SNOW-1239). While the timeline plays the sheet
 * stays open under a "Playback in progress" band
 * (window.pwaSheetPlayback, sheet_playback_core.js) and fetches nothing:
 * a frame only records its day, and a selection made meanwhile paints what
 * the page already holds (a kept body, or the peek row). It loads once,
 * for the day playback stopped on, when it stops. A newer ask, and every
 * close, aborts the one in flight; a kept body is only ever an answer
 * that landed.
 */

(function regionSheetInit() {
  'use strict';

  const sheet = document.getElementById('region-sheet');
  const mapEl = document.getElementById('map');
  const playback = window.pwaSheetPlayback;
  if (!sheet || !mapEl || !window.MapSheet || !playback) return;

  const URL_TEMPLATE = mapEl.dataset.regionSheetUrl || '';
  if (!URL_TEMPLATE) return;

  const STRINGS = self.pwaStrings.read('region-sheet-strings-template', {
    loading: 'Loading region details…',
    failed: 'Region details are unavailable offline.',
    notDownloaded: "This day isn't downloaded for offline use.",
    unreachable: "Couldn't load this.",
    retry: 'Try again',
    'share-copied': 'Copied.',
    'share-failed': 'Could not share this region.',
  });

  // SNOW-1312: the header the service worker's region-sheet read puts on
  // its 504 when the device holds no sheet for that region and day
  // (`OFFLINE_MISS_HEADER` in sw.js — the other copy of this literal).
  const OFFLINE_MISS_HEADER = 'X-SW-Offline-Miss';

  // The digit a danger tile shows for each level, as the server's
  // `danger_level_digit` filter writes it.
  const LEVEL_DIGITS = { low: '1', moderate: '2', considerable: '3', high: '4', very_high: '5' };

  // How long a fetched body is reused without asking again. Matches the
  // view's max-age for today; a past day's body would keep for longer, but
  // the browser's cache already holds it for that.
  const BODY_TTL_MS = 10 * 60 * 1000;
  // Enough for a long session of browsing; the oldest goes first.
  const BODY_CACHE_SIZE = 50;
  /** @type {Map<string, {html: string, at: number}>} Bodies by URL. */
  const bodies = new Map();

  // SNOW-1295: WHEN THE READER'S OWN REPORTS CHANGE. A body carries the
  // region's "On the ground" section, so one kept from before a report was
  // filed (or removed) says "No reports" beside a pin that says otherwise.
  // A change drops every kept body and stamps the time into the URL as
  // `r=`, which the browser's HTTP cache (ten minutes, private) has never
  // seen. The stamp is kept in localStorage so a reload asks fresh too.
  const REPORTS_EPOCH_KEY = 'snowdesk.reports.epoch';
  let reportsEpoch = '';
  try {
    reportsEpoch = localStorage.getItem(REPORTS_EPOCH_KEY) || '';
  } catch (_) {
    // Storage blocked: the stamp holds for this page only.
  }

  // Invalidates a fetch when a newer one starts, so a slow answer for the
  // region the reader has already moved on from never paints over the new
  // one, and aborts it on a close by any route (onTeardown).
  const guard = playback.createGuard();
  // SNOW-1239: a load the sheet skipped while the timeline played, to make
  // once when it stops.
  let pendingRefresh = false;

  const controller = window.MapSheet.attach(sheet, {
    onTeardown: () => {
      guard.invalidate();
      pendingRefresh = false;
      playback.markPaused(sheet, false);
    },
  });

  // The sheet closes by several routes this module does not own (Escape,
  // the ×, a drag below peek, another overlay opening), so the root's mark
  // follows the sheet's own `hidden` rather than this module's calls.
  const markRoot = () => {
    const open = !sheet.hasAttribute('hidden');
    document.documentElement.toggleAttribute('data-region-sheet', open);
  };
  if (typeof MutationObserver === 'function') {
    new MutationObserver(markRoot).observe(sheet, {
      attributes: true,
      attributeFilter: ['hidden'],
    });
  }

  /** @type {?string} */
  let regionId = null;
  /** Whether the last load is waiting on the network for the body. */
  let awaiting = false;
  /** The selection's own name, for the peek painted from the page. */
  let regionName = '';
  /** @type {?string} */
  let dateKey = null;

  /**
   * Replace the sheet's body with one line of text.
   *
   * @param {string} text
   * @returns {void}
   */
  const paintLine = (text) => {
    const p = document.createElement('p');
    p.className = 'px-2 text-sm text-text-2';
    p.setAttribute('data-sheet-peek', '');
    p.textContent = text;
    sheet.replaceChildren(p);
  };

  /**
   * Fill a blank peek row from the page: the selection's name and the
   * level the map is painting for the day. The day itself is named by the
   * body's dated section headers, which arrive with it (Hugo, 29 Oct 2026).
   *
   * @param {Element} row A clone of the template's row.
   * @returns {void}
   */
  const fillPeek = (row) => {
    const slot = (name) => row.querySelector('[data-region-sheet-slot="' + name + '"]');
    const level = window.pwaRegionLevel?.forRegion(regionId) || null;
    const tile = slot('rating');
    if (tile && level && LEVEL_DIGITS[level]) {
      tile.setAttribute('data-level', level);
      tile.textContent = LEVEL_DIGITS[level];
    }
    const name = slot('name');
    if (name) {
      name.textContent = regionName || regionId || '';
      name.setAttribute('title', regionName || regionId || '');
    }
    // The country's flag (27 Nov 2026): the template carries all four,
    // hidden; the region id's prefix ("CH-4115") names the one to show.
    const country = String(regionId || '').slice(0, 2).toLowerCase();
    row.querySelectorAll('[data-region-sheet-flag]').forEach((flag) => {
      flag.toggleAttribute('hidden', flag.getAttribute('data-region-sheet-flag') !== country);
    });
  };

  /**
   * Paint the peek row from the page, in place of whatever the sheet held.
   *
   * @returns {boolean} False when the page has no template to paint from.
   */
  const paintPeek = () => {
    const template = /** @type {HTMLTemplateElement|null} */ (
      document.getElementById('region-sheet-peek-template')
    );
    const source = template?.content?.firstElementChild;
    if (!source) return false;
    const row = source.cloneNode(true);
    fillPeek(/** @type {Element} */ (row));
    sheet.replaceChildren(row);
    mirrorAll();
    return true;
  };

  /**
   * Repaint the open body's peek row for the selection now, in place, and
   * dim the rest of the body until the new one replaces it (Hugo, 27 Oct
   * 2026): the sheet keeps its height, and the name, level and day change
   * at once, where emptying it to the peek row used to drop it to a sliver
   * and raise it again when the body landed.
   *
   * @returns {boolean} False when there is no open body to repaint.
   */
  const swapPeekInPlace = () => {
    if (!controller.isOpen()) return false;
    const live = sheet.querySelector('[data-testid="region-sheet-body"] [data-sheet-peek]')?.parentElement;
    const template = /** @type {HTMLTemplateElement|null} */ (
      document.getElementById('region-sheet-peek-template')
    );
    const source = template?.content?.firstElementChild;
    if (!live || !source) return false;
    const row = /** @type {Element} */ (source.cloneNode(true));
    fillPeek(row);
    live.replaceWith(row);
    mirrorAll();
    controller.pending({ keep: row });
    return true;
  };

  /**
   * A body fetched for this URL within BODY_TTL_MS, or null.
   *
   * @param {string} url
   * @returns {?string}
   */
  const cachedBody = (url) => {
    const hit = bodies.get(url);
    if (!hit) return null;
    if (Date.now() - hit.at > BODY_TTL_MS) {
      bodies.delete(url);
      return null;
    }
    return hit.html;
  };

  /**
   * @param {string} url
   * @param {string} html
   * @returns {void}
   */
  const keepBody = (url, html) => {
    bodies.delete(url);
    bodies.set(url, { html, at: Date.now() });
    while (bodies.size > BODY_CACHE_SIZE) bodies.delete(bodies.keys().next().value);
  };

  /**
   * @param {string} html
   * @returns {void}
   */
  const paintBody = (html, fresh = false) => {
    sheet.innerHTML = html;
    // SNOW-1498: the body's "Alerts for this region" slot loads the
    // reader's switch over htmx, which reads only what it has processed —
    // innerHTML is not. The slot, not the switch, is what a kept body
    // holds, so every paint asks for the switch's state afresh.
    if (typeof htmx !== 'undefined') htmx.process(sheet);
    mirrorAll();
    syncTerrainControls();
    applyObservationFocus(fresh);
  };

  // SNOW-1291: A TAP ON A REPORT'S PIN. map.js selects the report's region
  // and asks, with `snowdesk:observation-focus`, for that report's row in
  // the body's "On the ground" section. The body is usually not painted
  // yet — the peek paints first and the body lands later — so the request
  // is KEPT and applied after the paint that carries the row: open the
  // section if it is a closed past-day panel, mark the row
  // (`data-focused`), raise a phone sheet to half and scroll the row into
  // view. It applies once, and is dropped when another region is selected,
  // so a later visit to the region does not jump to a stale report. It is
  // applied only to an OPEN sheet: a kept body paints before the sheet
  // opens, and a closed sheet's detent call is a no-op.
  /** @type {{submission: string, regionId: string}|null} */
  let observationFocus = null;
  // The sheet's detent height transition, plus a frame.
  const DETENT_SETTLE_MS = 320;

  /**
   * @param {boolean} [fresh] - The body was just fetched, so a row it lacks
   *   is not coming: show the section instead (SNOW-1295).
   * @returns {void}
   */
  const applyObservationFocus = (fresh = false) => {
    if (!observationFocus || observationFocus.regionId !== regionId) return;
    // A closed sheet ignores a detent, and may still hold a body the open
    // is about to repaint: wait for the open (called again just after it).
    if (!controller.isOpen()) return;
    // A uuid from our own feed; quotes and backslashes stripped all the same,
    // so nothing in it can break out of the attribute selector.
    const submission = observationFocus.submission.replace(/["\\]/g, '');
    const row = sheet.querySelector(`[data-observation-submission="${submission}"]`);
    if (!row) {
      if (!fresh) return;
      // The report is not in the region's window (filed a moment ago on a
      // device whose clock is ahead, say): the tap still lands somewhere,
      // on the section, at half, rather than on nothing.
      observationFocus = null;
      const section = sheet.querySelector('[data-on-the-ground]');
      controller.detent('half');
      if (section) setTimeout(() => section.scrollIntoView({ block: 'start', behavior: 'smooth' }), DETENT_SETTLE_MS);
      return;
    }
    observationFocus = null;
    const panel = row.closest('details');
    if (panel) panel.open = true;
    for (const el of sheet.querySelectorAll('[data-focused]')) el.removeAttribute('data-focused');
    row.setAttribute('data-focused', '');
    controller.detent('half');
    // A phone sheet rising from peek is still mid-transition (300ms of height
    // in static/css/map.css), so a scroll now measures the old height and
    // leaves the row below the fold. Scroll once the height has settled.
    setTimeout(() => row.scrollIntoView({ block: 'nearest', behavior: 'smooth' }), DETENT_SETTLE_MS);
  };

  document.addEventListener('snowdesk:observation-focus', (ev) => {
    const detail = ev.detail || {};
    if (!detail.submission || !detail.region_id) return;
    observationFocus = { submission: String(detail.submission), regionId: String(detail.region_id) };
    // SNOW-1295: a pin can be newer than any body kept for its region, so a
    // tap always reads the region afresh.
    bodies.clear();
    // The body for the region may already be up (its sheet was open). If it
    // lacks the row, read it again: the open sheet is otherwise left as it
    // was, which read as the tap doing nothing.
    // During playback the read waits, as on every other open path; the
    // focus is applied when the body lands after playback stops.
    applyObservationFocus();
    if (observationFocus && controller.isOpen() && detail.region_id === regionId) {
      load({ paused: playback.isPlaying() });
    }
  });

  document.addEventListener('snowdesk:reports-changed', () => {
    bodies.clear();
    reportsEpoch = String(Date.now());
    try {
      localStorage.setItem(REPORTS_EPOCH_KEY, reportsEpoch);
    } catch (_) {
      // Storage blocked: the stamp holds for this page only.
    }
    if (controller.isOpen() && regionId && !playback.isPlaying()) load();
  });

  // SNOW-979: THE PROBLEM-TERRAIN SWITCH. A body for a region inside the
  // terrain tiles, on a day with a bulletin, carries the "Highlight problem
  // terrain" strip (public/partials/_region_sheet_terrain.html).
  // Since SNOW-1194 the layer paints every region at once from map.js, and
  // this switch writes the same state as the layers menu's row of the same
  // name — so closing the sheet or moving to another region changes nothing
  // on the map. This owns the switch and the key under it; map.js's
  // window.pwaBulletinTerrain owns the state. While
  // the bulletin is off there is nothing to highlight, so the switch is
  // disabled and its second line says so (SNOW-1769).
  const TERRAIN_TOGGLE_ID = 'region-sheet-terrain-toggle';

  /**
   * Whether the bulletin the layer highlights is off the map.
   *
   * @returns {boolean}
   */
  const needsBulletin = () => !!(
    window.pwaBulletinTerrain && window.pwaBulletinTerrain.needsBulletin()
  );

  /**
   * Bring the switch and its key in line with the layer. A cloned or
   * cached body's checkbox starts unchecked, so this runs after every
   * paint as well as on every announcement.
   *
   * @returns {void}
   */
  const syncTerrainControls = () => {
    const input = /** @type {HTMLInputElement|null} */ (sheet.querySelector('#' + TERRAIN_TOGGLE_ID));
    if (!input) return;
    const bridge = window.pwaBulletinTerrain;
    const on = !!(bridge && bridge.isEnabled());
    input.checked = on;
    const needs = needsBulletin();
    input.disabled = needs;
    const strip = input.closest('[data-testid="region-sheet-terrain"]');
    const detail = strip && strip.querySelector('[data-panel-overlay-toggle-detail]');
    const reason = strip && strip.querySelector('[data-panel-overlay-toggle-reason]');
    if (detail) /** @type {HTMLElement} */ (detail).hidden = needs;
    if (reason) /** @type {HTMLElement} */ (reason).hidden = !needs;
    const key = sheet.querySelector('[data-region-sheet-terrain-key]');
    if (key) key.hidden = !on;
  };

  sheet.addEventListener('change', (ev) => {
    const target = /** @type {HTMLInputElement} */ (ev.target);
    if (!target || target.id !== TERRAIN_TOGGLE_ID || !window.pwaBulletinTerrain) return;
    // Disabled already; a change that still arrives puts the box back.
    if (needsBulletin()) {
      syncTerrainControls();
      return;
    }
    window.pwaBulletinTerrain.setEnabled(target.checked, regionId || undefined);
  });

  // The menu row switches the same state, and Steep terrain going on or
  // off moves what is drawn (SNOW-1377); map.js announces both here.
  document.addEventListener('snowdesk:problem-terrain-changed', () => {
    syncTerrainControls();
  });

  /**
   * Copy a roundel's state onto its item in the header's "…" menu
   * (SNOW-1524). An item keeps its own look and visible label — it is a
   * row of the menu, not a roundel — and takes what says what a press
   * will do: whether it can be pressed, the roundel's title (the download's
   * size, the sign-in prompt) and its state attribute. Save reads
   * "Remove from saved places" while the region is saved. An item whose
   * roundel is not on the page is hidden.
   *
   * @param {HTMLElement} item
   * @returns {void}
   */
  const mirror = (item) => {
    const source = document.getElementById(item.dataset.regionSheetProxy || '');
    if (!source) {
      item.hidden = true;
      return;
    }
    ['aria-disabled', 'title', 'data-pin-state', 'data-download-state'].forEach((name) => {
      const value = source.getAttribute(name);
      if (value === null) item.removeAttribute(name);
      else item.setAttribute(name, value);
    });
    const label = item.querySelector('[data-region-sheet-item-label]');
    if (!label) return;
    const saved = source.getAttribute('data-pin-state') === 'pinned';
    const text = item.getAttribute(saved ? 'data-label-remove' : 'data-label-save');
    if (text) label.textContent = text;
  };

  const mirrorAll = () => {
    sheet.querySelectorAll('[data-region-sheet-proxy]').forEach((proxy) => {
      mirror(/** @type {HTMLElement} */ (proxy));
    });
  };

  // A roundel's state changes after the press it answers (the pin toggles
  // on the response, the download runs for a while), so the proxies follow
  // the roundels rather than being set once at paint.
  if (typeof MutationObserver === 'function') {
    ['map-region-pin-control', 'map-download-control'].forEach((id) => {
      const source = document.getElementById(id);
      if (!source) return;
      new MutationObserver(mirrorAll).observe(source, {
        attributes: true,
        childList: true,
        subtree: true,
      });
    });
  }

  // SNOW-1161: a resort named in the sheet opens in its own sheet — the map
  // keeps the reader — rather than navigating to the resort page. A
  // modified click (new tab, new window) keeps the link's own behaviour,
  // and the href rides along for a map that cannot open the sheet
  // (map.js's listener falls back to it). A resort with no pin opens in
  // the sheet too, without one.
  sheet.addEventListener('click', (ev) => {
    const link = ev.target.closest?.('a[data-resort-slug]');
    if (!link || !sheet.contains(link)) return;
    if (ev.button !== 0 || ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.altKey) return;
    ev.preventDefault();
    document.dispatchEvent(new CustomEvent('snowdesk:resort-open', {
      detail: { slug: link.getAttribute('data-resort-slug'), href: link.href },
    }));
  });

  // SNOW-1524: the menu's Share hands over the region's evergreen page,
  // which the body renders (`share_url`, apps/map/region_sheet.py), so the
  // link is the same whatever day the map shows. The blank peek's Share has
  // no URL and is disabled until the body lands.
  sheet.addEventListener('click', (ev) => {
    const share = ev.target.closest?.('[data-region-sheet-share]');
    if (!share || !sheet.contains(share)) return;
    ev.preventDefault();
    const url = share.getAttribute('data-share-url');
    if (!url || share.hasAttribute('disabled') || !window.pwaShare) return;
    window.pwaShare
      .shareOrCopy(url, share.getAttribute('data-share-title') || undefined)
      .then((outcome) => {
        if (outcome === 'copied') window.MapSheet.toast(STRINGS['share-copied']);
        else if (outcome === 'failed') window.MapSheet.toast(STRINGS['share-failed']);
      })
      .catch(() => window.MapSheet.toast(STRINGS['share-failed']));
  });

  sheet.addEventListener('click', (ev) => {
    const proxy = ev.target.closest?.('[data-region-sheet-proxy]');
    if (!proxy || !sheet.contains(proxy)) return;
    ev.preventDefault();
    if (proxy.getAttribute('aria-disabled') === 'true') return;
    document.getElementById(proxy.dataset.regionSheetProxy)?.click();
  });

  /**
   * Paint the sheet for the current region and date: a kept body at once,
   * or the peek from the page at once and the body when it arrives.
   *
   * Over a plain fetch rather than htmx.ajax so a response that lost the
   * race to a newer selection can be dropped before it paints. The body is
   * server-rendered with autoescaping on (`_region_sheet_body.html`), the
   * same grounds every other sheet on the map injects HTML on. The peek is
   * filled with textContent and attributes only.
   *
   * PAUSED (SNOW-1239), it paints only what needs no request — a kept
   * body, or the peek — under the band, and leaves the fetch for the stop.
   *
   * An open sheet keeps its body up, dimmed under a repainted peek row,
   * until the new body lands (``swapPeekInPlace``).
   *
   * @param {{paused?: boolean}} [opts]
   * @returns {Promise<void>}
   */
  const load = (opts = {}) => {
    if (!regionId) return Promise.resolve();
    // Lowercased here: the view's canonical URL is lowercase and answers
    // anything else with a redirect, which would cost a second round trip.
    let url = URL_TEMPLATE.replace('XX-0000', encodeURIComponent(regionId.toLowerCase()));
    const params = new URLSearchParams();
    if (dateKey) params.set('d', dateKey);
    if (reportsEpoch) params.set('r', reportsEpoch);
    if (params.toString()) url += '?' + params.toString();
    const kept = cachedBody(url);
    if (opts.paused) pendingRefresh = true;
    awaiting = false;
    if (kept !== null) {
      guard.invalidate();
      paintBody(kept);
      if (opts.paused) playback.markPaused(sheet, true);
      return Promise.resolve();
    }
    if (opts.paused) {
      guard.invalidate();
      if (!paintPeek()) sheet.replaceChildren();
      playback.markPaused(sheet, true);
      return Promise.resolve();
    }
    const ask = guard.begin();
    awaiting = true;
    const swapped = swapPeekInPlace();
    const peeked = swapped || paintPeek();
    if (!peeked) paintLine(STRINGS.loading);
    return fetch(url, { headers: { 'HX-Request': 'true' }, signal: ask.signal })
      .then((resp) => {
        if (!resp.ok) {
          const err = new Error('region sheet ' + resp.status);
          // SNOW-1312: offline, and this day was never downloaded — a
          // past day, or one past the area's forward window. Said plainly
          // rather than as a failure.
          err.notDownloaded = resp.headers?.get(OFFLINE_MISS_HEADER) === '1';
          throw err;
        }
        return resp.text();
      })
      .then((html) => {
        // Kept even when superseded: it landed, and it is that region's day.
        keepBody(url, html);
        if (!ask.isCurrent() || !controller.isOpen()) return;
        paintBody(html, true);
      })
      .catch((err) => {
        if (!ask.isCurrent() || !controller.isOpen() || playback.isAbort(err)) return;
        // The body left up under the new peek row was the last region's or
        // day's: take it down to the peek row alone.
        if (swapped) paintPeek();
        // The peek the page painted is still true: keep it, and say below
        // it that the rest could not be fetched — or, SNOW-1312, that this
        // day is not one the device downloaded. Online, a failure is the
        // server's or the route's, never a missing download: say it could
        // not load and offer a retry (21 Dec 2026).
        const offline = typeof navigator !== 'undefined' && navigator.onLine === false;
        let message = STRINGS.unreachable;
        if (err && err.notDownloaded) message = STRINGS.notDownloaded;
        else if (offline) message = STRINGS.failed;
        if (!peeked) paintLine(message);
        else {
          const p = document.createElement('p');
          p.className = 'mt-4 px-2 text-sm text-text-2';
          p.textContent = message;
          sheet.appendChild(p);
        }
        if (message === STRINGS.unreachable) sheet.appendChild(retryButton());
      });
  };

  /**
   * The "Try again" under a sheet that could not load online; a click
   * reads the sheet again (the delegated listener below).
   *
   * @returns {HTMLButtonElement}
   */
  const retryButton = () => {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'mt-2 px-2 text-sm font-semibold text-text-1 underline';
    button.setAttribute('data-sheet-retry', '');
    button.textContent = STRINGS.retry;
    return button;
  };

  sheet.addEventListener('click', (ev) => {
    const retry = ev.target.closest?.('[data-sheet-retry]');
    if (!retry || !sheet.contains(retry)) return;
    ev.preventDefault();
    // During playback the retry waits for the stop, as every other read does.
    load({ paused: playback.isPlaying() });
  });

  /** @returns {void} */
  const close = () => {
    guard.invalidate();
    if (controller.isOpen()) controller.close();
  };

  document.addEventListener('snowdesk:region-selected', (ev) => {
    const detail = ev.detail || {};
    regionId = detail.region_id || null;
    regionName = detail.region_name || '';
    if (observationFocus && observationFocus.regionId !== regionId) observationFocus = null;
    if (!regionId) {
      close();
      return;
    }
    // SNOW-1239: during playback, paint without a request.
    const paused = playback.isPlaying();
    if (controller.isOpen()) {
      load({ paused });
      return;
    }
    // The sheet opens however the region was picked — a tap, a search pick,
    // a pinned region, a deep link — and on every width (SNOW-1173). On a
    // phone it is the one surface that names the selection; on a desktop it
    // is the inset panel a resort or a weather point opens, so a region tap
    // answers the way theirs do.
    // Load first: it paints the peek row synchronously (from the page, or
    // a kept body), so PEEK is measured from that row rather than the
    // empty-sheet fallback, and the sheet does not open tall and drop.
    load({ paused });
    controller.open({ awaiting });
    applyObservationFocus();
  });

  // REOPENING (2026-10-19). The sheet can close while the region stays
  // selected (its ×, a drag below peek, a route opening over it). Past z10 a
  // tap on a region changes nothing, so a selected region whose sheet was
  // closed there was outlined on the map with no way back to it. map.js's
  // tap dispatcher asks this first for a tap on the region already
  // selected, and search asks it when the region already selected is
  // picked again (SNOW-1173).
  //
  // SNOW-1585: canReopen() asks without opening, so the map's hover
  // pointer can show over a selected region whose sheet is closed.
  const canReopen = () => !!regionId && !controller.isOpen();
  window.pwaRegionSheet = Object.freeze({
    /**
     * Whether reopen() would open the sheet: a region is selected and its
     * sheet is closed. Changes nothing.
     *
     * @returns {boolean}
     */
    canReopen,

    /**
     * Open the sheet again for the region still selected.
     *
     * @returns {boolean} Whether it opened: false with no selection, or
     *   with the sheet already open.
     */
    reopen: () => {
      if (!canReopen()) return false;
      load({ paused: playback.isPlaying() });
      controller.open({ awaiting });
      applyObservationFocus();
      return true;
    },
  });

  document.addEventListener('snowdesk:date-changed', (ev) => {
    const detail = ev.detail || {};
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
    if (!controller.isOpen() || !regionId) return;
    if (ev.detail?.playing) {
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
}());
