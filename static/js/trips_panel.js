// @ts-check
/*
 * static/js/trips_panel.js — the Saved → Trips sheet
 * (SNOW-1479).
 *
 * The fourth Saved sheet (public/partials/_trips_surface.html): the reader's
 * trips, organised or joined, upcoming soonest first and then past. It has
 * no roundel; static/js/saved_panel.js opens it from the Saved tabs through
 * the bridge this module publishes, window.pwaTripsSheet (SNOW-1481: on
 * every screen, not only in the installed app).
 *
 *   - THE LIST LOADS ON EVERY OPEN. The body is re-cloned from
 *     #trips-sheet-template each time, and trips:panel_list answers the rows
 *     over HTMX into [data-trips-rows], so a closed sheet keeps nothing. A
 *     failed load says so in its own line, never "no trips yet", which
 *     would be a wrong statement about the reader's own data. Online only,
 *     as Places and Today are.
 *   - AN ORGANISER'S ROW HAS A "…" MENU (trips/partials/_trip_row_menu_items.html):
 *       Share  — mints the trip's link (trips:share_create, which rotates a
 *                live one, as the trip list's own Share does) and hands it to
 *                the share sheet through window.pwaShare; only the
 *                clipboard and failure outcomes speak.
 *       Share track — SNOW-1572, on a recorded trip: Share is two items,
 *                Share trip (the Share above) and Share track
 *                (`data-trip-panel-track-share`), which mints the line's
 *                link on the GPX Explorer (trips:track_share_create, from
 *                the rows container's `data-trips-track-share-url-template`)
 *                and hands it to the same share sheet, with the same lines.
 *       Rename — the row's inline editor (inline_rename.js), committed to
 *                trips:rename by row_rename_commit.js; the list is re-read.
 *       Delete — an HTMX form with hx-confirm, posting with ?panel=1 so the
 *                answer is an empty 200; the row swaps out and
 *                row_removed.js tells this module to re-read the list.
 *     A participant's plan has a "…" of View on the map and Add
 *     observation; a participant's tour adds Plan a trip.
 *   - EVERY ROW'S NAME OPENS THE TRIP'S PAGE (SNOW-1570), a plan's and a
 *     trip's alike: a plain link to trips:detail, which this module leaves
 *     alone. The page is the one home for a plan and a trip.
 *   - EVERY ROW'S MENU LEADS WITH VIEW ON THE MAP (SNOW-1570,
 *     `data-trip-panel-view`), for anyone on the trip. Its href is
 *     `/map/?trip=<uuid>`, so a middle-click or a new tab is the ordinary
 *     arrival; a plain click is taken here: the sheet closes and
 *     window.pwaTripOpener (static/js/map.js) draws the trip, frames it
 *     and opens its panel, with no page load. A trip that cannot be read
 *     says so in a toast. With no opener (the map has not booted) the
 *     link is followed.
 *   - A TOUR'S ROW (SNOW-1562) has Plan a trip (a link to
 *     trips:new?trip=<uuid>) and, for its organiser, Edit route (a link
 *     to the map on the tour). Both are plain links, so nothing here
 *     handles them; a participant has no Share, as on a plan.
 *   - EVERY ROW HAS ADD OBSERVATION (Hugo, 2026-11-26), for anyone on the
 *     trip, after View on the map (`data-trip-panel-observe`). It is the trip panel's own Add
 *     observation: the sheet closes, the trip opens on the map with its
 *     panel (window.pwaTripOpener), and the panel starts the report flow
 *     (window.pwaRouteRail.addObservation), so the pin is placed on the
 *     trip's line and the reader comes back to the panel.
 *   - THE + IS A ROUTE PICKER (public/partials/_trip_route_picker.html). A
 *     trip is planned from one of the reader's own routes, so opening the
 *     menu reads routes:geojson (owner-scoped: a shared route the reader
 *     has not saved is not theirs, and a pending share's feature carries
 *     no uuid, so it is skipped) and lists each, in the endpoint's order —
 *     newest first, the routes panel's — as a link to
 *     trips:new?route=<uuid>, cloned from #trips-route-picker-item-template
 *     with route_rail_core.js's meta line (distance and ascent). No routes:
 *     one item, `data-saved-go="routes"`, which saved_panel.js turns into
 *     the Routes tab. A failed read says so in one line. Read on every
 *     open; a reply to an earlier open is dropped. The menu hangs down
 *     from a header trigger, so overflow_menu.js's placement on open still
 *     holds once the items arrive; the slot scrolls past a few routes.
 *   - Every listener is delegated on the sheet, because its body is
 *     replaced on every open.
 *
 *   - TRIP NOTES (SNOW-1563). The organiser's menu follows Add observation
 *     with Add trip notes (Edit trip notes on a tour) and Upload GPX, on
 *     any trip and any day (Hugo, 2026-11-26: no date gate). Add / Edit trip notes opens the Trip notes sheet,
 *     #trip-notes-sheet, a form panel whose body trips:notes answers
 *     (trips/partials/_trip_notes_sheet.html), read on every open. The
 *     route panel opens it too, through window.pwaTripNotes.open(url, uuid)
 *     (static/js/route_rail.js).
 *       Notes  — kept in sessionStorage under the trip's uuid as they are
 *                typed, and put back on the next open, so adding an
 *                observation (which swaps this sheet for the report form)
 *                loses nothing. Save and Cancel clear the draft; Cancel
 *                discards nothing else, because the observations and the
 *                file were saved when they were added.
 *       + Add observation — the ordinary report flow, with the trip on it
 *                (window.pwaReportSheet.openForm({trip, frame, onCancel})):
 *                the placing step over the trip's line (``frame``, the
 *                sheet's ``data-trip-bounds``), then the report form;
 *                cancelling the placing comes back here. When that report
 *                sheet closes, its confirmation read or the form abandoned,
 *                the Trip notes sheet opens again on the same trip, its
 *                draft restored and its list re-read. report.js's
 *                `snowdesk:report-submitted` names the trip a report was
 *                filed for; nothing in the observation code knows this
 *                sheet exists.
 *       Upload GPX — in the sheet and in the row's menu, a button that opens
 *                the hidden file input of trips/partials/_trip_upload_form.html;
 *                choosing a file posts it to trips:upload. The menu's copy
 *                swaps nothing and says how it went in a toast.
 *       Save — trips:notes answers `HX-Trigger: trip-notes-saved`; the
 *                sheet closes. static/js/map.js reads the trip again on that
 *                and on Upload GPX's `trip-line-changed`.
 *     SNOW-1569: nothing closes a plan; it counts as a trip while it holds
 *     notes, an observation or a timed GPX. So the open Trips rows are read
 *     again (loadRows) on each of `trip-notes-saved`,
 *     `snowdesk:trip-observations-changed` (an observation filed or
 *     deleted) and `trip-line-changed`, and a row's menu follows the trip.
 *     Each observation row in the sheet focuses the map on it.
 *       A queued report that replays later (`snowdesk:reports-changed`)
 *                reads the open sheet again, its draft kept, and announces
 *                `snowdesk:trip-observations-changed` with the trip, which
 *                map.js reads the trip again on.
 *
 *   - SIGNED OUT, A SIGN-IN PROMPT (SNOW-1518). The sheet renders for every
 *     reader, so Saved shows all five tabs; for a visitor
 *     (`data-trips-eligible="false"` on the rows container) the rows are the
 *     shared sign-in prompt (static/js/signin_cta.js), the + is removed, and
 *     nothing is requested: there are no trips to list.
 */
(function tripsPanelInit() {
  'use strict';

  const found = document.getElementById('trips-sheet');
  const template = document.getElementById('trips-sheet-template');
  if (!found || !(template instanceof HTMLTemplateElement)) return;
  if (!window.MapSheet) return;
  // Consts, so the checks above hold inside the closures below.
  const sheet = found;
  const tpl = /** @type {HTMLTemplateElement} */ (template);

  var FALLBACKS = {
    error: "Your trips couldn't be loaded — check your connection.",
    'rename-failed': "That name couldn't be saved. Try again.",
    'share-copied': 'Link copied.',
    'share-failed': "That couldn't be shared. Try again.",
    'picker-empty': 'Add a route first',
    'picker-error': "Your routes couldn't be loaded.",
    'picker-untitled': 'Untitled route',
    'meta-km': '%(km)skm',
    'meta-ascent': '%(km)skm · %(ascent)sm ↑',
    'signin-prompt': 'Sign in to see your trips.',
    'signin-cta': 'Sign in',
    'open-failed': "That trip couldn't be opened — check your connection.",
    'notes-load-failed': "Trip notes couldn't be opened — check your connection.",
    'notes-failed': "Your trip notes couldn't be saved. Try again.",
    'notes-saved': 'Trip notes saved.',
    'upload-done': 'The line now comes from your file.',
    'upload-failed': "That file couldn't be used. It must be a .gpx file.",
    'save-route-limit': "You've reached your saved-route limit. Delete one to save another.",
    'save-route-failed': "That route couldn't be saved. Try again.",
  };
  const STRINGS = window.pwaStrings
    ? window.pwaStrings.read('trips-strings-template', FALLBACKS)
    : FALLBACKS;

  // The uuid the rows container's URL templates are reversed with: the
  // endpoints are built at click time from the uuid on the control.
  const DUMMY_UUID = '00000000-0000-0000-0000-000000000000';

  const controller = window.MapSheet.attach(sheet, {
    // SNOW-1518: a Saved tab; every Saved roundel opens or switches it.
    savedTab: true,
    onTeardown: function () {
      sheet.replaceChildren();
    },
  });

  /** @returns {HTMLElement|null} The rows container now in the sheet. */
  function rowsEl() {
    return sheet.querySelector('[data-trips-rows]');
  }

  /**
   * An endpoint for one trip, from a URL template on the rows container.
   *
   * @param {string} attribute The container's data attribute naming it.
   * @param {string} uuid The trip's uuid, or "__UUID__" for a template.
   * @returns {string}
   */
  function urlFor(attribute, uuid) {
    const rows = rowsEl();
    const template = rows ? rows.getAttribute(attribute) || '' : '';
    return template ? template.replace(DUMMY_UUID, uuid) : '';
  }

  /** @returns {string} The page's CSRF token, or "". */
  function csrfToken() {
    const input = /** @type {HTMLInputElement|null} */ (
      document.querySelector('input[name="csrfmiddlewaretoken"]')
    );
    return input ? input.value : '';
  }

  /** @param {string} message */
  function toast(message) {
    if (window.MapSheet && typeof window.MapSheet.toast === 'function') {
      window.MapSheet.toast(message);
    }
  }

  /**
   * Say that the reader's trips have changed (SNOW-1731): renamed,
   * deleted, given a recording or added to another. map.js reads every
   * trip's line again, and Saved → Routes (static/js/routes.js) its list,
   * since each trip is a line there too.
   *
   * @returns {void}
   */
  function announceTripsChanged() {
    document.dispatchEvent(new CustomEvent('snowdesk:trips-changed'));
  }

  /** (Re)load the rows from trips:panel_list. */
  function loadRows() {
    const rows = rowsEl();
    const url = rows ? rows.dataset.tripsUrl || '' : '';
    if (!rows || !url || typeof htmx === 'undefined') return;
    htmx.ajax('GET', url, { target: rows, swap: 'innerHTML' });
  }

  /**
   * A visitor's body: the sign-in prompt in place of the rows, and no +.
   * Nothing is requested.
   */
  function renderSignedOut() {
    sheet.querySelectorAll('[data-overflow-menu], [data-panel-add]').forEach(function (el) {
      if (el.closest('[data-saved-tab-row]')) el.remove();
    });
    const rows = rowsEl();
    const cta = window.snowdeskSigninCta;
    if (!rows) return;
    const url = rows.dataset.signinUrl || '';
    if (cta) rows.replaceChildren(cta.build(url, STRINGS['signin-prompt'], STRINGS['signin-cta']));
    else rows.replaceChildren();
  }

  /**
   * Whether the reader is signed in, read off the rows container the body
   * just cloned (public/partials/_trips_panel_rows.html).
   *
   * @returns {boolean}
   */
  function signedIn() {
    const rows = rowsEl();
    return !rows || rows.dataset.tripsEligible !== 'false';
  }

  // SNOW-1569: notes saved, an observation filed or deleted, or a GPX
  // uploaded may turn a plan into a trip or back again, which changes the
  // row's menu. Read the open list again; a closed sheet has no rows, so
  // loadRows does nothing.
  ['trip-notes-saved', 'snowdesk:trip-observations-changed', 'trip-line-changed'].forEach(
    function (name) {
      document.addEventListener(name, function () {
        if (signedIn()) loadRows();
      });
    },
  );

  /** Fill the sheet from its template and load the trips. */
  function render() {
    sheet.replaceChildren(tpl.content.cloneNode(true));
    if (!signedIn()) {
      renderSignedOut();
      return;
    }
    loadRows();
  }

  /** Open the sheet on the reader's trips. */
  function open() {
    controller.open();
    render();
  }

  /** Close the sheet. */
  function close() {
    controller.close();
  }

  /**
   * A row's Share, or (SNOW-1572) Share track: mint the link, then hand it
   * to the platform.
   *
   * @param {MouseEvent} event
   * @param {string} attribute The control's attribute, holding the uuid.
   * @param {string} template The rows container's URL template attribute.
   * @returns {boolean} Whether this click was a share of this kind.
   */
  function handleShare(event, attribute, template) {
    const target = /** @type {Element} */ (event.target);
    const control = target.closest('[' + attribute + ']');
    if (!control) return false;
    const uuid = control.getAttribute(attribute) || '';
    const url = urlFor(template, uuid);
    const share = window.pwaShare;
    if (!uuid || !url || !share) return true;
    share
      .createShare(url, csrfToken())
      .then(function (/** @type {string} */ link) {
        return share.shareOrCopy(link);
      })
      .then(function (/** @type {string} */ outcome) {
        if (outcome === 'copied') toast(STRINGS['share-copied']);
        else if (outcome === 'failed') toast(STRINGS['share-failed']);
      })
      .catch(function () {
        toast(STRINGS['share-failed']);
      });
    return true;
  }

  /**
   * A row's Rename: the inline editor, committed to trips:rename.
   *
   * @param {MouseEvent} event
   * @returns {boolean} Whether this click was a rename.
   */
  function handleRename(event) {
    if (!window.pwaRowRenameCommit) return false;
    return window.pwaRowRenameCommit.handleClick(event, {
      uuidAttribute: 'data-trip-rename',
      urlTemplate: urlFor('data-trips-rename-url-template', '__UUID__'),
      csrfToken: csrfToken,
      onCommitted: function () {
        loadRows();
        announceTripsChanged();
      },
      onFailed: function () {
        toast(STRINGS['rename-failed']);
      },
    });
  }

  /**
   * A row's View on the map: open the trip on the map, in place.
   *
   * Only a plain primary click; a modified one (a new tab, a new window)
   * is the link's, and so is every click while the map has no opener.
   *
   * @param {MouseEvent} event
   * @returns {boolean} Whether this click was a View on the map.
   */
  function handleView(event) {
    const target = /** @type {Element} */ (event.target);
    const link = target.closest('[data-trip-panel-view]');
    if (!(link instanceof HTMLAnchorElement)) return false;
    const opener = window.pwaTripOpener;
    const modified = event.button !== 0 || event.metaKey || event.ctrlKey
      || event.shiftKey || event.altKey;
    if (!opener || modified || event.defaultPrevented) return true;
    const uuid = link.getAttribute('data-trip-panel-view') || '';
    if (!uuid) return true;
    event.preventDefault();
    // Closed first, as a route's row closes its sheet: on a phone the sheet
    // covers the map the trip is drawn on.
    close();
    opener.open(uuid).then(
      function (/** @type {boolean} */ drawn) {
        if (!drawn) toast(STRINGS['open-failed']);
      },
      function () {
        toast(STRINGS['open-failed']);
      },
    );
    return true;
  }

  /**
   * A row's Add observation: open the trip on the map, then its panel's
   * Add observation.
   *
   * @param {MouseEvent} event
   * @returns {boolean} Whether this click was an Add observation.
   */
  function handleObserve(event) {
    const target = /** @type {Element} */ (event.target);
    const control = target.closest('[data-trip-panel-observe]');
    if (!control) return false;
    const uuid = control.getAttribute('data-trip-panel-observe') || '';
    const opener = window.pwaTripOpener;
    if (!uuid || !opener) return true;
    close();
    opener.open(uuid).then(
      function (/** @type {boolean} */ drawn) {
        const rail = window.pwaRouteRail;
        if (!drawn) toast(STRINGS['open-failed']);
        else if (rail && typeof rail.addObservation === 'function') rail.addObservation();
      },
      function () {
        toast(STRINGS['open-failed']);
      },
    );
    return true;
  }

  // Bumped on every picker open, so a slow reply to an earlier one is
  // dropped rather than painted over a later one.
  let pickerRequest = 0;

  /**
   * One route's item in the picker, cloned from its template.
   *
   * @param {{uuid: string, name?: ?string, distance_m?: ?number,
   *   ascent_m?: ?number}} props The route's geojson properties.
   * @param {string} newUrl trips:new, to which `?route=<uuid>` is added.
   * @returns {HTMLElement|null}
   */
  function pickerItem(props, newUrl) {
    const itemTemplate = document.getElementById('trips-route-picker-item-template');
    if (!(itemTemplate instanceof HTMLTemplateElement)) return null;
    const fragment = /** @type {DocumentFragment} */ (itemTemplate.content.cloneNode(true));
    const link = /** @type {HTMLAnchorElement|null} */ (
      fragment.querySelector('[data-trip-route-picker-item]')
    );
    if (!link) return null;
    link.href = newUrl + '?route=' + encodeURIComponent(props.uuid);
    const name = link.querySelector('[data-trip-route-picker-name]');
    if (name) name.textContent = props.name || STRINGS['picker-untitled'];
    const meta = link.querySelector('[data-trip-route-picker-meta]');
    const core = self.pwaRouteRailCore;
    const line = core
      ? core.formatMetaLine({ distance_m: props.distance_m, ascent_m: props.ascent_m }, STRINGS)
      : '';
    if (meta) {
      if (line) meta.textContent = line;
      else meta.remove();
    }
    return link;
  }

  /**
   * The picker's one item with no routes: to the Routes tab.
   *
   * @returns {HTMLButtonElement}
   */
  function pickerEmpty() {
    const button = document.createElement('button');
    button.type = 'button';
    button.setAttribute('role', 'menuitem');
    button.setAttribute('data-saved-go', 'routes');
    button.className =
      'hover-affordance flex w-full items-start gap-3 px-3 py-2.5 text-left text-label font-semibold text-text-1';
    button.textContent = STRINGS['picker-empty'];
    return button;
  }

  /**
   * The picker's one line when the routes could not be read.
   *
   * @returns {HTMLParagraphElement}
   */
  function pickerError() {
    const p = document.createElement('p');
    p.className = 'px-3 py-2.5 text-sm text-text-2';
    p.textContent = STRINGS['picker-error'];
    return p;
  }

  /**
   * Read the reader's routes and fill the picker's slot.
   *
   * @param {HTMLElement} slot The `[data-trip-route-picker-items]` element.
   * @returns {Promise<void>}
   */
  function fillPicker(slot) {
    const url = slot.dataset.routesUrl || '';
    const newUrl = slot.dataset.tripNewUrl || '';
    pickerRequest += 1;
    const request = pickerRequest;
    return fetch(url, { credentials: 'same-origin', headers: { Accept: 'application/json' } })
      .then(function (response) {
        if (!response.ok) throw new Error('routes ' + response.status);
        return response.json();
      })
      .then(function (/** @type {{features?: Array<{properties?: Object}>}} */ data) {
        if (request !== pickerRequest) return;
        /** @type {HTMLElement[]} */
        const items = [];
        for (const feature of (data && data.features) || []) {
          const props = /** @type {{uuid?: string, pending?: boolean}} */ (
            (feature && feature.properties) || {}
          );
          // Owned routes only: a pending share has no uuid to plan from.
          if (!props.uuid || props.pending) continue;
          const item = pickerItem(
            /** @type {{uuid: string}} */ (props),
            newUrl,
          );
          if (item) items.push(item);
        }
        slot.replaceChildren(...(items.length ? items : [pickerEmpty()]));
      })
      .catch(function () {
        if (request !== pickerRequest) return;
        slot.replaceChildren(pickerError());
      });
  }

  /**
   * The picker's trigger, opening: read the routes into it.
   *
   * This listener is on the sheet, so it runs before overflow_menu.js's on
   * the document, while the wrapper still says whether the menu is open.
   *
   * @param {MouseEvent} event
   * @returns {boolean} Whether this click was the picker's trigger.
   */
  function handlePicker(event) {
    const target = /** @type {Element} */ (event.target);
    const trigger = target.closest('[data-overflow-trigger]');
    const wrapper = trigger ? trigger.closest('[data-overflow-menu]') : null;
    const slot = wrapper
      ? /** @type {HTMLElement|null} */ (wrapper.querySelector('[data-trip-route-picker-items]'))
      : null;
    if (!wrapper || !slot) return false;
    if (!wrapper.hasAttribute('data-overflow-open')) fillPicker(slot);
    return true;
  }

  sheet.addEventListener('click', function (event) {
    const target = event.target;
    if (!(target instanceof Element)) return;
    if (handlePicker(event)) return;
    if (handleShare(event, 'data-trip-panel-share', 'data-trips-share-url-template')) return;
    if (
      handleShare(event, 'data-trip-panel-track-share', 'data-trips-track-share-url-template')
    ) {
      return;
    }
    if (handleObserve(event)) return;
    if (handleView(event)) return;
    handleRename(event);
  });

  // A failed load says so, rather than leaving the loading line up.
  for (const name of ['htmx:responseError', 'htmx:sendError']) {
    document.addEventListener(name, function (event) {
      const rows = rowsEl();
      const detail = /** @type {CustomEvent} */ (event).detail;
      if (!rows || !detail || detail.target !== rows) return;
      const p = document.createElement('p');
      p.className = 'text-sm text-text-2';
      p.textContent = STRINGS.error;
      rows.replaceChildren(p);
    });
  }

  // A deleted trip's row has swapped out; re-read the list, whose empty
  // state only a fresh response carries, and say so (SNOW-1731): the trip's
  // line leaves the map and Saved → Routes.
  window.pwaRowRemoved?.watch('[data-trips-rows]', function () {
    loadRows();
    announceTripsChanged();
  });

  // ---------------------------------------------------------------------
  // SNOW-1563: Upload GPX and the Trip notes sheet.
  // ---------------------------------------------------------------------

  /**
   * Upload GPX's button: open its form's file picker. Delegated on the
   * document, because the button is in the Trips row's menu and in the
   * Trip notes sheet, both re-rendered.
   *
   * @param {Element} target The clicked element.
   * @returns {boolean} Whether this click was an Upload GPX.
   */
  function handleUploadPick(target) {
    const button = target.closest('[data-action="trip-upload-pick"]');
    const form = button ? button.closest('[data-trip-upload-form]') : null;
    const input = /** @type {HTMLInputElement|null} */ (
      form ? form.querySelector('[data-trip-upload-input]') : null
    );
    if (!input) return false;
    input.value = '';
    input.click();
    return true;
  }

  document.addEventListener('click', function (event) {
    const target = event.target;
    if (target instanceof Element) handleUploadPick(target);
  });

  // The menu's copy swaps nothing, so a toast says how it went; the
  // sheet's copy answers itself, re-rendered, and speaks only on failure.
  document.addEventListener('htmx:afterRequest', function (event) {
    const detail = /** @type {CustomEvent} */ (event).detail || {};
    const elt = detail.elt instanceof Element ? detail.elt : null;
    const form = elt ? elt.closest('[data-trip-upload-form]') : null;
    if (!form) return;
    const inMenu = form.getAttribute('hx-swap') === 'none';
    if (!detail.successful) toast(STRINGS['upload-failed']);
    else if (inMenu) toast(STRINGS['upload-done']);
    // SNOW-1731: a recording makes a Planned line a Recorded one, but
    // nothing is announced here: trips:upload answers
    // `HX-Trigger: trip-line-changed`, which map.js and Saved → Routes
    // (static/js/routes.js) read the lines and the list again on. A
    // snowdesk:trips-changed as well would have both read twice.
  });

  // SNOW-1731: Add to adds an upload's recording to a same-day plan, which
  // turns that plan's line Recorded and takes the upload's own trip away.
  document.addEventListener('htmx:afterRequest', function (event) {
    const detail = /** @type {CustomEvent} */ (event).detail || {};
    const elt = detail.elt instanceof Element ? detail.elt : null;
    if (elt && elt.closest('[data-trip-add-to]') && detail.successful) announceTripsChanged();
  });

  // SNOW-1568: the menu's Save to my routes. A refusal is a 4xx, which
  // htmx does not swap, so the item would sit there as if nothing had
  // happened; a toast says why instead. 409 is the routes cap.
  document.addEventListener('htmx:responseError', function (event) {
    const detail = /** @type {CustomEvent} */ (event).detail || {};
    const elt = detail.elt instanceof Element ? detail.elt : null;
    if (!elt || !elt.closest('li[data-trip-save-to-routes]')) return;
    const status = detail.xhr ? detail.xhr.status : 0;
    toast(STRINGS[status === 409 ? 'save-route-limit' : 'save-route-failed']);
  });
  document.addEventListener('htmx:sendError', function (event) {
    const detail = /** @type {CustomEvent} */ (event).detail || {};
    const elt = detail.elt instanceof Element ? detail.elt : null;
    if (elt && elt.closest('li[data-trip-save-to-routes]')) toast(STRINGS['save-route-failed']);
  });

  const notesFound = document.getElementById('trip-notes-sheet');
  const notesSheet = notesFound || document.createElement('div');
  const DRAFT_PREFIX = 'snowdesk:trip-notes:';
  /** @type {{url: string, uuid: string}|null} The trip the sheet is on. */
  let notesTrip = null;
  /** @type {{url: string, uuid: string}|null} Reopened when the report closes. */
  let returnTo = null;

  const notesController = notesFound
    ? window.MapSheet.attach(notesFound, {
      onTeardown: function () {
        notesSheet.replaceChildren();
      },
    })
    : null;

  /**
   * The trip's draft Notes, or null when none is kept.
   *
   * @param {string} uuid
   * @returns {string|null}
   */
  function readDraft(uuid) {
    try {
      return window.sessionStorage.getItem(DRAFT_PREFIX + uuid);
    } catch (err) {
      return null;
    }
  }

  /**
   * Keep, or with null forget, the trip's draft Notes.
   *
   * @param {string} uuid
   * @param {string|null} text
   */
  function writeDraft(uuid, text) {
    try {
      if (text === null) window.sessionStorage.removeItem(DRAFT_PREFIX + uuid);
      else window.sessionStorage.setItem(DRAFT_PREFIX + uuid, text);
    } catch (err) {
      // Storage refused (private mode, full): the draft lives in the box.
    }
  }

  /** @returns {HTMLTextAreaElement|null} The sheet's Notes box. */
  function notesBox() {
    return notesSheet.querySelector('[data-trip-notes-text]');
  }

  /**
   * The open trip's box, [west, south, east, north], off the sheet's body
   * (``data-trip-bounds``), or null.
   *
   * @returns {number[]|null}
   */
  function tripFrame() {
    const body = notesSheet.querySelector('[data-trip-bounds]');
    const raw = body ? body.getAttribute('data-trip-bounds') || '' : '';
    const box = raw.split(',').map(Number);
    return box.length === 4 && box.every(Number.isFinite) ? box : null;
  }

  /** Put the kept draft back in the Notes box, once the body has loaded. */
  function restoreDraft() {
    const box = notesBox();
    if (!box || !notesTrip) return;
    const draft = readDraft(notesTrip.uuid);
    if (draft !== null) box.value = draft;
  }

  /**
   * Open the Trip notes sheet on one trip: read its body from trips:notes.
   *
   * Deferred past the click that asked for it, so the click-outside close
   * every sheet has (map_sheet.js) does not read the opening tap as one
   * outside the sheet it has just opened.
   *
   * @param {string} url trips:notes for the trip.
   * @param {string} uuid The trip's uuid, which keys its draft.
   */
  function openNotes(url, uuid) {
    if (!notesController || !url || !uuid) return;
    setTimeout(function () {
      notesTrip = { url: url, uuid: uuid };
      notesController.open();
      if (typeof htmx === 'undefined') return;
      htmx
        .ajax('GET', url, { target: notesSheet, swap: 'innerHTML' })
        .then(restoreDraft, function () {});
    }, 0);
  }

  /** Close the Trip notes sheet, keeping the draft. */
  function closeNotes() {
    if (notesController) notesController.close();
  }

  // The menu's Add / Edit trip notes.
  sheet.addEventListener('click', function (event) {
    const target = event.target;
    if (!(target instanceof Element)) return;
    const control = target.closest('[data-trip-panel-notes]');
    if (!control) return;
    openNotes(
      control.getAttribute('data-trip-panel-notes') || '',
      control.getAttribute('data-trip-uuid') || '',
    );
  });

  notesSheet.addEventListener('input', function (event) {
    const target = event.target;
    if (!(target instanceof Element) || !notesTrip) return;
    if (!target.matches('[data-trip-notes-text]')) return;
    writeDraft(notesTrip.uuid, /** @type {HTMLTextAreaElement} */ (target).value);
  });

  notesSheet.addEventListener('click', function (event) {
    const target = event.target;
    if (!(target instanceof Element) || !notesTrip) return;
    if (target.closest('[data-action="trip-notes-cancel"]')) {
      writeDraft(notesTrip.uuid, null);
      closeNotes();
      return;
    }
    if (target.closest('[data-action="trip-notes-add-observation"]')) {
      const box = notesBox();
      if (box) writeDraft(notesTrip.uuid, box.value);
      const trip = notesTrip;
      const reports = window.pwaReportSheet;
      if (!reports || typeof reports.openForm !== 'function') return;
      const frame = tripFrame();
      // Deferred, as openNotes is, past the click-outside close.
      setTimeout(function () {
        returnTo = trip;
        reports.openForm({
          trip: trip.uuid,
          // The placing step frames the trip's line first, so the pin goes
          // where it happened.
          frame: frame,
          // Cancelled before the pin was placed: back to the notes.
          onCancel: function () {
            returnTo = null;
            openNotes(trip.url, trip.uuid);
          },
        });
      }, 0);
      return;
    }
    const row = target.closest('[data-trip-observation]');
    if (row && window.pwaRowFocus) {
      const lat = parseFloat(row.getAttribute('data-latitude') || '');
      const lon = parseFloat(row.getAttribute('data-longitude') || '');
      if (!isNaN(lat) && !isNaN(lon)) {
        window.pwaRowFocus.reveal({
          overlay: window.pwaCommunityReportsOverlay,
          coordinates: [lon, lat],
        });
      }
    }
  });

  // Save answered: the draft is spent and the sheet closes.
  document.addEventListener('trip-notes-saved', function (event) {
    const detail = /** @type {CustomEvent} */ (event).detail || {};
    const uuid = detail.trip || (notesTrip && notesTrip.uuid) || '';
    if (uuid) writeDraft(uuid, null);
    closeNotes();
    toast(STRINGS['notes-saved']);
  });

  // A failed Save keeps the sheet and the draft; a failed open closes it.
  document.addEventListener('htmx:responseError', function (event) {
    const detail = /** @type {CustomEvent} */ (event).detail || {};
    if (detail.target === notesSheet) {
      toast(STRINGS['notes-load-failed']);
      closeNotes();
      return;
    }
    const elt = detail.elt instanceof Element ? detail.elt : null;
    if (elt && elt.closest('[data-trip-notes-form]')) toast(STRINGS['notes-failed']);
  });

  // A report filed for a trip names it; if it came from this sheet's + Add
  // observation, it is where the sheet goes back to.
  /** @type {string|null} The trip the last report was filed for. */
  let filedFor = null;

  document.addEventListener('snowdesk:report-submitted', function (event) {
    const detail = /** @type {CustomEvent} */ (event).detail || {};
    if (returnTo && detail.trip && detail.trip !== returnTo.uuid) returnTo = null;
    filedFor = detail.trip || null;
  });

  // A queued report has replayed (mutation_queue.js): the observation now
  // exists, which it may not have when the sheet reopened on the report's
  // close — offline, or a slow POST. Read the open sheet again, its Notes
  // draft kept, and ask map.js to read the trip a report was filed for
  // again, so a tour's panel lists it too.
  document.addEventListener('snowdesk:reports-changed', function () {
    if (notesController && notesController.isOpen() && notesTrip && typeof htmx !== 'undefined') {
      const trip = notesTrip;
      const box = notesBox();
      if (box) writeDraft(trip.uuid, box.value);
      htmx
        .ajax('GET', trip.url, { target: notesSheet, swap: 'innerHTML' })
        .then(restoreDraft, function () {});
    }
    const uuid = filedFor || (notesTrip && notesTrip.uuid) || null;
    if (uuid) {
      document.dispatchEvent(
        new CustomEvent('snowdesk:trip-observations-changed', { detail: { trip: uuid } }),
      );
    }
  });

  // The report sheet closing: back to the trip's notes.
  const reportSheet = document.getElementById('report-sheet');
  if (reportSheet && typeof MutationObserver === 'function') {
    new MutationObserver(function () {
      if (!reportSheet.hidden || !returnTo) return;
      const trip = returnTo;
      returnTo = null;
      openNotes(trip.url, trip.uuid);
    }).observe(reportSheet, { attributes: true, attributeFilter: ['hidden'] });
  }

  window.pwaTripNotes = Object.freeze({
    open: openNotes,
    close: closeNotes,
    isOpen: function () {
      return !!notesController && notesController.isOpen();
    },
  });

  window.pwaTripsSheet = Object.freeze({
    open: open,
    close: close,
    isOpen: controller.isOpen,
  });
}());
