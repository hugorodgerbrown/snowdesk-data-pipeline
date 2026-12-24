/*
 * static/js/route_edit.js — the route edit panel's DOM half (SNOW-1536):
 * remove a route's start or its end, from the route panel.
 *
 * templates/includes/_route_edit_panel.html sits inside the route panel
 * (_route_rail.html), hidden. The menu's Edit route calls `start` with the
 * open route's Feature and its placed point; the panel shows in the
 * route panel's place (route_rail.js marks it `data-route-rail-editing`,
 * static/css/map.css swaps the two) and draws the route's profile again
 * with the cut over it (route_profile.js `edit`). All the arithmetic —
 * where the cut opens, the 150 m snap, the figures — is
 * route_edit_core.js's; all the copy is the panel's strings template.
 *
 * THE CUT. A boundary between two of the profile's segments. It moves by
 * a drag that starts anywhere on the lane and follows the pointer through
 * document-level pointermove and pointerup, so a finger may leave the
 * lane and keep dragging; by a tap on the lane; and by a tap on the
 * route's line on the map, which map.js's tapOpenRoute hands here
 * (`moveCutToIndex`) while the panel is open. Within 150 m of a changeover
 * it snaps there: the handle fills, the chip names the changeover, and a
 * phone ticks (navigator.vibrate) the first time each snap engages.
 *
 * THE MAP. While the panel is open the part to remove is drawn over the
 * route's line as a dashed red line (`routes-edit-removed`), so the owner
 * sees on the ground what goes. Its colour is CUT_COLOUR, main.css's
 * --color-route-cut: MapLibre paint takes a literal.
 *
 * REMOVING posts `{side, cut_m}` to routes:edit. The panel closes, and the
 * Feature the server answers is announced (`snowdesk:route-edited`), which
 * map.js puts into its routes cache and reopens the route panel on; then
 * `snowdesk:routes-changed` with `edited`, so the map waits for the new
 * terrain walk and an open routes list re-reads. The toast says "Start
 * removed" or "End removed", with an Undo that posts the answer's
 * `previous_kept` back as `{kept}`, and its `previous_marks` (SNOW-1741,
 * a recording's lift and join marks) as `{marks}`. Restore original
 * (`restore`, from the menu) posts routes:restore and toasts "Original
 * route restored" with the same Undo, which brings the marks back too.
 *
 * OFFLINE. Every write needs the network, so the apply button is disabled
 * while window.pwaConnectivity says the app is not using it, and
 * route_rail.js disables the menu's two items on the same answer.
 *
 * Publishes (frozen `window.pwaRouteEdit`):
 *
 *   start({feature, index})  — open the panel for an owned route's
 *                              Feature, the cut at the placed segment
 *                              `index` (or null); false when the route has
 *                              no profile to cut
 *   cancel()                 — close it, changing nothing
 *   active()                 — whether it is open
 *   moveCutToIndex(index)    — move the cut to a segment, as a tap on the
 *                              route's line does
 *   restore(uuid, urls?)     — put an edited route's original back
 *
 * A TOUR (SNOW-1562) is addressed by URL, never by a route uuid: its
 * feature carries `urls.edit` and `urls.restore` (apps/trips/views.py
 * `_tour_urls`), which `start` and `restore` use in place of the route
 * endpoints' templates. The writes answer the same Feature shape.
 */

(function routeEditInit() {
  'use strict';

  var panel = /** @type {HTMLElement|null} */ (document.querySelector('[data-route-edit]'));
  if (!panel) return;
  var rail = /** @type {HTMLElement|null} */ (panel.closest('[data-route-rail]'));

  /** main.css --color-route-cut, for MapLibre's paint. */
  var CUT_COLOUR = '#b42318';
  var SOURCE_ID = 'routes-edit-removed';
  var LAYER_ID = 'routes-edit-removed';
  var NIL_UUID = '00000000-0000-0000-0000-000000000000';
  /** How long a phone's tick is when the cut snaps, ms. */
  var SNAP_TICK_MS = 10;

  // Server-translated copy; the literals are the English fallback.
  var STRINGS = self.pwaStrings.read('route-edit-strings-template', {
    'unit-m': '%(value)s m',
    'unit-km': '%(value)s km',
    'lane-label': 'Elevation profile of %(name)s',
    'figure-km': '%(value)skm',
    'figure-m': '%(value)sm',
    'remove-km': 'Remove %(km)s km',
    'snap-top': 'Snapped to the top of the climb',
    'snap-bottom': 'Snapped to the bottom of the descent',
    'removed-start': 'Start removed',
    'removed-end': 'End removed',
    restored: 'Original route restored',
    undo: 'Undo',
    'edit-failed': "That edit couldn't be saved. Try again.",
    untitled: 'Untitled route',
  });
  var interpolate = self.pwaStrings.interpolate;

  var EDIT_URL_TEMPLATE = panel.dataset.routeEditUrlTemplate || '';
  var RESTORE_URL_TEMPLATE = panel.dataset.routeRestoreUrlTemplate || '';

  var view = self.pwaRouteProfile ? self.pwaRouteProfile.mount(panel, STRINGS) : null;
  var lane = view ? view.lane : null;
  var holder = lane ? lane.parentElement : null;
  var nameEl = panel.querySelector('[data-route-edit-name]');
  var hintEl = /** @type {HTMLElement|null} */ (panel.querySelector('[data-route-edit-hint]'));
  var snapEl = /** @type {HTMLElement|null} */ (panel.querySelector('[data-route-edit-snap]'));
  var snapTextEl = panel.querySelector('[data-route-edit-snap-text]');
  var applyEl = /** @type {HTMLButtonElement|null} */ (
    panel.querySelector('[data-action="route-edit-apply"]')
  );

  /**
   * The open edit, or null.
   *
   * @type {?{uuid: string, editUrl: string, name: string, coordinates: Array, profile: object,
   *   sampleCount: number, spanM: number, lineM: number, lifts: Array,
   *   breaks: Array<number>, layout: {gaps: Array<number>, endsM: Array<number>},
   *   changeovers: Array, side: 'start'|'end', boundary: number,
   *   snapped: ?{boundary: number, kind: string}, busy: boolean}}
   */
  var edit = null;
  /** The pointer dragging the cut, or null. */
  var dragId = null;

  /**
   * The edit and Restore endpoints for one route or tour (SNOW-1562).
   *
   * @param {string} uuid A route's uuid, or '' for a tour.
   * @param {?{edit?: string, restore?: string}} [urls] A tour's own URLs.
   * @returns {{edit: string, restore: string}} '' where there is none.
   */
  function endpointsFor(uuid, urls) {
    if (urls && (urls.edit || urls.restore)) {
      return { edit: urls.edit || '', restore: urls.restore || '' };
    }
    var id = encodeURIComponent(uuid || '');
    return {
      edit: uuid && EDIT_URL_TEMPLATE ? EDIT_URL_TEMPLATE.replace(NIL_UUID, id) : '',
      restore: uuid && RESTORE_URL_TEMPLATE ? RESTORE_URL_TEMPLATE.replace(NIL_UUID, id) : '',
    };
  }

  /** @returns {string} The CSRF token the route panel rendered. */
  function csrfToken() {
    var input = rail && rail.querySelector('[data-route-rail-csrf] input[name="csrfmiddlewaretoken"]');
    return input ? /** @type {HTMLInputElement} */ (input).value : '';
  }

  /** @returns {boolean} Whether the app is using the network. */
  function online() {
    var connectivity = window.pwaConnectivity;
    return connectivity ? connectivity.isOnline() : navigator.onLine !== false;
  }

  /**
   * @param {string} message
   * @param {{label: string, onPress: function(): void}} [action]
   */
  function toast(message, action) {
    if (window.MapSheet && window.MapSheet.toast) {
      window.MapSheet.toast(message, action ? { action: action } : undefined);
    }
  }

  /**
   * A distance as the table writes it: "4.6km".
   *
   * @param {number} metres
   * @returns {string}
   */
  function km(metres) {
    return interpolate(STRINGS['figure-km'], { value: (metres / 1000).toFixed(1) });
  }

  /**
   * A height as the table writes it, to the nearest 10 m: "1,330m", or a
   * dash for an unknown one.
   *
   * @param {?number} metres
   * @returns {string}
   */
  function height(metres) {
    if (typeof metres !== 'number' || !Number.isFinite(metres)) return '–';
    var rounded = Math.round(metres / 10) * 10;
    return interpolate(STRINGS['figure-m'], { value: rounded.toLocaleString() });
  }

  // ---- the map's dashed line ------------------------------------------------

  /** @returns {any} The MapLibre map, or null before it exists. */
  function getMap() {
    return (window.snowdeskMapState && window.snowdeskMapState.map) || null;
  }

  /**
   * Draw the part to remove on the map, or clear it.
   *
   * One line per stretch it touches (SNOW-1732), so the dashes never run
   * across a kept line's gap.
   *
   * @param {?Array<Array<Array<number>>>} lines [lon, lat] lines, or null.
   */
  function paintMap(lines) {
    var map = getMap();
    if (!map || typeof map.getSource !== 'function') return;
    var drawn = (lines || []).filter(function (line) { return line.length >= 2; });
    var data = {
      type: 'FeatureCollection',
      features: drawn.map(function (line) {
        return { type: 'Feature', properties: {}, geometry: { type: 'LineString', coordinates: line } };
      }),
    };
    var source = map.getSource(SOURCE_ID);
    if (source) {
      source.setData(data);
      return;
    }
    if (!lines || typeof map.addSource !== 'function') return;
    try {
      map.addSource(SOURCE_ID, { type: 'geojson', data: data });
      map.addLayer({
        id: LAYER_ID,
        type: 'line',
        source: SOURCE_ID,
        layout: { 'line-cap': 'round', 'line-join': 'round' },
        paint: {
          'line-color': CUT_COLOUR,
          'line-width': 3.5,
          'line-dasharray': [1, 1.6],
        },
      });
    } catch (_err) {
      // A style still loading takes no source; the next move draws it.
    }
  }

  // ---- drawing ----------------------------------------------------------------

  /** Bring the panel in line with the edit: the lane, the chip, the table. */
  function paint() {
    if (!edit) return;
    var core = self.pwaRouteEditCore;
    if (view) {
      view.edit({
        side: edit.side,
        boundary: edit.boundary,
        snapped: edit.snapped,
        changeovers: edit.changeovers,
      });
    }
    panel.querySelectorAll('input[name="route-edit-side"]').forEach(function (input) {
      var radio = /** @type {HTMLInputElement} */ (input);
      radio.checked = radio.value === edit.side;
    });
    var snapped = edit.snapped;
    if (snapEl && snapTextEl) {
      snapEl.hidden = !snapped;
      snapTextEl.textContent = snapped
        ? STRINGS[snapped.kind === 'top' ? 'snap-top' : 'snap-bottom']
        : '';
    }
    if (hintEl) hintEl.hidden = !!snapped;

    var parts = core.split(
      edit.profile, edit.boundary, edit.sampleCount, edit.spanM, edit.side, edit.lifts,
      edit.layout,
    );
    ['removing', 'keeping'].forEach(function (name) {
      var row = panel.querySelector('[data-route-edit-row="' + name + '"]');
      var figures = parts[name];
      if (!row) return;
      row.querySelectorAll('[data-route-edit-figure]').forEach(function (cell) {
        var field = cell.getAttribute('data-route-edit-figure');
        cell.textContent = field === 'distance'
          ? km(figures.distanceM)
          : height(field === 'ascent' ? figures.ascentM : figures.descentM);
      });
    });
    if (applyEl) {
      applyEl.textContent = interpolate(STRINGS['remove-km'], {
        km: (parts.removing.distanceM / 1000).toFixed(1),
      });
      applyEl.disabled = edit.busy || !online();
    }

    // SNOW-1732: the metres Apply sends, so the dashed part is what goes.
    var cutM = core.previewMetres(edit.boundary, edit.sampleCount, edit.lineM, edit.layout);
    paintMap(
      edit.side === 'start'
        ? core.sliceLines(edit.coordinates, 0, cutM, edit.breaks)
        : core.sliceLines(edit.coordinates, cutM, edit.lineM, edit.breaks),
    );
  }

  /**
   * Move the cut, snapping it, and tick a phone when a snap engages.
   *
   * @param {number} boundary
   */
  function moveCut(boundary) {
    if (!edit) return;
    var core = self.pwaRouteEditCore;
    var clamped = core.clampBoundary(
      boundary, edit.sampleCount, edit.side, edit.lineM, edit.layout,
    );
    if (clamped === null) return;
    var next = core.snap(
      clamped, edit.changeovers, edit.sampleCount, edit.spanM, edit.side, edit.lineM, edit.layout,
    );
    var was = edit.snapped;
    if (next.snapped && (!was || was.boundary !== next.snapped.boundary)) {
      if (navigator.vibrate) navigator.vibrate(SNAP_TICK_MS);
    }
    edit.boundary = next.boundary;
    edit.snapped = next.snapped;
    paint();
  }

  /**
   * The boundary under a viewport x on the lane, or null.
   *
   * @param {number} clientX
   * @returns {?number}
   */
  function boundaryAtX(clientX) {
    if (!edit || !lane) return null;
    var rect = lane.getBoundingClientRect();
    if (!(rect.width > 0)) return null;
    return self.pwaRouteEditCore.boundaryAt((clientX - rect.left) / rect.width, edit.sampleCount);
  }

  // ---- lifetime ---------------------------------------------------------------

  /**
   * Open the panel for one owned route.
   *
   * @param {{feature: {geometry?: {coordinates?: Array}, properties?: object}, index?: ?number}} context
   * @returns {boolean} Whether it opened.
   */
  function start(context) {
    var core = self.pwaRouteEditCore;
    var feature = context && context.feature;
    var props = (feature && feature.properties) || {};
    // SNOW-1562: a tour has no uuid; its feature carries its edit URL, as
    // a plan holding an uploaded file's does (SNOW-1732).
    var tourUrls = !props.uuid && self.pwaRouteProfile
      ? self.pwaRouteProfile.readJson(props.urls) || null
      : null;
    var editUrl = endpointsFor(props.uuid ? String(props.uuid) : '', tourUrls).edit;
    if (!core || !view || !editUrl || !self.pwaRouteProfile) return false;
    var read = self.pwaRouteProfile.read(feature);
    // SNOW-1732: a kept line with gaps is cut in kept metres.
    var layout = { gaps: read.gaps || [], endsM: read.stretchEndsM || [] };
    // Too short to keep MIN_KEPT_M from either end: nothing to offer.
    if (!core.canEdit(read.sampleCount, read.profile.distanceM, layout)
      || !read.profile.hasElevation) {
      return false;
    }
    var coordinates = feature.geometry && Array.isArray(feature.geometry.coordinates)
      ? feature.geometry.coordinates
      : [];
    var name = props.name || STRINGS.untitled;
    var boundary = core.initialBoundary(
      context.index === undefined ? null : context.index,
      read.sampleCount,
    );
    edit = {
      uuid: props.uuid ? String(props.uuid) : '',
      editUrl: editUrl,
      name: name,
      coordinates: coordinates,
      profile: read.profile,
      sampleCount: read.sampleCount,
      spanM: read.spanM,
      lineM: read.profile.distanceM,
      breaks: read.breaks || [],
      layout: layout,
      // SNOW-1736: the rides, in the profile's metres, whose climb neither
      // Removing nor Keeping counts.
      lifts: read.lifts,
      changeovers: core.changeovers(read.legs),
      side: core.initialSide(boundary, read.sampleCount),
      boundary: boundary,
      snapped: null,
      busy: false,
    };
    if (nameEl) nameEl.textContent = name;
    view.draw(read.profile, read.legs, read.sampleCount, read.spanM, name);
    panel.hidden = false;
    if (rail) rail.setAttribute('data-route-rail-editing', '');
    moveCut(boundary);
    return true;
  }

  /** Close the panel, changing nothing. */
  function cancel() {
    if (!edit) return;
    edit = null;
    dragId = null;
    if (view) view.edit(null);
    panel.hidden = true;
    if (rail) rail.removeAttribute('data-route-rail-editing');
    paintMap(null);
    document.dispatchEvent(new CustomEvent('snowdesk:route-edit-closed', { detail: null }));
  }

  /**
   * The route's segment a tap on its line picked: the cut goes to the
   * boundary before it, as on the lane.
   *
   * @param {number} index
   */
  function moveCutToIndex(index) {
    if (!edit || !Number.isFinite(index)) return;
    moveCut(index);
  }

  // ---- writes -----------------------------------------------------------------

  /**
   * POST one write and hand on the Feature it answers.
   *
   * @param {string} url
   * @param {?object} body
   * @returns {Promise<{feature: object, previous_kept: Array<number>, previous_marks: ?object}>}
   */
  function post(url, body) {
    return fetch(url, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken() },
      body: body ? JSON.stringify(body) : '',
    }).then(function (resp) {
      if (!resp.ok) throw new Error('route edit ' + resp.status);
      return resp.json();
    }).then(function (answer) {
      var feature = Object.assign({}, answer);
      delete feature.previous_kept;
      delete feature.previous_marks;
      return {
        feature: feature,
        previous_kept: answer.previous_kept,
        previous_marks: answer.previous_marks || null,
      };
    });
  }

  /**
   * Show the edited route: map.js reopens the panel on it, and the routes
   * list and the map's terrain wait hear of the change.
   *
   * @param {object} feature
   */
  function landed(feature) {
    document.dispatchEvent(new CustomEvent('snowdesk:route-edited', { detail: { feature: feature } }));
    document.dispatchEvent(new CustomEvent('snowdesk:routes-changed', { detail: { edited: true } }));
  }

  /**
   * Put the route back to a window of its original: the toast's Undo.
   *
   * @param {string} editUrl The route's or tour's edit endpoint.
   * @param {Array<number>} kept
   * @param {?object} [marks] The marks it carried (SNOW-1741); left out,
   *   the route keeps the ones it has.
   */
  function undo(editUrl, kept, marks) {
    if (!editUrl || !Array.isArray(kept)) return;
    /** @type {{kept: Array<number>, marks?: object}} */
    var body = { kept: kept };
    if (marks) body.marks = marks;
    post(editUrl, body)
      .then(function (answer) { landed(answer.feature); })
      .catch(function () { toast(STRINGS['edit-failed']); });
  }

  /**
   * The toast after a write, with its Undo.
   *
   * @param {string} message
   * @param {string} editUrl Where Undo posts.
   * @param {Array<number>} kept The window Undo returns to.
   * @param {?object} [marks] The marks Undo returns to (SNOW-1741).
   */
  function toastWithUndo(message, editUrl, kept, marks) {
    toast(message, {
      label: STRINGS.undo,
      onPress: function () { undo(editUrl, kept, marks); },
    });
  }

  /** Remove the part the panel shows. */
  function apply() {
    if (!edit || edit.busy || !edit.editUrl || !online()) return;
    var current = edit;
    current.busy = true;
    paint();
    var body = {
      side: current.side,
      cut_m: self.pwaRouteEditCore.cutMetres(current.boundary, current.lineM, current.layout),
    };
    post(current.editUrl, body)
      .then(function (answer) {
        if (edit === current) cancel();
        landed(answer.feature);
        toastWithUndo(
          STRINGS[current.side === 'start' ? 'removed-start' : 'removed-end'],
          current.editUrl,
          answer.previous_kept,
          answer.previous_marks,
        );
      })
      .catch(function () {
        current.busy = false;
        if (edit === current) paint();
        toast(STRINGS['edit-failed']);
      });
  }

  /**
   * Put an edited route's original back: the menu's Restore original.
   *
   * @param {string} uuid A route's uuid, or '' for a tour.
   * @param {?{edit?: string, restore?: string}|string} [urls] A tour's
   *   own URLs (SNOW-1562), or its Restore URL alone.
   */
  function restore(uuid, urls) {
    var given = typeof urls === 'string' ? { restore: urls } : urls || null;
    var endpoints = endpointsFor(uuid, given);
    if (!endpoints.restore || !online()) return;
    post(endpoints.restore, null)
      .then(function (answer) {
        landed(answer.feature);
        // Undo posts to the edit endpoint: the route's, or the tour's own
        // URL off the Feature the Restore answered.
        var props = (answer.feature && answer.feature.properties) || {};
        var answered = self.pwaRouteProfile ? self.pwaRouteProfile.readJson(props.urls) : null;
        var editUrl = endpoints.edit || (answered && answered.edit) || '';
        toastWithUndo(STRINGS.restored, editUrl, answer.previous_kept, answer.previous_marks);
      })
      .catch(function () { toast(STRINGS['edit-failed']); });
  }

  // ---- presses ----------------------------------------------------------------

  panel.addEventListener('click', function (event) {
    var target = /** @type {Element} */ (event.target);
    if (!target || !target.closest) return;
    if (target.closest('[data-route-edit-cancel], [data-action="route-edit-cancel"]')) {
      cancel();
      return;
    }
    if (target.closest('[data-action="route-edit-apply"]')) apply();
  });

  panel.addEventListener('change', function (event) {
    var target = /** @type {HTMLInputElement} */ (event.target);
    if (!edit || !target || target.name !== 'route-edit-side') return;
    edit.side = target.value === 'end' ? 'end' : 'start';
    moveCut(edit.boundary);
  });

  if (holder) {
    // A press anywhere on the lane moves the cut there and starts a drag;
    // the drag follows the pointer off the lane until it lifts.
    holder.addEventListener('pointerdown', function (event) {
      if (!edit || event.isPrimary === false || event.button !== 0) return;
      dragId = event.pointerId;
      event.preventDefault();
      var boundary = boundaryAtX(event.clientX);
      if (boundary !== null) moveCut(boundary);
    });
  }

  document.addEventListener('pointermove', function (event) {
    if (dragId === null || event.pointerId !== dragId || !edit) return;
    var boundary = boundaryAtX(event.clientX);
    if (boundary !== null && boundary !== edit.boundary) moveCut(boundary);
  });

  /** @param {PointerEvent} event */
  function endDrag(event) {
    if (event.pointerId === dragId) dragId = null;
  }
  document.addEventListener('pointerup', endDrag);
  document.addEventListener('pointercancel', endDrag);

  // Going offline mid-edit greys the Remove button out; coming back
  // restores it.
  document.addEventListener('snowdesk:connectivity-changed', function () {
    if (edit) paint();
  });

  window.pwaRouteEdit = Object.freeze({
    start: start,
    cancel: cancel,
    active: function () { return edit !== null; },
    moveCutToIndex: moveCutToIndex,
    restore: restore,
  });
}());
