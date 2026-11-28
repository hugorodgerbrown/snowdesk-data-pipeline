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
 *     inverted closes it. The binoculars are the one exception
 *     (SNOW-1578): a tap starts a new observation, below. This module owns
 *     those clicks: favourites.js,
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
 *   - THE BINOCULARS START A NEW OBSERVATION (SNOW-1578). Not lit, a tap
 *     closes Saved if it is open and asks report.js for the form
 *     (`pwaReportSheet.openForm()`, no options): the placing step, Place
 *     pin, then the form, wherever the map is, filed for no trip. Lit, a
 *     tap closes what lit them. Saved › Observations, the reader's past
 *     observations, is reached from the Saved tabs, the tab bar's Saved and
 *     ?panel=reports. (SNOW-1515 had the binoculars open that list; this
 *     reverses it.)
 *   - A DIRECT REPORT FORM IS NOT SAVED. The binoculars, the hold bar's
 *     Report and a region's "Report what you see" open the report form
 *     straight in the report sheet (report.js), marking it
 *     `data-report-direct`; that sheet is not Saved › Observations until
 *     Saved opens it (the binoculars light over it all the same, and a tap
 *     on them closes it).
 *   - The five sheets' `hidden` attribute is watched, so however a sheet
 *     opens or closes (its ×, Escape, a row handing off to the map) the
 *     roundels follow, and `snowdesk:saved-panel-change` tells the tab bar
 *     (on every change, a sheet opened and shut in one task included).
 *   - A TAB SWITCH NEVER SHRINKS THE SHEET (Hugo, 18 Nov 2026). The
 *     tallest height Saved has stood at since it opened is the next tab's
 *     `min-height`, so a shorter list leaves empty card below it. Closing
 *     Saved, a drag, a step of the handle or a change of width lets it go;
 *     a change of height alone caps it again to the sheet's max-height.
 *   - THE TITLE NAMES THE TAB (Hugo, 18 Nov 2026). The five tabs are icons
 *     alone and the sheet's title reads "Saved – Places", server-rendered
 *     in each sheet's header, so nothing here measures the row. It used to
 *     hide the checked tab's name when the row was short of room
 *     (SNOW-1518), which dropped it on two tabs only.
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
   * direct report form the binoculars light. The binoculars, not lit,
   * start a new observation instead (SNOW-1578): `newObservation`.
   *
   * @param {SavedChoice} choice
   */
  function tapRoundel(choice) {
    if (litChoice() !== choice) {
      if (choice === 'observations') newObservation();
      else openAt(choice);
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
   * The binoculars' tap (SNOW-1578): the new-observation form, through
   * report.js's placing step (`pwaReportSheet.openForm()`, no trip), from
   * wherever the map is. Saved, open on another tab, closes first. The
   * form is asked for after this click's own dispatch, as `switchTo`
   * opens a tab: the placing bar is a map overlay of its own, and opened
   * mid-click it would read the roundel's tap as one outside it and shut.
   * A reader who cannot report gets the gate, which `openForm` paints.
   */
  function newObservation() {
    var report = window.pwaReportSheet;
    if (!report || typeof report.openForm !== 'function') return;
    close();
    window.setTimeout(function () {
      report.openForm();
    }, 0);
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
        raiseFloor(document.getElementById(SAVED_SHEET_IDS[from]));
        if (previous) previous.close();
      }
      if (!showing(choice)) next.open();
      if (from !== choice) holdFloor(document.getElementById(SAVED_SHEET_IDS[choice]));
    }, 0);
  }

  // ---------------------------------------------------------------------
  // A tab switch never shrinks the sheet (Hugo, 18 Nov 2026).
  // ---------------------------------------------------------------------

  /**
   * The tallest height Saved has stood at since it opened, carried from
   * tab to tab as the sheet's `min-height`: a tab with less to show leaves
   * empty card below its content rather than the sheet dropping under the
   * reader's thumb. 0 is no floor. It is let go when Saved closes, when
   * the reader drags the sheet or steps it to another height (their
   * choice of height wins), and on a resize, where the room it was capped
   * to may have changed.
   */
  var floor = 0;

  /**
   * Raise the floor to the height `el`, the tab going, stands at now.
   *
   * @param {HTMLElement|null} el
   */
  function raiseFloor(el) {
    if (!el || el.hasAttribute('hidden')) return;
    floor = Math.max(floor, Math.round(el.getBoundingClientRect().height));
  }

  /**
   * Hold `el`, the tab coming, at least as tall as the floor, never past
   * its own max-height (a min-height above it would win and overflow the
   * room under the date row).
   *
   * @param {HTMLElement|null} el
   */
  function holdFloor(el) {
    if (!el) return;
    if (detentWatch) detentWatch.takeRecords();
    if (floor <= 0 || el.hasAttribute('hidden')) {
      el.style.removeProperty('min-height');
      return;
    }
    var max = parseFloat(window.getComputedStyle(el).maxHeight);
    var height = Number.isFinite(max) && max > 0 ? Math.min(floor, max) : floor;
    el.style.minHeight = height + 'px';
  }

  /** Let the floor go, on every Saved sheet. */
  function dropFloor() {
    floor = 0;
    sheets.forEach(function (el) {
      if (el) el.style.removeProperty('min-height');
    });
  }

  // The reader's own height: a drag starting, or the handle stepping the
  // detent. A switch's own detent write is taken off the queue in
  // holdFloor, so only the reader's reach this.
  var detentWatch = typeof MutationObserver === 'function'
    ? new MutationObserver(function (records) {
      var moved = records.some(function (record) {
        var el = /** @type {Element} */ (record.target);
        if (el.hasAttribute('hidden')) return false;
        if (record.attributeName === 'data-sheet-dragging') return el.hasAttribute('data-sheet-dragging');
        return record.oldValue !== el.getAttribute('data-detent');
      });
      if (moved && floor > 0) dropFloor();
    })
    : null;
  if (detentWatch) {
    sheets.forEach(function (el) {
      /** @type {MutationObserver} */ (detentWatch).observe(/** @type {Node} */ (el), {
        attributes: true,
        attributeOldValue: true,
        attributeFilter: ['data-detent', 'data-sheet-dragging'],
      });
    });
  }
  // A change of width (a rotation, a resized window) lets the floor go. A
  // change of height alone (a phone's keyboard or address bar) keeps it but
  // caps it again: the room under the date row may have shrunk, and a
  // min-height above the max-height would win and overflow it.
  var floorWidth = window.innerWidth;
  window.addEventListener('resize', function () {
    if (floor <= 0) return;
    if (window.innerWidth !== floorWidth) {
      floorWidth = window.innerWidth;
      dropFloor();
      return;
    }
    var choice = current();
    if (choice) holdFloor(document.getElementById(SAVED_SHEET_IDS[choice]));
  });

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

  if (typeof MutationObserver === 'function') {
    var observer = new MutationObserver(function () {
      if (!isOpen()) dropFloor();
      paint();
    });
    sheets.forEach(function (el) {
      observer.observe(/** @type {Node} */ (el), {
        attributes: true,
        attributeFilter: ['hidden', DIRECT_ATTR],
      });
    });
  }
  paint();

  window.pwaSavedPanel = Object.freeze({
    open: open,
    close: close,
    isOpen: isOpen,
    toggle: toggle,
    switchTo: switchTo,
    openAt: openAt,
  });
}());
