/*
 * static/js/search_core.js — Pure region/resort search helpers (SNOW-618);
 * since SNOW-1294 SAC summits and huts too.
 *
 * The map's search box is in-memory autocomplete over region names, EAWS
 * ids, parent sub-region names and resort names — every one of which is
 * already resident after the initial load, so there is no round trip and
 * no index worth worrying about (a few hundred entries).
 *
 * Extracted from ``static/js/map.js``'s main IIFE following the same
 * ``*_core.js`` pattern ``scrubber_core.js`` and ``basemap_download_core.js``
 * already use, and for the same reason: ``map.js`` is one file of IIFEs
 * with no module boundary and cannot be imported under jsdom, so logic
 * that matters has to live somewhere a test can reach it. What stayed
 * behind in ``map.js`` is the part that isn't logic — the index itself,
 * the DOM, the keyboard handling and the map-preview highlighting.
 *
 * Every export is a pure function of its arguments. Nothing here touches
 * the DOM, the map, or module-level state.
 *
 * ## Resorts are rows again (SNOW-697)
 *
 * SNOW-188 collapsed the index to one row per region and folded resort
 * names into that row's searchable string: a query for "Verbier" selected
 * the parent region but never showed the word it matched on. The stated
 * reason was the resort data — lists that were "either empty (AT/IT/FR) or
 * long enough that truncating them adds noise". That was true of the data
 * at the time. It isn't now: ``kind`` separates lift-served resorts from
 * touring terrain, ``/api/resorts-by-region/`` filters to the former, and
 * the curated sheet has been through several passes since.
 *
 * So a resort is its own row again, as it was before SNOW-188 — its own
 * name on the primary line, its parent region on the secondary line — and
 * region rows no longer fold resort names in, because the resort row is
 * the better answer to a resort query. Everything else SNOW-188 added is
 * kept: the region-id badge, the L2 name on region rows, and matching on
 * both.
 *
 * Exports (frozen ``self.pwaSearchCore``):
 *
 *   MAX_RESULTS
 *     How many rows the dropdown shows. Capped so it stays usable on a
 *     narrow viewport rather than running off the bottom of the map.
 *   normalise(text)
 *     Lowercase, NFD-decomposed, combining marks stripped — so "Évolène"
 *     matches "evolene" and "Graubünden" matches "graubunden".
 *   buildRegionEntry(props)
 *     The region row, or ``null`` for props with no ``regionID``.
 *   buildResortEntries(props, resorts)
 *     A row per resort in the region, possibly empty.
 *   buildEntries(props, resorts)
 *     Both of the above in one call — what ``map.js`` indexes with.
 *   buildPinnedResortEntries(favourites)
 *     The "Pinned resorts" rows an empty field lists, from the user's
 *     favourites feed. Each carries the resort's ``slug`` as well.
 *   buildPinEntries(favourites, unnamedLabel)
 *     The user's dropped pins as rows (SNOW-1264), listed under "Pinned
 *     places" and matched by name. Each carries the favourite's ``uuid``.
 *   buildSummitEntries(summits, strings, locale)
 *     SAC's summits and huts as rows (SNOW-1294), from /api/ski-summits.json,
 *     listed under "Summits" and matched by name. Each carries the summit's
 *     ``key``, ``lon`` and ``lat``. Ranked under a resort, pin or place,
 *     and over a region (TYPE_RANK).
 *   buildPlaceEntries(places, villageLabel)
 *     Listed places — villages staff added without curating them into a
 *     resort (SNOW-1608) — as rows, from /api/places.json, listed under
 *     "Places" and matched by name or, SNOW-1609, an alternate name. Each carries the place's ``shortId``,
 *     ``lon`` and ``lat``. Ranked under a resort that matches as well, and
 *     over a summit (TYPE_RANK).
 *   runSearch(index, query, maxResults)
 *     The matching rows, ranked and capped.
 *   groupResults(results)
 *     Those rows split by type, in rank order, for the headed dropdown.
 *
 * Every entry, whichever builder made it, has the same shape::
 *
 *   { type, primary, secondary, primaryKey, regionID, searchable }
 *
 * ``regionID`` is always the PARENT region — it is what the row selects on
 * the map and what the badge shows, for a resort row as much as a region
 * one. Picking "Verbier" selects CH-4115, exactly as picking the region
 * would; the row is a better label for that destination, not a different
 * destination.
 */

// @ts-check

(function () {
  'use strict';

  // Capped for the dropdown's sake, not the search's — matching is over a
  // few hundred entries and the cost of a wider cap would be a list the
  // user has to scroll past the map to read.
  var MAX_RESULTS = 8;

  /**
   * Fold ``text`` for accent- and case-insensitive matching.
   *
   * NFD splits an accented character into its base letter plus a
   * combining mark, and the range below strips those marks — so a query
   * typed without accents still matches the name that has them, which is
   * most of what a visitor to an Alpine map will type.
   *
   * Punctuation folds too, so a query need not spell it: full stops and
   * apostrophes drop ("St Anton" finds "St. Anton", "val disere" finds
   * "Val d'Isère"), and a hyphen or slash reads as a space ("saint
   * gervais" finds "Saint-Gervais"). Runs of spaces collapse to one.
   *
   * @param {string} text
   * @returns {string}
   */
  function normalise(text) {
    return String(text == null ? '' : text)
      .toLowerCase()
      .normalize('NFD')
      .replace(/[̀-ͯ]/g, '')
      .replace(/[.'’]/g, '')
      .replace(/[-‐-—/]/g, ' ')
      .replace(/\s+/g, ' ');
  }

  /**
   * Build the search-index row for a region.
   *
   * The secondary line is the parent L2 sub-region name (e.g. "Lower
   * Valais" for CH-4115) — blank for AT/IT, where the fixtures store the
   * prefix as a placeholder and the API boundary suppresses it.
   *
   * Resort names are NOT folded in here. Before SNOW-697 they were, which
   * was the only way a resort query could find anything; now the resort
   * has its own row, folding would return two rows for one query that
   * both select the same region.
   *
   * @param {{regionID?: string, name?: string, subregion_name?: string}} props
   *   A region feature's properties.
   * @returns {{type: string, primary: string, secondary: string,
   *   primaryKey: string, regionID: string, searchable: string} | null}
   *   ``null`` when there is no ``regionID`` — an entry with nothing to
   *   select is worse than absent.
   */
  function buildRegionEntry(props) {
    if (!props || !props.regionID) return null;
    var regionID = props.regionID;
    var name = props.name || regionID;
    var subregionName = props.subregion_name || '';
    return {
      type: 'region',
      primary: name,
      secondary: subregionName,
      primaryKey: normalise(name),
      regionID: regionID,
      searchable: normalise([name, regionID, subregionName].join(' ')),
    };
  }

  /**
   * Build one search-index row per resort in a region.
   *
   * The resort's own name is the primary line and its parent region's name
   * the secondary, so a list of resorts sharing a first word ("Val …")
   * still reads unambiguously. ``regionID`` is the parent's, because that
   * is what the row selects.
   *
   * The parent's name and id go into ``searchable`` but not ``primaryKey``,
   * which puts them in the bottom score band of ``runSearch``: a query for
   * a region lists that region first and its resorts under it, so the box
   * answers "what is in here?" as well as "where is it?" without those
   * resorts ever outranking a row matched on its own name.
   *
   * A resort that shares its region's name ("Zermatt" in "Zermatt") gets
   * its row like any other. SNOW-697 skipped it as a near-duplicate that
   * selected what the region row selects, but since SNOW-1161 a resort
   * row opens the resort (its pin and sheet), not the region, and with
   * the resorts layer gone (SNOW-1504) search is the only way to the
   * resort. The two rows sit under their own headings, so they read as
   * the two places they are.
   *
   * @param {{regionID?: string, name?: string}} props A region feature's
   *   properties — the parent of every resort in ``resorts``.
   * @param {string[]} [resorts] Resort names attached to the region.
   * @returns {SearchEntry[]} Possibly empty: a region with no resorts or
   *   no ``regionID`` yields no rows.
   */
  function buildResortEntries(props, resorts) {
    if (!props || !props.regionID) return [];
    var regionID = props.regionID;
    var regionName = props.name || regionID;
    /** @type {SearchEntry[]} */
    var entries = [];
    (resorts || []).forEach(function (resortName) {
      if (!resortName) return;
      var primaryKey = normalise(resortName);
      entries.push({
        type: 'resort',
        primary: resortName,
        secondary: regionName,
        primaryKey: primaryKey,
        regionID: regionID,
        searchable: normalise([resortName, regionName, regionID].join(' ')),
      });
    });
    return entries;
  }

  /**
   * Build resort rows for the regions the index does not hold yet.
   *
   * The index is built from region features, and only Switzerland's load
   * when the map opens: a country's regions load the first time the map
   * goes there. Without these rows a resort in France, Austria or Italy
   * could not be found until then. They come from the resorts feed, which
   * carries every resort with its region's id and name, so each row reads
   * as the region's own resort rows will once it loads.
   *
   * @param {Array<{properties?: {name?: string, region_id?: string,
   *   region_name?: string}}>} features The resorts feed's features.
   * @param {{has: (regionID: string) => boolean}} indexed The region ids
   *   already indexed, whose resorts already have rows.
   * @returns {Object<string, SearchEntry[]>} Rows by region id, so the
   *   caller can drop a region's rows when the region itself is indexed.
   */
  function buildUnindexedResortEntries(features, indexed) {
    /** @type {Object<string, {name: string, resorts: string[]}>} */
    var byRegion = {};
    (features || []).forEach(function (feature) {
      var props = (feature && feature.properties) || {};
      var regionID = props.region_id;
      if (!regionID || !props.name || indexed.has(regionID)) return;
      if (!byRegion[regionID]) {
        byRegion[regionID] = { name: props.region_name || regionID, resorts: [] };
      }
      byRegion[regionID].resorts.push(props.name);
    });
    /** @type {Object<string, SearchEntry[]>} */
    var rows = {};
    Object.keys(byRegion).forEach(function (regionID) {
      var region = byRegion[regionID];
      rows[regionID] = buildResortEntries({ regionID: regionID, name: region.name }, region.resorts);
    });
    return rows;
  }

  /**
   * One searchable row: a region, or one of its resorts.
   *
   * @typedef {Object} SearchEntry
   * @property {string} type `'region'` or `'resort'`.
   * @property {string} primary The name shown on the row.
   * @property {string} secondary The disambiguating line under it.
   * @property {string} primaryKey `primary`, normalised for matching.
   * @property {string} regionID The EAWS id this row selects.
   * @property {string} searchable Every matchable word, normalised.
   * @property {string} [slug] A pinned resort's slug — the row opens it.
   * @property {string} [uuid] A dropped pin's favourite uuid — the row
   *   flies to it and opens its sheet (SNOW-1264).
   * @property {string} [key] A summit's key — the row takes the map to it
   *   (SNOW-1294).
   * @property {boolean} [hut] Whether a summit row is a hut.
   * @property {number} [lon] A summit's longitude.
   * @property {number} [lat] A summit's latitude.
   * @property {string} [shortId] A place's ``Location.short_id`` — the row
   *   flies to it and opens its sheet (SNOW-1608).
   */

  /**
   * Every row a region contributes: the region itself, then its resorts.
   *
   * The order matters only as a tie-break input — ``runSearch`` ranks —
   * but keeping the region first means an unranked read of the index
   * (a test, a console dump) groups sensibly.
   *
   * @param {{regionID?: string, name?: string, subregion_name?: string}} props
   * @param {string[]} [resorts] Resort names attached to the region.
   * @returns {SearchEntry[]} Empty when ``props`` has no ``regionID``.
   */
  function buildEntries(props, resorts) {
    var region = buildRegionEntry(props);
    if (!region) return [];
    return [region].concat(buildResortEntries(props, resorts));
  }

  /**
   * The rows search lists under "Pinned resorts" before anything is typed.
   *
   * A favourited resort is a ``Favourite`` with a resort, and the user's
   * favourites feed (favourites.geojson) names each one's resort and region
   * — so these rows come from that feed rather than from the index, which
   * holds only the countries loaded so far. The row is the shape a typed
   * resort match has, plus ``slug``: the row opens the resort it names,
   * whatever the user renamed the favourite to.
   *
   * Sorted by name, as the pinned regions are; one row per resort, and a
   * plain dropped pin (no ``resort_slug``) contributes none.
   *
   * @param {Array<{resort_slug?: string|null, resort_name?: string|null,
   *   resort_region_id?: string|null, resort_region_name?: string|null}>}
   *   favourites Properties of the favourites feed's features.
   * @returns {SearchEntry[]} Possibly empty.
   */
  function buildPinnedResortEntries(favourites) {
    /** @type {SearchEntry[]} */
    var entries = [];
    /** @type {Object<string, boolean>} */
    var seen = {};
    (favourites || []).forEach(function (props) {
      if (!props || !props.resort_slug || !props.resort_name) return;
      if (seen[props.resort_slug]) return;
      seen[props.resort_slug] = true;
      var regionID = props.resort_region_id || '';
      var regionName = props.resort_region_name || regionID;
      entries.push({
        type: 'resort',
        primary: props.resort_name,
        secondary: regionName,
        primaryKey: normalise(props.resort_name),
        regionID: regionID,
        searchable: normalise([props.resort_name, regionName, regionID].join(' ')),
        slug: props.resort_slug,
      });
    });
    entries.sort(function (a, b) {
      return a.primary.localeCompare(b.primary);
    });
    return entries;
  }

  /**
   * The user's dropped pins as search rows (SNOW-1264).
   *
   * A favourite is a shortcut to somewhere on the map (Hugo, 28 Oct), so a
   * dropped pin is a searchable place like a resort is. SNOW-1229 declined
   * this because typing could never find a pin; it still cannot find an
   * UNNAMED one, and that is deliberate — a pin's name is the user's own
   * text and Snowdesk does not invent one ("this is UGC — they decide").
   * So an unnamed pin is a row with an empty ``primaryKey`` and
   * ``searchable``: an empty field lists it, under the label the pins
   * panel uses, and ``runSearch`` skips it because there is nothing typed
   * that could mean it.
   *
   * A pin matches on its name only. Its region is shown ("in …") but not
   * matched: typing a region's name is a question about the region, and a
   * list of every pin in it would push the region's own row down.
   *
   * Named pins come first, by name; unnamed ones after them, newest first,
   * since without a name the only thing that tells two apart is when they
   * were saved. A resort favourite contributes none (it is a "Pinned
   * resort"), and neither does a feature with no ``uuid`` — an offline pin
   * not yet saved has nothing to open.
   *
   * @param {Array<{uuid?: string|null, name?: string|null,
   *   created_at?: string|null, resort_slug?: string|null,
   *   region_id?: string|null, region_name?: string|null}>} favourites
   *   Properties of the favourites feed's features.
   * @param {string} unnamedLabel What an unnamed pin's row says.
   * @returns {SearchEntry[]} Possibly empty.
   */
  function buildPinEntries(favourites, unnamedLabel) {
    /** @type {Array<{entry: SearchEntry, createdAt: string}>} */
    var rows = [];
    (favourites || []).forEach(function (props) {
      if (!props || !props.uuid || props.resort_slug) return;
      var name = String(props.name || '').trim();
      var regionID = props.region_id || '';
      rows.push({
        entry: {
          type: 'pin',
          primary: name || unnamedLabel,
          secondary: props.region_name || '',
          primaryKey: normalise(name),
          regionID: regionID,
          searchable: normalise(name),
          uuid: props.uuid,
        },
        createdAt: props.created_at || '',
      });
    });
    rows.sort(function (a, b) {
      var aNamed = a.entry.primaryKey ? 0 : 1;
      var bNamed = b.entry.primaryKey ? 0 : 1;
      if (aNamed !== bNamed) return aNamed - bNamed;
      if (aNamed === 0) return a.entry.primary.localeCompare(b.entry.primary);
      return b.createdAt.localeCompare(a.createdAt);
    });
    return rows.map(function (row) {
      return row.entry;
    });
  }

  /**
   * Fill ``%(name)s`` placeholders, as ``pwaStrings.interpolate`` does —
   * kept here so this module stays a pure function of its arguments.
   *
   * @param {string} template
   * @param {Object<string, string>} values
   * @returns {string}
   */
  function fill(template, values) {
    return String(template || '').replace(/%\((\w+)\)s/g, function (whole, name) {
      return Object.prototype.hasOwnProperty.call(values, name) ? values[name] : whole;
    });
  }

  /**
   * SAC's summits and huts as search rows (SNOW-1294).
   *
   * Hugo, 29 Oct: "Would be good to have summits in the search." They come
   * from the list the Summits layer draws (/api/ski-summits.json), not from
   * Location: a summit is somewhere to go, not somewhere Snowdesk fetches a
   * forecast for. The primary line is the name; the secondary says what it
   * is, how high, and how many SAC tours go there — "Summit · 3,159 m ·
   * 4 SAC tours", or "Hut · …". A row matches on its name only.
   *
   * ``regionID`` is empty: a summit is not a bulletin region and selects
   * none. The row carries what opening it needs instead — its key and its
   * place.
   *
   * @param {Array<{key?: string, name?: string, altitude_m?: ?number,
   *   kind?: string, lon?: number, lat?: number, tours?: number}>} summits
   *   The feed's rows.
   * @param {{summit: string, hut: string, altitude: string,
   *   'tours-one': string, 'tours-other': string}} strings The words, each
   *   from the surface's strings template; ``altitude`` carries
   *   ``%(value)s`` and ``tours-other`` ``%(count)s``.
   * @param {string} [locale] For the thousands separator ("3,159").
   * @returns {SearchEntry[]} Possibly empty; a row with no key, name or
   *   place is dropped.
   */
  function buildSummitEntries(summits, strings, locale) {
    /** @type {SearchEntry[]} */
    var entries = [];
    var words = strings || /** @type {any} */ ({});
    (summits || []).forEach(function (row) {
      if (!row || !row.key || !row.name) return;
      if (typeof row.lon !== 'number' || typeof row.lat !== 'number') return;
      var hut = row.kind === 'hut';
      var parts = [hut ? words.hut : words.summit];
      if (typeof row.altitude_m === 'number') {
        parts.push(fill(words.altitude, { value: row.altitude_m.toLocaleString(locale || 'en') }));
      }
      var tours = typeof row.tours === 'number' ? row.tours : 0;
      if (tours > 0) {
        parts.push(tours === 1
          ? fill(words['tours-one'], { count: '1' })
          : fill(words['tours-other'], { count: tours.toLocaleString(locale || 'en') }));
      }
      var primaryKey = normalise(row.name);
      entries.push({
        type: 'summit',
        primary: row.name,
        secondary: parts.filter(Boolean).join(' · '),
        primaryKey: primaryKey,
        regionID: '',
        searchable: primaryKey,
        key: row.key,
        hut: hut,
        lon: row.lon,
        lat: row.lat,
      });
    });
    return entries;
  }

  /**
   * Listed places as search rows (SNOW-1608).
   *
   * A place is a named village staff listed without curating it into a
   * resort: somewhere search finds and the map flies to, read from
   * /api/places.json. The primary line is its name and the secondary its
   * kind ("Village"); map.js adds the region it lies in, which it names
   * from the regions it holds. A row matches on its name only, as a
   * summit's does: typing a region's name is a question about the region.
   *
   * ``regionID`` is the region the place lies in (empty outside every
   * region): it is what the row's region line names, not what it selects —
   * a pick goes to the place, as a pin row does.
   *
   * SNOW-1609: a place's other names (``alt`` — "Sankt Anton am Arlberg"
   * for St. Anton) go into ``searchable`` only. They find the row, but the
   * row still reads and ranks by its name: ``primary`` and ``primaryKey``
   * stay the name, so a name match outranks an alternate-name match.
   *
   * @param {Array<{short_id?: string, name?: string, lat?: number,
   *   lon?: number, region_id?: string, region_name?: string,
   *   alt?: string[]}>} places
   *   The feed's rows.
   * @param {string} villageLabel The kind word, from the strings template.
   * @returns {SearchEntry[]} Possibly empty; a row with no id, name or
   *   point is dropped.
   */
  function buildPlaceEntries(places, villageLabel) {
    /** @type {SearchEntry[]} */
    var entries = [];
    (places || []).forEach(function (row) {
      if (!row || !row.short_id || !row.name) return;
      if (typeof row.lon !== 'number' || typeof row.lat !== 'number') return;
      var primaryKey = normalise(row.name);
      var alternates = Array.isArray(row.alt)
        ? row.alt.filter(function (name) { return typeof name === 'string' && name; })
        : [];
      entries.push({
        type: 'place',
        primary: row.name,
        secondary: villageLabel || '',
        primaryKey: primaryKey,
        regionID: row.region_id || '',
        searchable: normalise([row.name].concat(alternates).join(' ')),
        shortId: row.short_id,
        lon: row.lon,
        lat: row.lat,
      });
    });
    return entries;
  }

  /**
   * Where a row's kind falls among rows matched on their own name: lower
   * first. Hugo, 3 Dec 2026: "Resorts should be at the top. Regions are
   * very much secondary." Nobody searches for a bulletin region by name,
   * and the non-Swiss ones ("Alpi dello Stubai meridionali") mean nothing
   * to a reader, so "Mer" opens on Méribel, not on Mercantour and four
   * Italian regions that contain "meridionale".
   *
   * So a resort leads, then the reader's own dropped pins, then a listed
   * place (SNOW-1608; a resort of the same name still leads it), then a
   * summit (SNOW-1294), and a region last. The kind outranks how well the
   * name matched: a resort whose name merely contains what you typed sits
   * over a region whose name starts with it. It does not outrank a row
   * matched only on a field you cannot see (``NAME_MATCH``): "Vanoise"
   * still opens on the region named Vanoise, then the resorts in it.
   *
   * @type {Object<string, number>}
   */
  var TYPE_RANK = { resort: 0, pin: 1, place: 2, summit: 3, region: 4 };

  /**
   * The worst ``matchScore`` that is still a match on the row's own name.
   * Rows scoring above it matched on something not drawn on the row (its
   * region id, its L2, its parent's name) and rank under every name match,
   * whatever their kind.
   *
   * @type {number}
   */
  var NAME_MATCH = 1;

  /**
   * A row's ``TYPE_RANK``, with an unknown kind ranked as a resort.
   *
   * @param {SearchEntry} entry
   * @returns {number}
   */
  function typeRank(entry) {
    return TYPE_RANK[entry.type] || 0;
  }

  /**
   * How well ``entry`` answers ``q``: lower is better, -1 is no match.
   *
   * Three bands, and the gaps between them are what the ranking is for:
   * a row whose own name starts with what you typed beats one that merely
   * contains it, which beats one that matched on something you cannot see
   * in the row at all (its region id, its L2, its parent's name).
   *
   * @param {{primaryKey: string, searchable: string}} entry
   * @param {string} q Already normalised and trimmed.
   * @returns {number} 0, 1, 2, or -1 for no match.
   */
  function matchScore(entry, q) {
    var idx = entry.primaryKey.indexOf(q);
    if (idx === 0) return 0;
    if (idx > 0) return 1;
    return entry.searchable.indexOf(q) !== -1 ? 2 : -1;
  }

  /**
   * The entries matching ``query``, ranked and capped.
   *
   * SNOW-188 sorted by EAWS region id, on the reasoning that relevance
   * ranking "would reshuffle the list as the user types, which is worse
   * for a list they are aiming at with a keyboard". With one row per
   * region that held. It does not survive resort rows (SNOW-697): there
   * are ~140 of them against ~75 regions, they sort under their parent's
   * id rather than their own name, and ``MAX_RESULTS`` is 8 — so an exact
   * match on a resort name could sit below eight unrelated regions and
   * never render at all. A list that cannot show you what you typed is
   * worse than one that reorders.
   *
   * The keyboard concern is answered rather than dismissed: ranking is a
   * pure function of the query, ties break deterministically (name, then
   * region id), and each extra character only narrows the set — so the
   * best match stays pinned at the top instead of drifting down it.
   *
   * @param {SearchEntry[]} index
   * @param {string} query Raw user input; normalised here.
   * @param {number} [maxResults] Defaults to ``MAX_RESULTS``.
   * @returns {SearchEntry[]} Empty for a blank query — an empty box must
   *   not read as "no matches".
   */
  function runSearch(index, query, maxResults) {
    var q = normalise(query).trim();
    if (!q) return [];
    var cap = typeof maxResults === 'number' ? maxResults : MAX_RESULTS;
    /** @type {Array<{item: SearchEntry, score: number}>} */
    var scored = [];
    (index || []).forEach(function (item) {
      if (!item || !item.searchable || !item.primaryKey) return;
      var score = matchScore(item, q);
      if (score === -1) return;
      scored.push({ item: item, score: score });
    });
    scored.sort(function (a, b) {
      return (
        Number(a.score > NAME_MATCH) - Number(b.score > NAME_MATCH) ||
        // Among name matches the kind comes first; among the rest, the
        // score's own order already says the row the query named leads.
        (a.score <= NAME_MATCH ? typeRank(a.item) - typeRank(b.item) : 0) ||
        a.score - b.score ||
        a.item.primary.localeCompare(b.item.primary) ||
        a.item.regionID.localeCompare(b.item.regionID) ||
        String(a.item.uuid || '').localeCompare(String(b.item.uuid || '')) ||
        String(a.item.key || '').localeCompare(String(b.item.key || '')) ||
        String(a.item.shortId || '').localeCompare(String(b.item.shortId || ''))
      );
    });
    return scored.slice(0, cap).map(function (scoredItem) {
      return scoredItem.item;
    });
  }

  /**
   * Split ranked rows into a group per row type, for the dropdown's two
   * headed sections (SNOW-1173).
   *
   * Resort and region rows read the same at a glance, and a resort is not a
   * bulletin region, so the dropdown lists them apart under "Resorts" and
   * "Regions". The groups keep ``runSearch``'s ranking twice over: rows keep
   * their order inside a group, and the groups come in the order their first
   * rows do — so whichever kind holds the best match leads ("verb" opens on
   * Verbier, "bagn" on the Bagnes regions), and the keyboard's top row is
   * still the best match.
   *
   * @param {SearchEntry[]} results Ranked rows, as ``runSearch`` returns.
   * @returns {Array<{type: string, items: SearchEntry[]}>} One entry per
   *   type present, none for an absent one.
   */
  function groupResults(results) {
    /** @type {Array<{type: string, items: SearchEntry[]}>} */
    var groups = [];
    (results || []).forEach(function (item) {
      var group = groups.find(function (g) {
        return g.type === item.type;
      });
      if (!group) {
        group = { type: item.type, items: [] };
        groups.push(group);
      }
      group.items.push(item);
    });
    return groups;
  }

  self.pwaSearchCore = Object.freeze({
    groupResults: groupResults,
    MAX_RESULTS: MAX_RESULTS,
    normalise: normalise,
    buildRegionEntry: buildRegionEntry,
    buildResortEntries: buildResortEntries,
    buildUnindexedResortEntries: buildUnindexedResortEntries,
    buildEntries: buildEntries,
    buildPinnedResortEntries: buildPinnedResortEntries,
    buildPinEntries: buildPinEntries,
    buildSummitEntries: buildSummitEntries,
    buildPlaceEntries: buildPlaceEntries,
    runSearch: runSearch,
  });
})();
