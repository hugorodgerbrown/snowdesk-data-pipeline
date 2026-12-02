/*
 * static/js/basemap_manage_core.js — pure helpers behind the
 * "Manage downloads" sheet (SNOW-588).
 *
 * The sheet answers two questions the map could not: *what have I stored
 * offline on this device*, and *what is it costing me*. This module holds
 * every part of that answer which is arithmetic or ordering rather than
 * DOM — the same split ``basemap_download_core.js`` uses, and for the same
 * reason: ``static/js/map.js`` is one file of IIFEs with no module
 * boundary and is not unit-tested, so logic that matters has to live
 * somewhere a test can reach it. ``static/js/map_downloads_manager.js`` is
 * the DOM half and does nothing this module could do instead.
 *
 * It works on areas as ``static/js/map.js``'s ``basemapDownloadedAreas()``
 * hands them over — ``{id, name?, bytes, savedAt}``, keyed by the id that
 * also names the area's Cache Storage bucket. ``name`` is always present
 * except for an orphaned bucket with no record at all (SNOW-612) —
 * SNOW-635 review: an unrenamed custom area's numbered default is filled
 * in there too, so this module never has to special-case it.
 *
 * That normalising step is SNOW-586's, and this surface consumes it rather
 * than reading storage itself, because a download is recorded in **two**
 * places: ``basemap.regions`` (an array, one entry per downloaded region,
 * keyed by ``region_id``) and (SNOW-635) ``basemap.customAreas`` (an
 * array too now — any number of user-framed areas, not just one). Neither
 * key is the bucket id — that is ``areaIdForRegion(region_id)`` or the
 * custom area's own minted id (``generateCustomAreaId`` /
 * ``isCustomAreaId``) — so a second reader here would have to re-derive
 * the mapping and would be free to drift from the eviction path that
 * already owns it.
 *
 * Sizes are the STORED byte figure, never a live measurement. An area is
 * thousands of cache entries, so summing them at render time would mean a
 * ``cache.match()`` per entry every time the sheet opens. SNOW-586 already
 * has to keep the standing total for ``planEviction``, so the number
 * exists and this surface consumes it rather than deriving a second,
 * subtly different one.
 *
 * Exports (frozen ``self.pwaBasemapManageCore``):
 *
 *   BUDGET_CHOICES_MB
 *     The offerable budgets, in megabytes. A fixed set of presets rather
 *     than a free-entry field or a slider: SNOW-586 settled that a budget
 *     should be "predictable and explainable", and four named sizes are
 *     legible in a way "you have chosen 743 MB" is not.
 *   MIN_BUDGET_MB
 *     The smallest offerable budget, pinned to
 *     ``basemap_download_core.js``'s ``DOWNLOAD_CEILING_MB`` — a standing
 *     budget below the per-run ceiling would make some individual
 *     downloads structurally impossible to keep, which is exactly the
 *     "two limits that do not talk to each other" bug SNOW-586 exists to
 *     fix. Re-declared rather than imported: these are two separate
 *     page-scope IIFEs with no module system between them, so the
 *     round-trip assertion in tests/js/test_basemap_manage_core.js is what
 *     keeps the two honest.
 *   megabytesToBytes(mb) / formatMegabytes(bytes)
 *     The MB ↔ byte conversion and its display form. "MB" here means
 *     1024×1024, matching ``basemap_download_core.js``'s ``buildBlob`` and
 *     ``apps/regions/services/basemap_tiles.py`` — every size the user has
 *     ever been shown for a download is computed that way, so a manage
 *     surface using decimal megabytes would report a different number for
 *     the same download.
 *   clampBudgetMb(mb)
 *     The nearest offerable budget to ``mb``, for reading a stored (or
 *     absent, or corrupt) ``basemap.budgetMb`` back.
 *   budgetSummary(areas, budgetBytes)
 *     Standing usage against the budget — the sheet's running total.
 *   manageRows(areas, options)
 *     The ordered, labelled row model the sheet renders. SNOW-635: every
 *     row's ``label`` is ``area.name || id`` uniformly — an unrenamed
 *     custom area's numbered "Custom area N" default is filled into
 *     ``name`` upstream, by ``map.js``'s ``basemapDownloadedAreas()``
 *     (which has the translation catalogue this module does not), not
 *     built here.
 *   groupRowsByPresence(rows)
 *     SNOW-832: manageRows' own rows grouped by the BASEMAP each was
 *     downloaded under, in the picker's own order — the sheet's group
 *     headings — without re-sorting any group. Replaces SNOW-645's
 *     groupRowsByKind; a row's kind moved down into its own meta line.
 *   reconcileAreas(recorded, storedAreaIds, bytesById, accountAreas)
 *     The recorded areas unioned with the pinned buckets actually on
 *     disk, so a download that failed partway is visible rather than
 *     stranded (SNOW-612), and (SNOW-749) with the areas on the user's
 *     ACCOUNT, so an area downloaded on another device — or evicted here
 *     to make room — is listed as a one-tap re-download rather than
 *     vanishing. Every entry carries ``onDevice`` and ``synced``; with no
 *     account list the output is what it always was.
 *   budgetSegments(areas)
 *     SNOW-645 review: the budget bar's segments, one per basemap
 *     actually stored (grouped and summed, not one per area), largest
 *     first with the keyless group always last.
 */

(function () {
  'use strict';

  var BYTES_PER_MB = 1024 * 1024;

  // Mirrors basemap_download_core.js's DOWNLOAD_CEILING_MB. See the module
  // header for why this is a re-declaration rather than a read of that
  // module, and which test holds the two together.
  var MIN_BUDGET_MB = 200;

  // The offerable budgets. MIN_BUDGET_MB is the floor by construction (a
  // budget under the per-run ceiling could never hold a maximal download);
  // 500 is SNOW-586's default and the middle option rather than the
  // smallest, so the control reads as a dial with room in both directions
  // rather than a ladder the user starts at the bottom of.
  var BUDGET_CHOICES_MB = Object.freeze([MIN_BUDGET_MB, 500, 1000, 2000]);

  // SNOW-586's default, and the value clampBudgetMb falls back to when it
  // is handed something that is not a number at all.
  var DEFAULT_BUDGET_MB = 500;

  /**
   * ``mb`` megabytes as a byte count.
   *
   * @param {number} mb
   * @returns {number} ``0`` for anything non-finite or negative — a
   *   corrupt stored budget must never produce a NaN the caller then
   *   compares against, which would make every comparison false and read
   *   as "always under budget".
   */
  function megabytesToBytes(mb) {
    var n = Number(mb);
    if (!Number.isFinite(n) || n < 0) return 0;
    return n * BYTES_PER_MB;
  }

  /**
   * ``bytes`` as a display string in megabytes.
   *
   * One decimal place below 100 MB and none at or above it: the decimal
   * is what distinguishes two small downloads from each other, and is
   * noise on a figure in the hundreds. Rounds to nearest rather than up —
   * ``buildBlob`` rounds a download's ESTIMATE up (an estimate that
   * under-reads is the harmful direction), but this reports a size already
   * on disk, where nearest is simply the truthful answer.
   *
   * Sub-megabyte sizes report as ``< 0.1 MB`` rather than ``0.0 MB``, so a
   * real download never renders as costing nothing.
   *
   * @param {number} bytes
   * @returns {string}
   */
  function formatMegabytes(bytes) {
    var n = Number(bytes);
    if (!Number.isFinite(n) || n <= 0) return '0 MB';
    var mb = n / BYTES_PER_MB;
    if (mb < 0.1) return '< 0.1 MB';
    if (mb < 100) return mb.toFixed(1) + ' MB';
    return String(Math.round(mb)) + ' MB';
  }

  /**
   * The offerable budget nearest to ``mb``.
   *
   * Snapping to a choice rather than clamping to a range is what lets the
   * stored ``basemap.budgetMb`` row be read straight into a ``<select>``
   * without a "no option matches" state: an absent row, a hand-edited one,
   * or one written by a future build offering different presets all
   * resolve to something the control can actually show. Ties go to the
   * larger choice — rounding a user's budget DOWN without being asked is
   * the direction that silently evicts their downloads.
   *
   * ``null`` and ``''`` are rejected BEFORE the numeric coercion, not
   * left to it. ``Number(null)`` and ``Number('')`` are both ``0``, which
   * is perfectly finite and would snap to the SMALLEST offered budget —
   * so an unset or blanked-out row would hand the user the minimum
   * instead of the default, shrinking their budget by the same unasked
   * step the tie-break rule above exists to prevent.
   *
   * @param {number} mb
   * @returns {number} One of ``BUDGET_CHOICES_MB``.
   */
  function clampBudgetMb(mb) {
    if (mb === null || mb === undefined || mb === '') return DEFAULT_BUDGET_MB;
    var n = Number(mb);
    if (!Number.isFinite(n)) return DEFAULT_BUDGET_MB;
    var best = BUDGET_CHOICES_MB[0];
    var bestDistance = Math.abs(n - best);
    for (var i = 1; i < BUDGET_CHOICES_MB.length; i += 1) {
      var choice = BUDGET_CHOICES_MB[i];
      var distance = Math.abs(n - choice);
      if (distance <= bestDistance) {
        best = choice;
        bestDistance = distance;
      }
    }
    return best;
  }

  /**
   * Standing usage across every stored area, against the budget.
   *
   * @param {Array<{bytes?: number}>} areas The ``basemap.areas`` record.
   *   Best-effort: a malformed entry counts as ``0`` rather than poisoning
   *   the total with ``NaN``.
   * @param {number} budgetBytes
   * @returns {{usedBytes: number, budgetBytes: number, freeBytes: number,
   *   pct: number, overBudget: boolean, count: number}} ``pct`` is clamped
   *   to 0–100 so it can drive a bar's width directly; ``overBudget``
   *   carries the un-clamped truth, since a total above budget must still
   *   be sayable once the bar has run out of room to say it. ``freeBytes``
   *   floors at 0 for the same reason.
   */
  function budgetSummary(areas, budgetBytes) {
    var list = Array.isArray(areas) ? areas : [];
    var budget = Number(budgetBytes);
    if (!Number.isFinite(budget) || budget < 0) budget = 0;

    var used = 0;
    for (var i = 0; i < list.length; i += 1) {
      var bytes = Number(list[i] && list[i].bytes);
      if (Number.isFinite(bytes) && bytes > 0) used += bytes;
    }

    var pct = budget > 0 ? (used / budget) * 100 : 0;
    return {
      usedBytes: used,
      budgetBytes: budget,
      freeBytes: Math.max(0, budget - used),
      pct: Math.max(0, Math.min(100, pct)),
      overBudget: used > budget,
      count: list.length,
    };
  }

  /**
   * The ordered, labelled rows the sheet renders.
   *
   * Ordered **regions first, then custom areas, alphabetically within
   * each** (SNOW-832), tie-broken by ``id`` so a set of identically-named
   * areas renders in a stable order across re-opens.
   *
   * It was largest-first through SNOW-831, on the reasoning that the
   * surface exists so a user can decide what to remove and the download
   * worth removing is the big one. Hugo's handoff settles it the other
   * way, and the reason is that the sheet stopped being a list: it is
   * grouped by basemap now, so a row is FOUND before it is judged, and a
   * list a reader has to scan for a name cannot be ordered by a number.
   * The sizes are still on every row, and ``budgetSegments()`` re-sorts by
   * bytes itself for the bar, so nothing that reads by size lost its
   * ordering — only the list did.
   *
   * @param {Array<{id: string, name?: string, bytes?: number,
   *   savedAt?: string, basemapKey?: string|null}>} areas Areas as
   *   ``map.js``'s ``basemapDownloadedAreas()`` normalises them — the union
   *   of the ``basemap.regions`` array and (SNOW-635) the
   *   ``basemap.customAreas`` array, each already keyed by the id that
   *   names its Cache Storage bucket. ``name`` is always populated for a
   *   non-orphaned area — a region's is stored by the download itself; an
   *   unrenamed custom area's default "Custom area N" is filled in by
   *   ``basemapDownloadedAreas()`` itself (SNOW-635 review — see that
   *   function's own comment for why the defaulting lives there and not
   *   here or in the DOM layer). Only ``reconcileAreas``' orphan entries
   *   (SNOW-612 — a bucket with no record at all) ever leave it unset.
   *   ``basemapKey`` (SNOW-645) is null on a record written before this
   *   ticket shipped, and always null on an orphan — both read as an
   *   unknown basemap, never a wrong one. ``onDevice`` / ``synced`` /
   *   ``bbox`` / ``regionId`` (SNOW-749) come from ``reconcileAreas``;
   *   an area list built without it reads as on-device and unsynced,
   *   which is what every such list was before that ticket.
   * @param {{isCustomAreaId?: function(string): boolean}} [options]
   *   ``isCustomAreaId`` is ``pwaBasemapDownloadCore.isCustomAreaId`` — an
   *   area whose id it accepts is a user-framed download rather than a
   *   region. A predicate rather than a single id (SNOW-586's
   *   ``customAreaId`` string) because SNOW-635 gives every custom area
   *   its OWN id (``generateCustomAreaId``); asking the core rather than
   *   comparing against one fixed value keeps that id family private to
   *   the module that mints it, the same way the ``region-<id>`` format
   *   is never parsed out elsewhere either. There is no ``customLabel``
   *   option any more (SNOW-635 review) — a custom area's label comes
   *   from ``area.name`` like every other row's does, so this module no
   *   longer needs a caller-supplied fallback string for it.
   * @returns {Array<{id: string, kind: string, deletable: boolean,
   *   orphaned: boolean, label: string, renameable: boolean,
   *   bytes: number, savedAt: string, size: string, basemapKey: string,
   *   onDevice: boolean, synced: boolean, redownloadable: boolean,
   *   bbox: number[]|null, regionId: string, deps: string[],
   *   z: Object|null, band: number[]|null, contentIncomplete: boolean,
   *   contentAt: string, terrain: boolean, storedName: string,
   *   completable: boolean}>}
   *   12 Nov 2026: ``completable`` marks an orphaned REGION bucket, which
   *   "Retry" can finish; ``options.regionIdForArea`` gives
   *   it its region id and ``options.orphanLabel({id, custom, regionId})``
   *   names any orphan, in place of the raw bucket id.
   *   SNOW-1139: ``contentAt`` is when the area's bulletins were fetched,
   *   '' when never (and always '' for an orphan or account-only row).
   *   SNOW-1072: ``terrain`` is whether the area includes terrain data.
   *   SNOW-1136: ``storedName`` is the name as stored, '' when never
   *   renamed — unlike ``label``, which is always something to show.
   *   SNOW-936: ``deletable``, ``deps``, ``z`` and ``band`` were emitted
   *   here for tickets' worth of releases without being named above. This
   *   file is not ``@ts-check``'d, so this block is the ONLY contract a
   *   caller has and nothing was checking it against the object literal a
   *   screen below. The three data fields are not incidental —
   *   ``deps`` (SNOW-844) and ``z``/``band`` (SNOW-692) are what the sheet
   *   judges render-completeness and slope coverage from, so a caller
   *   reading only this would not know they were available to read.
   *   SNOW-932: ``contentIncomplete`` says the area's BULLETINS are
   *   behind, not that its map is broken — the two are independent halves,
   *   and the sheet must not dim a row for it (the area IS available
   *   offline). SNOW-749:
   *   ``onDevice`` and ``synced`` are the
   *   two independent facts a row now carries, and the four combinations
   *   are all reachable — on both, on the device only (a download made
   *   before the account gate, or one whose sync has not drained yet),
   *   on the account only (another device's, or one evicted here), and
   *   neither (an orphaned bucket on a signed-out device).
   *   ``redownloadable`` is the account-only row's own affordance: the
   *   sheet offers "Download here" instead of a size, and it is false
   *   unless the row carries enough to act on — a region id, or a bbox.
   */
  function manageRows(areas, options) {
    var list = Array.isArray(areas) ? areas : [];
    var opts = options || {};
    var rows = [];

    for (var i = 0; i < list.length; i += 1) {
      var area = list[i];
      // No id means nothing could name its bucket, so nothing could
      // delete it — a row that cannot be acted on is worse than absent.
      if (!area || !area.id) continue;

      var id = String(area.id);
      var isCustom = typeof opts.isCustomAreaId === 'function' && opts.isCustomAreaId(id);
      // SNOW-856 / SNOW-863 / SNOW-867: the shared z0-7 overview map is
      // not a row on this panel, and not in its budget either.
      //
      // This took two wrong turns before it settled, and both are worth
      // stating so the third does not repeat them. It was a row beside the
      // user's own areas, which made it look like one of them and then
      // denied it the one control they all have. It was briefly a neutral
      // "system files" segment on the budget bar, which was closer but
      // still charged the user's allowance for it.
      //
      // What it is: the app's own map data. Fetched once per basemap when
      // that basemap is first SHOWN (`warmBaseLayerWideBand`), shared by
      // every area, never chosen, never removable on its own — every area
      // reads it once the camera passes their z10 floor. So it is not a
      // download, and this panel — which is the user's downloads and the
      // budget they set for them — is the wrong place to account for it.
      // Account settings' "Reset local data" summary is the right one:
      // that row is where the app's own storage is stated and cleared.
      var isBase = typeof opts.isBaseLayerAreaId === 'function' && opts.isBaseLayerAreaId(id);
      if (isBase) continue;
      // SNOW-749: default true, so an area list built before this ticket
      // (or by a caller that does not reconcile) reads as on-device —
      // which is what it was.
      var onDevice = area.onDevice !== false;
      // SNOW-635: a region's name is its real name; a custom area's own
      // name (stored or defaulted — see this function's own docstring) is
      // still something the user can override — REGIONS are never
      // renameable, and neither is an ORPHANED custom bucket (SNOW-612):
      // there is no record entry left to write a name onto, only a bare
      // bucket id.
      //
      // SNOW-749: nor is an ACCOUNT-ONLY row. The rename this flag gates
      // is the local one (`renameCustomArea` writes to
      // `basemap.customAreas`), and there is no local record to write to
      // for an area this device has never downloaded — the editor would
      // accept a name and drop it. Renaming it where it does exist is a
      // download away.
      var renameable = isCustom && !area.orphaned && onDevice;

      // Uniform for every row now: the record's own name (always present
      // except for an orphan — see the docstring) falls back to the id,
      // the only identifier left for something with no name at all.
      //
      // SNOW-1133: an ACCOUNT-ONLY area with no name — a custom area that
      // was never renamed, whose "Custom area N" default exists only on
      // the device that made it — asks the caller instead, so the row
      // never reads as a raw `custom-<uuid>`.
      var unnamed =
        !area.name && !onDevice && typeof opts.unnamedLabel === 'function'
          ? opts.unnamedLabel(area)
          : '';
      // 12 Nov 2026 (Hugo): an ORPHAN is named too. A download that fails
      // leaves its bucket and no record, and the row used to read as the
      // bucket id ("region-CH-4115"). A region's id still says which
      // region it was, so the caller names it from that; a custom area's
      // says nothing, and the caller gives it its kind. The raw id is left
      // only for a caller that names neither.
      var orphanRegionId =
        area.orphaned && !isCustom && typeof opts.regionIdForArea === 'function'
          ? opts.regionIdForArea(id) || ''
          : '';
      var orphanLabel =
        area.orphaned && !area.name && typeof opts.orphanLabel === 'function'
          ? opts.orphanLabel({ id: id, custom: isCustom, regionId: orphanRegionId })
          : '';
      var label = area.name || unnamed || orphanLabel || id;

      var bytes = Number(area.bytes);
      if (!Number.isFinite(bytes) || bytes < 0) bytes = 0;

      rows.push({
        id: id,
        // SNOW-612: an orphaned bucket is still a region or a custom
        // area — `orphaned` says the record is missing, not that it is a
        // third kind of thing, so the sheet can label it without the
        // caller having to re-derive which it was.
        // SNOW-XXX: the design names the kind in words on every row —
        // "Region · Swisstopo (CH) · 13.6 MB" — and a drop zone is its own
        // kind, not a custom area with a particular name. The record says
        // so (`type`), and an older record that predates the field falls
        // back to the shape it was: a custom id is a custom area.
        kind: isCustom ? (area.type === 'dropzone' ? 'dropzone' : 'custom') : 'region',
        // Every row here is a download the user made and can remove. The
        // flag stays because each renderer reads it, and because the next
        // row type that cannot be removed should have somewhere to say so.
        deletable: true,
        orphaned: !!area.orphaned,
        label: String(label),
        renameable: renameable,
        bytes: bytes,
        savedAt: area.savedAt || '',
        size: formatMegabytes(bytes),
        // SNOW-645: absent on a record written before this ticket shipped,
        // or on an orphan (no record at all) — both read as '', never a
        // wrong basemap, so map_downloads_manager.js's buildRow removes
        // the swatch+name line rather than showing an unknown one.
        basemapKey: area.basemapKey || '',
        // SNOW-749: the two facts the sheet paints four row states from.
        // `synced` says the account knows about this area, which is NOT
        // the same as it being available offline — the sheet must never
        // let it green a sync dot.
        onDevice: onDevice,
        synced: !!area.synced,
        // Only an account-only row is offered a download; one already on
        // the device has nothing to fetch. A region needs its id, a
        // custom area its box — without either there is nothing to hand
        // the download control, so the affordance is withheld rather than
        // rendered dead.
        redownloadable:
          !onDevice && (isCustom ? Array.isArray(area.bbox) : !!area.regionId),
        bbox: Array.isArray(area.bbox) ? area.bbox : null,
        regionId: area.regionId || orphanRegionId,
        // 12 Nov 2026: a region a failed run left behind can be completed
        // — "Retry" runs the region's download again, which
        // keeps the tiles already saved. A custom area's orphan cannot: its
        // box was never recorded.
        completable: !!orphanRegionId,
        // SNOW-844: the render dependencies this area recorded, carried
        // onto the row so the sheet can ask whether they are on disk. The
        // check itself is not here — it needs Cache Storage, which this
        // module deliberately never touches.
        deps: Array.isArray(area.deps) ? area.deps : [],
        // SNOW-1478: every map the area holds, when its download wrote the
        // list; null for a record before it, which reads as one map.
        basemaps: Array.isArray(area.basemaps) ? area.basemaps : null,
        // SNOW-692: the ground the area covers, carried for the same
        // reason and checked by the same surface — but DERIVED rather than
        // recorded, because a region's ~273 slope tiles would be 27.4 KB
        // of record holding nothing that cannot be recomputed from this.
        // A region carries the run's own `z` row spans; a custom area
        // carries `bbox` (above) plus the `band` fetched over it.
        z: area.z || null,
        band: Array.isArray(area.band) ? area.band : null,
        // SNOW-932: whether this area's CONTENT half fell short — its
        // bulletins and weather, not its tiles. Unlike `incomplete`
        // (SNOW-844), which the sheet derives from Cache Storage, this is
        // a STORED fact: no cache read can tell a bulletin absent because
        // the boundary contains none from one absent because the fetch
        // fell over, so the run records it and this carries it through.
        //
        // Suppressed for an ORPHAN and for an ACCOUNT-ONLY row. Neither
        // has anything on this device that could be short — an orphan is a
        // bucket with no record behind it to have been written, and an
        // account-only row was never downloaded here at all — and both
        // would otherwise be offered a Refresh with nothing to refresh.
        contentIncomplete: !area.orphaned && onDevice && !!area.contentIncomplete,
        // SNOW-1139: when this area's bulletins were fetched — the sheet
        // dates a row whose content is from an earlier day. Suppressed
        // for an orphan and an account-only row on the same grounds as
        // `contentIncomplete`: neither holds content on this device.
        contentAt: !area.orphaned && onDevice && area.contentAt ? String(area.contentAt) : '',
        // SNOW-1072: whether the area includes terrain data. Carried for
        // two readers: the completeness check, which judges an opted-in
        // row on its class tiles too, and "Download here", which repeats
        // the account row's choice on this device.
        terrain: !!area.terrain,
        // SNOW-1136: the name as STORED — '' for an area never renamed,
        // whose `label` is a localised default. Read by "Download here",
        // which restores an account-only area under its stored name.
        storedName: typeof area.storedName === 'string' ? area.storedName : '',
      });
    }

    // SNOW-832: kind, then name. See this function's own docstring for why
    // the size axis stopped being the ordering one.
    //
    // SNOW-856 puts `base` FIRST rather than folding it in alphabetically:
    // it is the ground every other row in its group sits on, and a shared
    // foundation listed between two of the things that depend on it reads
    // as a peer of theirs. A group has at most one.
    // SNOW-1133: every kind `rows.push` above can produce has a rank. A
    // drop zone had none, so the subtraction was NaN, which `sort` reads
    // as "equal" for one pair and not another — the order then depended
    // on the order the areas were read in. Unknown kinds sort last.
    var KIND_ORDER = { base: 0, region: 1, custom: 2, dropzone: 3 };
    function kindRank(kind) {
      return Object.prototype.hasOwnProperty.call(KIND_ORDER, kind) ? KIND_ORDER[kind] : 99;
    }
    rows.sort(function (a, b) {
      if (a.kind !== b.kind) return kindRank(a.kind) - kindRank(b.kind);
      var byLabel = a.label.localeCompare(b.label);
      if (byLabel !== 0) return byLabel;
      return a.id.localeCompare(b.id);
    });

    return rows;
  }

  /**
   * Split the rows into the two groups the panel lists (SNOW-XXX).
   *
   * By PRESENCE — is this area on this device — where SNOW-832 grouped by
   * basemap with a coloured heading and a per-basemap total.
   *
   * The basemap has not stopped mattering; it moved. It is a dot on each
   * row and a word in its subtitle, which scales as areas accumulate in a
   * way headings do not: a user with eight areas across three basemaps had
   * three headings, three totals and three rules between them and their
   * list. What they are scanning for is "what have I got here", and the
   * one split that changes what a row can DO is whether it is here at all
   * — an account-only row can be downloaded, an on-device row can be
   * removed, and never both.
   *
   * An empty group is omitted rather than rendered with a heading and
   * nothing under it.
   *
   * @param {Array<{onDevice?: boolean}>} rows As ``manageRows`` returns
   *   them, in its own order — preserved within each group.
   * @returns {Array<{key: string, rows: Array<Object>}>} ``device`` first,
   *   then ``account``; either may be absent.
   */
  function groupRowsByPresence(rows) {
    var list = Array.isArray(rows) ? rows : [];
    var device = [];
    var account = [];
    for (var i = 0; i < list.length; i += 1) {
      var row = list[i];
      if (!row) continue;
      if (row.onDevice === false) account.push(row);
      else device.push(row);
    }
    var groups = [];
    if (device.length) groups.push({ key: 'device', rows: device });
    if (account.length) groups.push({ key: 'account', rows: account });
    return groups;
  }

  /**
   * The union of what is RECORDED as downloaded, what is actually stored
   * in Cache Storage (SNOW-612), and what is on the user's ACCOUNT
   * (SNOW-749).
   *
   * Three sources, one keyed join on the area id — the id that names the
   * Cache Storage bucket and is also what the server stores verbatim, so
   * there is no id mapping to maintain anywhere.
   *
   * **The record.** A download that fails partway leaves its pinned bucket
   * on disk with no ``basemap.regions`` / ``basemap.customAreas`` record,
   * because the record is only written when a run completes. The byte
   * budget never counted that bucket and the manage sheet could not list
   * it, so the stranded quota was invisible to the user and to the
   * planner — accumulating silently across failed attempts until the
   * origin ran out of room.
   *
   * **The account.** An area the user downloaded on another device, or
   * downloaded here and later evicted to make room, has a row on the
   * account and nothing on this device. It becomes an entry with
   * ``onDevice: false`` and ``bytes: 0``, carrying the account row's own
   * name, basemap and geometry — enough for the sheet to offer it as a
   * one-tap re-download. It is NOT ``orphaned``: an orphan is a failed
   * download's leftovers on THIS device, which is a different fact with a
   * different remedy.
   *
   * Reading the buckets and the account is what makes both visible; this
   * is the arithmetic half, kept here so it can be tested without Cache
   * Storage or a network.
   *
   * Precedence is local-first for everything except ``synced``. The
   * recorded entry always wins for an id present in more than one source,
   * because it carries the name, the timestamp and the byte figure a
   * bucket id cannot and an account row does not have.
   *
   * With ``accountAreas`` empty or absent the output is what it was before
   * SNOW-749 plus two flags — ``onDevice: true`` and ``synced: false`` on
   * every entry, which is the truth for a device whose account list could
   * not be read. That is the anonymous path, the flag-off path and the
   * offline path, and it is the one that must not move.
   *
   * @param {Array<{id: string, name?: string, bytes?: number,
   *   savedAt?: string, basemapKey?: string|null, bbox?: number[]|null,
   *   regionId?: string}>} recorded Areas derived from the stored records.
   * @param {string[]} storedAreaIds Area ids with a pinned bucket present
   *   in Cache Storage, as ``map.js``'s ``pinnedBucketAreaIds()`` reads
   *   them back off ``caches.keys()``.
   * @param {Object<string, number>} [bytesById] Measured sizes for the
   *   orphans, keyed by area id. An orphan with no measurement counts as
   *   0 bytes — visible and deletable, but not guessed at.
   * @param {Array<{area_id: string, name?: string, basemap_key?: string,
   *   bbox?: number[]|null, region_id?: string, created_at?: string,
   *   terrain?: boolean, shape?: string}>}
   *   [accountAreas] The rows on the user's account, in the server's own
   *   JSON shape (``downloads/areas.json``) — snake_case, because
   *   translating it in the transport layer would put the same mapping in
   *   two places. Absent for an anonymous, offline or flag-off page.
   * @returns {Array<{id: string, name?: string, bytes: number,
   *   savedAt?: string, orphaned: boolean, basemapKey: string|null,
   *   onDevice: boolean, synced: boolean, bbox: number[]|null,
   *   regionId: string, deps: string[], type?: string, z?: Object|null,
   *   band?: number[]|null, contentIncomplete?: boolean,
   *   contentAt?: string, principal?: string|null}>} The recorded
   *   areas in their original order, then any orphans id-ascending, then
   *   any account-only areas id-ascending — so the sheet's own sort has a
   *   stable input.
   *
   *   SNOW-936: ``deps``, ``type``, ``z`` and ``band`` were emitted here
   *   without being named, and of the two typedefs this ticket corrects
   *   it is the one that matters. This function REBUILDS every entry
   *   field by field rather than spreading it, so a field it does not
   *   name is a field that silently never reaches the sheet — which is
   *   exactly how SNOW-932 lost one, having read this block and believed
   *   it. A typedef that under-describes a rebuild is not a cosmetic
   *   error; it is the documentation that hides the hop.
   *
   *   ``type``, ``z``, ``band``, ``contentIncomplete`` and (SNOW-1139) ``contentAt`` are OPTIONAL and
   *   the marker is load-bearing: only the recorded branch carries them —
   *   except ``type``, which SNOW-1136 also sets on an account-only row
   *   whose ``shape`` is ``'CIRCLE'`` (a drop zone), alongside that row's
   *   ``storedName``.
   *   SNOW-1142: ``principal`` is recorded-branch only too — the account
   *   the download was made under ('' anonymous, null legacy). An orphan
   *   and an account-only row are never pushed from this list, so neither
   *   needs one.
   *   An orphan has no record to read a band or a tile-row span off, and
   *   an account-only row is not on this device for its content to be
   *   behind. ``deps`` is on all three (``[]`` where there is nothing to
   *   name), so it is not optional.
   *
   *   ``contentIncomplete`` proves the point rather than being an
   *   afterthought: SNOW-932 added it to the object literal below and to
   *   ``manageRows``' typedef, but not to this one. Rebasing this branch
   *   onto that merge produced NO conflict here — the field arrived and
   *   the contract describing it did not, silently, in the one function
   *   whose field-by-field rebuild makes that expensive. Caught by
   *   re-reading the literal after the rebase, which is the manual check
   *   ``@ts-check`` would make unnecessary.
   */
  function reconcileAreas(recorded, storedAreaIds, bytesById, accountAreas) {
    var list = Array.isArray(recorded) ? recorded : [];
    var stored = Array.isArray(storedAreaIds) ? storedAreaIds : [];
    var sizes = bytesById || {};
    var account = Array.isArray(accountAreas) ? accountAreas : [];

    // The account rows, keyed by area id. Built first because every
    // branch below asks it the same question — "does the account know
    // about this one" — and it is what decides `synced`.
    var accountById = Object.create(null);
    for (var a = 0; a < account.length; a += 1) {
      var row = account[a];
      if (!row || !row.area_id) continue;
      accountById[String(row.area_id)] = row;
    }

    var out = [];
    var known = Object.create(null);
    for (var i = 0; i < list.length; i += 1) {
      var area = list[i];
      if (!area || !area.id) continue;
      var recordedId = String(area.id);
      known[recordedId] = true;
      out.push({
        id: recordedId,
        name: area.name,
        bytes: Number(area.bytes) || 0,
        savedAt: area.savedAt,
        orphaned: false,
        // SNOW-XXX: 'custom' or 'dropzone' for a user-made area, absent
        // for a region (whose kind its id already gives). `manageRows`
        // reads it to name the kind in words on the row.
        type: area.type,
        // SNOW-1133: the name as STORED — '' for an area never renamed,
        // whose `name` is the reader's in-memory default. What the
        // account is told, so that default never freezes into it.
        storedName: area.storedName,
        // SNOW-645: absent on a pre-SNOW-645 record — see manageRows.
        basemapKey: area.basemapKey || null,
        // SNOW-749: the tiles are here.
        onDevice: true,
        synced: recordedId in accountById,
        // SNOW-749: what a re-download on another device would need. Null
        // for a region, whose tiles are computed server-side from its real
        // boundary — a box would be a second, coarser answer to a question
        // already answered.
        bbox: Array.isArray(area.bbox) ? area.bbox : null,
        regionId: area.regionId || '',
        // SNOW-844: the render dependencies the download recorded — the
        // style document, the sprite and each vector source's TileJSON.
        // Empty on a record written before that ticket, which the sheet
        // reads as UNKNOWN (skip the check) rather than as "none needed".
        deps: Array.isArray(area.deps) ? area.deps : [],
        // SNOW-1478: every map the area holds, when its download wrote the
        // list; null for a record before it, which reads as one map.
        basemaps: Array.isArray(area.basemaps) ? area.basemaps : null,
        // SNOW-692: the ground the area covers, carried so its slope-angle
        // tiles can be DERIVED rather than recorded. A region has the run's
        // own `z` row spans; a custom area has `bbox` (above) plus `band`.
        // Both are passed through unnormalised — see `manageRows`.
        z: area.z || null,
        band: Array.isArray(area.band) ? area.band : null,
        // SNOW-932: the content half's shortfall, passed straight through
        // from the record. This join rebuilds every entry field by field,
        // so a field not named here is a field the sheet never sees.
        contentIncomplete: !!area.contentIncomplete,
        // SNOW-1139: when this area's content was last fetched, passed
        // through for the same reason — this join names every field.
        contentAt: area.contentAt || '',
        // SNOW-1072: whether the area includes terrain data — the flag the
        // sheet's completeness check derives the class tiles from.
        terrain: !!area.terrain,
        // SNOW-1453: the template the area's elevation tiles were fetched
        // under, '' for none — what the 3D view reads to be drawn offline.
        elevation: typeof area.elevation === 'string' ? area.elevation : '',
        // SNOW-1142: whose download this is — the account id it was made
        // under, '' for an anonymous one, null for a legacy record. Passed
        // through for `downloads_sync.js`'s `recordHeld`, which reads it
        // off this list to decide what may be recorded to the account.
        principal: typeof area.principal === 'string' ? area.principal : null,
      });
    }

    var orphans = [];
    for (var j = 0; j < stored.length; j += 1) {
      var id = stored[j] ? String(stored[j]) : '';
      if (!id || known[id]) continue;
      known[id] = true;
      var bytes = Number(sizes[id]);
      orphans.push({
        id: id,
        // No record means no stored name — the id is all there is, and
        // manageRows already falls back to it.
        name: undefined,
        bytes: Number.isFinite(bytes) && bytes > 0 ? bytes : 0,
        // No record means no completion timestamp either. Left empty
        // rather than stamped with "now", which would sort an orphan as
        // the newest download on a surface ordered partly by recency.
        savedAt: undefined,
        orphaned: true,
        // No record means no known basemap either.
        basemapKey: null,
        // The bucket is on this device, whatever state it is in — which is
        // exactly why the sheet has to be able to delete it.
        onDevice: true,
        synced: id in accountById,
        bbox: null,
        regionId: '',
        // SNOW-844: no record means no dependency list either. An orphan
        // is already labelled "Incomplete" for a stronger reason — there
        // is nothing behind it at all — and is remove-only.
        deps: [],
      });
    }
    orphans.sort(function (a2, b2) {
      return a2.id.localeCompare(b2.id);
    });

    // SNOW-749: whatever the account knows about that this device does
    // not. Sorted by id for the same stable-render reason as the orphans,
    // and appended after them so the two never interleave — they are
    // different kinds of "not a normal download" and the sheet labels them
    // differently.
    var accountOnly = [];
    for (var k = 0; k < account.length; k += 1) {
      var accountRow = account[k];
      if (!accountRow || !accountRow.area_id) continue;
      var accountId = String(accountRow.area_id);
      if (known[accountId]) continue;
      known[accountId] = true;
      accountOnly.push({
        id: accountId,
        name: accountRow.name || undefined,
        // Nothing of it is on this device, so it costs this device
        // nothing — which is what keeps it out of the byte budget.
        bytes: 0,
        // The account's own timestamp, not a local one: there is no local
        // event to date it by, and leaving it unset would sort every
        // account-only row against every other by id alone.
        savedAt: accountRow.created_at,
        // Emphatically not an orphan: nothing failed here, and there is
        // nothing on disk to reclaim.
        orphaned: false,
        basemapKey: accountRow.basemap_key || null,
        onDevice: false,
        synced: true,
        bbox: Array.isArray(accountRow.bbox) ? accountRow.bbox : null,
        regionId: accountRow.region_id || '',
        // SNOW-844: nothing of this area is on this device, so there is
        // nothing here to be missing. The sheet skips the completeness
        // check for an off-device row entirely.
        deps: [],
        // SNOW-1072: the account's record of the opt-in, so "Download
        // here" fetches the same tile families the first device did.
        terrain: !!accountRow.terrain,
        // SNOW-1136: the account's `shape` read back as the local record's
        // `type` — the inverse of `downloads_sync.js`'s `shapeFor`. A
        // circle is a drop zone, so `manageRows` names the row "Drop zone"
        // and "Download here" restores it as one rather than as the box
        // around it. Absent for a box, which reads as what it always did.
        type: accountRow.shape === 'CIRCLE' ? 'dropzone' : undefined,
        // SNOW-1136: the name as the account STORES it — '' for an area
        // never renamed — so a restore writes the stored name back under
        // the stored id rather than freezing a localised default into it.
        storedName: accountRow.name || '',
      });
    }
    accountOnly.sort(function (a3, b3) {
      return a3.id.localeCompare(b3.id);
    });

    return out.concat(orphans, accountOnly);
  }

  /**
   * The budget bar's segments — one per basemap actually stored.
   *
   * SNOW-645 review: the bar used to be one flat fill for the whole used
   * total. Grouped by basemap here, one segment per KEY (summed across
   * however many areas share it), not one per area — a device with a
   * dozen small custom areas under the same basemap would otherwise
   * render a dozen slivers, which reads as noise rather than as "here is
   * what OpenFreeMap is costing you".
   *
   * @param {Array<{bytes?: number, basemapKey?: string|null}>} areas As
   *   ``manageRows`` returns them (or anything shaped the same — only
   *   ``bytes`` and ``basemapKey`` are read).
   * @returns {Array<{basemapKey: string, bytes: number}>} Sorted largest
   *   first, with the keyless group (legacy records, orphaned buckets —
   *   ``basemapKey`` falsy) always LAST regardless of its size. Stable
   *   across renders for the same underlying data: two groups of equal
   *   size never swap because sort itself is stable and the input order
   *   (``manageRows``' own largest-first, tie-broken by recency then id)
   *   is already deterministic. ``basemapKey`` is always a string, never
   *   ``null`` — ``''`` for the keyless group — so a caller can hand it
   *   straight to a ``data-basemap-key`` attribute or a MapLibre ``match``
   *   arm without an extra null check.
   */
  function budgetSegments(areas) {
    var list = Array.isArray(areas) ? areas : [];
    var totals = Object.create(null);
    var order = [];

    for (var i = 0; i < list.length; i += 1) {
      var area = list[i];
      var bytes = Number(area && area.bytes);
      if (!Number.isFinite(bytes) || bytes <= 0) continue;
      // The shared overview map counts under its own basemap, like every
      // other download of it — a pass in this session split it out as a
      // neutral "system files" segment, which said it was something the
      // user never chose. It is the z0-9 half of the areas they did.
      var key = (area && area.basemapKey) || '';
      // SNOW-1473: the overview past the border counts under the Winter map.
      var download = /** @type {any} */ (self).pwaBasemapDownloadCore;
      if (key && download && typeof download.pickerBasemapKey === 'function') key = download.pickerBasemapKey(key);
      if (!(key in totals)) {
        totals[key] = 0;
        order.push(key);
      }
      totals[key] += bytes;
    }

    var keyed = order.filter(function (key) {
      return key !== '';
    });
    keyed.sort(function (a, b) {
      return totals[b] - totals[a];
    });

    var segments = keyed.map(function (key) {
      return { basemapKey: key, bytes: totals[key] };
    });
    if ('' in totals) segments.push({ basemapKey: '', bytes: totals[''] });

    return segments;
  }

  self.pwaBasemapManageCore = Object.freeze({
    megabytesToBytes: megabytesToBytes,
    formatMegabytes: formatMegabytes,
    clampBudgetMb: clampBudgetMb,
    budgetSummary: budgetSummary,
    manageRows: manageRows,
    groupRowsByPresence: groupRowsByPresence,
    reconcileAreas: reconcileAreas,
    budgetSegments: budgetSegments,
    BUDGET_CHOICES_MB: BUDGET_CHOICES_MB,
    MIN_BUDGET_MB: MIN_BUDGET_MB,
    DEFAULT_BUDGET_MB: DEFAULT_BUDGET_MB,
    BYTES_PER_MB: BYTES_PER_MB,
  });
})();
