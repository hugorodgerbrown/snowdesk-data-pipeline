/*
 * static/js/recording_edit.js — Edit recording's DOM half (SNOW-1741): one
 * place to edit a recorded day, from the route panel.
 *
 * templates/includes/_recording_edit_panel.html sits inside the route panel
 * (_route_rail.html), hidden, beside the edit panel. The menu's Edit
 * recording calls `start` with the open line's Feature; the panel shows in
 * the route panel's place (this module marks it `data-route-rail-editing`,
 * as route_edit.js does, and static/css/map.css swaps the two) and reads
 * the day's pieces from the server: routes:legs for a route, the feature's
 * `urls.legs` for a trip (apps/trips/views.py `_tour_urls`). The rows, the
 * actions and the body Save posts are recording_edit_core.js's; the copy
 * is the panel's strings template.
 *
 * THE LIST. One row per leg, in order along the day, cloned from
 * #recording-edit-row-template. A tap on a row, or on its leg on the map,
 * selects it and its neighbours (core `select`). With nothing selected the
 * foot shows the shown legs' totals, Cancel and Save; with legs selected
 * it swaps for "2 selected ×" and Lift · Combine · Hide (Run and Show in
 * their places when the selection asks). Every action changes the panel
 * and the map at once and writes nothing.
 *
 * THE MAP. While the panel is open every leg is drawn over the map
 * (`recording-edit`): runs in the route's fuchsia, lifts as the lift's
 * dashed grey, hidden legs faint and dashed. With legs selected they are
 * drawn at full strength and every other leg at SELECTION_FADE
 * (route_drawing_core.js), design rule 8; the line underneath fades too
 * (map.js answers `snowdesk:recording-edit-changed`). A tap on a leg is
 * taken here (`claims`, which map.js asks first). The two END HANDLES
 * stand at the first and last shown legs; dragging one snaps to a leg's
 * edge and trims the day (core `trim`).
 *
 * SAVE posts `{kept, marks}` to the edit endpoint (core `payload`). The
 * panel closes, the Feature the server answers is announced as an edit's
 * is (`snowdesk:route-edited`, then `snowdesk:routes-changed` with
 * `edited`), and the toast says "Recording saved" with an Undo that posts
 * the answer's `previous_kept` and `previous_marks` back. Cancel and
 * Escape discard everything. Restore original stays in the menu.
 *
 * SAVE AS LINE (SNOW-1743). Under Lift · Combine · Hide, full width: the
 * selected legs, as the panel shows them now (core `lineFromSelection`),
 * posted as `{stretches, label}` to the owner's save-line endpoint
 * (routes:save_line by the route's uuid, or the trip feature's
 * `urls.save_line`). The panel's own edits are neither posted nor
 * changed. On 201 the selection clears, the panel stays open,
 * `snowdesk:routes-changed` announces `uploaded` (so Saved › Routes and
 * the map read the routes again and wait for the line's terrain) and the
 * notice says "Line saved" with View. View waits through
 * window.pwaRouteOpener.whenReady until the map holds the line, then
 * opens it with `open`; with edits not yet saved it asks first, since
 * opening another line closes this panel, and asks again if they changed
 * while it waited. Nothing opens once this edit has closed. A 409 says the routes limit has been reached, and
 * nothing else changes.
 *
 * ENTRY POINTS. The rail's menu calls `start` through route_rail.js. The
 * Saved rows and the upload cards hold links carrying `data-open-tool`
 * ("edit") with `data-open-route` or `data-open-trip`; routes.js and
 * trips_panel.js hand a press on one to `handleToolClick`, which opens the
 * line's sheet on this map and then its edit, or falls back to the map
 * arrival (`?route=<uuid>&tool=edit`) map.js answers.
 *
 * OFFLINE. Save needs the network, so it is disabled while
 * window.pwaConnectivity says the app is not using it.
 *
 * Publishes (frozen `window.pwaRecordingEdit`):
 *
 *   start({feature})          — open the panel for an owned recording;
 *                               false when it has nowhere to read legs
 *   cancel()                  — close it, writing nothing
 *   active()                  — whether it is open
 *   claims(event)             — take a map tap on a leg while open
 *   openTool(spec)            → Promise<boolean>: open a line's sheet, then
 *                               its edit
 *   handleToolClick(event, close)
 *                             → whether a press was an entry point's
 */

(function recordingEditInit() {
  'use strict';

  var panel = /** @type {HTMLElement|null} */ (document.querySelector('[data-recording-edit]'));
  if (!panel) return;
  var rail = /** @type {HTMLElement|null} */ (panel.closest('[data-route-rail]'));

  /** main.css --color-route-line, for MapLibre's paint. */
  var RUN_COLOUR = '#c026d3';
  /** route_drawing_core.js LIFT_RIDE_COLOUR, for MapLibre's paint. */
  var LIFT_COLOUR = '#78716c';
  /** A hidden leg's faint grey, for MapLibre's paint. */
  var HIDDEN_COLOUR = '#a8a29e';
  var SOURCE_ID = 'recording-edit';
  var LAYERS = ['recording-edit-hidden', 'recording-edit-lifts', 'recording-edit-runs'];
  /** How near a leg, in px, a tap selects it. */
  var TAP_SLOP_PX = 8;
  var NIL_UUID = '00000000-0000-0000-0000-000000000000';
  /** Route.Source.GPX: an uploaded recording. */
  var RECORDING_SOURCE = 'GPX';

  // Server-translated copy; the literals are the English fallback.
  var STRINGS = self.pwaStrings.read('recording-edit-strings-template', {
    climb: 'Climb %(n)s',
    descent: 'Descent %(n)s',
    lift: 'Lift',
    'runs-one': '1 run',
    'runs-many': '%(n)s runs',
    'legs-one': '1 leg',
    'legs-many': '%(n)s legs',
    'hidden-count': '%(n)s hidden',
    selected: '%(n)s selected',
    saved: 'Recording saved',
    undo: 'Undo',
    loading: 'Finding legs…',
    'not-ready': 'Heights not ready yet. Try again soon.',
    none: 'No legs found.',
    'load-failed': "Legs couldn't be loaded.",
    failed: "The recording couldn't be saved. Try again.",
    'figure-km': '%(value)skm',
    'figure-m': '%(value)sm',
    'figure-up': '%(value)sm ↑',
    'figure-down': '%(value)sm ↓',
    untitled: 'Untitled route',
    'line-range': '%(first)s – %(last)s',
    'line-saved': 'Line saved',
    'line-limit': "You've reached your saved-route limit. Delete one to save another.",
    'line-failed': "The line couldn't be saved. Try again.",
    'line-open-failed': "The line couldn't be opened yet. Try again.",
    'leave-confirm': 'Open the line and leave Edit recording? Changes not saved here will be lost.',
  });
  var interpolate = self.pwaStrings.interpolate;

  var LEGS_URL_TEMPLATE = panel.dataset.recordingLegsUrlTemplate || '';
  var EDIT_URL_TEMPLATE = panel.dataset.recordingEditUrlTemplate || '';
  var SAVE_LINE_URL_TEMPLATE = panel.dataset.recordingSaveLineUrlTemplate || '';

  var nameEl = panel.querySelector('[data-recording-edit-name]');
  var statusEl = /** @type {HTMLElement|null} */ (panel.querySelector('[data-recording-edit-status]'));
  var listEl = /** @type {HTMLElement|null} */ (panel.querySelector('[data-recording-edit-list]'));
  var footEl = /** @type {HTMLElement|null} */ (panel.querySelector('[data-recording-edit-foot]'));
  var barEl = /** @type {HTMLElement|null} */ (panel.querySelector('[data-recording-edit-selection]'));
  var countEl = panel.querySelector('[data-recording-edit-count]');
  var figuresEl = panel.querySelector('[data-recording-edit-figures]');
  var selectedEl = panel.querySelector('[data-recording-edit-selected]');
  /** @param {string} action @returns {HTMLButtonElement|null} */
  function button(action) {
    return /** @type {HTMLButtonElement|null} */ (panel && panel.querySelector('[data-action="' + action + '"]'));
  }
  var saveEl = button('recording-edit-save');
  var liftEl = button('recording-edit-lift');
  var combineEl = button('recording-edit-combine');
  var hideEl = button('recording-edit-hide');
  var saveLineEl = button('recording-edit-save-line');
  var noticeEl = /** @type {HTMLElement|null} */ (panel.querySelector('[data-recording-edit-notice]'));
  var noticeTextEl = panel.querySelector('[data-recording-edit-notice-text]');
  var viewEl = /** @type {HTMLElement|null} */ (panel.querySelector('[data-recording-edit-view]'));

  /**
   * The open panel, or null.
   *
   * @type {?{legsUrl: string, editUrl: string, saveLineUrl: string, state: any,
   *   rows: Array<any>, selection: Array<number>, busy: boolean, loaded: boolean,
   *   savingLine: boolean, savedLine: ?string}}
   */
  var edit = null;
  /** The two end handles on the map while the panel is open. */
  var handleMarkers = /** @type {Array<any>} */ ([]);

  /** @returns {any} The pure half. */
  function core() {
    return self.pwaRecordingEditCore;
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
   * The legs and edit endpoints for one line's Feature: a trip's own URLs,
   * or an uploaded route's by its uuid.
   *
   * @param {object} props The Feature's properties.
   * @returns {{legs: string, edit: string, saveLine: string}} '' where
   *   there is none.
   */
  function endpointsFor(props) {
    var p = /** @type {any} */ (props || {});
    var urls = self.pwaRouteProfile ? self.pwaRouteProfile.readJson(p.urls) || {} : {};
    if (!p.uuid) {
      return {
        legs: urls.legs || '',
        edit: urls.legs ? urls.edit || '' : '',
        saveLine: urls.legs ? urls.save_line || '' : '',
      };
    }
    if (p.source !== RECORDING_SOURCE) return { legs: '', edit: '', saveLine: '' };
    var id = encodeURIComponent(String(p.uuid));
    return {
      legs: LEGS_URL_TEMPLATE ? LEGS_URL_TEMPLATE.replace(NIL_UUID, id) : '',
      edit: EDIT_URL_TEMPLATE ? EDIT_URL_TEMPLATE.replace(NIL_UUID, id) : '',
      saveLine: SAVE_LINE_URL_TEMPLATE ? SAVE_LINE_URL_TEMPLATE.replace(NIL_UUID, id) : '',
    };
  }

  // ---- the map ----------------------------------------------------------------

  /** @returns {any} The MapLibre map, or null before it exists. */
  function getMap() {
    return (window.snowdeskMapState && window.snowdeskMapState.map) || null;
  }

  /** @returns {number} How strongly an unselected leg shows. */
  function fade() {
    var drawing = self.pwaRouteDrawingCore;
    return drawing && typeof drawing.SELECTION_FADE === 'number' ? drawing.SELECTION_FADE : 0.3;
  }

  /** Take the end handles off the map. */
  function clearHandles() {
    handleMarkers.forEach(function (marker) { marker.remove(); });
    handleMarkers = [];
  }

  /**
   * The legs as GeoJSON, each with its row, kind and states.
   *
   * @returns {object}
   */
  function legData() {
    var rows = edit ? edit.rows : [];
    var selection = edit ? edit.selection : [];
    return {
      type: 'FeatureCollection',
      features: rows.filter(function (row) { return row.line.length >= 2; }).map(function (row) {
        var index = rows.indexOf(row);
        return {
          type: 'Feature',
          properties: {
            row: index,
            lift: row.kind === 'lift' ? 1 : 0,
            kept: row.kept ? 1 : 0,
            selected: selection.indexOf(index) >= 0 ? 1 : 0,
          },
          geometry: row.parts.length > 1
            ? { type: 'MultiLineString', coordinates: row.parts.filter(function (part) { return part.length >= 2; }) }
            : { type: 'LineString', coordinates: row.line },
        };
      }),
    };
  }

  /**
   * One leg layer's paint: lit while selected, faded while others are.
   *
   * @param {string} colour
   * @param {number} width
   * @param {?Array<number>} dash
   * @returns {object}
   */
  function paintFor(colour, width, dash) {
    var any = !!(edit && edit.selection.length);
    /** @type {any} */
    var paint = {
      'line-color': colour,
      'line-width': ['case', ['==', ['get', 'selected'], 1], width + 2, width],
      'line-opacity': any ? ['case', ['==', ['get', 'selected'], 1], 1, fade()] : 1,
    };
    if (dash) paint['line-dasharray'] = dash;
    return paint;
  }

  /** @returns {Array<{id: string, filter: any, paint: object}>} The three leg layers. */
  function layerDefs() {
    return [
      { id: LAYERS[0], filter: ['==', ['get', 'kept'], 0], paint: paintFor(HIDDEN_COLOUR, 3, [1, 2]) },
      {
        id: LAYERS[1],
        filter: ['all', ['==', ['get', 'kept'], 1], ['==', ['get', 'lift'], 1]],
        paint: paintFor(LIFT_COLOUR, 3, [2, 1.5]),
      },
      {
        id: LAYERS[2],
        filter: ['all', ['==', ['get', 'kept'], 1], ['==', ['get', 'lift'], 0]],
        paint: paintFor(RUN_COLOUR, 4, null),
      },
    ];
  }

  /**
   * Draw every leg and the two handles, or clear them.
   *
   * @param {boolean} show
   */
  function paintMap(show) {
    var map = getMap();
    clearHandles();
    if (!map || typeof map.getSource !== 'function') return;
    var data = show ? legData() : { type: 'FeatureCollection', features: [] };
    var source = map.getSource(SOURCE_ID);
    if (source) {
      source.setData(data);
    } else if (show && typeof map.addSource === 'function') {
      try {
        map.addSource(SOURCE_ID, { type: 'geojson', data: data });
      } catch (_err) {
        // A style still loading takes no source; the next paint draws it.
        return;
      }
    }
    layerDefs().forEach(function (def) {
      if (map.getLayer && map.getLayer(def.id)) {
        Object.keys(def.paint).forEach(function (property) {
          map.setPaintProperty(def.id, property, /** @type {any} */ (def.paint)[property]);
        });
      } else if (show && typeof map.addLayer === 'function') {
        try {
          map.addLayer({
            id: def.id,
            type: 'line',
            source: SOURCE_ID,
            filter: def.filter,
            layout: { 'line-cap': 'round', 'line-join': 'round' },
            paint: def.paint,
          });
        } catch (_err) {
          // As above: drawn on the next paint.
        }
      }
    });
    if (show) placeHandles(map);
  }

  /**
   * Stand the two end handles at the first and last shown legs.
   *
   * @param {any} map
   */
  function placeHandles(map) {
    var maplibre = /** @type {any} */ (window).maplibregl;
    if (!edit || !maplibre || typeof maplibre.Marker !== 'function') return;
    var ends = core().handles(edit.rows);
    if (!ends) return;
    var rows = edit.rows;
    [['start', rows[ends.start].line[0]], ['end', rows[ends.end].line[rows[ends.end].line.length - 1]]]
      .forEach(function (entry) {
        var side = /** @type {string} */ (entry[0]);
        var at = entry[1];
        if (!at) return;
        var el = document.createElement('div');
        el.className = 'recording-edit-handle';
        el.setAttribute('data-recording-edit-handle', side);
        var marker = new maplibre.Marker({ element: el, draggable: true }).setLngLat(at).addTo(map);
        marker.on('dragend', function () {
          if (!edit) return;
          var lngLat = marker.getLngLat();
          var point = map.project(lngLat);
          var index = core().snapIndex(edit.rows, side, point, function (/** @type {Array<number>} */ ll) {
            return map.project(ll);
          });
          apply(core().trim(edit.state, edit.rows, side, index));
        });
        handleMarkers.push(marker);
      });
  }

  /**
   * Take a map tap on a leg while the panel is open: map.js asks first.
   *
   * @param {{point: {x: number, y: number}}} event MapLibre's click.
   * @returns {boolean} Whether the tap was a leg's.
   */
  function claims(event) {
    var map = getMap();
    if (!edit || !map || !event || !event.point || typeof map.queryRenderedFeatures !== 'function') {
      return false;
    }
    var layers = LAYERS.filter(function (id) { return !map.getLayer || map.getLayer(id); });
    if (!layers.length) return false;
    var p = event.point;
    var hits = map.queryRenderedFeatures(
      [[p.x - TAP_SLOP_PX, p.y - TAP_SLOP_PX], [p.x + TAP_SLOP_PX, p.y + TAP_SLOP_PX]],
      { layers: layers },
    );
    if (!hits || !hits.length) return false;
    var index = Number(hits[0].properties && hits[0].properties.row);
    if (!(index >= 0)) return false;
    pick(index);
    return true;
  }

  // ---- drawing ----------------------------------------------------------------

  /**
   * Say one thing in the status line, or nothing.
   *
   * @param {string} text
   */
  function status(text) {
    if (!statusEl) return;
    statusEl.textContent = text;
    statusEl.hidden = !text;
  }

  /**
   * Show one of a control's two labels.
   *
   * @param {HTMLElement|null} control
   * @param {string} shown The label to show.
   */
  function swapLabel(control, shown) {
    if (!control) return;
    control.querySelectorAll('[data-recording-edit-label]').forEach(function (el) {
      /** @type {HTMLElement} */ (el).hidden = el.getAttribute('data-recording-edit-label') !== shown;
    });
  }

  /** Fill the list from the rows, one cloned row each. */
  function drawList() {
    if (!listEl || !edit) return;
    var template = document.getElementById('recording-edit-row-template');
    listEl.replaceChildren();
    if (!(template instanceof HTMLTemplateElement)) return;
    var current = edit;
    current.rows.forEach(function (row, index) {
      var fragment = /** @type {DocumentFragment} */ (template.content.cloneNode(true));
      var item = /** @type {HTMLElement|null} */ (fragment.querySelector('[data-recording-edit-row]'));
      var pickEl = fragment.querySelector('[data-recording-edit-pick]');
      var selected = current.selection.indexOf(index) >= 0;
      if (item) {
        item.setAttribute('data-recording-edit-row', String(index));
        item.toggleAttribute('data-hidden-leg', !row.kept);
      }
      if (pickEl) {
        pickEl.setAttribute('aria-pressed', selected ? 'true' : 'false');
        pickEl.toggleAttribute('data-fresh', core().fresh(current.state, row));
      }
      var circle = fragment.querySelector('[data-recording-edit-circle]');
      if (circle) {
        circle.classList.toggle('bg-text-1', selected);
        circle.classList.toggle('text-card', selected);
      }
      var tick = /** @type {HTMLElement|null} */ (fragment.querySelector('[data-recording-edit-tick]'));
      if (tick) tick.hidden = !selected;
      var glyph = row.kept ? row.kind : 'hidden';
      fragment.querySelectorAll('[data-recording-edit-glyph]').forEach(function (el) {
        /** @type {HTMLElement} */ (el).hidden = el.getAttribute('data-recording-edit-glyph') !== glyph;
      });
      var label = fragment.querySelector('[data-recording-edit-label]');
      if (label) label.textContent = core().rowLabel(row, STRINGS);
      var numbers = fragment.querySelector('[data-recording-edit-figures]');
      if (numbers) {
        numbers.textContent = core().rowFigures(row, STRINGS);
        numbers.classList.toggle('line-through', !row.kept);
      }
      var start = fragment.querySelector('[data-recording-edit-start]');
      if (start) start.textContent = row.start || '';
      /** @type {HTMLElement} */ (listEl).appendChild(fragment);
    });
  }

  /** Bring the list, the foot or the bar, and the map in line. */
  function paint() {
    if (!edit) return;
    var current = edit;
    current.rows = current.loaded ? core().rows(current.state) : [];
    current.selection = current.selection.filter(function (i) { return i < current.rows.length; });
    drawList();
    var selecting = current.selection.length > 0;
    if (footEl) footEl.hidden = selecting;
    if (barEl) barEl.hidden = !selecting;
    var sum = core().totals(current.rows);
    if (countEl) countEl.textContent = current.rows.length ? core().countLine(sum, STRINGS) : '';
    if (figuresEl) figuresEl.textContent = current.rows.length ? core().figuresLine(sum, STRINGS) : '';
    if (saveEl) {
      saveEl.disabled = current.busy || !online() || !current.loaded || !core().savable(current.state);
    }
    if (selecting) {
      if (selectedEl) selectedEl.textContent = interpolate(STRINGS.selected, { n: current.selection.length });
      var offered = core().buttons(current.rows, current.selection);
      if (liftEl) liftEl.disabled = !offered.lift.enabled;
      swapLabel(liftEl, offered.lift.label);
      if (combineEl) combineEl.disabled = !offered.combine.enabled;
      if (hideEl) hideEl.disabled = !offered.hide.enabled;
      swapLabel(hideEl, offered.hide.label);
      if (saveLineEl) {
        saveLineEl.disabled = current.savingLine || !online() || !current.saveLineUrl
          || !core().lineFromSelection(current.rows, current.selection, STRINGS);
      }
    }
    paintMap(true);
  }

  /**
   * Say what Save as line did, with View when there is a line to open,
   * or say nothing.
   *
   * @param {string} text
   * @param {boolean} [viewable]
   */
  function notice(text, viewable) {
    if (noticeTextEl) noticeTextEl.textContent = text;
    if (viewEl) viewEl.hidden = !viewable;
    if (noticeEl) noticeEl.hidden = !text;
  }

  /**
   * Select a row as a tap on it does.
   *
   * @param {number} index
   */
  function pick(index) {
    if (!edit || !(index >= 0 && index < edit.rows.length)) return;
    edit.selection = core().select(edit.selection, index);
    paint();
  }

  /**
   * Show the state an action made: nothing is written until Save.
   *
   * @param {any} state
   */
  function apply(state) {
    if (!edit) return;
    edit.state = state;
    edit.selection = [];
    paint();
  }

  // ---- lifetime ---------------------------------------------------------------

  /**
   * Tell the map whether the panel is open, so the line underneath fades.
   *
   * @param {boolean} active
   */
  function announce(active) {
    document.dispatchEvent(new CustomEvent('snowdesk:recording-edit-changed', { detail: { active: active } }));
  }

  /**
   * Open the panel for one owned recording.
   *
   * @param {{feature: {properties?: object}}} context
   * @returns {boolean} Whether it opened.
   */
  function start(context) {
    var feature = context && context.feature;
    var props = /** @type {any} */ ((feature && feature.properties) || {});
    var endpoints = endpointsFor(props);
    if (!endpoints.legs || !endpoints.edit || !core()) return false;
    var current = {
      legsUrl: endpoints.legs,
      editUrl: endpoints.edit,
      saveLineUrl: endpoints.saveLine,
      state: core().initial({}),
      rows: /** @type {Array<any>} */ ([]),
      selection: /** @type {Array<number>} */ ([]),
      busy: false,
      loaded: false,
      savingLine: false,
      savedLine: /** @type {?string} */ (null),
    };
    edit = current;
    notice('');
    if (nameEl) nameEl.textContent = props.name || STRINGS.untitled;
    status(STRINGS.loading);
    paint();
    panel.hidden = false;
    if (rail) rail.setAttribute('data-route-rail-editing', '');
    announce(true);
    fetch(current.legsUrl, { credentials: 'same-origin', headers: { Accept: 'application/json' } })
      .then(function (resp) {
        if (!resp.ok) throw new Error('legs ' + resp.status);
        return resp.json();
      })
      .then(function (answer) {
        if (edit !== current) return;
        current.state = core().initial(answer);
        current.loaded = true;
        if (answer.ready === false) status(STRINGS['not-ready']);
        else status((answer.pieces || []).length ? '' : STRINGS.none);
        paint();
      })
      .catch(function () {
        if (edit === current) status(STRINGS['load-failed']);
      });
    return true;
  }

  /** Close the panel, writing nothing. */
  function cancel() {
    if (!edit) return;
    edit = null;
    paintMap(false);
    notice('');
    if (listEl) listEl.replaceChildren();
    panel.hidden = true;
    if (rail) rail.removeAttribute('data-route-rail-editing');
    announce(false);
    document.dispatchEvent(new CustomEvent('snowdesk:route-edit-closed', { detail: null }));
  }

  // ---- writes -----------------------------------------------------------------

  /**
   * POST one save and hand on the Feature it answers.
   *
   * @param {string} url
   * @param {{kept: Array<any>, marks: ?object}} body
   * @returns {Promise<{feature: object, previous_kept: Array<any>, previous_marks: ?object}>}
   */
  function post(url, body) {
    return fetch(url, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken() },
      body: JSON.stringify(body),
    }).then(function (resp) {
      if (!resp.ok) throw new Error('recording edit ' + resp.status);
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
   * Show the changed line, as an edit's answer is shown.
   *
   * @param {object} feature
   */
  function landed(feature) {
    document.dispatchEvent(new CustomEvent('snowdesk:route-edited', { detail: { feature: feature } }));
    document.dispatchEvent(new CustomEvent('snowdesk:routes-changed', { detail: { edited: true } }));
  }

  /** Write every change the panel shows. */
  function save() {
    if (!edit || edit.busy || !edit.loaded || !online() || !core().savable(edit.state)) return;
    var current = edit;
    current.busy = true;
    paint();
    post(current.editUrl, core().payload(current.state))
      .then(function (answer) {
        if (edit === current) cancel();
        landed(answer.feature);
        var previous = { kept: answer.previous_kept, marks: answer.previous_marks };
        toast(STRINGS.saved, {
          label: STRINGS.undo,
          onPress: function () {
            if (!Array.isArray(previous.kept)) return;
            post(current.editUrl, previous)
              .then(function (undone) { landed(undone.feature); })
              .catch(function () { toast(STRINGS.failed); });
          },
        });
      })
      .catch(function () {
        current.busy = false;
        if (edit === current) paint();
        toast(STRINGS.failed);
      });
  }

  /** Save the selected legs as a line of their own (SNOW-1743). */
  function saveLine() {
    if (!edit || edit.savingLine || !edit.loaded || !online() || !edit.saveLineUrl) return;
    var current = edit;
    var line = core().lineFromSelection(current.rows, current.selection, STRINGS);
    if (!line) return;
    current.savingLine = true;
    paint();
    fetch(current.saveLineUrl, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken() },
      body: JSON.stringify({ stretches: line.stretches, label: line.label }),
    }).then(function (resp) {
      if (resp.status === 409) return { limit: true };
      if (resp.status !== 201) throw new Error('save line ' + resp.status);
      return resp.json();
    }).then(function (answer) {
      current.savingLine = false;
      if (answer.limit) {
        if (edit === current) {
          notice(STRINGS['line-limit']);
          paint();
        }
        return;
      }
      document.dispatchEvent(new CustomEvent('snowdesk:routes-changed', { detail: { uploaded: true } }));
      if (edit !== current) return;
      current.savedLine = answer && answer.uuid ? String(answer.uuid) : null;
      current.selection = [];
      notice(STRINGS['line-saved'], !!current.savedLine);
      paint();
    }).catch(function () {
      current.savingLine = false;
      if (edit !== current) return;
      notice(STRINGS['line-failed']);
      paint();
    });
  }

  /**
   * Open the line Save as line made, however soon after: the map's
   * routes may not hold it yet (`whenReady` waits for them, opening
   * nothing). Opening another line closes this panel, so edits not yet
   * saved are asked about first, never dropped unseen; once the line is
   * ready, nothing opens if this edit has closed meanwhile (Cancel), and
   * edits made while waiting are asked about again.
   */
  function viewLine() {
    if (!edit || !edit.savedLine) return;
    var current = edit;
    var line = current.savedLine;
    if (core().changed(current.state) && !window.confirm(STRINGS['leave-confirm'])) return;
    var seen = JSON.stringify(core().payload(current.state));
    var opener = window.pwaRouteOpener;
    var ready = opener && typeof opener.whenReady === 'function'
      && typeof opener.open === 'function'
      ? opener.whenReady(line)
      : Promise.resolve(false);
    Promise.resolve(ready).then(function (held) {
      if (edit !== current) return;
      if (!held) {
        notice(STRINGS['line-open-failed'], true);
        return;
      }
      var since = JSON.stringify(core().payload(current.state));
      if (since !== seen && core().changed(current.state)
        && !window.confirm(STRINGS['leave-confirm'])) return;
      if (!opener.open(line, { frame: true })) {
        notice(STRINGS['line-open-failed'], true);
        return;
      }
      if (edit === current) cancel();
    }).catch(function () {
      if (edit === current) notice(STRINGS['line-open-failed'], true);
    });
  }

  // ---- entry points -----------------------------------------------------------

  /**
   * Open a line's sheet on this map, then its edit.
   *
   * @param {{tool: string, route?: ?string, trip?: ?string}} spec
   * @returns {Promise<boolean>} Whether the tool opened.
   */
  function openTool(spec) {
    var openRail = function () {
      var railApi = window.pwaRouteRail;
      return !!(railApi && typeof railApi.openTool === 'function' && railApi.openTool(spec.tool));
    };
    if (spec.trip) {
      var tripOpener = window.pwaTripOpener;
      if (!tripOpener) return Promise.resolve(false);
      return Promise.resolve(tripOpener.open(spec.trip)).then(function (drawn) {
        return !!drawn && openRail();
      });
    }
    var routeOpener = window.pwaRouteOpener;
    if (!spec.route || !routeOpener || !routeOpener.open(spec.route, { frame: true })) {
      return Promise.resolve(false);
    }
    return Promise.resolve(openRail());
  }

  /**
   * Take a press on an entry point (`data-open-tool`): close the sheet it
   * sits in, open the line and its edit here, or go to the map arrival
   * that does.
   *
   * @param {Event} event
   * @param {function(): void} [close] The surrounding sheet's close.
   * @returns {boolean} Whether the press was an entry point's.
   */
  function handleToolClick(event, close) {
    var target = /** @type {Element} */ (event.target);
    var control = target && target.closest ? target.closest('[data-open-tool]') : null;
    if (!control) return false;
    var spec = {
      tool: control.getAttribute('data-open-tool') || '',
      route: control.getAttribute('data-open-route'),
      trip: control.getAttribute('data-open-trip'),
    };
    if (!spec.tool || (!spec.route && !spec.trip)) return false;
    event.preventDefault();
    if (close) close();
    openTool(spec).then(function (opened) {
      if (!opened) {
        window.location.assign(core().arrivalUrl(window.location.pathname, spec));
      }
    });
    return true;
  }

  // ---- presses ----------------------------------------------------------------

  panel.addEventListener('click', function (event) {
    var target = /** @type {Element} */ (event.target);
    if (!target || !target.closest || !edit) return;
    var current = edit;
    if (target.closest('[data-recording-edit-cancel], [data-action="recording-edit-cancel"]')) {
      cancel();
      return;
    }
    if (target.closest('[data-action="recording-edit-save"]')) {
      save();
      return;
    }
    if (target.closest('[data-action="recording-edit-save-line"]')) {
      saveLine();
      return;
    }
    if (target.closest('[data-action="recording-edit-view-line"]')) {
      viewLine();
      return;
    }
    if (target.closest('[data-action="recording-edit-clear"]')) {
      current.selection = [];
      paint();
      return;
    }
    var offered = core().buttons(current.rows, current.selection);
    if (target.closest('[data-action="recording-edit-lift"]')) {
      var lifting = offered.lift.label === 'run' ? core().run : core().lift;
      apply(lifting(current.state, current.rows, current.selection));
      return;
    }
    if (target.closest('[data-action="recording-edit-combine"]')) {
      apply(core().combine(current.state, current.rows, current.selection));
      return;
    }
    if (target.closest('[data-action="recording-edit-hide"]')) {
      var hiding = offered.hide.label === 'show' ? core().show : core().hide;
      apply(hiding(current.state, current.rows, current.selection));
      return;
    }
    var row = target.closest('[data-recording-edit-row]');
    if (row) pick(Number(row.getAttribute('data-recording-edit-row')));
  });

  // Going offline greys Save out; coming back restores it.
  document.addEventListener('snowdesk:connectivity-changed', function () {
    if (edit) paint();
  });

  window.pwaRecordingEdit = Object.freeze({
    start: start,
    cancel: cancel,
    active: function () { return edit !== null; },
    claims: claims,
    openTool: openTool,
    handleToolClick: handleToolClick,
  });
}());
