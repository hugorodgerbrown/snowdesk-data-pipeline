/*
 * static/js/route_runs.js — Choose runs' DOM half (SNOW-1732): tick the
 * climbs and descents of a recorded day to keep, from the route panel.
 *
 * templates/includes/_route_runs_panel.html sits inside the route panel
 * (_route_rail.html), hidden, beside the edit panel. The menu's Choose
 * runs calls `start` with the open line's Feature; the panel shows in the
 * route panel's place (this module marks it `data-route-rail-editing`, as
 * route_edit.js does, and static/css/map.css swaps the two) and reads the
 * day's runs from the server: routes:runs for a route, the feature's
 * `urls.runs` for a trip (apps/trips/views.py `_tour_urls`). The sums and
 * the copy's arithmetic are route_runs_core.js's; the copy is the panel's
 * strings template.
 *
 * THE LIST. One row per run, in time order, cloned from
 * #route-runs-row-template: ticked when what is kept now overlaps it, so
 * reopening shows the current choice over every run of the original day.
 * A tick changes the foot ("2 of 8", the ticked runs' totals) and the
 * button ("Keep 2 runs", disabled with none ticked).
 *
 * THE MAP. While the panel is open every run is drawn over the map
 * (`routes-runs`), ticked ones in the route's fuchsia and unticked ones
 * faint, each with a numbered tag (↓3) at its middle: dark while ticked,
 * light while not. A tap on a tag ticks or unticks its run. The colour is
 * main.css's --color-route-line: MapLibre paint takes a literal.
 *
 * KEEPING posts the ticked runs' windows to the edit endpoint as `kept`
 * (route_runs_core.js `windowsFor`). The panel closes, and the Feature the
 * server answers is announced as an edit's is (`snowdesk:route-edited`,
 * then `snowdesk:routes-changed` with `edited`), so the line redraws with
 * its gaps left open. The toast says "2 runs kept", with an Undo that posts
 * the answer's `previous_kept` back. Restore original stays in the menu.
 *
 * ENTRY POINTS. The rail's menu calls `start` through route_rail.js. The
 * Saved rows and the upload cards hold links carrying `data-open-tool`
 * ("runs" or "edit") with `data-open-route` or `data-open-trip`;
 * routes.js and trips_panel.js hand a press on one to `handleToolClick`,
 * which opens the line's sheet on this map and then the tool, or falls
 * back to the map arrival (`?route=<uuid>&tool=runs`) map.js answers.
 *
 * OFFLINE. Keeping needs the network, so the button is disabled while
 * window.pwaConnectivity says the app is not using it.
 *
 * Publishes (frozen `window.pwaRouteRuns`):
 *
 *   start({feature})          — open the chooser for an owned recording;
 *                               false when it has nowhere to read runs
 *   cancel()                  — close it, changing nothing
 *   active()                  — whether it is open
 *   openTool(spec)            → Promise<boolean>: open a line's sheet, then
 *                               its Edit route or Choose runs
 *   handleToolClick(event, close)
 *                             → whether a press was an entry point's
 */

(function routeRunsInit() {
  'use strict';

  var panel = /** @type {HTMLElement|null} */ (document.querySelector('[data-route-runs]'));
  if (!panel) return;
  var rail = /** @type {HTMLElement|null} */ (panel.closest('[data-route-rail]'));

  /** main.css --color-route-line, for MapLibre's paint. */
  var RUN_COLOUR = '#c026d3';
  var SOURCE_ID = 'routes-runs';
  var LAYER_ID = 'routes-runs';
  var NIL_UUID = '00000000-0000-0000-0000-000000000000';
  /** Route.Source.GPX: an uploaded recording. */
  var RECORDING_SOURCE = 'GPX';

  // Server-translated copy; the literals are the English fallback.
  var STRINGS = self.pwaStrings.read('route-runs-strings-template', {
    climb: 'Climb %(n)s',
    descent: 'Descent %(n)s',
    count: '%(kept)s of %(total)s',
    'keep-one': 'Keep 1 run',
    'keep-many': 'Keep %(n)s runs',
    'kept-one': '1 run kept',
    'kept-many': '%(n)s runs kept',
    undo: 'Undo',
    loading: 'Finding runs…',
    'not-ready': 'Heights not ready yet. Try again soon.',
    none: 'No runs found.',
    'load-failed': "Runs couldn't be loaded.",
    failed: "That choice couldn't be saved. Try again.",
    'figure-km': '%(value)skm',
    'figure-m': '%(value)sm',
    'figure-up': '%(value)sm ↑',
    'figure-down': '%(value)sm ↓',
    hours: '%(h)sh%(mm)s',
    minutes: '%(m)smin',
    untitled: 'Untitled route',
  });
  var interpolate = self.pwaStrings.interpolate;

  var RUNS_URL_TEMPLATE = panel.dataset.routeRunsUrlTemplate || '';
  var EDIT_URL_TEMPLATE = panel.dataset.routeEditUrlTemplate || '';

  var nameEl = panel.querySelector('[data-route-runs-name]');
  var statusEl = /** @type {HTMLElement|null} */ (panel.querySelector('[data-route-runs-status]'));
  var listEl = panel.querySelector('[data-route-runs-list]');
  var countEl = panel.querySelector('[data-route-runs-count]');
  var totalsEl = panel.querySelector('[data-route-runs-totals]');
  var applyEl = /** @type {HTMLButtonElement|null} */ (
    panel.querySelector('[data-action="route-runs-apply"]')
  );

  /**
   * The open chooser, or null.
   *
   * @type {?{runsUrl: string, editUrl: string, runs: ?Array<any>, ticks: Array<boolean>,
   *   timed: boolean, busy: boolean, whole: ?{edited: boolean, length_m: number}}}
   */
  var choice = null;
  /** The map's tags, one per run while the chooser is open. */
  var markers = /** @type {Array<any>} */ ([]);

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
   * The runs and edit endpoints for one line's Feature: a trip's own URLs,
   * or an uploaded route's by its uuid.
   *
   * @param {object} props The Feature's properties.
   * @returns {{runs: string, edit: string}} '' where there is none.
   */
  function endpointsFor(props) {
    var p = /** @type {any} */ (props || {});
    var urls = self.pwaRouteProfile ? self.pwaRouteProfile.readJson(p.urls) || {} : {};
    if (!p.uuid) return { runs: urls.runs || '', edit: urls.runs ? urls.edit || '' : '' };
    if (p.source !== RECORDING_SOURCE) return { runs: '', edit: '' };
    var id = encodeURIComponent(String(p.uuid));
    return {
      runs: RUNS_URL_TEMPLATE ? RUNS_URL_TEMPLATE.replace(NIL_UUID, id) : '',
      edit: EDIT_URL_TEMPLATE ? EDIT_URL_TEMPLATE.replace(NIL_UUID, id) : '',
    };
  }

  // ---- the map ----------------------------------------------------------------

  /** @returns {any} The MapLibre map, or null before it exists. */
  function getMap() {
    return (window.snowdeskMapState && window.snowdeskMapState.map) || null;
  }

  /** Take the tags off the map. */
  function clearMarkers() {
    markers.forEach(function (marker) { marker.remove(); });
    markers = [];
  }

  /**
   * Draw every run on the map, ticked ones strong, or clear them.
   *
   * @param {boolean} show
   */
  function paintMap(show) {
    var map = getMap();
    clearMarkers();
    if (!map || typeof map.getSource !== 'function') return;
    var runs = show && choice && choice.runs ? choice.runs : [];
    var ticks = choice ? choice.ticks : [];
    var data = {
      type: 'FeatureCollection',
      features: runs.filter(function (run) {
        return Array.isArray(run.line) && run.line.length >= 2;
      }).map(function (run) {
        return {
          type: 'Feature',
          properties: { kept: ticks[runs.indexOf(run)] ? 1 : 0 },
          geometry: { type: 'LineString', coordinates: run.line },
        };
      }),
    };
    var source = map.getSource(SOURCE_ID);
    if (source) {
      source.setData(data);
    } else if (show && typeof map.addSource === 'function') {
      try {
        map.addSource(SOURCE_ID, { type: 'geojson', data: data });
        map.addLayer({
          id: LAYER_ID,
          type: 'line',
          source: SOURCE_ID,
          layout: { 'line-cap': 'round', 'line-join': 'round' },
          paint: {
            'line-color': RUN_COLOUR,
            'line-width': 4,
            'line-opacity': ['case', ['==', ['get', 'kept'], 1], 1, 0.3],
          },
        });
      } catch (_err) {
        // A style still loading takes no source; the next tick draws it.
      }
    }
    var maplibre = /** @type {any} */ (window).maplibregl;
    if (!show || !maplibre || typeof maplibre.Marker !== 'function') return;
    var core = self.pwaRouteRunsCore;
    runs.forEach(function (run, index) {
      if (!Array.isArray(run.line) || !run.line.length) return;
      var middle = run.line[Math.floor(run.line.length / 2)];
      var el = document.createElement('button');
      el.type = 'button';
      el.className = 'route-runs-tag';
      el.setAttribute('data-route-runs-tag', String(index));
      if (ticks[index]) el.setAttribute('data-kept', '');
      el.setAttribute('aria-label', core.runLabel(run, STRINGS));
      el.textContent = core.tag(run);
      el.addEventListener('click', function (event) {
        event.stopPropagation();
        toggle(index);
      });
      markers.push(new maplibre.Marker({ element: el }).setLngLat(middle).addTo(map));
    });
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

  /** Fill the list from the runs, one cloned row each. */
  function drawList() {
    if (!listEl || !choice || !choice.runs) return;
    var core = self.pwaRouteRunsCore;
    var template = document.getElementById('route-runs-row-template');
    listEl.replaceChildren();
    if (!(template instanceof HTMLTemplateElement)) return;
    choice.runs.forEach(function (run, index) {
      var fragment = /** @type {DocumentFragment} */ (template.content.cloneNode(true));
      var row = fragment.querySelector('[data-route-runs-row]');
      var tick = /** @type {HTMLInputElement|null} */ (fragment.querySelector('[data-route-runs-tick]'));
      var label = fragment.querySelector('[data-route-runs-label]');
      var numbers = fragment.querySelector('[data-route-runs-figures]');
      var glyph = /** @type {HTMLElement|null} */ (
        fragment.querySelector('[data-route-runs-glyph="' + (run.kind === 'climb' ? 'climb' : 'descent') + '"]')
      );
      if (row) row.setAttribute('data-route-runs-row', String(index));
      if (tick) tick.setAttribute('data-route-runs-tick', String(index));
      if (label) label.textContent = core.runLabel(run, STRINGS);
      if (numbers) numbers.textContent = core.figures(run, STRINGS);
      if (glyph) glyph.hidden = false;
      listEl.appendChild(fragment);
    });
  }

  /** Bring the ticks, the foot, the button and the map in line. */
  function paint() {
    if (!choice) return;
    var core = self.pwaRouteRunsCore;
    var runs = choice.runs || [];
    var ticks = choice.ticks;
    panel.querySelectorAll('[data-route-runs-tick]').forEach(function (input) {
      var box = /** @type {HTMLInputElement} */ (input);
      box.checked = !!ticks[Number(box.getAttribute('data-route-runs-tick'))];
    });
    var sum = core.totals(runs, ticks);
    if (countEl) {
      countEl.textContent = runs.length
        ? interpolate(STRINGS.count, { kept: sum.count, total: runs.length })
        : '';
    }
    if (totalsEl) totalsEl.textContent = sum.count ? core.totalsLine(sum, choice.timed, STRINGS) : '';
    if (applyEl) {
      applyEl.textContent = core.keepLabel(sum.count, STRINGS);
      // Keeping the whole of an unedited original changes nothing: the
      // edit endpoint refuses it, so it is not offered (Codex, PR 2076).
      var unchanged = core.changesNothing(core.windowsFor(runs, ticks), choice.whole);
      applyEl.disabled = choice.busy || !online() || sum.count === 0 || unchanged;
    }
    paintMap(true);
  }

  /**
   * Tick or untick one run.
   *
   * @param {number} index
   * @param {boolean} [value] The tick; the other way round when omitted.
   */
  function toggle(index, value) {
    if (!choice || !choice.runs || !(index >= 0 && index < choice.runs.length)) return;
    choice.ticks[index] = value === undefined ? !choice.ticks[index] : value;
    paint();
  }

  // ---- lifetime ---------------------------------------------------------------

  /**
   * Open the chooser for one owned recording.
   *
   * @param {{feature: {properties?: object}}} context
   * @returns {boolean} Whether it opened.
   */
  function start(context) {
    var feature = context && context.feature;
    var props = /** @type {any} */ ((feature && feature.properties) || {});
    var endpoints = endpointsFor(props);
    if (!endpoints.runs || !endpoints.edit || !self.pwaRouteRunsCore) return false;
    var current = {
      runsUrl: endpoints.runs,
      editUrl: endpoints.edit,
      runs: /** @type {?Array<any>} */ (null),
      ticks: /** @type {Array<boolean>} */ ([]),
      timed: false,
      busy: false,
      whole: /** @type {?{edited: boolean, length_m: number}} */ (null),
    };
    choice = current;
    if (nameEl) nameEl.textContent = props.name || STRINGS.untitled;
    if (listEl) listEl.replaceChildren();
    status(STRINGS.loading);
    paint();
    panel.hidden = false;
    if (rail) rail.setAttribute('data-route-rail-editing', '');
    fetch(current.runsUrl, { credentials: 'same-origin', headers: { Accept: 'application/json' } })
      .then(function (resp) {
        if (!resp.ok) throw new Error('runs ' + resp.status);
        return resp.json();
      })
      .then(function (answer) {
        if (choice !== current) return;
        current.runs = Array.isArray(answer.runs) ? answer.runs : [];
        current.timed = answer.timed === true;
        current.whole = { edited: answer.edited !== false, length_m: Number(answer.length_m) };
        current.ticks = self.pwaRouteRunsCore.initialTicks(current.runs);
        if (answer.ready === false) status(STRINGS['not-ready']);
        else status(current.runs.length ? '' : STRINGS.none);
        drawList();
        paint();
      })
      .catch(function () {
        if (choice === current) status(STRINGS['load-failed']);
      });
    return true;
  }

  /** Close the chooser, changing nothing. */
  function cancel() {
    if (!choice) return;
    choice = null;
    paintMap(false);
    panel.hidden = true;
    if (rail) rail.removeAttribute('data-route-rail-editing');
    document.dispatchEvent(new CustomEvent('snowdesk:route-edit-closed', { detail: null }));
  }

  // ---- writes -----------------------------------------------------------------

  /**
   * POST one choice and hand on the Feature it answers.
   *
   * @param {string} url
   * @param {Array<any>} kept
   * @returns {Promise<{feature: object, previous_kept: Array<any>}>}
   */
  function post(url, kept) {
    return fetch(url, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken() },
      body: JSON.stringify({ kept: kept }),
    }).then(function (resp) {
      if (!resp.ok) throw new Error('runs ' + resp.status);
      return resp.json();
    }).then(function (answer) {
      var feature = Object.assign({}, answer);
      delete feature.previous_kept;
      return { feature: feature, previous_kept: answer.previous_kept };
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

  /** Keep the ticked runs. */
  function apply() {
    if (!choice || choice.busy || !choice.runs || !online()) return;
    var current = choice;
    var core = self.pwaRouteRunsCore;
    var windows = core.windowsFor(current.runs || [], current.ticks);
    if (!windows.length || core.changesNothing(windows, current.whole)) return;
    var count = core.totals(current.runs || [], current.ticks).count;
    current.busy = true;
    paint();
    post(current.editUrl, windows)
      .then(function (answer) {
        if (choice === current) cancel();
        landed(answer.feature);
        var previous = answer.previous_kept;
        toast(core.keptLabel(count, STRINGS), {
          label: STRINGS.undo,
          onPress: function () {
            if (!Array.isArray(previous)) return;
            post(current.editUrl, previous)
              .then(function (undone) { landed(undone.feature); })
              .catch(function () { toast(STRINGS.failed); });
          },
        });
      })
      .catch(function () {
        current.busy = false;
        if (choice === current) paint();
        toast(STRINGS.failed);
      });
  }

  // ---- entry points -----------------------------------------------------------

  /**
   * Open a line's sheet on this map, then one of its tools.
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
   * sits in, open the line and its tool here, or go to the map arrival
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
        window.location.assign(self.pwaRouteRunsCore.arrivalUrl(window.location.pathname, spec));
      }
    });
    return true;
  }

  // ---- presses ----------------------------------------------------------------

  panel.addEventListener('click', function (event) {
    var target = /** @type {Element} */ (event.target);
    if (!target || !target.closest) return;
    if (target.closest('[data-route-runs-cancel], [data-action="route-runs-cancel"]')) {
      cancel();
      return;
    }
    if (target.closest('[data-action="route-runs-apply"]')) apply();
  });

  panel.addEventListener('change', function (event) {
    var target = /** @type {HTMLInputElement} */ (event.target);
    if (!choice || !target || !target.hasAttribute('data-route-runs-tick')) return;
    toggle(Number(target.getAttribute('data-route-runs-tick')), target.checked);
  });

  // Going offline greys Keep out; coming back restores it.
  document.addEventListener('snowdesk:connectivity-changed', function () {
    if (choice) paint();
  });

  window.pwaRouteRuns = Object.freeze({
    start: start,
    cancel: cancel,
    active: function () { return choice !== null; },
    openTool: openTool,
    handleToolClick: handleToolClick,
  });
}());
