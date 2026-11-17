// @ts-check
/*
 * static/js/saved_flyout.js — the Saved rail folds behind one star on a
 * short viewport (SNOW-1520).
 *
 * The Saved rail (public/partials/_map_saved_rail.html) is five roundels
 * down the map's left side, one per Saved tab. Where they fit it is that
 * column and nothing more: static/js/saved_panel.js owns every roundel's
 * tap. Where the viewport is too short for them — 600px high or less,
 * `matchMedia('(max-height: 600px)')`, so exactly 600px folds — this
 * module sets `data-saved-mode="flyout"` on #map-saved-rail, map.css draws
 * the star alone, and the star opens the five as a horizontal row beside
 * it, in the same order.
 *
 *   - THE STAR TOGGLES THE ROW. `aria-expanded` on the star is the row's
 *     open state (so map.css inverts the star while the row is out), and
 *     `data-saved-open` on the rail is what shows the row.
 *   - A CHOICE FOLDS IT. A tap on one of the five opens that tab (saved
 *     _panel.js, which loads first and so hears the click first) and the
 *     row folds behind the star.
 *   - SO DOES A TAP ANYWHERE ELSE, Escape, and another overlay opening:
 *     the row registers with window.pwaMapOverlays as `saved-flyout`, the
 *     way #map-zoom-flyout does (map_zoom_control.js). It announces its own
 *     open only with Saved shut, so unfolding the row over an open Saved
 *     sheet, to switch its tab, does not close that sheet.
 *   - A RESIZE PAST THE THRESHOLD folds the row and changes the mode, so a
 *     row left open never stands as a column, or a column as a row.
 *   - FROM 640PX WIDE THE STAR JOINS THE TOP ROW. A viewport that short is
 *     too short for the shelf under search as well: the bottom-left stack
 *     rises into it (a phone on its side, 375px high, put the zoom roundel
 *     under the star). So map.css stands the star beside the search pill,
 *     and this module tells it where the pill ends: `--map-saved-star-left`
 *     on the rail, the pill row's right edge plus the 8px gap, in #map's
 *     coordinates, kept as the pill grows and shrinks with the name it
 *     shows. Below 640px the date row runs the width of the map, and the
 *     star stays on the shelf under the date, clear of the stack.
 *   - THE TOUR OPENS THE ROW (SNOW-1525). The map tour's Saved step
 *     (static/js/map_help.js, data-help-action="show-saved") dispatches
 *     'snowdesk:map-help-show-saved' as it is reached and
 *     'snowdesk:map-help-release-saved' as it is left. Folded, this opens
 *     the row for it, so the step rings the five and not the star alone,
 *     and folds it again on release. The row is the tour's while it holds
 *     it: a tap outside (the tour card's own Next) does not fold it. As a
 *     column, or with the rail not drawn (the installed app, whose tab bar
 *     replaces it), both events do nothing.
 *
 * Server-rendered as the rail (`data-saved-mode="rail"`), which is right
 * with no script: a short viewport then shows the column, cut off at
 * worst, never a star that opens nothing.
 *
 * Loads after saved_panel.js (static/js/bundles/map_surfaces.txt;
 * docs/decisions/the-map-page-ships-one-script-bundle.md).
 */
(function savedFlyoutInit() {
  'use strict';

  var SHORT_QUERY = '(max-height: 600px)';
  var GAP = 8;
  var OVERLAY_NAME = 'saved-flyout';
  var OPEN_ATTR = 'data-saved-open';

  var SHOW_EVENT = 'snowdesk:map-help-show-saved';
  var RELEASE_EVENT = 'snowdesk:map-help-release-saved';

  var rail = document.getElementById('map-saved-rail');
  var star = document.getElementById('map-saved-star');
  if (!rail || !star) return;
  var railEl = rail;
  var starEl = star;
  // True while the map tour holds the row open (SNOW-1525).
  var heldByTour = false;

  /** @returns {boolean} Whether the rail is folded behind the star. */
  function isFlyout() {
    return railEl.getAttribute('data-saved-mode') === 'flyout';
  }

  /** @returns {boolean} Whether the row is out. */
  function isOpen() {
    return railEl.hasAttribute(OPEN_ATTR);
  }

  /**
   * Show or fold the row. Opening it with Saved shut closes every other
   * overlay first, as any map overlay's open does.
   *
   * @param {boolean} open
   */
  function setOpen(open) {
    var next = open && isFlyout();
    if (next && !isOpen() && !window.pwaSavedPanel?.isOpen()) {
      window.pwaMapOverlays?.opening(OVERLAY_NAME);
    }
    if (next) railEl.setAttribute(OPEN_ATTR, '');
    else railEl.removeAttribute(OPEN_ATTR);
    if (!next) heldByTour = false;
    starEl.setAttribute('aria-expanded', next ? 'true' : 'false');
  }

  var cluster = document.getElementById('map-utility-cluster');
  var mapEl = document.getElementById('map');

  /**
   * Tell map.css where the search pill row ends, so a star standing in the
   * top row (from 640px wide) stands just beyond it. Cleared when the rail
   * is a column, so nothing stale is left on it.
   */
  function placeStar() {
    if (!isFlyout() || !cluster || !mapEl) {
      railEl.style.removeProperty('--map-saved-star-left');
      return;
    }
    var row = cluster.getBoundingClientRect();
    if (!(row.width > 0)) return;
    var left = Math.round(row.right - mapEl.getBoundingClientRect().left + GAP);
    railEl.style.setProperty('--map-saved-star-left', left + 'px');
  }

  /**
   * Take the mode from the viewport's height: the star and a row when it
   * is short, the column when the five fit. A change folds the row.
   *
   * @param {boolean} short
   */
  function applyMode(short) {
    var mode = short ? 'flyout' : 'rail';
    if (railEl.getAttribute('data-saved-mode') === mode) return;
    railEl.setAttribute('data-saved-mode', mode);
    setOpen(false);
    placeStar();
  }

  if (cluster && typeof ResizeObserver === 'function') {
    new ResizeObserver(placeStar).observe(cluster);
  }
  window.addEventListener('resize', placeStar);

  if (typeof window.matchMedia === 'function') {
    var query = window.matchMedia(SHORT_QUERY);
    applyMode(query.matches);
    var onChange = function (/** @type {MediaQueryListEvent} */ event) {
      applyMode(event.matches);
    };
    if (typeof query.addEventListener === 'function') query.addEventListener('change', onChange);
    else if (typeof query.addListener === 'function') query.addListener(onChange);
  }

  window.pwaMapOverlays?.register(OVERLAY_NAME, {
    isOpen: isOpen,
    close: function () {
      setOpen(false);
    },
  });

  starEl.addEventListener('click', function (event) {
    // Stopped, or the opening click would reach the outside-tap fold below
    // and close the row it just opened.
    event.stopPropagation();
    setOpen(!isOpen());
  });

  // A choice folds the row: saved_panel.js has opened its tab by now, its
  // listener being bound on the roundel itself. Anywhere else outside the
  // rail folds it too.
  document.addEventListener('click', function (event) {
    if (!isOpen() || heldByTour) return;
    var target = event.target instanceof Element ? event.target : null;
    if (target && railEl.contains(target) && !target.closest('[data-saved-choice]')) return;
    setOpen(false);
  });

  document.addEventListener('keydown', function (event) {
    if (event.key !== 'Escape' || !isOpen()) return;
    setOpen(false);
    starEl.focus();
  });

  /**
   * Whether CSS draws the rail at all: not in the installed phone app,
   * whose tab bar replaces it (static/css/map.css).
   *
   * @returns {boolean}
   */
  function railDrawn() {
    if (typeof railEl.checkVisibility === 'function') return railEl.checkVisibility();
    return getComputedStyle(railEl).display !== 'none';
  }

  // The map tour's Saved step: unfold the row for it, folded only.
  document.addEventListener(SHOW_EVENT, function () {
    if (!isFlyout() || !railDrawn()) return;
    setOpen(true);
    heldByTour = isOpen();
  });

  // Leaving the step folds the row the tour unfolded, and nothing else.
  document.addEventListener(RELEASE_EVENT, function () {
    if (!heldByTour) return;
    setOpen(false);
  });
}());
