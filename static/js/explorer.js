/*
 * static/js/explorer.js — the GPX Explorer's page (SNOW-1540, SNOW-1545).
 *
 * Wires templates/explorer/landing.html: the drop zone, the htmx upload,
 * and, on each result htmx swaps in, the map and the profile. The
 * arithmetic and the profile-to-map glue are explorer_core.js's, tested
 * there; this file owns the MapLibre canvas and the htmx events, which
 * jsdom cannot hold.
 *
 * ## The drop zone
 *
 * A <label> round a file input, so a click opens the picker with no
 * script. Here, a file dragged over it lights it, and a dropped file is put
 * on the input and announced as a `change`, which the form's
 * `hx-trigger="change"` posts. The label reads its state
 * (`pwaExplorerCore.nextDropState`).
 *
 * ## The upload's failures swap too
 *
 * Every failure answers with the error fragment at a 4xx status, and htmx
 * swaps no 4xx by default, so `htmx:beforeSwap` lets the upload's own
 * statuses through (`SWAPPED_ERROR_STATUSES`).
 *
 * ## The map
 *
 * The trip page's pattern (trip_map.js): Snowdesk's default basemap
 * (`basemap_style_core.js`, from the page's `#trip-basemaps` catalogue),
 * no layers, the camera fitted to the track, cooperative gestures so the
 * page still scrolls past it, and +/−. It is held to the supported area
 * (`maxBoundsFor`). The route is the shared drawing, in its legs at every
 * zoom (`installRoute`). A new upload removes the previous map first.
 * Past the Swiss border the winter style is extended as on /map/
 * (`map_beyond_switzerland.js`'s attach, with the page's
 * `[data-explorer]` carrying the same data-* URLs as /map/'s #map).
 *
 * ## The backdrop
 *
 * Before any file is drawn, the landing's card sits over the same
 * basemap, still and blurred, at Verbier (`backdropOptions`). The first
 * drawn result removes it and sets `data-explorer-state="result"` on the
 * page, which lays the result out above the card instead.
 *
 * ## 3D and the compass (SNOW-1543)
 *
 * The result renders /map/'s 3D | 2D switch and compass hidden; each map
 * takes them as a control under its +/− (`attachControls`), and
 * `pwaExplorer3d.attach` (explorer_3d.js) and `pwaMapCompass.attach`
 * (map_compass.js) bind them to it. Both detaches go on `teardown`, so the
 * next upload starts clean.
 *
 * ## A leg, selected (Hugo's mockup, 23 Nov 2026)
 *
 * `route_profile.js` draws the lane with the day's lifts, and no stops. A
 * tap on the lane, or on the map within `MAP_PICK_TOLERANCE_PX` of the
 * line, selects the leg there (`pwaExplorerCore.legAtSegment`,
 * `legAtLineSegment`); a tap on it again, or on its card's ×, clears it. The
 * selection is highlighted on the map and the profile (`highlightRow`) and
 * its card shown under the profile (`showLegCard`). The camera never moves.
 * From the keyboard, the profile takes focus and the arrow keys step
 * through the legs (`bindProfileKeys`).
 *
 * ## Download GPX
 *
 * Saves the file the drop zone's input still holds (`saveFile`). Nothing
 * is sent.
 */

(function () {
  'use strict';

  var core = self.pwaExplorerCore;

  /** Padding, in pixels, around the fitted track. */
  var FIT_PADDING = 40;

  // Server-translated copy (templates/explorer/_strings.html); the
  // literals are the English fallback.
  var STRINGS = self.pwaStrings.read('explorer-strings-template', {
    'drop-idle': 'Drop a GPX file here',
    'drop-over': 'Drop it to see it on the map',
    'drop-busy': 'Reading your file…',
    'map-failed': "The map couldn't be loaded. The profile below is unaffected.",
    'legs-keys': 'Elevation profile. Use the arrow keys to move from leg to leg.',
  });

  var PROFILE_STRINGS = self.pwaStrings.read('route-profile-strings-template', {
    'unit-m': '%(value)s m',
    'unit-km': '%(value)s km',
    'lane-label': 'Elevation profile of %(name)s',
  });

  /** The map the last result drew, removed when the next one arrives. */
  var currentMap = null;
  /** The last result's listeners, removed when the next one arrives. */
  var teardown = [];
  /** The landing's blurred backdrop map, until a result replaces it. */
  var backdropMap = null;

  /**
   * Bind the drop zone's drag-and-drop and its label.
   *
   * @param {HTMLFormElement} form
   */
  function bindDropZone(form) {
    var zone = form.querySelector('[data-explorer-drop]');
    var input = /** @type {HTMLInputElement|null} */ (form.querySelector('[data-explorer-input]'));
    var label = form.querySelector('[data-explorer-drop-label]');
    if (!zone || !input) return;
    var state = 'idle';

    function step(event) {
      state = core.nextDropState(state, event);
      zone.setAttribute('data-state', state);
      if (label) label.textContent = core.dropLabel(state, STRINGS);
    }

    ['dragenter', 'dragover'].forEach(function (type) {
      zone.addEventListener(type, function (event) {
        event.preventDefault();
        if (type === 'dragenter' || state === 'idle') step('dragenter');
      });
    });
    zone.addEventListener('dragleave', function (event) {
      if (!zone.contains(/** @type {Node|null} */ (event.relatedTarget))) step('dragleave');
    });
    zone.addEventListener('drop', function (event) {
      event.preventDefault();
      var files = event.dataTransfer && event.dataTransfer.files;
      if (!files || !files.length) {
        step('settle');
        return;
      }
      input.files = files;
      input.dispatchEvent(new Event('change', { bubbles: true }));
    });
    form.addEventListener('htmx:beforeRequest', function () { step('request'); });
    form.addEventListener('htmx:afterRequest', function (event) {
      step('settle');
      // SNOW-1542: a drawn result's "Open this route in Snowdesk" submits
      // this form, so a drawn result keeps the file. After a failure the
      // same file chosen again must still post, so it is cleared.
      var detail = /** @type {CustomEvent} */ (event).detail || {};
      if (!core.keepsFile(detail.xhr && detail.xhr.status)) input.value = '';
    });
  }

  /**
   * Let the upload's error fragment swap in. htmx fires `htmx:beforeSwap`
   * on the swap's target, so this is bound to the result area.
   *
   * @param {Event} event
   */
  function allowErrorSwap(event) {
    var detail = event.detail || {};
    var status = detail.xhr && detail.xhr.status;
    if (core.SWAPPED_ERROR_STATUSES.indexOf(status) !== -1) {
      detail.shouldSwap = true;
      detail.isError = false;
    }
  }

  /** Remove the previous result's map and listeners. */
  function clearResult() {
    teardown.forEach(function (fn) { fn(); });
    teardown = [];
    if (currentMap) {
      currentMap.remove();
      currentMap = null;
    }
  }

  /**
   * Draw the profile, with the day's lifts, and return the view.
   *
   * @param {Element} root The `[data-explorer-profile]` element.
   * @param {Object} feature The payload's route Feature.
   * @param {string} name The route's name, for the lane's label.
   * @returns {?Object} The profile view, or null.
   */
  function drawProfile(root, feature, name) {
    if (!self.pwaRouteProfile) return null;
    var view = self.pwaRouteProfile.mount(root, PROFILE_STRINGS);
    if (!view) return null;
    var read = self.pwaRouteProfile.read(feature);
    view.draw(read.profile, read.legs, read.sampleCount, read.spanM, name, read.lifts, []);
    return view;
  }

  /**
   * Wire the leg selection: the profile, the map, the cards and their ×.
   *
   * @param {Object} payload The upload's payload.
   * @param {?Object} view The profile view, or null.
   * @returns {?Object} The selection, for the map's tap.
   */
  function bindLegs(payload, view) {
    var rows = Array.isArray(payload.breakdown) ? payload.breakdown : [];
    var cards = document.querySelector('[data-explorer-legs]');
    if (!rows.length) return null;
    var selection = core.createLegSelection(function (row) {
      core.highlightRow(currentMap, view, payload.route, row);
      if (cards) core.showLegCard(cards, row ? rows.indexOf(row) : null);
    });
    if (view) {
      teardown.push(core.bindProfilePick(view, view.lane, function (index) {
        var row = core.legAtSegment(rows, index);
        if (row) selection.select(row);
      }));
      teardown.push(core.bindProfileKeys(view.lane, rows, selection, STRINGS['legs-keys']));
    }
    if (cards) {
      var onClear = function (event) {
        var target = /** @type {Element} */ (event.target);
        if (target.closest && target.closest('[data-action="clear-leg"]')) selection.clear();
      };
      cards.addEventListener('click', onClear);
      teardown.push(function () { cards.removeEventListener('click', onClear); });
    }
    return selection;
  }

  /**
   * Select the leg nearest a tap on the map, if the tap is on the line.
   *
   * @param {Object} map The MapLibre map.
   * @param {Object} payload The upload's payload.
   * @param {Object} selection The page's leg selection.
   * @param {{x: number, y: number}} point The tap, in the map's pixels.
   */
  function pickOnMap(map, payload, selection, point) {
    var coordinates = (payload.route.geometry && payload.route.geometry.coordinates) || [];
    var projected = coordinates.map(function (c) { return map.project([c[0], c[1]]); });
    var segment = core.nearestSegment(projected, point, core.MAP_PICK_TOLERANCE_PX);
    var row = core.legAtLineSegment(payload.breakdown || [], segment);
    if (row) selection.select(row);
  }

  /** Bind Download GPX to the file the drop zone still holds. */
  function bindDownload() {
    var button = document.querySelector('[data-action="download-gpx"]');
    var input = /** @type {HTMLInputElement|null} */ (document.querySelector('[data-explorer-input]'));
    if (!button || !input) return;
    var onClick = function () {
      core.saveFile(input.files && input.files[0], document);
    };
    button.addEventListener('click', onClick);
    teardown.push(function () { button.removeEventListener('click', onClick); });
  }

  /**
   * Resolve Snowdesk's default basemap's style, from the page's catalogue.
   *
   * @param {?Element} root The page's `[data-explorer]` element.
   * @returns {Promise<string|Object>} The style, or its URL, or ''.
   */
  async function resolveStyle(root) {
    var styleCore = self.pwaBasemapStyleCore;
    var basemap = styleCore && styleCore.resolveBasemap(
      null,
      core.readPayload(document, 'trip-basemaps'),
      (root && root.getAttribute('data-default-basemap-key')) || '',
    );
    if (!basemap) return '';
    try {
      return await styleCore.resolveStyle(basemap.key, basemap.url);
    } catch (_err) {
      return basemap.url;
    }
  }

  /**
   * Draw the landing's still, blurred map behind the card. Without
   * MapLibre or a style the backdrop stays the page's plain background.
   *
   * @param {HTMLElement} container The `[data-explorer-backdrop]` element.
   */
  async function drawBackdrop(container) {
    if (typeof maplibregl === 'undefined') return;
    var style = await resolveStyle(document.querySelector('[data-explorer]'));
    if (!style || document.querySelector('[data-explorer][data-explorer-state="result"]')) return;
    backdropMap = new maplibregl.Map(core.backdropOptions(container, style));
  }

  /** Lay the page out for a drawn result, dropping the backdrop. */
  function showResultLayout() {
    var root = document.querySelector('[data-explorer]');
    if (root) root.setAttribute('data-explorer-state', 'result');
    if (backdropMap) {
      backdropMap.remove();
      backdropMap = null;
    }
  }

  /**
   * Draw the map, once its style resolves.
   *
   * @param {HTMLElement} container The `[data-explorer-map]` element.
   * @param {Object} payload The upload's payload.
   * @param {?Object} selection The page's leg selection, or null.
   */
  async function drawMap(container, payload, selection) {
    if (typeof maplibregl === 'undefined') {
      container.textContent = STRINGS['map-failed'];
      return;
    }
    var root = document.querySelector('[data-explorer]');
    var style = await resolveStyle(root);
    var feature = payload.route;
    var map = new maplibregl.Map({
      container: container,
      style: style,
      bounds: core.fitBoundsFor(payload.bounds) || undefined,
      fitBoundsOptions: { padding: FIT_PADDING },
      maxBounds: core.maxBoundsFor(payload.max_bounds, payload.bounds) || undefined,
      attributionControl: { compact: true },
      cooperativeGestures: true,
    });
    currentMap = map;
    // The winter style past the Swiss border, as on /map/: without it a
    // track in Chamonix or St Anton sits on a blank map. Off the flag, or
    // with the script absent, the map is the winter style alone.
    if (typeof self.pwaBeyondSwitzerlandAttach === 'function') {
      self.pwaBeyondSwitzerlandAttach(map, /** @type {HTMLElement} */ (root));
    }
    map.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'top-right');
    attachControls(map);
    map.on('style.load', function () {
      core.installRoute(map, feature);
    });
    if (selection) {
      map.on('click', function (event) {
        pickOnMap(map, payload, selection, event.point);
      });
    }
  }

  /**
   * Hand the result's 3D switch and compass to the map, under its +/−, and
   * bind them to it. Either is skipped when its script is absent.
   *
   * @param {Object} map The MapLibre map.
   */
  function attachControls(map) {
    var controls = /** @type {HTMLElement|null} */ (document.querySelector('[data-explorer-map-controls]'));
    if (!controls) return;
    map.addControl({
      onAdd: function () {
        controls.hidden = false;
        return controls;
      },
      onRemove: function () {
        controls.remove();
      },
    }, 'top-right');
    var toggle = /** @type {HTMLElement|null} */ (controls.querySelector('#map-view-toggle'));
    var compass = /** @type {HTMLElement|null} */ (controls.querySelector('#map-compass'));
    if (toggle && self.pwaExplorer3d) {
      teardown.push(self.pwaExplorer3d.attach(map, {
        toggle: toggle,
        toast: document.getElementById('explorer-3d-toast'),
        maplibre: maplibregl,
        routePrefix: core.ROUTE_PREFIX,
      }));
    }
    if (compass && self.pwaMapCompass) teardown.push(self.pwaMapCompass.attach(map, compass));
  }

  /** Draw whatever the last swap put in the result area. */
  function drawResult() {
    clearResult();
    var payload = core.readPayload(document, 'explorer-payload');
    if (!payload || !payload.route) return;
    showResultLayout();
    var profile = document.querySelector('[data-explorer-profile]');
    var name = document.querySelector('[data-testid="explorer-route-name"]');
    var view = profile
      ? drawProfile(profile, payload.route, name ? name.textContent.trim() : '')
      : null;
    var selection = bindLegs(payload, view);
    var container = document.querySelector('[data-explorer-map]');
    if (container) drawMap(/** @type {HTMLElement} */ (container), payload, selection);
    bindDownload();
  }

  /** Bind the page, once. */
  function init() {
    var form = document.querySelector('[data-explorer-form]');
    if (form) bindDropZone(/** @type {HTMLFormElement} */ (form));
    var backdrop = document.querySelector('[data-explorer-backdrop]');
    if (backdrop) drawBackdrop(/** @type {HTMLElement} */ (backdrop));
    var result = document.querySelector('[data-explorer-result]');
    if (result) {
      result.addEventListener('htmx:beforeSwap', allowErrorSwap);
      result.addEventListener('htmx:afterSettle', drawResult);
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
