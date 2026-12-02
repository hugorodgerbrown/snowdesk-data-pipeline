/*
 * static/js/map_hold.js — hold on the map to add a pin or report there
 * (SNOW-1485).
 *
 * A finger held still on the map for half a second (static/js/
 * map_hold_core.js decides that) drops the shared place pin under it; on a
 * desktop a right-click does the same. The map slides that spot under the
 * pin, clear of a small bar (#map-hold-bar, includes/_map_hold_bar.html):
 * "Move the map to fine-tune.", ×, Save pin and Report. The reader pans to
 * fine-tune, exactly as when placing from a panel's +, because the placing
 * IS window.PlacePicker's (static/js/place_picker.js).
 *
 * A hold, in order:
 *   1. the held screen point becomes lng/lat (``map.unproject``);
 *   2. the camera is snapshotted (zoom, bearing, pitch, and the point at
 *      the middle of the map's container — not ``getCenter()``, which is
 *      the middle of the PADDED viewport: the bar's opening closes any
 *      detent sheet, whose teardown drops its padding, so a padded centre
 *      restored under no padding would land the map half a sheet off);
 *   3. the bar opens (a MapSheet, so it takes part in Escape, outside
 *      dismissal and window.pwaMapOverlays' one-overlay-at-a-time), before
 *      the picker arms — the sheets it closes deactivate the picker in their
 *      own teardown, and must do that before it is armed, not after;
 *   4. ``PlacePicker.activate({ recenterTo, occludedBy: bar, onChange })``
 *      puts the point under the pin and clears the map down to the basemap
 *      (PlacementFocus).
 *
 * ONE SESSION, ONE TEARDOWN. ``session`` is null when idle, and every way
 * out goes through ``end(reason)``, which runs once — a second call finds no
 * session and does nothing:
 *   - × and Escape, outside dismissal, and another overlay opening over the
 *     bar all close it through MapSheet, whose teardown deactivates the
 *     picker (layers and padding back) and calls ``end('cancel')``, which
 *     then ``jumpTo``s the snapshot: the map is put back as it was;
 *   - Save pin and Report read the picker's last coordinate, run
 *     ``end('handoff')`` — the same close, with the camera left where the
 *     reader fine-tuned it — and then call
 *     ``window.pwaFavouritesSheet.createAt`` or
 *     ``window.pwaReportSheet.reportAt`` (lat, lon). The receiving sheet
 *     arms its own placement, or none, as it does today, and its gate
 *     answers a reader who cannot save or report.
 *
 * A HOLD WORKS ANYWHERE, a resort, a saved pin or a report included (Hugo,
 * 10 Nov 2026). The click a lifted finger sends after a hold is swallowed
 * once, by a capture-phase listener on the map container, so the object
 * under the finger does not open its sheet over the bar; a tap without a
 * hold reaches the map as before. A hold while the picker is already armed
 * (a pin being placed from a panel) is ignored.
 *
 * THE PLACING STEP (Hugo, 25 Nov 2026). A point placed from a panel's +
 * (Saved › Observations, the Trip notes sheet's + Add observation, Saved ›
 * Places) starts here too, through ``window.pwaMapHold.place(options)``.
 * Placing is two operations: first drop the pin, then fine-tune it by
 * moving the map. The same bar opens with another body
 * (``#map-place-bar-template``, includes/_map_hold_bar.html with
 * ``mode="place"``), in two stages:
 *   1. DROP — Cancel and Place pin, over a map cleared to the basemap
 *      (PlacementFocus) with NO pin on it.
 *   2. PLACED — Place pin drops the pin in the middle of the map left in
 *      view (PlacePicker armed, the bar as its ``occludedBy``), and the
 *      bar's row becomes Cancel and ONE task CTA named for the flow
 *      (``options.cta``: ``'observation'`` → Add observation,
 *      ``'favourite'`` → Save pin). Nothing is handed over yet: the reader
 *      sees the pin land and moves the map under it. The step is not
 *      labelled.
 * The CTA hands the point under the pin over with
 * ``options.onPlaced(lat, lon)``; the receiving sheet opens its form
 * there, placed, and arms PlacePicker again with the form as
 * ``occludedBy``, so the pin stays in view above it and the map still
 * moves under the pin until the form is sent. Cancel, Escape and a click
 * outside, at either stage, put the camera back as it was and call
 * ``options.onCancel``. Nothing here ever asks for the device's position:
 * the pin goes where the reader drops it. ``options.frame`` ([west, south,
 * east, north]) frames that box first, through window.pwaMapFocus.bounds:
 * a trip's line, so a trip's observation is placed where it happened. The
 * camera restored on Cancel is the one before that framing. With
 * ``options.keepTripLine`` that line stays drawn while everything else is
 * cleared (PlacementFocus.enter's option, passed on to PlacePicker); the
 * receiving form keeps it the same way.
 *
 * Loaded from static/js/bundles/map_surfaces.txt after place_picker.js and
 * map_sheet.js, before favourites.js and report.js. The map does not exist
 * when this runs (the map bundle loads after the surfaces), so it binds once
 * window.snowdeskMapState has one.
 */

(function () {
  'use strict';

  const core = window.pwaMapHoldCore;
  const bar = document.getElementById('map-hold-bar');
  const template = /** @type {HTMLTemplateElement|null} */ (
    document.getElementById('map-hold-bar-template')
  );
  const placeTemplate = /** @type {HTMLTemplateElement|null} */ (
    document.getElementById('map-place-bar-template')
  );
  if (!core || !bar || !template || !window.MapSheet) return;

  /**
   * @typedef {{
   *   camera: { center: [number, number], zoom: number, bearing: number, pitch: number },
   *   lat: number|null,
   *   lon: number|null,
   *   cta?: 'observation'|'favourite',
   *   keepTripLine?: boolean,
   *   onPlaced?: (lat: number, lon: number) => void,
   *   onCancel?: () => void,
   * }} HoldSession
   */

  /** @type {HoldSession|null} The hold in progress, or null when idle. */
  let session = null;

  /** @type {any} The map, once bound. */
  let boundMap = null;

  const controller = window.MapSheet.attach(bar, {
    // Every close of the bar (×, Escape, a click outside it, another
    // overlay opening) runs this, after MapSheet has deactivated the picker.
    onTeardown: function () {
      // Another overlay opening over the bar is not the
      // reader cancelling, so it must not send them back where they were.
      end(window.pwaMapOverlays?.displacing?.() ? 'displaced' : 'cancel');
    },
  });

  /** @returns {any} The map, or null until map.js has made one. */
  function getMap() {
    return (window.snowdeskMapState && window.snowdeskMapState.map) || null;
  }

  /**
   * Leave the hold, once. ``cancel`` puts the camera back where it was
   * before the hold and calls ``onCancel``; ``displaced`` (another overlay
   * opened over the bar) puts the camera back but calls nothing, since the
   * reader has gone elsewhere; ``handoff`` leaves the camera where the
   * reader fine-tuned it.
   *
   * @param {'cancel'|'displaced'|'handoff'} reason
   * @returns {void}
   */
  function end(reason) {
    const ending = session;
    if (!ending) return;
    session = null;
    // Closing runs MapSheet's teardown: the picker is deactivated there
    // (layers and padding back) before the camera moves below, and its call
    // back into end() finds no session.
    if (controller.isOpen()) controller.close();
    // The placing step cleared the map itself, with no picker to undo it.
    window.PlacementFocus?.exit();
    if (reason !== 'handoff' && boundMap) restoreCamera(boundMap, ending.camera);
    if (reason === 'cancel' && ending.onCancel) ending.onCancel();
  }

  /**
   * Put the camera back so the snapshotted point sits in the middle of the
   * map's container again, whatever padding the map carries now.
   *
   * ``jumpTo`` places ``center`` in the middle of the padded viewport, so
   * the jump is followed by an instant pan of half the padding's imbalance
   * — nothing when the map carries no padding.
   *
   * @param {any} map
   * @param {HoldSession['camera']} camera
   * @returns {void}
   */
  function restoreCamera(map, camera) {
    map.jumpTo(camera);
    const padding = map.getPadding ? map.getPadding() : null;
    if (!padding) return;
    const dx = ((padding.left || 0) - (padding.right || 0)) / 2;
    const dy = ((padding.top || 0) - (padding.bottom || 0)) / 2;
    if (dx || dy) map.panBy([dx, dy], { duration: 0 });
  }

  /**
   * The camera now, with the point in the middle of the map's container
   * (not ``getCenter()``: see the header, step 2).
   *
   * @param {any} map
   * @returns {HoldSession['camera']}
   */
  function snapshotCamera(map) {
    const box = map.getContainer();
    const centre = map.unproject([box.clientWidth / 2, box.clientHeight / 2]);
    return {
      center: [centre.lng, centre.lat],
      zoom: map.getZoom(),
      bearing: map.getBearing(),
      pitch: map.getPitch(),
    };
  }

  /**
   * The placing step: open the bar on Place pin and Cancel, over a map
   * cleared to the basemap, with no pin yet.
   *
   * @param {{
   *   onPlaced: (lat: number, lon: number) => void,
   *   onCancel?: () => void,
   *   frame?: ?number[],
   *   cta?: 'observation'|'favourite',
   *   keepTripLine?: boolean,
   * }} options
   * @returns {boolean} Whether the step opened; false with no map, or with
   *   a hold or a placement already under way.
   */
  function place(options) {
    const map = boundMap || getMap();
    if (!map || session || !placeTemplate || !options || !options.onPlaced) return false;
    if (window.PlacePicker && window.PlacePicker.isActive()) return false;
    boundMap = map;
    session = {
      camera: snapshotCamera(map),
      lat: null,
      lon: null,
      cta: options.cta === 'favourite' ? 'favourite' : 'observation',
      keepTripLine: !!options.keepTripLine,
      onPlaced: options.onPlaced,
      onCancel: options.onCancel,
    };
    bar.replaceChildren(placeTemplate.content.cloneNode(true));
    showStage('drop');
    controller.open();
    window.PlacementFocus?.enter({ keepTripLine: session.keepTripLine });
    const frame = options.frame;
    if (Array.isArray(frame) && frame.length === 4) window.pwaMapFocus?.bounds(frame);
    return true;
  }

  /**
   * Show one row of the placing bar's buttons and hide the others.
   *
   * @param {string} stage ``drop``, ``observation`` or ``favourite``.
   * @returns {void}
   */
  function showStage(stage) {
    bar.querySelectorAll('[data-place-stage]').forEach(function (row) {
      /** @type {HTMLElement} */ (row).hidden = row.getAttribute('data-place-stage') !== stage;
    });
  }

  /**
   * Place pin: drop the pin in the middle of the map left in view, and
   * turn the bar's row into Cancel and the flow's CTA. The point is read
   * on every pan; nothing is handed over until the CTA.
   *
   * @returns {void}
   */
  function dropPin() {
    const current = session;
    if (!current || !current.onPlaced || current.lat != null) return;
    showStage(current.cta || 'observation');
    window.PlacePicker?.activate({
      occludedBy: bar,
      keepTripLine: current.keepTripLine,
      onChange: function (lat, lon) {
        current.lat = lat;
        current.lon = lon;
      },
    });
  }

  /**
   * The CTA: hand the point under the pin to the step's ``onPlaced``,
   * leaving the camera where the reader fine-tuned it.
   *
   * @returns {void}
   */
  function confirmPin() {
    const current = session;
    if (!current || !current.onPlaced) return;
    const lat = current.lat;
    const lon = current.lon;
    if (lat == null || lon == null) return;
    const onPlaced = current.onPlaced;
    end('handoff');
    onPlaced(lat, lon);
  }

  /**
   * A hold happened at ``point`` (container pixels): drop the pin there.
   *
   * @param {{ x: number, y: number }} point
   * @returns {void}
   */
  function startHold(point) {
    const map = boundMap;
    if (!map || session) return;
    if (window.PlacePicker && window.PlacePicker.isActive()) return;

    const at = map.unproject([point.x, point.y]);
    session = {
      camera: snapshotCamera(map),
      lat: at.lat,
      lon: at.lng,
    };
    const current = session;

    bar.replaceChildren(template.content.cloneNode(true));
    controller.open();

    window.PlacePicker?.activate({
      recenterTo: [at.lng, at.lat],
      occludedBy: bar,
      onChange: function (lat, lon) {
        current.lat = lat;
        current.lon = lon;
      },
    });
  }

  // Save pin and Report. stopPropagation, because the bar's body is gone
  // (MapSheet empties it on close) by the time a document listener would
  // see this click: the receiving sheet's own click-outside check would
  // find the button outside it and close the sheet it has just opened.
  bar.addEventListener('click', function (event) {
    const target = /** @type {HTMLElement} */ (event.target);
    if (!target || !target.closest || !session) return;
    // Place pin and the placing step's CTA: stopPropagation, for the
    // reason above.
    if (target.closest('[data-action="place-pin"]')) {
      event.stopPropagation();
      dropPin();
      return;
    }
    if (target.closest('[data-action="place-confirm"]')) {
      event.stopPropagation();
      confirmPin();
      return;
    }
    const button = target.closest('[data-hold-action]');
    if (!button) return;
    event.stopPropagation();
    const action = button.getAttribute('data-hold-action');
    const lat = session.lat;
    const lon = session.lon;
    end('handoff');
    if (lat == null || lon == null) return;
    if (action === 'save-pin') window.pwaFavouritesSheet?.createAt(lat, lon);
    else if (action === 'report') window.pwaReportSheet?.reportAt(lat, lon);
  });

  window.pwaMapHold = Object.freeze({
    place: place,
    isActive: function () {
      return session !== null;
    },
  });

  const detector = core.createDetector({ onHold: startHold });

  /**
   * The touch points of a MapLibre touch event, in container pixels.
   *
   * @param {any} event
   * @returns {Array<{ x: number, y: number }>}
   */
  function pointsOf(event) {
    return (event && event.points) || [];
  }

  /**
   * How many fingers are still down once this touch event has run.
   *
   * @param {any} event - A MapLibre touch event.
   * @returns {number}
   */
  function remainingTouches(event) {
    const touches = event && event.originalEvent && event.originalEvent.touches;
    return touches ? touches.length : 0;
  }

  /**
   * Wire the map's touches, gestures and right-click to the detector, once
   * the map exists.
   *
   * @returns {void}
   */
  function bindMap() {
    const map = getMap();
    if (!map) {
      window.setTimeout(bindMap, 200);
      return;
    }
    boundMap = map;
    map.on('touchstart', function (event) {
      detector.touchStart(pointsOf(event));
    });
    map.on('touchmove', function (event) {
      detector.touchMove(pointsOf(event));
    });
    map.on('touchend', function (event) {
      detector.touchEnd(remainingTouches(event));
    });
    map.on('touchcancel', function (event) {
      detector.touchEnd(remainingTouches(event));
    });
    map.on('dragstart', function () {
      detector.cancel();
    });
    map.on('zoomstart', function () {
      detector.cancel();
    });
    // MapLibre already drops the contextmenu that ends a right-drag rotate,
    // and prevents the browser's own menu while anything listens.
    map.on('contextmenu', function (event) {
      if (event && event.originalEvent) event.originalEvent.preventDefault();
      detector.contextMenu(event.point);
    });
    // The click that follows a touch hold, swallowed before MapLibre (on the
    // canvas container, inside this element) can turn it into a tap on
    // whatever object was under the finger.
    map.getContainer().addEventListener(
      'click',
      function (event) {
        if (!detector.takeClick()) return;
        event.stopPropagation();
        event.preventDefault();
      },
      true,
    );
  }
  bindMap();
}());
