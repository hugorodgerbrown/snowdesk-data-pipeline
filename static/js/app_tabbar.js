// @ts-check
/*
 * static/js/app_tabbar.js — the installed phone app's tab bar, on the map
 * (SNOW-1476).
 *
 * The bar (templates/includes/_app_tabbar.html) is drawn only in the
 * installed app on a phone; this module runs wherever the map renders it,
 * and does nothing a visitor can see when the bar is not drawn — every
 * panel it opens is one the map already has.
 *
 *   - FOUR TABS, THREE PANELS. Today is window.pwaTodayPanel
 *     (static/js/today_panel.js, SNOW-1507): the Today page's cards in a
 *     card over the map. It was a link to the Today page (/today/,
 *     SNOW-1497) from 15 Nov 2026 until SNOW-1507, and a panel only a back
 *     pill reached before that (SNOW-1479). Saved is window.pwaSavedPanel
 *     (static/js/saved_panel.js, SNOW-1481): the favourites, routes, trips,
 *     report and downloads sheets, one at a time, switched by the tabs each
 *     renders in its header, opening on the tab last chosen. The star roundel opens
 *     the same panel off the app. Help is the map's own "?" menu
 *     (window.pwaMapHelpMenu, public/partials/_map_help_menu.html), whose
 *     roundel this app hides; it gains a Map key item there. Map closes
 *     whichever is open.
 *   - Downloads, whose frame roundel this app hides, is Saved's fifth tab
 *     (SNOW-1518), so the Saved tab reaches it; the layers menu's
 *     Downloaded areas row opens Saved on it too (map_downloads_manager.js).
 *   - A TAB TOGGLES. Tapping the lit tab closes its panel; tapping another
 *     changes it in place: the open card hands its height on
 *     (window.MapSheet.handOff) as it closes and the next opens, as Saved's
 *     own tabs do. A first open rises (`data-tab-open`): Saved marks its
 *     own sheet, and the "?" menu and the Today card, phone cards too
 *     (SNOW-1486), are marked here; Today reached from another tab's card
 *     does not rise.
 *   - THE LIT TAB FOLLOWS THE PANELS. A panel closed by something else —
 *     a row handing off to the region or place sheet, Escape, a drag —
 *     lights Map again; one reopened by map_panel_trail.js's back pill
 *     lights its tab. Read from the "?" menu's and the Today card's `hidden`
 *     attribute and saved_panel.js's `snowdesk:saved-panel-change`.
 *   - ?panel=today|saved|help, which the bar's links carry off the map,
 *     opens that panel once at boot (`today` opened Saved → Places from
 *     SNOW-1479 until SNOW-1507). Any other value is left in the URL for
 *     static/js/map.js's own ?panel= handler (favourites, routes, reports,
 *     downloads), which runs after this module. The parameter is then
 *     removed with history.replaceState and every other parameter kept
 *     (the day in `d`, a camera in `at`), so a reload, Back or Forward
 *     never reopens it, and opening a panel adds no history entry, as no
 *     sheet does.
 *   - UNDER THE INTRO. While the first-launch intro (#map-intro,
 *     map_intro.js) covers the screen, the bar is inert.
 *   - THE DOT. The Today tab shows the alert dot the hidden sun roundel
 *     carries (static/js/today_panel.js owns it), mirrored as it changes.
 *     Opening the Today card, or the Today page, clears it
 *     (static/js/today_seen.js).
 */
(function appTabbarInit() {
  'use strict';

  var found = document.querySelector('[data-app-tabbar][data-app-tabbar-on-map]');
  if (!found || !window.MapSheet) return;
  // A const, so the null check above holds inside the closures below.
  const bar = found;

  /** @typedef {{ open(options?: { rise?: boolean }): void, close(): void, isOpen(): boolean }} Panel */
  /** @typedef {'map'|'today'|'saved'|'help'} Tab The tabs that open a panel here. */

  var TABS = /** @type {Array<Tab>} */ (['map', 'today', 'saved', 'help']);
  var PANEL_PARAM = 'panel';
  // The length of map.css's rise (app-tab-panel-rise).
  var RISE_MS = 200;

  /**
   * Saved: window.pwaSavedPanel (static/js/saved_panel.js), read when used.
   * One object, so comparing panels stays true to which is which.
   *
   * @type {Panel}
   */
  var savedPanel = {
    /** @param {{ rise?: boolean }} [options] */
    open: function (options) {
      window.pwaSavedPanel?.open(options);
    },
    close: function () {
      window.pwaSavedPanel?.close();
    },
    isOpen: function () {
      return !!window.pwaSavedPanel?.isOpen();
    },
  };

  // ---------------------------------------------------------------------
  // Help: the map's own "?" menu.
  // ---------------------------------------------------------------------

  var helpMenu = document.getElementById('map-help-menu');
  /**
   * The "?" menu as a tab's panel, read when used: map_help_menu.js may
   * load after this module.
   *
   * @type {Panel}
   */
  var helpPanel = {
    open: function () {
      window.pwaMapHelpMenu?.open();
    },
    close: function () {
      window.pwaMapHelpMenu?.close();
    },
    isOpen: function () {
      return !!window.pwaMapHelpMenu?.isOpen();
    },
  };

  // ---------------------------------------------------------------------
  // Today: the Today card.
  // ---------------------------------------------------------------------

  var todaySheet = document.getElementById('today-sheet');
  /**
   * The Today card as a tab's panel (static/js/today_panel.js), read when
   * used.
   *
   * @type {Panel}
   */
  var todayPanel = {
    open: function () {
      window.pwaTodayPanel?.open();
    },
    close: function () {
      window.pwaTodayPanel?.close();
    },
    isOpen: function () {
      return !!window.pwaTodayPanel?.isOpen();
    },
  };

  // ---------------------------------------------------------------------
  // Tabs → panels.
  // ---------------------------------------------------------------------

  /**
   * The panel a tab opens now, or null (Map, or a surface not on the page).
   *
   * @param {Tab} tab
   * @returns {Panel|null}
   */
  function panelFor(tab) {
    if (tab === 'today') return window.pwaTodayPanel ? todayPanel : null;
    if (tab === 'saved') return window.pwaSavedPanel ? savedPanel : null;
    if (tab === 'help') return helpMenu ? helpPanel : null;
    return null;
  }

  /** @type {Tab|null} The tab that last opened a panel. */
  var openedBy = null;

  /**
   * The tab whose panel is open, or null. The tab that opened a panel wins
   * while that panel is open; otherwise whichever panel is showing, so a
   * panel reopened by a back pill still lights its tab.
   *
   * @returns {Tab|null}
   */
  function openTab() {
    if (openedBy) {
      var mine = panelFor(openedBy);
      if (mine && mine.isOpen()) return openedBy;
    }
    if (helpPanel.isOpen()) return 'help';
    if (todayPanel.isOpen()) return 'today';
    if (savedPanel.isOpen()) return 'saved';
    return null;
  }

  /** Light the tab whose panel is open, Map when none is. */
  function light() {
    var lit = openTab() || 'map';
    TABS.forEach(function (tab) {
      var button = bar.querySelector('[data-app-tab="' + tab + '"]');
      if (!button) return;
      if (tab === lit) button.setAttribute('aria-current', 'page');
      else button.removeAttribute('aria-current');
    });
  }

  /**
   * Open `panel`, marking `el` to rise as a first open (`data-tab-open`);
   * with no element it opens as it is. Saved marks its own sheet
   * (saved_panel.js), so it passes none.
   *
   * @param {Panel} panel
   * @param {HTMLElement|null} el
   */
  function openPanel(panel, el) {
    if (!el) {
      panel.open({ rise: false });
      return;
    }
    const target = el;
    target.setAttribute('data-tab-open', '');
    panel.open();
    window.setTimeout(function () {
      target.removeAttribute('data-tab-open');
    }, RISE_MS);
  }

  /**
   * What a tap on a tab does.
   *
   * @param {Tab} tab
   */
  function select(tab) {
    var current = openTab();
    var currentPanel = current ? panelFor(current) : null;
    if (tab === 'map' || tab === current) {
      if (currentPanel) currentPanel.close();
      openedBy = null;
      light();
      return;
    }
    var next = panelFor(tab);
    if (!next) return;
    var handing = !!currentPanel && currentPanel !== next;
    if (handing && currentPanel) {
      // In place, as Saved's own tabs change (SNOW-1507): the card going
      // hands its height to the card coming (map_sheet.js).
      if (typeof window.MapSheet?.handOff === 'function') window.MapSheet.handOff();
      currentPanel.close();
    }
    // An object sheet (a region, a resort) is not a tab's panel, so it is
    // not "handing" above; the "?" card still takes over its place.
    var takingOver = !handing && tab === 'help' && typeof window.MapSheet?.handOff === 'function'
      ? !!window.MapSheet.handOff()
      : false;
    openedBy = tab;
    // A SWITCH SWAPS IN PLACE (Hugo, 16 Nov 2026): only a first open
    // rises. The "?" menu and the Today card are not Saved's sheets, so
    // they are marked here; Saved marks its own, unless told not to.
    var rise = handing || takingOver ? null : tab === 'help' ? helpMenu : tab === 'today' ? todaySheet : null;
    if (!next.isOpen()) {
      if (rise || tab !== 'saved') openPanel(next, rise);
      else next.open({ rise: !handing });
      // The "?" card has no detents to carry the height it is handed: it
      // takes over the place of the card going itself (map_sheet.js).
      var helpCard = tab === 'help' && (handing || takingOver) && helpMenu
        ? helpMenu.querySelector('.map-tour-offer-card')
        : null;
      if (helpCard instanceof HTMLElement && typeof window.MapSheet?.takeOver === 'function') {
        window.MapSheet.takeOver(helpCard);
      }
    }
    light();
  }

  bar.addEventListener('click', function (event) {
    var target = /** @type {Element|null} */ (event.target instanceof Element ? event.target : null);
    var button = target ? target.closest('[data-app-tab]') : null;
    if (!button) return;
    var tab = /** @type {Tab} */ (button.getAttribute('data-app-tab'));
    if (TABS.indexOf(tab) === -1) return;
    select(tab);
  });

  // ---------------------------------------------------------------------
  // Keep the lit tab true to the panels, however they open or close.
  // ---------------------------------------------------------------------

  document.addEventListener('snowdesk:saved-panel-change', light);
  if (typeof MutationObserver === 'function') {
    [helpMenu, todaySheet].forEach(function (el) {
      if (el) new MutationObserver(light).observe(el, { attributes: true, attributeFilter: ['hidden'] });
    });
  }

  // ---------------------------------------------------------------------
  // The first-launch intro (#map-intro, SNOW-1729) covers the whole screen,
  // the bar included: while it is up the bar is inert, so its tabs leave
  // the tab order and the accessibility tree under it.
  // ---------------------------------------------------------------------

  var intro = document.getElementById('map-intro');
  if (intro) {
    var covered = function () {
      bar.toggleAttribute('inert', !/** @type {HTMLElement} */ (intro).hidden);
    };
    covered();
    if (typeof MutationObserver === 'function') {
      new MutationObserver(covered).observe(intro, { attributes: true, attributeFilter: ['hidden'] });
    }
  }

  // ---------------------------------------------------------------------
  // The alert dot, mirrored from the sun roundel.
  // ---------------------------------------------------------------------

  var sourceDot = document.querySelector('#map-today-panel-toggle [data-today-dot]');
  var tabDot = bar.querySelector('[data-app-tab-dot]');
  if (sourceDot && tabDot) {
    var mirror = function () {
      /** @type {HTMLElement} */ (tabDot).hidden = /** @type {HTMLElement} */ (sourceDot).hidden;
    };
    mirror();
    if (typeof MutationObserver === 'function') {
      new MutationObserver(mirror).observe(sourceDot, { attributes: true, attributeFilter: ['hidden'] });
    }
  }

  // ---------------------------------------------------------------------
  // ?panel= — the bar's links from the other pages.
  // ---------------------------------------------------------------------

  /** Open the panel ?panel= names, once, and take the parameter off the URL. */
  function bootPanel() {
    var url;
    try {
      url = new URL(window.location.href);
    } catch (_err) {
      return;
    }
    var asked = url.searchParams.get(PANEL_PARAM);
    // Only the bar's own names. The rest (favourites, routes, reports,
    // downloads) belong to map.js's openPanelDeepLink, which runs after
    // this and must still find the parameter.
    if (asked !== 'today' && asked !== 'saved' && asked !== 'help') return;
    url.searchParams.delete(PANEL_PARAM);
    try {
      window.history.replaceState(window.history.state, '', url.pathname + url.search + url.hash);
    } catch (_err) {
      // A sandboxed frame refuses it; the panel still opens.
    }
    // The parameter is taken now, before map.js's own deep-link reader
    // strips it, but Help's controller comes from the map bundle, which
    // runs after this one: open it once every deferred script has run.
    if (asked === 'help' && !window.pwaMapHelpMenu && document.readyState !== 'complete') {
      document.addEventListener('DOMContentLoaded', function () { select('help'); }, { once: true });
      return;
    }
    select(/** @type {Tab} */ (asked));
  }

  light();
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', bootPanel);
  } else {
    bootPanel();
  }

  window.pwaAppTabbar = Object.freeze({ select: select, light: light });
}());
