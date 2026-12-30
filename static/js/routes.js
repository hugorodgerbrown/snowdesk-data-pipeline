/*
 * static/js/routes.js — SNOW-686 saved-routes panel: upload, list, rename
 * and delete. The panel's "Show on the map" switch (SNOW-687's, removed by
 * SNOW-904, restored beside the layers-menu row by the two-capsule column)
 * is owned by static/js/map_panel_overlay_switch.js.
 *
 * The fourth UGC surface, built to the shape SNOW-634 set for downloads and
 * SNOW-658 generalised across favourites and field observations: its own
 * roundel, its own panel, rows rendered server-side and swapped in over
 * HTMX. static/js/favourites.js is the reference implementation and this
 * module deliberately tracks it — where the two differ, the difference is
 * noted below.
 *
 * Loaded from public/partials/_routes_surface.html (not map.html, and not
 * the map bundle — see that partial's own note) for every visitor,
 * regardless of whether the user is authenticated. The floating
 * #route-add-btn carries the data attributes that drive branching:
 *
 *   data-routes-eligible="true|false"         — Is there a list to load at
 *                                               all: authenticated, OR an
 *                                               anonymous visitor holding a
 *                                               followed share link.
 *   data-routes-upload-eligible="true|false"  — Does this reader have an
 *                                               account to upload to. Without
 *                                               one a file is kept on the
 *                                               device (SNOW-1762).
 *   data-route-create-url="<url>"             — Multipart upload endpoint.
 *   data-route-list-url="<url>"               — The list endpoint.
 *   data-route-rename-url-template="<url>"    — __UUID__-templated rename.
 *
 * SHARING (SNOW-764; SNOW-1733). A row's Share line asks for the line's one
 * permanent link and hands it to the
 * platform, both through window.pwaShare (static/js/share.js) — the same
 * helper the bulletin page's own share button uses, so the three outcomes
 * that matter (the sheet took it, the user cancelled, the clipboard caught
 * it) behave identically on both surfaces. Nothing is swapped: the endpoint
 * answers JSON and its body goes to the share sheet, not into the page.
 *
 * The RECEIVING half is a pending row, rendered server-side by
 * routes:list for a session holding a followed share, with a Save that is a
 * plain HTMX form. Nothing here handles that POST; what this module does is
 * notice it landing (window.pwaRowRemoved, keyed on the claim's own hook)
 * so the list can be re-read and the map told, exactly as it does for a
 * Remove. Two smaller pieces of that wiring sit further down and are
 * easy to miss: an `htmx:beforeSwap` override that lets the claim
 * endpoint's REFUSALS reach the page (htmx discards a 4xx body by
 * default), and a `snowdesk:routes-changed` listener, because the map
 * popup's own Save claims by plain fetch and no HTMX event ever fires
 * for it.
 *
 * A guest who followed a share link sees it above the routes kept on their
 * own device; its Save still needs an account, and its row says so. A route
 * carried over from the GPX Explorer is their own, so its row's Save keeps it
 * on the device (`[data-route-keep-pending]`).
 *
 * There is no delete URL template, unlike favourites.js: a route row's
 * Remove is a plain HTMX form rendered into the row server-side
 * (routes/partials/_route_row_actions.html), so nothing here ever
 * builds that URL. Only rename needs one, because its commit is a fetch
 * from an inline editor rather than a form submit.
 *
 * Flow when eligible (authenticated):
 *   1. Tap #route-add-btn — opens the sheet on the list panel, whose rows
 *      load over HTMX from routes:list.
 *   2. Tap [data-panel-add] inside it — opens the native file picker by
 *      clicking the hidden #route-upload-input the surface partial renders.
 *   3. Choosing a file POSTs it straight to routes:create as multipart,
 *      then re-reads the list.
 *
 * Flow for a guest (SNOW-1761): the SAC tours and lines they saved are on
 *   their device, and window.pwaSavedRoutes lists them. `paintDevice` clones
 *   a row for each into [data-routes-device], with no request, so the list is
 *   the same with or without a signal; the note under it says where they are
 *   and links to sign-in. With nothing saved the usual empty clause shows.
 *   Rename and Delete go through window.pwaSavedRoutes, and so does a
 *   chosen file (SNOW-1762): the server reads it, and the device keeps it.
 *
 * Flow for a guest holding a followed share link (SNOW-764): the same, with
 *   the pending rows from routes:list above their own.
 *
 * SNOW-1562: A GPX WITH TIMES BECOMES A TRIP. route_create then answers the
 * trip's row (trips/partials/_tour_uploaded.html, `data-upload-tour`), and
 * the panel shows #route-tour-confirmation-template in place of the route's
 * card. Trips have no cap (SNOW-1737), so a 409 is only ever the routes
 * limit.
 *
 * SNOW-1568: THE TRIP'S CARD CARRIES ITS ACTIONS. The answer's
 * `[data-tour-actions]` — Open trip, and one "Add to <trip> · <day>" per
 * same-day trip with no recorded line — is copied into the card's
 * `[data-tour-actions-slot]`. The card is a clone, so htmx never processes
 * it: each Add to is a `form[data-tour-action-form]` this module posts with
 * fetch and `HX-Request: true`, as the upload itself is posted. Its answer
 * is the joined trip's card, which replaces the whole card. (SNOW-1738
 * took Save to my routes off the card: every line is already in Routes.)
 *
 * SNOW-1734: BOTH UPLOAD CARDS NAME WHAT WAS MADE. "Route saved!" and "Trip
 * saved!" carry an editable name (includes/_card_name_field.html), filled
 * from the answer and committed to routes:rename or trips:rename
 * (`data-trip-rename-url-template`) — see bindCardName.
 *
 * NO MAP STATE, still. Unlike favourites.js this module never reads
 * window.snowdeskMapState: a route's geometry comes out of the uploaded
 * file, so there is no place-picker to arm and no map centre to seed a
 * create form from.
 *
 * It DOES reach the map, as of SNOW-687, but only through
 * window.pwaRoutesOverlay — the frozen bridge map.js publishes, the same
 * one favourites.js uses for its own switch. Two rules there, and both are
 * load-bearing:
 *
 *   - the switch reflects ``isEnabled()``, the persisted PREFERENCE, never
 *     ``isVisible()``, which answers from the layers MapLibre is actually
 *     drawing. Enable the overlay offline with nothing cached and the two
 *     legitimately disagree — switch ON, roundel ring OFF — and that pair
 *     is the only way the user can see their request never reached the
 *     map. Painting the switch from paint would instead show their own
 *     setting silently flipping itself off.
 *   - show()/hide() are the only writers of that overlay's visibility, so
 *     the switch and the map cannot drift.
 *
 * The roundel's `data-overlay-shown` state (attribute and aria-label; no
 * visual ring since the two-capsule column) follows from the same bridge,
 * painted by static/js/map_roundel_overlay_state.js — nothing here writes
 * it. Nor its `aria-expanded` (SNOW-1516: true while Saved › Routes is on
 * show, which map.css draws as the inverted roundel): this sheet is a
 * Saved tab, so static/js/saved_panel.js paints it with the star's and the
 * binoculars', and one painter keeps the three from disagreeing.
 *
 * UPLOAD IS ONLINE-ONLY, and posts straight to routes:create rather than
 * through window.pwaMutationQueue. The queue persists JSON bodies in
 * IndexedDB (docs/mutation-queue.md); a multipart file is a different
 * shape, and making an upload replayable — storing the bytes, replaying the
 * boundary, deciding what a stale 5 MB body costs a device's quota — is
 * real scope of its own rather than a smaller version of what the queue
 * already does. SNOW-504's resort-favourite toggle is the precedent for a
 * UGC action that is deliberately online-only. So an offline tap is
 * refused up front with a line that says so, rather than accepted and
 * silently dropped. Rename and delete are online-only too, matching every
 * other panel's edits.
 *
 * A ROUTE DRAWN OFFLINE (SNOW-1262) is the exception to "online-only": its
 * save is a JSON body, so static/js/route_draw.js queues it when there is
 * no signal. This panel lists those saves from window.pwaMutationQueue
 * (`paintPending`) in [data-routes-pending], ABOVE and outside the
 * server's rows — a list load or a cached repaint replaces
 * [data-routes-rows] wholesale, and the queue is on this device, so the
 * rows show with or without a signal and over either. A save still
 * waiting is "Waiting to sync" with the sync badge and no menu; one the
 * server refused for good shows "Couldn't sync", the reason from its
 * stored status and error (`failureReason`), and a "…" menu with Edit and
 * Discard, both handed to window.pwaRouteDraw. They are repainted on every
 * `pwa:mutation-queue-changed`; once a save lands, the drain's
 * `snowdesk:routes-changed` re-reads the list below and it appears there
 * as the route itself.
 *
 * THE LIST DOES READ OFFLINE, as of SNOW-950. Every successful load's rows
 * are persisted by static/js/routes_offline.js, and a failed load repaints
 * them before this module falls back to its "couldn't be loaded" line —
 * minus each row's "…" menu and each pending share's Save, because the
 * actions behind them are the online-only ones described above. The map's
 * routes layer has been readable offline since SNOW-687, and the panel
 * naming those same routes was the surface that still went away with the
 * signal.
 *
 * EXCLUSIVITY. window.MapSheet.attach registers this sheet with
 * window.pwaMapOverlays (static/js/map_overlay_exclusivity.js) under its
 * own DOM id and calls opening() before revealing it, so the
 * one-open-overlay-at-a-time matrix picks the panel up without this module
 * naming a single sibling. The registered name is therefore 'route-sheet' —
 * the element's id, the convention every other registered surface follows
 * (tests/js/test_map_overlay_exclusivity_surfaces.js asserts the whole set
 * by id), so nothing here calls register() or opening() by hand.
 */

(function routesPanelInit() {
  'use strict';

  const btn = document.getElementById('route-add-btn');
  const sheet = document.getElementById('route-sheet');
  const listTemplate = document.getElementById('route-list-template');
  if (!btn || !sheet || !listTemplate) return;

  // The file picker and the CSRF token, both rendered OUTSIDE the sheet so
  // they survive the sheet's body being re-cloned on every open — an
  // <input type="file"> holding the user's chosen file must not be thrown
  // away underneath the upload it started.
  const uploadForm = document.getElementById('route-upload-form');
  const uploadInput = /** @type {HTMLInputElement|null} */ (
    document.getElementById('route-upload-input')
  );

  // Server-translated copy, read back from the template
  // _routes_surface.html renders. makemessages never scans static/js, so a
  // literal here would ship as English to every locale (`tox -e i18n-lint`
  // fails the build on one). The literals below are the English fallback —
  // see static/js/i18n_strings.js.
  const STRINGS = self.pwaStrings.read('routes-strings-template', {
    'list-failed': "Your routes couldn't be loaded — check your connection.",
    'list-cached': 'Showing your saved routes — last updated %(time)s.',
    'rename-failed': "That name couldn't be saved. Try again.",
    'upload-offline': 'You need to be online to upload a route.',
    'upload-invalid':
      "That file couldn't be read as GPX. It must be a .gpx file containing a track or a route.",
    'upload-too-large': 'That file is too large to upload.',
    'upload-limit': "You've reached your saved-route limit. Remove one to upload another.",
    'upload-failed': "That route couldn't be uploaded. Try again.",
    'tour-action-failed': "That couldn't be done. Try again.",
    'under-routes': 'On the map under Your routes.',
    'under-season': 'On the map under Your recordings, on %(day)s.',
    'share-copied': 'Link copied.',
    'share-failed': "That link couldn't be created. Try again.",
    'failed-invalid': "The line couldn't be saved as a route. Edit it and try again.",
    'failed-limit': "You've reached your saved-route limit. Delete one, then edit this to save it.",
    'failed-conflict': 'This clashed with an earlier save. Edit it and save it again.',
    'failed-signed-out': 'You were signed out when it synced. Edit it to save it again.',
    'failed-session': 'Your session had expired when it synced. Edit it to save it again.',
    'failed-unavailable': "Saving a drawn route isn't available right now.",
    'failed-other': "This route couldn't be saved.",
    'device-km': '%(value)skm',
    'device-up': '%(value)sm ↑',
    'device-down': '%(value)sm ↓',
    'device-untitled': 'Untitled route',
    'device-zoom': 'Zoom to %(name)s',
    'device-actions': 'Actions for %(name)s',
    'device-delete-confirm':
      "Delete %(name)s? It is saved on this device only, so this can't be undone.",
    'device-delete-failed': "That route couldn't be deleted. Try again.",
    'device-read-failed': "Your routes couldn't be read. Reload the page and try again.",
    'discard-confirm': 'Discard %(name)s? The line you drew will be lost.',
  });

  // SNOW-1262: the queue `kind` route_draw.js saves a drawn route under
  // (route_draw_core.js's ROUTE_CREATE_KIND, not read from there because
  // that module is loaded only with the route_drawing flag, and a route
  // queued before the flag went off must still be listed).
  const ROUTE_CREATE_KIND = 'route-create';

  // ``%(name)s`` substitution by name, the shape every translated string
  // with a value in it uses (see static/js/i18n_strings.js).
  const interpolate = self.pwaStrings.interpolate;

  const CREATE_URL = btn.dataset.routeCreateUrl;
  const LIST_URL = btn.dataset.routeListUrl;
  const RENAME_URL_TEMPLATE = btn.dataset.routeRenameUrlTemplate;
  // SNOW-1734: trips:rename, for the name on a timed upload's card. The
  // template reverses it with the zero uuid; the commit fills `__UUID__`.
  const TRIP_RENAME_URL_TEMPLATE = (btn.dataset.tripRenameUrlTemplate || '').replace(
    '00000000-0000-0000-0000-000000000000',
    '__UUID__',
  );
  // Two questions since SNOW-764. IS_ELIGIBLE: there is a list to load.
  // HAS_ACCOUNT: the routes are an account's; without one they are kept on
  // the device (SNOW-1761), an uploaded file's among them (SNOW-1762).
  const IS_ELIGIBLE = btn.dataset.routesEligible === 'true';
  const HAS_ACCOUNT = btn.dataset.routesUploadEligible === 'true';
  // The only way an anonymous request is eligible at all is a followed
  // share link, so the pair says "there is something pending" without a
  // third attribute repeating a fact these two already carry. It ends when
  // the last of them is saved: routes:list then answers 403.
  let sharePending = IS_ELIGIBLE && !HAS_ACCOUNT;

  // SNOW-879: warm this panel's rows at idle so the FIRST open of a
  // session is instant too, not just the ones after it. Gated on
  // IS_ELIGIBLE — IS_ELIGIBLE rather than HAS_ACCOUNT: a visitor holding a pending
  // share has rows to show too (SNOW-764), and they are the rows the link
  // they followed was for.
  // See static/js/panel_rows_cache.js.
  if (IS_ELIGIBLE && LIST_URL) window.pwaPanelRows?.warm('routes', LIST_URL);

  // ---------------------------------------------------------------------------
  // Sheet controller + toast — SNOW-608's shared static/js/map_sheet.js, which
  // owns the open/focus cycle, the three dismissal routes (Escape,
  // click-outside, overlays.js's [data-action="dismiss"]), their common
  // teardown, and the overlay registration described in the header above.
  // ---------------------------------------------------------------------------

  const controller = window.MapSheet.attach(sheet, {
    triggerSelector: '#route-add-btn',
    // SNOW-1518: a Saved tab; every Saved roundel opens or switches it.
    savedTab: true,
  });
  const closeSheet = controller.close;
  const showToast = window.MapSheet.toast;

  /** Read the CSRF token from the (inert) upload form.
   *
   * Django issues one CSRF token per session, valid across every form on
   * the page, so both this module's plain-fetch calls — the upload POST and
   * the rename commit — read the same one. Mirrors favourites.js, which
   * reads its own out of the create-form template.
   *
   * @returns {string}
   */
  function getCsrfToken() {
    const input = uploadForm
      ? uploadForm.querySelector('input[name="csrfmiddlewaretoken"]')
      : null;
    return input ? input.value : '';
  }

  /**
   * SNOW-748: true when the app is actually using the network — the interface
   * is up AND no offline mode is in force.
   *
   * A GPX upload is online-only (see the header's note), and the question it
   * has to ask is whether the app is using the network at all, not whether
   * the interface happens to be up: a mode the user forced from the header
   * toggle leaves the interface flag true, so the picker opened and the POST
   * went out under a connection they had asked the app not to spend.
   * ``pwa_offline.js`` owns the answer, and the interface flag stays the
   * fallback for a page where that module has not run.
   *
   * @returns {boolean}
   */
  function networkInUse() {
    const connectivity = window.pwaConnectivity;
    return connectivity ? connectivity.isOnline() : navigator.onLine !== false;
  }

  // ---------------------------------------------------------------------------
  // The panel — the sheet's only body: the user's own routes and a CTA to
  // add another.
  //
  // Re-cloned from the template on every open rather than updated in place,
  // mirroring favourites.js's showListPanel() and
  // map_downloads_manager.js's render(): a stale row can then never survive
  // a re-open. That is exactly why every listener below is delegated on the
  // SHEET — a per-element listener would have to be rebound each time.
  // ---------------------------------------------------------------------------

  /** Clone #route-list-template into the sheet and populate it.
   *
   * With an account the rows load over HTMX from routes:list. A guest's are
   * painted from their device (`paintDevice`), under the rows of a link they
   * followed when there is one.
   *
   * @returns {void}
   */
  function showListPanel() {
    sheet.replaceChildren();
    sheet.appendChild(listTemplate.content.cloneNode(true));
    // A cloned switch starts unchecked; seed it from the overlay's setting.
    window.pwaPanelOverlaySwitch?.sync();
    // SNOW-1262: routes drawn offline, from this device's queue.
    paintPending().catch(function () {});

    if (!HAS_ACCOUNT) {
      if (sharePending) loadRows(true);
      else sheet.querySelector('[data-routes-rows]')?.replaceChildren();
      paintDevice().catch(function () {});
      return;
    }
    loadRows(true);
  }

  /** (Re)load the panel's rows from routes:list over HTMX.
   *
   * The URL is used VERBATIM — the server writes it once, and the sheet's
   * row template (routes/partials/_route_list_map.html) has been the
   * endpoint's only shape since SNOW-803.
   *
   * Called on open, and again after an upload or a rename lands — the same
   * re-read-the-truth move favourites.js makes, rather than patching a row
   * in place from what we think we just wrote.
   *
   * @param {boolean} [fromCache] True to paint the cached rows first —
   *   set by the open path only, not by the post-mutation re-reads.
   * @returns {void}
   */
  function loadRows(fromCache) {
    const rows = sheet.querySelector('[data-routes-rows]');
    if (!rows || !LIST_URL || typeof htmx === 'undefined') return;
    // SNOW-879: cached rows paint now, routes:list still gets the last
    // word a round trip later. `cached` is passed only for an OPEN —
    // a re-read that follows a mutation must not flash the pre-mutation
    // list back up. See static/js/panel_rows_cache.js.
    if (window.pwaPanelRows) {
      window.pwaPanelRows.load('routes', LIST_URL, rows, { cached: fromCache });
      return;
    }
    htmx.ajax('GET', LIST_URL, { target: rows, swap: 'innerHTML' });
  }

  /** Read the open list again, from wherever this reader's routes are.
   *
   * @returns {void}
   */
  function readAgain() {
    if (HAS_ACCOUNT || sharePending) loadRows();
    paintDevice().catch(function () {});
  }

  /** Announce that the set of routes has changed, whoever changed it.
   *
   * `snowdesk:routes-changed` is the one signal for "the server's idea of
   * this user's routes has moved": map.js refetches the layer off it, and
   * the listener below re-reads this panel's rows. Every writer in this
   * module goes through here rather than dispatching by hand, so the two
   * halves of the response can never drift apart.
   *
   * SNOW-910: an UPLOAD says so, because it is the one write that lands a
   * route the server has not finished describing. In production terrain
   * sampling is a queued task, so the record the map reads a moment later
   * carries no `slope` and the line is drawn flat; map.js re-reads the
   * feed once, later, on this detail alone.
   *
   * `claimed` says the same thing about the other write that PUTS A ROUTE
   * ON THE SERVER: a claim copies the sharer's record, but inherits null
   * when it beats the sharer's own sampling task, and `claim_route_share`
   * then samples the copy (SNOW-910). A rename and a delete raise the
   * event with nothing attached — neither can produce a route that is
   * about to gain a record.
   *
   * @param {{uploaded?: boolean, claimed?: boolean}} [detail] What changed,
   *   when the map needs to know more than "something did".
   * @returns {void}
   */
  function announceRoutesChanged(detail) {
    document.dispatchEvent(
      new CustomEvent('snowdesk:routes-changed', { detail: detail || null }),
    );
  }

  /** Announce that the reader's trips have changed (SNOW-1731).
   *
   * A timed upload or a claimed timed track is saved as a TRIP, and Add to
   * gives a plan the upload's recording and takes the upload's own trip
   * away: either way a line under Planned or Recorded came, went or
   * changed kind. map.js reads every trip's line again off
   * `snowdesk:trips-changed`, and the list below re-reads its rows, as
   * static/js/trips_panel.js's own announcement has them do.
   *
   * @returns {void}
   */
  function announceTripsChanged() {
    document.dispatchEvent(new CustomEvent('snowdesk:trips-changed'));
  }

  // The panel LISTENS to that signal as well as raising it, because it is
  // not the only thing that can change a route. Rail one's own Save
  // (static/js/map.js's buildRouteClaimCta) claims through a plain fetch —
  // no HTMX request, so none of the mark-pair watchers below ever see it —
  // and a panel left open behind the popup went on listing the route as
  // pending, with a Save that would 404, until it was closed and reopened.
  //
  // Only while the panel is OPEN. Closing the sheet hides it without
  // emptying it (static/js/map_sheet.js's close), so the rows container is
  // still there to be found — and a shut panel re-clones its body from the
  // template on the next open anyway, which re-reads the list. Fetching for
  // a surface nobody is looking at would be a request per change for
  // nothing.
  document.addEventListener('snowdesk:routes-changed', function () {
    if (!controller.isOpen()) return;
    readAgain();
  });

  // SNOW-1731: the list holds every trip's line too, under Planned and
  // Recorded, so a trip renamed, deleted or given a recording
  // (static/js/trips_panel.js) re-reads it on the same terms. A GPX
  // uploaded into a trip is announced by trips:upload's own
  // `HX-Trigger: trip-line-changed`, and nothing else.
  ['snowdesk:trips-changed', 'trip-line-changed'].forEach(function (name) {
    document.addEventListener(name, function () {
      if (!controller.isOpen()) return;
      readAgain();
    });
  });

  // SNOW-1520: the roundel binds no click of its own. It is the Saved
  // rail's Routes, and static/js/saved_panel.js owns its tap (openAt, or a
  // close on the inverted roundel), opening this sheet through
  // window.pwaRoutesSheet below.
  /** Open the sheet on its list — what Saved › Routes opens.
   * @returns {void}
   */
  function openSheet() {
    controller.open();
    showListPanel();
  }

  // SNOW-803: the sheet-level bridge, read by static/js/map.js to honour a
  // ``/?panel=routes`` arrival — what /account/routes/ redirects to now.
  // ``open`` is the roundel's own open path, so it goes through
  // MapSheet.attach's registration with window.pwaMapOverlays. Frozen,
  // like every other window.pwa* bridge.
  // ``upload`` (SNOW-1753) is the phone Routes panel's Upload GPX: the same
  // picker and the same card, which opens this sheet when it is shut.
  window.pwaRoutesSheet = Object.freeze({
    open: openSheet,
    close: closeSheet,
    isOpen: controller.isOpen,
    upload: openPicker,
  });

  // ---------------------------------------------------------------------------
  // Delegated sheet clicks — the rename pencil and the add CTA.
  //
  // NOTHING here calls stopPropagation, unlike favourites.js's own version.
  // That module needs it because its add CTA REPLACES the sheet's body with
  // the create form, which detaches the clicked button before MapSheet's
  // document-level click-outside handler asks whether the click was inside
  // the sheet — so the sheet would dismiss itself the instant the form
  // appeared. Neither handler here replaces the body: the pencil reveals an
  // editor already in the row, and the add CTA opens a native file picker.
  // The clicked element is still inside the sheet when that handler runs,
  // so the default behaviour is already correct and hiding the click from
  // every other document-level listener would buy nothing.
  // ---------------------------------------------------------------------------

  sheet.addEventListener('click', function (event) {
    const target = /** @type {HTMLElement} */ (event.target);
    if (!target || !target.closest) return;
    if (handlePendingClick(event)) return;
    if (handleDeviceRemove(event)) return;
    // SNOW-1741: Edit recording on a row or an upload card.
    if (window.pwaRecordingEdit && window.pwaRecordingEdit.handleToolClick(event, closeSheet)) return;
    if (handleFocusClick(event)) return;
    if (handleShareClick(event)) return;
    if (handleRenameClick(event)) return;
    const keep = target.closest('[data-route-keep-pending]');
    if (keep) {
      keepPending(keep);
      return;
    }
    if (target.closest('[data-panel-add]')) openPicker();
  });

  /** Ask for a GPX file, which `upload` then sends.
   *
   * @returns {void}
   */
  function openPicker() {
    if (!uploadInput) return;
    // Refuse before the picker rather than after the choice: making
    // somebody find a file, then telling them it cannot be sent, wastes
    // the one action they took. See the header's note on online-only.
    if (!networkInUse()) {
      showToast(STRINGS['upload-offline']);
      return;
    }
    uploadInput.click();
  }

  // SNOW-830: the Remove confirm is NOT here. It is `hx-confirm` on the
  // form itself (routes/partials/_route_row_menu_items.html), which htmx
  // owns. A delegated `submit` on the sheet cannot cancel it: htmx binds
  // to the FORM, a descendant, so its handler runs first in bubble phase
  // and the request is away before preventDefault() is reached. See that
  // template's own note for the full account.

  // The panel's "Show on the map" switch is wired by
  // static/js/map_panel_overlay_switch.js, bound to the layers menu's Routes
  // row — so it inherits that row's sign-in hand-off for an anonymous
  // visitor rather than ticking a box over an empty layer.

  /** Handle a click on a row's name, which frames that route on the map.
   *
   * Hugo: "clicking on the name of an item should zoom in to it." The row
   * carries its own bbox (routes/partials/_route.html), so the whole
   * behaviour — switch the overlay on, close this panel, fit the viewport —
   * is window.pwaRowFocus's, shared unchanged with the favourites and
   * field-observation panels. What is left here is the two things only this
   * module holds: which overlay bridge is ours, and how this sheet closes.
   *
   * Tested first in the delegated handler above, before the rename test:
   * the two are different elements (the name, the pencil) and cannot both
   * match, so the order is only about reading — the name is the row's
   * primary control, so it is the first thing the handler asks about.
   *
   * @param {MouseEvent} event
   * @returns {boolean} Whether this click was a focus, so the caller stops
   *   rather than also testing rename and the add CTA.
   */
  function handleFocusClick(event) {
    if (handleLineOpen(event)) return true;
    if (!window.pwaRowFocus) return false;
    return window.pwaRowFocus.handleClick(event, {
      overlay: window.pwaRoutesOverlay,
      close: closeSheet,
    });
  }

  /** Open the pressed row's line in its sheet (SNOW-1731).
   *
   * Every row in this list is a line on the map, and a press now opens its
   * sheet as well as framing it, as a tap on the line does. A trip's row
   * (`data-trip-open`) opens the trip through window.pwaTripOpener; a
   * route's (`data-route-open`, its uuid or a pending row's token) through
   * window.pwaRouteOpener, framed. This sheet closes first, as
   * window.pwaRowFocus does it.
   *
   * SNOW-1742: a Planned trip's row leaves the day where it is and
   * switches Routes on, which draws it; a Recorded day's row
   * (`data-trip-kind="recorded"`) moves the date row to its day, where
   * Your recordings draws it, and leaves the Routes switch as it is, its
   * offline fallback included: that moves the day from the trip lines the
   * map holds (`pwaTripOpener.revealRecordedDay`) before it frames.
   *
   * A route the map does not hold yet (the overlay still loading) falls
   * through to pwaRowFocus, which frames it, as a press did before; so
   * does a trip whose line cannot be read for its sheet (offline).
   *
   * @param {MouseEvent} event
   * @returns {boolean} Whether the press was taken here.
   */
  function handleLineOpen(event) {
    const target = /** @type {HTMLElement} */ (event.target);
    const label = target && target.closest ? target.closest('[data-row-label]') : null;
    if (!label) return false;
    const overlay = window.pwaRoutesOverlay;
    const tripUuid = label.getAttribute('data-trip-open');
    if (tripUuid && window.pwaTripOpener) {
      const recorded = label.getAttribute('data-trip-kind') === 'recorded';
      // A recorded day is Your recordings', not Routes'.
      const rowOverlay = recorded ? null : overlay;
      if (rowOverlay && !rowOverlay.isEnabled() && rowOverlay.show) rowOverlay.show();
      closeSheet();
      // A trip whose route.geojson cannot be read (offline, and not held)
      // opens no sheet; the row then frames its line, as a press did
      // before, rather than closing Saved on nothing.
      const focus = window.pwaRowFocus;
      const coordinates = focus && focus.parse
        ? focus.parse(label.getAttribute('data-row-focus'))
        : null;
      const frameLine = function () {
        if (focus && coordinates) focus.reveal({ overlay: rowOverlay, coordinates: coordinates });
      };
      // SNOW-1742: a recording draws on its own day alone, so its row
      // moves the date row there first, from the lines the map holds.
      const opener = window.pwaTripOpener;
      const frameRow = function () {
        if (!recorded || !opener.revealRecordedDay) {
          frameLine();
          return;
        }
        Promise.resolve(opener.revealRecordedDay(tripUuid))
          .catch(function () { return false; })
          .then(frameLine);
      };
      Promise.resolve(window.pwaTripOpener.open(tripUuid, { moveDate: recorded }))
        .then(function (drawn) {
          if (!drawn) frameRow();
        })
        .catch(frameRow);
      return true;
    }
    const routeId = label.getAttribute('data-route-open');
    if (!routeId || !window.pwaRouteOpener || !window.pwaRouteOpener.open) return false;
    if (overlay && !overlay.isEnabled() && overlay.show) overlay.show();
    // Closed first, so the frame measures the route's sheet, not this one.
    closeSheet();
    return window.pwaRouteOpener.open(routeId, { frame: true });
  }

  /** Handle a click on a row's Share line (SNOW-764; SNOW-1733).
   *
   * Two steps, both window.pwaShare's: ask for the line's one permanent
   * link, then hand it to the platform, titled with the row's name. Neither
   * is written here, because the bulletin page's share button does exactly
   * the same two things and one of them (the native sheet's three
   * outcomes) is fiddly enough that a second copy would drift — see
   * static/js/share.js.
   *
   * The endpoint rides on the button (`data-line-share-url`): lines:
   * route_share on an owned route's menu, lines:trip_share on a trip's
   * line's bare icon. So this delegated handler needs no closure over the
   * rendered row, and survives the sheet body being re-cloned on every
   * open, as the rename pencil's `data-route-rename` does.
   *
   * ONLINE-ONLY, like every other action on this panel: the link is asked
   * for by a POST. It is refused with the generic share failure rather than
   * the offline upload line — "you need to be online to upload a route"
   * would be a wrong description of what just failed.
   *
   * Only the CLIPBOARD outcome says anything. A share sheet that opened is
   * on screen and needs no announcement; a user who cancelled it declined,
   * and telling them a link was copied would contradict them.
   *
   * @param {MouseEvent} event
   * @returns {boolean} Whether this click was a share, so the caller stops
   *   rather than also testing rename and the add CTA.
   */
  function handleShareClick(event) {
    const target = /** @type {HTMLElement} */ (event.target);
    const control = target.closest('[data-line-share-url]');
    if (!control) return false;
    if (!window.pwaShare) return true;

    const endpoint = control.getAttribute('data-line-share-url');
    if (!endpoint) return true;
    const title = control.getAttribute('data-share-title') || undefined;

    window.pwaShare
      .createShare(endpoint, getCsrfToken())
      .then(function (url) {
        window.pwaTelemetry?.emit('map.route.shared', {});
        // The link is live now. The map caches each line's feature, and
        // its sheet reads `line_shared` off it to show Stop sharing, so
        // the feed that holds this line is read again: a trip's line
        // lives in the trips feed, a route in the routes feed.
        if (control.getAttribute('data-line-kind') === 'trip') announceTripsChanged();
        else announceRoutesChanged();
        return window.pwaShare.shareOrCopy(url, title);
      })
      .then(function (outcome) {
        if (outcome === 'copied') showToast(STRINGS['share-copied']);
        else if (outcome === 'failed') showToast(STRINGS['share-failed']);
      })
      .catch(function () {
        showToast(STRINGS['share-failed']);
      });

    return true;
  }

  /** Handle a click that starts a row's inline rename.
   *
   * The row's pencil opens the editor already sitting hidden in the row's
   * own markup; window.pwaInlineRename owns the focus/keyboard/blur state
   * machine — shared unchanged with the favourites and downloads panels —
   * and calls back exactly once, with a name worth writing. Escape, an
   * unchanged name and an emptied field never reach here.
   *
   * Online-only, matching every other panel's rename.
   *
   * SNOW-711: the POST itself is window.pwaRowRenameCommit's, shared with
   * the favourites panel and the account page. What is left here is this
   * panel's own share — which hook carries the uuid, where the CSRF token
   * lives, and what to do once the write lands.
   *
   * @param {MouseEvent} event
   * @returns {boolean} Whether this click was a rename, so the caller stops
   *   rather than also testing the add CTA.
   */
  function handleRenameClick(event) {
    if (!window.pwaRowRenameCommit) return false;
    return window.pwaRowRenameCommit.handleClick(event, {
      uuidAttribute: 'data-route-rename',
      urlTemplate: RENAME_URL_TEMPLATE,
      csrfToken: getCsrfToken,
      onCommitted: function () {
        // Re-read the list rather than swap the response in: route_rename
        // answers with routes/partials/_route.html — the row the DEFAULT
        // variant renders, and after SNOW-711 the shared UGC row too, but
        // rendered for a surface that swaps it into itself. This panel
        // clones its own body on every open, so re-reading is both the
        // cheaper move and the one that cannot leave two sources of truth
        // about what the list holds. That endpoint is left exactly as
        // SNOW-685 shipped it: teaching it a ``?variant=`` parameter would
        // buy one avoided refetch and put a second surface's concern into
        // a create/rename endpoint.
        // SNOW-1761: the map draws a guest's route from the row just
        // renamed, so it is told; the listener above reads the list again.
        if (window.pwaSavedRoutes?.onDevice()) announceRoutesChanged();
        else loadRows();
      },
      onFailed: function () {
        showToast(STRINGS['rename-failed']);
      },
    });
  }

  // ---------------------------------------------------------------------------
  // Upload — a multipart POST straight to routes:create. Online-only; see
  // the header for why this is not routed through window.pwaMutationQueue.
  // ---------------------------------------------------------------------------

  /** The message for an upload the server refused.
   *
   * One line per outcome route_create distinguishes, because "it didn't
   * work" is not actionable and each of these has a different next step:
   * pick a different file, delete a route, or wait and retry. The statuses
   * are that view's own contract — 400 unparseable, 409 at the per-user
   * cap, 413 over ROUTE_UPLOAD_MAX_BYTES — and 403/429/5xx all fall to the
   * generic "try again", which is the correct advice for each.
   *
   * @param {number} status An HTTP status code.
   * @returns {string} A user-facing, translated line.
   */
  function uploadFailureMessage(status) {
    if (status === 400) return STRINGS['upload-invalid'];
    if (status === 409) return STRINGS['upload-limit'];
    if (status === 413) return STRINGS['upload-too-large'];
    return STRINGS['upload-failed'];
  }

  /** Read the new route's bounding box out of route_create's response.
   *
   * The response is one rendered row (routes/partials/_route.html), and
   * since SNOW-886 the view renders it with `map_focus=True`, so the name
   * control carries `data-row-focus` — four comma-separated ordinates in
   * [west, south, east, north] order, written through the `focus_target`
   * tag so a decimal comma can never reach the attribute under a
   * non-English locale.
   *
   * Parsed with DOMParser rather than a regular expression: the row is
   * HTML we are about to read one attribute from, and a parser cannot be
   * fooled by the same four numbers appearing in a route's NAME. Nothing
   * from this document is inserted into the page — `upload()` clones a
   * local <template> instead — so this is a read, not a swap.
   *
   * The numbers themselves go through window.pwaRowFocus.parse, which is
   * the one place that decides what a valid pair or quad is (an empty
   * ordinate is not zero, a partial box frames nothing). A route with no
   * geometry, an older response, or a row_focus module that has not loaded
   * all resolve to null, and the caller carries on without a camera move.
   *
   * @param {string} html route_create's response body.
   * @returns {?number[]} Four ordinates, or null when there are not four.
   */
  function uploadedBounds(html) {
    if (!html || !window.pwaRowFocus?.parse) return null;
    let row = null;
    try {
      const parsed = new DOMParser().parseFromString(html, 'text/html');
      row = parsed.querySelector('[data-row-focus]');
    } catch (err) {
      return null;
    }
    if (!row) return null;
    return window.pwaRowFocus.parse(row.getAttribute('data-row-focus'));
  }

  /** Whether route_create's answer is a tour rather than a route (SNOW-1562).
   *
   * A GPX with times becomes a tour, and route_create answers
   * trips/partials/_tour_uploaded.html, whose wrapper carries
   * `data-upload-tour`. Parsed as uploadedBounds parses, and never swapped in.
   *
   * @param {string} html route_create's response body.
   * @returns {boolean}
   */
  function uploadedTour(html) {
    if (!html) return false;
    try {
      const parsed = new DOMParser().parseFromString(html, 'text/html');
      return !!parsed.querySelector('[data-upload-tour]');
    } catch (err) {
      return false;
    }
  }

  /** Read the import line off route_create's row, or '' when there is none.
   *
   * SNOW-996: when the file held more than one track the row carries one
   * `[data-row-notice]` line ("Imported the first of 3 tracks"). The row
   * itself is never swapped in, so this is the only way the line reaches
   * the user: the confirmation card repeats it. The text is the server's,
   * already translated.
   *
   * @param {string} html route_create's response body.
   * @returns {string} The line's text, trimmed, or ''.
   */
  function uploadedNotice(html) {
    if (!html) return '';
    try {
      const parsed = new DOMParser().parseFromString(html, 'text/html');
      const notice = parsed.querySelector('[data-row-notice]');
      return notice ? notice.textContent.trim() : '';
    } catch (err) {
      return '';
    }
  }

  /** Parse a server answer into a document, or null (SNOW-1568).
   *
   * @param {string} html A fragment the server rendered.
   * @returns {?Document}
   */
  function parseAnswer(html) {
    if (!html) return null;
    try {
      return new DOMParser().parseFromString(html, 'text/html');
    } catch (err) {
      return null;
    }
  }

  /** Copy a parsed element's children into this page, for a slot.
   *
   * The answer is the server's own rendered partial, already escaped and
   * translated, so its nodes are imported as they are.
   *
   * @param {Element} from The parsed element.
   * @returns {Node[]}
   */
  function importChildren(from) {
    return Array.from(from.childNodes).map(function (node) {
      return document.importNode(node, true);
    });
  }

  /** Show a trip's card in the panel body, filled from an answer (SNOW-1568).
   *
   * The card is cloned from `templateId`, then the answer's one line goes
   * into `[data-route-tour-notice]` (when the card has it) and its
   * `[data-tour-actions]` into `[data-tour-actions-slot]`.
   *
   * @param {string} html The answer: _tour_uploaded.html.
   * @param {string} templateId The card's <template> id.
   * @returns {boolean} Whether a card was shown.
   */
  function showTourCard(html, templateId) {
    const template = document.getElementById(templateId);
    if (!(template instanceof HTMLTemplateElement)) return false;
    sheet.replaceChildren();
    sheet.appendChild(template.content.cloneNode(true));
    const parsed = parseAnswer(html);
    if (!parsed) return true;
    const notice = parsed.querySelector('[data-row-notice]');
    const noticeSlot = sheet.querySelector('[data-route-tour-notice]');
    if (notice && noticeSlot) noticeSlot.textContent = notice.textContent.trim();
    const actions = parsed.querySelector('[data-tour-actions]');
    const slot = sheet.querySelector('[data-tour-actions-slot]');
    if (actions && slot) slot.replaceChildren(...importChildren(actions));
    // SNOW-1734: the trip's name, editable. After Add to the answer is the
    // joined trip's, so the field names that trip.
    const tour = parsed.querySelector('[data-upload-tour]');
    bindCardName(
      tour ? tour.getAttribute('data-upload-tour') || '' : '',
      answerLabel(parsed),
      TRIP_RENAME_URL_TEMPLATE,
      announceTripsChanged,
    );
    return true;
  }

  /** Show the route card's Edit recording (SNOW-1741).
   *
   * It carries the new route's uuid (`data-open-route`), which
   * window.pwaRecordingEdit.handleToolClick reads on a press. Hidden with
   * no uuid to address.
   *
   * @param {string} uuid The new route's uuid, or ''.
   * @returns {void}
   */
  function showCardTools(uuid) {
    const tools = sheet.querySelector('[data-route-confirmation-tools]');
    if (!(tools instanceof HTMLElement)) return;
    tools.querySelectorAll('[data-open-tool]').forEach(function (control) {
      control.setAttribute('data-open-route', uuid);
    });
    tools.hidden = !uuid;
  }

  /** The name an answer's row shows, as the row's own editor would start.
   *
   * `data-rename-value` wins when the row carries it, as in
   * static/js/inline_rename.js; otherwise the label's text.
   *
   * @param {?Document} parsed The parsed answer.
   * @returns {string}
   */
  function answerLabel(parsed) {
    const label = parsed ? parsed.querySelector('[data-row-label]') : null;
    if (!(label instanceof HTMLElement)) return '';
    return (label.dataset.renameValue ?? label.textContent ?? '').trim();
  }

  /** Fill and wire the card's name field (SNOW-1734).
   *
   * The field (includes/_card_name_field.html) sits under the card's
   * "…saved!" title. It starts from the name the server gave the new route
   * or trip, and commits on Enter or blur through
   * window.pwaRowRenameCommit.commit, with keepalive, so a blur that is the
   * tap on "Open trip" still lands. Escape puts the last saved name back
   * and keeps the sheet open; an empty or unchanged value writes nothing.
   * A save announces the change so the list and the map read it again; a
   * refusal puts the old name back and shows the panel's rename toast.
   *
   * Each card is a fresh clone, so its listeners go with it. With no uuid
   * or no URL to post to there is nothing to rename, and the field hides.
   *
   * @param {string} uuid The new route's or trip's uuid.
   * @param {string} name Its name as the server rendered it.
   * @param {string|undefined} urlTemplate The `__UUID__`-templated rename URL.
   * @param {function(): void} announce What to say once the name is saved.
   * @returns {void}
   */
  function bindCardName(uuid, name, urlTemplate, announce) {
    const input = sheet.querySelector('[data-card-name-input]');
    if (!(input instanceof HTMLInputElement)) return;
    if (!uuid || !urlTemplate || !window.pwaRowRenameCommit) {
      input.hidden = true;
      return;
    }
    let saved = name;
    let inFlight = false;
    let queued = false;
    input.value = name;

    /** Write the field's value, when it is a new name worth writing.
     *
     * One save at a time: a name typed while a save is in flight waits for
     * it to settle, so an older request can never land after a newer one.
     */
    function commitName() {
      if (inFlight) {
        queued = true;
        return;
      }
      const value = input.value.trim();
      if (!value || value === saved) {
        input.value = saved;
        return;
      }
      const previous = saved;
      saved = value;
      inFlight = true;
      /** Release the lock and send any name typed meanwhile. */
      function settle() {
        inFlight = false;
        if (queued) {
          queued = false;
          commitName();
        }
      }
      window.pwaRowRenameCommit.commit(uuid, value, {
        urlTemplate: urlTemplate,
        csrfToken: getCsrfToken,
        onCommitted: function () {
          announce();
          settle();
        },
        onFailed: function () {
          saved = previous;
          if (!queued) input.value = previous;
          showToast(STRINGS['rename-failed']);
          settle();
        },
      });
    }

    input.addEventListener('keydown', function (event) {
      if (event.key === 'Enter') {
        event.preventDefault();
        commitName();
        return;
      }
      if (event.key === 'Escape') {
        // The sheet closes on Escape (static/js/map_sheet.js, on the
        // document); here Escape means "never mind the name" only.
        event.preventDefault();
        event.stopPropagation();
        input.value = saved;
      }
    });
    input.addEventListener('blur', commitName);
  }

  /** Open this sheet for a card, when the upload was asked for elsewhere.
   *
   * The phone's Routes panel uploads with this sheet shut (SNOW-1753), and
   * the card replaces that panel at the height it had.
   *
   * @returns {void}
   */
  function openForCard() {
    if (controller.isOpen()) return;
    window.MapSheet.handOff?.();
    controller.open();
  }

  /** Whether the phone's bar by subject is drawn, whose Routes panel has
   * the switches the cards name (SNOW-1753).
   *
   * @returns {boolean}
   */
  function hasRoutesPanel() {
    return !!window.pwaPhoneTabsCore?.inGate();
  }

  /** Say on the open card which switch draws the new line.
   *
   * @param {string} text
   * @returns {void}
   */
  function sayUnderSwitch(text) {
    const line = /** @type {HTMLElement|null} */ (sheet.querySelector('[data-card-switch-line]'));
    if (!line) return;
    line.textContent = text;
    line.hidden = false;
  }

  /** Show a new recording's line, and say where it is (SNOW-1753).
   *
   * Your recordings draws the date row's day only, so the row moves to the
   * trip's day; it stays there, as it does when a recorded day is opened
   * from Saved. Elsewhere than the phone's bar nothing moves.
   *
   * @param {string} html The answer: _tour_uploaded.html.
   * @returns {void}
   */
  function revealTrip(html) {
    const day = parseAnswer(html)?.querySelector('[data-upload-tour]')?.getAttribute('data-upload-date');
    if (!day || !hasRoutesPanel()) return;
    window.pwaYourSeasonLayer?.show();
    document.dispatchEvent(new CustomEvent('snowdesk:scrub-to', { detail: { date: day } }));
    window.pwaRowFocus?.reveal({ overlay: null, coordinates: uploadedBounds(html) });
    sayUnderSwitch(
      interpolate(STRINGS['under-season'], { day: formatDateWeekday(day, readTodayDateParam()) }),
    );
  }

  /** Post one of the trip card's actions and show its answer (SNOW-1568).
   *
   * Add to answers the joined trip's card, shown whole. Any refusal is a
   * toast.
   *
   * @param {HTMLFormElement} form The action's form.
   * @returns {void}
   */
  function postTourAction(form) {
    if (!networkInUse()) {
      showToast(STRINGS['tour-action-failed']);
      return;
    }
    const button = form.querySelector('button');
    if (button) button.disabled = true;
    fetch(form.action, {
      method: 'POST',
      headers: {
        // The endpoint is @require_htmx; this is a plain fetch.
        'HX-Request': 'true',
        'X-CSRFToken': getCsrfToken(),
      },
      body: new FormData(form),
    })
      .then(function (resp) {
        return resp.text().then(function (body) {
          return { ok: resp.ok, status: resp.status, body: body };
        });
      })
      .then(function (answer) {
        if (answer.ok && uploadedTour(answer.body)) {
          showTourCard(answer.body, 'route-tour-confirmation-template');
          // Add to deleted the upload's trip and moved any route once saved
          // from it onto the joined trip, so a cached "Skied on" would open
          // a trip that is gone; the routes feed is read again.
          announceRoutesChanged({});
          // SNOW-1731: and the plan it joined is Recorded now, the upload's
          // own line gone, so the trips' lines are read again too.
          announceTripsChanged();
          revealTrip(answer.body);
          return;
        }
        if (button) button.disabled = false;
        showToast(STRINGS['tour-action-failed']);
      })
      .catch(function () {
        if (button) button.disabled = false;
        showToast(STRINGS['tour-action-failed']);
      });
  }

  sheet.addEventListener('submit', function (event) {
    const target = /** @type {Element|null} */ (event.target);
    const form = target && target.closest ? target.closest('form[data-tour-action-form]') : null;
    if (!(form instanceof HTMLFormElement)) return;
    event.preventDefault();
    postTourAction(form);
  });

  /** Count an upload that landed.
   *
   * SNOW-1230: with whether it followed the example route's walkthrough on
   * this device — the welcome card's measure.
   *
   * @returns {void}
   */
  function countUpload() {
    let afterExample = false;
    try {
      afterExample = localStorage.getItem('snowdesk.example.walked') === 'yes';
    } catch (_) {
      // Private mode: nothing was recorded.
    }
    window.pwaTelemetry?.emit('map.route.created', afterExample ? { after_example: true } : {});
  }

  /** Show a route just uploaded: its card, then its line on the map.
   *
   * The card replaces the panel body — the user's answer to "did that work".
   * Cloned rather than fetched, the same shape favourites.js and report.js
   * use for their own creates.
   *
   * @param {{id: string, name: string, notice: string, bounds: ?number[],
   *   editable: boolean}} route `notice`: which track of a multi-track file
   *   was imported (SNOW-996), or what a guest's file becomes. `editable`:
   *   whether Edit recording is offered.
   * @param {?{uploaded: boolean}} detail The announcement's.
   * @returns {void}
   */
  function showNewRoute(route, detail) {
    const template = document.getElementById('route-confirmation-template');
    if (template) {
      sheet.replaceChildren();
      sheet.appendChild(template.content.cloneNode(true));
      const slot = sheet.querySelector('[data-route-confirmation-notice]');
      if (route.notice && slot) {
        slot.textContent = route.notice;
        slot.hidden = false;
      }
      if (hasRoutesPanel()) sayUnderSwitch(STRINGS['under-routes']);
      showCardTools(route.editable ? route.id : '');
      bindCardName(route.id, route.name, RENAME_URL_TEMPLATE, function () {
        announceRoutesChanged({});
      });
    }

    // The map draws the same routes this panel lists, and an upload that
    // only reached the list is the defect this announcement exists for: the
    // overlay's source is already installed for anybody who has the layer
    // switched on, so nothing else would ever put the new line on the map.
    // map.js owns what it costs, and this module's own listener re-reads the
    // rows.
    //
    // BEFORE the reveal, not after: the reveal may switch the layer on for
    // somebody who had it off, and the layer wants the new route in its
    // source by the time it draws.
    announceRoutesChanged(detail);

    // SNOW-886: switch the routes layer on if the user has it off, then fit
    // the camera to the track. Same two steps, same order, as pressing an
    // existing row's name — an upload landing on a map with the routes layer
    // hidden shows nothing, which reads as an upload that failed. No close:
    // the card above is this panel's answer and owns its own Close.
    window.pwaRowFocus?.reveal({
      overlay: window.pwaRoutesOverlay,
      coordinates: route.bounds,
    });
  }

  /** Keep a guest's chosen file on their device, and show it (SNOW-1762).
   *
   * The server reads the file, refusing what an account's upload refuses;
   * device_routes.js keeps the answer.
   *
   * @param {File} file The user's chosen .gpx file.
   * @returns {Promise<void>}
   */
  async function keepFile(file) {
    let saved = null;
    try {
      saved = await window.pwaSavedRoutes.saveFile(file);
    } catch (_err) {
      // No answer, or the device refused the write.
    }
    if (!saved || !saved.row) {
      const full = !!saved && saved.status === 'full';
      showToast(full ? STRINGS['upload-limit'] : uploadFailureMessage(saved ? saved.http : 0));
      return;
    }
    countUpload();
    openForCard();
    const row = saved.row;
    showNewRoute(
      {
        id: row.id,
        name: row.name,
        notice: saved.notice,
        bounds: row.feature.properties.bounds || null,
        editable: false,
      },
      null,
    );
  }

  /** Keep the GPX Explorer's route on a guest's device (SNOW-1762).
   *
   * @param {Element} control The row's Save, off while this runs.
   * @returns {Promise<void>}
   */
  async function keepPending(control) {
    const button = control.querySelector('button');
    if (button) button.disabled = true;
    let saved = null;
    try {
      saved = await window.pwaSavedRoutes.savePending();
    } catch (_err) {
      // As above.
    }
    if (saved && saved.row) return;
    if (button) button.disabled = false;
    showToast(STRINGS[saved && saved.status === 'full' ? 'upload-limit' : 'upload-failed']);
  }

  /** POST one chosen file to routes:create, then show what was created.
   *
   * The response row is still not SWAPPED in — the authoritative list is
   * refetched instead of patching in what we think was just created, the
   * same reason rename re-reads rather than swaps. What SNOW-886 stopped
   * discarding is the one fact only this response carries: the new route's
   * bounding box, stamped on the row as `data-row-focus` now that
   * route_create renders with `map_focus=True`. Reading it out of the text
   * we already have beats waiting on the list re-read and then guessing
   * which of its rows is the new one.
   *
   * Then, in order: the confirmation card, the announcement, the reveal.
   * The upload used to render NOTHING — the row landed in a list behind
   * the panel body and the line appeared on the map only for a user who
   * had the layer on, so a successful upload looked exactly like a silent
   * failure. Every step degrades on its own: no bbox still gives the card
   * and the overlay, no template still announces and reveals.
   *
   * No Content-Type header: passing FormData to fetch lets the browser set
   * `multipart/form-data` WITH its generated boundary. Setting the header
   * by hand omits the boundary and the server cannot parse the body.
   *
   * @param {File} file The user's chosen .gpx file.
   * @returns {void}
   */
  function upload(file) {
    if (!networkInUse()) {
      showToast(STRINGS['upload-offline']);
      return;
    }
    if (window.pwaSavedRoutes?.onDevice()) {
      keepFile(file);
      return;
    }
    if (!HAS_ACCOUNT || !CREATE_URL) return;

    const body = new FormData();
    body.append('file', file);

    fetch(CREATE_URL, {
      method: 'POST',
      headers: {
        // route_create is @require_htmx; this is a plain fetch. CSRF rides
        // in the header plus the same-origin session cookie (fetch defaults
        // to credentials: 'same-origin').
        'HX-Request': 'true',
        'X-CSRFToken': getCsrfToken(),
      },
      body: body,
    })
      .then(function (resp) {
        if (!resp.ok) {
          showToast(uploadFailureMessage(resp.status));
          return null;
        }
        countUpload();
        return resp.text();
      })
      // THE CATCH SITS HERE, between the two steps, and not at the end of
      // the chain (SNOW-886). It covers the request and reading the reply,
      // which are the two things that can fail in a way the user needs
      // telling about — and nothing after them. A trailing catch would also
      // swallow a throw from the confirmation step below and answer a
      // SUCCESSFUL upload with "that route couldn't be uploaded", which is
      // the one thing worse than showing nothing: the route is on the
      // server and the panel says it is not.
      .catch(function () {
        showToast(STRINGS['upload-failed']);
        return null;
      })
      .then(function (html) {
        // Either failure branch above — a refusal, or a request that never
        // arrived — has already toasted and returned nothing.
        if (html === null || html === undefined) return;

        // SNOW-1562/1568: a file with times became a trip, under Trips. Its
        // card says so and carries its actions. SNOW-1731: the trip's line
        // is a Recorded line on the map, so the trips are announced and
        // map.js reads their lines again; the routes feed has nothing new,
        // so there is no routes announcement. SNOW-1753: on the phone's bar
        // it is revealed on its own day.
        openForCard();
        if (uploadedTour(html)) {
          showTourCard(html, 'route-tour-confirmation-template');
          announceTripsChanged();
          revealTrip(html);
          return;
        }

        // SNOW-1734: the name's address is its row's rename hook (the uuid).
        const parsed = parseAnswer(html);
        const pencil = parsed ? parsed.querySelector('[data-route-rename]') : null;
        const uuid = pencil ? pencil.getAttribute('data-route-rename') || '' : '';
        // `uploaded`: the server is still to sample it (SNOW-910).
        showNewRoute(
          {
            id: uuid,
            name: answerLabel(parsed),
            notice: uploadedNotice(html),
            bounds: uploadedBounds(html),
            editable: true,
          },
          { uploaded: true },
        );
      })
      // The confirmation step's own catch, and it says NOTHING on purpose.
      // Everything above it is presentation for an upload that has already
      // landed: the route is on the server, and a toast reading "that route
      // couldn't be uploaded" would send the user back to re-upload a file
      // they already have saved. Swallowing keeps a broken card from
      // becoming a wrong sentence — and from becoming an unhandled
      // rejection, which is the other thing a chain with no tail does. The
      // same defensively-non-fatal idiom favourites.js uses for its enqueue.
      .catch(function () {});
  }

  if (uploadInput) {
    uploadInput.addEventListener('change', function () {
      const file = uploadInput.files && uploadInput.files[0];
      // Clear the input BEFORE uploading, not after: it is a persistent
      // element, and a `change` event only fires when the value actually
      // changes — so re-picking the SAME file after a failed upload would
      // be a no-op with a stale value still sitting there. `file` is
      // already captured, so clearing first costs nothing.
      uploadInput.value = '';
      if (file) upload(file);
    });
  }

  // The list is fetched, and this panel opens offline. Say so, rather than
  // leaving the loading line up forever — and never fall through to
  // routes:list's own empty state, which would tell the user they have no
  // routes when the request merely failed. Both htmx failure events are
  // covered: responseError is a non-2xx reply, sendError is no reply at all
  // (the offline case).
  //
  // SNOW-950: ask the cache FIRST, and draw that failure line only on a
  // miss. The routes were readable offline as lines on the map beside this
  // panel the whole time (SNOW-687 caches the routes GeoJSON) — it was the
  // user's own list, the one surface that names them, that went away with
  // the signal.
  //
  // Nothing is drawn synchronously before the cache answers, so there is no
  // failure line flashing up and being replaced a moment later.
  for (const name of ['htmx:responseError', 'htmx:sendError']) {
    document.addEventListener(name, function (event) {
      const rows = sheet.querySelector('[data-routes-rows]');
      if (!rows || !event.detail || event.detail.target !== rows) return;
      if (sharePending && event.detail.xhr?.status === 403) {
        // The link's route, or the GPX Explorer's, has been saved or has
        // gone: what is left is the device's own.
        sharePending = false;
        paintDevice().catch(function () {});
        return;
      }
      paintCachedRows(rows).then(function (painted) {
        if (!painted) showListFailure(rows);
      });
    });
  }

  /** Draw this panel's own failure line in place of the rows.
   *
   * @param {Element} rows The panel's rows container.
   * @returns {void}
   */
  function showListFailure(rows) {
    const p = document.createElement('p');
    p.className = 'text-sm text-text-2';
    p.textContent = STRINGS['list-failed'];
    rows.replaceChildren(p);
  }

  /** Repaint the rows from the last list response this device stored.
   *
   * The cached value is the server's rendered markup, verbatim — see
   * static/js/routes_offline.js for why it is the markup and not a record
   * per route. Painting it keeps every translation and every measurement
   * exactly as the server wrote them, and this module adds one line of its
   * own saying where the rows came from.
   *
   * Three things have to happen around the paint:
   *
   *   - ``htmx.process``, because these rows arrive carrying their own
   *     attributes and nothing else would bind them;
   *   - every row's "…" menu comes OUT. Plan a trip, Share, Rename and
   *     Delete are all online-only, and a control that silently does
   *     nothing is worse than one that is not there;
   *   - so does every pending share's Save (SNOW-764's claim is an
   *     ``hx-post``), for the same reason.
   *
   * No ``pwaRelativeTime.refresh``, unlike report.js's equivalent: a route
   * row carries no ``<time data-relative-time>`` to re-age. Row zoom needs
   * nothing either — the click handler is delegated on the SHEET via
   * ``closest()``, so cached rows are pressable without rebinding.
   *
   * @param {Element} rows The panel's rows container.
   * @returns {Promise<boolean>} Whether anything was painted.
   */
  async function paintCachedRows(rows) {
    const cache = window.pwaRoutesOffline;
    if (!cache) return false;
    const record = await cache.read();
    if (!record) return false;
    rows.innerHTML = record.body;
    if (typeof htmx !== 'undefined') htmx.process(rows);
    rows.querySelectorAll('[data-overflow-menu]').forEach(function (menu) {
      menu.remove();
    });
    rows.querySelectorAll('[data-row-claimed], [data-route-keep-pending]').forEach(function (save) {
      save.remove();
    });
    const line = document.createElement('p');
    line.className = 'mt-3 text-xs text-text-3 font-mono';
    line.setAttribute('data-testid', 'route-list-cached');
    line.textContent = interpolate(STRINGS['list-cached'], {
      time: formatStamp(record.cached_at),
    });
    rows.appendChild(line);
    // SNOW-1262: the routes drawn offline sit above these, from the queue
    // rather than the cache; repainted here too so an offline repaint
    // never shows the cached rows without them.
    paintPending().catch(function () {});
    return true;
  }

  // ---------------------------------------------------------------------------
  // Routes drawn offline (SNOW-1262) — see the header.
  // ---------------------------------------------------------------------------

  /**
   * Why a refused save couldn't sync, from the status and the
   * endpoint's `error` its row kept (routes:create_drawn's own answers).
   *
   * @param {{last_status: ?number, last_error: ?string}} row
   * @returns {string}
   */
  function failureReason(row) {
    const status = row.last_status;
    if (status === 400) return STRINGS['failed-invalid'];
    if (status === 409) {
      // The cap answers with its own code; any other 409 is the server's
      // Idempotency-Key guard (core/idempotency.py) — `idempotency_key_reused`,
      // the same key re-sent with a different body. Its in-flight 409 is
      // retried by the queue and never reaches a failed row.
      return row.last_error === 'route_limit_reached'
        ? STRINGS['failed-limit']
        : STRINGS['failed-conflict'];
    }
    if (status === 403 && row.last_error === 'csrf_failed') return STRINGS['failed-session'];
    if (status === 401 || status === 403) return STRINGS['failed-signed-out'];
    if (status === 404) return STRINGS['failed-unavailable'];
    return STRINGS['failed-other'];
  }

  /**
   * The name a queued save was sent with, or null when its body is not
   * the JSON route_draw.js sends.
   *
   * @param {*} body The row's body.
   * @returns {?string}
   */
  function pendingName(body) {
    try {
      const value = JSON.parse(body);
      return value && typeof value.name === 'string' && value.name ? value.name : null;
    } catch (_err) {
      return null;
    }
  }

  /**
   * One row for a queued save, cloned from its template.
   *
   * @param {{idempotency_key: string, status: string, body: *,
   *   last_status: ?number, last_error: ?string}} row
   * @returns {?Element}
   */
  function buildPendingRow(row) {
    const failed = row.status === 'failed';
    const template = /** @type {HTMLTemplateElement|null} */ (
      document.getElementById(failed ? 'route-failed-row-template' : 'route-pending-row-template')
    );
    if (!template) return null;
    const fragment = /** @type {DocumentFragment} */ (template.content.cloneNode(true));
    const li = fragment.querySelector('li');
    if (!li) return null;
    const key = row.idempotency_key;
    li.setAttribute('data-route-pending-key', key);
    li.setAttribute('data-route-pending-status', failed ? 'failed' : 'queued');
    const name = pendingName(row.body);
    const label = li.querySelector('[data-row-label]');
    if (label && name) label.textContent = name;
    if (failed) {
      const meta = li.querySelector('[data-row-meta]');
      if (meta) meta.textContent = failureReason(row);
      // Per-clone ids, as includes/_overflow_menu.html asks of a caller
      // that clones it: the trigger's aria-controls must name one menu.
      const trigger = li.querySelector('[data-overflow-trigger]');
      const menu = li.querySelector('[role="menu"]');
      if (trigger && menu) {
        trigger.id = 'route-failed-actions-' + key;
        menu.id = 'route-failed-actions-menu-' + key;
        trigger.setAttribute('aria-controls', menu.id);
      }
      // Edit opens draw mode, which exists only with the route_drawing
      // flag; without it the row can still be discarded.
      if (!window.pwaRouteDraw) li.querySelector('[data-route-pending-edit-item]')?.remove();
    }
    return li;
  }

  /**
   * Paint this device's queued route saves above the server's rows.
   *
   * @returns {Promise<void>}
   */
  async function paintPending() {
    const container = /** @type {HTMLElement|null} */ (sheet.querySelector('[data-routes-pending]'));
    const queue = window.pwaMutationQueue;
    if (!container) return;
    const listed = HAS_ACCOUNT && queue && queue.list
      ? await queue.list({ kind: ROUTE_CREATE_KIND })
      : [];
    // SNOW-1262: a refused row whose key was acknowledged anyway landed —
    // another drain replayed it. It is a route now, not a "Couldn't sync",
    // and offering Edit (a new key) would save it twice: clear it instead.
    const rows = [];
    for (const row of listed) {
      if (row.status === 'failed' && queue.acknowledged && (await queue.acknowledged(row.idempotency_key))) {
        queue.discard(row.idempotency_key).catch(function () {});
        continue;
      }
      rows.push(row);
    }
    // Newest first, like the server's own list.
    const built = rows
      .slice()
      .reverse()
      .map(buildPendingRow)
      .filter(Boolean);
    container.replaceChildren(.../** @type {Array<Element>} */ (built));
    container.hidden = built.length === 0;
  }

  // Every change to the queue: a save queued, replayed, refused or
  // discarded. Only while the panel is open, for the reason the
  // routes-changed listener above gives.
  document.addEventListener('pwa:mutation-queue-changed', function () {
    if (!controller.isOpen()) return;
    paintPending().catch(function () {});
  });

  /**
   * Handle Edit or Discard on a refused save's row.
   *
   * @param {MouseEvent} event
   * @returns {boolean} Whether the click was one of them.
   */
  function handlePendingClick(event) {
    const target = /** @type {HTMLElement} */ (event.target);
    const edit = target.closest('[data-route-pending-edit]');
    const discard = target.closest('[data-route-pending-discard]');
    if (!edit && !discard) return false;
    const row = target.closest('[data-route-pending-key]');
    const key = row ? row.getAttribute('data-route-pending-key') : null;
    if (!key) return true;
    if (edit) {
      // Draw mode opens over the map this panel covers.
      closeSheet();
      window.pwaRouteDraw?.edit(key);
      return true;
    }
    const label = row ? row.querySelector('[data-row-label]') : null;
    const name = label ? (label.textContent || '').trim() : '';
    if (!window.confirm(interpolate(STRINGS['discard-confirm'], { name: name }))) return true;
    const routeDraw = window.pwaRouteDraw;
    let done;
    if (routeDraw) {
      done = routeDraw.discard(key);
    } else {
      // Draw mode is not on this page (the route_drawing flag is off), but
      // the save's draft is still stored: it goes with the row, or turning
      // drawing back on would restore the line just discarded.
      self.pwaRouteDrawCore?.forgetDraftFor(key);
      done = window.pwaMutationQueue?.discard(key);
    }
    Promise.resolve(done).catch(function () {});
    return true;
  }

  // ---------------------------------------------------------------------------
  // A guest's routes, on their device (SNOW-1761) — see the header.
  // ---------------------------------------------------------------------------

  /**
   * One row for a route kept on this device, cloned from its template.
   *
   * @param {{id: string, name: string, feature: any}} route
   * @returns {?Element}
   */
  function buildDeviceRow(route) {
    const template = /** @type {HTMLTemplateElement|null} */ (
      document.getElementById('route-device-row-template')
    );
    const li = template?.content.cloneNode(true).querySelector('li');
    if (!li) return null;
    const name = route.name || STRINGS['device-untitled'];
    const props = route.feature.properties || {};
    li.setAttribute('data-route-device-key', route.id);
    const label = li.querySelector('[data-row-label]');
    if (label) {
      label.textContent = name;
      label.setAttribute('data-route-open', route.id);
      label.setAttribute('data-row-focus', (props.bounds || []).join(','));
      label.setAttribute('aria-label', interpolate(STRINGS['device-zoom'], { name: name }));
    }
    const input = li.querySelector('[data-row-rename-input]');
    if (input) input.setAttribute('value', name);
    const meta = li.querySelector('[data-row-meta]');
    if (meta) {
      meta.textContent = window.pwaDeviceRoutesCore.figures(props, {
        km: STRINGS['device-km'],
        up: STRINGS['device-up'],
        down: STRINGS['device-down'],
      });
    }
    li.querySelector('[data-route-rename]')?.setAttribute('data-route-rename', route.id);
    // Per-clone ids, as includes/_overflow_menu.html asks of a caller that
    // clones it.
    const trigger = li.querySelector('[data-overflow-trigger]');
    const menu = li.querySelector('[role="menu"]');
    if (trigger && menu) {
      trigger.id = 'route-device-actions-' + route.id;
      menu.id = 'route-device-actions-menu-' + route.id;
      trigger.setAttribute('aria-controls', menu.id);
      trigger.setAttribute('aria-label', interpolate(STRINGS['device-actions'], { name: name }));
    }
    li.querySelectorAll('[data-device-route-signin]').forEach(function (link) {
      window.snowdeskSigninCta?.bindNext(link, link.getAttribute('href'));
    });
    return li;
  }

  /**
   * Paint a guest's own routes, and the note that says where they are.
   *
   * @returns {Promise<void>}
   */
  async function paintDevice() {
    const list = /** @type {HTMLElement|null} */ (sheet.querySelector('[data-routes-device]'));
    const kept = window.pwaSavedRoutes;
    if (!list || !kept || !kept.onDevice()) return;
    /** @type {any[]} */
    let held;
    try {
      held = await kept.list();
    } catch {
      // Said in the list's place: a blank panel reads as "nothing saved".
      const line = document.createElement('p');
      line.className = 'py-3 text-sm text-text-2';
      line.setAttribute('role', 'status');
      line.textContent = STRINGS['device-read-failed'];
      if (!sharePending) sheet.querySelector('[data-routes-rows]')?.replaceChildren(line);
      return;
    }
    const built = held.map(buildDeviceRow).filter(Boolean);
    list.replaceChildren(.../** @type {Array<Element>} */ (built));
    list.hidden = built.length === 0;
    const note = /** @type {HTMLElement|null} */ (sheet.querySelector('[data-routes-device-note]'));
    if (note) {
      note.hidden = built.length === 0;
      const link = note.querySelector('a[data-signin-url]');
      if (link) window.snowdeskSigninCta?.bindNext(link, link.getAttribute('data-signin-url'));
    }
    // Nothing here and no followed link either: the usual empty clause.
    if (sharePending) return;
    const empty = /** @type {HTMLTemplateElement|null} */ (
      document.getElementById('route-device-empty-template')
    );
    const rows = sheet.querySelector('[data-routes-rows]');
    if (!rows || !empty) return;
    rows.replaceChildren(...(built.length ? [] : [empty.content.cloneNode(true)]));
  }

  /**
   * Handle Delete on a route kept on this device.
   *
   * @param {MouseEvent} event
   * @returns {boolean} Whether the click was one.
   */
  function handleDeviceRemove(event) {
    const target = /** @type {HTMLElement} */ (event.target);
    if (!target.closest('[data-device-route-remove]')) return false;
    const row = target.closest('[data-route-device-key]');
    const id = row ? row.getAttribute('data-route-device-key') : null;
    if (!id) return true;
    const label = row?.querySelector('[data-row-label]');
    const name = (label?.textContent || '').trim();
    if (!window.confirm(interpolate(STRINGS['device-delete-confirm'], { name: name }))) return true;
    window.pwaSavedRoutes
      .remove(id)
      .then(function (/** @type {boolean} */ removed) {
        if (removed) window.pwaTelemetry?.emit('map.route.deleted', {});
        announceRoutesChanged();
      })
      .catch(function () {
        showToast(STRINGS['device-delete-failed']);
      });
    return true;
  }

  /** Stamp a cached read: "HH:MM" today, day + "HH:MM" on any other day.
   *
   * SNOW-1139: the formatting is ``pwaCachedStampCore``'s, shared by every
   * surface that stamps a cached read, so yesterday's cache cannot read as
   * today's. Returns '' on a parse failure, or when the core is absent.
   *
   * @param {?string} isoValue An ISO 8601 instant.
   * @returns {string}
   */
  function formatStamp(isoValue) {
    const core = window.pwaCachedStampCore;
    return core ? core.formatStamp(isoValue) : '';
  }

  // ---------------------------------------------------------------------------
  // A row removed from the panel.
  //
  // The row's Remove is a plain HTMX form (nothing here handles the POST),
  // but a route that no longer exists has to leave two more places:
  //
  //   the LIST — the row's own swap empties one <li>, so a panel that has
  //     just lost its last route keeps rendering as a list of none.
  //     routes:list's empty state is a server-side ``{% if not routes %}``
  //     clause and only a fresh response can carry it.
  //
  //   the MAP — the line and its start/finish markers, which nothing else
  //     takes off.
  //
  // Both are the same move rename and upload already make.
  //
  // SNOW-752: the beforeRequest/afterRequest mark-pair that recognises the
  // removal is window.pwaRowRemoved's, shared with the other five UGC lists
  // — see static/js/row_removed.js for why it has to be two events and why
  // the mark rides the xhr.
  // ---------------------------------------------------------------------------

  window.pwaRowRemoved?.watch('[data-routes-rows]', function () {
    window.pwaTelemetry?.emit('map.route.deleted', {});
    announceRoutesChanged();
  });

  // ---------------------------------------------------------------------------
  // A claim the server refused, shown rather than swallowed.
  //
  // routes:share_claim answers every failure with a RENDERED BODY —
  // _route_limit.html on a 409, a line of text on 403/404/429 — and HTMX
  // throws all four away: its default `responseHandling` marks the whole
  // 4xx/5xx range `swap: false`, so the pending row sat there unchanged and
  // a user at their saved-route limit pressed Save and saw absolutely
  // nothing happen.
  //
  // Forced back on for THIS form's swaps only. Making the whole range
  // swappable globally would push every other surface's error body into
  // whatever target it happened to name — the list-load failure below is
  // handled by its own handler, and the favourites and report panels share
  // this document.
  //
  // `isError` is deliberately LEFT TRUE. It is what htmx derives
  // `detail.successful` from, and window.pwaRowRemoved's claim watcher
  // fires on a successful request: clearing it would re-read the list on
  // top of the message that has just been swapped in, wiping the only
  // explanation the user gets. A failed claim is still a failure; the
  // change here is that its body reaches the page.
  // ---------------------------------------------------------------------------

  // The statuses route_share_claim (and route_upload_claim) answers with
  // something worth reading.
  // Anything else (a 5xx, a proxy's own error page) keeps htmx's default
  // and is left unswapped — an opaque body in a route row explains less
  // than the row the user was already looking at.
  const CLAIM_SWAP_STATUSES = [403, 404, 409, 429];

  // The DOM id _route.html gives a pending row, and therefore the target
  // the claim form posts to (`hx-target="#route-share-<token>"`).
  const PENDING_ROW_ID_PREFIX = 'route-share-';
  // SNOW-1542: the one pending UPLOAD row's id — a route carried over from
  // the GPX Explorer, whose Save posts to routes:upload_claim and answers
  // with the same bodies (409 and _route_limit.html at the cap), so they
  // are let through on the same terms.
  const PENDING_UPLOAD_ROW_ID = 'route-upload-pending';

  document.addEventListener('htmx:beforeSwap', function (event) {
    const detail = event.detail;
    if (!detail || !detail.xhr) return;
    if (CLAIM_SWAP_STATUSES.indexOf(detail.xhr.status) === -1) return;
    const target = detail.target;
    if (!target || !target.id || !sheet.contains(target)) return;
    if (target.id.indexOf(PENDING_ROW_ID_PREFIX) !== 0 && target.id !== PENDING_UPLOAD_ROW_ID) {
      return;
    }
    detail.shouldSwap = true;
  });

  // SNOW-1562: a carried-over track with times is saved as a TRIP, and the
  // Save answers what route_create answers a timed upload
  // (trips/partials/_tour_uploaded.html). Nothing joined the routes list,
  // so the panel body becomes the trip's card, with its actions, as a
  // timed upload's does. The claim watcher below still announces the
  // change, which takes the pending line off the map; SNOW-1731: the
  // trips are announced here, so the new Recorded line is drawn.
  //
  // Marked before the request, as row_removed.js marks it: the swap has
  // taken the form out of the page by the time the request ends.
  document.addEventListener('htmx:beforeRequest', function (event) {
    const detail = event.detail || {};
    const elt = detail.elt;
    if (!detail.xhr || !elt || !elt.closest) return;
    detail.xhr.snowdeskPanelClaim = !!elt.closest('[data-row-claimed]') && sheet.contains(elt);
  });
  document.addEventListener('htmx:afterRequest', function (event) {
    const detail = event.detail || {};
    if (!detail.successful || !detail.xhr || !detail.xhr.snowdeskPanelClaim) return;
    if (!uploadedTour(detail.xhr.responseText)) return;
    showTourCard(detail.xhr.responseText, 'route-tour-confirmation-template');
    announceTripsChanged();
    revealTrip(detail.xhr.responseText);
  });

  // ---------------------------------------------------------------------------
  // A shared route claimed from the panel (SNOW-764).
  //
  // The Save is a plain HTMX form and its own swap replaces the pending row
  // with the claimed one, so the LIST is momentarily correct without any
  // help. Both re-reads below are still needed:
  //
  //   the LIST — the claimed route is an owned route now, and its position
  //     in the list is the server's to decide (owned rows sort under
  //     pending ones, newest first). The in-place swap leaves it sitting
  //     where the pending row was, at the top, which is not where a
  //     re-read would put it.
  //
  //   the MAP — the claim both adds a line (a new owned route the layer
  //     has never seen) and removes one (the dashed pending line, which
  //     is no longer pending). Nothing else takes either.
  //
  // Same mark-pair mechanism the removal above uses, keyed on the claim
  // form's own hook — see static/js/row_removed.js for why recognising
  // this needs two events.
  // ---------------------------------------------------------------------------

  window.pwaRowRemoved?.watch(
    '[data-routes-rows]',
    function () {
      window.pwaTelemetry?.emit('map.route.claimed', {});
      // Flagged as a claim (SNOW-910) — a claim that beat the sharer's
      // sampling task leaves the copy unsampled, and the server enqueues
      // sampling for it. See announceRoutesChanged.
      announceRoutesChanged({ claimed: true });
    },
    '[data-row-claimed]'
  );
}());
