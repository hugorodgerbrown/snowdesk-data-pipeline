/*
 * static/js/map_scrubber.js — the timeline scrubber — drag to commit a date, and the ?d= URL sync.
 *
 * SNOW-610, step 4: extracted verbatim from map.js. Runs at parse time and
 * binds its own DOM, so it loads AFTER map.js in the position it held
 * inside that file — document order is execution order for deferred
 * classic scripts. Shared state (`MAP`, `FEATURE_BY_REGION_ID`,
 * `COUNTRY_STATE`, …) comes from static/js/map_state.js; shared helpers
 * (`getSeasonRatings`, `repaintRegionsForDate`, the localStorage trio)
 * from static/js/map_shared.js. Both load first.
 */

// SNOW-47: Season-scrubber wires. Drag the thumb → release commits a
// date. The map repaints region colours for that date and the URL gets
// a ``?d=YYYY-MM-DD`` so the page is linkable. Loading ``/map/?d=…``
// on page boot drops the thumb on that date.
//
// SNOW-660: the scrubber no longer commits the LAST POPULATED date on boot.
// That date was picked by the map, not the visitor, and off season it is one
// arbitrary day that nothing on screen names.
//
// SNOW-793: it does commit TODAY on boot, when the URL names no day. Today
// is the day someone opening an avalanche map means, and #map-date-ribbon
// reports it — so the map opens coloured for a day that is both defaulted
// and stated, which is what SNOW-660's date was not. Precedence is ``?d=``
// first, today behind it (``readDisplayDate`` in map_shared.js).
//
// The default is committed SILENTLY: a bare URL means today, so a shared
// bare link shows the current day rather than the day it was copied. Every
// commit the VISITOR makes still writes ``?d=``, today included, so a
// chosen day survives a reload.
//
// The scrubber owns no data of its own — it consumes the same
// season-ratings payload as the timelapse via getSeasonRatings(), and
// announces date commits via the ``snowdesk:date-changed`` CustomEvent
// so the timelapse IIFE (stop on grab) and the date pill can react
// without seeing each other.
(function seasonScrubberInit() {
  const scrubber = document.getElementById('season-scrubber');
  if (!scrubber) return;
  const track = scrubber.querySelector('.season-scrubber-track');
  const thumb = scrubber.querySelector('.season-scrubber-thumb');
  const todayKey = scrubber.dataset.today;
  const todayPct = parseFloat(scrubber.dataset.todayPct);
  const seasonStartMs = Date.parse(scrubber.dataset.seasonStart);
  const seasonEndMs = Date.parse(scrubber.dataset.seasonEnd);
  const seasonSpanMs = seasonEndMs - seasonStartMs;
  const todayMs = Date.parse(todayKey);

  // SNOW-927: how far past today the ceiling below may ever reach — the
  // bad-data cap ``pwaCalendarCore.latestKnownDate`` already applies, read
  // from there rather than restated, because the boot path below has to
  // assume the same number before that function has been called and the two
  // drifting apart would put the picker and the scrubber back into
  // disagreement about which days exist. Defaults to 0 if the core is
  // somehow absent, which collapses the boot ceiling to today — the old
  // behaviour, and the safe direction to fail in.
  const MAX_FORWARD_MS =
    (window.pwaCalendarCore ? window.pwaCalendarCore.MAX_FORWARD_DAYS : 0) * 86400000;

  // SNOW-927: the latest day the visitor may select, which is the latest day
  // the ratings payload covers rather than the clock. Seeded at today, so
  // until the payload resolves this behaves exactly as it did before.
  //
  // NOT ``effectiveTodayKey`` below, which holds a very similar number and is
  // the value SNOW-660 removed from the boot path for picking a day nobody
  // asked for. Two names for two jobs: that one is a snap TARGET, this one is
  // a RANGE BOUND, and this one must never become a fallback ``commitDate``
  // reaches for.
  let latestSelectableMs = todayMs;

  // SNOW-927: a boot ``?d=`` that was in range but not yet in the DATA when
  // the boot check ran, held so the country-merge handler can apply it once
  // the day actually arrives.
  //
  // The race is structural, not a rare one. ``getSeasonRatings`` resolves
  // with Switzerland alone, while ``map.js`` loads every other country the
  // basemap covers separately and unawaited. So a link to a day that only
  // France published resolves its boot check against a payload France is not
  // in, refuses a perfectly good date, and — because that fallback is silent
  // — leaves ``?d=<tomorrow>`` in the address bar over a map showing today.
  // Nothing afterwards looked at the date again.
  let pendingBootDate = null;
  // SNOW-1579: set once a ``scrub-to`` commits a day, so the deferred boot
  // commit of ``?d=`` (below) cannot land after it and move the map off a
  // trip's day.
  let bootCommitSuperseded = false;
  // SNOW-1579: the day a ``scrub-to`` committed before the season's ratings
  // arrived. ``commitDate`` cannot repaint it then (no ``ratingsCache``),
  // so it is painted once the map and the ratings are both ready. Any later
  // commit clears it: the day it named is no longer the one shown.
  let pendingScrubRepaint = null;

  /**
   * A ceiling date key as milliseconds, never earlier than today.
   *
   * ``latestKnownDate`` already guarantees both bounds — it returns the
   * later of the cache and today, capped forward — so this is the second
   * lock on a door that must not open rather than the first. A ceiling below
   * today would make today itself unselectable and break the one rule
   * SNOW-793 lays down, which is worth two locks.
   *
   * @param {string} dateKey
   * @returns {number} UTC-midnight milliseconds.
   */
  const ceilingMsFrom = (dateKey) => {
    const ms = Date.parse(dateKey);
    if (!Number.isFinite(ms)) return todayMs;
    return Math.max(ms, todayMs);
  };

  // Convert between a thumb percentage (0..100 along the track) and an
  // ISO date string. Both use the season bounds parsed above and round
  // to the nearest day — the scrubber is intentionally single-day
  // resolution (intraday is a future ticket).
  // SNOW-496: thin delegators — the actual math lives in scrubber_core.js
  // (window.pwaScrubberCore) so it can be unit-tested directly; every
  // closure value below is forwarded unchanged, so behaviour is identical.
  // Inline fallback mirrors the ``self.pwaBasemapCacheCore ||`` idiom in
  // sw.js, so a transient scrubber_core.js load failure can't break the
  // scrubber — the fallback body is byte-identical to the pre-extraction
  // inline code.
  const pctToDateKey = (pct) => {
    if (window.pwaScrubberCore) return window.pwaScrubberCore.pctToDateKey(pct, seasonStartMs, seasonSpanMs);
    const ms = seasonStartMs + (pct / 100) * seasonSpanMs;
    const day = new Date(ms);
    // Snap to UTC midnight to dodge DST edges, then format.
    const y = day.getUTCFullYear();
    const m = String(day.getUTCMonth() + 1).padStart(2, '0');
    const d = String(day.getUTCDate()).padStart(2, '0');
    return `${y}-${m}-${d}`;
  };
  const dateKeyToPct = (dateKey) => {
    if (window.pwaScrubberCore) {
      return window.pwaScrubberCore.dateKeyToPct(dateKey, seasonStartMs, seasonSpanMs, todayPct);
    }
    const ms = Date.parse(dateKey);
    if (Number.isNaN(ms) || !Number.isFinite(seasonSpanMs) || seasonSpanMs <= 0) {
      return todayPct;
    }
    return Math.max(0, Math.min(100, ((ms - seasonStartMs) / seasonSpanMs) * 100));
  };

  // Cache + sorted-keys, populated lazily by the shared promise below.
  // Used both for repaint and for snap-to-data-day on release. Until the
  // fetch resolves, drag still works — it just won't snap to a real day
  // boundary, which is fine; the next release after the fetch resolves
  // will snap.
  let ratingsCache = null;
  let sortedDates = null;

  // SNOW-236: The effective "today" frame — the latest date in the merged
  // ratings cache that contains at least one visible country. Defaults to
  // todayKey (server-rendered) until the season-ratings fetch resolves and
  // proves that a later or earlier date is actually the last populated one.
  // Mutated by the getSeasonRatings callback and by snowdesk:country-ratings-loaded.
  let effectiveTodayKey = todayKey;

  // SNOW-236: Walk sortedDates from the end and return the latest entry
  // whose payload contains at least one region whose country prefix
  // (region_id.split('-')[0].toLowerCase()) matches an active country in
  // COUNTRY_STATE (the module-scope mirror of the main IIFE's countryState).
  // Falls back to the last entry if nothing matches.
  const deriveEffectiveTodayKey = (dates, cache) => {
    if (window.pwaScrubberCore) {
      return window.pwaScrubberCore.deriveEffectiveTodayKey(dates, cache, COUNTRY_STATE, todayKey);
    }
    if (!dates || dates.length === 0) return todayKey;
    // Dedupe unexpected-prefix warnings per call: a full-season payload
    // can contain hundreds of regions and we don't want one stray prefix
    // (e.g. a future Liechtenstein "LI-…") to spam the console once per
    // region per date.
    const warnedPrefixes = new Set();
    for (let i = dates.length - 1; i >= 0; i--) {
      const dateKey = dates[i];
      const frame = cache[dateKey] || {};
      for (const regionID of Object.keys(frame)) {
        const prefix = regionID.split('-')[0].toLowerCase();
        if (COUNTRY_STATE[prefix] === true) return dateKey;
        // Guard: unexpected prefix — don't silently swallow it.
        if (!(prefix in COUNTRY_STATE) && !warnedPrefixes.has(prefix)) {
          warnedPrefixes.add(prefix);
          console.warn('[map] SNOW-236: unexpected region prefix', prefix, 'in ratings payload');
        }
      }
    }
    // No date matched any active country — return the last date as a safe fallback.
    return dates[dates.length - 1];
  };

  // SNOW-234: transition the scrubber out of the loading state once the
  // season-ratings fetch settles. On success, populate the cache and mark
  // the scrubber ready so the transport controls become visible. On failure,
  // keep the loading placeholder visible (now showing an error message) so
  // the user sees feedback rather than a blank pill.
  getSeasonRatings().then((data) => {
    ratingsCache = data;
    sortedDates = Object.keys(data).sort();
    scrubber.dataset.state = 'ready';

    // SNOW-236: compute the country-aware effective last date — the latest
    // day in the merged cache carrying a visible country.
    //
    // SNOW-660: it is now a SNAP TARGET ONLY, no longer a date this
    // silently commits. Committing it here was literally "the map seeds the
    // last date carrying ratings": on a cold boot with an empty querystring
    // the choropleth painted a day the visitor had not asked for, and
    // nothing on screen named it. It is still what a release-without-a-drag
    // lands on (see `release` below), because that is a user action.
    effectiveTodayKey = deriveEffectiveTodayKey(sortedDates, ratingsCache);

    // SNOW-927: and the range ceiling, which is a different question with a
    // different answer — the latest day the payload covers AT ALL, where the
    // line above wants the latest day carrying a country the visitor has on.
    // Shared with the calendar through ``pwaCalendarCore`` (page module →
    // pure core, so neither core gains a dependency); ``latestKnownDate``
    // returns today when the archive ends earlier, which off season it does.
    latestSelectableMs = ceilingMsFrom(
      window.pwaCalendarCore
        ? window.pwaCalendarCore.latestKnownDate(data, todayKey)
        : todayKey,
    );
  }).catch(() => {
    scrubber.dataset.state = 'error';
    const loadingEl = scrubber.querySelector('.season-scrubber-loading');
    if (loadingEl) loadingEl.textContent = MAP_STRINGS['season-unavailable'];
  });

  const snapToNearestDataDay = (dateKey) => {
    if (window.pwaScrubberCore) return window.pwaScrubberCore.snapToNearestDataDay(dateKey, sortedDates);
    if (!sortedDates || sortedDates.length === 0) return dateKey;
    let best = sortedDates[0];
    let bestDelta = Math.abs(Date.parse(best) - Date.parse(dateKey));
    for (const d of sortedDates) {
      const delta = Math.abs(Date.parse(d) - Date.parse(dateKey));
      if (delta < bestDelta) { best = d; bestDelta = delta; }
    }
    return best;
  };

  // The single commit point. Updates the thumb, repaints regions, syncs
  // the URL, and notifies the rest of the page. ``opts.silent`` skips
  // the URL write — used by the popstate handler so re-applying a
  // browser-back-restored ``?d=`` doesn't re-write history.
  const commitDate = (dateKey, opts = {}) => {
    // SNOW-927: a non-silent commit is the visitor choosing a day, which
    // retires any boot ``?d=`` still waiting on a country's ratings (see
    // ``pendingBootDate``). Without this, a merge landing a second after
    // someone scrubbed would yank the map back to the URL's date.
    if (!opts.silent) pendingBootDate = null;
    pendingScrubRepaint = null;
    const pct = dateKeyToPct(dateKey);
    thumb.style.left = pct + '%';
    scrubber.setAttribute('aria-valuenow', String(Math.round(pct)));
    if (ratingsCache) repaintRegionsForDate(dateKey, ratingsCache);
    // SNOW-660: one URL write, shared with the timelapse — see
    // ``writeUrlDateParam`` in map_shared.js for the replaceState idiom and
    // for why the two surfaces call it at different rates. Every commit
    // writes, today included; ``opts.silent`` still skips it, so re-applying
    // a browser-back-restored ``?d=`` doesn't re-write history.
    if (!opts.silent) writeUrlDateParam(dateKey);
    document.dispatchEvent(new CustomEvent('snowdesk:date-changed', {
      detail: { date: dateKey, source: 'scrubber' },
    }));
  };

  // ---- Pointer drag ----
  let dragging = false;
  let pointerId = null;
  let liveDate = null;  // tracked during drag, used by the date-preview event

  // SNOW-614: the date the choropleth is currently painted for. A drag
  // fires pointermove far more often than it crosses into a new day — the
  // thumb moves a pixel at a time across a whole season — and each repaint
  // is a setFeatureState per region. Repainting only on a change turns most
  // frames into a thumb move and an event dispatch.
  let paintedDateKey = null;

  const updateDragVisuals = (clientX) => {
    const rect = track.getBoundingClientRect();
    const pct = Math.max(0, Math.min(100, ((clientX - rect.left) / rect.width) * 100));
    thumb.style.left = pct + '%';
    liveDate = pctToDateKey(pct);
    // Dispatch raw liveDate so the date pill follows the thumb exactly.
    document.dispatchEvent(new CustomEvent('snowdesk:date-preview', {
      detail: { date: liveDate, source: 'scrubber' },
    }));
    // Repaint the choropleth live during drag, snapped to the nearest data
    // day so off-data days don't flash everything to no_rating mid-drag.
    if (ratingsCache) {
      const snapped = snapToNearestDataDay(liveDate);
      if (snapped !== paintedDateKey) {
        paintedDateKey = snapped;
        repaintRegionsForDate(snapped, ratingsCache);
      }
    }
  };

  // SNOW-614: pointermove fires faster than the display refreshes, and the
  // only thing a move does is decide what the NEXT frame looks like — so
  // coalescing onto requestAnimationFrame drops the redundant work rather
  // than deferring it. Only the newest position is kept; an older one is
  // already wrong by the time the frame runs.
  let pendingDragX = null;
  let dragFrame = 0;

  const scheduleDragVisuals = (clientX) => {
    pendingDragX = clientX;
    if (dragFrame) return;
    dragFrame = requestAnimationFrame(() => {
      dragFrame = 0;
      if (pendingDragX === null) return;
      const x = pendingDragX;
      pendingDragX = null;
      updateDragVisuals(x);
    });
  };

  track.addEventListener('pointerdown', (e) => {
    dragging = true;
    pointerId = e.pointerId;
    track.classList.add('dragging');
    track.classList.remove('animating');
    // Not coalesced: the press must move the thumb in the same tick it
    // happens, or the control feels unresponsive on the very interaction
    // that starts the drag.
    paintedDateKey = null;
    updateDragVisuals(e.clientX);
    e.preventDefault();
  });

  document.addEventListener('pointermove', (e) => {
    if (!dragging || e.pointerId !== pointerId) return;
    scheduleDragVisuals(e.clientX);
  });

  const release = (e) => {
    if (!dragging || (e && e.pointerId !== pointerId)) return;
    dragging = false;
    pointerId = null;
    // SNOW-614: drop any frame still queued — it holds a position from
    // before the release, and commitDate below is about to paint the
    // authoritative one.
    if (dragFrame) {
      cancelAnimationFrame(dragFrame);
      dragFrame = 0;
    }
    pendingDragX = null;
    paintedDateKey = null;
    track.classList.remove('dragging');
    // SNOW-236: use effectiveTodayKey (country-aware last populated date)
    // as the snap target when the user releases without having dragged.
    const snapped = snapToNearestDataDay(liveDate || effectiveTodayKey);
    commitDate(snapped);
    liveDate = null;
  };
  document.addEventListener('pointerup', release);
  document.addEventListener('pointercancel', release);

  // ---- Boot from URL ----
  // Read ?d= once on init. If it names a day the map can answer for, commit
  // it (which positions the thumb + queues the repaint once the ratings
  // cache resolves). Otherwise fall back to today (SNOW-793).
  //
  // SNOW-794: the test is the CALENDAR's — parseable and inside the same
  // range the grid offers (SNOW-927: that range's ceiling follows the data,
  // so this reaches tomorrow when tomorrow has been published).
  // It was ``isInSeason``, which is narrower than what the picker offers:
  // the ratings payload is the whole archive, so the calendar pages back
  // years, and a day it offered — and committed — was then refused on
  // reload, leaving the map uncoloured while the URL and the grid both
  // named it.
  //
  // The track still decides one thing, just not this one: whether the
  // SCRUBBER is on screen at all (``data-on-track``, see
  // static/js/map_scrubber_reveal.js). A day before the latest bulletin
  // run has no position on the track, so the control is hidden rather
  // than pointed somewhere false. The clamp still happens; there is simply
  // nothing on screen to see it.
  // SNOW-927: the bound is a parameter rather than a closure read, because
  // boot asks this question twice against two different ceilings — see
  // below.
  const isSelectable = (dateKey, maxMs) => {
    if (window.pwaScrubberCore) return window.pwaScrubberCore.isSelectableDate(dateKey, maxMs);
    const ms = Date.parse(dateKey);
    return Number.isFinite(ms) && ms <= maxMs;
  };
  const bootDate = readUrlDateParam();
  // SNOW-927, phase one of two. The authoritative ceiling is
  // ``latestSelectableMs``, and at this point in the file it is still just
  // today: the ratings payload that moves it has not resolved, and this test
  // runs synchronously so that the thumb below can. Testing against today
  // here would therefore refuse every ``?d=<tomorrow>`` on a cold load —
  // which is to say, all of them, since a cold load is the only kind a
  // shared link gets.
  //
  // So accept optimistically as far as the ceiling could possibly move, and
  // let the deferred block re-ask once it actually has. The bet is right in
  // the ordinary case (a link sent at 5pm for tomorrow's tour) and visibly
  // self-corrects in the rare one.
  if (bootDate && isSelectable(bootDate, todayMs + MAX_FORWARD_MS)) {
    // Defer until both the map style and the ratings cache are ready —
    // commitDate calls repaintRegionsForDate which needs MAP and the
    // regions source up. The thumb position can be set immediately so
    // the boot UI is correct even before paint.
    // aria-valuenow moves WITH the thumb, not later with the commit. The
    // deferred commit below waits on the map style, which can be slow or
    // (offline, or a failed style fetch) never arrive — and until it lands
    // the server-rendered "100" would be announcing a position the thumb is
    // not in. Same disagreement this ticket is about, reached through the
    // accessibility layer.
    const bootPct = dateKeyToPct(bootDate);
    thumb.style.left = bootPct + '%';
    scrubber.setAttribute('aria-valuenow', String(Math.round(bootPct)));
    Promise.all([MAP_READY_PROMISE, getSeasonRatings().catch(() => null)]).then(() => {
      // SNOW-1579: a day asked for since boot (a trip opened while the
      // ratings were loading) wins over the address bar's ``?d=``.
      if (bootCommitSuperseded) return;
      // SNOW-927, phase two. ``latestSelectableMs`` is now derived from the
      // payload, so this is the real answer to the question phase one had to
      // guess at. A day past it was never reachable — fall back to today, the
      // same thing an unparseable ``?d=`` gets, and ``commitDate`` moves the
      // thumb back with it.
      if (!isSelectable(bootDate, latestSelectableMs)) {
        // SNOW-927: "not yet", not "never". This payload is Switzerland's;
        // the countries `map.js` is still loading may carry the day. Hold it
        // for the merge handler and show today meanwhile, rather than
        // discarding a link that is about to become valid.
        pendingBootDate = bootDate;
        if (todayKey) commitDate(todayKey, { silent: true });
        return;
      }
      commitDate(bootDate, { silent: true });
    });
  } else if (todayKey) {
    // SNOW-793: no day asked for, so show today.
    //
    // Deliberately NOT behind the deferred Promise.all the ``?d=`` branch
    // uses, and the difference is what happens when that promise is slow or
    // never settles. The default's job here is the thumb, the aria value and
    // the ``date-changed`` announcement that puts today into
    // #map-date-ribbon — none of which needs the season payload, because
    // map.js's own boot separately fetches and paints today's single-date
    // frame. Waiting would leave the ribbon reading "No date selected" over
    // an already-coloured choropleth for the length of that fetch, and
    // reading it forever if the fetch fails. (The season payload is fetched
    // regardless — the init call above pulls it to leave the loading state
    // — so this is about ordering and failure, not about saving a request.)
    //
    // The repaint inside ``commitDate`` is a no-op while ``ratingsCache`` is
    // still null, which at this point it is. That is the intended division:
    // map.js paints the boot day, the scrubber announces it.
    //
    // ``silent`` because the default is not a choice the visitor made:
    // a bare URL means today, and writing ``?d=`` here would freeze a
    // shared link onto the day it was copied.
    //
    // No guard. Since SNOW-1431 the track runs through today, so today
    // always has a place on it; on a day with no bulletin the map is
    // uncoloured with the ribbon naming today, which is the honest reading
    // and the one thing SNOW-660's last-populated-day default could not
    // give.
    commitDate(todayKey, { silent: true });
  }

  // ---- Browser back/forward ----
  //
  // SNOW-660 made a step back onto a URL with no valid ``?d=`` restore the
  // UNCHOSEN state rather than commit effectiveTodayKey, because that
  // fallback landed back-nav on a day the map picked itself.
  //
  // SNOW-793: it lands on today instead, for the same reason the boot path
  // does — and, more to the point, so that back-nav agrees with what a
  // fresh load of that same bare URL shows. Two routes to one URL rendering
  // two different maps is its own bug.
  //
  // Still ``silent``: re-applying a browser-restored URL must not write
  // history, and the bare URL it restores already means today.
  window.addEventListener('popstate', () => {
    const d = readUrlDateParam();
    // SNOW-927: a back step is the visitor navigating, and it re-reads the
    // URL itself — so whatever boot was still holding is superseded.
    pendingBootDate = null;
    // SNOW-927: the authoritative ceiling, directly — no two-phase dance like
    // boot's. Back-nav commits synchronously and deferring it behind the
    // ratings promise would make the button feel slow and could race a second
    // press. By the time anyone can press back the payload has resolved; in
    // the sliver where it has not, the ceiling is today, which is what this
    // handler did for its whole life anyway.
    if (d && isSelectable(d, latestSelectableMs)) {
      commitDate(d, { silent: true });
      return;
    }
    if (todayKey) {
      commitDate(todayKey, { silent: true });
      return;
    }
    // No readable ``data-today`` — the honest answer is still "no day".
    // Every region goes to ``no_rating`` (``repaintRegionsForDate`` clears
    // the ones the empty frame omits), the thumb returns to today's
    // position, and the ``date: null`` commit tells the ribbon and the
    // groupings boundary to stand down with it.
    if (ratingsCache) repaintRegionsForDate(null, ratingsCache);
    thumb.style.left = todayPct + '%';
    scrubber.setAttribute('aria-valuenow', String(Math.round(todayPct)));
    document.dispatchEvent(new CustomEvent('snowdesk:date-changed', {
      detail: { date: null, source: 'scrubber' },
    }));
  });

  // ---- SNOW-792: jump to a date chosen elsewhere ----
  //
  // The calendar popup (static/js/map_calendar.js) picks a day and
  // dispatches it here rather than committing it, so ``commitDate`` above
  // stays the one place a date is applied — repaint, ``?d=`` write and
  // ``snowdesk:date-changed`` all happen exactly as they do for a drag
  // release.
  //
  // ``snowdesk:scrub-to`` is the name the season ribbon's click-to-scrub
  // contract used until SNOW-615 retired it as dead (its cells had stopped
  // carrying click handlers when they moved into the track, leaving the
  // listener with no dispatcher). It is the right name for this, and
  // reviving it is cheaper than inventing a second one that means the same.
  //
  // NOT guarded on the track. The picker reaches every day up to today,
  // bulletins or not, because the map carries weather as well as bulletins
  // and September has an answer even though no bulletin covers it. A date
  // before the latest run parks the thumb at the start of the track —
  // `dateKeyToPct` clamps to [0, 100] — and map_scrubber_reveal.js hides
  // the scrubber for it. The ribbon and the choropleth report the same
  // thing: no ratings.
  //
  // SNOW-1579: two optional flags, for the map showing a trip on its day.
  // ``silent`` commits the day without writing ``?d=`` — the trip's day is
  // the trip's, not a day the reader chose to keep. ``clear`` is silent too
  // and takes ``?d=`` off the address bar (``clearUrlDateParam``), keeping
  // the mode and the view: closing the trip puts a bare URL back on today.
  // Either still retires a held boot ``?d=`` (``pendingBootDate``), which a
  // plain silent commit leaves: this is a day asked for after boot, and a
  // country merge landing later must not move the map off it.
  document.addEventListener('snowdesk:scrub-to', (e) => {
    const detail = e.detail || {};
    const dateKey = detail.date;
    if (!dateKey) return;
    const quiet = detail.silent === true || detail.clear === true;
    if (quiet) pendingBootDate = null;
    bootCommitSuperseded = true;
    commitDate(dateKey, { silent: quiet });
    if (detail.clear === true) clearUrlDateParam();
    if (!ratingsCache) {
      // A trip opened while the ratings load: the date row names its day
      // now, and the danger colours follow once they can be painted.
      pendingScrubRepaint = dateKey;
      Promise.all([MAP_READY_PROMISE, getSeasonRatings().catch(() => null)]).then(() => {
        if (pendingScrubRepaint !== dateKey || !ratingsCache) return;
        pendingScrubRepaint = null;
        repaintRegionsForDate(dateKey, ratingsCache);
      });
    }
  });

  // ---- SNOW-236: Re-derive effective today on country ratings load ----
  // ensureCountryLoaded dispatches this event after merging a new country's
  // ratings into the shared cache. Re-run the effective-last computation so
  // a release without a drag snaps to the correct date for the newly-active
  // country set.
  //
  // SNOW-660: re-derives, and nothing more. It used to commit the new
  // effective date silently whenever the URL carried no ``?d=`` — so
  // toggling a country on could move the visitor's day for them, and with
  // no day chosen it invented one outright.
  document.addEventListener('snowdesk:country-ratings-loaded', () => {
    if (!sortedDates || !ratingsCache) return;

    // SNOW-927: rebuild the key list before re-deriving anything from it.
    // ``sortedDates`` was ``Object.keys(...)`` taken once when the Swiss
    // fetch resolved, and the merge adds whole new DATE KEYS to the same
    // object — so it does not grow, and everything reading it is answering
    // about Switzerland.
    //
    // That made this handler quietly not do its own job: its comment says it
    // re-runs the effective-last computation for the newly-active country
    // set, and it was re-running it over a list that could not contain that
    // country's later days. It matters more now, because
    // ``snapToNearestDataDay`` reads the same list on every drag — so a day
    // the ceiling had just made reachable would snap back to the nearest
    // SWISS day, and the picker would offer a date the scrubber physically
    // could not land on.
    sortedDates = Object.keys(ratingsCache).sort();

    effectiveTodayKey = deriveEffectiveTodayKey(sortedDates, ratingsCache);

    // SNOW-927: and the ceiling, which without this would be derived from
    // SWITZERLAND ALONE for the life of the page. ``getSeasonRatings``
    // fetches ``?country=ch`` and nothing else (map_shared.js); every other
    // country arrives here, and the merge in ``map.js`` adds whole new DATE
    // KEYS to the same cache object, not just regions to existing ones. So
    // for someone following only France the first ceiling is computed from a
    // payload their country is not in, and the day this ticket exists to
    // reach would never become reachable.
    //
    // Read from ``ratingsCache`` rather than ``sortedDates``: the latter is
    // ``Object.keys(...)`` taken once when the fetch resolved and does not
    // grow with the merge, so a new date is invisible to it. (That staleness
    // predates this ticket and still affects ``effectiveTodayKey`` on the
    // line above — untouched here rather than fixed in passing.)
    latestSelectableMs = ceilingMsFrom(
      window.pwaCalendarCore
        ? window.pwaCalendarCore.latestKnownDate(ratingsCache, todayKey)
        : todayKey,
    );

    // SNOW-927: and now the boot ``?d=`` that was held because this
    // country's ratings had not arrived when it was checked. Silent, because
    // the URL already says this — the visitor asked for it by opening the
    // link, and re-writing it would be writing back what is already there.
    //
    // ``pendingBootDate`` is cleared by any non-silent commit and by
    // popstate, so a drag or a calendar pick in the second before the merge
    // wins and this does nothing. Cleared here too, so a later merge cannot
    // apply it a second time over a day the visitor has since chosen.
    if (pendingBootDate && isSelectable(pendingBootDate, latestSelectableMs)) {
      const held = pendingBootDate;
      pendingBootDate = null;
      commitDate(held, { silent: true });
    }
  });

})();
