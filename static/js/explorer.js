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
 * ## The timeline and Play (Hugo, 23 Nov 2026)
 *
 * A recorded day's payload carries `timeline`: its legs and stops as
 * blocks, by the clock. They are drawn under the profile
 * (`drawTimeline`), with hour ticks (`timelineTicks`). A tap on a leg's
 * block selects the leg; a tap on a stop's selects the stop, whose card
 * shows, with a dot on the map and the profile's cursor at its place.
 * Play runs the day in `PLAY_MS` (`createPlayback`): a dot moves along the
 * map and the profile, the card follows the leg or stop it is on, and the
 * readout beside Play is the time since the start.
 *
 * ## Download GPX
 *
 * Saves the file the drop zone's input still holds (`saveFile`). Nothing
 * is sent.
 *
 * ## Remove from the route, and Undo (SNOW-1560)
 *
 * A recorded day's first and last leg cards carry "Remove from the
 * route", and the day header, once trimmed, Undo. Either works out the
 * next state (`pwaExplorerCore.trimWindow`, `createTrim`), writes it to
 * the drop zone form's hidden `trim_*` fields and posts the file again,
 * the camera held as the staff "Smallest leg" step holds it
 * (`holdCamera`). A file chosen afresh starts untrimmed (`bindFreshFile`).
 * Once trimmed, Download is a submit to /download/, rendered so by the
 * server.
 *
 * ## Start again
 *
 * The day header's button asks first, in the browser's own dialog, as
 * the file on the page goes with it (Hugo, 24 Nov 2026). Confirmed, it
 * clears the result, the file, the trim and the
 * page's result state, and draws the blurred backdrop again, so the empty
 * page and its drop zone are back.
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
    play: 'Play',
    pause: 'Pause',
    'start-again-confirm': 'Start again? This removes your GPX file from the page, along with any legs you have trimmed. The file on your device is not affected.',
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
  /**
   * The view to keep when the staff "Smallest leg" control re-splits the
   * same file, or null.
   * @type {?{center: Object, zoom: number, bearing: number, pitch: number}}
   */
  var heldCamera = null;
  /** Whether the map being replaced was in 3D, so the next one is too. */
  var held3d = false;
  /** Whether the current map is still loading on its way back into 3D. */
  var resuming3d = false;
  /** The drawn profile's segment count, which places the leader band's top. */
  var profileSamples = 0;
  /** The landing's blurred backdrop map, until a result replaces it. */
  var backdropMap = null;
  /** SNOW-1560: the trim, kept across results in the form's hidden fields. */
  var trim = core.createTrim({
    from: /** @type {HTMLInputElement|null} */ (document.querySelector('[data-explorer-trim-input="from"]')),
    to: /** @type {HTMLInputElement|null} */ (document.querySelector('[data-explorer-trim-input="to"]')),
    startLegs: /** @type {HTMLInputElement|null} */ (document.querySelector('[data-explorer-trim-input="startLegs"]')),
    endLegs: /** @type {HTMLInputElement|null} */ (document.querySelector('[data-explorer-trim-input="endLegs"]')),
  });
  /**
   * Posts the file the drop zone holds again, without clearing the trim;
   * set once the input is bound.
   * @type {function(): void}
   */
  var repost = function () {};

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
    // SNOW-1560: a file the visitor chooses starts untrimmed; the page's
    // own re-posts keep the trim.
    repost = core.bindFreshFile(input, function () { trim.clear(); }).repost;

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
    // The page is at work for the whole request: the drop zone on the
    // landing card, or a staff re-split's fade and bar on the result.
    var root = document.querySelector('[data-explorer]');
    form.addEventListener('htmx:beforeRequest', function () {
      step('request');
      if (root) root.setAttribute('data-explorer-busy', '');
    });
    form.addEventListener('htmx:afterRequest', function (event) {
      step('settle');
      if (root) root.removeAttribute('data-explorer-busy');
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
    profileSamples = read.sampleCount;
    view.draw(read.profile, read.legs, read.sampleCount, read.spanM, name, read.lifts, []);
    return view;
  }

  /**
   * Wire the selection, a leg or a stop: the profile, the map, the
   * timeline, the cards and their ×, and Play.
   *
   * @param {Object} payload The upload's payload.
   * @param {?Object} view The profile view, or null.
   * @returns {?Object} The leg selection, for the map's tap.
   */
  function bindLegs(payload, view) {
    var rows = Array.isArray(payload.breakdown) ? payload.breakdown : [];
    var cards = document.querySelector('[data-explorer-legs]');
    if (!rows.length) return null;
    var line = (payload.route.geometry && payload.route.geometry.coordinates) || [];
    var tl = payload.timeline && Array.isArray(payload.timeline.blocks) ? payload.timeline : null;
    var blocks = tl ? tl.blocks : [];
    var rects = [];
    /** The selected stop's block index, or null. */
    var stop = null;
    /** Where Play is, while it runs: a block index and a position. */
    var playhead = null;

    function setMark(point) {
      var source = currentMap && currentMap.getSource(core.MARK_SOURCE);
      if (source) source.setData(core.markData(point));
    }

    function render() {
      var row = selection.current();
      var leg = row ? rows.indexOf(row) : null;
      core.highlightRow(currentMap, view, payload.route, row);
      // A stop has time but no stretch: every leg fades while it is on.
      if (view && view.lane && stop !== null) view.lane.setAttribute('data-highlighting', '');
      if (cards) core.showCard(cards, row ? { leg: leg } : stop !== null ? { stop: stop } : null);
      rects.forEach(function (rect, i) {
        var on = (row && blocks[i].leg === leg) || stop === i;
        if ((row || stop !== null) && !on) rect.setAttribute('data-dim', '');
        else rect.removeAttribute('data-dim');
        rect.toggleAttribute('data-on', !!on);
      });
      drawLeader(row, leg);
      if (playhead) {
        setMark(core.pointOnLine(line, playhead.vertex));
        if (view) view.cursor(Math.round(playhead.segment));
      } else if (stop !== null) {
        setMark(core.pointOnLine(line, blocks[stop].point_from));
        if (view) view.cursor(blocks[stop].from);
      } else {
        setMark(null);
        if (view) view.cursor(null);
      }
    }

    var leader = document.querySelector('[data-explorer-leader-band]');

    /**
     * Draw the band from the selected leg on the profile to its blocks on
     * the timeline, or hide it with no leg selected.
     *
     * @param {?Object} row The selected leg.
     * @param {?number} leg Its index in the breakdown.
     */
    function drawLeader(row, leg) {
      if (!leader) return;
      var band = tl && leg !== null
        ? core.leaderBand(row, leg, blocks, profileSamples, tl.total_s)
        : null;
      if (!band) {
        leader.setAttribute('visibility', 'hidden');
        return;
      }
      var x = band.top.concat(band.bottom).map(function (f) { return (f * 1000).toFixed(1); });
      leader.setAttribute('data-kind', row.kind);
      var path = leader.querySelector('path');
      if (path) {
        path.setAttribute('d', 'M' + x[0] + ' 0 L' + x[1] + ' 0 L' + x[3] + ' 44 L' + x[2] + ' 44 Z');
      }
      var edges = leader.querySelectorAll('line');
      [[x[0], x[2]], [x[1], x[3]]].forEach(function (pair, i) {
        if (!edges[i]) return;
        edges[i].setAttribute('x1', pair[0]);
        edges[i].setAttribute('x2', pair[1]);
      });
      leader.setAttribute('visibility', 'visible');
    }

    var selection = core.createLegSelection(function (row) {
      if (row) stop = null;
      render();
    });

    /** Select a stop, or clear it on a second tap. */
    function selectStop(i, toggle) {
      stop = toggle && stop === i ? null : i;
      if (selection.current()) selection.clear();
      else render();
    }

    /** Put the selection on whatever the playhead is over, without toggling. */
    function follow(i) {
      var block = blocks[i];
      if (block.leg === null) {
        if (stop !== i) selectStop(i, false);
        return;
      }
      var row = rows[block.leg];
      if (selection.current() !== row) selection.select(row);
    }

    if (view) {
      teardown.push(core.bindProfilePick(view, view.lane, function (index) {
        var row = core.legAtSegment(rows, index);
        if (row) selection.select(row);
      }));
      teardown.push(core.bindProfileKeys(view.lane, rows, selection, STRINGS['legs-keys']));
      // The focus ring shows for the keyboard only (Tab or the arrows): a
      // tap or a click leaves none, and nor does a shortcut such as a
      // screenshot's (Hugo, 24 Nov 2026).
      var lane = view.lane;
      var onKey = function (event) {
        if (core.movesFocus(event)) lane.setAttribute('data-keyed', '');
      };
      var onPointer = function () { lane.removeAttribute('data-keyed'); };
      document.addEventListener('keydown', onKey, true);
      document.addEventListener('pointerdown', onPointer, true);
      teardown.push(function () {
        document.removeEventListener('keydown', onKey, true);
        document.removeEventListener('pointerdown', onPointer, true);
      });
    }
    if (cards) {
      var onClear = function (event) {
        var target = /** @type {Element} */ (event.target);
        if (target.closest && target.closest('[data-action="clear-leg"]')) {
          if (playback) playback.pause();
          playhead = null;
          stop = null;
          if (selection.current()) selection.clear();
          else render();
        }
      };
      cards.addEventListener('click', onClear);
      teardown.push(function () { cards.removeEventListener('click', onClear); });
    }

    var playback = tl ? bindTimeline(tl, {
      onRects: function (drawn) { rects = drawn; },
      onPick: function (i) {
        playback.pause();
        playhead = null;
        var block = blocks[i];
        if (block.leg === null) selectStop(i, true);
        else selection.select(rows[block.leg]);
      },
      onFrame: function (t) {
        var i = core.blockAt(blocks, t);
        playhead = core.positionAt(blocks[i], t);
        follow(i);
        render();
      },
    }) : null;
    return selection;
  }

  /**
   * Draw the timeline and bind its taps, its ticks and Play.
   *
   * @param {{clock_s: number, total_s: number, blocks: Array<Object>}} tl The payload's timeline.
   * @param {{onRects: function(Array<Element>): void, onPick: function(number): void, onFrame: function(number): void}} hooks
   * @returns {?Object} The playback, or null with no timeline on the page.
   */
  function bindTimeline(tl, hooks) {
    var root = document.querySelector('[data-explorer-timeline]');
    var svg = root && root.querySelector('[data-explorer-timeline-bar]');
    if (!root || !svg) return null;
    var head = svg.querySelector('[data-explorer-timeline-head]');
    var button = root.querySelector('[data-action="play"]');
    var readout = root.querySelector('[data-explorer-elapsed]');
    var total = ' / ' + core.elapsedLabel(tl.total_s);
    var rects = core.drawTimeline(svg, tl.blocks, tl.total_s);
    if (head) svg.appendChild(head);
    hooks.onRects(rects);

    var ticks = root.querySelector('[data-explorer-timeline-ticks]');
    if (ticks) {
      var narrow = svg.getBoundingClientRect().width < 600;
      core.timelineTicks(tl.clock_s, tl.total_s, narrow ? 2 : 1).forEach(function (tick) {
        var label = document.createElement('span');
        label.className = 'absolute';
        label.style.left = (tick.at * 100) + '%';
        label.style.transform = tick.at === 0 ? 'none' : tick.at === 1 ? 'translateX(-100%)' : 'translateX(-50%)';
        label.textContent = tick.label;
        ticks.appendChild(label);
      });
    }

    var onClick = function (event) {
      var target = /** @type {Element} */ (event.target);
      var rect = target.closest && target.closest('[data-timeline-block]');
      if (rect) hooks.onPick(Number(rect.getAttribute('data-timeline-block')));
    };
    svg.addEventListener('click', onClick);

    var playback = core.createPlayback({
      totalS: tl.total_s,
      onFrame: function (t) {
        if (head) {
          var x = String((t / tl.total_s) * 1000);
          head.setAttribute('x1', x);
          head.setAttribute('x2', x);
          head.setAttribute('visibility', 'visible');
        }
        if (readout) readout.textContent = core.elapsedLabel(t) + total;
        hooks.onFrame(t);
      },
      onState: function (playing) {
        if (button) button.textContent = playing ? STRINGS.pause : STRINGS.play;
      },
    });
    var onPlay = function () { playback.toggle(); };
    if (button) button.addEventListener('click', onPlay);
    teardown.push(function () {
      playback.pause();
      svg.removeEventListener('click', onClick);
      if (button) button.removeEventListener('click', onPlay);
    });
    return playback;
  }

  /** Clear the result and show the empty page, with its drop zone, again. */
  function startAgain() {
    clearResult();
    var result = document.querySelector('[data-explorer-result]');
    if (result) result.innerHTML = '';
    var input = /** @type {HTMLInputElement|null} */ (document.querySelector('[data-explorer-input]'));
    if (input) input.value = '';
    var minLeg = /** @type {HTMLInputElement|null} */ (document.querySelector('[data-explorer-min-leg-input]'));
    if (minLeg) minLeg.value = '';
    trim.clear();
    heldCamera = null;
    held3d = false;
    var root = document.querySelector('[data-explorer]');
    if (root) root.removeAttribute('data-explorer-state');
    var backdrop = document.querySelector('[data-explorer-backdrop]');
    if (backdrop && !backdropMap) drawBackdrop(/** @type {HTMLElement} */ (backdrop));
    (document.scrollingElement || document.documentElement).scrollTop = 0;
  }

  /**
   * Bind the staff "Smallest leg" control (Hugo, 23 Nov 2026). A step
   * posts the file the drop zone still holds again, with the new height,
   * and the camera is kept for the redraw.
   */
  function bindMinLeg() {
    var control = document.querySelector('[data-explorer-min-leg]');
    var field = /** @type {HTMLInputElement|null} */ (document.querySelector('[data-explorer-min-leg-input]'));
    var input = /** @type {HTMLInputElement|null} */ (document.querySelector('[data-explorer-input]'));
    if (!control || !field || !input || !input.files || !input.files.length) return;
    /** @param {Event} event */
    function onClick(event) {
      var button = /** @type {Element} */ (event.target).closest('[data-action="min-leg-step"]');
      if (!button || !control || !field || !input) return;
      var current = Number(control.getAttribute('data-explorer-min-leg'));
      var next = core.nextMinLeg(current, Number(button.getAttribute('data-step')));
      if (next === current) return;
      field.value = String(next);
      // One re-split at a time: the swap brings a fresh, enabled stepper,
      // so a click while this one is in flight cannot be lost.
      control.querySelectorAll('[data-action="min-leg-step"]').forEach(function (step) {
        /** @type {HTMLButtonElement} */ (step).disabled = true;
      });
      control.setAttribute('aria-busy', 'true');
      holdCamera();
      repost();
    }
    control.addEventListener('click', onClick);
    teardown.push(function () { control.removeEventListener('click', onClick); });
  }

  /** Keep the map's view, and its 3D, for the redraw a re-post brings. */
  function holdCamera() {
    // Still 3D if an earlier step's map is on its way back into it.
    held3d = held3d || resuming3d || document.documentElement.dataset.mapView === '3d';
    if (currentMap) {
      heldCamera = {
        center: currentMap.getCenter(),
        zoom: currentMap.getZoom(),
        bearing: currentMap.getBearing(),
        pitch: currentMap.getPitch(),
      };
    }
  }

  /**
   * Bind "Remove from the route" and Undo (SNOW-1560). Each writes the
   * trim's next state to the form's hidden fields and posts the file
   * again, the camera held.
   *
   * @param {Object} payload The upload's payload.
   */
  function bindTrim(payload) {
    var layout = document.querySelector('[data-explorer-layout]');
    var input = /** @type {HTMLInputElement|null} */ (document.querySelector('[data-explorer-input]'));
    if (!layout || !input || !input.files || !input.files.length) return;
    var blocks = payload.timeline && Array.isArray(payload.timeline.blocks) ? payload.timeline.blocks : [];
    /** @param {Event} event */
    function onClick(event) {
      var target = /** @type {Element} */ (event.target);
      var button = target.closest && target.closest('[data-action="remove-leg"], [data-action="undo-trim"]');
      if (!button) return;
      var changed;
      if (button.getAttribute('data-action') === 'undo-trim') {
        changed = trim.undo();
      } else {
        var end = button.getAttribute('data-trim-end') === 'end' ? 'end' : 'start';
        changed = trim.remove(
          core.trimWindow(payload.breakdown || [], blocks, payload.started_at, trim.state(), end),
          end,
        );
      }
      if (!changed) return;
      // One re-post at a time: the swap brings fresh, enabled buttons.
      /** @type {HTMLButtonElement} */ (button).disabled = true;
      holdCamera();
      repost();
    }
    layout.addEventListener('click', onClick);
    teardown.push(function () { layout.removeEventListener('click', onClick); });
  }

  /** Bind the day header's Start again. */
  function bindStartAgain() {
    var button = document.querySelector('[data-action="start-again"]');
    if (!button) return;
    function onClick() {
      if (core.confirmStartAgain(STRINGS['start-again-confirm'])) startAgain();
    }
    button.addEventListener('click', onClick);
    teardown.push(function () { button.removeEventListener('click', onClick); });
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
    core.collapseAttribution(backdropMap);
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
    core.collapseAttribution(map);
    // A staff re-split keeps the view the last map had. In 3D the camera
    // goes back once the relief is on (below), past the flat pitch ceiling.
    var camera = heldCamera;
    var resume3d = held3d;
    heldCamera = null;
    held3d = false;
    resuming3d = resume3d;
    if (camera && !resume3d) map.jumpTo(camera);
    // The winter style past the Swiss border, as on /map/: without it a
    // track in Chamonix or St Anton sits on a blank map. Off the flag, or
    // with the script absent, the map is the winter style alone.
    if (typeof self.pwaBeyondSwitzerlandAttach === 'function') {
      self.pwaBeyondSwitzerlandAttach(map, /** @type {HTMLElement} */ (root));
    }
    map.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'top-right');
    attachControls(map, resume3d);
    if (resume3d) {
      map.once('style.load', function () {
        resuming3d = false;
        if (camera) map.jumpTo(camera);
      });
    }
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
   * @param {boolean} resume3d Open it in 3D: the map it replaces was.
   */
  function attachControls(map, resume3d) {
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
        resume3d: resume3d,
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
    bindStartAgain();
    bindMinLeg();
    bindTrim(payload);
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
