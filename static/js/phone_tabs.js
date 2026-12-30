// @ts-check
/*
 * static/js/phone_tabs.js — the phone's bar by subject, on the map
 * (SNOW-1754).
 *
 * Avalanche, Weather, Terrain, Routes and Saved
 * (templates/includes/_phone_tabbar.html).
 *
 *   - FOUR SHEETS AND SAVED. Each of the first four has a sheet of its own
 *     (public/partials/_subject_surfaces.html), filled from its <template>
 *     as it opens. Saved is window.pwaSavedPanel, as it was.
 *   - ONE PANEL AT A TIME. The sheets are attached through
 *     window.MapSheet.attach, which registers them with
 *     window.pwaMapOverlays, so opening one closes whatever else is over
 *     the map, and anything else opening closes it.
 *   - A TAB TOGGLES. Tapping the open tab closes its panel; tapping another
 *     swaps in place at the same height (MapSheet.handOff). Only a first
 *     open rises (`data-tab-open`).
 *   - OPENING A PANEL SWITCHES NOTHING. A layer changes only when its
 *     switch is pressed. A switch owns no setting: it presses the layer's
 *     row in the Layers menu (map_basemap_picker.js) and shows that row's
 *     state, so sign-in, offline and zoom limits stay in one place.
 *   - TWO MARKS, INDEPENDENT. The short black bar (`aria-expanded`) is the
 *     open panel. Blue strokes (`data-layers-on`) mean at least one switch
 *     in the tab's panel is on; the hidden words "layers on" say it to a
 *     screen reader. Read from the panel's template, so a tab is right
 *     before its panel has ever opened, and a switch the page does not
 *     render is not counted. Saved's is its places on the map.
 *   - ON A WIDE SCREEN the bar is the map's sidebar (SNOW-1774): the same
 *     tabs and panels, placed by CSS. Nothing here asks which it is but the
 *     Back button's listener, which is a phone's.
 *   - LINKS. `?tab=` opens that panel once and is taken off the URL.
 *     `?panel=today|saved|help`, the links alerts carry, open Avalanche on
 *     today, Saved and the "?" menu. Other `?panel=` values are
 *     left for map.js, which runs after this.
 *   - AN ALERT opens Avalanche on today (`openToday`): from `?panel=today`,
 *     or tapped while the map is open (static/js/sw.js posts
 *     `{type: 'open-today'}`).
 *   - THE ALERT DOT is on that tab. For an account with alerts on the bar
 *     carries `data-alerts-url` (/account/alerts/recent/), and the dot shows
 *     while the newest alert was sent after this device last opened the
 *     panel or the Today page (window.pwaTodaySeen, static/js/today_seen.js).
 *     Offline or refused, it stays hidden.
 *   - CLOSING PUTS THE READER BACK (SNOW-1759). A panel opened over a region,
 *     place or weather point covers it; closed by its tab, ×, Escape, a drag
 *     or the phone's Back button, it brings that back. A panel closed by
 *     anything else brings back nothing. Back reaches the panel through a
 *     CloseWatcher, so nothing is added to the history.
 *   - A PANEL HAS A BACK, its help (SNOW-1757, panel_help.js). Back turns it
 *     to its front before it closes it; another tab turns it first too, so
 *     the panel coming takes the front's height; and so does an alert.
 *   - UNDER THE INTRO the bar is inert.
 */
(function phoneTabsInit() {
  'use strict';

  const core = self.pwaPhoneTabsCore;
  const found = document.querySelector('[data-phone-tabbar][data-phone-tabbar-on-map]');
  if (!core || !found || !window.MapSheet) return;
  // Consts, so the checks above hold inside the closures below.
  const bar = found;
  const phoneTabs = core;

  /** @typedef {'avalanche'|'weather'|'terrain'|'routes'|'saved'} PhoneTab */
  /** @typedef {{ open(options?: { rise?: boolean, today?: boolean }): void, close(): void, isOpen(): boolean, rest?(detent: string): void }} Panel */

  // The length of map.css's rise (app-tab-panel-rise).
  const RISE_MS = 200;
  const PANEL_PARAM = 'panel';

  /**
   * The Layers row that owns a panel switch's setting.
   *
   * @param {string} key
   * @returns {HTMLElement|null}
   */
  function sourceOf(key) {
    return document.querySelector(phoneTabs.sourceSelector(key));
  }

  /**
   * @param {ParentNode} root
   * @returns {HTMLElement[]}
   */
  function switchesIn(root) {
    return Array.from(root.querySelectorAll('[data-panel-switch]'));
  }

  // ---------------------------------------------------------------------
  // The panels.
  // ---------------------------------------------------------------------

  /** @type {Map<PhoneTab, Panel>} */
  const panels = new Map();
  /** @type {Map<PhoneTab, HTMLElement>} */
  const sheets = new Map();
  /** @type {Map<PhoneTab, string[]>} The switches each tab's panel renders. */
  const keys = new Map();

  phoneTabs.TABS.forEach(function (/** @type {PhoneTab} */ tab) {
    const sheet = document.getElementById('subject-' + tab + '-sheet');
    const template = document.getElementById('subject-' + tab + '-sheet-template');
    if (!sheet || !(template instanceof HTMLTemplateElement)) return;
    const controller = window.MapSheet.attach(sheet, {});
    sheets.set(tab, sheet);
    keys.set(tab, switchesIn(template.content).map((el) => el.dataset.panelSwitch || ''));
    panels.set(tab, {
      open: function (options) {
        if (controller.isOpen()) return;
        sheet.replaceChildren(template.content.cloneNode(true));
        paintSwitches(sheet);
        if (!options || options.rise !== false) {
          sheet.setAttribute('data-tab-open', '');
          window.setTimeout(function () {
            sheet.removeAttribute('data-tab-open');
          }, RISE_MS);
        }
        controller.open();
        announce(tab, sheet, !!options?.today);
      },
      close: controller.close,
      isOpen: controller.isOpen,
      rest: controller.detent,
    });
    sheet.addEventListener('click', function (event) {
      onSheetClick(event);
    });
  });

  /**
   * Say a panel has opened: subject_panel_body.js fills it now.
   *
   * @param {PhoneTab} tab
   * @param {HTMLElement} sheet
   * @param {boolean} today Whether to fill it for today, whatever day the
   *   map is on, and take the map there.
   * @returns {void}
   */
  function announce(tab, sheet, today) {
    document.dispatchEvent(
      new CustomEvent('snowdesk:subject-open', { detail: { tab: tab, sheet: sheet, today: today } })
    );
  }

  // Saved is its five rows, then whichever list a row opened (SNOW-1752):
  // the tab is open over either. pwaSavedPanel is read when used, so
  // saved_panel.js may load on either side of this.
  const savedRows = panels.get('saved');
  panels.set('saved', {
    open: function (options) {
      if (savedRows) savedRows.open(options);
      else window.pwaSavedPanel?.open(options);
    },
    close: function () {
      savedRows?.close();
      window.pwaSavedPanel?.close();
    },
    isOpen: function () {
      return !!savedRows?.isOpen() || !!window.pwaSavedPanel?.isOpen();
    },
    rest: function (detent) {
      savedRows?.rest?.(detent);
    },
  });

  /**
   * Go back from a Saved list to the five rows, in place.
   *
   * @returns {void}
   */
  function openSaved() {
    if (!savedRows || savedRows.isOpen()) return;
    window.MapSheet.handOff?.();
    const current = openTab();
    if (current) panels.get(current)?.close();
    savedRows.open({ rise: false });
    paint();
  }

  /** @returns {PhoneTab|null} The tab whose panel is open. */
  function openTab() {
    return phoneTabs.TABS.find((/** @type {PhoneTab} */ tab) => panels.get(tab)?.isOpen()) || null;
  }

  // ---------------------------------------------------------------------
  // Back to what a panel covered (SNOW-1759).
  // ---------------------------------------------------------------------

  /** @typedef {{ region: boolean, reopen: () => void }} Covered */

  /** @type {Covered|null} The object the open panel covered. */
  let covered = null;
  /** @type {{ destroy(): void }|null} Hears the phone's Back button while a panel is open. */
  let watcher = null;

  /**
   * The region, place or weather point whose sheet is open. An open route is
   * not one: a panel does not close it.
   *
   * @returns {Covered|null}
   */
  function openObject() {
    const place = window.pwaPlaceSheet?.current();
    if (place) {
      return {
        region: false,
        reopen: () => {
          document.dispatchEvent(new CustomEvent('snowdesk:place-return', { detail: place }));
        },
      };
    }
    if (window.pwaWeatherDetail?.isOpen()) {
      return { region: false, reopen: () => window.pwaWeatherDetail?.reopen() };
    }
    const region = document.getElementById('region-sheet');
    if (region && !region.hidden) {
      return { region: true, reopen: () => window.pwaRegionSheet?.reopen() };
    }
    return null;
  }

  /**
   * The reader closed the panel: open what it covered again. Once this tap
   * or key has finished, or the sheet coming back would take the same Escape
   * for its own; and not over anything opened since.
   *
   * @returns {void}
   */
  function bringBack() {
    const back = covered;
    covered = null;
    if (!back) return;
    window.setTimeout(function () {
      if (!openTab() && !openObject()) back.reopen();
    }, 0);
  }

  /**
   * Close the open panel because the reader asked to.
   *
   * @returns {void}
   */
  function closeByReader() {
    const tab = openTab();
    if (tab) panels.get(tab)?.close();
    bringBack();
    paint();
  }

  /**
   * Listen for Back while a panel is open on a phone, and only then. A
   * browser with no CloseWatcher keeps the Back button it has. Not beside
   * the sidebar: a desktop's Escape would reach the watcher first, and close
   * the panel under a menu that wanted it.
   *
   * @param {boolean} open
   * @returns {void}
   */
  function watchBack(open) {
    if (!open) {
      watcher?.destroy();
      watcher = null;
      return;
    }
    const CloseWatcher = /** @type {any} */ (window).CloseWatcher;
    if (watcher || typeof CloseWatcher !== 'function') return;
    const made = new CloseWatcher();
    made.addEventListener('close', function () {
      if (watcher !== made) return;
      watcher = null;
      // On its help, Back goes to the panel first; paint() listens again.
      if (window.pwaPanelHelp?.turnToFront()) paint();
      else closeByReader();
    });
    watcher = made;
  }

  document.addEventListener('snowdesk:sheet-dismissed', function () {
    if (openTab()) return;
    bringBack();
    paint();
  });

  // A tap on the map leaves the panel up, and moves on from a place or
  // weather point under it. A region answers for itself: reopen() opens the
  // one still selected, or nothing.
  document.addEventListener('snowdesk:region-selected', function () {
    if (covered && !covered.region) covered = null;
  });
  // So does a route tapped on the map: it is what the reader chose last, and
  // the covered sheet coming back would close it.
  document.addEventListener('snowdesk:route-rail-changed', function () {
    if (document.getElementById('map')?.hasAttribute('data-route-rail-open')) covered = null;
  });

  /**
   * What a tap on a tab does.
   *
   * @param {PhoneTab} tab
   * @param {{ today?: boolean, back?: boolean }} [options] `today` opens it
   *   on today and takes the map there. `back` is a sheet's back pill: the
   *   reader is leaving that sheet, so it is not one to bring back.
   * @returns {void}
   */
  function select(tab, options) {
    const next = panels.get(tab);
    if (!next) return;
    const current = openTab();
    if (current === tab) {
      closeByReader();
      return;
    }
    if (current) {
      // In place: the card going hands its height to the card coming, and
      // that is its front's.
      window.pwaPanelHelp?.turnToFront({ atOnce: true });
      window.MapSheet.handOff?.();
      panels.get(current)?.close();
    } else {
      covered = options?.back ? null : openObject();
    }
    next.open({ rise: !current, today: options?.today });
    paint();
  }

  /**
   * Open the Avalanche panel on today: what an alert opens (SNOW-1751). Open already, it only goes to today.
   *
   * @returns {void}
   */
  function openToday() {
    const sheet = sheets.get('avalanche');
    if (openTab() === 'avalanche' && sheet) {
      window.pwaPanelHelp?.turnToFront({ atOnce: true });
      announce('avalanche', sheet, true);
    } else select('avalanche', { today: true });
  }

  // ---------------------------------------------------------------------
  // Inside a panel.
  // ---------------------------------------------------------------------

  /**
   * Return to a panel from the settings it led to.
   *
   * @param {PhoneTab} tab
   * @returns {void}
   */
  function backTo(tab) {
    if (openTab() !== tab) select(tab, { back: true });
  }

  /**
   * The rows that lead on from a panel. Each opens after this click has
   * finished, or the surface it opens would take the click for one outside
   * itself and close.
   *
   * @type {Record<string, () => void>}
   */
  const LEADS = {
    'avalanche-settings': () => window.pwaLayersMenu?.openAt('bulletins', () => backTo('avalanche')),
    'terrain-settings': () => {
      window.MapSheet?.handOff?.();
      window.pwaTerrainFilterSheet?.open({ fromPanel: true });
    },
    'new-observation': () => window.pwaReportSheet?.openForm(),
    'draw-route': () => window.pwaRouteDraw?.start(),
    'upload-route': () => window.pwaRoutesSheet?.upload(),
  };

  /**
   * @param {Event} event
   * @returns {void}
   */
  function onSheetClick(event) {
    const target = event.target instanceof Element ? event.target : null;
    const control = /** @type {HTMLElement|null} */ (
      target ? target.closest('[data-panel-switch], [data-panel-lead]') : null
    );
    if (!control) return;
    const key = control.dataset.panelSwitch;
    if (key) {
      sourceOf(key)?.click();
      paint();
      return;
    }
    const lead = LEADS[control.dataset.panelLead || ''];
    if (lead) window.setTimeout(lead, 0);
  }

  /**
   * Show each switch in `root` as its Layers row is: on or off, disabled
   * offline or for want of the bulletin, and with the row's "zoom in" hint while the map is outside the
   * layer's range.
   *
   * @param {ParentNode} root
   * @returns {void}
   */
  function paintSwitches(root) {
    switchesIn(root).forEach(function (control) {
      const source = sourceOf(control.dataset.panelSwitch || '');
      control.setAttribute('aria-checked', isOn(source) ? 'true' : 'false');
      const disabled = source?.getAttribute('aria-disabled') === 'true';
      if (disabled) control.setAttribute('aria-disabled', 'true');
      else control.removeAttribute('aria-disabled');
      const hint = /** @type {HTMLElement|null} */ (control.querySelector('[data-panel-switch-hint]'));
      const said = phoneTabs.hintFor(control.dataset.panelSwitch || '');
      // SNOW-1769: a row that says why it is disabled ("Needs the bulletin")
      // says so here in place of the control's own second line, and there is
      // no point in a zoom hint beside it.
      const why = disabled ? source?.closest('li')?.querySelector('[data-row-reason]:not([hidden])') : null;
      const detail = /** @type {HTMLElement|null} */ (control.querySelector('[data-panel-detail]'));
      if (detail) {
        if (detail.dataset.panelDetail === '') detail.dataset.panelDetail = detail.textContent || '';
        detail.textContent = why ? why.textContent : detail.dataset.panelDetail || '';
      }
      if (hint) {
        hint.textContent = !why && said && !said.hidden ? said.textContent : '';
        hint.hidden = !hint.textContent;
      }
    });
  }

  /**
   * @param {Element|null} source
   * @returns {boolean}
   */
  function isOn(source) {
    return source?.getAttribute('aria-checked') === 'true';
  }

  // ---------------------------------------------------------------------
  // The bar's two marks.
  // ---------------------------------------------------------------------

  /** Draw the bar, and the open panel's switches, as things now stand. */
  function paint() {
    const open = openTab();
    if (!open) covered = null;
    watchBack(!!open && phoneTabs.onPhone());
    phoneTabs.TABS.forEach(function (/** @type {PhoneTab} */ tab) {
      const button = bar.querySelector('[data-app-tab="' + tab + '"]');
      if (!button) return;
      button.setAttribute('aria-expanded', tab === open ? 'true' : 'false');
      const on = (keys.get(tab) || []).some((key) => isOn(sourceOf(key)));
      button.toggleAttribute('data-layers-on', on);
      const words = /** @type {HTMLElement|null} */ (button.querySelector('[data-app-tab-layers-on]'));
      if (words) words.hidden = !on;
    });
    const sheet = open ? sheets.get(open) : null;
    if (sheet) paintSwitches(sheet);
  }

  bar.addEventListener('click', function (event) {
    const target = event.target instanceof Element ? event.target : null;
    const tab = target?.closest('[data-app-tab]')?.getAttribute('data-app-tab');
    if (phoneTabs.isTab(tab)) select(/** @type {PhoneTab} */ (tab));
  });

  // However a panel opens or closes, and whoever moves a layer.
  document.addEventListener('snowdesk:saved-panel-change', paint);
  if (typeof MutationObserver === 'function') {
    const shown = new MutationObserver(paint);
    sheets.forEach((sheet) => shown.observe(sheet, { attributes: true, attributeFilter: ['hidden'] }));
    const menu = document.getElementById('basemap-menu');
    if (menu) {
      new MutationObserver(paint).observe(menu, {
        attributes: true,
        subtree: true,
        attributeFilter: ['aria-checked', 'aria-disabled', 'data-zoom-hidden'],
      });
    }
  }

  // × leaves the keyboard on a button that has just gone: give it back to
  // the tab that opened the panel.
  document.addEventListener('overlay:dismissed', function (event) {
    const closed = /** @type {CustomEvent} */ (event).detail?.overlay;
    sheets.forEach(function (sheet, tab) {
      if (sheet !== closed) return;
      /** @type {HTMLElement|null} */ (bar.querySelector('[data-app-tab="' + tab + '"]'))?.focus();
    });
  });

  // ---------------------------------------------------------------------
  // The alert dot.
  // ---------------------------------------------------------------------

  const dot = /** @type {HTMLElement|null} */ (bar.querySelector('[data-app-tab-dot]'));
  const alertsUrl = bar.getAttribute('data-alerts-url') || '';
  // When the newest alert was sent, as an ISO string; "" for none.
  let newest = '';

  /** Show the dot while an alert is newer than the last opening. */
  function paintDot() {
    if (dot) dot.hidden = !newest || newest <= (window.pwaTodaySeen?.read() || '');
  }

  /** Read the newest alert's time; leave the dot hidden on any failure. */
  async function loadAlerts() {
    if (!alertsUrl) return;
    try {
      const res = await fetch(alertsUrl, {
        credentials: 'same-origin',
        headers: { Accept: 'application/json' },
      });
      if (!res.ok) return;
      const data = await res.json();
      newest = (Array.isArray(data?.alerts) && data.alerts[0]?.sent_at) || '';
      paintDot();
    } catch {
      // Offline or refused: no dot.
    }
  }

  // The panel lists the bulletins an alert is about, so opening it counts
  // as seeing them.
  document.addEventListener('snowdesk:subject-open', function (event) {
    if (/** @type {CustomEvent} */ (event).detail?.tab !== 'avalanche') return;
    window.pwaTodaySeen?.markSeen();
    paintDot();
  });

  // A map restored from the back-forward cache (Back from the Today page,
  // which marks the alerts seen) keeps the dot it had: read it again.
  window.addEventListener('pageshow', function (event) {
    if (event.persisted) paintDot();
  });

  loadAlerts();

  // A tapped alert while the map is open (static/js/sw.js).
  if (navigator.serviceWorker && typeof navigator.serviceWorker.addEventListener === 'function') {
    navigator.serviceWorker.addEventListener('message', function (event) {
      if (/** @type {MessageEvent} */ (event).data?.type === 'open-today') openToday();
    });
  }

  // Back is a phone's (watchBack), and a panel can stay open from the bar to
  // the sidebar.
  phoneTabs.onPhoneWidth(paint);

  // ---------------------------------------------------------------------
  // The first-launch intro covers the bar: its tabs leave the tab order
  // and the accessibility tree while it is up.
  // ---------------------------------------------------------------------

  const intro = document.getElementById('map-intro');
  if (intro) {
    const covered = function () {
      bar.toggleAttribute('inert', !intro.hidden);
    };
    covered();
    if (typeof MutationObserver === 'function') {
      new MutationObserver(covered).observe(intro, { attributes: true, attributeFilter: ['hidden'] });
    }
  }

  // ---------------------------------------------------------------------
  // ?tab= and ?panel=.
  // ---------------------------------------------------------------------

  /** Open what the address asks for, once, and take the ask off the URL. */
  function bootPanel() {
    const url = new URL(window.location.href);
    const tab = phoneTabs.askedTab(url.search);
    const asked = url.searchParams.get(PANEL_PARAM);
    const panel = asked === 'today' || asked === 'saved' || asked === 'help' ? asked : null;
    if (!url.searchParams.has(phoneTabs.TAB_PARAM) && !panel) return;
    url.searchParams.delete(phoneTabs.TAB_PARAM);
    if (panel) url.searchParams.delete(PANEL_PARAM);
    try {
      window.history.replaceState(window.history.state, '', url.pathname + url.search + url.hash);
    } catch {
      // A sandboxed frame refuses it; the panel still opens.
    }
    if (tab) {
      select(tab);
      return;
    }
    if (panel === 'saved') select('saved');
    else if (panel === 'today') openToday();
    else if (panel === 'help') openHelp();
  }

  /** The "?" menu's controller is in the map bundle, which runs after this. */
  function openHelp() {
    if (window.pwaMapHelpMenu || document.readyState === 'complete') {
      window.pwaMapHelpMenu?.open();
      return;
    }
    document.addEventListener('DOMContentLoaded', () => window.pwaMapHelpMenu?.open(), { once: true });
  }

  paint();
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', bootPanel);
  } else {
    bootPanel();
  }

  /**
   * Rest the open panel at a detent, as a drag there would.
   *
   * @param {string} detent
   * @returns {void}
   */
  function rest(detent) {
    const tab = openTab();
    if (tab) panels.get(tab)?.rest?.(detent);
  }

  window.pwaPhoneTabs = Object.freeze({
    select: select,
    openTab: openTab,
    openToday: openToday,
    openSaved: openSaved,
    rest: rest,
  });
}());
