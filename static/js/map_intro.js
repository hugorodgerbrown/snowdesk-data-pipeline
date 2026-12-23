/*
 * static/js/map_intro.js — the first-launch intro: what Snowdesk does
 * (SNOW-1729). It replaced "What's the plan?" (map_tour_offer.js, SNOW-1573).
 *
 * #map-intro (public/partials/_map_intro.html) is a full-screen card over
 * the map: the headline, picture cards that swipe sideways with dots under
 * them, and Get started. This module shows and closes it:
 *
 *   - BY ITSELF once per device, on the installed app's first open on a
 *     phone or tablet, never over a link that opens something specific
 *     (map_intro_core.js's shouldAutoOpen, on the URL the page arrived on).
 *     ?intro opens it on any device and leaves the address bar at once, so
 *     a reload does not bring it back.
 *   - ON REQUEST from the "?" menu's "Where to start"
 *     ('snowdesk:map-welcome-requested', map_help_menu.js), signed in or
 *     not, at any width.
 *   - Get started, a Show me, Escape or another map overlay opening closes
 *     it, and each writes the device's seen key (SEEN_KEY).
 *
 * Show me hands off to a guide that already exists, as "What's the plan?"
 * did:
 *   region   turns help mode on, then opens the first popular resort's
 *            region ('snowdesk:region-open'), so help mode's guide numbers
 *            its bulletin. Out of season it first moves the map to the
 *            resort walkthrough's day (#map-resort-guide's data-guide-date)
 *            and back when help mode ends;
 *   resort   starts the "Find a resort" walkthrough
 *            ('snowdesk:resort-guide-requested', map_resort_guide.js);
 *   example  a link to routes:example, the example route and its
 *            walkthrough; rendered only while an example is set.
 *
 * The hand-offs wait for the page: the intro opens at parse time, before
 * the guides below it (and map.js, whose region listener is bound only
 * once its first style has loaded) are listening. Help mode and the
 * walkthrough wait for DOMContentLoaded; the region waits for map.js's
 * <html data-map-ready> ('snowdesk:map-ready').
 *
 * The dots follow the card the carousel is on as it moves, and are buttons:
 * one scrolls the list to its card, for a mouse with no sideways scroll.
 * The weather map's loop plays while the intro is up; under
 * prefers-reduced-motion it is swapped for its still (the video's poster),
 * once, at parse time.
 *
 * A modal: showing it moves focus to Get started, and closing it puts
 * focus back where it was, unless it has already moved on (another overlay
 * opening took it).
 *
 * Analytics (apps/analytics/schema.py): 'map.intro.shown' {trigger: auto |
 * replay | link}; 'map.intro.card' {index (1-based), key}, once per card
 * per showing, for the card the list comes to rest on ('scrollend', or a
 * short pause in scrolling where the browser has no scrollend), never one
 * passed in a fling; 'map.intro.chosen' {choice: start | region | resort |
 * example | close, index}. telemetry.js loads after this module, so what
 * is sent at parse time waits for DOMContentLoaded.
 *
 * A map overlay: it registers with window.pwaMapOverlays
 * (map_overlay_exclusivity.js), so opening it closes any other and opening
 * any other closes it. pwa_install.js's "Turn on alerts?" and
 * map_slopes_notice.js wait while it is up.
 *
 * Loaded from static/js/bundles/map_surfaces.txt, right after its core and
 * the overlay registry, so it has opened before pwa_install.js looks.
 */

(function mapIntroInit() {
  'use strict';

  const intro = document.getElementById('map-intro');
  const core = self.pwaMapIntroCore;
  if (!intro || !core) return;

  // This surface's name in the shared map-overlay registry: its own id.
  const OVERLAY_NAME = 'map-intro';

  const list = /** @type {HTMLElement|null} */ (intro.querySelector('[data-intro-cards]'));
  const cards = /** @type {HTMLElement[]} */ (Array.from(intro.querySelectorAll('[data-intro-card]')));
  const dots = Array.from(intro.querySelectorAll('[data-intro-dot]'));
  const startBtn = document.getElementById('map-intro-start');
  const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  /** @type {HTMLVideoElement|null} */
  let loop = intro.querySelector('[data-intro-loop]');
  if (loop && reducedMotion) {
    // The still alone: the loop's poster, drawn as the other cards' pictures.
    const still = document.createElement('img');
    still.className = loop.className;
    still.src = loop.getAttribute('poster') || '';
    still.alt = '';
    still.width = loop.width;
    still.height = loop.height;
    still.setAttribute('data-intro-still', '');
    loop.replaceWith(still);
    loop = null;
  }

  // ---------------------------------------------------------------------
  // Telemetry, held until telemetry.js has run.
  // ---------------------------------------------------------------------

  /** @type {Array<[string, object]>|null} */
  let queued = null;
  if (!window.pwaTelemetry && document.readyState !== 'complete') {
    queued = [];
    document.addEventListener('DOMContentLoaded', () => {
      const held = queued || [];
      queued = null;
      held.forEach(([name, props]) => window.pwaTelemetry?.emit(name, props));
    }, { once: true });
  }

  /**
   * Send one event, now or once telemetry.js is on the page.
   *
   * @param {string} name
   * @param {object} props
   */
  const emit = (name, props) => {
    if (queued) queued.push([name, props]);
    else window.pwaTelemetry?.emit(name, props);
  };

  // ---------------------------------------------------------------------
  // The device's seen key.
  // ---------------------------------------------------------------------

  /**
   * Whether this device has seen the intro. Storage that throws counts as
   * seen: a device that cannot remember it would be shown it every launch.
   *
   * @returns {boolean}
   */
  const readSeen = () => {
    try {
      return localStorage.getItem(core.SEEN_KEY) !== null;
    } catch (_err) {
      return true;
    }
  };

  const markSeen = () => {
    try {
      localStorage.setItem(core.SEEN_KEY, new Date().toISOString());
    } catch (_err) {
      // Nowhere to keep it; the intro may come back.
    }
  };

  // ---------------------------------------------------------------------
  // Show, close, and the carousel.
  // ---------------------------------------------------------------------

  const isOpen = () => !intro.hidden;

  // The 0-based card snapped to, and the cards already reported this showing.
  let current = 0;
  /** @type {Set<number>} */
  let reported = new Set();

  /**
   * How long the list must be still, where the browser has no 'scrollend',
   * before the card it is on counts as the one it came to rest on.
   */
  const SETTLE_MS = 150;
  const hasScrollEnd = 'onscrollend' in window;

  /**
   * Put the dots on card `index`, as the list moves.
   *
   * @param {number} index
   */
  const moveDots = (index) => {
    current = index;
    dots.forEach((dot, i) => {
      dot.classList.toggle('map-intro-dot--on', i === index);
      if (i === index) dot.setAttribute('aria-current', 'true');
      else dot.removeAttribute('aria-current');
    });
  };

  /** Report the card the list is on, once per card per showing. */
  const reportCard = () => {
    if (!isOpen() || reported.has(current)) return;
    reported.add(current);
    const card = cards[current];
    emit('map.intro.card', { index: current + 1, key: card ? card.getAttribute('data-intro-card') : '' });
  };

  /** The card the list is on, from its scroll offset. */
  const readSnap = () => {
    if (!list || !cards.length) return;
    const stride = cards.length > 1
      ? cards[1].offsetLeft - cards[0].offsetLeft
      : list.clientWidth;
    moveDots(core.snappedIndex(
      list.scrollLeft,
      stride,
      cards.length,
      list.scrollWidth - list.clientWidth,
    ));
  };

  /** @type {ReturnType<typeof setTimeout>|undefined} */
  let settleTimer;
  /** The list has come to rest: report the card it is on. */
  const settle = () => {
    clearTimeout(settleTimer);
    settleTimer = undefined;
    readSnap();
    reportCard();
  };
  if (list) {
    list.addEventListener('scroll', () => {
      readSnap();
      if (hasScrollEnd) return;
      clearTimeout(settleTimer);
      settleTimer = setTimeout(settle, SETTLE_MS);
    }, { passive: true });
    list.addEventListener('scrollend', settle);
  }

  /**
   * Scroll the list to card `index` (a dot's press); the dots follow the
   * scroll, and the card is reported once the list comes to rest.
   *
   * @param {number} index
   */
  const scrollToCard = (index) => {
    const card = cards[index];
    if (!list || !card || !cards[0]) return;
    const left = card.offsetLeft - cards[0].offsetLeft;
    if (typeof list.scrollTo === 'function') {
      list.scrollTo({ left: left, behavior: reducedMotion ? 'auto' : 'smooth' });
    } else {
      list.scrollLeft = left;
    }
  };
  dots.forEach((dot, i) => dot.addEventListener('click', () => scrollToCard(i)));

  // Where focus was when it opened, given back when it closes.
  /** @type {Element|null} */
  let returnFocus = null;

  const playLoop = () => {
    if (!loop) return;
    loop.muted = true;
    try {
      const playing = loop.play();
      if (playing && typeof playing.catch === 'function') playing.catch(() => {});
    } catch (_err) {
      // The poster stays.
    }
  };

  const pauseLoop = () => {
    if (!loop) return;
    try {
      loop.pause();
    } catch (_err) {
      // Nothing playing.
    }
  };

  /**
   * Show the intro on its first card.
   *
   * @param {'auto'|'replay'|'link'} trigger What opened it.
   */
  const show = (trigger) => {
    if (isOpen()) return;
    window.pwaMapOverlays?.opening(OVERLAY_NAME);
    returnFocus = document.activeElement;
    intro.hidden = false;
    reported = new Set();
    if (list) list.scrollLeft = 0;
    emit('map.intro.shown', { trigger: trigger });
    moveDots(0);
    reportCard();
    playLoop();
    const target = startBtn || intro;
    if (target === intro && !intro.hasAttribute('tabindex')) intro.setAttribute('tabindex', '-1');
    target.focus({ preventScroll: true });
  };

  /**
   * Close it, remember it was seen, and put focus back where it was when
   * it opened, if it is still in the intro (another overlay opening has
   * taken it otherwise).
   */
  const hide = () => {
    if (!isOpen()) return;
    const active = document.activeElement;
    const focusInside = !active || active === document.body || intro.contains(active);
    markSeen();
    intro.hidden = true;
    clearTimeout(settleTimer);
    settleTimer = undefined;
    pauseLoop();
    const back = returnFocus;
    returnFocus = null;
    if (focusInside && back instanceof HTMLElement && back.isConnected && back !== document.body) {
      back.focus({ preventScroll: true });
    }
  };

  // ---------------------------------------------------------------------
  // Waiting for the page.
  // ---------------------------------------------------------------------

  /**
   * Run `fn` once the page's deferred scripts have all run, and the guides
   * are listening.
   *
   * @param {() => void} fn
   */
  const whenPageReady = (fn) => {
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', fn, { once: true });
    } else {
      fn();
    }
  };

  /**
   * Run `fn` once map.js answers 'snowdesk:region-open'.
   *
   * @param {() => void} fn
   */
  const whenMapReady = (fn) => {
    if ('mapReady' in document.documentElement.dataset) fn();
    else document.addEventListener('snowdesk:map-ready', fn, { once: true });
  };

  /**
   * Close it, saying what was chosen and on which card.
   *
   * @param {string} choice start | region | resort | example | close
   */
  const answer = (choice) => {
    emit('map.intro.chosen', { choice: choice, index: current + 1 });
    hide();
  };

  // ---------------------------------------------------------------------
  // Show me: the guides.
  // ---------------------------------------------------------------------

  /**
   * The sample resort the region demo opens: the guide's first popular
   * resort (apps/map/resort_guide.py).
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
   * Tapped before the page is ready, it waits: help mode for
   * DOMContentLoaded, the panel for map.js's 'snowdesk:map-ready'.
   *
   * @param {string} name The event that opens the panel.
   * @param {object} detail Its detail.
   */
  const demo = (name, detail) => whenPageReady(() => {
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
    whenMapReady(() => document.dispatchEvent(new CustomEvent(name, { detail: detail })));
  });

  intro.addEventListener('click', (event) => {
    const target = event.target instanceof Element ? event.target : null;
    if (!target) return;
    if (startBtn && target.closest('#map-intro-start')) {
      answer('start');
      return;
    }
    const showMe = target.closest('[data-intro-show-me]');
    if (!showMe) return;
    const choice = showMe.getAttribute('data-intro-show-me') || '';
    if (choice === 'region') {
      answer('region');
      const row = sample();
      if (row) demo('snowdesk:region-open', { region_id: row.region_id });
    } else if (choice === 'resort') {
      answer('resort');
      whenPageReady(() => document.dispatchEvent(new CustomEvent('snowdesk:resort-guide-requested')));
    } else if (choice === 'example') {
      // A link: the choice is recorded and the navigation goes ahead.
      answer('example');
    }
  });

  document.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape' || !isOpen()) return;
    answer('close');
  });

  // The "?" menu's "Where to start".
  document.addEventListener('snowdesk:map-welcome-requested', () => show('replay'));

  window.pwaMapOverlays?.register(OVERLAY_NAME, {
    isOpen: isOpen,
    close: hide,
  });

  // ---------------------------------------------------------------------
  // The first launch, and ?intro.
  // ---------------------------------------------------------------------

  const standalone = window.matchMedia('(display-mode: standalone)').matches
    || /** @type {any} */ (navigator).standalone === true;
  const shortSide = typeof screen === 'undefined'
    ? 0
    : Math.min(screen.width || 0, screen.height || 0);
  const opens = core.shouldAutoOpen({
    standalone: standalone,
    coarse: window.matchMedia('(pointer: coarse)').matches,
    shortSide: shortSide,
    seen: readSeen(),
    params: core.ARRIVAL.search,
    hash: core.ARRIVAL.hash,
  });

  // ?intro leaves the address bar now, so a reload or a copied link does
  // not open it again.
  try {
    const url = new URL(window.location.href);
    if (url.searchParams.has(core.FORCE_PARAM)) {
      url.searchParams.delete(core.FORCE_PARAM);
      window.history.replaceState(window.history.state, '', url.pathname + url.search + url.hash);
    }
  } catch (_err) {
    // A sandboxed frame refuses it; the intro still opens.
  }

  if (opens) show(core.isForced(core.ARRIVAL.search) ? 'link' : 'auto');
})();
