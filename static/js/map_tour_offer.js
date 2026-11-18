/**
 * static/js/map_tour_offer.js — a first visit's landing, and the panels
 * demo (SNOW-1117, SNOW-1230; reworked 18 Nov 2026).
 *
 * TWO JOBS.
 *
 *   1. THE LANDING. A first-time visitor lands on help mode
 *      (map_help_mode.js): every control named, "Tap anything to see what
 *      it does". Until 18 Nov 2026 the landing was the "Explore Snowdesk"
 *      card (Find a resort / example route / Explore the map); Hugo found
 *      that muddled as the first thing seen, and the names are what a new
 *      reader needs before anything else.
 *   2. THE PANELS DEMO. #map-tour-offer is now the card the "?" menu's
 *      "Show me the panels" opens ('snowdesk:map-welcome-requested',
 *      map_help_menu.js). It replaced that menu's "Show map demo" (the
 *      exploded layers, ?layers=exploded, which still works by address) and
 *      "Show me around again". Each row opens one sample panel, numbered
 *      part by part by help mode's sheet guide:
 *        "A region"  the first popular resort's region's sheet, which is
 *                    its bulletin ('snowdesk:region-open');
 *        "A resort"  that resort's sheet ('snowdesk:resort-open');
 *        "A route"   a link to routes:example, the example route and its
 *                    walkthrough (map_example_guide.js); rendered only
 *                    while an example is set.
 *      Out of season the map first moves to the walkthrough's day, which has
 *      a full bulletin, and back when help mode ends. Help mode goes on
 *      first, then the panel opens: help mode's own entry
 *      closes every overlay but a guided sheet, and a sheet that opens
 *      while it is on is guided as it opens. The sample resort is
 *      #map-resort-guide-popular's first row (apps/map/resort_guide.py,
 *      Verbier where it has a pin); with none, the region and resort rows
 *      are not rendered.
 *
 * When to land:
 *   - Waits for the map to settle: the page's `load`, then the first
 *     'snowdesk:country-ratings-loaded' (the colours are on the map), capped
 *     at RATINGS_WAIT_MS so a slow or failed feed does not hold it back for
 *     good, then SETTLE_MS more. The map is the first thing seen.
 *   - Once per device. Any of these means "already landed":
 *       'snowdesk.map.tour-offer' = 'dismissed' — landed (or, before 18 Nov
 *         2026, the welcome card was answered);
 *       'snowdesk.map.help' = 'seen'            — the tour was finished;
 *       'snowdesk.home.intro' = 'dismissed'     — the welcome panel the card
 *         replaced was dismissed.
 *     It is recorded as help mode starts, so a reload mid-way does not land
 *     there again.
 *   - Not on a deep link (DEEP_LINK_PARAMS): someone arriving at a shared
 *     route, a trip, a resort or a panel came for that. Nor while another
 *     surface is up when the moment comes (an object sheet, the route rail,
 *     the tour) — that visit goes without, and nothing is recorded.
 *   - '?tour-offer=1' (or 'true') lands whatever the stored state, after the
 *     same wait, for QA and screenshots, and is stripped from the address
 *     bar as it lands.
 *   - Once this visit's landing is decided (not landed, skipped because the
 *     screen was busy, or help mode ended — 'snowdesk:map-help-mode-ended' —
 *     and the coachmark tour its "Tour" opens has closed too),
 *     <html> gains `data-map-welcome-settled`. The installed app's
 *     first-launch card (pwa_install.js, SNOW-1513) waits for it, so the two
 *     never open together.
 *
 * The demo card:
 *   - Every choice emits 'map.welcome.chosen' with the choice (region,
 *     resort, example, close). The "×" and Escape close it.
 *   - It is a map overlay, so it registers with window.pwaMapOverlays
 *     (static/js/map_overlay_exclusivity.js): opening any other overlay
 *     closes it.
 *   - prefers-reduced-motion: the card appears without its slide-in.
 */

(function mapTourOfferInit() {
  'use strict';

  const offer = document.getElementById('map-tour-offer');
  if (!offer) return;

  /** Mark this visit's landing as decided. */
  const markSettled = () => {
    document.documentElement.setAttribute('data-map-welcome-settled', '');
  };

  const regionBtn = document.getElementById('map-tour-offer-region');
  const resortBtn = document.getElementById('map-tour-offer-resort');
  const exampleLink = document.getElementById('map-tour-offer-example');
  const closeBtn = document.getElementById('map-tour-offer-close');

  const OFFER_KEY = 'snowdesk.map.tour-offer';
  const OFFER_DISMISSED = 'dismissed';
  const TOUR_KEY = 'snowdesk.map.help';
  const TOUR_SEEN = 'seen';
  const LEGACY_INTRO_KEY = 'snowdesk.home.intro';
  const LEGACY_INTRO_DISMISSED = 'dismissed';
  const FORCE_PARAM = 'tour-offer';
  // This surface's name in the shared map-overlay registry — the element's
  // own id, the convention map_help.js set.
  const OVERLAY_NAME = 'map-tour-offer';
  const DEEP_LINK_PARAMS = [
    'route_share', 'trip', 'trip_share', 'favourite', 'resort', 'panel',
    'edit', 'layers',
  ];
  const RATINGS_WAIT_MS = 6000;
  const SETTLE_MS = 1500;

  if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
    offer.classList.add('map-tour-offer--no-motion');
  }

  /**
   * Read a localStorage key, treating a storage error as "not set".
   *
   * @param {string} key
   * @returns {string|null}
   */
  const read = (key) => {
    try {
      return localStorage.getItem(key);
    } catch (_) {
      // Private mode — nothing was stored, so nothing has been seen.
      return null;
    }
  };

  /** Whether the query string asks for the landing whatever was stored. */
  const forced = () => {
    const value = new URLSearchParams(location.search).get(FORCE_PARAM);
    return value !== null && ['1', 'true'].includes(value.toLowerCase());
  };

  /** Whether this device has already landed, or taken the tour. */
  const alreadyOffered = () => (
    read(OFFER_KEY) === OFFER_DISMISSED
    || read(TOUR_KEY) === TOUR_SEEN
    || read(LEGACY_INTRO_KEY) === LEGACY_INTRO_DISMISSED
  );

  /** Whether the visit arrived on a link to something in particular. */
  const isDeepLink = () => {
    const params = new URLSearchParams(location.search);
    return DEEP_LINK_PARAMS.some((name) => params.has(name));
  };

  /**
   * Whether another surface holds the screen: an object sheet on a phone,
   * the route rail, the tour, or any overlay the visitor opened (the
   * layers menu, the legend, the calendar, a panel). Help mode would close
   * that overlay under them, so this visit goes without.
   */
  const screenIsBusy = () => {
    if (document.documentElement.hasAttribute('data-map-sheet')) return true;
    const open = window.pwaMapOverlays?.openNames?.() || [];
    if (open.some((name) => name !== OVERLAY_NAME)) return true;
    const map = document.getElementById('map');
    if (map && map.hasAttribute('data-route-rail-open')) return true;
    const tour = document.getElementById('map-help-overlay');
    return Boolean(tour && !tour.hasAttribute('hidden'));
  };

  /**
   * The sample resort the demo opens: the guide's first popular resort.
   *
   * @returns {{slug: string, region_id: string}|null}
   */
  const sample = () => {
    const el = document.getElementById('map-resort-guide-popular');
    if (!el) return null;
    try {
      const rows = JSON.parse(el.textContent || '[]');
      return Array.isArray(rows) && rows.length ? rows[0] : null;
    } catch (_) {
      return null;
    }
  };

  const isOpen = () => !offer.hasAttribute('hidden');

  const show = () => {
    window.pwaMapOverlays?.opening(OVERLAY_NAME);
    offer.removeAttribute('hidden');
  };

  const hide = () => {
    offer.setAttribute('hidden', '');
  };

  /** Drop '?tour-offer=1' from the address bar, keeping everything else. */
  const stripForceParam = () => {
    const params = new URLSearchParams(location.search);
    if (!params.has(FORCE_PARAM)) return;
    params.delete(FORCE_PARAM);
    const query = params.toString();
    history.replaceState(
      null,
      '',
      location.pathname + (query ? `?${query}` : '') + location.hash,
    );
  };

  /** Record that this device has landed, so it does not land again. */
  const record = () => {
    try {
      localStorage.setItem(OFFER_KEY, OFFER_DISMISSED);
    } catch (_) {
      // Private mode — it holds for this page only.
    }
  };

  /**
   * Close the demo card, saying what was chosen.
   *
   * @param {string} choice What was chosen, for 'map.welcome.chosen'.
   */
  const answer = (choice) => {
    window.pwaTelemetry?.emit('map.welcome.chosen', { choice: choice });
    hide();
  };

  // The day the map shows, kept as the calendar commits it, so a demo that
  // moved the map can put it back.
  const scrubber = document.getElementById('season-scrubber');
  let shownDay = (scrubber && scrubber.dataset.date)
    || (scrubber && scrubber.dataset.today) || '';
  document.addEventListener('snowdesk:date-changed', (event) => {
    const detail = /** @type {CustomEvent} */ (event).detail;
    if (detail && detail.date) shownDay = detail.date;
  });

  /**
   * Commit a day, as the calendar would.
   *
   * @param {string} date
   */
  const scrubTo = (date) => {
    document.dispatchEvent(new CustomEvent('snowdesk:scrub-to', {
      detail: { date: date, source: 'panels-demo' },
    }));
  };

  /**
   * Turn help mode on, then open a panel under it so its guide numbers it.
   *
   * OUT OF SEASON the panel would say "No bulletin available" under a guide
   * that numbers the problems, so the map first moves to the resort
   * walkthrough's day (#map-resort-guide's data-guide-date: the example's
   * day, with a full bulletin; empty in season) and goes back to the day it
   * was on when help mode ends.
   *
   * @param {string} name The event that opens the panel.
   * @param {object} detail Its detail.
   */
  const demo = (name, detail) => {
    const guide = document.getElementById('map-resort-guide');
    const guideDay = (guide && guide.dataset.guideDate) || '';
    if (guideDay && guideDay !== shownDay) {
      const back = shownDay;
      scrubTo(guideDay);
      if (back) {
        document.addEventListener(
          'snowdesk:map-help-mode-ended',
          () => scrubTo(back),
          { once: true },
        );
      }
    }
    document.dispatchEvent(new CustomEvent('snowdesk:map-help-mode-requested'));
    document.dispatchEvent(new CustomEvent(name, { detail: detail }));
  };

  if (regionBtn) {
    regionBtn.addEventListener('click', () => {
      answer('region');
      const row = sample();
      if (row) demo('snowdesk:region-open', { region_id: row.region_id });
    });
  }
  if (resortBtn) {
    resortBtn.addEventListener('click', () => {
      answer('resort');
      const row = sample();
      if (row) demo('snowdesk:resort-open', { slug: row.slug });
    });
  }
  // A link: the choice is recorded and the navigation goes ahead.
  if (exampleLink) exampleLink.addEventListener('click', () => answer('example'));
  if (closeBtn) closeBtn.addEventListener('click', () => answer('close'));

  document.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape' || !isOpen()) return;
    answer('close');
  });

  // The "?" menu's "Show me the panels".
  document.addEventListener('snowdesk:map-welcome-requested', show);

  window.pwaMapOverlays?.register(OVERLAY_NAME, {
    isOpen: isOpen,
    close: hide,
  });

  // ---- When to land ----

  if (!forced() && (alreadyOffered() || isDeepLink())) {
    markSettled();
    return;
  }

  /**
   * Settle once help mode has ended and nothing it handed on is still up.
   * Its "Tour" ends help mode and then opens the coachmark tour, so the
   * check waits a tick for that, and then for the tour to close.
   */
  const settleAfterTour = () => {
    setTimeout(() => {
      const tour = document.getElementById('map-help-overlay');
      if (!tour || tour.hasAttribute('hidden')) {
        markSettled();
        return;
      }
      const observer = new MutationObserver(() => {
        if (!tour.hasAttribute('hidden')) return;
        observer.disconnect();
        markSettled();
      });
      observer.observe(tour, { attributes: true, attributeFilter: ['hidden'] });
    }, 0);
  };

  let landed = false;
  const landNow = () => {
    if (landed) return;
    landed = true;
    if (screenIsBusy()) {
      markSettled();
      return;
    }
    record();
    stripForceParam();
    document.addEventListener('snowdesk:map-help-mode-ended', settleAfterTour, { once: true });
    document.dispatchEvent(new CustomEvent('snowdesk:map-help-mode-requested'));
    // No help mode on the page: nothing to wait for.
    if (!document.documentElement.hasAttribute('data-map-help-mode')) markSettled();
  };

  // The colours can paint before the page's load event on a cached
  // visit, so the signal is listened for from the start and only acted
  // on once the page has loaded.
  let ratingsLoaded = false;
  let pageLoaded = false;
  let settleTimer = null;
  let capTimer = null;
  const settle = () => {
    if (settleTimer !== null) return;
    clearTimeout(capTimer);
    settleTimer = setTimeout(landNow, SETTLE_MS);
  };
  // SNOW-957: the boot season may have landed before this deferred script
  // ran, in which case its one-shot event has already gone out.
  // ``SEASON_RATINGS_READY`` is map_shared.js's; the guard keeps the
  // module standalone where that script is not loaded.
  if (typeof SEASON_RATINGS_READY !== 'undefined' && SEASON_RATINGS_READY) {
    ratingsLoaded = true;
  }
  document.addEventListener('snowdesk:country-ratings-loaded', () => {
    ratingsLoaded = true;
    if (pageLoaded) settle();
  }, { once: true });

  const afterLoad = () => {
    pageLoaded = true;
    if (ratingsLoaded) {
      settle();
      return;
    }
    capTimer = setTimeout(settle, RATINGS_WAIT_MS);
  };

  if (document.readyState === 'complete') {
    afterLoad();
  } else {
    window.addEventListener('load', afterLoad, { once: true });
  }
})();
