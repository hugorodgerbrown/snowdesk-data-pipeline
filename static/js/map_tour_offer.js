/**
 * static/js/map_tour_offer.js — "What's the plan?", the card a first visit
 * opens on (SNOW-1573; before it SNOW-1117, SNOW-1230 and the 18 Nov 2026
 * help-mode landing).
 *
 * ONE CARD, TWO WAYS IN. #map-tour-offer asks what the visitor came to do
 * and hands each answer to a guide that already exists:
 *   "Check the danger" turns help mode on, then opens the first popular
 *                      resort's region ('snowdesk:region-open'), so help
 *                      mode's sheet guide numbers its bulletin;
 *   "Find my resort"   starts the "Find a resort" walkthrough
 *                      ('snowdesk:resort-guide-requested',
 *                      map_resort_guide.js);
 *   "See an example route" a link to routes:example, the example route and its
 *                      walkthrough (map_example_guide.js); rendered only
 *                      while an example is set;
 *   "Just show me the map" closes it, leaving the plain map. Help mode and
 *                      the tour stay under "?".
 * A first visit lands on it (below), and the "?" menu's "Where to start"
 * opens it again ('snowdesk:map-welcome-requested', map_help_menu.js).
 * Hugo's call and its history: docs/decisions/a-first-visit-asks-whats-the-plan.md.
 *
 * Out of season "Check the danger" first moves the map to the resort
 * walkthrough's day (#map-resort-guide's data-guide-date: the example's day,
 * with a full bulletin) and back when help mode ends; the resort walkthrough
 * moves the day itself. The sample resort is #map-resort-guide-popular's
 * first row (apps/map/resort_guide.py, Verbier where it has a pin); with
 * none, the danger row is not rendered.
 *
 * When to land:
 *   - Waits for the map to settle: the page's `load`, then the first
 *     'snowdesk:country-ratings-loaded' (the colours are on the map), capped
 *     at RATINGS_WAIT_MS so a slow or failed feed does not hold it back for
 *     good, then SETTLE_MS more. The map is the first thing seen.
 *   - Once per device. Any of these means "already landed":
 *       'snowdesk.map.tour-offer' = 'dismissed' — landed (on this card, on
 *         the 18 Nov 2026 help-mode landing, or on the welcome card before);
 *       'snowdesk.map.help' = 'seen'            — the tour was finished;
 *       'snowdesk.home.intro' = 'dismissed'     — the welcome panel the card
 *         replaced was dismissed.
 *     It is recorded as the card shows, so a reload does not land again.
 *   - Not on a deep link (DEEP_LINK_PARAMS): someone arriving at a shared
 *     route, a trip, a resort or a panel came for that. Nor while another
 *     surface is up when the moment comes (an object sheet, the route rail,
 *     the tour, an overlay) — that visit goes without, and nothing is
 *     recorded.
 *   - '?tour-offer=1' (or 'true') lands whatever the stored state, after the
 *     same wait, for QA and screenshots, and is stripped from the address
 *     bar as it lands.
 *   - Once this visit's landing is decided, <html> gains
 *     `data-map-welcome-settled`. The installed app's first-launch card
 *     (pwa_install.js, SNOW-1513) waits for it, so the two never open
 *     together. It is set when the landing is skipped, when the card closes
 *     on "Just show me the map", Escape or another overlay, when help mode
 *     ends after "Check the danger" (and the coachmark tour its "Tour" opens
 *     has closed too), and when the resort walkthrough ends
 *     ('snowdesk:resort-guide-ended'). "See an example route" leaves the page for
 *     routes:example, whose redirect is a deep link with ?example=1: that
 *     visit waits for 'snowdesk:example-guide-ended' (map_example_guide.js)
 *     rather than settling at once. A walkthrough wait is capped at
 *     GUIDE_WAIT_MS, so one that never ends cannot hold the alerts card
 *     back for good; a "See an example route" opened in another tab settles this one.
 *
 * The card:
 *   - Every choice emits 'map.welcome.chosen' with the choice (region,
 *     resort, example, close). Escape closes it.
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
    // SNOW-1568: `route`, a trip's "The route".
    'route', 'route_share', 'trip', 'trip_share', 'favourite', 'resort', 'panel',
    'edit', 'layers',
  ];
  const RATINGS_WAIT_MS = 6000;
  const SETTLE_MS = 1500;
  // A walkthrough that never says it ended (one that failed to start, say)
  // holds the installed app's alerts card back for this long, not for good.
  const GUIDE_WAIT_MS = 5 * 60 * 1000;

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
   * Whether the visit is the example walkthrough's: a followed share with
   * ?example=1, read before map_example_guide.js (later in the bundle)
   * strips the parameter.
   */
  const isExampleArrival = () => {
    const params = new URLSearchParams(location.search);
    const value = params.get('example');
    return params.has('route_share') && (value === '1' || value === 'true');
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

  // True from the landing until the card first closes: what closes it then
  // decides when this visit's landing is settled.
  let landing = false;

  /**
   * Close the card, saying what was chosen.
   *
   * @param {string} choice What was chosen, for 'map.welcome.chosen'.
   * @returns {boolean} Whether this answered the first visit's landing.
   */
  const answer = (choice) => {
    window.pwaTelemetry?.emit('map.welcome.chosen', { choice: choice });
    hide();
    const wasLanding = landing;
    landing = false;
    return wasLanding;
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

  /**
   * Settle once help mode has ended and nothing it handed on is still up.
   * Its "Tour" ends help mode and then opens the coachmark tour, so the
   * check waits a tick for that, and then for the tour to close.
   */
  /**
   * Settle when a walkthrough says it has ended, or after GUIDE_WAIT_MS.
   *
   * @param {string} name The walkthrough's ended event.
   */
  const settleWhenEnded = (name) => {
    const cap = setTimeout(markSettled, GUIDE_WAIT_MS);
    document.addEventListener(name, () => {
      clearTimeout(cap);
      markSettled();
    }, { once: true });
  };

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

  if (regionBtn) {
    regionBtn.addEventListener('click', () => {
      const wasLanding = answer('region');
      const row = sample();
      if (!row) {
        if (wasLanding) markSettled();
        return;
      }
      if (wasLanding) {
        document.addEventListener('snowdesk:map-help-mode-ended', settleAfterTour, { once: true });
      }
      demo('snowdesk:region-open', { region_id: row.region_id });
      // No help mode on the page: nothing to wait for.
      if (wasLanding && !document.documentElement.hasAttribute('data-map-help-mode')) {
        document.removeEventListener('snowdesk:map-help-mode-ended', settleAfterTour);
        markSettled();
      }
    });
  }
  if (resortBtn) {
    resortBtn.addEventListener('click', () => {
      const wasLanding = answer('resort');
      if (wasLanding) {
        if (document.getElementById('map-resort-guide')) {
          settleWhenEnded('snowdesk:resort-guide-ended');
        } else {
          markSettled();
        }
      }
      document.dispatchEvent(new CustomEvent('snowdesk:resort-guide-requested'));
    });
  }
  // A link: the choice is recorded and the navigation goes ahead. A click
  // that opens it in another tab leaves this one on the plain map, so this
  // tab settles; the example's own page settles when its walkthrough ends.
  if (exampleLink) {
    exampleLink.addEventListener('click', (e) => {
      const wasLanding = answer('example');
      if (wasLanding && (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey)) markSettled();
    });
  }

  /** "Just show me the map", Escape, or another overlay: the plain map. */
  const close = () => {
    if (answer('close')) markSettled();
  };
  if (closeBtn) closeBtn.addEventListener('click', close);

  document.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape' || !isOpen()) return;
    close();
  });

  // The "?" menu's "Where to start".
  document.addEventListener('snowdesk:map-welcome-requested', show);

  window.pwaMapOverlays?.register(OVERLAY_NAME, {
    isOpen: isOpen,
    close: () => {
      hide();
      if (landing) {
        landing = false;
        markSettled();
      }
    },
  });

  // ---- When to land ----

  if (!forced() && (alreadyOffered() || isDeepLink())) {
    // "See an example route" lands here on routes:example's redirect, under the
    // example walkthrough, which is not a map overlay: wait for it to go
    // before the installed app's alerts card may open (SNOW-1573).
    if (isExampleArrival() && document.getElementById('map-example-guide')) {
      settleWhenEnded('snowdesk:example-guide-ended');
    } else {
      markSettled();
    }
    return;
  }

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
    landing = true;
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
