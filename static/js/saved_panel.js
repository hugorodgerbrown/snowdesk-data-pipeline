// @ts-check
/*
 * static/js/saved_panel.js — Saved, the one panel for the reader's places,
 * routes, trips, observations and downloads, on every screen (SNOW-1481;
 * Downloads since SNOW-1518).
 *
 * Saved is five existing sheets — the favourites, routes, trips, report and
 * downloads sheets (window.pwaFavouritesSheet / pwaRoutesSheet /
 * pwaTripsSheet / pwaReportSheet / pwaDownloadsSheet), one at a time —
 * switched by the tabs each renders in its header
 * (includes/_saved_tabs.html). SNOW-1479 built it for the
 * installed phone app's Saved tab, inside static/js/app_tabbar.js; this
 * module is that logic moved out, so the Saved rail
 * (public/partials/_map_saved_rail.html) opens the same panel on a desktop
 * and in a phone browser. The tab bar calls it for its Saved tab.
 *
 *   - EACH RAIL ROUNDEL OPENS ITS TAB (SNOW-1520). The five roundels carry
 *     `data-saved-choice`; a tap opens Saved at that tab (`openAt`), in
 *     place if Saved is open on another, and a tap on the roundel already
 *     inverted closes it. This module owns those clicks: favourites.js,
 *     routes.js, report.js and map_custom_download.js bind none of their
 *     own, so no two handlers compete for one tap.
 *   - THE TAB ON SHOW OWNS A ROUNDEL (SNOW-1516). `aria-expanded` is true
 *     on the rail roundel for the Saved tab showing, and map.css inverts
 *     it. A tab switch moves it. A direct report form lights the
 *     binoculars too: it is the binoculars' sheet, though not Saved. Only
 *     this module paints the five, so they can never disagree.
 *   - A TAB SWITCHES IN PLACE. Choosing another Saved tab (`saved-tab`
 *     radios) closes one sheet as it opens its sibling in the same task, so
 *     only the content changes; `data-saved-go` does the same from a
 *     control (the Trips picker's no-routes item goes to Routes). On a
 *     phone the sibling keeps the height, half or full (SNOW-1486), through
 *     window.MapSheet.handOff.
 *   - A FIRST OPEN RISES. The sheet is marked `data-tab-open` for the
 *     length of map.css's rise animation; a tab switch is not marked.
 *   - SIGNED OUT, all five tabs show (SNOW-1518): each list a visitor
 *     cannot have invites them to sign in (Trips' since SNOW-1518), and
 *     Downloads lists what the device holds. Saved
 *     reopens on the tab a visitor left it on, as it does for a reader.
 *   - DOWNLOADS NEEDS NO NETWORK. Its sheet reads this device
 *     (map_downloads_manager.js), and a switch to it makes no request, so
 *     the tab works offline from the cached map page.
 *   - OPENED FROM OUTSIDE ON A TAB. `switchTo(choice)` with Saved shut
 *     opens it on that tab, rising as a roundel's open does: the layers
 *     menu's and the account menu's Downloads, the restore notice and
 *     ?panel=downloads all open Saved › Downloads so.
 *   - A DIRECT REPORT FORM IS NOT SAVED. The hold bar's Report and a
 *     region's "Report what you see" open the report form straight in the
 *     report sheet (report.js), marking it `data-report-direct`; that sheet
 *     is not Saved › Observations until Saved opens it (the binoculars
 *     light over it all the same, and a tap on them closes it). The
 *     binoculars open Saved › Observations itself (SNOW-1515).
 *   - The five sheets' `hidden` attribute is watched, so however a sheet
 *     opens or closes (its ×, Escape, a row handing off to the map) the
 *     roundels follow, and `snowdesk:saved-panel-change` tells the tab bar
 *     (on every change, a sheet opened and shut in one task included).
 *   - THE CHECKED TAB NAMES ITSELF ONLY WITH ROOM (SNOW-1518). A
 *     ResizeObserver on each Saved sheet's tab row on show (refitted on
 *     open, on a tab switch and when a body lands) marks the row
 *     `data-tabs-tight` when the tabs, with the checked one's name shown,
 *     would be wider than the room beside the + (and Downloads' "…").
 *     map.css then hides that name as sr-only does and the accent fill
 *     alone marks the tab, so nothing overflows the row.
 *
 * Loads after the five sheet controllers and before app_tabbar.js
 * (static/js/bundles/map_surfaces.txt). Every controller is read when it
 * is used, so a sheet the page does not render is simply not offered.
 */
(function savedPanelInit() {
  'use strict';

  /** @typedef {{ open(): void, close(): void, isOpen(): boolean }} Panel */
  /** @typedef {'places'|'routes'|'trips'|'observations'|'downloads'} SavedChoice */

  var SAVED_KEY = 'snowdesk:app-tab-saved';
  var RISE_MS = 200;
  var CHANGE_EVENT = 'snowdesk:saved-panel-change';
  var DIRECT_ATTR = 'data-report-direct';

  /** @type {Record<SavedChoice, string>} */
  var SAVED_SHEET_IDS = {
    places: 'favourite-sheet',
    routes: 'route-sheet',
    trips: 'trips-sheet',
    observations: 'report-sheet',
    downloads: 'map-downloads-sheet',
  };
  var CHOICES = /** @type {Array<SavedChoice>} */ (['places', 'routes', 'trips', 'observations', 'downloads']);

  var sheets = CHOICES.map(function (choice) {
    return document.getElementById(SAVED_SHEET_IDS[choice]);
  }).filter(Boolean);
  if (!sheets.length) return;

  /**
   * The rail's roundels (SNOW-1520), one per Saved tab, each naming its
   * choice in `data-saved-choice`. Read when painted, so a rail rendered
   * after this module (a test fixture) is still found.
   *
   * @returns {Array<HTMLElement>}
   */
  function roundels() {
    return /** @type {Array<HTMLElement>} */ (
      Array.prototype.slice.call(document.querySelectorAll('[data-saved-choice]'))
    );
  }

  /**
   * The controller behind one Saved choice, or null where the map does not
   * render that surface.
   *
   * @param {SavedChoice} choice
   * @returns {Panel|null}
   */
  function controllerFor(choice) {
    if (choice === 'routes') return window.pwaRoutesSheet || null;
    if (choice === 'trips') return window.pwaTripsSheet || null;
    if (choice === 'observations') return window.pwaReportSheet || null;
    if (choice === 'downloads') return window.pwaDownloadsSheet || null;
    return window.pwaFavouritesSheet || null;
  }

  /**
   * True when `choice`'s sheet is open as part of Saved: the report sheet
   * holding a directly opened report form is not.
   *
   * @param {SavedChoice} choice
   * @returns {boolean}
   */
  function showing(choice) {
    var controller = controllerFor(choice);
    if (!controller || !controller.isOpen()) return false;
    var el = document.getElementById(SAVED_SHEET_IDS[choice]);
    return !(el && el.hasAttribute(DIRECT_ATTR));
  }

  /** @returns {SavedChoice|null} The Saved tab showing, or null. */
  function current() {
    for (var i = 0; i < CHOICES.length; i++) {
      if (showing(CHOICES[i])) return CHOICES[i];
    }
    return null;
  }

  /** @returns {boolean} Whether Saved is open. */
  function isOpen() {
    return current() !== null;
  }

  /**
   * The tab Saved opens on: the one last chosen this session, signed in or
   * out (SNOW-1518), or Places.
   *
   * @returns {SavedChoice}
   */
  function remembered() {
    var stored = null;
    try {
      stored = window.sessionStorage.getItem(SAVED_KEY);
    } catch (_err) {
      // Storage refused (private window): places, every time.
    }
    if (isChoice(stored) && controllerFor(stored)) return stored;
    return 'places';
  }

  /** @param {SavedChoice} choice */
  function remember(choice) {
    try {
      window.sessionStorage.setItem(SAVED_KEY, choice);
    } catch (_err) {
      // Not remembered; harmless.
    }
  }

  /**
   * Open Saved on the remembered tab, rising in unless `rise` is false (a
   * switch from another tab's panel swaps in place). Open already: nothing.
   *
   * @param {{ rise?: boolean }} [options]
   */
  function open(options) {
    if (isOpen()) return;
    openOn(remembered(), options);
  }

  /**
   * Open Saved, shut, on `choice`, rising in unless `rise` is false.
   *
   * @param {SavedChoice} choice
   * @param {{ rise?: boolean }} [options]
   */
  function openOn(choice, options) {
    var controller = controllerFor(choice);
    if (!controller) return;
    const el = document.getElementById(SAVED_SHEET_IDS[choice]);
    if (el && !(options && options.rise === false)) {
      el.setAttribute('data-tab-open', '');
      window.setTimeout(function () {
        el.removeAttribute('data-tab-open');
      }, RISE_MS);
    }
    controller.open();
  }

  /** Close whichever Saved sheet is showing. */
  function close() {
    CHOICES.forEach(function (choice) {
      if (!showing(choice)) return;
      var controller = controllerFor(choice);
      if (controller) controller.close();
    });
  }

  /** Open Saved on the remembered tab, or close it: the tab bar's Saved. */
  function toggle() {
    if (isOpen()) close();
    else open();
  }

  /**
   * Open Saved at `choice` (SNOW-1520): from shut, rising, at once; open on
   * another tab, in place (`switchTo`). On show already: nothing.
   *
   * @param {SavedChoice} choice
   */
  function openAt(choice) {
    if (!controllerFor(choice) || showing(choice)) return;
    if (isOpen()) {
      switchTo(choice);
      return;
    }
    remember(choice);
    openOn(choice);
  }

  /**
   * What a tap on a rail roundel does: open Saved at its tab, or, on the
   * roundel already inverted, close what it lit — the Saved tab, or the
   * direct report form the binoculars light.
   *
   * @param {SavedChoice} choice
   */
  function tapRoundel(choice) {
    if (litChoice() !== choice) {
      openAt(choice);
      return;
    }
    if (isOpen()) {
      close();
      return;
    }
    var controller = controllerFor(choice);
    if (controller) controller.close();
  }

  /**
   * Show another Saved tab in the box the current one is in, or, with
   * Saved shut, open it on that tab.
   *
   * @param {SavedChoice} choice
   */
  function switchTo(choice) {
    const next = controllerFor(choice);
    if (!next) return;
    var from = current();
    remember(choice);
    // After this event's own dispatch: the sheet the tab sits in is about
    // to be emptied, and nothing else should read it mid-change. An opener
    // outside Saved (the frame roundel, a menu row) has finished its click
    // by then too, so no sheet reads that click as one outside it.
    window.setTimeout(function () {
      if (!from) {
        if (!isOpen()) openOn(choice);
        return;
      }
      if (from !== choice) {
        var previous = controllerFor(from);
        // The sibling opens at the height this one stands at (SNOW-1486):
        // map_sheet.js hands a card's detent to the next card to open.
        if (typeof window.MapSheet?.handOff === 'function') window.MapSheet.handOff();
        if (previous) previous.close();
      }
      if (!showing(choice)) next.open();
    }, 0);
  }

  /** @param {unknown} value @returns {value is SavedChoice} */
  function isChoice(value) {
    return typeof value === 'string' && CHOICES.indexOf(/** @type {SavedChoice} */ (value)) !== -1;
  }

  document.addEventListener('change', function (event) {
    var input = event.target;
    if (!(input instanceof HTMLInputElement) || input.name !== 'saved-tab') return;
    if (isChoice(input.value)) switchTo(input.value);
  });

  document.addEventListener('click', function (event) {
    var target = event.target instanceof Element ? event.target : null;
    var go = target ? target.closest('[data-saved-go]') : null;
    if (!go) return;
    var choice = go.getAttribute('data-saved-go');
    if (isChoice(choice)) switchTo(choice);
  });

  // On each roundel rather than the document, as the star's was: it runs
  // before MapSheet's click-outside listeners, which read a rail roundel as
  // one of every Saved sheet's triggers (map_sheet.js, SAVED_ROUNDELS).
  roundels().forEach(function (roundel) {
    roundel.addEventListener('click', function () {
      var choice = roundel.getAttribute('data-saved-choice');
      if (isChoice(choice)) tapRoundel(choice);
    });
  });

  // ---------------------------------------------------------------------
  // The roundels, and the tab bar, follow the sheets however they change.
  // ---------------------------------------------------------------------

  /**
   * The choice whose roundel is lit, or null: the Saved tab on show, or
   * the binoculars over a direct report form.
   *
   * @returns {SavedChoice|null}
   */
  function litChoice() {
    var choice = current();
    if (choice) return choice;
    var report = controllerFor('observations');
    if (report && report.isOpen()) return 'observations';
    return null;
  }

  /**
   * Paint `aria-expanded` on the rail's five roundels, true on the one
   * whose panel is open, and tell the tab bar the sheets changed.
   */
  function paint() {
    var openNow = isOpen();
    var lit = litChoice();
    roundels().forEach(function (roundel) {
      var choice = roundel.getAttribute('data-saved-choice');
      roundel.setAttribute('aria-expanded', choice === lit ? 'true' : 'false');
    });
    document.dispatchEvent(new CustomEvent(CHANGE_EVENT, { detail: { open: openNow } }));
  }

  // ---------------------------------------------------------------------
  // The tabs fit their row (SNOW-1518).
  // ---------------------------------------------------------------------

  var TIGHT_ATTR = 'data-tabs-tight';

  /**
   * Mark `row` tight when its tabs, with the checked one's name shown,
   * are wider than the room the fieldset has beside the + (and Downloads'
   * "…"); clear the mark when they fit. map.css hides the checked name in
   * a tight row, as sr-only does, and lets the options narrow.
   *
   * Measured with the name shown, whatever the row shows now, so hiding
   * it cannot make the row look roomy and flip the mark back. The
   * fieldset is as wide as the tabs where they fit and as wide as the row
   * allows where they do not, so the tabs are too wide exactly when they
   * overflow it. Read and written in one task: nothing is painted with the
   * mark lifted.
   *
   * @param {Element} row A `[data-saved-tab-row]`.
   */
  function fitTabs(row) {
    var fieldset = row.querySelector('[data-saved-tabs]');
    var track = fieldset ? fieldset.querySelector('[data-saved-tabs-track]') : null;
    if (!(fieldset instanceof HTMLElement) || !(track instanceof HTMLElement)) return;
    row.removeAttribute(TIGHT_ATTR);
    if (track.offsetWidth > fieldset.clientWidth) row.setAttribute(TIGHT_ATTR, '');
  }

  /** @type {Array<Element>} The tab rows the observer below watches. */
  var watchedRows = [];
  var resizer = typeof ResizeObserver === 'function'
    ? new ResizeObserver(function (entries) {
      entries.forEach(function (entry) {
        fitTabs(entry.target);
      });
    })
    : null;

  /**
   * Fit the tab row of every Saved sheet on show, and watch each one for
   * a change of width (a rotation, a resized window, a sheet docked
   * wider). A sheet's body is re-cloned on every open, so a row is new
   * each time: one no longer in the page is let go. Without
   * ResizeObserver a row is fitted on open and on a tab switch only.
   */
  function fitVisibleTabs() {
    watchedRows = watchedRows.filter(function (row) {
      if (row.isConnected) return true;
      if (resizer) resizer.unobserve(row);
      return false;
    });
    sheets.forEach(function (el) {
      if (!el || el.hasAttribute('hidden')) return;
      el.querySelectorAll('[data-saved-tab-row]').forEach(function (row) {
        fitTabs(row);
        if (!resizer || watchedRows.indexOf(row) !== -1) return;
        watchedRows.push(row);
        resizer.observe(row);
      });
    });
  }

  if (typeof MutationObserver === 'function') {
    var observer = new MutationObserver(function () {
      paint();
      fitVisibleTabs();
    });
    // A sheet's body lands after its open: its owner replaces the sheet's
    // children (from a template, or the downloads list once IndexedDB has
    // answered), so its tab row is fitted then.
    var bodies = new MutationObserver(fitVisibleTabs);
    sheets.forEach(function (el) {
      observer.observe(/** @type {Node} */ (el), {
        attributes: true,
        attributeFilter: ['hidden', DIRECT_ATTR],
      });
      bodies.observe(/** @type {Node} */ (el), { childList: true });
    });
  }
  paint();
  fitVisibleTabs();

  window.pwaSavedPanel = Object.freeze({
    open: open,
    close: close,
    isOpen: isOpen,
    toggle: toggle,
    switchTo: switchTo,
    openAt: openAt,
  });
}());
