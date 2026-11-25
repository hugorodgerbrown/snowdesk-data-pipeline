/*
 * static/js/report.js — SNOW-333 field-report affordance with auth gate.
 *
 * Loaded when the field_observations flag is active (report_visible=True),
 * regardless of whether the user is authenticated.  The button carries the
 * data attributes that drive the branching:
 *
 *   data-report-eligible="true|false"   — True for authenticated + verified
 *                                         users (matches the server gate).
 *   data-report-unverified="true|false" — True for an authenticated user whose
 *                                         email is not yet verified (SNOW-477).
 *   data-signin-url="<url>"             — Sign-in page URL for the anon CTA.
 *   data-report-form-url="<url>"        — HTMX form endpoint (eligible only).
 *   data-report-list-url="<url>"        — HTMX list endpoint (eligible only).
 *
 * SNOW-661: that list is also READABLE OFFLINE. The rows of every
 * successful load are persisted by static/js/observations_offline.js, and a
 * failed load repaints from them — with a line saying so, and every row's
 * Delete taken off, that being an online-only action. The panel drew its
 * "check your connection" line for reports the map was already showing as
 * pins beside it; it now draws that line only for a device that has never
 * loaded the list at all.
 *
 * SNOW-658: the sheet has a PANEL (Saved › Observations since SNOW-1481). The panel
 * (#report-list-template, in _report_surface.html) lists the user's own
 * reports — loaded over HTMX from observations:list, so each row arrives
 * with its own delete wiring — and offers [data-panel-add] to file
 * another. Its foot carries a "Show on the map" switch bound to the layers
 * menu's "Field observations" row (SNOW-658 put one here, SNOW-904 removed
 * it, the two-capsule column restored it beside the row);
 * static/js/map_panel_overlay_switch.js owns it, and this module only
 * seeds it after each clone.
 *
 * SNOW-1515: the binoculars roundel (#report-btn) opens Saved ›
 * Observations (static/js/saved_panel.js), the panel of the reader's own
 * reports, for everyone; its [data-panel-add] starts a report. (SNOW-1481
 * had the roundel start a report in one tap; SNOW-1515 reversed that.) The
 * direct routes to the form are the map's hold bar (reportAt) and a
 * region's "Report what you see" (openForm).
 *
 * SNOW-1516: the roundel's `aria-expanded` — true while this sheet is open,
 * as Saved › Observations or a direct form, which map.css draws as the
 * inverted roundel — is painted by static/js/saved_panel.js with the other
 * two Saved roundels', not here: one painter keeps them from disagreeing.
 *
 * Flow when eligible (authenticated):
 *   1. User taps the floating #report-btn, or [data-panel-add] in Saved ›
 *      Observations.
 *   2. We reuse the page's single geolocation source — SNOW-328's MapLibre
 *      GeolocateControl, owned by map.js — by dispatching
 *      ``snowdesk:locate-request`` and awaiting the position it broadcasts on
 *      ``snowdesk:geolocate`` (or ``snowdesk:geolocate-error``).
 *
 * Location-source state machine (eligible path). Both branches below use
 * the shared place-picker (SNOW-475 — static/js/place_picker.js) rather
 * than a draggable marker, which on touch screens is occluded by the
 * dragging finger: a pin fixed at the map's viewport centre, with the
 * coordinate read live from MAP.getCenter() as the user pans underneath it.
 *
 *   GPS path (fix obtained):
 *     snowdesk:geolocate → loadForm(lat, lon, accuracy, 'GPS', gpsLat, gpsLon)
 *     Form renders with "Using current GPS location" + Move pin button.
 *     Move pin → the placing row replaces the tiles (SNOW-1295) and
 *       PlacePicker.activate({ recenterTo: [lon, lat], onChange })
 *       re-centres the map on the current point and writes hidden lat/lon +
 *       location_source=GPS_REFINED on every pan (keep gps_*).
 *
 *   MANUAL path (GPS denied/unavailable):
 *     snowdesk:geolocate-error → loadForm(null, null, null, 'MANUAL')
 *     Form renders with "GPS not available — move the map to set your
 *     location". Problem buttons start disabled; PlacePicker.activate()
 *     reveals the centre pin and its immediate onChange call — the centre
 *     is always a valid coordinate — writes the form's coords and enables
 *     the buttons right away, no separate "tap to place" step needed.
 *
 *   Safety-net timeout (20 s with no GPS answer):
 *     Route into MANUAL path rather than closing the sheet. SNOW-682 put a
 *     five-second budget on the answer itself (map_geolocate.js), so in
 *     practice this net now only catches a control that never replies at
 *     all — a map bundle that failed to boot, say. It is deliberately not
 *     retuned to match: it guards a DIFFERENT failure (no answer arriving)
 *     from the one that budget bounds (an answer taking too long), and the
 *     gap between the two is what makes it a net.
 *
 * Flow when not eligible:
 *   Authenticated but unverified (data-report-unverified) → the panel shows
 *   a "verify your email" prompt in place of the list and the add CTA.
 *   Anonymous → the same slot holds a sign-in / sign-up CTA pointing at the
 *   sign-in page (data-signin-url). No geolocation attempt is made in either
 *   case. The overlay switch stays in both states: community reports are
 *   public data with no eligibility gate at all, so its control is useful to
 *   a visitor even when filing one is not.
 *
 * Submission (SNOW-420 — offline-first via the mutation queue):
 *   The form's GET (loadForm, above) still goes through HTMX — only the
 *   POST changed. A document-delegated ``submit`` listener on #report-form
 *   intercepts the tap (preventDefault — the browser never submits the
 *   form directly), stamps the hidden observed_at input with the tap-time
 *   instant, builds the urlencoded body from the form (SNOW-1289: every ticked
 *   type tile is a checkbox, so each arrives as a repeated
 *   observation_type), and hands it to
 *   window.pwaMutationQueue.enqueue() (SNOW-376) — captured immediately,
 *   persisted to IndexedDB, and replayed with a stable Idempotency-Key on
 *   reconnect. The sheet renders the confirmation partial optimistically
 *   (cloned from the #report-confirmation-template embedded in the form
 *   partial) right away; offline, it also reveals the "will sync" line.
 *
 *   Error handling:
 *     htmx:responseError → showToast. The POST no longer goes through HTMX, so
 *     this only ever fires for the form-load GET. That GET targets
 *     #report-sheet (not #report-form, which does not exist yet), so the
 *     handler keys off the sheet target to surface a toast and reset the sheet
 *     rather than stalling on "Finding your location…" (SNOW-477).
 *
 *   Cleanup:
 *     Sheet close, or the optimistic confirmation render on submit, calls
 *     PlacePicker.deactivate() to hide the centre pin and stop tracking the
 *     map. The htmx:afterSwap listener below now only ever sees form-load
 *     swaps (the confirmation swap it also handled pre-SNOW-420 no longer
 *     occurs via HTMX) — kept as a harmless no-op rather than removed,
 *     since a future HTMX-driven swap of #report-sheet would still want it.
 *
 * A report filed for a trip (SNOW-1563). ``window.pwaReportSheet.openForm``
 * takes an optional ``{trip}``, a trip's uuid: the form's GET carries it as
 * ``trip``, report_form renders it as a hidden input, and so it rides in the
 * queued body like every other field. Every submit dispatches
 * ``snowdesk:report-submitted`` with ``{trip}`` (null without one). That is
 * all this module knows of trips: the Trip notes sheet that asks for the
 * form (static/js/trips_panel.js) listens for itself.
 *
 * map.js is unchanged — the snowdesk:locate-request listener already does a
 * plain getCurrentPosition; report.js drives the place-picker via the
 * global MAP.
 */

(function () {
  'use strict';

  const btn = document.getElementById('report-btn');
  const sheet = document.getElementById('report-sheet');
  if (!btn || !sheet) return;
  // SNOW-658: the panel body. Optional on purpose — a surface without it
  // still reaches the report flow straight from the roundel.
  const listTemplate = document.getElementById('report-list-template');

  // SNOW-620: server-translated toast copy, read back from the template
  // _report_surface.html renders. The literals are the English fallback —
  // see static/js/i18n_strings.js.
  const STRINGS = self.pwaStrings.read('report-strings-template', {
    'no-signal-type': 'Pick at least one thing you saw, then share.',
    'cannot-queue': 'Could not save your report on this device — please try again.',
    generic: 'Something went wrong — please try again.',
    // SNOW-658: 'sheet-title' and 'close' went with SHEET_HEADER_HTML — every
    // state this module renders now clones a template that includes the real
    // includes/_sheet_header.html.
    'verify-email':
      'Verify your email to submit an observation. Check your inbox for the verification link.',
    'signin-prompt': 'Sign in to submit an observation.',
    'signin-cta': 'Sign in',
    'list-failed': "Your reports couldn't be loaded — check your connection.",
    // SNOW-661: the same list, painted from the last response this device
    // stored, when the request fails and there IS something cached.
    'list-cached': 'Showing your saved reports — last updated %(time)s.',
    locating: 'Finding your location…',
  });

  const esc = self.pwaStrings.escapeHtml;
  const interpolate = self.pwaStrings.interpolate;

  const FORM_URL = btn.dataset.reportFormUrl;
  const LIST_URL = btn.dataset.reportListUrl;
  const SIGNIN_URL = btn.dataset.signinUrl;
  const IS_ELIGIBLE = btn.dataset.reportEligible === 'true';

  // SNOW-879: warm this panel's rows at idle so the FIRST open of a
  // session is instant too, not just the ones after it. Gated on
  // IS_ELIGIBLE — an ineligible visitor gets the verify / sign-in gate in place of the
  // rows, so there is nothing to warm for one.
  // See static/js/panel_rows_cache.js.
  if (IS_ELIGIBLE && LIST_URL) window.pwaPanelRows?.warm('observations', LIST_URL);
  // Authenticated but email not yet verified (SNOW-477): not eligible for the
  // report flow, but distinct from anonymous — gets a "verify your email"
  // prompt rather than the sign-in CTA.
  const IS_UNVERIFIED = btn.dataset.reportUnverified === 'true';

  // ---------------------------------------------------------------------------
  // Sheet controller + toast — SNOW-608's shared static/js/map_sheet.js, which
  // owns the open/focus cycle, the three dismissal routes (Escape,
  // click-outside, overlays.js's [data-action="dismiss"]) and their common
  // teardown. favourites.js attaches to its own sheet the same way.
  //
  // SNOW-658: attaching also registers this sheet with
  // window.pwaMapOverlays, so opening it closes the layers menu, the other
  // two panels and the place sheet — and each of those closes
  // this one. This surface had no exclusivity wiring of its own at all
  // before that, which is what made the old hand-wired pairs read as
  // arbitrary: it opened over whatever happened to be up.
  // ---------------------------------------------------------------------------

  const controller = window.MapSheet.attach(sheet, {
    triggerSelector: '#report-btn',
    // SNOW-1518: a Saved tab; every Saved roundel opens or switches it.
    savedTab: true,
  });
  const closeSheet = controller.close;
  const showToast = window.MapSheet.toast;

  // SNOW-1563: the trip the open form is filed for, or null. Set by
  // openForm, read by loadForm, dropped when the sheet closes or opens
  // any other way.
  let reportTrip = null;


  /**
   * SNOW-748: true when the app is actually using the network — the interface
   * is up AND no offline mode is in force.
   *
   * A report submitted under a user-forced offline mode is queued exactly
   * like one submitted with the radio down, so the confirmation card's
   * "will sync" hint has to read the effective connectivity — the interface
   * flag stays true under a forced mode and the card claimed the report had
   * already been sent. ``pwa_offline.js`` owns the answer, and the interface
   * flag stays the fallback for a page where that module has not run.
   *
   * @returns {boolean}
   */
  function networkInUse() {
    const connectivity = window.pwaConnectivity;
    return connectivity ? connectivity.isOnline() : navigator.onLine !== false;
  }

  // ---------------------------------------------------------------------------
  // Form-coord helpers — written by the place-picker's onChange (SNOW-475).
  // ---------------------------------------------------------------------------

  /**
   * Write lat/lon into the report form's hidden inputs, mutating the values
   * that will be POSTed when the user taps a problem button.
   * @param {number} lat
   * @param {number} lon
   */
  function writeFormCoords(lat, lon) {
    const form = document.getElementById('report-form');
    if (!form) return;
    const latInput = form.querySelector('input[name="lat"]');
    const lonInput = form.querySelector('input[name="lon"]');
    if (latInput) latInput.value = lat;
    if (lonInput) lonInput.value = lon;
  }

  /**
   * Write location_source into the report form's hidden input.
   * @param {string} source — 'GPS', 'GPS_REFINED', or 'MANUAL'
   */
  function writeFormLocationSource(source) {
    const form = document.getElementById('report-form');
    if (!form) return;
    const input = form.querySelector('input[name="location_source"]');
    if (input) input.value = source;
  }

  /**
   * Enable every type tile in the report form (SNOW-1289: checkboxes).
   * Called after a MANUAL pin is placed to unblock submission.
   */
  function enableProblemButtons() {
    const form = document.getElementById('report-form');
    if (!form) return;
    form.querySelectorAll('input[name="observation_type"]').forEach(function (input) {
      input.removeAttribute('disabled');
    });
  }

  // ---------------------------------------------------------------------------
  // HTMX form load
  // ---------------------------------------------------------------------------

  /**
   * Fire an HTMX GET to FORM_URL with the given params and swap #report-sheet.
   * @param {number|null} lat
   * @param {number|null} lon
   * @param {number|null} accuracy
   * @param {string} locationSource — 'GPS', 'GPS_REFINED', or 'MANUAL'
   * @param {number|null} gpsLat — raw device fix latitude (null on MANUAL path)
   * @param {number|null} gpsLon — raw device fix longitude (null on MANUAL path)
   * @param {boolean} [placed] — SNOW-1485: the point was placed by a hold on
   *   the map; sends ``placed=1``, so the form leaves out its Move pin row.
   * @returns {Promise<any>} resolves once the request has completed and the
   *   swap has settled — htmx.ajax()'s own promise. The MANUAL onError
   *   branch chains off this so PlacePicker.activate() only writes into the
   *   form once it actually exists in the DOM.
   */
  function loadForm(lat, lon, accuracy, locationSource, gpsLat, gpsLon, placed) {
    const params = new URLSearchParams({ location_source: locationSource });
    if (placed) params.set('placed', '1');
    if (lat != null) params.set('lat', lat);
    if (lon != null) params.set('lon', lon);
    if (accuracy != null) params.set('accuracy', accuracy);
    if (gpsLat != null) params.set('gps_lat', gpsLat);
    if (gpsLon != null) params.set('gps_lon', gpsLon);
    if (reportTrip) params.set('trip', reportTrip);
    return htmx.ajax('GET', FORM_URL + '?' + params.toString(), {
      target: '#report-sheet',
      swap: 'innerHTML',
    });
  }

  // ---------------------------------------------------------------------------
  // Report-form submit (SNOW-420) — routed through window.pwaMutationQueue
  // instead of HTMX, so an offline tap is captured immediately, persisted to
  // IndexedDB, and replayed with a stable Idempotency-Key on reconnect.
  // Delegated from document so it survives HTMX swaps (the form itself is
  // re-rendered by loadForm's HTMX GET).
  // ---------------------------------------------------------------------------

  document.addEventListener('submit', function (event) {
    if (!event.target || event.target.id !== 'report-form') return;
    event.preventDefault();

    const form = /** @type {HTMLFormElement} */ (event.target);
    // SNOW-1289: a report is whatever tiles are ticked. Nothing ticked is
    // not a report — say so rather than queue a bodyless mutation.
    // preventDefault above has already cancelled the native submit, so
    // there is no fallback path.
    if (!form.querySelector('input[name="observation_type"]:checked')) {
      showToast(STRINGS['no-signal-type']);
      return;
    }

    // Stamp the tap-time instant — this is the moment the user actually
    // observed the problem, which may differ from whenever the queued
    // mutation eventually replays (SNOW-420).
    const observedAtInput = form.querySelector('input[name="observed_at"]');
    if (observedAtInput) observedAtInput.value = new Date().toISOString();

    // Every field is a plain input FormData captures: the ticked
    // observation_type checkboxes (one repeated key per type, which
    // URLSearchParams keeps), csrfmiddlewaretoken, lat, lon,
    // location_source, gps_*, accuracy_m and observed_at.
    const params = new URLSearchParams(/** @type {any} */ (new FormData(form)));
    const body = params.toString();

    const operation = {
      method: 'POST',
      url: form.getAttribute('action'),
      headers: {
        'Content-Type': 'application/x-www-form-urlencoded',
        // Mandatory — the replay is a plain fetch, and report_submit is
        // @require_htmx. CSRF rides via the body's csrfmiddlewaretoken
        // plus the same-origin session cookie (fetch defaults to
        // credentials: 'same-origin').
        'HX-Request': 'true',
      },
      body: body,
    };

    // enqueue() is defensively non-fatal — see MapSheet.canQueueMutations()
    // for why the check has to come first rather than off the promise.
    if (!window.MapSheet.canQueueMutations()) {
      showToast(STRINGS['cannot-queue']);
      return;
    }
    window.pwaMutationQueue.enqueue(operation).catch(function () {});

    // SNOW-1563: say a report was filed, and for which trip, if any.
    document.dispatchEvent(new CustomEvent('snowdesk:report-submitted', {
      detail: { trip: params.get('trip') || null },
    }));

    // Optimistic confirmation — clone the template embedded in the form
    // partial rather than waiting for the queued mutation to replay.
    const template = document.getElementById('report-confirmation-template');
    if (template) {
      sheet.innerHTML = '';
      sheet.appendChild(template.content.cloneNode(true));
      if (!networkInUse()) {
        const pending = sheet.querySelector('[data-report-pending]');
        if (pending) pending.removeAttribute('hidden');
      }
    }

    // SNOW-886: show the report the user has just filed, the same way
    // pressing an existing row shows one — the community-reports layer on if
    // they have it off, then the camera on the coordinate. Filing a report
    // onto a map that draws no reports reads as a submission that went
    // nowhere.
    //
    // The coordinates come off the URLSearchParams built above rather than
    // being re-read from the form, because that is the body actually being
    // enqueued: whatever the place-picker last wrote is in it, and reading
    // the DOM again could disagree with what was sent.
    //
    // NO COORDINATES IS A REAL CASE, not a failure. A MANUAL report filed
    // before the place-picker's first onChange has written anything carries
    // no lat/lon, and report_submit is what decides whether that is
    // acceptable — so the overlay still goes on (the layer is what the next
    // report will need) and the camera stays where it is rather than flying
    // to NaN.
    const submittedLat = parseFloat(params.get('lat'));
    const submittedLon = parseFloat(params.get('lon'));
    const placed = !isNaN(submittedLat) && !isNaN(submittedLon);
    window.pwaRowFocus?.reveal({
      overlay: window.pwaCommunityReportsOverlay,
      coordinates: placed ? [submittedLon, submittedLat] : null,
    });

    window.PlacePicker?.deactivate();
  });

  // ---------------------------------------------------------------------------
  // HTMX response-error handler (covers non-2xx responses to the form's GET
  // load). The POST no longer goes through HTMX (see the submit handler
  // above), so this can now only ever fire for the form-load request.
  // Delegated from document so it survives HTMX swaps.
  // ---------------------------------------------------------------------------

  document.addEventListener('htmx:responseError', function (event) {
    const detail = event.detail || {};
    const elt = detail.elt;
    const target = detail.target;

    // The form-load GET (loadForm) targets #report-sheet, and at that point
    // #report-form does not exist yet, so the elt-based check below never
    // matches it. Handle it explicitly (SNOW-477): surface a toast and reset
    // the sheet so it doesn't stall on "Finding your location…". A generic
    // message is friendlier here than the raw 403 body.
    const isFormLoad = target === sheet || (target && target.id === 'report-sheet');
    if (isFormLoad) {
      showToast(STRINGS.generic);
      closeSheet();
      return;
    }

    // Otherwise only handle errors originating from the report form itself.
    if (!elt) return;
    const form = elt.closest && elt.closest('#report-form');
    if (!form && elt.id !== 'report-form') return;
    const message =
      (detail.xhr && detail.xhr.responseText) ||
      STRINGS.generic;
    showToast(message);
  });

  // ---------------------------------------------------------------------------
  // Refine-location handler (delegated so it survives HTMX form swaps).
  // ---------------------------------------------------------------------------

  /**
   * SNOW-1295: show the form's placing row in place of its "where" row and
   * its tiles, or the other way round. The tiles fill most of a phone, so
   * while the reporter moves the map the sheet shrinks to one line and a
   * Done button, and place_picker.js's ResizeObserver lifts the pin into
   * the map left in view.
   *
   * @param {boolean} placing
   * @returns {void}
   */
  function showPlacing(placing) {
    const form = document.getElementById('report-form');
    if (!form) return;
    form.querySelector('[data-report-placing]')?.toggleAttribute('hidden', !placing);
    form.querySelector('[data-report-where]')?.toggleAttribute('hidden', placing);
    form.querySelector('[data-report-what]')?.toggleAttribute('hidden', placing);
  }

  /** Note where placing started, so Done can tell whether the pin moved.
   * @param {string} from - "lat,lon" before placing, or '' with no point yet.
   */
  function notePlaceFrom(from) {
    const form = document.getElementById('report-form');
    if (form) form.dataset.placeFrom = from;
  }

  /** After Done, say the point is the reader's own once the pin has moved:
   * the GPS wording and the matched region described where placing began.
   */
  function markPlaced() {
    const form = document.getElementById('report-form');
    if (!form) return;
    const lat = /** @type {HTMLInputElement|null} */ (form.querySelector('input[name="lat"]'));
    const lon = /** @type {HTMLInputElement|null} */ (form.querySelector('input[name="lon"]'));
    if (!lat || !lon || !lat.value || !lon.value) return;
    // About a metre: the picker's first call writes the map centre back,
    // which can differ from the fix in its last digits without a pan.
    const [fromLat, fromLon] = (form.dataset.placeFrom || '').split(',').map(parseFloat);
    if (
      Math.abs(parseFloat(lat.value) - fromLat) < 1e-5 &&
      Math.abs(parseFloat(lon.value) - fromLon) < 1e-5
    ) return;
    const text = /** @type {HTMLElement|null} */ (form.querySelector('[data-report-where-text]'));
    if (text && text.dataset.placedLabel) text.textContent = text.dataset.placedLabel;
  }

  document.addEventListener('click', function (event) {
    const target = /** @type {HTMLElement} */ (event.target);
    if (!target || !target.closest) return;

    // Done: the pin is where it should be. The coords the picker wrote stay
    // in the form; the map gets its layers back and the tiles return.
    if (target.closest('[data-action="place-done"]')) {
      markPlaced();
      window.PlacePicker?.deactivate();
      enableProblemButtons();
      showPlacing(false);
      return;
    }

    const refineBtn = target.closest('[data-action="refine-location"]');
    if (!refineBtn) return;

    const form = document.getElementById('report-form');
    if (!form) return;
    const latInput = form.querySelector('input[name="lat"]');
    const lonInput = form.querySelector('input[name="lon"]');
    if (!latInput || !lonInput) return;

    const lat = parseFloat(latInput.value);
    const lon = parseFloat(lonInput.value);
    const fixed = !isNaN(lat) && !isNaN(lon);
    const wasGps = /** @type {HTMLInputElement|null} */ (
      form.querySelector('input[name="location_source"]')
    )?.value !== 'MANUAL';

    // Re-centre the map on the current point (a GPS fix, or a pin placed
    // before) and arm the place-picker; every pan writes updated coords —
    // GPS_REFINED when they started from a fix (the raw gps_lat/gps_lon
    // hidden inputs stay unchanged), MANUAL when they never had one.
    notePlaceFrom(fixed ? latInput.value + ',' + lonInput.value : '');
    showPlacing(true);
    window.PlacePicker?.activate({
      recenterTo: fixed ? [lon, lat] : undefined,
      occludedBy: sheet,
      onChange: function (la, lo) {
        writeFormCoords(la, lo);
        writeFormLocationSource(wasGps ? 'GPS_REFINED' : 'MANUAL');
      },
    });
  });

  // ---------------------------------------------------------------------------
  // Confirmation swap cleanup (SNOW-420: now effectively dead but harmless).
  // Pre-SNOW-420 this covered the confirmation partial swapping in via HTMX;
  // the confirmation is now rendered by the submit handler above (which
  // deactivates the place-picker directly), so #report-sheet is only ever
  // swapped by loadForm's HTMX GET — a form re-render, not a confirmation —
  // and the branch below never fires in practice. Left in place rather than
  // removed in case a future HTMX-driven swap of #report-sheet needs it.
  // ---------------------------------------------------------------------------

  document.addEventListener('htmx:afterSwap', function (event) {
    const elt = event.detail && event.detail.target;
    if (elt && elt.id === 'report-sheet') {
      // If the swap was a confirmation (not the form re-render), deactivate
      // the place-picker.
      const form = elt.querySelector('#report-form');
      if (!form) {
        window.PlacePicker?.deactivate();
      }
    }
  });

  // ---------------------------------------------------------------------------
  // Geolocation (via SNOW-328's GeolocateControl) → HTMX
  //
  // We don't call navigator.geolocation here. On tap we ask map.js's control
  // for a fix (snowdesk:locate-request) and wait for the position it
  // broadcasts (snowdesk:geolocate) or the error (snowdesk:geolocate-error).
  // ---------------------------------------------------------------------------

  // Guard against re-entrant taps while a fix is pending.
  let locating = false;

  // SNOW-658: ``SHEET_HEADER_HTML`` lived here — an HTML-string
  // reimplementation of templates/includes/_sheet_header.html (SNOW-474) for
  // the two ineligible states, which had no server-rendered markup of their
  // own. Both now render inside #report-list-template, which includes the
  // real partial, so the copy has no callers and the two can no longer drift.

  /** The ineligible states' body, as an HTML string: a "verify your email"
   * prompt (SNOW-477) for an authenticated-but-unverified user, or the
   * anonymous sign-in CTA. SNOW-658 moved both inside the panel's
   * [data-report-gate] slot, so they no longer carry their own sheet header.
   * @returns {string}
   */
  function gateHtml() {
    if (IS_UNVERIFIED) {
      return '<p class="text-sm text-text-2">' + esc(STRINGS['verify-email']) + '</p>';
    }
    if (SIGNIN_URL) {
      // Same treatment as the favourites and routes gates, from the same
      // place (SNOW-672) — this one is a markup string because the caller
      // assigns it with innerHTML, so it takes the classes rather than the
      // built nodes.
      return (
        '<p class="' + window.snowdeskSigninCta.PROMPT_CLASS + '">' +
        esc(STRINGS['signin-prompt']) +
        '</p>' +
        '<a href="' + SIGNIN_URL + '" class="' + window.snowdeskSigninCta.LINK_CLASS + '">' +
        esc(STRINGS['signin-cta']) +
        '</a>'
      );
    }
    return '<p class="text-sm text-text-2">' + esc(STRINGS['signin-prompt']) + '</p>';
  }

  /**
   * Paint the gate into `el`. SNOW-903: the sign-in pill is then bound
   * through `snowdeskSigninCta.bindNext`, so signing in returns the visitor
   * to the map url they tapped it from (`?d=`, `?panel=`), not the one they
   * arrived on.
   *
   * @param {Element} el
   * @returns {void}
   */
  function paintGate(el) {
    el.innerHTML = gateHtml();
    const link = el.querySelector('a[href]');
    if (link && window.snowdeskSigninCta.bindNext) {
      window.snowdeskSigninCta.bindNext(/** @type {HTMLAnchorElement} */ (link), SIGNIN_URL);
    }
  }

  // ---------------------------------------------------------------------------
  // The panel (SNOW-658) — the sheet's default body: the user's own reports, a
  // CTA to file another, and the map-overlay switch that used to be a layers-
  // menu row.
  //
  // Re-cloned from the template on every open rather than updated in place,
  // mirroring map_downloads_manager.js's render(): a stale row can then never
  // survive a re-open. That is exactly why every listener below is delegated
  // on the SHEET — a per-element listener would have to be rebound each time.
  // ---------------------------------------------------------------------------

  /** Clone #report-list-template into the sheet and populate it.
   *
   * Eligible: the rows load over HTMX from observations:list. Otherwise the
   * rows and the add CTA are removed and the gate slot carries the verify /
   * sign-in prompt — but the overlay switch stays, because community reports
   * are public data and its control is useful to a visitor.
   *
   * @returns {boolean} Whether the panel was rendered — false when the
   *   surface carries no list template, so the caller can fall back.
   */
  function showListPanel() {
    if (!listTemplate) return false;
    sheet.replaceChildren();
    sheet.appendChild(listTemplate.content.cloneNode(true));

    // Reflect the overlay's REAL state rather than a flag of this module's
    // own: a cloned switch starts unchecked, so seed it from the bridge.
    window.pwaPanelOverlaySwitch?.sync();
    const gate = sheet.querySelector('[data-report-gate]');
    const rows = sheet.querySelector('[data-report-rows]');
    if (!IS_ELIGIBLE) {
      // SNOW-1479: the foot's button and, in the app, the header's +.
      sheet.querySelectorAll('[data-panel-add]').forEach(function (addButton) {
        addButton.remove();
      });
      if (rows) rows.remove();
      // Every value interpolated here is escaped by gateHtml() — the strings
      // are server-translated copy, not user content, but a locale carrying a
      // quote would still break out of the attribute it sits in.
      if (gate) paintGate(gate);
      return true;
    }
    if (gate) gate.remove();
    loadRows(true);
    return true;
  }

  /** (Re)load the panel's rows from observations:list over HTMX.
   *
   * Called on open, and again after a row is deleted — the same
   * re-read-the-truth move static/js/favourites.js and static/js/routes.js
   * make on their own lists, rather than trusting the row's own swap to be
   * the whole update.
   *
   * That endpoint sets ``map_focus`` itself — the sheet is its only surface
   * since SNOW-803 — so the URL is used verbatim and there is nothing to
   * append.
   *
   * @param {boolean} [fromCache] True to paint the cached rows first —
   *   set by the open path only, not by the post-mutation re-reads.
   * @returns {void}
   */
  function loadRows(fromCache) {
    const rows = sheet.querySelector('[data-report-rows]');
    if (!rows || !LIST_URL || typeof htmx === 'undefined') return;
    // SNOW-879: cached rows paint now, observations:list still gets the last
    // word a round trip later. `cached` is passed only for an OPEN —
    // a re-read that follows a mutation must not flash the pre-mutation
    // list back up. See static/js/panel_rows_cache.js.
    if (window.pwaPanelRows) {
      window.pwaPanelRows.load('observations', LIST_URL, rows, { cached: fromCache });
      return;
    }
    htmx.ajax('GET', LIST_URL, { target: rows, swap: 'innerHTML' });
  }

  /** Open the sheet on its list: Saved › Observations, and ?panel=reports.
   * @returns {void}
   */
  function openSheet() {
    reportTrip = null;
    sheet.removeAttribute('data-report-direct');
    controller.open();
    if (showListPanel()) return;
    // No list template on this surface. The flow is still reachable, and an
    // ineligible user still gets told why it is not — an empty sheet would be
    // a dead end with no explanation.
    if (IS_ELIGIBLE) startReportFlow();
    else paintGate(sheet);
  }

  /** Open the sheet straight on the report form, no list before it.
   *
   * SNOW-1291: what a region's "Report what you see" does (the binoculars
   * did too under SNOW-1481, until SNOW-1515 sent them to the list). The
   * sheet is marked ``data-report-direct``, so
   * static/js/saved_panel.js does not read it as Saved › Observations: the
   * form has no Saved tabs, and the reader's own reports are in Saved. The
   * mark goes when the list opens (openSheet) or the sheet closes.
   *
   * SNOW-1563: ``options.trip``, a trip's uuid, files the report for that
   * trip (the Trip notes sheet's + Add observation).
   *
   * @param {{trip?: ?string}} [options]
   * @returns {void}
   */
  function openForm(options) {
    reportTrip = (options && options.trip) || null;
    sheet.setAttribute('data-report-direct', '');
    controller.open();
    if (IS_ELIGIBLE) startReportFlow();
    else paintGate(sheet);
  }

  // SNOW-1515: the roundel opens Saved › Observations for everyone — the
  // reader's own reports and the add button that starts one, or, for a
  // visitor who cannot report, the gate that says why (sign in, or verify
  // an email) with a × to close it (SNOW-474). SNOW-1520: it is the Saved
  // rail's Observations and binds no click of its own; static/js/
  // saved_panel.js owns its tap (openAt, or a close on the inverted
  // roundel, a direct report form included), through window.pwaReportSheet.

  // The mark is a direct open's only; a closed sheet carries none.
  if (typeof MutationObserver === 'function') {
    new MutationObserver(function () {
      if (!sheet.hidden) return;
      sheet.removeAttribute('data-report-direct');
      reportTrip = null;
    }).observe(sheet, { attributes: true, attributeFilter: ['hidden'] });
  }

  // SNOW-1291: "Report what you see" in a region's "On the ground" section
  // (observations/partials/_on_the_ground.html) goes straight to the
  // report form — the reader has said what they want, so the panel's list
  // of their own reports would be a step in the way. Delegated on the
  // document because the button lives in the region sheet, whose body is
  // repainted on every region and day. MapSheet's click-outside listener
  // for this sheet was registered at attach, so it has already run (and
  // found the sheet shut) by the time this opens it.
  document.addEventListener('click', function (event) {
    const target = /** @type {HTMLElement} */ (event.target);
    if (!target || !target.closest) return;
    if (!target.closest('[data-action="open-report"]')) return;
    openForm({});
  });

  // SNOW-803: the sheet-level bridge, read by static/js/map.js to honour a
  // ``/?panel=reports`` arrival — what /account/observations/ (and, since
  // SNOW-804, /observations/) redirects to. ``open`` is the roundel's own
  // open path, so it goes through MapSheet.attach's registration with
  // window.pwaMapOverlays. Frozen, like every other window.pwa* bridge.
  //
  // SNOW-1485: ``reportAt`` is the hold bar's Report (static/js/map_hold.js).
  // SNOW-1563: ``openForm`` is the Trip notes sheet's + Add observation.
  window.pwaReportSheet = Object.freeze({
    open: openSheet,
    openForm: openForm,
    close: closeSheet,
    isOpen: controller.isOpen,
    reportAt: reportAt,
  });

  /** Open the report form straight at a point already placed.
   *
   * SNOW-1485: Report on the hold bar. The reader held the map and
   * fine-tuned the spot, so there is no fix to wait for and no placing to
   * do: the form loads at the point as MANUAL with ``placed=1``, which
   * leaves out its Move pin row, and opens on the tiles. A visitor who
   * cannot report gets Saved › Observations and its gate, as the binoculars
   * give them.
   *
   * @param {number} lat
   * @param {number} lon
   * @returns {void}
   */
  function reportAt(lat, lon) {
    reportTrip = null;
    if (!IS_ELIGIBLE) {
      openSheet();
      return;
    }
    sheet.setAttribute('data-report-direct', '');
    controller.open();
    loadForm(lat, lon, null, 'MANUAL', null, null, true);
  }

  // SNOW-658: "Report an observation" — what the roundel itself used to do.
  // Delegated on the sheet so it survives the body being re-cloned.
  //
  // stopPropagation is load-bearing, not caution. MapSheet's click-outside
  // dismissal asks ``sheet.contains(event.target)`` from a DOCUMENT listener,
  // which runs after this one — and by then this handler has replaced the
  // sheet's body, so the button that was clicked is detached and no longer
  // "inside" anything. The sheet would close itself the instant the locating
  // state appeared, with nothing on screen to explain it.
  //
  // The trade-off: this hides the click from EVERY document-level listener,
  // not just that one (map_basemap_picker.js's outside-click close,
  // map_legend.js, overlays.js's [data-action="dismiss"]).
  // None of them needs it today — each of those surfaces has already closed by
  // the time this sheet is open — but a future document-level listener that
  // must see clicks inside this sheet would fail silently here.
  sheet.addEventListener('click', function (event) {
    const target = /** @type {HTMLElement} */ (event.target);
    if (!target || !target.closest) return;
    if (handleFocusClick(event)) return;
    if (!target.closest('[data-panel-add]')) return;
    event.stopPropagation();
    if (!IS_ELIGIBLE) return;
    startReportFlow();
  });

  /** Handle a click on a row's label, which frames that report on the map.
   *
   * Hugo: "For routes, resorts, and observations, clicking on the name of
   * an item should zoom in to it." This panel's rows are the only ones
   * with nothing else to click — an observation cannot be renamed and has
   * no page of its own — so the label going from inert text to a control
   * is the biggest change of the three, and it is the same control.
   *
   * The coordinates ride on the row rather than being looked up on the
   * layer, and here that is not merely simpler: the community-reports feed
   * is anonymised server-side (rounded, de-identified) and carries no uuid
   * to look one up BY. See observations/partials/_observation.html.
   *
   * window.pwaRowFocus owns the behaviour, shared unchanged with the routes
   * and favourites panels; this passes the two things only this module
   * holds — its overlay bridge and its close.
   *
   * @param {MouseEvent} event
   * @returns {boolean} Whether this click was a focus, so the caller stops
   *   rather than also testing the add CTA.
   */
  function handleFocusClick(event) {
    if (!window.pwaRowFocus) return false;
    return window.pwaRowFocus.handleClick(event, {
      overlay: window.pwaCommunityReportsOverlay,
      close: closeSheet,
    });
  }

  // The panel's "Show on the map" switch is wired by
  // static/js/map_panel_overlay_switch.js, bound to the layers menu's
  // "Field observations" row — which, unlike Favourites and Routes, needs
  // no sign-in hand-off, because community reports are public data.

  // SNOW-658: the list is fetched, and this panel opens offline. Say so,
  // rather than leaving the loading line up forever — and never fall through
  // to observations:list's own empty state, which would tell the user they
  // have reported nothing when the request merely failed. Both htmx failure
  // events are covered: responseError is a non-2xx reply, sendError is no
  // reply at all.
  //
  // SNOW-661: ask the cache FIRST, and draw that failure line only on a
  // miss. The reports were readable offline as pins on the map beside this
  // panel the whole time (SNOW-492 caches the community-reports GeoJSON) —
  // it was the user's own list, the one surface that names them, that went
  // away with the signal.
  //
  // Nothing is drawn synchronously before the cache answers, so there is no
  // failure line flashing up and being replaced a moment later.
  //
  // Registered before the general htmx:responseError handler above would
  // reach it — that one keys off `target === sheet` (the form load), which
  // this target is not, so the two cannot both fire for one request.
  for (const name of ['htmx:responseError', 'htmx:sendError']) {
    document.addEventListener(name, function (event) {
      const rows = sheet.querySelector('[data-report-rows]');
      if (!rows || !event.detail || event.detail.target !== rows) return;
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
   * static/js/observations_offline.js for why it is the markup and not a
   * record per report. Painting it keeps every translation, region name and
   * three word address exactly as the server wrote them, and this module
   * adds one line of its own saying where the rows came from.
   *
   * Three things have to happen around the paint:
   *
   *   - ``htmx.process``, because these rows arrive carrying their own
   *     attributes and nothing else would bind them;
   *   - every Remove form comes OUT. Delete is an online-only ``hx-post``
   *     (only report submission goes through the mutation queue), and a
   *     control that silently does nothing is worse than one that is not
   *     there;
   *   - ``pwaRelativeTime.refresh``, because painting from cache fires no
   *     ``htmx:afterSwap`` and each row's age is a server-rendered string
   *     that would otherwise sit at whatever it said when it was cached.
   *
   * Row zoom needs nothing: the click handler is delegated on the SHEET via
   * ``closest()``, so cached rows are pressable without rebinding.
   *
   * @param {Element} rows The panel's rows container.
   * @returns {Promise<boolean>} Whether anything was painted.
   */
  async function paintCachedRows(rows) {
    const cache = window.pwaObservationsOffline;
    if (!cache) return false;
    const record = await cache.read();
    if (!record) return false;
    rows.innerHTML = record.body;
    if (typeof htmx !== 'undefined') htmx.process(rows);
    rows.querySelectorAll('[data-row-remove]').forEach(function (form) {
      form.remove();
    });
    const line = document.createElement('p');
    line.className = 'mt-3 text-xs text-text-3 font-mono';
    line.setAttribute('data-testid', 'report-list-cached');
    line.textContent = interpolate(STRINGS['list-cached'], {
      time: formatStamp(record.cached_at),
    });
    rows.appendChild(line);
    window.pwaRelativeTime?.refresh(rows);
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

  /** Ask the map for a fix and load the report form from whatever comes back.
   *
   * Unchanged from the flow the roundel used to run directly (SNOW-658 only
   * moved its trigger into the panel): GPS path, MANUAL path, and the
   * twenty-second safety net that routes into MANUAL rather than leaving the
   * sheet stuck on "Finding your location…".
   *
   * @returns {void}
   */
  function startReportFlow() {
    if (locating) return;
    locating = true;

    // Replace the panel with a locating state so the tap feels responsive
    // while the control acquires a fix.
    sheet.innerHTML =
      '<p class="py-4 text-center text-sm text-text-2">' + esc(STRINGS.locating) + '</p>';

    function cleanup() {
      locating = false;
      clearTimeout(timer);
      document.removeEventListener('snowdesk:geolocate', onLocate);
      document.removeEventListener('snowdesk:geolocate-error', onError);
    }

    function onLocate(event) {
      cleanup();
      const d = event.detail || {};
      // GPS path: pass the fix as both the report coords and the raw GPS fix.
      loadForm(d.lat, d.lon, d.accuracy, 'GPS', d.lat, d.lon);
    }

    function onError() {
      cleanup();
      // MANUAL path: load the form in "move the map" state — do NOT close
      // the sheet or show an error toast. Once the swap settles, arm the
      // place-picker: its immediate onChange call (the centre is always a
      // valid coordinate) writes the form's coords and location_source
      // straight away, and enableProblemButtons() unblocks submission —
      // no separate "tap to place" step, unlike the old marker flow.
      loadForm(null, null, null, 'MANUAL', null, null).then(function () {
        // SNOW-1295: no fix, so placing comes first — the tiles wait behind
        // Done, with the map and the pin in view.
        notePlaceFrom('');
        showPlacing(true);
        window.PlacePicker?.activate({
          occludedBy: sheet,
          onChange: function (la, lo) {
            writeFormCoords(la, lo);
            writeFormLocationSource('MANUAL');
          },
        });
        enableProblemButtons();
      });
    }

    document.addEventListener('snowdesk:geolocate', onLocate);
    document.addEventListener('snowdesk:geolocate-error', onError);

    // Safety net: if the control never answers (failed to initialise, or the
    // device hangs without a fix), route into the MANUAL path rather than
    // leaving the sheet stuck on "Finding…".
    const timer = setTimeout(function () {
      onError();
    }, 20000);

    // Ask SNOW-328's GeolocateControl (owned by map.js) for a fresh fix.
    document.dispatchEvent(new CustomEvent('snowdesk:locate-request'));
  }

  // ---------------------------------------------------------------------------
  // A row removed from the panel.
  //
  // The row's Remove is a plain HTMX form (nothing here handles the POST),
  // but a report that no longer exists has to leave two more places:
  //
  //   the LIST — the row's own swap empties one <li>, so a panel that has
  //     just lost its last report keeps rendering as a list of none.
  //     observations:list's empty state is a server-side
  //     ``{% if not observations %}`` clause and only a fresh response can
  //     carry it.
  //
  //   the MAP — the community-reports flag. That feed is anonymised
  //     server-side and carries no uuid, so the map cannot know which pin
  //     was this user's; only a refetch can tell it.
  //
  // SNOW-752: the beforeRequest/afterRequest mark-pair that recognises the
  // removal is window.pwaRowRemoved's, shared with the other five UGC lists
  // — see static/js/row_removed.js for why it has to be two events and why
  // the mark rides the xhr. This panel needs that isolation more than most:
  // its own form-load ``htmx.ajax()`` is another document-level request on
  // the same page.
  // ---------------------------------------------------------------------------

  window.pwaRowRemoved?.watch('[data-report-rows]', function () {
    loadRows();
    document.dispatchEvent(new CustomEvent('snowdesk:reports-changed'));
  });
}());
