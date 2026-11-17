/**
 * static/js/map_tour_offer.js — the "Explore Snowdesk" welcome card
 * (SNOW-1117, made task-led by SNOW-1230).
 *
 * Reveals #map-tour-offer, a small card that asks a first-time visitor to do
 * one thing rather than read about the controls: find a resort, explore the
 * example route, or just explore the map. Until SNOW-1230 it offered the
 * coachmark tour (static/js/map_help.js), which is help mode's "Tour" now.
 * It replaced home_intro.js and the "Welcome to Snowdesk" panel, which opened
 * over the map on load and said what Snowdesk is — the homepage says that
 * now — and which a returning visitor saw flash open before the script hid
 * it. This card is rendered `hidden`, so a first paint never shows it.
 *
 * Behaviour:
 *   - Waits for the map to settle: the page's `load`, then the first
 *     'snowdesk:country-ratings-loaded' (the colours are on the map), capped
 *     at RATINGS_WAIT_MS so a slow or failed feed does not hold it back for
 *     good, then SETTLE_MS more. The map is the first thing seen; the offer
 *     comes after it.
 *   - Offered once per device. Any of these means "already offered":
 *       'snowdesk.map.tour-offer' = 'dismissed' — this card was answered;
 *       'snowdesk.map.help' = 'seen'            — the tour was finished;
 *       'snowdesk.home.intro' = 'dismissed'     — the welcome panel this
 *         replaced was dismissed, and with it its "Explore the map" offer.
 *   - Not offered on a deep link (DEEP_LINK_PARAMS): someone arriving at a
 *     shared route, a trip, a resort or a panel came for that, and the
 *     surface it opens is already over the map. Nor while another surface
 *     is up when the moment comes (an object sheet, the route rail, the tour
 *     itself) — that visit simply goes without, and nothing is recorded.
 *   - Every choice records the answer and emits 'map.welcome.chosen' with
 *     the choice (resort, example, map, close):
 *       "Find a resort"            closes the card and starts the resort
 *                                  walkthrough (map_resort_guide.js);
 *       "Explore an example route" is a link to routes:example, which opens
 *                                  the example and its walkthrough
 *                                  (map_example_guide.js); rendered only
 *                                  while an example is set;
 *       "Explore the map", the "×" and Escape close it.
 *   - 'snowdesk:map-welcome-requested' shows it again whatever was stored —
 *     the "?" menu's "Show me around again" (map_help_menu.js).
 *   - It is a map overlay, so it registers with window.pwaMapOverlays
 *     (static/js/map_overlay_exclusivity.js): opening any other overlay
 *     closes it, without recording an answer — being displaced is not the
 *     visitor declining.
 *   - '?tour-offer=1' (or 'true') shows it whatever the stored state, after
 *     the same wait, for QA and screenshots. It is stripped from the address
 *     bar once the card is answered, so a reload does not bring it back.
 *   - prefers-reduced-motion: the card appears without its slide-in.
 *   - Once this visit's offer is decided (not offered, skipped because the
 *     screen was busy, or answered), <html> gains `data-map-welcome-settled`.
 *     The installed app's first-launch card (pwa_install.js, SNOW-1513)
 *     waits for it, so the two never open together.
 */

(function mapTourOfferInit() {
  'use strict';

  const offer = document.getElementById('map-tour-offer');
  if (!offer) return;

  /** Mark this visit's offer as decided: shown and answered, or not shown. */
  const markSettled = () => {
    document.documentElement.setAttribute('data-map-welcome-settled', '');
  };

  const resortBtn = document.getElementById('map-tour-offer-resort');
  const exampleLink = document.getElementById('map-tour-offer-example');
  const laterBtn = document.getElementById('map-tour-offer-later');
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
      // Private mode — nothing was stored, so nothing has been answered.
      return null;
    }
  };

  /** Whether the query string asks for the card whatever the stored state. */
  const forced = () => {
    const value = new URLSearchParams(location.search).get(FORCE_PARAM);
    return value !== null && ['1', 'true'].includes(value.toLowerCase());
  };

  /** Whether this device has already been offered the tour, or taken it. */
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
   * layers menu, the legend, the calendar, a panel). Showing the offer
   * would close that overlay under them. The offer waits for none of
   * them; it just does not appear this visit.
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

  /**
   * Close the card and record that the offer was answered.
   *
   * @param {string} choice What was chosen, for 'map.welcome.chosen'.
   */
  const answer = (choice) => {
    window.pwaTelemetry?.emit('map.welcome.chosen', { choice: choice });
    hide();
    markSettled();
    try {
      localStorage.setItem(OFFER_KEY, OFFER_DISMISSED);
    } catch (_) {
      // Private mode — the answer holds for this page only.
    }
    stripForceParam();
  };

  if (resortBtn) {
    resortBtn.addEventListener('click', () => {
      answer('resort');
      // SNOW-1231: the "Find a resort" walkthrough (map_resort_guide.js)
      // opens search for itself, with popular resorts, and walks from the
      // resort to its region's bulletin. Without it on the page, plain
      // search: its result opens the sheet all the same.
      if (document.getElementById('map-resort-guide')) {
        document.dispatchEvent(new CustomEvent('snowdesk:resort-guide-requested'));
      } else {
        document.getElementById('search-toggle')?.click();
      }
    });
  }
  // A link: the answer is recorded and the navigation goes ahead.
  if (exampleLink) exampleLink.addEventListener('click', () => answer('example'));
  if (laterBtn) laterBtn.addEventListener('click', () => answer('map'));
  if (closeBtn) closeBtn.addEventListener('click', () => answer('close'));

  document.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape' || !isOpen()) return;
    answer('close');
  });

  // The "?" menu's "Show me around again": shown at once, whatever was
  // recorded, and recorded again only when answered.
  document.addEventListener('snowdesk:map-welcome-requested', show);

  window.pwaMapOverlays?.register(OVERLAY_NAME, {
    isOpen: isOpen,
    close: hide,
  });

  // ---- When to offer ----

  if (!forced() && (alreadyOffered() || isDeepLink())) {
    markSettled();
    return;
  }

  let offered = false;
  const offerNow = () => {
    if (offered) return;
    offered = true;
    if (screenIsBusy()) {
      markSettled();
      return;
    }
    show();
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
    settleTimer = setTimeout(offerNow, SETTLE_MS);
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
