/*
 * static/js/map_calendar.js — the map's date picker (SNOW-792).
 *
 * The DOM half of the control; the maths is in calendar_core.js
 * (window.pwaCalendarCore), which is where the grid construction, the month
 * clamping and the range derivation are unit-tested.
 *
 * Loads AFTER map_scrubber.js — document order is execution order for
 * deferred classic scripts — because the ``snowdesk:scrub-to`` listener it
 * dispatches into is bound there. Shared helpers (``getSeasonRatings``,
 * ``readUrlDateParam``) come from static/js/map_shared.js.
 *
 * ## The button and the panel live in different places, on purpose
 *
 * The tap target is a sixth control in the season-scrubber row, with the
 * other date affordances — that is where a visitor already is when they
 * want a different day.
 *
 * The panel is not next to it. It opens in the bottom-right overlay slot,
 * with the same geometry as the favourites, observations and routes
 * sheets, so every panel over the map appears in one place whichever
 * control opened it. That means it is ``position: fixed`` and rendered at
 * top level rather than inside the scrubber — a fixed element is still
 * confined by any ancestor that creates a stacking context — and it is
 * handed to ``window.pwaOverlayBounds.positionSheet`` on open, the same
 * call ``map_sheet.js`` and ``map_downloads_manager.js`` make, which
 * measures the room the scrubber and the roundel column leave. Below the
 * ``sm`` breakpoint that call deliberately writes nothing and the panel
 * docks to the bottom edge, exactly as the sheets do.
 *
 * ## It has no commit path of its own
 *
 * Picking a day dispatches ``snowdesk:scrub-to`` and stops. map_scrubber.js
 * owns the single commit point (``commitDate``) that repaints the
 * choropleth, writes ``?d=`` and announces ``snowdesk:date-changed``; a
 * second surface reimplementing any part of that is a second place for the
 * URL and the paint to drift apart.
 *
 * That event name is not new. It was the documented click-to-scrub contract
 * on the season ribbon until SNOW-615 removed it — the ribbon cells had
 * stopped carrying click handlers when they moved into the scrubber track,
 * so the listener had no dispatcher left. This gives it one.
 *
 * ## What it offers, and what it refuses
 *
 * Every day the site holds data for, earliest to latest — both ends read
 * off the ratings cache. SNOW-927: the ceiling used to be TODAY and nothing
 * else, on the reasoning that nothing can answer for a day that has not
 * happened. A bulletin can: the evening issue forecasts tomorrow, so from
 * about 16:00 the payload holds a day this grid was greying out. Off season,
 * where the payload stops months back, the ceiling stays at today.
 *
 * ## The one per-day mark
 *
 * A day is filled when the ratings cache rates it for any region
 * (``hasBulletin``); a tapped region swaps the fill for its danger colour.
 * This replaced a season band that tinted every day between the season
 * bounds whether or not a bulletin existed, and missed the early-season
 * days before 1 November that did have one.
 *
 * ## "Today" in its footer, behind map_modes
 *
 * With the Conditions / Terrain toggle the date row's own "Today"
 * (#map-today-control, map_today.js) is not rendered, so the card carries
 * the way back instead (#map-calendar-today; Hugo, 5 Nov 2026). Like the
 * one it stands in for it is always shown and disabled while the map is on
 * today. A press goes through ``window.pwaMapMode.toConditionsToday()``,
 * map_mode.js's single path to Conditions on today (it dispatches the same
 * ``snowdesk:scrub-to`` the date row's did, with today read from
 * ``#season-scrubber[data-today]``), and the card closes. Off the flag the
 * button is not in the page and none of this runs.
 */

(function mapCalendarInit() {
  const root = document.getElementById('map-calendar');
  const toggle = document.getElementById('map-calendar-toggle');
  if (!root || !toggle) return;

  const core = window.pwaCalendarCore;
  // No fallback body here, unlike map_scrubber.js's inline mirrors of
  // scrubber_core.js: this module is new with its core, so there is no
  // pre-extraction code to fall back to, and a picker that renders a grid
  // from guessed maths would be worse than one that stays shut. The
  // scrubber is untouched and remains the way to change the date.
  if (!core) return;

  const grid = document.getElementById('map-calendar-grid');
  const monthLabel = document.getElementById('map-calendar-month');
  const prevButton = document.getElementById('map-calendar-prev');
  const nextButton = document.getElementById('map-calendar-next');
  // Rendered only behind map_modes; see the header.
  const todayButton = document.getElementById('map-calendar-today');

  const seasonStart = root.dataset.seasonStart || '';
  const todayKey = root.dataset.today || '';
  // Localised month names, January first — see the partial for why they
  // travel as one pipe-separated attribute rather than twelve.
  const MONTH_NAMES = (root.dataset.months || '').split('|');

  const OVERLAY_NAME = 'map-calendar';

  // The reachable range. Both ends start at a server-rendered guess and
  // move to what the data actually covers once the ratings fetch resolves,
  // so paging is bounded by real days rather than by an arbitrary constant.
  //
  // SNOW-927: the ceiling used to be the exception — "fixed at today and
  // never moves", while the floor had always come from the cache. That
  // asymmetry was the bug: the evening bulletin forecasts tomorrow, so from
  // about 16:00 the cache holds a day this grid greyed out. It now moves
  // with the data like the floor does, and off season stays at today
  // (``latestKnownDate`` prefers the later of the two).
  let maxKey = todayKey;
  let minKey = seasonStart;

  let visibleMonth = core.clampMonthKey(core.monthKeyOf(todayKey), minKey, maxKey);

  // SNOW-794: which region the grid is coloured for, and the cache it reads
  // the colours from. The scrubber's ribbon painted danger-by-day into its
  // track; below 640px there is no scrubber any more, so the grid carries
  // that fact instead — it is the reason the scrubber can go at all.
  //
  // Seeded from nothing, exactly as map_season_ribbon.js seeds its own focus
  // (SNOW-656): an uncoloured grid says "no region chosen", and colouring it
  // for an arbitrary default would present one region as though the visitor
  // had picked it.
  let ratingsCache = null;
  let regionId = null;
  // The days the cache rates for any region — the grid's fill. Derived once
  // per payload rather than per render: the cache is a season of frames.
  let bulletinDays = null;

  // ``INT_TO_RATING`` is map_shared.js's, shared as a bare identifier by the
  // classic-script bundle. The typeof guard mirrors ``readUrlDateParam``
  // above: the Vitest harness loads this module on its own, and a grid that
  // threw on a missing global would be worse than one drawn without colour.
  const RATING_KEYS =
    typeof INT_TO_RATING !== 'undefined'
      ? INT_TO_RATING
      : ['no_rating', 'low', 'moderate', 'considerable', 'high', 'very_high'];

  /**
   * EAWS key for a danger int, via scrubber_core's shared lookup.
   *
   * @param {number|null} n
   * @returns {string} ``'no_rating'`` for null / out of range.
   */
  function ratingKey(n) {
    if (window.pwaScrubberCore) return window.pwaScrubberCore.intToKey(n, RATING_KEYS);
    if (n == null || n < 0 || n >= RATING_KEYS.length) return 'no_rating';
    return RATING_KEYS[n];
  }

  /**
   * The focused region's ratings as ``{dateKey: int}``, for buildMonthGrid.
   *
   * @returns {Object<string, number>|null} Null with no region or no cache,
   *   which leaves every cell's ``rating`` null and the grid uncoloured.
   */
  function ratingsForRegion() {
    if (!ratingsCache || !regionId) return null;
    const out = {};
    for (const dateKey of Object.keys(ratingsCache)) {
      const value = ratingsCache[dateKey][regionId];
      if (value != null) out[dateKey] = value;
    }
    return out;
  }

  // Tap a region → the grid is coloured for it. Same event the season ribbon
  // listens to, so the two surfaces are always showing the same region.
  document.addEventListener('snowdesk:region-selected', (e) => {
    regionId = (e.detail && e.detail.region_id) || null;
    if (isOpen()) render();
  });

  // The cache is read for two things: how far back the arrows may page, and
  // the per-day danger colour. The fetch is the scrubber's, memoised and
  // already in flight, so this costs nothing beyond the callback.
  getSeasonRatings()
    .then((data) => {
      ratingsCache = data || null;
      bulletinDays = core.bulletinDays(ratingsCache);
      minKey = core.earliestKnownDate(data, seasonStart);
      maxKey = core.latestKnownDate(data, todayKey);
      if (isOpen()) render();
    })
    .catch(() => {
      // The picker still works without it: every day up to today stays
      // selectable, so all that is lost is the bulletin fill, a floor
      // tighter than the season start and, since SNOW-927, a ceiling later
      // than today. The scrubber
      // reports the fetch failure in its own loading strip, so saying it
      // again here would be a second copy of one message.
    });

  /** @returns {boolean} Whether the popup is on screen. */
  function isOpen() {
    return root.dataset.state === 'open';
  }

  /**
   * The date the map is currently showing, or ``''`` when no day has been
   * chosen.
   *
   * Read from the URL rather than tracked in a local: ``?d=`` is where the
   * chosen day actually lives (SNOW-660), and it is written by the
   * scrubber, the timelapse and the back button alike. A local would be a
   * fourth opinion.
   *
   * @returns {string} A ``YYYY-MM-DD`` date key, or ``''``.
   */
  function currentDateKey() {
    return readUrlDateParam() || '';
  }

  /**
   * Write the grid and the header for ``visibleMonth``.
   *
   * @returns {void}
   */
  function render() {
    const cells = core.buildMonthGrid(visibleMonth, {
      min: minKey,
      max: maxKey,
      bulletinDays: bulletinDays,
      selected: currentDateKey(),
      today: todayKey,
      ratings: ratingsForRegion(),
    });

    const monthIndex = parseInt(visibleMonth.slice(5, 7), 10) - 1;
    const monthName = MONTH_NAMES[monthIndex] || '';
    const year = visibleMonth.slice(0, 4);
    monthLabel.textContent = monthName + ' ' + year;

    // Both steps are disabled rather than hidden at the range bounds: a
    // control that vanishes at an edge moves the two beside it, and the
    // header would reflow every time the visitor reached the current month.
    const firstMonth = core.monthKeyOf(minKey);
    const lastMonth = core.monthKeyOf(maxKey);
    prevButton.disabled = !firstMonth || visibleMonth <= firstMonth;
    nextButton.disabled = !lastMonth || visibleMonth >= lastMonth;
    paintToday();

    grid.replaceChildren();
    for (const cell of cells) {
      if (cell.blank) {
        const filler = document.createElement('span');
        filler.className = 'map-calendar-day is-blank';
        grid.appendChild(filler);
        continue;
      }
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'map-calendar-day';
      button.textContent = String(cell.day);
      button.dataset.date = cell.dateKey;
      // The visible text is a bare number, so the accessible name has to
      // carry the month and year or every cell in the grid announces as
      // "16". Composed from the server's own month names — no English
      // literal reaches the DOM (docs/i18n.md).
      button.setAttribute('aria-label', cell.day + ' ' + monthName + ' ' + year);
      if (!cell.selectable) button.disabled = true;
      // A bulletin exists for this day in some region. It does not gate
      // the click: a day without one still has weather.
      if (cell.hasBulletin) button.classList.add('has-bulletin');
      // SNOW-794: the focused region's danger for this day — the fact the
      // scrubber ribbon painted into its track, which is why the scrubber
      // can go entirely on a phone. Null — no region chosen, or no bulletin
      // for it that day — leaves the cell on its bulletin fill or plain.
      //
      // The class drives the saturated EAWS fill with its matching -fg ink
      // (static/css/map.css), the pair contrast-checked for a numeral.
      if (cell.rating != null) {
        button.classList.add('map-calendar-day--' + ratingKey(cell.rating));
      }
      if (cell.selected) {
        button.classList.add('is-selected');
        button.setAttribute('aria-current', 'date');
      }
      if (cell.isToday) button.classList.add('is-today');
      grid.appendChild(button);
    }
  }

  /**
   * Enable the footer's "Today" whenever the map is on another day. A bare
   * URL (no ``?d=``) is today (SNOW-793).
   *
   * @returns {void}
   */
  function paintToday() {
    if (!todayButton) return;
    todayButton.disabled = !todayKey || (currentDateKey() || todayKey) === todayKey;
  }

  /**
   * Move the map to Conditions on today, then close.
   *
   * @returns {void}
   */
  function goToToday() {
    if (!todayKey) return;
    const mode = window.pwaMapMode;
    if (mode && typeof mode.toConditionsToday === 'function') {
      mode.toConditionsToday();
    } else {
      // The scrubber owns the commit — see the header.
      document.dispatchEvent(
        new CustomEvent('snowdesk:scrub-to', {
          detail: { date: todayKey, source: 'today' },
        })
      );
    }
    close();
  }

  /**
   * Reflect the open/closed state onto the popup and the roundel.
   *
   * @param {boolean} open Whether the popup should be on screen.
   * @returns {void}
   */
  function setOpen(open) {
    root.dataset.state = open ? 'open' : 'closed';
    root.hidden = !open;
    toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
  }

  /**
   * Open the popup on the month holding the current date.
   *
   * With no day chosen it opens on today's month — the top of the range,
   * and the month a visitor is most likely to want.
   *
   * @returns {void}
   */
  function open() {
    const anchor = currentDateKey() || todayKey;
    visibleMonth = core.clampMonthKey(core.monthKeyOf(anchor), minKey, maxKey);
    render();
    // Announced before the popup is revealed, so whatever it replaces is
    // gone by the time this is on screen.
    //
    // SNOW-1195: except the object sheet. A day picked here reloads the
    // region, place or weather sheet in place (each listens for
    // snowdesk:date-changed), which is the whole point of picking a day
    // while one is open.
    window.pwaMapOverlays?.opening(OVERLAY_NAME, { spareObjectSheets: true });
    setOpen(true);
    // SNOW-794: no positionSheet call any more. That module places a FIXED
    // sheet by measuring the floor the scrubber and the roundel column
    // leave; this is now an absolutely-positioned card anchored to the
    // bottom-left row's own top edge (static/css/map.css), which moves with
    // the row and needs no measuring. The bottom-right sheets still use it.
  }

  /** @returns {void} */
  function close() {
    setOpen(false);
  }

  toggle.addEventListener('click', (e) => {
    // Without this the opening click reaches the document handler below
    // and reads as a click away, so the popup would close in the same tick
    // it opened.
    e.stopPropagation();
    if (isOpen()) close();
    else open();
  });

  /**
   * Step the visible month, staying inside the reachable range.
   *
   * @param {number} delta Months to move; negative goes back.
   * @returns {void}
   */
  function step(delta) {
    const next = core.clampMonthKey(core.shiftMonth(visibleMonth, delta), minKey, maxKey);
    if (!next || next === visibleMonth) return;
    visibleMonth = next;
    render();
  }

  if (todayButton) {
    todayButton.addEventListener('click', (e) => {
      e.stopPropagation();
      if (todayButton.disabled) return;
      goToToday();
    });
  }

  prevButton.addEventListener('click', (e) => {
    e.stopPropagation();
    step(-1);
  });
  nextButton.addEventListener('click', (e) => {
    e.stopPropagation();
    step(1);
  });

  // SNOW-1160: a sideways swipe across the card steps the month, through
  // the same ``step`` the arrows call, so the range clamp is one rule and a
  // swipe past either end does exactly what a disabled arrow does: nothing.
  // On a phone the arrows are a 32px target at the card's corners; the
  // swipe makes the whole grid the control.
  //
  // Touch events, not pointer events: a mouse drag across the grid on a
  // desktop is a text selection, not a request for a new month. The start
  // and cancel listeners are passive — `touch-action: pan-y` on the card
  // (static/css/map.css) is what hands us the horizontal axis while leaving
  // the card's own vertical scroll alone.
  let swipeStart = null;

  root.addEventListener(
    'touchstart',
    (e) => {
      // A second finger is a pinch, not a swipe.
      swipeStart =
        e.touches.length === 1 ? { x: e.touches[0].clientX, y: e.touches[0].clientY } : null;
    },
    { passive: true }
  );

  // On the document, not the card: a second finger that lands OUTSIDE the
  // card never reaches the listener above, and lifting the first one would
  // otherwise page the month in the middle of a pinch on the map.
  document.addEventListener(
    'touchstart',
    (e) => {
      if (e.touches.length > 1) swipeStart = null;
    },
    { passive: true }
  );

  // Not passive: a swipe cancels its touchend, which is what stops the
  // browser synthesising a click from it. Without that a swipe ending on
  // "14" would page the month AND pick the 14th of the month it paged to.
  // Cancelling here, rather than swallowing the next click on a timer, ties
  // the suppression to the one click this gesture would have produced and
  // never to a genuine tap that follows it.
  root.addEventListener('touchend', (e) => {
    if (!swipeStart || e.changedTouches.length === 0) return;
    const end = e.changedTouches[0];
    const delta = core.swipeStep(end.clientX - swipeStart.x, end.clientY - swipeStart.y);
    swipeStart = null;
    if (delta === 0) return;
    if (e.cancelable) e.preventDefault();
    step(delta);
  });

  root.addEventListener(
    'touchcancel',
    () => {
      swipeStart = null;
    },
    { passive: true }
  );

  // One delegated listener rather than one per cell: the grid is rebuilt on
  // every month step, and re-binding ~35 handlers each time is work with
  // nothing to show for it.
  grid.addEventListener('click', (e) => {
    e.stopPropagation();
    const button = e.target.closest('button[data-date]');
    if (!button || button.disabled) return;
    // The scrubber owns the commit — see the header.
    document.dispatchEvent(
      new CustomEvent('snowdesk:scrub-to', {
        detail: { date: button.dataset.date, source: 'calendar' },
      })
    );
    close();
  });

  // Keep the selected-day marker honest when the date moves under us — a
  // scrub, a timelapse frame or a back button, all of which announce
  // themselves this way. Only while open: rebuilding a hidden grid is work
  // for nobody, and playback fires this once a frame.
  document.addEventListener('snowdesk:date-changed', () => {
    if (isOpen()) render();
  });

  // SNOW-927: the ceiling has to be re-read when another country's ratings
  // land, for the same reason the scrubber re-reads it — `getSeasonRatings`
  // fetches Switzerland only, and `map.js`'s merge adds whole new date keys
  // to the shared cache. Without this the grid would offer tomorrow to a
  // Swiss visitor and withhold it from a French one on identical data, and
  // the two surfaces would disagree about which days exist, which is the
  // one thing this ticket had to avoid.
  //
  // `maxKey` only. The floor has the same staleness and always has; widening
  // this to `minKey` would change paging behaviour the ticket never looked
  // at, so it is left alone deliberately rather than by oversight.
  //
  // The bulletin fill is re-derived too: a merged country's days have
  // bulletins the Swiss-only payload did not.
  document.addEventListener('snowdesk:country-ratings-loaded', () => {
    if (!ratingsCache) return;
    bulletinDays = core.bulletinDays(ratingsCache);
    maxKey = core.latestKnownDate(ratingsCache, todayKey);
    if (isOpen()) render();
  });

  document.addEventListener('click', (e) => {
    if (!isOpen()) return;
    if (root.contains(e.target)) return;
    close();
  });

  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && isOpen()) {
      close();
      toggle.focus();
    }
  });

  // One overlay open over the map at a time (SNOW-658). The outside-tap
  // dismiss above does not cover this in either direction: a surface opened
  // without a document click never reaches it, and this toggle's own
  // stopPropagation means no other surface's identical handler sees this
  // one open.
  window.pwaMapOverlays?.register(OVERLAY_NAME, { isOpen: isOpen, close: close });

  // PHONE: THE DATE LIVES IN THE TOP ROW (Hugo, 16 Oct). In the bottom-left
  // stack a peeking sheet covers it, so below the `sm` breakpoint the date
  // control and its card move up into #map-utility-cluster, beside the
  // search roundel, and come back when the width grows past it. Moved
  // rather than duplicated: the listeners above stay bound to the one
  // element, and map.css's phone rules place the card under the row.
  //
  // SNOW-1165: the control's "Today" half (#map-today-control) travels with
  // it, so the two stay one pill. Put back in reverse: each element's
  // remembered next sibling may be the one after it in this list, which has
  // to be home first.
  //
  // SNOW-1195: so do the day steps either side of it, (SNOW-1366) the
  // Today panel's sun, which took the place of the bell, and (SNOW-1586)
  // the Conditions switch after them.
  //
  // SNOW-1774: beside the sidebar the top row is the date's at every width,
  // above the panel whose day it sets, so there it never moves back.
  const cluster = document.getElementById('map-utility-cluster');
  if (cluster && typeof window.matchMedia === 'function') {
    const phone = window.matchMedia('(max-width: 639.98px)');
    const moved = [
      document.getElementById('map-day-prev'),
      toggle,
      document.getElementById('map-day-next'),
      // SNOW-1586: the Conditions switch, right of the stepper as at home.
      document.getElementById('map-conditions-switch'),
      document.getElementById('map-today-control'),
      document.getElementById('map-today-panel-toggle'),
      root,
    ].filter(Boolean);
    const homes = moved.map((el) => ({ el, parent: el.parentNode, next: el.nextSibling }));
    const place = () => {
      if (phone.matches || document.documentElement.hasAttribute('data-side-nav')) {
        cluster.prepend(...moved);
        return;
      }
      homes.slice().reverse().forEach(({ el, parent, next }) => {
        if (el.parentNode !== parent) parent.insertBefore(el, next);
      });
    };
    place();
    phone.addEventListener('change', () => {
      if (isOpen()) close();
      place();
    });
  }
})();
