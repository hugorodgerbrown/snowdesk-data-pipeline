/*
 * static/js/route_rail.js — the route panel's DOM half: fills
 * templates/includes/_route_rail.html for the open route (SNOW-1018; one
 * panel pinned top-left, with a route or point header, since SNOW-1068;
 * points only since 2026-10-02).
 *
 * A tap on a saved route opens THIS, and only this: map.js's
 * `activateRoute` calls `window.pwaRouteRail.open(feature, options)` with
 * the route's feature from the routes GeoJSON cache — the cached copy, not
 * the rendered one, because a feature read back from the map's tiles has
 * lost the third ordinate the profile is drawn from.
 *
 * NO SHEET BEHIND IT (SNOW-1095). The route detail sheet (SNOW-973) used
 * to open on the same tap; the rail took its top half — name, figures,
 * profile — and the sheet kept one terrain line behind the menu's
 * "Terrain" item until SNOW-1095 removed the item and the sheet.
 *
 * ITS OWN LIFETIME. The rail is not registered with window.pwaMapOverlays,
 * which would close it the moment any other overlay announced itself. It
 * closes on its own × (`[data-route-rail-close]`), on a tap on empty map
 * (map.js), on Escape when nothing else is open to take that Escape and no
 * point is placed, on a claim or a delete, and it is refilled in place
 * when another route is tapped.
 *
 * ONE BOTTOM SHEET ON A PHONE (2026-10-19). Below 640px the rail is a
 * detent sheet like the region, place and weather sheets, and
 * map_sheet.js's bindDetents closes whichever of them is open when another
 * opens: a route opened closes the region sheet, and a region sheet opened
 * by a search pick closes the route. That is the one exception to its own
 * lifetime, and it holds only where they would stack: on a phone's foot,
 * and since 2026-10-21 in the desktop's left column, where the region,
 * place and weather sheets now dock under the search pill beside it.
 *
 * WHAT THIS MODULE OWNS. The rail's markup, filled per open; one route
 * cursor per open route (`createRouteCursor`, static/js/route_cursor_core.js,
 * whose first caller this is); and the rail's menu. All the
 * arithmetic — tick step, meta line, where each leg's fill sits, the
 * point's figures — is
 * route_rail_core.js's, all the copy is the partial's strings template,
 * and since SNOW-1215 the profile's drawing — the lane, its ticks, the
 * cursor line and its readout — is route_profile.js's, the one drawing
 * the Plan page and the trip page use too. What places the point stays
 * here.
 *
 * ONE RAIL (SNOW-1065). The route's name as the title, its figures as the
 * subtitle in the routes list's meta-line format (`formatMetaLine`), then
 * the profile. SNOW-1537: the subtitle carries no time; the TIME LINE
 * under the profile does (`formatTimeLine`: recorded total and moving, or
 * a planned route's estimate), and the eyebrow over the name says where
 * the route came from (`eyebrow`: "Route · Skied Fri 13 Mar", "Route · Drawn"; SNOW-1568).
 *
 * STOPS (SNOW-1537). A recorded route's stops are pause marks on the
 * profile (route_profile.js). A tap within STOP_TOLERANCE_PX of one selects
 * the stop: the cursor moves to the segment it is in, so the map's dot
 * marks the place, and the point header shows the stop card
 * (route_point_card.js `selectStop`). Any other tap or a scrub places an
 * ordinary point and puts the terrain card back. Rail two — the TERRAIN row with its band strip, bank wedges
 * and readout — was retired: the point card reads a point instead.
 *
 * POINTS ONLY (2026-10-02). The leg fills are drawn and never pressed:
 * leg selection — a leg highlighted on the map and the profile, " • Leg 3"
 * in the title, the leg's own figures — was removed, along with the mouse
 * moving the point by hovering. A TAP on the profile's top line — loosely,
 * OUTLINE_TOLERANCE_PX either side — places the point at that distance; a
 * tap on the route's line on the map places it at the nearest sample
 * (map.js's tapOpenRoute). Either writes the cursor, and everything else
 * follows it.
 *
 * SCRUBBING (2026-10-19, restoring SNOW-1065's drag). A press anywhere on
 * the profile, at any height, that moves more than DRAG_PX sideways
 * scrubs: the point follows the pointer's x for as long as it is held,
 * with any pointer, and the click the drag ends with is swallowed. The
 * lane is `touch-action: pan-y` (static/css/map.css), so a press that
 * starts sideways reaches this script while one that starts upward still
 * scrolls; once a scrub has started, its touchmoves are cancelled, so the
 * finger may drift up or down off the profile and keep scrubbing. The profile only:
 * the route's line on the map stays tap-to-move.
 *
 * THE POINT HEADER (SNOW-1064, SNOW-1068). `open` attaches the point
 * header (route_point_card.js) to the new cursor, with the arrays it reads
 * the point's words from, and `close` detaches it. The header follows the
 * cursor itself, under the profile and its hint, and its wheel clears the
 * point; this module marks the rail `data-route-rail-point` while a point
 * is placed (`paintState`). The route's title and meta line stay put
 * (2026-10-18). The × always closes the route.
 *
 * THE CURSOR LINE (SNOW-1019) AND ITS READOUT (2026-10-02). The cursor
 * index is drawn across the lane as a vertical line
 * (`[data-route-rail-cursor]`), placed by share, with a dot where it
 * crosses the outline (`[data-route-rail-dot]`) and two figures beside it
 * (`[data-route-rail-readout]`): the elevation at the top, the distance
 * from the start at the bottom. They sit right of the line, left-aligned,
 * and move to its left, right-aligned, when they would not fit
 * (`readoutSide`). The dot and the figures are HTML over the lane, not SVG
 * inside it, for the tick labels' reason: the lane is stretched with
 * `preserveAspectRatio="none"`, which would squash a circle or a glyph.
 *
 * The cursor is sized from `slope.angles` when the route has one, and
 * otherwise from the legs themselves (the last `to` plus one): legs are a
 * fact about the geometry and ride on an unsampled route too, in the
 * segment indices its record will have (apps/routes/services/leg_wire.py).
 * Only a route with no legs at all — no elevation, or too short — gets the
 * outline alone, with no point to place.
 *
 * THE ACTIONS. Plan a trip is a link; Share line and Rename reuse
 * window.pwaShare and window.pwaRowRenameCommit exactly as the routes
 * panel does (SNOW-1733: Share line sends the line's one permanent link,
 * titled with its name; Share trip, under it on the organiser's trip, the
 * trip's own; Stop sharing, while the line's link is live, turns it off;
 * SNOW-1743: a line with a recorded time, `line_recorded`, has no Share
 * line); Delete confirms and posts to routes:delete. Each change
 * announces `snowdesk:routes-changed`, which is what makes the map and an
 * open routes panel re-read the list. Zoom to route leads the menu for
 * every route (SNOW-1524; a bullseye beside it until then, Centre on route
 * until 2026-11-27), and Zoom to point follows it while a point is placed.
 * A pending share has no uuid and none of the owner endpoints would answer
 * for it, so its menu holds the zoom items alone, and its Save — `options.claim`, the control map.js builds — sits in the
 * identity block (`[data-route-rail-claim]`), where the recipient lands.
 *
 * DOWNLOAD GPX AND SEND TO SUUNTO (Hugo, 2026-12-09). Two more owner items,
 * after Share, each rendered only behind its flag (the routes row's
 * terms; templates/includes/_route_rail_menu_items.html). Download GPX is
 * a `download` link whose href is written from routes:gpx for the open
 * route. Send to Suunto posts to suunto:send for the open route, as Delete
 * posts, and puts the toast the server answers into the page's
 * `#suunto-send-toast`: through htmx's own swap where htmx is loaded, so
 * static/js/overlays.js arms its auto-dismiss on `htmx:load`, and by hand
 * with that same event announced where it is not. The item is disabled
 * while a send is in flight and while offline, and a failed send leaves
 * it ready to try again. Connect Suunto, without a connection, is a plain
 * link to Settings.
 *
 * EDIT ROUTE AND RESTORE ORIGINAL (SNOW-1536). Two more owner items, between
 * Share and Rename. Edit route hands the open route's feature and its placed
 * point to window.pwaRouteEdit (static/js/route_edit.js), which shows the
 * edit panel in the rail's place while this module marks the rail
 * `data-route-rail-editing`; the point is cleared, since the cut takes its
 * place. Restore original shows only for a route whose feature says
 * `edited`. Both need the network, so both are disabled while
 * window.pwaConnectivity says the app is offline, and re-read on every
 * `snowdesk:connectivity-changed`. Closing the rail, opening another route
 * and Escape all cancel an open edit first.
 *
 * EDIT RECORDING (SNOW-1741). On a recording — an uploaded route (`source`
 * "GPX") or a trip whose feature carries `urls.legs` — Edit recording takes
 * Edit route's place in the menu. It hands the open line's feature to
 * window.pwaRecordingEdit (static/js/recording_edit.js), which shows its
 * panel in the rail's place as the edit panel does, and is disabled
 * offline. A drawn, SAC or planned line keeps Edit route. A plan holding an
 * uploaded file carries the tour's edit URLs, and its menu is fitted by
 * them as a tour's is. `openTool('edit')` opens whichever of the two the
 * line has, from a row, an upload card or a map arrival.
 *
 * A TOUR (SNOW-1562). A tour's feature (apps/trips/views.py
 * `_tour_properties`) carries `trip_kind: "tour"`, its kind line
 * (`trip_label`, "Trip · Fri 13 Mar", server-translated, which a plan's
 * feature carries too since SNOW-1568) and `urls`, the
 * endpoints its panel may call, and never a route uuid. The menu is then
 * driven by those URLs alone (`fillTourMenu`): Plan a trip, Share, and
 * for the organiser Edit route and Restore original, each item shown only
 * when its URL came; Rename and Delete stay on the Trips row. The terrain
 * rows come from `urls.terrain`, and the edit panel posts to `urls.edit` /
 * `urls.restore` (static/js/route_edit.js).
 *
 * THE LINK ROW (SNOW-1568). `[data-route-rail-link]`, under the meta line,
 * joins a trip and the route saved from it, for that route's owner alone:
 * on the route, "Skied on Fri 13 Mar" (its feature's `skied_on_trip` and
 * `provenance.day`), which opens the trip on the map through
 * window.pwaTripOpener; on the trip, "The route" (`saved_route_url`,
 * `/map/?route=<uuid>`), a plain link the map's `?route=` arrival answers.
 * Hidden for every other feature. A route shows no time (its feature
 * carries none), so its Time line stays empty; a trip's keeps its own.
 *
 * OPEN THE TRIP (Hugo, 2026-11-25). A trip's feature carries `page_url`,
 * its page; the menu then shows Open the trip under the zoom items, for
 * a plan or a tour and for everyone on it. A Trips row in Saved opens the
 * trip in this panel, so this is the way on to its page.
 *
 * TRIP NOTES (SNOW-1563). A trip's feature may carry `urls.notes`, the
 * organiser's Trip notes endpoint, on any trip of theirs and on any day
 * (Hugo, 2026-11-26: no date gate). A plan then shows Add trip notes under
 * the header, and a tour Edit trip notes; both open the Trip notes sheet
 * through window.pwaTripNotes (static/js/trips_panel.js), keyed by the
 * trip's uuid, read off that URL. A trip shows its `notes` and its
 * `observations` too, one row each (trips/partials/_trip_observation_row.html,
 * cloned from #route-rail-observation-template), a press on a row focusing
 * the map on it (window.pwaRowFocus.reveal).
 *
 * ADD OBSERVATION (Hugo, 2026-11-26). A trip's feature carries `trip_uuid`
 * for everyone on it, organiser or participant, and its `bounds`. The
 * panel then shows Add observation beside the trip notes CTA, which opens
 * the ordinary report flow with the trip on it, as the Trip notes sheet's
 * + Add observation does: window.pwaReportSheet.openForm({trip, frame,
 * onCancel}), Place pin framed on the trip's line, which stays drawn
 * (keepTripLine). The panel closes for the placing, and comes back when
 * the placing is cancelled or the report sheet closes, its confirmation
 * read or the form abandoned: `snowdesk:trip-panel-return` with
 * `{trip}` asks map.js to read the trip again and open its panel, so the
 * list holds what was filed. A report still queued lists itself once it
 * replays (trips_panel.js's `snowdesk:trip-observations-changed`).
 * `addObservation()` on the bridge is the same press, for the Trips row's
 * Add observation.
 *
 * A BOTTOM SHEET ON A PHONE (SNOW-1099). Below 640px the rail is a sheet
 * with detents (window.MapSheet.bindDetents, bound on the first open), and
 * each detent reveals one more layer (2026-10-18; re-cut 2026-10-31):
 * PEEK, the minimised state, is the header, in the one peek height every
 * sheet shares; HALF, where a tap on a route opens it, adds the
 * claim, the profile and the hint, which a placed point swaps for the point
 * header, the sheet rising to it (`data-sheet-half` on each, SNOW-1351); and
 * FULL is the terrain data (`[data-route-terrain]`, SNOW-1146; a staff
 * debug readout until then): the route's terrain rows for the segment
 * under the point, fetched from routes:terrain the first time the data is
 * revealed for a route, never before. A press on the point header's
 * TERRAIN SLOPE line raises the sheet to FULL, or lowers it to HALF; from
 * `sm` up the same press opens the data in the card. A point
 * placed while the sheet peeks raises it to HALF. The sheet is below the
 * map's dot, so the leader line stops on its top edge (`isSheet`), and
 * map.js pads the camera's foot rather than its head. At `sm` and above
 * there are no detents.
 *
 * PINNED TOP-LEFT (SNOW-1068). While open, `#map` carries
 * `data-route-rail-open`, which static/css/map.css reads to withdraw the
 * controls a phone does not keep (SNOW-1067). Nothing on the map moves
 * for the panel. A ResizeObserver announces `snowdesk:route-rail-resized`
 * whenever the panel's content changes its height (a point header, a
 * wrapped title), for the leader line and map.js's keep-in-view check.
 *
 * Publishes (frozen `window.pwaRouteRail`):
 *
 *   open(feature, {claim?})
 *                  — fill and show the rail for one route feature;
 *                    `claim` is a pending share's Save control
 *   close()        — hide it and drop its cursor; `{returning: true}`
 *                    marks a close the panel comes back from (SNOW-1579)
 *   isOpen()       — whether it is showing
 *   addObservation()
 *                  — the open trip's Add observation; false when no trip
 *                    is open or the report flow is missing
 *   openTool(tool) — open "edit" (Edit route, or Edit recording on a
 *                    recording) on the open line, as its menu item does
 *                    (SNOW-1732, SNOW-1741); false when the line does
 *                    not offer it
 *   cursorPoint()  — the panel's bottom edge below the cursor line (a
 *                    phone sheet's top edge), viewport px, or null; the
 *                    leader line's stop
 *   isSheet()      — whether the rail is the phone's bottom sheet
 *                    (SNOW-1099)
 *   cursor()       — the open route's cursor, or null; map.js follows it
 *                    to draw the index as a dot on the line, and writes
 *                    the index back from a tap on it (SNOW-1019)
 *   element        — the rail itself, measured by map.js's fit padding
 */

(function routeRailInit() {
  'use strict';

  var rail = document.getElementById('route-rail');
  if (!rail) return;
  var mapEl = document.getElementById('map');

  /** How far above or below the profile's top line a tap still counts, px. */
  var OUTLINE_TOLERANCE_PX = 20;
  /** How far from a pause mark's centre a tap still selects it, px. */
  var STOP_TOLERANCE_PX = 10;
  /** How far a press must move sideways, px, before it scrubs. */
  var DRAG_PX = 6;

  // Server-translated copy; the literals are the English fallback (see
  // static/js/i18n_strings.js).
  var STRINGS = self.pwaStrings.read('route-rail-strings-template', {
    'unit-m': '%(value)s m',
    'unit-km': '%(value)s km',
    'meta-km': '%(km)skm',
    'meta-both': '%(km)skm · %(ascent)sm ↑ · %(descent)sm ↓',
    'meta-ascent': '%(km)skm · %(ascent)sm ↑',
    'meta-descent': '%(km)skm · %(descent)sm ↓',
    'meta-hm': '%(hours)sh%(minutes)sm',
    'meta-duration': '%(figures)s · %(duration)s',
    'meta-sac-time': '%(figures)s · %(time)s SAC',
    'meta-sac-grade': '%(figures)s · %(grade)s',
    'lane-label': 'Elevation profile of %(name)s',
    untitled: 'Untitled route',
    'delete-confirm': "Delete %(name)s? You'll need the .gpx file again to put it back.",
    'delete-device-confirm': "Delete %(name)s? It is saved on this device only, so this can't be undone.",
    'delete-failed': "That route couldn't be deleted. Try again.",
    'rename-failed': "That name couldn't be saved. Try again.",
    'share-copied': 'Link copied.',
    'share-failed': "That link couldn't be created. Try again.",
    'suunto-failed': 'Not sent. Try again.',
    'terrain-of': '%(index)s of %(count)s',
    'terrain-span': '%(from)s → %(to)s',
    'terrain-deg': '%(value)s°',
    'terrain-bearing': '%(compass)s · %(value)s°',
    'compass-0': 'N',
    'compass-1': 'NE',
    'compass-2': 'E',
    'compass-3': 'SE',
    'compass-4': 'S',
    'compass-5': 'SW',
    'compass-6': 'W',
    'compass-7': 'NW',
    // SNOW-1537/1568: the eyebrow and the Time line.
    'eyebrow-route': 'Route',
    'eyebrow-skied': 'Route · Skied %(day)s',
    'eyebrow-uploaded': 'Route · Uploaded',
    'eyebrow-sac': 'Route · SAC',
    'eyebrow-drawn': 'Route · Drawn',
    'eyebrow-part': 'Route · Part of a recording',
    // SNOW-1568: the link row.
    'skied-on': 'Skied on %(day)s',
    'the-route': 'The route',
    'time-recorded': '%(total)s total · %(moving)s moving',
    'time-planned': '≈%(estimate)s estimated',
    // SNOW-1651: an SAC tour's Time line, and its Munter hint's label.
    'time-sac': '%(time)s SAC',
    'time-sac-you': '%(sac)s · %(you)s at %(munter)s',
    'time-you': '%(you)s at %(munter)s',
    'munter-label': 'M%(rate)s',
    // SNOW-1733: a linked trip's Time line, and Stop sharing's outcomes.
    'line-recorded': '%(times)s · Recorded by %(name)s',
    'line-span': '%(start)s–%(finish)s',
    'line-unshared': 'Line no longer shared.',
    'unshare-failed': "Couldn't stop sharing. Try again.",
  });
  var interpolate = self.pwaStrings.interpolate;

  var RENAME_URL_TEMPLATE = rail.dataset.routeRenameUrlTemplate || '';
  // SNOW-1733: a route's Share line and Stop sharing (lines:route_share,
  // lines:route_stop), `__UUID__`-templated.
  var SHARE_URL_TEMPLATE = rail.dataset.routeShareUrlTemplate || '';
  var STOP_URL_TEMPLATE = rail.dataset.routeStopUrlTemplate || '';
  var DELETE_URL_TEMPLATE = rail.dataset.routeDeleteUrlTemplate || '';
  var PLAN_TRIP_URL = rail.dataset.routePlanTripUrl || '';

  var nameEl = rail.querySelector('[data-route-rail-name]');
  var metaEl = rail.querySelector('[data-route-rail-meta]');
  // SNOW-1537: the kind line over the name, and the Time line.
  var eyebrowEl = rail.querySelector('#route-rail-eyebrow');
  // SNOW-1568: the link between a trip and the route saved from it.
  var linkEl = /** @type {HTMLAnchorElement|null} */ (rail.querySelector('[data-route-rail-link]'));
  var linkLabelEl = rail.querySelector('[data-route-rail-link-label]');
  var timeLineEl = /** @type {HTMLElement|null} */ (rail.querySelector('[data-route-time-line]'));
  var timeValueEl = rail.querySelector('[data-route-time-line-value]');
  var lane = rail.querySelector('[data-route-rail-lane]');
  // SNOW-1215: the profile's drawing is route_profile.js's, shared with
  // the Plan page and the trip page; the presses that place the point
  // stay here.
  var profileView = self.pwaRouteProfile
    ? self.pwaRouteProfile.mount(rail, STRINGS)
    : null;
  var actionsEl = rail.querySelector('[data-route-rail-actions]');
  var planTripEl = rail.querySelector('[data-route-rail-plan-trip]');
  // SNOW-1733: Share trip and Stop sharing, beside Share line.
  var shareRow = /** @type {HTMLElement|null} */ (
    rail.querySelector('[data-route-rail-share-item]')
  );
  var shareTripRow = /** @type {HTMLElement|null} */ (
    rail.querySelector('[data-route-rail-share-trip-item]')
  );
  var stopRow = /** @type {HTMLElement|null} */ (
    rail.querySelector('[data-route-rail-stop-item]')
  );
  // Hugo, 2026-12-09: Download GPX and Send to Suunto, each present only
  // behind its flag.
  var gpxEl = rail.querySelector('[data-route-rail-gpx]');
  var suuntoSendEl = /** @type {HTMLButtonElement|null} */ (
    rail.querySelector('[data-route-rail-suunto-send]')
  );
  var GPX_URL_TEMPLATE = rail.dataset.routeGpxUrlTemplate || '';
  var SUUNTO_SEND_URL_TEMPLATE = rail.dataset.routeSuuntoSendUrlTemplate || '';
  /** Whether a Send to Suunto is waiting on its answer. */
  var suuntoSending = false;
  // A trip's way on to its page (Open the trip), shown for a feature with
  // a `page_url`.
  var tripPageItem = /** @type {HTMLElement|null} */ (
    rail.querySelector('[data-route-rail-trip-page-item]')
  );
  var tripPageEl = rail.querySelector('[data-route-rail-trip-page]');
  var renameEl = rail.querySelector('[data-route-rename]');
  // SNOW-1536: the edit's two items, and Restore original's row.
  var editEl = /** @type {HTMLButtonElement|null} */ (rail.querySelector('[data-route-rail-edit]'));
  var restoreEl = /** @type {HTMLButtonElement|null} */ (rail.querySelector('[data-route-rail-restore]'));
  var restoreRow = /** @type {HTMLElement|null} */ (rail.querySelector('[data-route-rail-edited]'));
  var editRow = /** @type {HTMLElement|null} */ (rail.querySelector('[data-route-rail-edit-item]'));
  // SNOW-1741: Edit recording, in Edit route's place on a recording.
  var recordingEl = /** @type {HTMLButtonElement|null} */ (
    rail.querySelector('[data-route-rail-recording]')
  );
  var recordingRow = /** @type {HTMLElement|null} */ (
    rail.querySelector('[data-route-rail-recording-item]')
  );
  var renameInput = rail.querySelector('[data-row-rename-input]');
  var claimEl = rail.querySelector('[data-route-rail-claim]');
  // SNOW-1563: a trip's notes, under the header.
  var tripNotesEl = /** @type {HTMLElement|null} */ (rail.querySelector('[data-route-rail-trip-notes]'));
  var tourNotesEl = /** @type {HTMLElement|null} */ (rail.querySelector('[data-route-rail-tour-notes]'));
  var tourNotesTextEl = /** @type {HTMLElement|null} */ (rail.querySelector('[data-route-rail-tour-notes-text]'));
  var tourObservationsEl = rail.querySelector('[data-route-rail-tour-observations]');
  var tripNotesAddEl = /** @type {HTMLElement|null} */ (rail.querySelector('[data-route-rail-trip-notes-add]'));
  var tripNotesEditEl = /** @type {HTMLElement|null} */ (rail.querySelector('[data-route-rail-trip-notes-edit]'));
  // Hugo, 2026-11-26: Add observation, for anyone on the trip.
  var tripObserveEl = /** @type {HTMLElement|null} */ (rail.querySelector('[data-route-rail-trip-observe]'));
  /** @type {?string} The trip whose panel the report flow returns to. */
  var returnTrip = null;
  var hintEl = /** @type {HTMLElement|null} */ (rail.querySelector('[data-route-rail-hint]'));
  // The menu's Zoom to point, shown only while a point is placed.
  var zoomPointItem = /** @type {HTMLElement|null} */ (
    rail.querySelector('[data-route-rail-zoom-point-item]')
  );
  // SNOW-1146: the terrain data — every figure behind the point, FULL's on
  // a phone and opened in the card from sm up — the rows it reads, and the
  // point header's terrain slope line, which reveals it.
  var terrainEl = /** @type {HTMLElement|null} */ (rail.querySelector('[data-route-terrain]'));
  var terrainHintEl = rail.querySelector('[data-route-terrain-hint]');
  var terrainToggle = /** @type {HTMLButtonElement|null} */ (rail.querySelector('[data-route-terrain-toggle]'));
  var terrainLine = rail.querySelector('[data-route-point-card-slope]');
  var TERRAIN_URL_TEMPLATE = rail.dataset.routeTerrainUrlTemplate || '';
  // SNOW-1230: the same rows for a pending share, addressed by its token —
  // terrain data for any route someone was sent, the example route among
  // them. routes:share_terrain answers only for a token this session holds.
  var SHARE_TERRAIN_URL_TEMPLATE = rail.dataset.routeShareTerrainUrlTemplate || '';
  // SNOW-1278: and for an SAC tour not yet saved, by the tour's uuid.
  var TOUR_TERRAIN_URL_TEMPLATE = rail.dataset.routeTourTerrainUrlTemplate || '';
  var NIL_UUID = '00000000-0000-0000-0000-000000000000';

  // SNOW-1099: on a phone the rail is a bottom sheet with detents
  // (window.MapSheet.bindDetents). Bound on the first open rather than at
  // load, so the order the deferred scripts run in does not matter; null
  // without the sheet modules, and the rail is then the pinned panel alone.
  /** @type {?{open: function(): void, reset: function(): void, set: function(string): void, current: function(): (string|null)}} */
  var detents = null;
  var detentsBound = false;
  /** The URL whose terrain rows are loaded or loading, or null. */
  var terrainFor = null;
  /** The open route's terrain rows, by segment index. */
  var terrainRows = [];

  /** The open route's cursor, or null. */
  var cursor = null;
  /** Removes this rail's subscription to `cursor`. */
  var unsubscribe = null;
  /** The open route's legs, as they came off the wire. */
  var legs = [];
  /** N, the segments the open route's legs index; 0 with no legs. */
  var sampleCount = 0;
  /** The open route's readProfile result, for the cursor's point on it. */
  var currentProfile = null;
  /** Redraws the open route's lane with the day's risk marks, or null (SNOW-1723). */
  var drawProfile = null;
  /** @type {{uuid: ?string, name: string}} */
  var current = { uuid: null, token: null, upload: false, tour: null, onDevice: false, name: '', edited: false, recording: false, tripTour: false, urls: {}, pageUrl: '', tripUuid: null, bounds: null, linked: false, lineShared: false, lineRecorded: false, lineShareUrl: '', lineStopUrl: '' };
  /** The open route's feature, for the edit panel (SNOW-1536). */
  var currentFeature = null;
  /** The open route's line, for the centre button's fallback target. */
  var currentCoordinates = [];
  /** The open route's own meta line. */
  var routeMeta = '';

  /** @returns {string} The CSRF token the partial rendered. */
  function csrfToken() {
    var input = rail.querySelector('[data-route-rail-csrf] input[name="csrfmiddlewaretoken"]');
    return input ? input.value : '';
  }

  /** @param {string} message */
  function toast(message) {
    if (window.MapSheet && window.MapSheet.toast) window.MapSheet.toast(message);
  }

  /** Tell the map and any open routes panel that the list changed. */
  function announceRoutesChanged() {
    document.dispatchEvent(new CustomEvent('snowdesk:routes-changed', { detail: null }));
  }

  // SNOW-1723: map.js rated the routes against another day. draw() clears
  // the cursor line, so the placed point goes back over it.
  document.addEventListener('snowdesk:route-risk-changed', function () {
    if (rail.hidden || !drawProfile) return;
    drawProfile();
    drawCursorLine(cursor ? cursor.state().index : null);
  });

  /**
   * Draw the cursor index on the profile, or clear it.
   *
   * @param {?number} index The cursor index.
   */
  function drawCursorLine(index) {
    if (profileView) profileView.cursor(index);
  }

  /**
   * Mark the rail with whether a point is placed (SNOW-1068).
   *
   * The point header itself follows the cursor (route_point_card.js),
   * under the profile; the route's title and meta line stay (2026-10-18).
   * The mark is what static/css/map.css reads to show the point header
   * only while there is a point to read, at every width (SNOW-1351).
   *
   * @param {?number} index The cursor index; null with no point.
   */
  function paintPointMode(index) {
    var point = index !== null;
    // A point placed while the phone sheet peeks (a tap on the route's line
    // or on the profile) raises it to half, where the point header answers
    // the tap — what the hint at peek promises.
    if (point && detents && detents.current() === 'peek') detents.set('half');
    // The hint says how to place a point; once one is placed the point
    // header is the answer, so the hint goes until the point is cleared
    // (2026-10-19). PEEK is measured to the group around it, so a hidden
    // hint leaves PEEK at the profile's foot.
    if (hintEl) hintEl.hidden = point;
    if (point) rail.setAttribute('data-route-rail-point', '');
    else rail.removeAttribute('data-route-rail-point');
    // Zoom to point is offered only while there is a point to zoom to
    // (Hugo, 2026-11-27); Zoom to route is always there.
    if (zoomPointItem) zoomPointItem.hidden = !point;
  }

  /**
   * Bring the header and the cursor line in line with the cursor.
   *
   * @param {?{index?: ?number}} state
   */
  function paintState(state) {
    var index = state && typeof state.index === 'number' ? state.index : null;
    drawCursorLine(index);
    paintPointMode(index);
    paintTerrain(index);
  }

  /**
   * The sample under a viewport x on the lane, clamped to the route.
   *
   * @param {number} clientX The pointer's x.
   * @returns {?number} Null while the lane has no width.
   */
  function indexAt(clientX) {
    return profileView ? profileView.indexAt(clientX) : null;
  }

  /**
   * Fit the menu to the open route.
   *
   * The menu shows for every route: the zoom items are anyone's (SNOW-1524).
   * The other items are owner actions (`data-route-rail-owner`), shown only
   * for a route this visitor owns: a pending share and an SAC tour not yet
   * saved, with no uuid, keep the zoom items alone.
   */
  function fillMenu() {
    if (tripPageItem) tripPageItem.hidden = !current.pageUrl;
    if (tripPageEl && current.pageUrl) tripPageEl.setAttribute('href', current.pageUrl);
    // SNOW-1732: a plan holding an uploaded file edits by its URLs too.
    // SNOW-1733: and anyone on a trip shares its line by the URLs it
    // carries, so every trip a participant opens is filled the same way.
    if (current.tripTour || current.tripUuid || (!current.uuid && current.urls.edit)) {
      fillTourMenu();
      return;
    }
    var owned = !!current.uuid;
    if (actionsEl) actionsEl.hidden = false;
    rail.querySelectorAll('[data-route-rail-owner]').forEach(function (item) {
      /** @type {HTMLElement} */ (item).hidden = !owned;
    });
    if (!owned) return;
    if (current.onDevice) {
      fillDeviceMenu();
      return;
    }
    // SNOW-1733: a route has no Share trip, and Stop sharing only while
    // its line's link is live. SNOW-1743: a route with recorded times has
    // no Share line.
    if (shareRow) shareRow.hidden = current.lineRecorded;
    if (shareTripRow) shareTripRow.hidden = true;
    if (stopRow) stopRow.hidden = !current.lineShared;
    if (planTripEl && PLAN_TRIP_URL) {
      planTripEl.setAttribute(
        'href',
        PLAN_TRIP_URL + '?route=' + encodeURIComponent(current.uuid),
      );
    }
    if (gpxEl && GPX_URL_TEMPLATE) {
      gpxEl.setAttribute('href', GPX_URL_TEMPLATE.replace(NIL_UUID, current.uuid));
    }
    if (renameEl) renameEl.setAttribute('data-route-rename', current.uuid);
    if (restoreRow) restoreRow.hidden = !current.edited;
    if (recordingRow) recordingRow.hidden = !current.recording;
    if (editRow) editRow.hidden = current.recording;
    paintEditItems();
  }

  /**
   * Fit the menu to a route kept on a guest's device (SNOW-1761): Plan a
   * trip and Share line, which need an account and so go to sign-in, then
   * Rename and Delete. The routes row's own menu
   * (public/partials/_device_route_row_menu_items.html).
   */
  function fillDeviceMenu() {
    var offered = [
      '[data-route-rail-plan-trip]',
      '[data-route-rail-share]',
      '[data-route-rename]',
      '[data-route-rail-delete]',
    ].join(',');
    rail.querySelectorAll('li[data-route-rail-owner]').forEach(function (item) {
      var li = /** @type {HTMLElement} */ (item);
      li.hidden = li.getAttribute('aria-hidden') !== 'true' && !li.querySelector(offered);
    });
    if (planTripEl) planTripEl.setAttribute('href', signInUrl());
    if (renameEl) renameEl.setAttribute('data-route-rename', current.uuid || '');
  }

  /** @returns {string} The sign-in page, coming back to this map. */
  function signInUrl() {
    var url = rail.dataset.signinUrl || '';
    return window.snowdeskSigninCta ? window.snowdeskSigninCta.withNext(url) : url;
  }

  /**
   * Fit the menu to an open trip (SNOW-1562): each owner item shows only
   * when the trip's feature carried the URL it calls, so a participant
   * sees Plan a trip and Share line (and, with nothing else, the zoom
   * items) and the organiser Plan a trip, Share line, Share trip, Edit
   * route and Restore original. Stop sharing shows while the line's link
   * is live (SNOW-1733). Rename and Delete are the Trips row's.
   */
  function fillTourMenu() {
    var urls = current.urls;
    // SNOW-1743: a recorded day has no Share line.
    var sharing = !!current.lineShareUrl && !current.lineRecorded;
    if (actionsEl) actionsEl.hidden = false;
    /** @type {Array<[string, boolean]>} */
    var shown = [
      ['[data-route-rail-plan-trip]', !!urls.plan],
      ['[data-route-rail-share]', sharing],
      ['[data-route-rail-share-trip]', !!urls.share],
      ['[data-route-rail-stop]', !!current.lineStopUrl && current.lineShared],
      ['[data-route-rail-edit]', !!urls.edit && !urls.legs],
      ['[data-route-rail-recording]', !!urls.legs && !!urls.edit],
      ['[data-route-rail-restore]', !!urls.restore && current.edited],
      ['[data-route-rename]', false],
      ['[data-route-rail-delete]', false],
    ];
    var rules = rail.querySelectorAll('li[data-route-rail-owner][aria-hidden="true"]');
    rail.querySelectorAll('li[data-route-rail-owner]').forEach(function (item) {
      var li = /** @type {HTMLElement} */ (item);
      if (li.getAttribute('aria-hidden') === 'true') return;
      var visible = false;
      shown.forEach(function (entry) {
        if (li.querySelector(entry[0])) visible = entry[1];
      });
      li.hidden = !visible;
    });
    // The first rule sits under the zoom items, the second over the edit.
    if (rules[0]) /** @type {HTMLElement} */ (rules[0]).hidden = !urls.plan && !sharing;
    if (rules[1]) /** @type {HTMLElement} */ (rules[1]).hidden = !urls.edit;
    if (planTripEl && urls.plan) planTripEl.setAttribute('href', urls.plan);
    paintEditItems();
  }

  /** @returns {boolean} Whether the app is using the network. */
  function online() {
    var connectivity = window.pwaConnectivity;
    return connectivity ? connectivity.isOnline() : navigator.onLine !== false;
  }

  /**
   * Disable the edit's two items offline (SNOW-1536): each is a write the
   * server makes, and a press that cannot reach it must not look live.
   * Send to Suunto likewise (Hugo, 2026-12-09), and while a send is in
   * flight, so one press sends once.
   */
  function paintEditItems() {
    var offline = !online();
    if (editEl) editEl.disabled = offline || !window.pwaRouteEdit;
    if (recordingEl) recordingEl.disabled = offline || !window.pwaRecordingEdit;
    if (restoreEl) restoreEl.disabled = offline;
    if (suuntoSendEl) suuntoSendEl.disabled = offline || suuntoSending;
  }

  document.addEventListener('snowdesk:connectivity-changed', paintEditItems);
  // The detent the sheet stood at when Edit route opened (SNOW-1536), put
  // back when the edit ends. While the edit shows, the sheet is a form
  // panel: its `data-sheet-fit` turns the drag and drag-to-close off
  // (map_sheet.js `fitted`), and hiding it brings the detents back.
  var detentBeforeEdit = null;

  // The edit panel gave the rail back: the leader line follows again, and
  // a phone sheet goes back to where it stood.
  document.addEventListener('snowdesk:route-edit-closed', function () {
    var before = detentBeforeEdit;
    detentBeforeEdit = null;
    if (rail.hidden) return;
    if (before && detents && isSheet()) detents.set(before);
    announceRailChanged();
  });

  /** Cancel an open edit, if one is open (SNOW-1536, SNOW-1741). */
  function cancelEdit() {
    if (window.pwaRouteEdit && window.pwaRouteEdit.active()) window.pwaRouteEdit.cancel();
    if (window.pwaRecordingEdit && window.pwaRecordingEdit.active()) window.pwaRecordingEdit.cancel();
  }

  /**
   * Open the edit panel on the open route (SNOW-1536), the cut at the
   * placed point. The point is cleared: the cut takes its place, and a tap
   * on the line now moves the cut.
   */
  function startEdit() {
    var editable = !!current.uuid || !!current.urls.edit;
    if (!editable || !currentFeature || !window.pwaRouteEdit || !online()) return false;
    var index = cursor ? cursor.state().index : null;
    if (window.pwaRecordingEdit && window.pwaRecordingEdit.active()) window.pwaRecordingEdit.cancel();
    if (!window.pwaRouteEdit.start({ feature: currentFeature, index: index })) return false;
    toolOpened();
    return true;
  }

  /**
   * A tool took the panel's place (SNOW-1536, SNOW-1732): the point is
   * cleared, and on a phone the sheet rises to the tool, HALF's marker,
   * and stays there, a form panel, until the tool closes.
   */
  function toolOpened() {
    if (cursor) cursor.setIndex(null);
    if (detents && isSheet()) {
      detentBeforeEdit = detentBeforeEdit || detents.current();
      detents.set('half');
    }
    announceRailChanged();
  }

  /** @returns {boolean} Whether the open line is a recording (SNOW-1741). */
  function isRecording() {
    return current.recording || !!current.urls.legs;
  }

  /**
   * Open Edit recording on the open recording (SNOW-1741).
   *
   * @returns {boolean} Whether it opened.
   */
  function startRecording() {
    if (!isRecording() || !currentFeature || !window.pwaRecordingEdit || !online()) return false;
    if (window.pwaRouteEdit && window.pwaRouteEdit.active()) window.pwaRouteEdit.cancel();
    if (!window.pwaRecordingEdit.start({ feature: currentFeature })) return false;
    toolOpened();
    return true;
  }

  /**
   * Open the open line's edit, as its menu item would (SNOW-1732): the way
   * in from the rows, the upload cards and a map arrival. A recording
   * opens Edit recording (SNOW-1741), any other line Edit route.
   *
   * @param {string} tool "edit".
   * @returns {boolean} Whether it opened.
   */
  function openTool(tool) {
    if (rail.hidden || tool !== 'edit') return false;
    return isRecording() ? startRecording() : startEdit();
  }

  /**
   * The SAC block for a saved copy of an SAC tour (SNOW-1303), or null:
   * built by ski_tours.js, which is on the page only with the tours.
   *
   * @param {?Object} sac The copy's `sac` property, or nothing.
   * @returns {?Node}
   */
  function sacBlock(sac) {
    if (!sac || !window.pwaSkiTours || !window.pwaSkiTours.savedBlock) return null;
    return window.pwaSkiTours.savedBlock(sac);
  }

  /**
   * Put a saved SAC copy's "SAC guide ↗" pill at the end of the title, or
   * take the last route's away (SNOW-1354). An SAC tour not yet saved
   * keeps the outlined button in its claim block instead.
   *
   * @param {?Object} sac A saved copy's `sac`, or null.
   */
  function fillGuidePill(sac) {
    var title = nameEl && nameEl.parentElement;
    if (!title) return;
    title.querySelectorAll('[data-route-rail-guide]').forEach(function (el) { el.remove(); });
    var tours = window.pwaSkiTours;
    var pill = sac && tours && tours.guidePill ? tours.guidePill(sac) : null;
    if (pill) title.appendChild(pill);
  }

  /**
   * One observation's row in a tour's list, cloned from its template.
   *
   * @param {{label?: string, latitude?: number, longitude?: number}} row
   * @returns {?Node}
   */
  function observationRow(row) {
    var template = document.getElementById('route-rail-observation-template');
    if (!(template instanceof HTMLTemplateElement)) return null;
    var fragment = /** @type {DocumentFragment} */ (template.content.cloneNode(true));
    var button = fragment.querySelector('[data-trip-observation]');
    var label = fragment.querySelector('[data-trip-observation-label]');
    if (!button) return null;
    button.setAttribute('data-latitude', String(row.latitude));
    button.setAttribute('data-longitude', String(row.longitude));
    if (label) label.textContent = row.label || '';
    return fragment;
  }

  /**
   * Fill a trip's notes under the header (SNOW-1563): its notes and
   * observations, Add observation for anyone on it, and the organiser's
   * Add trip notes on a plan or Edit trip notes on a tour.
   *
   * @param {Object} props The trip feature's properties.
   */
  function fillTripNotes(props) {
    if (!tripNotesEl) return;
    var tour = current.tripTour;
    var canWrite = !!current.urls.notes;
    var canObserve = !!current.tripUuid;
    var notes = props.notes ? String(props.notes) : '';
    var rows = self.pwaRouteProfile.readJson(props.observations) || [];
    if (tourNotesTextEl) {
      tourNotesTextEl.textContent = notes;
      tourNotesTextEl.hidden = !notes;
    }
    if (tourObservationsEl) {
      var nodes = [];
      for (var i = 0; i < rows.length; i += 1) {
        var node = observationRow(rows[i]);
        if (node) nodes.push(node);
      }
      tourObservationsEl.replaceChildren.apply(tourObservationsEl, nodes);
    }
    var showList = !!notes || rows.length > 0;
    if (tourNotesEl) tourNotesEl.hidden = !showList;
    if (tripObserveEl) tripObserveEl.hidden = !canObserve;
    if (tripNotesAddEl) tripNotesAddEl.hidden = tour || !canWrite;
    if (tripNotesEditEl) tripNotesEditEl.hidden = !tour || !canWrite;
    tripNotesEl.hidden = !showList && !canWrite && !canObserve;
  }

  /**
   * Ask map.js to read a trip again and open its panel on it.
   *
   * @param {string} uuid The trip's uuid.
   */
  function returnToTrip(uuid) {
    document.dispatchEvent(
      new CustomEvent('snowdesk:trip-panel-return', { detail: { trip: uuid } }),
    );
  }

  /**
   * Add observation (Hugo, 2026-11-26): the report flow with the open
   * trip on it, framed on its line, coming back to this panel.
   *
   * @returns {boolean} Whether the flow started.
   */
  function addObservation() {
    var uuid = current.tripUuid;
    var reports = window.pwaReportSheet;
    if (rail.hidden || !uuid || !reports || typeof reports.openForm !== 'function') return false;
    var frame = current.bounds;
    // The panel gives the map to the placing step; it is opened again on
    // the way back, read afresh. `returning`, so the map keeps the trip
    // and its day meanwhile (SNOW-1579).
    close({ returning: true });
    // Deferred past the click, as the Trip notes sheet's is, so the
    // click-outside close every sheet has does not take it.
    setTimeout(function () {
      returnTrip = uuid;
      reports.openForm({
        trip: uuid,
        frame: frame,
        onCancel: function () {
          returnTrip = null;
          returnToTrip(uuid);
        },
      });
    }, 0);
    return true;
  }

  // The report sheet closing, after a report or with the form abandoned:
  // back to the trip's panel.
  var reportSheet = document.getElementById('report-sheet');
  if (reportSheet && typeof MutationObserver === 'function') {
    new MutationObserver(function () {
      if (!reportSheet.hidden || !returnTrip) return;
      var uuid = returnTrip;
      returnTrip = null;
      returnToTrip(uuid);
    }).observe(reportSheet, { attributes: true, attributeFilter: ['hidden'] });
  }

  /**
   * A box [west, south, east, north] of four finite numbers, or null.
   *
   * @param {*} value
   * @returns {?number[]}
   */
  function validBounds(value) {
    if (!Array.isArray(value) || value.length !== 4) return null;
    var box = value.map(Number);
    return box.every(Number.isFinite) ? box : null;
  }

  /** Open the Trip notes sheet on the open trip (SNOW-1563). */
  function openTripNotes() {
    var url = current.urls.notes || '';
    var match = /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/.exec(url);
    if (!url || !match || !window.pwaTripNotes) return;
    window.pwaTripNotes.open(url, match[0]);
  }

  /**
   * Seat a pending share's Save control, or empty the slot.
   *
   * @param {?Node} node The control map.js built, or null.
   */
  function fillClaim(node) {
    if (!claimEl) return;
    claimEl.replaceChildren();
    claimEl.hidden = !node;
    if (node) claimEl.appendChild(node);
  }

  /**
   * An SAC tour's facts for the subtitle, its guide time left out
   * (SNOW-1537: the panel's subtitle shows no time on any route).
   * `formatMetaLine` itself still writes a guide time when handed one.
   *
   * @param {?Object} sac A tour's properties or a copy's `sac`, or null.
   * @returns {?{grade: string}} Null with no SAC facts.
   */
  function sacGradeOnly(sac) {
    var facts = self.pwaRouteProfile.readJson(sac);
    if (!facts || typeof facts !== 'object') return null;
    return { grade: facts.grade ? String(facts.grade) : '' };
  }

  /**
   * Fill or hide the link row (SNOW-1568): "Skied on <day>" on a route
   * saved from a trip, "The route" on that trip, for the route's owner
   * alone — the server sends `skied_on_trip` and `saved_route_url` to
   * nobody else.
   *
   * @param {Object<string, any>} props The open feature's properties.
   * @param {?{kind?: string, day?: string}} provenance Its provenance.
   * @returns {void}
   */
  function fillLinkRow(props, provenance) {
    if (!linkEl || !linkLabelEl) return;
    var href = '';
    var label = '';
    var tripUuid = typeof props.skied_on_trip === 'string' ? props.skied_on_trip : '';
    var day = provenance && typeof provenance.day === 'string' ? provenance.day : '';
    if (tripUuid && day) {
      href = '?trip=' + encodeURIComponent(tripUuid);
      label = interpolate(STRINGS['skied-on'], { day: day });
      linkEl.dataset.tripUuid = tripUuid;
    } else if (typeof props.saved_route_url === 'string' && props.saved_route_url) {
      href = props.saved_route_url;
      label = STRINGS['the-route'];
      delete linkEl.dataset.tripUuid;
    }
    linkEl.hidden = !href;
    linkEl.setAttribute('href', href || '#');
    linkLabelEl.textContent = label;
  }

  // "Skied on …" opens the trip in place when the map can, as a Trips row
  // does; the href is the same arrival for a new tab or no map.
  if (linkEl) {
    linkEl.addEventListener('click', function (event) {
      var uuid = linkEl.dataset.tripUuid;
      var opener = window.pwaTripOpener;
      if (!uuid || !opener || event.metaKey || event.ctrlKey || event.shiftKey) return;
      event.preventDefault();
      opener.open(uuid);
    });
  }

  /**
   * Write the Time line (SNOW-1537), or hide it for a route with no time.
   *
   * SNOW-1651: an SAC tour with no recorded time reads SAC's guide time
   * and, for a reader with a pace of their own, theirs: "4h00m SAC ·
   * 5h00m at M4.2", the rate as the Munter hint cloned from
   * #route-rail-munter-hint-template (one rail, so one id).
   *
   * @param {string} text The line's value, '' for none.
   * @param {?{before: string, munter: string, after: string}} [sac]
   *   `sacTimeLine`'s parts, used when `text` is ''.
   */
  function fillTimeLine(text, sac) {
    if (!timeValueEl) return;
    timeValueEl.textContent = text;
    if (!text && sac) {
      timeValueEl.append(sac.before);
      var hint = sac.munter ? munterHint(sac.munter) : null;
      if (hint) timeValueEl.append(hint, sac.after);
    }
    if (timeLineEl) timeLineEl.hidden = !timeValueEl.textContent;
  }

  /**
   * The Munter hint, labelled with a rate, or null with no template.
   *
   * @param {string} label "M4.2".
   * @returns {?DocumentFragment}
   */
  function munterHint(label) {
    var template = /** @type {HTMLTemplateElement|null} */ (
      document.getElementById('route-rail-munter-hint-template')
    );
    if (!template) return null;
    var hint = /** @type {DocumentFragment} */ (template.content.cloneNode(true));
    var term = hint.querySelector('.glossary-term');
    if (term) term.textContent = label;
    return hint;
  }

  /**
   * Fill and show the rail for one route.
   *
   * @param {{geometry?: {coordinates?: Array}, properties?: object}} feature
   *   The route feature from the routes GeoJSON cache.
   * @param {{claim?: ?Node}} [options]
   *   `claim` is a pending share's Save control, seated in the identity
   *   block.
   * @returns {boolean} Whether the rail opened.
   */
  function open(feature, options) {
    var railCore = self.pwaRouteRailCore;
    if (!feature || !self.pwaElevationProfileCore || !railCore || !profileView) return false;
    var props = feature.properties || {};

    cancelEdit();
    if (unsubscribe) unsubscribe();
    unsubscribe = null;
    cursor = null;

    var opts = options || {};
    current = {
      uuid: props.uuid ? String(props.uuid) : null,
      token: props.token ? String(props.token) : null,
      // SNOW-1542: an upload carried in from the GPX Explorer, not saved
      // yet. It has no terrain rows until it is, so it offers none.
      upload: props.upload === true || props.upload === 'true',
      tour: props.tour && props.tour_uuid ? String(props.tour_uuid) : null,
      // SNOW-1761: a guest's, kept on their device.
      onDevice: props.on_device === true || props.on_device === 'true',
      name: props.name || STRINGS.untitled,
      // SNOW-1536: offers Restore original.
      edited: props.edited === true || props.edited === 'true',
      // SNOW-1741: an uploaded route, which offers Edit recording.
      recording: !!props.uuid && props.source === 'GPX',
      // SNOW-1562: a tour, its panel driven by the URLs its feature carries.
      tripTour: props.trip_kind === 'tour',
      // SNOW-1563: a plan's too, which carry Trip notes alone.
      urls: self.pwaRouteProfile.readJson(props.urls) || {},
      // Hugo, 2026-11-26: the trip, for Add observation, and its box,
      // which the placing step frames.
      tripUuid: typeof props.trip_uuid === 'string' && props.trip_uuid ? props.trip_uuid : null,
      bounds: validBounds(self.pwaRouteProfile.readJson(props.bounds)),
      // A trip's page, for Open the trip (Hugo, 2026-11-25).
      pageUrl: typeof props.page_url === 'string' ? props.page_url : '',
      // SNOW-1733: a line opened from its own link, read-only, with Save a
      // copy in the claim slot; and the reader's own line's link: Share
      // line's and Stop sharing's URLs (a route's are templated on the
      // rail, a trip's ride on its feature) and whether it is live.
      linked: !!props.line_token,
      lineShared: props.line_shared === true || props.line_shared === 'true',
      // SNOW-1743: a line with a recorded time offers no Share line.
      lineRecorded: props.line_recorded === true || props.line_recorded === 'true',
      lineShareUrl: '',
      lineStopUrl: '',
    };
    if (!current.linked) {
      if (typeof props.line_share_url === 'string') {
        current.lineShareUrl = props.line_share_url;
        current.lineStopUrl = typeof props.line_stop_url === 'string' ? props.line_stop_url : '';
      } else if (current.uuid && !current.tripTour) {
        current.lineShareUrl = SHARE_URL_TEMPLATE
          ? SHARE_URL_TEMPLATE.replace('__UUID__', current.uuid)
          : '';
        current.lineStopUrl = STOP_URL_TEMPLATE
          ? STOP_URL_TEMPLATE.replace('__UUID__', current.uuid)
          : '';
      }
    }
    currentFeature = feature;
    // A pending share carries the same slope record as an owned route
    // (the server builds both with one function), and the point card reads
    // its terrain from it — so it is read for both. The map's rule that a
    // pending line draws no slope is the map's alone.
    var read = self.pwaRouteProfile.read(feature);
    var slope = read.slope;
    legs = read.legs;
    sampleCount = read.sampleCount;
    if (sampleCount > 0 && self.pwaRouteCursorCore) {
      cursor = self.pwaRouteCursorCore.createRouteCursor(sampleCount);
      unsubscribe = cursor.subscribe(paintState);
    } else {
      legs = [];
      sampleCount = 0;
    }

    var coordinates = feature.geometry && feature.geometry.coordinates;
    currentCoordinates = Array.isArray(coordinates) ? coordinates : [];
    var profile = read.profile;

    nameEl.textContent = current.name;
    fillGuidePill(props.tour ? null : props.sac);
    routeMeta = railCore.formatMetaLine(
      {
        distance_m: props.distance_m,
        ascent_m: props.ascent_m,
        descent_m: props.descent_m,
        // SNOW-1537: no time of any kind here — neither the elapsed time
        // (the Time line has it) nor SAC's guide time. SAC's grade stays:
        // a tour's own, or a saved copy's `sac` (SNOW-1303).
        sac: sacGradeOnly(props.tour ? props : props.sac || null),
      },
      STRINGS,
    );
    if (metaEl) metaEl.textContent = routeMeta;
    // Nested properties may arrive JSON-encoded (a feature MapLibre handed
    // back); route_profile.js's one reader parses them.
    var readJson = self.pwaRouteProfile.readJson;
    var provenance = readJson(props.provenance);
    if (eyebrowEl) {
      // SNOW-1568: every trip names its day, "Trip · Sat 14 Mar", in the
      // server's own words, so it never reads as a route.
      eyebrowEl.textContent = props.trip_label
        ? String(props.trip_label)
        : railCore.eyebrow(provenance, STRINGS);
    }
    fillLinkRow(props, provenance);
    fillTimeLine(
      // SNOW-1733: a recorded trip opened from its own link has its times
      // and who recorded it, formatted by the server.
      props.recorded
        ? railCore.formatRecordedLine(readJson(props.recorded), STRINGS)
        : railCore.formatTimeLine(
          { timing_summary: readJson(props.timing_summary), estimate_s: props.estimate_s },
          STRINGS,
        ),
      // SNOW-1651: a tour's own properties, or a saved copy's `sac`.
      railCore.sacTimeLine(props.tour ? props : readJson(props.sac), STRINGS),
    );
    currentProfile = profile;
    // SNOW-994: no cursor, no index space for the rides either.
    var lifts = sampleCount > 0 ? read.lifts || [] : [];
    // SNOW-1537: nor for the stops, which select a segment.
    var stops = sampleCount > 0 ? read.stops || [] : [];
    // SNOW-1723: kept, so a change of day redraws the lane with its marks.
    drawProfile = function () {
      if (!current) return;
      var riskCore = self.pwaRouteRiskCore;
      var classes = riskCore && window.pwaRouteRisk && current.uuid
        ? window.pwaRouteRisk.classesFor(current.uuid)
        : [];
      profileView.draw(
        profile, legs, sampleCount, read.spanM, current.name, lifts, stops,
        // Classes of another length are of another copy of the line.
        classes.length === sampleCount && sampleCount > 0 ? riskCore.ranges(classes) : [],
      );
    };
    drawProfile();
    // SNOW-1064: the point header follows the rail's cursor.
    if (window.pwaRoutePointCard) {
      if (cursor) {
        window.pwaRoutePointCard.attach({
          cursor: cursor,
          slope: slope,
          coordinates: coordinates,
          profile: profile,
          sampleCount: sampleCount,
          lifts: lifts,
        });
      } else {
        window.pwaRoutePointCard.detach();
      }
    }
    fillMenu();
    fillTripNotes(props);
    // SNOW-1278: a SAC tour not yet saved has a Save of its own too.
    // SNOW-1303: a copy of one — saved, or a share not yet claimed — keeps
    // SAC's facts and guide above whatever control the share brings.
    // SNOW-1733: and a line opened from its own link has Save a copy.
    var claim = props.pending || props.tour || current.linked ? opts.claim || null : null;
    var sac = props.tour ? null : sacBlock(props.sac);
    if (sac && claim) {
      var both = document.createDocumentFragment();
      both.append(sac, claim);
      fillClaim(both);
    } else {
      fillClaim(sac || claim);
    }
    paintState(cursor ? cursor.state() : null);

    // SNOW-1307: an SAC tour not yet saved draws its profile in SAC's
    // colours (main.css), as the map draws its line.
    rail.toggleAttribute('data-route-tour', Boolean(current.tour));
    rail.hidden = false;
    if (mapEl) mapEl.setAttribute('data-route-rail-open', '');
    resetTerrain();
    bindSheet();
    if (detents) detents.open();
    fillTerrainToggle();
    announceRailChanged();
    return true;
  }

  /**
   * Hide the rail and drop its cursor.
   *
   * The point is cleared FIRST, while every subscriber is still
   * listening, so the map (map.js's bindRouteCursor) clears its dot. That
   * covers the rail's own ×, Escape and backdrop closes, none of which the
   * map sees.
   *
   * SNOW-1579: `{returning: true}` is a close the panel comes back from —
   * its Add observation — announced as such, so the map keeps the trip
   * and its day rather than treating the close as the reader leaving.
   *
   * @param {{returning?: boolean}} [options]
   */
  function close(options) {
    var returning = !!options && options.returning === true;
    cancelEdit();
    currentFeature = null;
    if (cursor) cursor.setIndex(null);
    if (window.pwaRoutePointCard) window.pwaRoutePointCard.detach();
    if (unsubscribe) unsubscribe();
    unsubscribe = null;
    cursor = null;
    legs = [];
    sampleCount = 0;
    currentProfile = null;
    drawProfile = null;
    routeMeta = '';
    fillTimeLine('');
    fillClaim(null);
    paintPointMode(null);
    rail.hidden = true;
    if (mapEl) mapEl.removeAttribute('data-route-rail-open');
    if (detents) detents.reset();
    rail.removeAttribute('data-route-terrain-open');
    resetTerrain();
    announceRailChanged(returning ? { returning: true } : null);
  }

  // ---- the phone sheet (SNOW-1099) ---------------------------------------

  /** Bind the rail's detents once, if the sheet modules are on the page. */
  function bindSheet() {
    if (detentsBound) return;
    detentsBound = true;
    var sheet = window.MapSheet;
    if (!sheet || typeof sheet.bindDetents !== 'function') return;
    detents = sheet.bindDetents(rail, { onClose: close });
    if (!detents || !terrainEl || typeof MutationObserver !== 'function') return;
    // The terrain rows load the first time the sheet reaches FULL for a
    // route, never before: most opens never go there. Leaving FULL puts the
    // sheet's scroll back at the top; map.css hides the data below full.
    // FULL is reserved (data-detents-reserved, 2026-10-31): a tap on the
    // panel or a drag never reaches it, only the terrain slope line does.
    // The open mark still follows the detent, so a drag DOWN from FULL
    // closes the data as the line would.
    new MutationObserver(function () {
      if (rail.getAttribute('data-detent') === 'full') {
        rail.setAttribute('data-route-terrain-open', '');
        loadTerrain();
      } else {
        rail.removeAttribute('data-route-terrain-open');
        rail.scrollTop = 0;
      }
      paintTerrainToggle();
    }).observe(rail, { attributes: true, attributeFilter: ['data-detent'] });
  }

  // ---- the terrain data (SNOW-1146) ---------------------------------------
  //
  // The point debug readout staff had on a phone's FULL detent (SNOW-1099),
  // now every owner's, on a phone and from sm up, revealed from the point
  // header's TERRAIN SLOPE line. Every figure is a terrain_detail row's own
  // (routes:terrain, the rows /_route-terrain/ shows staff), for the
  // segment under the point, so the two cannot disagree.

  /**
   * Whether the terrain data is showing. One mark,
   * `data-route-terrain-open`, on both sides of the breakpoint: a phone
   * sheet sets it at FULL and clears it below, the card sets it on a
   * press, so the state survives a rotation or a resize across 640px.
   *
   * @returns {boolean}
   */
  function terrainShown() {
    return rail.hasAttribute('data-route-terrain-open');
  }

  /**
   * Bring a phone sheet into line with the open mark after the panel
   * crosses the breakpoint: data opened in the desktop card needs the
   * sheet at FULL, where map.css shows it. The other way needs nothing,
   * since the card reads the mark the sheet left.
   */
  function reconcileTerrain() {
    if (rail.hidden || !detents || !isSheet()) return;
    if (terrainShown() && rail.getAttribute('data-detent') !== 'full') detents.set('full');
    paintTerrainToggle();
  }

  window.addEventListener('resize', reconcileTerrain);

  /** Mark the terrain slope line expanded while the data shows. */
  function paintTerrainToggle() {
    if (terrainToggle) terrainToggle.setAttribute('aria-expanded', String(terrainShown()));
  }

  /**
   * Show or hide the terrain data. A phone sheet steps between FULL and
   * HALF, the detents either side of it; from sm up the card opens it in
   * place. Only a route with a terrain endpoint has rows to show.
   *
   * @param {boolean} show
   */
  function showTerrain(show) {
    if (!terrainEl || !terrainUrl()) return;
    if (show) rail.setAttribute('data-route-terrain-open', '');
    else rail.removeAttribute('data-route-terrain-open');
    if (isSheet() && detents) detents.set(show ? 'full' : 'half');
    if (show) loadTerrain();
    paintTerrainToggle();
  }

  /**
   * Seat the terrain slope line's toggle for the route just opened: shut,
   * and pressable only for a route with rows to fetch.
   */
  function fillTerrainToggle() {
    var available = !!(terrainEl && terrainUrl());
    if (available) rail.removeAttribute('data-route-terrain-unavailable');
    else rail.setAttribute('data-route-terrain-unavailable', '');
    if (terrainToggle) terrainToggle.disabled = !available;
    rail.removeAttribute('data-route-terrain-open');
    paintTerrainToggle();
  }

  // The whole line is the target, its label included; the button inside it
  // carries the keyboard and the accessible state, and its own press
  // bubbles here.
  if (terrainLine) {
    terrainLine.addEventListener('click', function () {
      if (rail.hidden || rail.hasAttribute('data-route-terrain-unavailable')) return;
      showTerrain(!terrainShown());
    });
  }

  /** Forget the previous route's terrain rows. */
  function resetTerrain() {
    terrainFor = null;
    terrainRows = [];
    paintTerrain(null);
  }

  /**
   * Where the open route's terrain rows come from: routes:terrain for an
   * owned route (by uuid), routes:share_terrain for a pending share (by
   * token, SNOW-1230), routes:ski_tour_terrain for an SAC tour (by the
   * tour's uuid, SNOW-1278), or '' when none applies. A guest's own route
   * has none: `loadTerrain` asks window.pwaSavedRoutes (SNOW-1761).
   *
   * @returns {string}
   */
  function terrainUrl() {
    // SNOW-1562: a tour's rows, from the URL its feature carries; and
    // SNOW-1733: a linked line's, by its token (lines:terrain).
    if (current.tripTour || current.linked) return current.urls.terrain || '';
    if (current.uuid && TERRAIN_URL_TEMPLATE) {
      return TERRAIN_URL_TEMPLATE.replace(NIL_UUID, encodeURIComponent(current.uuid));
    }
    if (current.token && !current.upload && SHARE_TERRAIN_URL_TEMPLATE) {
      return SHARE_TERRAIN_URL_TEMPLATE.replace('__TOKEN__', encodeURIComponent(current.token));
    }
    if (current.tour && TOUR_TERRAIN_URL_TEMPLATE) {
      return TOUR_TERRAIN_URL_TEMPLATE.replace(NIL_UUID, encodeURIComponent(current.tour));
    }
    return '';
  }

  /**
   * Fetch the open route's terrain rows, once per route, the first time
   * they are shown.
   */
  function loadTerrain() {
    var kept = current.onDevice && window.pwaSavedRoutes ? current.uuid : null;
    var url = kept || terrainUrl();
    if (!terrainEl || !url) return;
    if (terrainFor === url) return;
    terrainFor = url;
    var asking = kept
      ? window.pwaSavedRoutes.terrain(kept).then(function (rows) { return { rows: rows }; })
      : fetch(url, { credentials: 'same-origin' })
        .then(function (resp) { return resp.ok ? resp.json() : { rows: [] }; });
    asking
      .then(function (body) {
        // The route may have closed or changed while the rows loaded.
        if (terrainFor !== url) return;
        terrainRows = body && Array.isArray(body.rows) ? body.rows : [];
        paintTerrain(cursor ? cursor.state().index : null);
      })
      .catch(function () {
        // The data reads "–" without the rows; the next reveal retries.
        if (terrainFor === url) terrainFor = null;
      });
  }

  /**
   * Whether a value is a finite number.
   *
   * @param {*} value
   * @returns {boolean}
   */
  function isFigure(value) {
    return typeof value === 'number' && isFinite(value);
  }

  /**
   * An angle in degrees ("20.1°"), or "–" for one that is not known.
   *
   * @param {*} value
   * @returns {string}
   */
  function terrainDegrees(value) {
    return isFigure(value) ? interpolate(STRINGS['terrain-deg'], { value: value }) : '–';
  }

  /**
   * A bearing with its eight-point compass name ("NW · 308°").
   *
   * @param {*} degrees
   * @returns {string}
   */
  function terrainBearing(degrees) {
    if (!isFigure(degrees)) return '–';
    return interpolate(STRINGS['terrain-bearing'], {
      compass: STRINGS['compass-' + (Math.round(degrees / 45) % 8)],
      value: degrees,
    });
  }

  /**
   * A span between two figures, the unit on the second ("2822 → 2829.2 m").
   *
   * @param {*} from
   * @param {*} to
   * @param {string} unit The unit string, `%(value)s` its placeholder.
   * @param {function(number): (string|number)} [format] Writes each figure.
   * @returns {string}
   */
  function terrainSpan(from, to, unit, format) {
    if (!isFigure(from) || !isFigure(to)) return '–';
    var write = format || function (value) { return value; };
    return interpolate(STRINGS['terrain-span'], {
      from: write(from),
      to: interpolate(unit, { value: write(to) }),
    });
  }

  /**
   * Metres as kilometres to two places, the profile's own precision.
   *
   * @param {number} metres
   * @returns {string}
   */
  function inKm(metres) {
    return (metres / 1000).toFixed(2);
  }

  /**
   * How far the track points from the fall line, 0–180°: 0 straight down
   * it, 90 across it, 180 straight up it.
   *
   * @param {*} bearing
   * @param {*} aspect
   * @returns {string}
   */
  function terrainOffFallLine(bearing, aspect) {
    if (!isFigure(bearing) || !isFigure(aspect)) return '–';
    var delta = Math.abs(bearing - aspect) % 360;
    return terrainDegrees(Math.round(delta > 180 ? 360 - delta : delta));
  }

  /**
   * Fill the terrain data for the segment under the point; every field
   * reads "–" with no point, or before the rows arrive. The track
   * gradient is the smoothed one, and "–" where it was rejected.
   *
   * @param {?number} index
   */
  function paintTerrain(index) {
    if (!terrainEl) return;
    var row = index === null ? null : terrainRows[index] || null;
    if (terrainHintEl) /** @type {HTMLElement} */ (terrainHintEl).hidden = index !== null;
    var values = !row ? {} : {
      sample: interpolate(STRINGS['terrain-of'], { index: row.i, count: terrainRows.length }),
      km: isFigure(row.length_m)
        ? terrainSpan(row.from_m, row.from_m + row.length_m, STRINGS['unit-km'], inKm)
        : '–',
      heights: terrainSpan(row.ele_from_m, row.ele_to_m, STRINGS['unit-m']),
      aspect: terrainBearing(row.aspect_deg),
      angle: terrainDegrees(row.angle_deg),
      bearing: terrainBearing(row.bearing_deg),
      track: row.track_gradient_rejected ? '–' : terrainDegrees(row.track_gradient_deg),
      fall: terrainOffFallLine(row.bearing_deg, row.aspect_deg),
    };
    Array.prototype.forEach.call(
      terrainEl.querySelectorAll('[data-route-terrain-field]'),
      function (cell) {
        var value = values[cell.getAttribute('data-route-terrain-field')];
        cell.textContent = value || '–';
      },
    );
  }

  /**
   * Tell the leader line (route_leader.js) the rail opened, closed or was
   * refilled, so it follows the new cursor or clears (SNOW-1019).
   *
   * @param {?{returning: boolean}} [detail] SNOW-1579: a close the panel
   *   comes back from (`close({returning: true})`); null otherwise.
   */
  function announceRailChanged(detail) {
    document.dispatchEvent(
      new CustomEvent('snowdesk:route-rail-changed', { detail: detail || null }),
    );
  }

  /**
   * Whether the rail is showing as the phone's bottom sheet rather than the
   * panel pinned top-left: it rests at a detent, which only happens on a
   * phone (map_sheet.js's bindDetents sets data-detent, and map.css gives it
   * a position only below 640px).
   *
   * @returns {boolean}
   */
  function isSheet() {
    if (!rail.hasAttribute('data-detent')) return false;
    if (typeof window.matchMedia !== 'function') return true;
    return !window.matchMedia('(min-width: 640px)').matches;
  }

  /**
   * The leader line's stop on this panel, in viewport px.
   *
   * A notch on the panel's BOTTOM EDGE, directly below the profile's
   * cursor line (SNOW-1068): the panel is pinned top-left, so the leader
   * runs up from the map's dot and stops at the card, in line with the
   * cursor line above. The x is placed by share like the line itself.
   *
   * @returns {?{x: number, y: number}} Null with no cursor index, or while
   *   the rail is hidden.
   */
  function cursorPoint() {
    if (!cursor || rail.hidden || !(sampleCount > 0)) return null;
    var index = cursor.state().index;
    if (index === null) return null;
    var laneRect = lane.getBoundingClientRect();
    var fraction = (index + 0.5) / sampleCount;
    var box = rail.getBoundingClientRect();
    return {
      x: laneRect.left + fraction * laneRect.width,
      // SNOW-1099: on a phone the panel is a sheet BELOW the dot, so the
      // leader stops on its top edge instead.
      y: isSheet() ? box.top : box.bottom,
    };
  }

  // ---- presses ----------------------------------------------------------

  /**
   * The sample a press on the lane places, or null when it is not on the
   * profile's top line.
   *
   * @param {{clientX: number, clientY: number}} event The pointer event.
   * @returns {?number}
   */
  function outlineIndexAt(event) {
    if (!cursor || !(sampleCount > 0) || !currentProfile) return null;
    var rect = lane.getBoundingClientRect();
    if (!(rect.width > 0)) return null;
    var fraction = Math.min(1, Math.max(0, (event.clientX - rect.left) / rect.width));
    var on = self.pwaRouteRailCore.onOutline(
      currentProfile,
      fraction,
      event.clientY - rect.top,
      rect.height,
      OUTLINE_TOLERANCE_PX,
    );
    return on ? indexAt(event.clientX) : null;
  }

  // A tap on the profile's top line places the point at that distance
  // (2026-10-02); a drag anywhere on it scrubs (below). The target is the line, loosely — OUTLINE_TOLERANCE_PX
  // either side — not the whole lane: a tap down in the fill by the ticks
  // sending the point somewhere was unexpected.
  lane.addEventListener('click', function (event) {
    if (swallowClick) {
      swallowClick = false;
      return;
    }
    // SNOW-1537: a pause mark takes the tap first.
    if (selectStopAt(event)) return;
    var index = outlineIndexAt(event);
    if (index !== null) placePoint(index);
  });

  /**
   * Place an ordinary point: any stop selected gives way to it, so the
   * point header shows the terrain (SNOW-1537).
   *
   * @param {number} index The segment.
   */
  function placePoint(index) {
    if (!cursor) return;
    var card = window.pwaRoutePointCard;
    if (card && card.selectStop) card.selectStop(null);
    cursor.setIndex(index);
  }

  /**
   * Select the stop whose pause mark a tap is on (SNOW-1537): the cursor
   * moves to its segment and the point header shows the stop card.
   *
   * @param {{clientX: number, clientY: number}} event The tap.
   * @returns {boolean} Whether the tap was on a mark.
   */
  function selectStopAt(event) {
    if (!cursor || !(sampleCount > 0) || !currentProfile || !profileView.stopAt) return false;
    var stop = profileView.stopAt(event.clientX, event.clientY, STOP_TOLERANCE_PX);
    if (!stop) return false;
    var index = self.pwaRouteRailCore.stopIndex(stop, currentProfile, sampleCount);
    if (index === null) return false;
    var card = window.pwaRoutePointCard;
    if (card && card.selectStop) card.selectStop(stop, index);
    else cursor.setIndex(index);
    return true;
  }

  /**
   * The press being tracked for a scrub: which pointer, where it went
   * down, and whether it has moved far enough sideways to be one.
   *
   * @type {?{id: number, x: number, dragging: boolean}}
   */
  var press = null;
  /** Set by a scrub's end, so the click it ends with places nothing more. */
  var swallowClick = false;

  // A press anywhere on the lane — on the line or down in the fill — that
  // moves DRAG_PX sideways scrubs the point along the profile. A press
  // that never moves that far is left to the click above.
  lane.addEventListener('pointerdown', function (event) {
    if (!cursor || !(sampleCount > 0)) return;
    // One finger scrubs: a second landing mid-scrub, a right-click or a
    // pen's barrel button starts nothing.
    if (press && press.dragging && press.id !== event.pointerId) return;
    if (event.isPrimary === false || event.button !== 0) return;
    press = { id: event.pointerId, x: event.clientX, dragging: false };
    swallowClick = false;
  });

  lane.addEventListener('pointermove', function (event) {
    if (!press || press.id !== event.pointerId) return;
    // A press released off the lane before it became a scrub never sent
    // this lane its pointerup (capture is taken only once it IS one), so
    // a move with no button held ends it here.
    if (!press.dragging && event.buttons === 0) {
      press = null;
      return;
    }
    if (!press.dragging) {
      if (Math.abs(event.clientX - press.x) <= DRAG_PX) return;
      press.dragging = true;
      lane.style.cursor = 'ew-resize';
      if (lane.setPointerCapture) {
        try {
          lane.setPointerCapture(event.pointerId);
        } catch (_err) {
          // A synthetic or already-released pointer cannot be captured.
        }
      }
    }
    var index = indexAt(event.clientX);
    if (index !== null && cursor) placePoint(index);
  });

  // Once a scrub has started, the finger owns the profile until it lifts:
  // `pan-y` alone lets a later upward drift start a scroll, which cancels
  // the pointer mid-scrub. Chrome fires pointermove before touchmove, so
  // the press is already a scrub by the time this runs.
  lane.addEventListener(
    'touchmove',
    function (event) {
      if (press && press.dragging && event.cancelable) event.preventDefault();
    },
    { passive: false },
  );

  /**
   * End the tracked press; a scrub swallows the click it ends with.
   *
   * @param {PointerEvent} event The pointer event.
   */
  function endPress(event) {
    if (!press || press.id !== event.pointerId) return;
    swallowClick = press.dragging;
    press = null;
  }
  lane.addEventListener('pointerup', endPress);
  // Only the lane's own capture ending ends the press. A touch is
  // implicitly captured by what it landed on — a leg's path — and taking
  // the capture for the lane fires that path's lostpointercapture, which
  // bubbles here mid-scrub.
  lane.addEventListener('lostpointercapture', function (event) {
    if (event.target === lane) endPress(event);
  });
  lane.addEventListener('pointercancel', function (event) {
    endPress(event);
    swallowClick = false;
  });

  // A mouse shows the pointer where a click would place the point, and a
  // sideways arrow over the rest of the profile, where a drag scrubs.
  lane.addEventListener('mousemove', function (event) {
    if (press && press.dragging && press.id !== event.pointerId) return;
    if (!cursor || !(sampleCount > 0)) {
      lane.style.cursor = '';
      return;
    }
    var onStop = profileView.stopAt
      ? profileView.stopAt(event.clientX, event.clientY, STOP_TOLERANCE_PX) !== null
      : false;
    lane.style.cursor = onStop || outlineIndexAt(event) !== null ? 'pointer' : 'ew-resize';
  });
  lane.addEventListener('mouseleave', function () {
    lane.style.cursor = '';
  });

  // ---- actions ----------------------------------------------------------

  /**
   * Hand a link to the platform, saying a copied one or a failure.
   *
   * @param {string} endpoint Where the link is asked for: it answers
   *   `{"url": …}` (static/js/share.js `createShare`).
   * @param {string} [title] The share sheet's title.
   * @param {Function} [made] Called once the link exists.
   */
  function shareLink(endpoint, title, made) {
    if (!endpoint || !window.pwaShare) return;
    window.pwaShare
      .createShare(endpoint, csrfToken())
      .then(function (url) {
        if (made) made();
        window.pwaTelemetry?.emit('map.route.shared', {});
        return window.pwaShare.shareOrCopy(url, title);
      })
      .then(function (outcome) {
        if (outcome === 'copied') toast(STRINGS['share-copied']);
        else if (outcome === 'failed') toast(STRINGS['share-failed']);
      })
      .catch(function () {
        toast(STRINGS['share-failed']);
      });
  }

  /**
   * Record on the open line, and its feature, whether its link is live,
   * so Stop sharing shows (or goes) without a refetch, and a reopen from
   * the map's cache agrees.
   *
   * @param {boolean} live
   */
  function markLineShared(live) {
    current.lineShared = live;
    var props = currentFeature && currentFeature.properties;
    if (props) props.line_shared = live;
    fillMenu();
  }

  /**
   * Share line (SNOW-1733): the open line's one permanent link, titled
   * with its name. The same link every time; a stopped one turns on again.
   */
  function share() {
    if (current.onDevice) {
      window.location.assign(signInUrl());
      return;
    }
    shareLink(current.lineShareUrl, current.name, function () {
      markLineShared(true);
    });
  }

  /** Share trip (SNOW-1562): the trip's own link, the organiser's. */
  function shareTrip() {
    shareLink(current.urls.share || '');
  }

  /** Stop sharing (SNOW-1733): turn the open line's link off. */
  function stopSharing() {
    if (!current.lineStopUrl) return;
    fetch(current.lineStopUrl, {
      method: 'POST',
      headers: { 'X-CSRFToken': csrfToken() },
      credentials: 'same-origin',
    })
      .then(function (resp) {
        if (!resp.ok) throw new Error('stop failed');
        markLineShared(false);
        toast(STRINGS['line-unshared']);
      })
      .catch(function () {
        toast(STRINGS['unshare-failed']);
      });
  }

  /** Confirm, then delete the open route. */
  function remove() {
    if (!current.uuid || !DELETE_URL_TEMPLATE) return;
    var question = interpolate(
      STRINGS[current.onDevice ? 'delete-device-confirm' : 'delete-confirm'],
      { name: current.name },
    );
    if (!window.confirm(question)) return;
    var send = window.pwaSavedRoutes ? window.pwaSavedRoutes.request : fetch;
    send(DELETE_URL_TEMPLATE.replace('__UUID__', current.uuid), {
      method: 'POST',
      headers: { 'HX-Request': 'true', 'X-CSRFToken': csrfToken() },
    })
      .then(function (resp) {
        if (!resp.ok) throw new Error('route delete ' + resp.status);
        close();
        announceRoutesChanged();
      })
      .catch(function () {
        toast(STRINGS['delete-failed']);
      });
  }

  /**
   * Put Send to Suunto's answer, a server-rendered toast already visible,
   * into the page's `#suunto-send-toast`. htmx's own swap where the page
   * loads htmx (the map does), which announces `htmx:load` on what it
   * settles; by hand otherwise, announcing the same event, so either way
   * static/js/overlays.js arms the toast's auto-dismiss.
   *
   * @param {string} html The toast suunto:send answered.
   */
  function showSuuntoToast(html) {
    var slot = document.getElementById('suunto-send-toast');
    if (!slot) return;
    if (typeof htmx !== 'undefined' && typeof htmx.swap === 'function') {
      htmx.swap(slot, html, { swapStyle: 'innerHTML', ignoreTitle: true });
      return;
    }
    slot.innerHTML = html;
    Array.prototype.forEach.call(slot.children, function (child) {
      child.dispatchEvent(
        new CustomEvent('htmx:load', { bubbles: true, detail: { elt: child } }),
      );
    });
  }

  /**
   * Send the open route to the reader's Suunto account (Hugo, 2026-12-09):
   * the routes row's Send to Suunto, posted by hand because the rail
   * renders no `hx-*`. Whatever Suunto made of it, the server answers a
   * toast; a request that fails outright gets the row's own "Not sent".
   */
  function sendToSuunto() {
    var uuid = current.uuid;
    if (!uuid || !SUUNTO_SEND_URL_TEMPLATE || suuntoSending || !online()) return;
    suuntoSending = true;
    paintEditItems();
    fetch(SUUNTO_SEND_URL_TEMPLATE.replace(NIL_UUID, uuid), {
      method: 'POST',
      headers: { 'HX-Request': 'true', 'X-CSRFToken': csrfToken() },
    })
      .then(function (resp) {
        if (!resp.ok) throw new Error('suunto send ' + resp.status);
        return resp.text();
      })
      .then(showSuuntoToast)
      .catch(function () {
        toast(STRINGS['suunto-failed']);
      })
      .then(function () {
        suuntoSending = false;
        paintEditItems();
      });
  }

  // Bound on the rail, so it runs before overflow_menu.js's document-level
  // listener closes the menu out from under the item that was pressed.
  rail.addEventListener('click', function (event) {
    var target = /** @type {Element} */ (event.target);
    if (!target || !target.closest) return;
    if (target.closest('[data-route-rail-close]')) {
      // The × always closes the route (2026-10-02): the point header's
      // wheel is what clears a point and keeps the route.
      close();
      return;
    }
    // Zoom to route and Zoom to point (Hugo, 2026-11-27): map.js owns the
    // camera, so the rail asks, naming what to zoom to and passing the line.
    var zoomTarget = target.closest('[data-route-rail-centre]')
      ? 'route'
      : target.closest('[data-route-rail-zoom-point]') ? 'point' : null;
    if (zoomTarget) {
      document.dispatchEvent(
        new CustomEvent('snowdesk:route-rail-centre', {
          detail: { coordinates: currentCoordinates, target: zoomTarget },
        }),
      );
      return;
    }
    if (target.closest('[data-route-rail-share]')) {
      share();
      return;
    }
    if (target.closest('[data-route-rail-share-trip]')) {
      shareTrip();
      return;
    }
    if (target.closest('[data-route-rail-stop]')) {
      stopSharing();
      return;
    }
    // Hugo, 2026-11-26: Add observation, for anyone on the trip.
    if (target.closest('[data-action="route-rail-trip-observe"]')) {
      addObservation();
      return;
    }
    // SNOW-1563: Add / Edit trip notes, and a trip's observation rows.
    if (target.closest('[data-action="route-rail-trip-notes"]')) {
      openTripNotes();
      return;
    }
    var observation = target.closest('[data-trip-observation]');
    if (observation) {
      var lat = parseFloat(observation.getAttribute('data-latitude') || '');
      var lon = parseFloat(observation.getAttribute('data-longitude') || '');
      if (window.pwaRowFocus && !isNaN(lat) && !isNaN(lon)) {
        window.pwaRowFocus.reveal({
          overlay: window.pwaCommunityReportsOverlay,
          coordinates: [lon, lat],
        });
      }
      return;
    }
    if (target.closest('[data-route-rail-suunto-send]')) {
      sendToSuunto();
      return;
    }
    if (target.closest('[data-route-rail-delete]')) {
      remove();
      return;
    }
    if (target.closest('[data-route-rail-edit]')) {
      startEdit();
      return;
    }
    if (target.closest('[data-route-rail-recording]')) {
      startRecording();
      return;
    }
    if (target.closest('[data-route-rail-restore]')) {
      if (!window.pwaRouteEdit || !online()) return;
      // SNOW-1562: a tour restores through its own URL; SNOW-1732: so
      // does a plan holding an uploaded file.
      if (!current.uuid && current.urls.restore) {
        window.pwaRouteEdit.restore('', current.urls);
      } else if (current.uuid) {
        window.pwaRouteEdit.restore(current.uuid);
      }
      return;
    }
    // A placed point hides the title the rename edits, so it clears first.
    if (target.closest('[data-route-rename]') && cursor) cursor.setIndex(null);
    if (window.pwaRowRenameCommit && current.uuid) {
      window.pwaRowRenameCommit.handleClick(event, {
        uuidAttribute: 'data-route-rename',
        urlTemplate: RENAME_URL_TEMPLATE,
        csrfToken: csrfToken,
        onCommitted: function () {
          // inline_rename.js restored the label with the OLD text before
          // the write; the input still holds what was committed.
          var name = renameInput ? renameInput.value.trim() : '';
          if (name) {
            current.name = name;
            nameEl.textContent = name;
          }
          announceRoutesChanged();
        },
        onFailed: function () {
          toast(STRINGS['rename-failed']);
        },
      });
    }
  });

  // ---- lifetime ---------------------------------------------------------

  // Escape clears a placed point first, and closes the rail on the next
  // one — but
  // only an Escape nothing else was open to take. The sheets close on Escape from their own document listeners
  // (map_sheet.js), and overflow_menu.js takes one in the capture phase
  // for an open menu, so by the time this listener runs the surface that
  // Escape was meant for may already be shut. Whether anything was open
  // is therefore read BEFORE any of them run, on the window's capture
  // phase, and acted on after, on the document's bubble phase. An Escape
  // typed into a field (the rail's own rename) belongs to the field.
  //
  // SNOW-1335: the flyouts registered with window.pwaMapOverlays (the
  // layers menu, zoom, the calendar, the alerts card, the help menu, the
  // legend) carry neither attribute and close on their own listeners, so
  // one Escape used to close the flyout AND clear the point or the route.
  // The registry already knows what is open; the rail reads it and stays
  // out of it (docs/decisions/the-route-rail-keeps-its-own-lifetime.md).
  var escapeWasTaken = false;
  window.addEventListener('keydown', function (event) {
    if (event.key !== 'Escape') return;
    var target = /** @type {Element} */ (event.target);
    var overlays = window.pwaMapOverlays;
    escapeWasTaken = !!(
      (target && target.closest && target.closest('input, textarea, select'))
      || document.querySelector('[data-overlay]:not([hidden])')
      || document.querySelector('[data-overflow-open]')
      || (overlays && overlays.openNames().length > 0)
    );
  }, true);
  document.addEventListener('keydown', function (event) {
    if (event.key !== 'Escape' || escapeWasTaken || rail.hidden) return;
    // SNOW-1536: an open edit is cancelled first, and keeps the route.
    if (window.pwaRouteEdit && window.pwaRouteEdit.active()) {
      window.pwaRouteEdit.cancel();
      return;
    }
    if (window.pwaRecordingEdit && window.pwaRecordingEdit.active()) {
      window.pwaRecordingEdit.cancel();
      return;
    }
    // SNOW-1064: a point placed on the route clears first, as the point
    // header's wheel does, and keeps the route; the next Escape closes it.
    if (cursor && cursor.state().index !== null) {
      cursor.setIndex(null);
      return;
    }
    close();
  });

  // SNOW-1019: the panel's height changes with its CONTENT as well as with
  // the window — a point header, a long name wrapping to two lines. The change is announced for the leader line (which redraws)
  // and map.js (which re-checks the cursor's dot is not now under the
  // panel).
  if (typeof window.ResizeObserver === 'function') {
    new window.ResizeObserver(function () {
      if (rail.hidden) return;
      document.dispatchEvent(new CustomEvent('snowdesk:route-rail-resized', { detail: null }));
    }).observe(rail);
  }

  window.pwaRouteRail = Object.freeze({
    open: open,
    close: close,
    isOpen: function () { return !rail.hidden; },
    // Hugo, 2026-11-26: the open trip's Add observation, for the Trips row.
    addObservation: addObservation,
    // SNOW-1741: Edit route or Edit recording, from a row, a card or an arrival.
    openTool: openTool,
    cursor: function () { return cursor; },
    // SNOW-1230: which route is open, for the example walkthrough — a
    // pending share's token (null for an owned route) and how many
    // segments its cursor runs over.
    token: function () { return rail.hidden ? null : current.token; },
    sampleCount: function () { return sampleCount; },
    cursorPoint: cursorPoint,
    isSheet: isSheet,
    element: rail,
  });
}());
