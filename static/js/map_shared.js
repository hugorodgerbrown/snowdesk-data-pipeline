/*
 * static/js/map_shared.js — the helpers every map IIFE reaches for.
 *
 * SNOW-610, step 2: extracted verbatim from map.js. Nothing here is
 * specific to one surface — these are the definitions the main init, the
 * scrubber, the timelapse, the season ribbon and the two download controls
 * all share, and which each would otherwise be tempted to re-declare.
 * Three of the duplications the SNOW-606 review found were exactly that.
 *
 * What lives here: the rating wire-format table, the date-key regex, the
 * `?d=` reader/writer pair (and its clear, SNOW-1579) and the
 * `readDisplayDate` default-to-today read
 * on top of it (SNOW-793), the try/catch localStorage trio, the popup date and
 * relative-time formatters, the memoised season-ratings, sub-level
 * (SNOW-1529) and bulletin-groupings fetches, and `repaintRegionsForDate` —
 * the one choropleth repaint every date-changing surface calls.
 *
 * LOAD ORDER: a classic script, so its top-level `let`/`const` are
 * readable as bare identifiers from every file loaded after it. It must
 * load before map.js. `RATINGS_URL` and `BULLETIN_GROUPINGS_URL_MODULE`
 * are declared null here and written by map.js's main IIFE once it has
 * read the #map element's data-* attributes — the fetches below are all
 * lazy, so none of them reads either binding before that write.
 */

// Wire-format int → rating string. Inverse of map/api.py::_RATING_TO_INT.
// Hoisted so the timelapse and the scrubber share one definition.
const INT_TO_RATING = ['no_rating', 'low', 'moderate', 'considerable', 'high', 'very_high'];

// Canonical ISO date key (YYYY-MM-DD). Used to validate ``?d=`` params and
// hash-carried dates before they're handed to Date.parse or a URL builder.
const DATE_KEY_RE = /^\d{4}-\d{2}-\d{2}$/;

// Read the ``?d=YYYY-MM-DD`` query param from the current URL. Returns the
// validated string or null when the param is missing or malformed. Hoisted so
// every IIFE that reads it shares one definition of "valid".
const readUrlDateParam = () => {
  const d = new URL(location.href).searchParams.get('d');
  return d && DATE_KEY_RE.test(d) ? d : null;
};

// SNOW-793: today, as the server rendered it onto ``#season-scrubber``'s
// ``data-today``. Read from the DOM rather than from ``new Date()`` because
// the scrubber, the ribbon track and the season bounds are all placed
// against the SERVER's day — deriving a second "today" from the client
// clock would put the thumb and the painted day on different dates for
// anyone whose device is a timezone (or a wrong clock) away from it.
//
// Lazily, on every call: this file is a classic script that runs at parse
// time, and the unit tests build their fixture after importing it.
const readTodayDateParam = () => {
  const el = document.getElementById('season-scrubber');
  const d = el && el.dataset.today;
  return d && DATE_KEY_RE.test(d) ? d : null;
};

// SNOW-793: the day the map should be showing — the one the URL asked for,
// and today when it asked for none.
//
// This is the read that reverses half of SNOW-660. That ticket made a bare
// querystring mean "no day chosen" and left the map uncoloured, because the
// boot default it removed was ``effectiveTodayKey`` — the last date in the
// ratings cache carrying a visible country, which off season is one
// arbitrary day that nothing on screen names. Today is not that: it is the
// day a visitor opening an avalanche map means, and #map-date-ribbon can
// report it. So the default is back, and it is today specifically — never
// the last populated day, which is the date that bug was actually about.
//
// ``?d=`` still wins outright, so a deep link is unaffected. Null is still
// possible — a page with no scrubber, or a malformed ``data-today`` — and
// every caller still handles it as "no day known", which is what keeps
// SNOW-660's uncoloured state reachable as the honest fallback.
//
// Nothing WRITES the default to the URL: a bare URL means today, so a
// shared bare link shows the current day rather than the day it was
// copied. ``writeUrlDateParam`` stays the caller-driven commit path.
const readDisplayDate = () => readUrlDateParam() || readTodayDateParam();

// SNOW-660: write ``?d=YYYY-MM-DD`` for the day now on screen.
//
// ``replaceState``, never ``push``: a long scrub or a season's playback
// would otherwise bury the back button under dozens of intermediate dates.
// ``location.pathname`` (not a hardcoded /map/) keeps a visitor scrubbing on
// the homepage on ``/``, and the hash is preserved because it carries the
// selected region.
//
// EVERY committed day is written, today included. Today used to be spelt as
// a bare URL, on the reasoning that it was the canonical one for "now" — but
// a bare querystring now means "no day has been asked for", and the two
// cannot be the same URL or a reload would blank the map the visitor had
// just chosen to look at.
//
// Two callers, at deliberately different rates:
//
//   - map_scrubber.js's ``commitDate`` writes on EVERY commit. A drag
//     already coalesces onto one commit per release, so that is one write
//     per user action.
//   - map_timelapse.js writes only at SETTLE points — where playback stops,
//     and the skip-to-start/skip-to-end jumps — never per frame. Playback
//     commits several frames a second, and Safari throttles
//     ``replaceState`` (~100 calls per 30s) by THROWING, which would take
//     down the running timer mid-season. The intermediate frames are also
//     not days anyone asked to keep: the day that matters is the one
//     playback leaves on screen.
//
// SNOW-1394: the map's mode (``?mode=terrain``) is the one other parameter a
// date write carries through — a reader in Terrain who moves the day is
// still in Terrain. pwaMapModeCore.withDate keeps it, but only where the
// map_modes flag put data-map-modes-enabled on #map; anywhere else the write
// is ``?d=`` alone, as it always was, so a pasted ?mode= is not carried on.
const writeUrlDateParam = (dateKey) => {
  const mapEl = document.getElementById('map');
  const modesOn = !!mapEl && mapEl.dataset.mapModesEnabled === 'true';
  const query = modesOn && self.pwaMapModeCore
    ? self.pwaMapModeCore.withDate(location.search, dateKey)
    : '?d=' + dateKey;
  history.replaceState(null, '', location.pathname + query + location.hash);
};

// SNOW-1579: take ``?d=`` off the address bar, so a reload means today
// again. What viewing a trip on the map leaves behind when the day before
// it was a bare URL: the trip's day was never written (a silent commit),
// but a day the reader picked while the trip was open was.
//
// The same parameters a date write keeps are kept here — the mode and the
// view, read through pwaMapModeCore.withDate so the two cannot disagree
// about which ones those are — and only where the map_modes flag put
// data-map-modes-enabled on #map; anywhere else the query is emptied, as
// ``writeUrlDateParam`` writes ``?d=`` alone there.
const clearUrlDateParam = () => {
  const mapEl = document.getElementById('map');
  const modesOn = !!mapEl && mapEl.dataset.mapModesEnabled === 'true';
  let query = '';
  if (modesOn && self.pwaMapModeCore) {
    // Any valid key does: it is written only to be taken off again.
    const kept = new URLSearchParams(self.pwaMapModeCore.withDate(location.search, '2000-01-01'));
    kept.delete('d');
    const rest = kept.toString();
    query = rest ? '?' + rest : '';
  }
  history.replaceState(null, '', location.pathname + query + location.hash);
};

// localStorage guarded by try/catch — private mode / disabled storage / quota
// throws are all silently swallowed. Boolean-typed values persist as the
// strings 'true' / 'false' (readBoolStorage handles the coercion).
const readStorage = (key) => {
  try { return localStorage.getItem(key); }
  catch (_) { return null; }
};
const writeStorage = (key, value) => {
  try { localStorage.setItem(key, value); }
  catch (_) { /* private mode — choice still applies for this session */ }
};
const readBoolStorage = (key, dflt) => {
  const v = readStorage(key);
  return v === null ? dflt : v === 'true';
};

// ``SCRUBBER_MONTHS`` / ``formatDateLong`` ("2026-04-25" → "APR 25 2026")
// went with mapDatePillInit below — that pill was their only caller.
// POPUP_MONTHS / formatDatePopup are unrelated and still live.

// SNOW-318: "2026-04-08" → "8 Apr 2026" — day-first, title-case 3-letter month.
// This mirrors the popup card's server render, where
// _region_tooltip.html formats the date with ``date:"j M Y"``, so the bulletin
// label reads identically whether the popup was just opened (server-rendered)
// or relabelled in place on a scrubber date change.
const POPUP_MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
                      'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const formatDatePopup = (dateKey) => {
  const [y, m, d] = dateKey.split('-');
  return `${parseInt(d, 10)} ${POPUP_MONTHS[parseInt(m, 10) - 1]} ${y}`;
};

// The date row behind map_modes: the day with its weekday ("Sun 15 Nov"),
// on today as on any other day, where the row used to say "Today" (Hugo,
// 15 Nov 2026). The year joins it only for a day in another year than
// `todayKey` ("Wed, 31 Dec 2025", with Intl's comma), so a season that
// crosses New Year stays unambiguous. The words come from Intl in the
// page's language, so none of them is ours to translate.
const formatDateWeekday = (dateKey, todayKey) => {
  const [y, m, d] = dateKey.split('-').map((part) => parseInt(part, 10));
  const options = { weekday: 'short', day: 'numeric', month: 'short', timeZone: 'UTC' };
  if (!todayKey || String(y) !== todayKey.slice(0, 4)) options.year = 'numeric';
  const lang = document.documentElement.lang || undefined;
  return new Intl.DateTimeFormat(lang, options).format(new Date(Date.UTC(y, m - 1, d)));
};

// SNOW-419: ISO timestamp -> relative-time string ("2 hours ago") for the
// community-report popup and the place sheet's offline fallback.
//
// It formats nothing itself any more. It had its own ladder — "just now",
// "12 min ago", "2 h ago" — which was three English literals `makemessages`
// could never see, and which said a different thing from the panel row for
// the same report ("5 h ago" against "5 hours ago"). The words now come
// from static/js/relative_time.js, so a report reads identically whether
// the user reached it by tapping the pin or by opening the panel, and the
// wording is the platform's own for the page's locale rather than ours.
//
// It also used to take a granularity argument and shift by half of it,
// because the server floored observed_at to a quarter hour before sending.
// That floor is gone (see the note above community_reports_geojson in
// apps/public/api.py) and so is the correction.
//
// Returns '' when relative_time.js has not loaded, which both callers
// already treat as "no subheader" — map.html loads it, and every caller
// runs from a user gesture long after parse, so this is a guard rather
// than a case.
const formatRelativeTime = (isoString) => {
  const then = new Date(isoString).getTime();
  if (Number.isNaN(then) || !window.pwaRelativeTime) return '';
  return window.pwaRelativeTime.format(then - Date.now());
};

// SNOW-658: the place sheet's offline fallback for a saved pin carries the
// same relative-time subheader as the observation pin's, and
// map_place_sheet.js builds it — but that module is NOT part of the map
// bundle, so the bare identifier above is not a contract it can rely on
// (it loads in the map_surfaces bundle, not in map.html's bundle run). Publish the formatter on a named
// channel instead, the way map_state.js publishes window.snowdeskMapState:
// one greppable name, and no second implementation of "5 h ago".
window.snowdeskMapFormat = Object.freeze({ relativeTime: formatRelativeTime });

// Lazily-fetched, cached payload from /api/ratings/?country=ch. Shape:
// { date_iso: { region_id: rating_int } }. Both timelapse (SNOW-46) and
// the scrubber (SNOW-47) consume the same dataset; sharing one fetch
// keeps the payload off the wire twice.
// SNOW-239: RATINGS_URL replaces the legacy season-ratings and today-summaries
// URLs. The base URL is set once from data-ratings-url; each consumer appends
// its own query string (?d=...&country=... for cold-open, ?country=ch for the
// full-season scrubber/timelapse cache).
let RATINGS_URL = null;
let SEASON_RATINGS_PROMISE = null;
// SNOW-957: true once the boot country's season has landed and its
// 'snowdesk:country-ratings-loaded' has gone out. A listener registered by a
// later deferred script can miss that one-shot event, so it reads this first.
let SEASON_RATINGS_READY = false;

const getSeasonRatings = () => {
  if (SEASON_RATINGS_PROMISE !== null) return SEASON_RATINGS_PROMISE;
  if (!RATINGS_URL) {
    return Promise.reject(new Error('ratings URL not set'));
  }
  SEASON_RATINGS_PROMISE = fetch(RATINGS_URL + '?country=ch').then((resp) => {
    if (!resp.ok) throw new Error('ratings fetch failed');
    return resp.json();
  });
  // SNOW-957: announce the boot country's season the way a merged country's
  // is announced. The tour offer waits for the first
  // 'snowdesk:country-ratings-loaded' as its "the colours are on the map"
  // signal; that used to be a neighbour's background merge, which a
  // country only the basemap outlines no longer fetches, so a Swiss-only
  // visit would have fallen back to its six-second cap. The other
  // listeners re-derive from the cache, which is harmless once more.
  SEASON_RATINGS_PROMISE.then(() => {
    SEASON_RATINGS_READY = true;
    document.dispatchEvent(new CustomEvent('snowdesk:country-ratings-loaded', {
      detail: { code: 'ch' },
    }));
  }).catch(() => {});
  return SEASON_RATINGS_PROMISE;
};

// SNOW-1529: SLF's sub-levels, from /api/rating-subdivisions/?country=ch.
// Shape: { date_iso: { region_id: suffix } }, the suffix exactly as stored
// ("+", "-", "="); a region missing from a day has none. CH alone, like the
// season ratings above: ALBINA and Météo-France send no suffix. Written by
// map.js's main IIFE from data-rating-subdivisions-url.
//
// Never rejects: a failed fetch resolves to {} and is not memoised, so the
// map draws flat colours (as before this feed) and a later day change asks
// again. The sub-levels refine the level; losing them must not lose it.
let RATING_SUBDIVISIONS_URL = null;
let SEASON_SUBDIVISIONS_PROMISE = null;
// The resolved season payload, once it has landed, so a scrub or timelapse
// frame applies its day synchronously instead of through a promise tick.
let SEASON_SUBDIVISIONS = null;

const getSeasonSubdivisions = () => {
  if (SEASON_SUBDIVISIONS_PROMISE !== null) return SEASON_SUBDIVISIONS_PROMISE;
  if (!RATING_SUBDIVISIONS_URL) return Promise.resolve({});
  const promise = fetch(RATING_SUBDIVISIONS_URL + '?country=ch')
    .then((resp) => {
      if (!resp.ok) throw new Error('rating subdivisions fetch failed');
      return resp.json();
    })
    .then((season) => {
      SEASON_SUBDIVISIONS = season || {};
      return SEASON_SUBDIVISIONS;
    })
    .catch(() => {
      if (SEASON_SUBDIVISIONS_PROMISE === promise) SEASON_SUBDIVISIONS_PROMISE = null;
      return {};
    });
  SEASON_SUBDIVISIONS_PROMISE = promise;
  return promise;
};

// SNOW-323: Per-date bulletin-groupings fetch from /api/bulletin-groupings.geojson.
// The endpoint is single-date (?d=YYYY-MM-DD) and returns one day's
// FeatureCollection — { type: "FeatureCollection", features: [...] }. Each
// response is memoised per date for the session, so re-visiting a date the user
// has already landed on costs no network. This replaces the former whole-season
// payload: once the historical backfill landed, serialising every day's
// dissolved geometry in one response pushed the web worker past its 512 MB
// limit. Fetching one settled day at a time keeps the response — and the
// server's peak memory — bounded regardless of how deep the archive grows.
let BULLETIN_GROUPINGS_URL_MODULE = null;
const BULLETIN_GROUPINGS_BY_DATE = new Map(); // dateKey -> Promise<FeatureCollection>
const EMPTY_FEATURE_COLLECTION = { type: 'FeatureCollection', features: [] };

const fetchBulletinGroupingsForDate = (dateKey) => {
  if (!dateKey) return Promise.reject(new Error('bulletin groupings: no date'));
  const cached = BULLETIN_GROUPINGS_BY_DATE.get(dateKey);
  if (cached) return cached;
  if (!BULLETIN_GROUPINGS_URL_MODULE) {
    return Promise.reject(new Error('bulletin groupings URL not set'));
  }
  // Fetch ALL countries (no ?country= filter) so cross-border ALBINA
  // bulletins — e.g. countries: ["AT", "IT"] with no "CH" — are present.
  // Per-country visibility is handled client-side by applyCountryFilters'
  // array-membership filter on the `countries` property, so a country toggle
  // never triggers a refetch. This deliberately differs from the L1/L2
  // overlays and getSeasonRatings, which are CH-scoped at the fetch.
  const sep = BULLETIN_GROUPINGS_URL_MODULE.includes('?') ? '&' : '?';
  const url = BULLETIN_GROUPINGS_URL_MODULE + sep + 'd=' + encodeURIComponent(dateKey);
  const promise = fetch(url)
    .then((resp) => {
      if (!resp.ok) throw new Error('bulletin groupings fetch failed');
      return resp.json();
    })
    .catch((err) => {
      // Don't poison the cache on failure — drop the entry so a later
      // settle on the same date can retry.
      BULLETIN_GROUPINGS_BY_DATE.delete(dateKey);
      throw err;
    });
  BULLETIN_GROUPINGS_BY_DATE.set(dateKey, promise);
  return promise;
};

// SNOW-623: the collaborators `choropleth_core.js`'s `paintRatingsFrame`
// needs, bound once. Keeping MapLibre on this side of the boundary is what
// lets the paint semantics be unit-tested — see that module's header for
// why the two semantics must stay distinct.
const choroplethDeps = () => ({
  featureById: FEATURE_BY_REGION_ID,
  intToRating: INT_TO_RATING,
  setRating: (featureId, rating) => {
    MAP.setFeatureState({ source: 'regions', id: featureId }, { rating });
    recordRegionRating(featureId, rating);
  },
});

// SNOW-1375: each region's painted rating, by feature id, for the level
// labels (choropleth_core.js regionLabelFeatures). The rating's home is
// feature-state, which a symbol's text-field cannot read, so every paint
// also lands here and the label source is rebuilt once per paint: a frame
// paints every region in one synchronous loop, so a microtask coalesces it
// into one rebuild. (Not requestAnimationFrame, which a backgrounded tab
// holds back, leaving the labels on the previous day when it returns.)
// ``refreshRegionLabelsHook`` is map.js's refreshRegionLabels, set at boot.
const REGION_RATINGS = new Map();
let refreshRegionLabelsHook = null;
let regionLabelsQueued = false;

/**
 * Record one region's painted rating and queue a label rebuild.
 *
 * @param {number} featureId The region's feature id.
 * @param {string} rating The rating key just painted.
 * @returns {void}
 */
const recordRegionRating = (featureId, rating) => {
  REGION_RATINGS.set(featureId, rating);
  queueRegionLabels();
};

/**
 * Queue one rebuild of the level labels and the sub-level dots, coalescing
 * every call made in the same synchronous run.
 *
 * @returns {void}
 */
const queueRegionLabels = () => {
  if (regionLabelsQueued) return;
  regionLabelsQueued = true;
  const run = () => {
    regionLabelsQueued = false;
    if (refreshRegionLabelsHook) refreshRegionLabelsHook();
  };
  queueMicrotask(run);
};

// SNOW-1529: the painted day and its sub-levels, by region id. Read by
// map.js's refreshRegionLabels, which rebuilds the labels ("3+ · Martigny")
// and the dot source from them alongside REGION_RATINGS.
let SUBGRADE_DAY = null;
let SUBGRADE_FRAME = {};

/**
 * Show the sub-levels for the day just painted.
 *
 * Called wherever a day's ratings are painted: ``repaintRegionsForDate``
 * (scrubber, timelapse, day nav, a basemap swap) and the cold boot. With a
 * ``frame`` (the boot's single-day fetch) it applies at once; without one
 * it reads the season feed: at once when the payload is already in hand
 * (every frame after the first), else when it lands, unless another day
 * has been painted meanwhile. Only while the feed is still in flight does
 * a different day clear the old day's dots first, so they never sit on
 * the wrong day's colours.
 *
 * @param {?string} dayIso The day painted, or null for none.
 * @param {Object<string, string>} [frame] That day's region id → suffix.
 * @returns {void}
 */
const paintSubgrades = (dayIso, frame) => {
  const apply = (next) => {
    SUBGRADE_FRAME = next || {};
    queueRegionLabels();
  };
  const changed = dayIso !== SUBGRADE_DAY;
  SUBGRADE_DAY = dayIso;
  if (!dayIso) {
    apply({});
    return;
  }
  if (frame) {
    apply(frame);
    return;
  }
  const fromSeason = (season) => {
    const day = season && season[dayIso];
    // The season feed may not hold a day the boot fetch already applied
    // (a failed season fetch resolves to {}); keep what is on screen then.
    if (day || changed) apply(day || {});
  };
  if (SEASON_SUBDIVISIONS) {
    fromSeason(SEASON_SUBDIVISIONS);
    return;
  }
  if (changed) apply({});
  getSeasonSubdivisions().then((season) => {
    if (SUBGRADE_DAY !== dayIso) return;
    fromSeason(season);
  });
};

/**
 * Set a region's selection feature-state (``selected`` / ``previewing``) on
 * the regions source and on its sub-level dots (SNOW-1529).
 *
 * ``regionFillOpacityExpr`` strengthens an emphasised region, and the dots
 * are painted with the same expression from their own source, which shares
 * the regions' feature ids — so the state is mirrored there, or a selected
 * region's dots would stay at the resting strength over a stronger fill.
 *
 * @param {Object} map The MapLibre map.
 * @param {number} id The region's feature id.
 * @param {Object<string, boolean>} state e.g. ``{selected: true}``.
 * @returns {void}
 */
const setRegionEmphasis = (map, id, state) => {
  map.setFeatureState({ source: 'regions', id }, state);
  if (typeof map.getSource === 'function' && map.getSource('region-subgrades')) {
    map.setFeatureState({ source: 'region-subgrades', id }, state);
  }
};

// Repaint every known region's choropleth fill for the supplied date.
// `clearMissing: true` — a region with no rating on this date must go back
// to no_rating, or the previously-scrubbed day's colour lingers on it.
const repaintRegionsForDate = (dateKey, cache) => {
  if (!MAP) return;
  self.pwaChoroplethCore.paintRatingsFrame(
    choroplethDeps(),
    (cache && cache[dateKey]) || {},
    { clearMissing: true },
  );
  // SNOW-1529: the same day's sub-levels.
  paintSubgrades(dateKey);
};
