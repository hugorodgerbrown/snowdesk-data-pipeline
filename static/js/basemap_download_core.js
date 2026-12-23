/*
 * static/js/basemap_download_core.js — Pure tile-URL helpers for the
 * map's basemap download controls (SNOW-521 per-region rework;
 * SNOW-522 re-adds a client-side tile-math port for the custom-area
 * control).
 *
 * Dependency-free IIFE attaching ``self.pwaBasemapDownloadCore`` — same
 * idiom as ``basemap_cache_core.js`` (frozen export, no side effects).
 * Loaded on the page (window context) BEFORE ``static/js/map.js`` in
 * ``map.html``, unlike ``basemap_cache_core.js`` which is only ever
 * ``importScripts``'d into the service worker — this module has no SW
 * dependency, so it's a plain deferred ``<script>`` tag.
 *
 * SNOW-521 replaced the viewport-anchored "Download basemap" control
 * with per-region download: each region's tile coverage is precomputed
 * server-side (``regions.services.basemap_tiles`` — see that module's
 * docstring for the stored blob shape) and served over the API, so the
 * per-*region* download does no tile enumeration or byte-estimate
 * arithmetic of its own — ``rangesToTileURLs`` below still just turns
 * that server-computed data into URLs.
 *
 * SNOW-522 re-introduces the tile-index/byte-estimate arithmetic
 * client-side, deliberately, for the *custom-area* download: a
 * user-drawn bbox (the map panned/zoomed under a fixed framing
 * rectangle) is not precomputable server-side the way a region's fixed
 * boundary is — there is no stable ID to precompute against, and the
 * live "up to N MB" readout has to track every frame of that pan/zoom
 * with no network round-trip. ``lonLatToTile``/``tileRangesForBBox``/
 * ``tileCount``/``centreTile``/``buildBlob`` below are therefore a
 * DELIBERATE re-port of ``apps/regions/services/basemap_tiles.py``'s
 * pure functions of the same names (module docstring there has the full
 * algorithm rationale) — this is not drift back to a client that forgot
 * the math moved server-side; the two now legitimately coexist for two
 * different download shapes. Kept honest against the Python by a shared
 * golden vector asserted in both ``tests/js/test_basemap_download_core.js``
 * and ``tests/regions/services/test_basemap_tiles.py`` — see either
 * test's comment for the paired assertion. That shared vector is a
 * convention, not a mechanism: nothing fails the build if the two drift,
 * so treat any change to the Python tile math as also owed here.
 *
 * Coordinate convention: **(lon, lat) order**, matching
 * ``basemap_tiles.py``'s deliberate carve-out from the project's usual
 * (lat, lon) argument order — see that module's docstring. Kept
 * identical here so a reader porting between the two never has to
 * mentally swap axes.
 *
 * SNOW-583 clips a REGION download to its real boundary plus a margin
 * tile server-side (``apps.regions.services.basemap_tiles.
 * build_region_blob``), so a region's ``z`` entry is no longer always the
 * 4-int rectangle ``[xmin, xmax, ymin, ymax]`` — it is now
 * ``{"<y>": [xmin, xmax]}``, one row span per present row. The
 * CUSTOM-AREA blob ``buildBlob`` (below) produces is UNCHANGED and stays
 * rectangular — a user-drawn rectangle genuinely is one — and a response
 * served from the stale window (`max-age=300`,
 * `stale-while-revalidate=86400`, SNOW-902) can still hand back an
 * old-shape rectangle until its revalidation lands. ``zoomRows`` is the
 * one accessor every consumer of a blob's ``z`` routes through so both
 * shapes are handled in exactly one place.
 *
 * Public API — attached to ``self.pwaBasemapDownloadCore``:
 *
 *   zoomRows(zEntry)
 *     Normalises one zoom level's ``z`` entry — either shape — to
 *     ``{"<y>": [xmin, xmax]}``. See the SNOW-583 note above; every
 *     function below that walks a blob's tiles goes through this rather
 *     than assuming a rectangle.
 *   tileSources(spec) / tileSourceCount(spec) / tileSourcesKey(spec) /
 *   tileURLs(sources, z, x, y) / sourceScaledMb(mb, spec, count?)
 *     SNOW-843: the tile-source group. A basemap is one or more vector
 *     SOURCES, each with one or more hostnames MapLibre round-robins
 *     between per tile (``urls[(x + y) % urls.length]``) — so "the tile
 *     URL" is a list, not a string, and a download that stored a single
 *     template pinned a fraction of one layer. Every function below that
 *     builds or reads a tile URL routes through these. See ``tileSources``
 *     for the accepted shapes (a legacy template string included). SNOW-868 makes
 *     ``sourceScaledMb`` price a tile PER BASEMAP rather than at one
 *     global worst case, and recompute from the blob's ``count`` when the
 *     caller has it so the documents allowance is not multiplied by the
 *     source count.
 *   basemapKeyForTileSources(spec) / bytesPerTileForBasemap(key) /
 *   bytesPerTileForSources(spec)
 *     SNOW-868: which basemap a resolved tile-source spec belongs to, and
 *     what one of its tiles costs. Resolved from the source template's
 *     HOST rather than the basemap picker — see
 *     ``basemapKeyForTileSources`` for why that matters. The measurements
 *     behind the figures are in ``BYTES_PER_TILE_BY_BASEMAP``'s comment.
 *   basemapsForGround(ground, activeKey, countriesByKey, extent) /
 *   groundInSwitzerland(bbox, extent) / countriesForBBox(bbox, features) /
 *   recordBasemaps(record) /
 *   recordHoldsBasemaps(record, keys) / basemapSourceCount(key) /
 *   basemapScaledMb(mb, key, count?) /
 *   isFetchableTileTemplate(url) /
 *   tileSourcesFromStyleDocuments(styleJson, tileJsons) /
 *   renderDependencyUrlsFromStyle(styleUrl, styleJson) /
 *   glyphPrefixFromStyle(styleJson)
 *     SNOW-1478: which maps a download over some ground saves (Swisstopo
 *     in Switzerland, whatever is on screen), the maps a stored area holds
 *     (its ``basemaps`` list, or one entry from its legacy fields), and a
 *     map's tile sources and render dependencies from its documents, for
 *     a map that is not on screen.
 *   groundPlace(ground, extent) / beyondApplies(ground, keys, extent) /
 *   tileWhollyInside(z, x, y, extent) /
 *   beyondAreaUrls(beyond, blob, extent, gate) /
 *   beyondExpectedUrls(beyond, blob, extent, gate) /
 *   beyondOverviewPlan(beyond, gate, extent) / beyondBytesPerCell(contours) /
 *   beyondScaledMb(count, contours) / beyondDownloadPerCell(place, contours) /
 *   BEYOND_GATE, BEYOND_RELIEF_FALLBACK, BEYOND_OVERVIEW_ID, BEYOND_OVERVIEW_MB,
 *   pickerBasemapKey(key), BEYOND_OSM_BAND, BEYOND_RELIEF_BAND,
 *   BEYOND_AREA_BAND, BEYOND_CONTOUR_MIN_ZOOM, BEYOND_RING_SHARE,
 *   BEYOND_SWISS_OUTSIDE_BYTES_PER_TILE, BEYOND_OSM_BYTES_PER_TILE
 *     SNOW-1473: a Winter download past the Swiss border saves the map
 *     that draws there — OpenFreeMap's tiles, our elevation tiles for the
 *     relief and contours — as the "beyond part" of its Winter entry, and
 *     an overview of it below z10. See the block above the export.
 *     SNOW-1615: always, since the map past the border has no flag and
 *     OpenFreeMap is no longer a map choice.
 *   rangesToTileURLs(spec, blob)
 *     Expands a full basemap_download blob's ``z`` tile-index ranges
 *     (as fetched from ``/api/region-basemap-tiles/?id=...`` OR produced
 *     locally by ``buildBlob`` below) into the full list of tile URLs —
 *     one per tile PER SOURCE, each at the host MapLibre will ask it
 *     from. Returns ``[]`` for an unresolvable ``spec`` or ``blob``, or a
 *     blob with no ``z`` ranges.
 *   lonLatToTile(lon, lat, z)
 *     Web Mercator ``[x, y]`` tile indices for ``(lon, lat)`` at zoom
 *     ``z`` — mirror of ``basemap_tiles.lon_lat_to_tile``. Not clamped
 *     to the valid ``[0, 2**z - 1]`` range; ``tileRangesForBBox`` clamps
 *     explicitly, matching the Python.
 *   tileRangesForBBox(bbox, minZ, maxZ)
 *     ``{"<z>": [xmin, xmax, ymin, ymax]}`` for every zoom in
 *     ``[minZ, maxZ]`` — mirror of ``basemap_tiles.tile_ranges``, same
 *     clamping.
 *   tileCount(ranges)
 *     Total tile count across every zoom level in ``ranges`` — mirror of
 *     ``basemap_tiles.tile_count``.
 *   centreTile(bbox, z)
 *     The tile at ``bbox``'s centre point, at zoom ``z`` — mirror of
 *     ``basemap_tiles.centre_tile``.
 *   buildBlob(bbox, minZ, maxZ, ceilingMb?)
 *     The full blob (``{band, count, mb, over_ceiling, centre_tile, z}``)
 *     — mirror of ``basemap_tiles.build_blob`` — produced in the SAME
 *     shape ``rangesToTileURLs`` already consumes, so a
 *     locally-built blob and a server-fetched one are interchangeable.
 *     ``ceilingMb`` is what ``over_ceiling`` is measured against; omitted,
 *     it falls back to ``DOWNLOAD_CEILING_MB``. Every page caller passes
 *     the DEVICE's ceiling (``map_basemap_downloads.js``'s
 *     ``basemapDeviceCeilingMb``) — see ``deviceCeilingMb`` below.
 *   budgetScaleForBBox(bbox, minZ, maxZ, sourceCount?, ceilingMb?,
 *   bytesPerTile?)
 *     The largest factor in ``[0, 1]`` by which ``bbox`` may be scaled
 *     about its centre while its download still fits under that same
 *     ceiling. Client-only — it has no ``basemap_tiles.py`` counterpart
 *     and needs none: the server never sizes a framing rectangle. Do NOT
 *     go looking for a Python twin to keep it honest against.
 *   deviceCeilingMb(estimate)
 *     The largest download THIS device may hold — the real ceiling, and
 *     the exact inverse of ``hasStorageHeadroom``. Client-only for the
 *     obvious reason: the server cannot see a device's storage.
 *   hasStorageHeadroom(estimate, mb)
 *     SNOW-568: whether a download of ``mb`` megabytes fits in the
 *     origin's remaining storage quota, with a safety margin. Client-only,
 *     like ``budgetScaleForBBox`` — no ``basemap_tiles.py`` counterpart.
 *   MICRO_BAND, WORST_CASE_BYTES_PER_TILE, BYTES_PER_TILE_BY_BASEMAP,
 *   DOWNLOAD_DOCUMENTS_MB, DOWNLOAD_CEILING_MB, STORAGE_HEADROOM_FACTOR
 *     Constants mirroring ``basemap_tiles.py``'s module-level constants
 *     of the same name (see there for the sizing rationale) — except
 *     ``STORAGE_HEADROOM_FACTOR``, which is client-only.
 *     ``DOWNLOAD_CEILING_MB`` is now only a fallback on this side: the
 *     ceiling a page applies comes from ``deviceCeilingMb``.
 *     ``BYTES_PER_TILE_BY_BASEMAP`` is client-only (SNOW-868) — the server
 *     has no view of the requester's basemap, exactly as it has none of
 *     the source count.
 *
 * SNOW-586: a third client-only group — area identity and the standing
 * download-budget arithmetic that replaced the pinned cache's old
 * entry-count FIFO trim (``static/js/sw.js``) with one Cache Storage
 * bucket per downloaded area (``snowdesk-basemap-pinned-<areaId>``) plus
 * a byte budget, so evicting one area can never perforate another's tiles
 * — see ``docs/decisions/per-area-pinned-basemap-caches.md`` for the full
 * rationale.
 *
 *   DOWNLOAD_BUDGET_MB
 *     The standing budget across every pinned area, in megabytes (500).
 *     Client-only — unlike ``MICRO_BAND``/``WORST_CASE_BYTES_PER_TILE``/
 *     ``DOWNLOAD_CEILING_MB`` above, this has NO ``basemap_tiles.py``
 *     counterpart and must never gain one: Cache Storage is per-browser,
 *     so a standing on-disk budget is a client concept the server has no
 *     stake in (mirrors ``STORAGE_HEADROOM_FACTOR``'s same carve-out).
 *     Overridable per device via the ``meta:app`` row
 *     ``basemap.budgetMb`` (``static/js/map.js``'s
 *     ``basemapDownloadBudgetBytes``) — SNOW-588's managed-downloads UI
 *     changes that row, not this constant.
 *   PINNED_CACHE_PREFIX
 *     The Cache Storage name prefix every per-area pinned bucket shares
 *     (``'snowdesk-basemap-pinned-'``) — mirrors
 *     ``static/js/sw.js``'s ``BASEMAP_PINNED_CACHE_PREFIX`` exactly (the
 *     two can't share a literal across a page/worker boundary, so this is
 *     kept honest by ``tests/js/test_basemap_download_core.js``'s
 *     round-trip assertion against ``pinnedCacheName``).
 *   CUSTOM_AREA_ID
 *     SNOW-586 formalised this as "the fixed area id for the one
 *     custom-area download" (``'custom'``). SNOW-635 lets more than one
 *     custom area exist, so this is no longer that — it is now one
 *     RESERVED legacy id: the area a pre-SNOW-635 device already had
 *     downloaded keeps it (and the ``snowdesk-basemap-pinned-custom``
 *     bucket it names) when ``map.js``'s lazy migration wraps it into the
 *     new ``basemap.customAreas`` array, because Cache Storage has no
 *     rename. Every custom area downloaded since is minted a fresh id by
 *     ``generateCustomAreaId`` below and is never ``CUSTOM_AREA_ID``
 *     itself. Code asking "is this id a custom area" must call
 *     ``isCustomAreaId``, never compare against this constant directly.
 *   generateCustomAreaId()
 *     SNOW-635: a fresh id for a NEW custom-area download
 *     (``'custom-' + a random UUID``), minted once per confirmed run so
 *     more than one custom area can be downloaded and kept at once — a
 *     second download used to collide with the first on this very id.
 *   isCustomAreaId(areaId)
 *     SNOW-635: whether ``areaId`` names a custom-area download — the
 *     legacy ``CUSTOM_AREA_ID`` or one of the ``generateCustomAreaId``
 *     family. Every caller that used to compare against ``CUSTOM_AREA_ID``
 *     directly to mean "is this a custom area" (``manageRows``,
 *     ``evictBasemapAreas``, …) goes through this instead, so the
 *     ``'custom-<uuid>'`` id format stays private to this module.
 *   areaIdForRegion(regionId)
 *     The area id for a region download (``'region-' + regionId``) —
 *     formalises the id a region-download area is keyed under; there was
 *     no such concept before this ticket, region downloads were
 *     identified only by ``region_id`` in the ``basemap.regions`` record.
 *   regionIdForArea(areaId)
 *     The inverse: the region id a region download's area id names, or
 *     ``''`` for any other id. For a bucket a failed run left with no
 *     record (12 Nov 2026), where the id is all that says which region it
 *     was.
 *   pinnedCacheName(areaId)
 *     The Cache Storage name for ``areaId``'s pinned bucket
 *     (``PINNED_CACHE_PREFIX + areaId``).
 *
 * SNOW-856 adds a third group — the SHARED BASE LAYER, the z0-7 tiles
 * every area on the device reads when the camera is zoomed out past a
 * download's z10 floor. It is not an area: one per BASEMAP, shared by
 * every area under it, and outliving any of them. It gets its own
 * ``base-`` id namespace and therefore its own pinned bucket, which is
 * what lets the worker's read path find it with no change at all.
 *
 *   areaIdForBaseLayer(basemapKey) / isBaseLayerAreaId(areaId) /
 *   baseLayerBasemapKey(areaId)
 *     The ``base-<basemapKey>`` id, its predicate, and its inverse — the
 *     third namespace beside ``region-`` and ``custom-``. Every surface
 *     that lists or evicts areas has to exclude these. SNOW-863 added the
 *     inverse so a bucket can name its own basemap without the
 *     ``meta:app`` record, which is written later and can be missing.
 *   intersectBBox(a, b)
 *     The overlap of two bboxes, or null.
 *   baseLayerBBox(cameraBBox, styleBounds) / baseLayerBand(basemapKey?) /
 *   baseLayerBlob(…) / baseLayerTileURLs(spec, …)
 *     The base layer's extent, band, blob and tile URLs. The camera bbox
 *     makes the extent sufficient and the style's declared bounds make it
 *     finite — see ``baseLayerBBox`` for why deriving it from the style
 *     alone breaks on the global default basemap. SNOW-868: the BAND is
 *     per basemap too (``BASE_LAYER_BANDS``), because what it costs to
 *     cover a country is not what it costs to cover the world — the last
 *     two arguments of ``baseLayerBlob``/``baseLayerTileURLs`` are the
 *     basemap key, and omitting it keeps the default band.
 *   isTileEntryURL(url) / baseLayerStaleEntries(entries, expectedTiles)
 *     SNOW-929: a base-layer bucket now holds the documents that draw its
 *     band as well as the band itself, so the re-banding check has to be
 *     able to tell a tile from a document and judge only the tiles. See
 *     ``baseLayerStaleEntries`` for why folding the documents into the
 *     expected set would let a provider bin a 21 MB band by renaming a
 *     sprite path.
 *   planEviction(areas, incoming, budgetBytes)
 *     Given the areas currently on disk and an incoming run, decides
 *     whether it fits the standing budget and, if not, which areas to
 *     evict (oldest ``savedAt`` first) to make it fit. See its own
 *     docstring for the full contract.
 *
 * SNOW-569 and the tile-grid rework that followed it add a second
 * client-only group — the geometry a download's on-map progress grid
 * needs (``bboxPolygon``, ``tileBounds``, ``gridZoomFor``,
 * ``tileGridPlan``). Like
 * ``budgetScaleForBBox`` these have no ``basemap_tiles.py`` counterpart
 * and need none: the server never draws anything. They live here rather
 * than in ``map.js`` because they are pure functions of geometry, which
 * makes them unit-testable without a MapLibre instance — everything in
 * ``map.js`` that touches them is a side effect on a live map.
 *
 *   bboxPolygon(bbox)
 *     A ``bbox`` as a GeoJSON Polygon — the custom-area download's
 *     equivalent of a region's own boundary.
 *   tileBounds(z, x, y)
 *     The ground one tile covers, as ``[west, south, east, north]`` —
 *     the inverse of ``lonLatToTile``, and the only place the grid's
 *     squares get their geometry.
 *   featureBBox(feature)
 *     SNOW-924: the lon/lat box a Feature covers, moved here from
 *     ``map.js`` (SNOW-811's copy, which is now a one-line adapter for
 *     MapLibre's nested pair). It kept company with two edge-inclusive
 *     predicates until SNOW-953 moved the selection they served to the
 *     server; their rule and its rationale now live in
 *     ``apps/regions/services/area_content.py``.
 *   bboxFromZoomRanges(z) / areaBBox(area)
 *     SNOW-924: the ground an area covers, from its stored record alone.
 *     A custom area is its ``bbox``; a region area has only ``z`` since
 *     SNOW-583, so its rectangle is derived from the tile rows.
 *   forwardContentDays(today, ceiling, onScreen)
 *     SNOW-1312: the days a download takes content for — today to the
 *     last published day, plus a forward day on screen. Never a past day.
 *   regionSheetURL(template, regionId, day)
 *     SNOW-1312: one region sheet's url, `/partials/region-sheet/<id>/?d=`.
 *   resortSheetURL(template, slug, day)
 *     SNOW-1318: one resort's place sheet url,
 *     `/partials/place-sheet/resort/<slug>/?d=`.
 *   areaContentURLs({regions, weather, resorts, days, weatherDetailTemplate,
 *                    regionSheetTemplate, resortSheetTemplate, ratingsUrl,
 *                    subdivisionsUrl})
 *     SNOW-953: the bulletin pages and weather sheets inside an area, as
 *     urls, over the answer ``/api/area-content/`` gives. It composes
 *     rather than selects — SNOW-924's rectangle test over every
 *     country's outlines is gone from here. Read its docstring for why a
 *     weather sheet is one url per location, and (SNOW-965) why it is
 *     dated with the download's day when the caller names one. SNOW-1312
 *     adds the region sheets per region and day, and the dated ratings
 *     feed per day; SNOW-1318 a resort's place sheet per resort and day;
 *     SNOW-1379 the problem-terrain feed per day, for an area with
 *     terrain tiles in a terrain country.
 *   areaItemURLs(items, templates, alreadyPlanned)
 *     SNOW-965: the reader's OWN things inside an area, as urls, over the
 *     answer ``/api/area-items/`` gives — each trip's page and its
 *     ``route.geojson``, and the weather sheet each pin borrows its
 *     forecast from. De-duplicated against what the area-content plan
 *     already holds. SNOW-1313 adds each pin's own place sheet, dated
 *     with the download's day.
 *   tourBoxes(bbox, maxSpan) / tourBoxURL(base, box) / tourPlan(answers,
 *   templates) / reportsInBox(feed, bbox) / withPublicItems(expectation,
 *   extras)
 *     SNOW-1417: an area's SAC tours, from its rectangle cut into boxes
 *     the tours endpoint answers, each tour with its Feature and height
 *     profile urls; the community reports inside the rectangle; and both
 *     onto the expectation a sync stamps, as public fields.
 *   routesInBox(feed, bbox) / resortItems(resorts, template, days)
 *     SNOW-1418: the reader's routes whose line enters the rectangle, and
 *     the resorts the content answer named with their sheet urls — the
 *     Downloads inventory's routes and resorts rows.
 *   areaItemExpectation(items, templates)
 *     SNOW-1308: the same composition as ``areaItemURLs``, kept per item
 *     with its name — what a sync stamps onto the area record so the
 *     ``/offline/`` panels can ask, offline, whether each thing is cached.
 *   withProblemTerrain(expectation, urls) / problemTerrainURL(day)
 *     SNOW-1379: the problem-terrain urls a sync warmed, added to the
 *     expectation it stamps, and one day's feed url as map.js asks for it.
 *   stampContentRecord(entry, complete, expectation, nowIso)
 *     SNOW-1308: the one rule every content sync writes back with —
 *     ``contentAt`` / ``contentIncomplete`` (SNOW-932) and the ``items``
 *     expectation.
 *   favouriteSheetURL(template, uuid, day)
 *     SNOW-1313: one saved pin's place-sheet url,
 *     `/partials/place-sheet/favourite/<uuid>/?d=<day>`.
 *   weatherDetailURL(template, shortId, day)
 *     SNOW-965: one weather sheet's url, dated with ``?date=`` when a day
 *     is given — the exact url the map's sheet asks for on that day.
 *   cachedTilesFromURLs(spec, cachedURLs, zoom)
 *     The tiles a cache actually holds, read back out of its URLs — the
 *     pure half of the "cached tiles" overlay. A tile counts only when
 *     every source holds it (SNOW-843).
 *   gridZoomFor(blob)
 *     Which single zoom level of a download's band to draw the grid at
 *     — the deepest, so a square is a real tile.
 *   tileGridPlan(spec, blob)
 *     The grid's cells AND the run's tile URLs ordered to fill them one
 *     at a time — see its docstring for why the ordering is the feature.
 *   blobFullyCached(spec, blob, cached)
 *     SNOW-570, widened by SNOW-583: whether EVERY tile in ``blob``'s own
 *     ``z`` (either shape, via ``zoomRows``) is present in ``cached`` —
 *     "is this download actually available offline?". Replaces the old
 *     ``downloadedIds(template, entries, cachedURLs)``/internal
 *     ``_bboxFullyCached`` pair now that the only two callers (the
 *     per-region and custom-area done-probes) each ask about ONE blob at
 *     a time rather than a whole list of regions — SNOW-583 dropped the
 *     "Downloaded areas" overlay's per-region ring (see
 *     ``docs/decisions/region-downloads-clip-custom-areas-dont.md``), the
 *     last caller that needed the list form.
 *   terrainClassTileURLs(template, blob, bounds, minZ, maxZ) /
 *   areaTerrainClassTileURLs(record, template, bounds, minZ, maxZ) /
 *   terrainClassTileCount(blob, bounds, minZ, maxZ) /
 *   terrainClassMb(count) / terrainScaledBytesPerTile(bytesPerTile,
 *   sourceCount, terrain, elevation)
 *     SNOW-1072: the terrain-class tiles the terrain filter paints from,
 *     over the same ground, clipped to the class tileset's own coverage
 *     rectangle and z12-14 band, and what they cost. An OPT-IN tile
 *     family: a download pins them only when its area carries the
 *     ``terrain`` flag. ``TERRAIN_CLASS_BYTES_PER_TILE`` is the per-tile
 *     figure the estimate charges.
 *   terrainMsaMb(count) / swissTileTest(extent)
 *     SNOW-1728: the steepest-ground-within-40-m tiles ride with the class
 *     tiles and are listed and counted by the same functions, clipped to
 *     Swiss ground by ``swissTileTest``. ``TERRAIN_MSA_BYTES_PER_TILE`` is
 *     what one costs.
 *   elevationTileURLs(template, blob, bounds) / elevationTileCount(blob,
 *   bounds) / elevationMb(count) / areaElevationTileURLs(record, template,
 *   bounds) / elevationAreaBoxes(records, template)
 *     SNOW-1453: the elevation tiles the 3D map draws its terrain from,
 *     pinned with terrain data: the blob's z10-13 rows clipped to the
 *     elevation coverage, plus their z7-9 parents, and what they cost
 *     (``ELEVATION_BYTES_PER_TILE``). ``elevationAreaBoxes`` is the list
 *     of downloaded areas 3D may be drawn in offline: those whose record
 *     carries today's template as its ``elevation`` stamp. Only an area
 *     on ``ELEVATION_BASEMAP_KEY`` (``elevationBasemap``), the basemap 3D
 *     is drawn on, carries them.
 *   missingRenderDependencies(depURLs, cached)
 *     SNOW-844: which of an area's RENDER dependencies — its style JSON,
 *     each vector source's TileJSON, its sprite JSON+PNG at 1x and 2x —
 *     are absent from ``cached``. The second half of "is this download
 *     actually available offline?"; ``blobFullyCached`` above is the
 *     first, and it is deliberately left alone rather than widened. Two
 *     small pure predicates beat one big one here because the two answers
 *     drive DIFFERENT states: complete tiles with a missing sprite is not
 *     the same condition as missing tiles, and the surfaces say so
 *     differently ('incomplete' + repair vs 'idle' + download).
 */

(function () {
  'use strict';

  // Mirrors apps/regions/services/basemap_tiles.py::MICRO_BAND — the
  // custom-area download uses the same zoom band as the region download
  // (z10-14), so the two produce directly-comparable size estimates.
  var MICRO_BAND = [10, 14];

  // Mirrors apps/regions/services/basemap_tiles.py::WORST_CASE_BYTES_PER_TILE
  // — calibrated against seven real max-size custom-area downloads
  // (SNOW-631), and re-checked 2026-09-07 against a real 253-tile download
  // that averaged 34 KB a tile. See that constant's comment for why an
  // estimate-vs-actual gap of 3x turned out not to be this number.
  var WORST_CASE_BYTES_PER_TILE = 50 * 1024;

  // SNOW-868: what a tile actually costs, PER BASEMAP. The single figure
  // above was calibrated on OpenFreeMap and then spent on every style, so
  // the "up to N MB" the UI shows was not an upper bound on swisstopo at
  // all — a Ybrig region download reported 59.9 KB a tile against an
  // estimate priced at 50 KB, and the promise the readout makes is that
  // the real number comes in UNDER it.
  //
  // Measured 2026-09-08 by fetching real tiles, not modelled. The
  // project's own ``build_region_blob`` expanded all 149 CH regions into
  // their real 36,511 tile coordinates; 400 of those were sampled at
  // random and each fetched from swisstopo (both sources) and OpenFreeMap
  // — 1,200 requests, zero failures, and the true geographic and per-zoom
  // mix (z10 464, z11 956, z12 2,452, z13 7,412, z14 25,227) rather than a
  // handful of town-centre tiles, which are the densest in any area.
  //
  //   source            mean     p50     p95      max
  //   openfreemap       25.2 KB  17.1    76.0     186.3
  //   swisstopo base    48.6 KB  42.9    98.8     190.2
  //   swisstopo relief  73.1 KB  38.2    236.0    572.3
  //   swisstopo/source  60.8 KB  40.8    171.0    572.3
  //
  // The Ybrig download trace says 59.9 KB per swisstopo tile. The sample
  // says 60.8. Two independent methods agreeing to 1.5% is what made a
  // full 4.5 GB download of every region unnecessary.
  //
  // What the constant has to bound is a DOWNLOAD's mean, not the fattest
  // tile: a download averages hundreds of tiles, so only small areas carry
  // real variance. Bootstrapped from the sample at the real CH region
  // sizes (min 56 tiles, median 181, max 2,816), the worst-region p99 is
  // 34.7 KB for OpenFreeMap (at 56 tiles; 30.3 at 181, 26.4 at 2,816) and
  // 85.5 KB per source for swisstopo (74.1 / 63.9). Each constant below
  // clears its own p99. That is also why 72 KB was REJECTED for swisstopo
  // even though it sits well above the 60.8 KB mean — a small region would
  // exceed it about 1% of the time, and "up to" would be false again.
  //
  // OpenFreeMap is no longer a map choice (SNOW-1615), so it has no entry
  // here: a leftover ``openfreemap_liberty`` key falls to the 50 KB
  // fallback, which IS its measured value, and the OpenStreetMap tile the
  // Winter map draws past the border is priced by
  // ``BEYOND_OSM_BYTES_PER_TILE``. It is deliberately ABSENT from
  // ``BASEMAP_HOST_KEYS`` below too: its origin is deployment-dependent
  // (``OPENFREEMAP_STYLE_URL``, config/settings/base.py, and staging
  // self-hosts at tiles.snowdesk-data.info — docs/runbooks/
  // self-hosted-tiles.md), so there is no host to match on. It resolves
  // through the fallback instead, and the fallback's 50 KB IS its measured
  // value. Do not "complete" the host table with an origin staging does
  // not use.
  var BYTES_PER_TILE_BY_BASEMAP = {
    // Measured, see above: 60.8 KB per source over two sources, worst-region
    // p99 85.5 KB per source. Charged per source by ``sourceScaledMb``.
    //
    // 96 KB clears that p99 by 12%, and the margin is DELIBERATE, not a
    // rounded measurement: the readout promises an upper bound, and a
    // re-measurement is free to nudge p99 up a little. Anything that
    // re-measures should move this constant to keep a comparable margin
    // rather than shave it to the new p99 — the test asserts only
    // ``> 85.5 * 1024``, so eroding the headroom to nothing stays green
    // right up until the promise is false again.
    swisstopo_winter: 96 * 1024,
    // Same tile sources as winter — the two styles differ only in paint.
    swisstopo_light: 96 * 1024,
    // PROVISIONAL. Only CH region geometry exists in the local fixture, so
    // there was no French region set to run the stratified sample against.
    // This is a crude four-point sample (weighted mean ~52 KB) scaled by the
    // same worst-region factor the CH bootstrap produced. Generous rather
    // than accurate; nothing is blocked by it, because it already sits well
    // above the measurement. Replace it by re-running the same stratified
    // method against real FR region geometry, or against a real download
    // trace.
    ign_plan: 96 * 1024,
    // PROVISIONAL, on the same footing as ign_plan: a crude four-point
    // sample (~85 KB, with a fat z10 tail — one tile came back at 782 KB)
    // scaled by the CH worst-region factor. Replace it the same way.
    basemap_at: 144 * 1024,
  };

  // SNOW-868: host fragment → the basemap key whose per-tile figure prices
  // it. Matched against a tile source's URL TEMPLATE, never against the
  // picker — see ``basemapKeyForTileSources`` for why that distinction is
  // load-bearing. OpenFreeMap is deliberately absent; see the table above.
  var BASEMAP_HOST_KEYS = [
    ['.geo.admin.ch', 'swisstopo_winter'],
    ['data.geopf.fr', 'ign_plan'],
    ['wien.gv.at', 'basemap_at'],
  ];

  // Mirrors apps/regions/services/basemap_tiles.py::DOWNLOAD_DOCUMENTS_MB —
  // the style, sprite, TileJSON and promoted glyphs a run writes into the
  // bucket beside its tiles, which the estimate used to ignore entirely.
  // An allowance rather than a prediction: see that constant's comment for
  // the measured split and for why the glyph half cannot be predicted from
  // a bbox.
  var DOWNLOAD_DOCUMENTS_MB = 2;

  // SNOW-1072: what one terrain-class tile costs (the 256 px PNGs the
  // terrain filter paints from — tiles.snowdesk-data.info/terrain-class/).
  // The tileset averages ~88 kB a tile; charged at 88 KiB, which sits just
  // above that so the "up to" figure stays an upper bound. CH-4115
  // (Martigny–Verbier, 278 km²) is ~130 class tiles, so ~11 MB. A 204
  // (no data, or outside z12-14) is a few hundred bytes of headers and is
  // charged the same — an estimate that over-reads, never under.
  var TERRAIN_CLASS_BYTES_PER_TILE = 88 * 1024;

  // SNOW-1728: what one steepest-ground-within-40-m tile costs (the 256 px
  // greyscale PNGs of tiles.snowdesk-data.info/terrain-msa/). Sampled on
  // 23 Dec 2026 over Verbier, Davos and Grindelwald: about 48 KB at z12,
  // 41 KB at z13 and 24 KB at z14, so 26-30 KB a tile over an area's
  // z12-14. Charged at 32 KiB, above all three.
  var TERRAIN_MSA_BYTES_PER_TILE = 32 * 1024;

  // SNOW-1453: what one elevation tile costs (the 512 px Terrarium tiles
  // the 3D map's terrain is drawn from — tiles.snowdesk-data.info/dem/).
  // Sampled on 6 Nov 2026: five Alpine points at each of z10-14 came out
  // at 125-195 KB, a mean of about 155 KB. Charged at 192 KiB, above the
  // whole sample, so the "up to" figure stays an upper bound. A median
  // Swiss region (181 basemap tiles) needs ~60 of them: ~11.5 MB charged,
  // ~9 MB real.
  var ELEVATION_BYTES_PER_TILE = 192 * 1024;

  // SNOW-1453: the zoom band an area's elevation tiles are pinned over,
  // and the shallowest of the parents added above it. The mesh reads the
  // elevation about two zooms below the map (map_3d_core.prefetchDemTiles)
  // and the hillshade one below, so z13 serves the mesh to map z15 and the
  // shading to z14, the basemap download's own ceiling. The z7-9 parents
  // are 3-4 tiles, and let MapLibre draw coarse relief past the area's
  // edge rather than flat ground.
  var ELEVATION_BAND = [10, 13];
  var ELEVATION_PARENT_MIN_ZOOM = 7;

  // SNOW-1453 review: the basemap 3D is drawn on. Mirrors
  // map_view_core.js's BASEMAP_KEY (a test holds the two together): entering
  // 3D swaps to it, so offline 3D can draw only where an area's download
  // pinned THAT basemap's tiles and documents. Elevation tiles are pinned,
  // stamped, priced and expected only for an area downloaded on it.
  var ELEVATION_BASEMAP_KEY = 'swisstopo_winter';

  // SNOW-1453: how much of a frame's band ``terrainScaledBytesPerTile``
  // charges an elevation tile against. The elevation band stops one zoom
  // short of the basemap's z14, and each zoom has about a quarter of the
  // next one's tiles, so z10-13 is about a quarter of a z10-14 frame's
  // tiles. Measured on a frame at the ceiling (~1,000 tiles) it is 0.27
  // with the parents; a third keeps the charge above that, the safe
  // direction for a ceiling.
  var ELEVATION_BAND_SHARE = 1 / 3;

  // The FALLBACK ceiling, used only when the device cannot say what it can
  // hold. The real ceiling is ``deviceCeilingMb`` below: how large one
  // download may be is a question about the device it lands on, so a
  // constant is the wrong kind of answer — it either refuses a download a
  // phone had room for, or lets one through that it did not.
  //
  // Mirrors apps/regions/services/basemap_tiles.py::DOWNLOAD_CEILING_MB,
  // which is that module's only ceiling: the server has no view of a
  // device, so the ``over_ceiling`` flag it stores on a region row is
  // advisory and the client decides for itself.
  var DOWNLOAD_CEILING_MB = 200;

  // SNOW-856: the zoom band the SHARED BASE LAYER covers. An area
  // download pins ``MICRO_BAND`` (z10-14) over its own ground; this pins a
  // shallow band over the whole map, once per basemap, for every area to
  // share.
  //
  // The gap this closes: the map's camera goes down to z4
  // (``MIN_ZOOM``, static/js/map.js), a download's floor is z10, and
  // nothing precached a basemap tile at any zoom
  // (``PRECACHE_URLS = [OFFLINE_FALLBACK, RESET_SCRIPT]``, static/js/sw.js).
  // So an offline reader who zoomed out fell off the edge of every area
  // they owned. That was invisible until SNOW-854 closed the
  // unclassified-cross-origin leak — before it, those tiles were quietly
  // fetched over a connection the user had told the app not to spend, and
  // the map drew.
  //
  // **The band is a function of the BASEMAP'S EXTENT, not a global
  // constant (SNOW-868).** This is the DEFAULT — what an unknown basemap
  // gets — and it is OpenFreeMap's, because a band's cost is set by how
  // much ground the style covers, and the default basemap covers the
  // world while the other three cover one country each.
  //
  // The history reads like a flip-flop and is not one. SNOW-856 shipped
  // z0-9, so the base layer would abut ``MICRO_BAND``'s z10 floor with no
  // gap. SNOW-863 trimmed it to z0-7 for everything, having measured the
  // default basemap. SNOW-868 measured the OTHER THREE and found the
  // ruling was right for OpenFreeMap and was never a statement about a
  // national style. z8+z9 over each basemap's own extent:
  //
  //   openfreemap_liberty   33.4 + 88.0 MB  = 121 MB   (140 + 486 tiles,
  //                                                     Alps-wide)
  //   swisstopo (both srcs)  1.4 +  3.0 MB  = 4.4 MB   (CH)
  //   ign_plan               2.1 +  2.3 MB  = 4.4 MB   (FR)
  //   basemap_at            ~3.2 + ~4.1 MB  = ~7.3 MB  (AT)
  //
  // The OpenFreeMap figure independently reproduces the 123 MB the
  // SNOW-863 comment carried, which is what makes the other three
  // trustworthy. 121 MB is a quarter of the standing 500 MB budget spent
  // before a single area is downloaded; 4.4 MB is not a price, it is a
  // rounding error, and it buys the seam away for every Swiss, French and
  // Austrian reader.
  //
  // **Do not restore the gap for the DEFAULT basemap on tidiness
  // grounds.** The two-level gap costs nothing the reader can see there:
  // MapLibre renders the nearest cached ancestor for a tile it does not
  // hold (``findLoadedParent``), so z8 and z9 draw from the stored z7 tile
  // — softer, never blank, which is the whole promise. That same mechanism
  // is what makes the map draw coarsely outside a download's ground
  // (SNOW-856's accepted trade), so this is not a new behaviour to reason
  // about, just the same one over two more levels. Anything below z10 is
  // context; detail is the area download's job, and 121 MB is not worth
  // paying to be able to say the numbers touch.
  //
  // No ``basemap_tiles.py`` counterpart, and it needs none: the base
  // layer's extent is the CAMERA's, which is a client-side constraint the
  // server has no view of.
  var BASE_LAYER_BAND = [0, 7];

  // SNOW-868: the band per basemap, defaulting to ``BASE_LAYER_BAND``
  // above for anything not listed. The national styles close the seam
  // because closing it costs them 4.4 to 7.3 MB. OpenFreeMap was listed
  // explicitly at the default until SNOW-1615 retired it as a choice; a
  // leftover key still gets the default. The Winter map's z0-9, under the
  // camera floor of z4 (``MIN_ZOOM`` in map.js), is what lets a Swiss area
  // downloaded on it zoom out offline without going blank.
  var BASE_LAYER_BANDS = {
    swisstopo_winter: [0, 9],
    swisstopo_light: [0, 9],
    ign_plan: [0, 9],
    basemap_at: [0, 9],
  };

  /**
   * The base layer's zoom band for one basemap (SNOW-868).
   *
   * @param {string} [basemapKey] A ``BASEMAP_STYLES`` key. Omitted or
   *   unknown yields ``BASE_LAYER_BAND``, the default — the conservative
   *   direction, since the default is the CHEAPEST band and an unknown
   *   basemap is one whose extent nothing here has measured.
   * @returns {number[]} ``[minZ, maxZ]``.
   */
  function baseLayerBand(basemapKey) {
    var band = BASE_LAYER_BANDS[basemapKey];
    return band || BASE_LAYER_BAND;
  }


  // Kilometres in a degree of latitude. Equirectangular, and deliberately
  // the same figure `map_drop_zone.js` draws its ring with — the circle on
  // screen and the tiles fetched under it have to agree with each other
  // more than either has to be geodesic.
  var KM_PER_DEGREE_LAT = 111.32;

  // SNOW-568: the fraction of the origin's REMAINING storage quota a
  // single download may claim. Client-only — no basemap_tiles.py twin.
  // Half leaves room for the shell cache, the passive basemap cache the
  // user's ordinary browsing keeps filling, IndexedDB, and the mutation
  // queue, none of which stop growing because a download is in flight.
  var STORAGE_HEADROOM_FACTOR = 0.5;

  // SNOW-586: the standing budget across every pinned area, in megabytes.
  // Client-only — see the module header's "third client-only group" note
  // for why this must never gain a basemap_tiles.py counterpart.
  // Overridable per device via meta:app's basemap.budgetMb
  // (static/js/map.js's basemapDownloadBudgetBytes); SNOW-588 changes
  // that row, not this constant.
  var DOWNLOAD_BUDGET_MB = 500;

  // SNOW-586: the Cache Storage name prefix every per-area pinned bucket
  // shares. Mirrored as FOUR separate literals — this one, static/js/sw.js's
  // BASEMAP_PINNED_CACHE_PREFIX, static/js/map.js's own
  // BASEMAP_PINNED_CACHE_PREFIX, and static/js/map_layer_sync_status.js's
  // PINNED_BASEMAP_CACHE_PREFIX — because a page script, a worker script,
  // and this dependency-free core can't share one constant across those
  // load-context boundaries. tests/js/test_basemap_download_core.js's
  // round-trip assertion (areaIdForRegion / pinnedCacheName) only checks
  // THIS module's own internal consistency — that pinnedCacheName always
  // returns PINNED_CACHE_PREFIX + areaId — it does not and cannot compare
  // against the other three files' copies. Cross-file agreement is a
  // review discipline, not an enforced mechanism, the same convention
  // basemap_tiles.py's shared golden vector documents for the Python↔JS
  // tile math (see that module's own comment): a reviewer changing one
  // copy of this prefix is responsible for checking whether the other
  // three need the same change.
  var PINNED_CACHE_PREFIX = 'snowdesk-basemap-pinned-';

  // SNOW-586: originally "the fixed area id for the one custom-area
  // download". SNOW-635 lets more than one exist, so this is now a
  // RESERVED legacy id only — the area a pre-SNOW-635 device already had
  // downloaded keeps it (see this module's header for why: Cache Storage
  // has no rename). Never mint this for a NEW area (generateCustomAreaId
  // never returns it) and never compare an id against it directly to mean
  // "is this a custom area" (use isCustomAreaId).
  var CUSTOM_AREA_ID = 'custom';

  /**
   * A fresh id for a new custom-area download.
   *
   * SNOW-635: every confirmed custom-area download mints its own id rather
   * than sharing the single ``CUSTOM_AREA_ID`` — that single id is why a
   * second download silently replaced the first before this ticket. The
   * ``crypto.randomUUID`` fallback mirrors ``mutation_queue.js``'s
   * ``_mintIdempotencyKey`` (and, ultimately, ``db.js``'s ``_randomHex``)
   * for the rare runtime without it.
   *
   * @returns {string}
   */
  function generateCustomAreaId() {
    try {
      if (typeof crypto !== 'undefined' && crypto.randomUUID) {
        return 'custom-' + crypto.randomUUID();
      }
      var bytes = new Uint8Array(16);
      crypto.getRandomValues(bytes);
      var out = '';
      for (var i = 0; i < bytes.length; i++) {
        out += bytes[i].toString(16).padStart(2, '0');
      }
      return 'custom-' + out;
    } catch (_e) {
      // No crypto at all — a low-entropy but still-unique-enough value so
      // the download keeps working rather than throwing.
      return (
        'custom-' + Date.now().toString(16) + '-' + Math.floor(Math.random() * 1e9).toString(16)
      );
    }
  }

  /**
   * Whether ``areaId`` names a custom-area download.
   *
   * SNOW-635: true for the legacy ``CUSTOM_AREA_ID`` (a pre-SNOW-635
   * device's one area, migrated in place — see ``CUSTOM_AREA_ID``'s own
   * comment) OR any id ``generateCustomAreaId`` mints. Every caller that
   * used to test ``areaId === CUSTOM_AREA_ID`` to mean "is this a custom
   * area" goes through this instead, so the ``'custom-<uuid>'`` shape
   * stays private to this module — mirrors how ``areaIdForRegion``'s
   * ``'region-'`` prefix is never parsed out of an id elsewhere either.
   *
   * @param {string} areaId
   * @returns {boolean}
   */
  function isCustomAreaId(areaId) {
    return areaId === CUSTOM_AREA_ID || (typeof areaId === 'string' && areaId.indexOf('custom-') === 0);
  }

  // SNOW-847: the glyph ranges a download pins, for every fontstack the
  // style declares. A FIXED set, not one derived from the style or probed
  // against the host — both alternatives were measured on 2026-09-09 and
  // neither works:
  //
  //   - Derivation from the STYLE is impossible without decoding the
  //     area's own vector tiles, since a style says which fonts its labels
  //     use but never which codepoints.
  //   - Derivation from the HOST is impossible because every one of the
  //     four basemaps answers HTTP 200 for all 256 ranges. An unpublished
  //     range is a tiny stub (29-45 bytes; 627 on OpenFreeMap), not a 404,
  //     so only the BODY SIZE distinguishes "has glyphs" from "has none" —
  //     and finding that out costs the whole download. OpenFreeMap's
  //     ``Noto Sans Regular`` is 33.7 MB across the full space (it carries
  //     CJK), so "fetch what the host publishes" is ~100 MB for that style
  //     against a 37 MB region download.
  //
  // So: the blocks Alpine labels actually draw from, fixed here. Latin-1
  // through Latin Extended-B and combining diacritics (0-1023), Latin
  // Extended Additional (7680-7935), and General Punctuation through
  // Mathematical Operators (8192-8959) — the last of which is what the
  // 2026-09-08 staging trace caught missing as
  // ``Frutiger Neue Condensed Regular/8192-8447``: en dashes, primes,
  // vulgar fractions and arrows are ordinary furniture on a map, and the
  // ``0-1023`` set this ticket originally proposed would not have fetched
  // them.
  //
  // Measured cost of this set across EVERY fontstack each style declares:
  // swisstopo 0.81 MB, IGN 1.49 MB, OpenFreeMap 1.83 MB, basemap.at
  // 2.11 MB. Against a 37 MB region download that is 2-6%. Widening it to
  // cover Cyrillic, Greek Extended and the geometric-shape blocks was
  // costed at 4.12 MB worst case and declined: an Alpine region download
  // renders Latin-script labels, so those bytes buy coverage nothing on
  // the page asks for.
  //
  // A range a style's fonts do not publish still costs one request and the
  // stub's few dozen bytes. That is the price of not decoding tiles, and
  // it is paid once per download.
  var GLYPH_RANGES = Object.freeze([
    '0-255',
    '256-511',
    '512-767',
    '768-1023',
    '7680-7935',
    '8192-8447',
    '8448-8703',
    '8704-8959',
  ]);

  // MapLibre style-expression operators. An array whose head is one of
  // these is an EXPRESSION, so its head is an operator name and its tail
  // holds operands — never a fontstack. Used by ``collectFontstacks``
  // below to tell ``["Frutiger Neue Regular"]`` (a fontstack) from
  // ``["get", "class"]`` (a property read whose operand is NOT a font).
  //
  // Getting this wrong in either direction is silent: too narrow and real
  // fontstacks are missed, so those labels ship unlabelled offline — the
  // failure this ticket exists to fix. Too wide and property names are
  // fetched as if they were fonts, which 404s harmlessly but pollutes the
  // record's deps with URLs no probe can ever satisfy, so the area reads
  // ``incomplete`` for good.
  var STYLE_EXPRESSION_OPS = Object.freeze([
    'array', 'at', 'boolean', 'case', 'coalesce', 'collator', 'concat', 'downcase',
    'feature-state', 'format', 'geometry-type', 'get', 'has', 'id', 'image', 'in',
    'index-of', 'interpolate', 'interpolate-hcl', 'interpolate-lab', 'length', 'let',
    'literal', 'match', 'number', 'number-format', 'object', 'properties',
    'resolved-locale', 'slice', 'step', 'string', 'to-boolean', 'to-color',
    'to-number', 'to-string', 'typeof', 'upcase', 'var', 'zoom',
    'all', 'any', '!', '==', '!=', '<', '<=', '>', '>=',
  ]);

  /**
   * Collect font names out of one ``text-font`` value.
   *
   * SNOW-847: ``text-font`` is not always a plain array of names. In the
   * swisstopo winter style two of the five fontstacks appear ONLY inside a
   * ``["match", ["get", "class"], …]`` expression, as
   * ``["literal", ["Frutiger Neue Condensed Medium"]]`` — a scan that reads
   * only array-valued ``text-font`` misses them, and the towns and lake
   * elevations they label ship without glyphs.
   *
   * The walk is deliberately conservative about what counts as a font:
   * a ``literal``'s array payload, or a plain all-string array that is not
   * itself an expression. Anything else is descended into rather than
   * collected, so operator names and property reads never reach the URL
   * list.
   *
   * @param {*} node A ``text-font`` value or any sub-expression of one.
   * @param {Set<string>} out Accumulator, mutated in place.
   * @returns {void}
   */
  function collectFontstacks(node, out) {
    // A BARE string is never a fontstack here. It is a `match` label, or a
    // `get`'s property name — collecting it is how an earlier version of
    // this walk returned `class`, `town` and `lake_elevation` alongside the
    // real fonts. A fontstack is always an ARRAY of names, whether written
    // literally or wrapped in `["literal", …]`; the one place a bare string
    // is accepted is a top-level `text-font`, handled by `styleFontstacks`.
    if (!Array.isArray(node) || node.length === 0) return;
    var head = node[0];
    var i;
    if (head === 'literal') {
      for (i = 1; i < node.length; i += 1) {
        var payload = node[i];
        if (Array.isArray(payload)) {
          for (var j = 0; j < payload.length; j += 1) {
            if (typeof payload[j] === 'string') out.add(payload[j]);
          }
        } else if (typeof payload === 'string') {
          out.add(payload);
        }
      }
      return;
    }
    if (typeof head === 'string' && STYLE_EXPRESSION_OPS.indexOf(head) !== -1) {
      for (i = 1; i < node.length; i += 1) collectFontstacks(node[i], out);
      return;
    }
    var allStrings = true;
    for (i = 0; i < node.length; i += 1) {
      if (typeof node[i] !== 'string') {
        allStrings = false;
        break;
      }
    }
    if (allStrings) {
      for (i = 0; i < node.length; i += 1) out.add(node[i]);
      return;
    }
    for (i = 0; i < node.length; i += 1) collectFontstacks(node[i], out);
  }

  /**
   * Every fontstack a style's layers can ask for, sorted.
   *
   * SNOW-847. Sorted so the URL list a run fetches — and therefore the
   * ``deps`` it records — is stable across runs of the same style, which
   * is what lets a later probe compare the two by value.
   *
   * @param {Object | null | undefined} style A MapLibre style object, as
   *   ``map.getStyle()`` returns it.
   * @returns {string[]} Empty for a style with no layers or no labels.
   */
  function styleFontstacks(style) {
    var out = new Set();
    var layers = style && Array.isArray(style.layers) ? style.layers : [];
    for (var i = 0; i < layers.length; i += 1) {
      var layout = layers[i] && layers[i].layout;
      if (!layout) continue;
      var textFont = layout['text-font'];
      if (textFont === undefined || textFont === null) continue;
      if (typeof textFont === 'string') {
        // Not valid MapLibre, but a style that ships one would otherwise
        // lose the font silently. Only accepted at the TOP level — see
        // `collectFontstacks` for why a bare string inside an expression is
        // not a font.
        out.add(textFont);
        continue;
      }
      collectFontstacks(textFont, out);
    }
    return Array.from(out).sort();
  }

  /**
   * Every glyph URL a download should pin for ``style``.
   *
   * SNOW-847: the cross product of the style's declared fontstacks and
   * ``GLYPH_RANGES``, substituted into the style's own ``glyphs`` template.
   * Fed into the run's URL list so glyphs are FETCHED by the download
   * rather than promoted out of the passive cache — see ``GLYPH_RANGES``
   * for why the range set is fixed, and ``sw.js``'s ``_promoteGlyphs`` for
   * what promotion still covers.
   *
   * The fontstack is percent-encoded, matching what MapLibre requests: the
   * names carry spaces, and a pinned entry keyed on an unencoded URL is one
   * nothing will ever look up.
   *
   * @param {Object | null | undefined} style A MapLibre style object.
   * @returns {string[]} Empty when the style declares no ``glyphs``
   *   template or no fontstacks — both of which mean "nothing to pin",
   *   never "not yet known".
   */
  function glyphURLs(style) {
    var urls = [];
    var template = style && typeof style.glyphs === 'string' ? style.glyphs : '';
    if (!template) return urls;
    var stacks = styleFontstacks(style);
    for (var i = 0; i < stacks.length; i += 1) {
      var encoded = encodeURIComponent(stacks[i]);
      for (var j = 0; j < GLYPH_RANGES.length; j += 1) {
        urls.push(template.replace('{fontstack}', encoded).replace('{range}', GLYPH_RANGES[j]));
      }
    }
    return urls;
  }

  /**
   * Every terrain-class tile URL a download should pin for ``blob``.
   *
   * SNOW-1072: the terrain filter (SNOW-978) paints from these — each
   * pixel carries a height, an aspect octant and a slope band — so an area
   * that holds the basemap but not these has a filter, and since SNOW-1073
   * a slope layer, that goes blank offline. They replaced the swisstopo
   * slope raster SNOW-692 pinned. The same superset rule as every other tile
   * family: walk the blob's own row spans (the area's ground, already the
   * superset of what the map will request there), then drop what the class
   * tileset itself cannot answer for:
   *
   *   - **its coverage rectangle** (``COVERAGE_BOUNDS``,
   *     terrain_filter_core.js) — the same rectangle the live layer's
   *     source declares, so the download never asks for a tile MapLibre
   *     would not;
   *   - **its coverage outline** (``coverage``, terrain_filter_core.js's
   *     ``tileInCoverage``, SNOW-1459) — the class tiles reach the Alps as
   *     a polygon, not a box, so a tile inside the rectangle but outside
   *     the outline is never priced, pinned or expected;
   *   - **its zoom band** (``MIN_ZOOM``–``MAX_ZOOM``, 12–14) — the origin
   *     answers 204 outside it, and MapLibre overzooms z14 above, so a
   *     download band of z10–14 pins z12–14 here.
   *
   * The URL is built exactly as the filter's own fetch builds it
   * (``tileUrl``, terrain_filter_core.js: three ``replace`` calls on the
   * same template), because a pinned entry is found by its URL and a
   * mismatch of one character is a tile nothing ever reads.
   *
   * @param {string} template The class tileset's ``{z}/{x}/{y}`` template —
   *   ``#map[data-terrain-class-tile-url]``.
   * @param {Object | null | undefined} blob The download blob, for its ``z``
   *   row spans.
   * @param {number[] | null | undefined} bounds ``[west, south, east,
   *   north]`` the tileset covers. Omitted means no clip.
   * @param {number} minZ Shallowest zoom the tileset publishes, inclusive.
   * @param {number} maxZ Deepest zoom it publishes, inclusive.
   * @param {CoveragePredicate | null} [coverage] Whether the tileset covers
   *   a tile. Omitted, the ``bounds`` test alone decides.
   * @returns {string[]} Empty when the template, blob or rows are missing.
   */
  function terrainClassTileURLs(template, blob, bounds, minZ, maxZ, coverage) {
    var urls = [];
    if (!template) return urls;
    _eachOverlayTile(blob, bounds, minZ, maxZ, coverage, function (z, x, y) {
      urls.push(_overlayTileURL(template, z, x, y));
    });
    return urls;
  }

  /**
   * The terrain-class tiles ONE recorded area should hold (SNOW-1138).
   *
   * The pure half of ``map_basemap_downloads.js``'s
   * ``areaTerrainClassTileUrls``, moved here so a page with no map — the
   * ``/offline/`` report — can judge an opted-in area on its class tiles
   * by the same rule the Manage downloads sheet and the region roundel
   * apply. What stays map-side is only where the three page-level inputs
   * come from (the template off ``#map``, the rectangle and band off
   * ``pwaTerrainFilterCore``); everything that decides WHICH tiles is
   * here, once.
   *
   * Gated on the record's own ``terrain`` flag: an area downloaded without
   * the opt-in holds no class tiles and is never judged on them. A REGION
   * record carries the run's own ``z`` row spans; a CUSTOM area carries
   * ``bbox`` + ``band`` and no ``z``, so its blob is rebuilt through
   * ``buildBlob``, the same client-side twin that produced it.
   *
   * @param {Object | null | undefined} record A ``basemap.regions`` /
   *   ``basemap.customAreas`` entry, or a row carrying the same fields.
   * @param {string} template The class tileset's ``{z}/{x}/{y}`` template.
   * @param {number[] | null | undefined} bounds The tileset's rectangle.
   * @param {number} minZ Shallowest zoom it publishes, inclusive.
   * @param {number} maxZ Deepest zoom it publishes, inclusive.
   * @param {CoveragePredicate | null} [coverage] The tileset's outline
   *   (SNOW-1459). Omitted, the rectangle alone decides.
   * @returns {string[]} Empty for an area without terrain data, a missing
   *   template, or a record with no ground to rebuild.
   */
  function areaTerrainClassTileURLs(record, template, bounds, minZ, maxZ, coverage) {
    if (!record || !record.terrain || !template) return [];
    if (record.z) {
      return terrainClassTileURLs(template, { z: record.z }, bounds, minZ, maxZ, coverage);
    }
    var band = Array.isArray(record.band) ? record.band : null;
    if (!record.bbox || !band) return [];
    return terrainClassTileURLs(
      template,
      buildBlob(record.bbox, band[0], band[1]),
      bounds,
      minZ,
      maxZ,
      coverage,
    );
  }

  /**
   * How many terrain-class tiles ``terrainClassTileURLs`` would list.
   *
   * SNOW-1072. The size estimate needs the count, not the URLs, and the
   * custom-area readout recomputes it on every frame of a pan — so this
   * walks the same tiles without building a string for each.
   *
   * @param {Object | null | undefined} blob
   * @param {number[] | null | undefined} bounds
   * @param {number} minZ
   * @param {number} maxZ
   * @param {CoveragePredicate | null} [coverage] The tileset's outline
   *   (SNOW-1459). Omitted, the rectangle alone decides.
   * @returns {number}
   */
  function terrainClassTileCount(blob, bounds, minZ, maxZ, coverage) {
    var count = 0;
    _eachOverlayTile(blob, bounds, minZ, maxZ, coverage, function () {
      count += 1;
    });
    return count;
  }

  /**
   * What ``count`` terrain-class tiles cost, in megabytes, rounded up.
   *
   * SNOW-1072. Its own figure rather than folded into ``sourceScaledMb``,
   * because the readout states it on its own line: terrain data is an
   * opt-in, and the reader deciding whether to take it needs to see what
   * it adds.
   *
   * @param {number} count
   * @returns {number} 0 for no tiles.
   */
  function terrainClassMb(count) {
    var n = Number(count);
    if (!Number.isFinite(n) || n <= 0) return 0;
    return Math.ceil((n * TERRAIN_CLASS_BYTES_PER_TILE) / (1024 * 1024));
  }

  /**
   * What ``count`` steepest-ground-within-40-m tiles cost, in megabytes,
   * rounded up (SNOW-1728). The readouts fold it into the terrain figure.
   *
   * @param {number} count
   * @returns {number} 0 for no tiles.
   */
  function terrainMsaMb(count) {
    var n = Number(count);
    if (!Number.isFinite(n) || n <= 0) return 0;
    return Math.ceil((n * TERRAIN_MSA_BYTES_PER_TILE) / (1024 * 1024));
  }

  /**
   * The per-source tile price ``budgetScaleForBBox`` should size a frame
   * at, with terrain data included or not.
   *
   * SNOW-1072: the frame's ceiling has to hold the class tiles too, or a
   * frame drawn right up to the ceiling is over it the moment terrain data
   * is on. The frame model prices every tile in the band, so charging the
   * class tile against every one of them — z10 and z11 included, where the
   * tileset publishes nothing — over-states the cost. That is the safe
   * direction for a ceiling: the frame comes out a little smaller than it
   * strictly had to be, never larger. Divided by the source count because
   * ``budgetScaleForBBox`` multiplies the figure back by it, and a class
   * tile is fetched once per cell whatever the basemap.
   *
   * SNOW-1453: terrain data carries the elevation tiles too, where the page
   * pins them (``elevation``). Their share is ``ELEVATION_BAND_SHARE`` of
   * an elevation tile per frame tile, since the elevation band covers
   * about a quarter of the frame's tiles; see that constant.
   *
   * @param {number} bytesPerTile The basemap's own per-source figure.
   * @param {number} [sourceCount] Vector sources in the active style.
   * @param {boolean} [terrain] Whether terrain data is included.
   * @param {boolean} [elevation] Whether that terrain data includes the
   *   elevation tiles (the 3D map's DEM template is on the page).
   * @param {boolean} [msa] SNOW-1728: whether it includes the steepest
   *   ground within 40 m, one tile per class tile and so charged as one is.
   * @returns {number}
   */
  function terrainScaledBytesPerTile(bytesPerTile, sourceCount, terrain, elevation, msa) {
    var base =
      Number.isFinite(bytesPerTile) && bytesPerTile > 0 ? bytesPerTile : WORST_CASE_BYTES_PER_TILE;
    if (!terrain) return base;
    var sources = Number.isFinite(sourceCount) && sourceCount > 1 ? sourceCount : 1;
    var perCell =
      TERRAIN_CLASS_BYTES_PER_TILE +
      (elevation ? ELEVATION_BYTES_PER_TILE * ELEVATION_BAND_SHARE : 0) +
      (msa ? TERRAIN_MSA_BYTES_PER_TILE : 0);
    return base + perCell / sources;
  }

  /**
   * Call ``visit(z, x, y)`` for every elevation tile an area's blob implies.
   *
   * SNOW-1453. The blob's own z10-13 rows (``ELEVATION_BAND``), clipped to
   * ``bounds`` as the class tiles are, and then every one of their parents
   * from z9 up to ``ELEVATION_PARENT_MIN_ZOOM``, each once. The parents
   * come first, shallowest zoom first, so a run cut short still holds the
   * coarse relief. A parent of a tile inside ``bounds`` is inside it too,
   * so it needs no clip of its own.
   *
   * @param {Object | null | undefined} blob
   * @param {number[] | null | undefined} bounds Omitted means no clip.
   * @param {function(number, number, number): void} visit
   * @returns {void}
   */
  function _eachElevationTile(blob, bounds, visit) {
    var band = [];
    var parents = [];
    var seen = new Set();
    _eachOverlayTile(blob, bounds, ELEVATION_BAND[0], ELEVATION_BAND[1], null, function (z, x, y) {
      band.push([z, x, y]);
      for (var pz = ELEVATION_BAND[0] - 1; pz >= ELEVATION_PARENT_MIN_ZOOM; pz -= 1) {
        var shift = z - pz;
        var px = Math.floor(x / Math.pow(2, shift));
        var py = Math.floor(y / Math.pow(2, shift));
        var key = pz + '/' + px + '/' + py;
        if (seen.has(key)) continue;
        seen.add(key);
        parents.push([pz, px, py]);
      }
    });
    parents.sort(function (a, b) {
      return a[0] - b[0];
    });
    var all = parents.concat(band);
    for (var i = 0; i < all.length; i += 1) visit(all[i][0], all[i][1], all[i][2]);
  }

  /**
   * The elevation tile URLs one download blob implies (SNOW-1453).
   *
   * Built exactly as the 3D map's loader builds the URL it asks for
   * (``map_3d_core.tileUrl``: three ``replace`` calls on the same
   * template, which ``_overlayTileURL`` repeats character for character),
   * because a pinned entry is found by its URL.
   *
   * @param {string} template The elevation tiles' ``{z}/{x}/{y}`` template —
   *   ``#map-view-toggle[data-dem-tile-url]``.
   * @param {Object | null | undefined} blob The download blob, for its rows.
   * @param {number[] | null | undefined} bounds The elevation coverage
   *   (terrain_filter_core's ``SWISS_BOUNDS``). Omitted means no clip.
   * @returns {string[]} Empty without a template or rows.
   */
  function elevationTileURLs(template, blob, bounds) {
    var urls = [];
    if (!template) return urls;
    _eachElevationTile(blob, bounds, function (z, x, y) {
      urls.push(_overlayTileURL(template, z, x, y));
    });
    return urls;
  }

  /**
   * How many elevation tiles ``elevationTileURLs`` would list (SNOW-1453),
   * for the size readouts, which recompute on every frame of a pan.
   *
   * @param {Object | null | undefined} blob
   * @param {number[] | null | undefined} bounds
   * @returns {number}
   */
  function elevationTileCount(blob, bounds) {
    var count = 0;
    _eachElevationTile(blob, bounds, function () {
      count += 1;
    });
    return count;
  }

  /**
   * What ``count`` elevation tiles cost, in megabytes, rounded up
   * (SNOW-1453). The readouts fold it into the one terrain figure.
   *
   * @param {number} count
   * @returns {number} 0 for no tiles.
   */
  function elevationMb(count) {
    var n = Number(count);
    if (!Number.isFinite(n) || n <= 0) return 0;
    return Math.ceil((n * ELEVATION_BYTES_PER_TILE) / (1024 * 1024));
  }

  /**
   * Whether an area on ``basemapKey`` carries elevation tiles: only one
   * downloaded on the basemap 3D is drawn on (SNOW-1453 review).
   *
   * @param {string | null | undefined} basemapKey
   * @returns {boolean}
   */
  function elevationBasemap(basemapKey) {
    return basemapKey === ELEVATION_BASEMAP_KEY;
  }

  /**
   * The elevation tiles ONE recorded area should hold (SNOW-1453).
   *
   * The twin of ``areaTerrainClassTileURLs``, on the same gate: elevation
   * rides on the area's ``terrain`` flag, so an area downloaded without
   * terrain data is never judged on it. Derived from today's template, so
   * an area downloaded before elevation joined terrain data, or before a
   * seasonal ``<version>`` bump of the template, reads incomplete until a
   * sync fetches the tiles.
   *
   * @param {Object | null | undefined} record A ``basemap.regions`` /
   *   ``basemap.customAreas`` entry, or a row carrying the same fields.
   * @param {string} template The elevation tiles' ``{z}/{x}/{y}`` template.
   * @param {number[] | null | undefined} bounds The elevation coverage.
   * Only an area downloaded on the 3D basemap (``ELEVATION_BASEMAP_KEY``)
   * holds them: 3D cannot draw offline on any other area's tiles, so none
   * is pinned there, and none is expected.
   *
   * @returns {string[]} Empty for an area without terrain data, one on
   *   another basemap, a missing template, or a record with no ground to
   *   rebuild.
   */
  function areaElevationTileURLs(record, template, bounds) {
    if (!record || !record.terrain || !template) return [];
    if (!elevationBasemap(record.basemapKey)) return [];
    if (record.z) return elevationTileURLs(template, { z: record.z }, bounds);
    var band = Array.isArray(record.band) ? record.band : null;
    if (!record.bbox || !band) return [];
    return elevationTileURLs(template, buildBlob(record.bbox, band[0], band[1]), bounds);
  }

  /**
   * The boxes 3D may be drawn in offline: one per downloaded area whose
   * elevation tiles were fetched under today's template (SNOW-1453).
   *
   * A download or a sync that pinned every elevation tile stamps the
   * record ``elevation: <template>``. Only a stamp equal to ``template``
   * counts, so a seasonal ``<version>`` bump takes every area out until it
   * is synced, as its tiles would be missing. The box is ``areaBBox``'s,
   * from the record alone; nothing here reads the cache.
   *
   * @param {Array<Object> | null | undefined} records Downloaded areas
   *   (``pwaBasemapAreas.downloadedAreas()`` rows, or stored records).
   * @param {string} template Today's elevation template.
   * @returns {Array<[number, number, number, number]>}
   */
  function elevationAreaBoxes(records, template) {
    var boxes = [];
    if (!template || !Array.isArray(records)) return boxes;
    for (var i = 0; i < records.length; i += 1) {
      var record = records[i];
      if (!record || record.elevation !== template) continue;
      // The 3D view draws on the 3D basemap: an area on another basemap
      // holds none of its tiles, whatever its stamp says.
      if (!elevationBasemap(record.basemapKey)) continue;
      var box = areaBBox(record);
      if (box) boxes.push(box);
    }
    return boxes;
  }

  /**
   * Whether a tileset covers one tile — terrain_filter_core.js's
   * ``tileInCoverage`` for the class tiles (SNOW-1459).
   *
   * @callback CoveragePredicate
   * @param {number} z
   * @param {number} x
   * @param {number} y
   * @returns {boolean}
   */

  /**
   * Call ``visit(z, x, y)`` for every tile in ``blob``'s rows that sits in
   * ``[minZ, maxZ]``, overlaps ``bounds`` and, where one is given, passes
   * ``coverage``.
   *
   * The walk ``terrainClassTileURLs`` and ``terrainClassTileCount`` share
   * (SNOW-1072). The class tiles are pinned over the area's OWN ground, so
   * the walk follows the server-computed rows rather than doing tile maths
   * of its own, and clips to the rectangle and band the tileset publishes.
   * SNOW-692's swisstopo slope raster walked it too, until SNOW-1073
   * removed that layer.
   *
   * @param {Object | null | undefined} blob
   * @param {number[] | null | undefined} bounds Omitted means no clip.
   * @param {number} minZ Inclusive; ``-Infinity`` for no floor.
   * @param {number} maxZ Inclusive; a non-number means no ceiling.
   * @param {CoveragePredicate | null | undefined} coverage Tested after the
   *   rectangle, which is the cheap prefilter; omitted means no test.
   * @param {function(number, number, number): void} visit
   * @returns {void}
   */
  function _eachOverlayTile(blob, bounds, minZ, maxZ, coverage, visit) {
    if (!blob || !blob.z) return;
    var floor = typeof minZ === 'number' ? minZ : -Infinity;
    var ceiling = typeof maxZ === 'number' ? maxZ : Infinity;
    var rect = Array.isArray(bounds) && bounds.length === 4 ? bounds : null;
    var inside = typeof coverage === 'function' ? coverage : null;
    var zKeys = Object.keys(blob.z);
    for (var zi = 0; zi < zKeys.length; zi += 1) {
      var z = Number(zKeys[zi]);
      if (!Number.isFinite(z) || z < floor || z > ceiling) continue;
      var rows = zoomRows(blob.z[zKeys[zi]]);
      var yKeys = Object.keys(rows);
      for (var yi = 0; yi < yKeys.length; yi += 1) {
        var y = Number(yKeys[yi]);
        var span = rows[yKeys[yi]];
        for (var x = span[0]; x <= span[1]; x += 1) {
          if (rect && !_tileIntersectsBBox(z, x, y, rect)) continue;
          if (inside && !inside(z, x, y)) continue;
          visit(z, x, y);
        }
      }
    }
  }

  /**
   * One overlay tile's URL: the template with ``{z}``/``{x}``/``{y}``
   * substituted — the form the terrain filter's live fetch uses.
   *
   * @param {string} template
   * @param {number} z
   * @param {number} x
   * @param {number} y
   * @returns {string}
   */
  function _overlayTileURL(template, z, x, y) {
    return template
      .replace('{z}', String(z))
      .replace('{x}', String(x))
      .replace('{y}', String(y));
  }

  /**
   * Whether a tile's ground overlaps ``bbox``.
   *
   * SNOW-692. Overlap, not containment: a tile straddling the tileset's
   * edge carries real data on the inside and has to be fetched. Touching
   * edges count — a tile flush against the boundary is one the origin
   * still answers. The class tiles' outline is a separate test
   * (``coverage``, SNOW-1459); this is its rectangle prefilter.
   *
   * @param {number} z
   * @param {number} x
   * @param {number} y
   * @param {number[]} bbox ``[west, south, east, north]``.
   * @returns {boolean}
   */
  function _tileIntersectsBBox(z, x, y, bbox) {
    var tile = tileBounds(z, x, y);
    return tile[0] <= bbox[2] && tile[2] >= bbox[0] && tile[1] <= bbox[3] && tile[3] >= bbox[1];
  }

  /**
   * The area id for a region download.
   *
   * SNOW-586: formalises "area" as the unit a pinned cache bucket and a
   * budget record are both keyed on — region downloads previously had no
   * such id, only a bare ``region_id``.
   *
   * @param {string} regionId
   * @returns {string}
   */
  function areaIdForRegion(regionId) {
    return 'region-' + regionId;
  }

  /**
   * The region id ``areaId`` names, or ``''`` when it is not a region's.
   *
   * The inverse of ``areaIdForRegion``, kept beside it so the
   * ``region-<id>`` format is parsed in the one module that writes it. A
   * download that fails leaves its bucket and no record, and the bucket's
   * name is then the only thing that says which region it was: the
   * Downloads sheet reads it to name the row and to complete the download.
   *
   * @param {string} areaId
   * @returns {string}
   */
  function regionIdForArea(areaId) {
    const prefix = 'region-';
    if (typeof areaId !== 'string' || !areaId.startsWith(prefix)) return '';
    return areaId.slice(prefix.length);
  }

  /**
   * The Cache Storage name for ``areaId``'s pinned bucket.
   *
   * @param {string} areaId
   * @returns {string}
   */
  function pinnedCacheName(areaId) {
    return PINNED_CACHE_PREFIX + areaId;
  }

  /**
   * The area id for a basemap's shared base layer (SNOW-856).
   *
   * A THIRD id namespace beside ``region-`` and ``custom-``, and the
   * reason it is one rather than a flag on an existing area: the base
   * layer is not an area. It is shared by every area on the device, it
   * covers ground no area asked for, and it must survive the eviction of
   * the area whose download happened to fetch it. Giving it its own
   * ``PINNED_CACHE_PREFIX`` bucket buys all of that for free — the
   * worker's ``_searchPinnedBuckets`` walks every bucket under the
   * prefix, so the offline READ path needs no change whatsoever.
   *
   * Keyed by basemap rather than being a single global bucket because
   * the tiles are a specific style's: a device holding areas under both
   * swisstopo and OpenFreeMap needs both base layers, and neither can
   * answer for the other.
   *
   * @param {string} basemapKey A ``settings.BASEMAP_STYLES`` key.
   * @returns {string}
   */
  function areaIdForBaseLayer(basemapKey) {
    return 'base-' + basemapKey;
  }

  /**
   * Whether ``areaId`` names a base layer rather than a user's area.
   *
   * Every surface that lists, sizes, evicts or reconciles "the areas on
   * this device" has to be able to tell the two apart — a base layer is
   * real bytes the user is spending, but it is not a download they chose
   * and must never be offered for deletion or picked as an eviction
   * candidate. Mirrors ``isCustomAreaId``'s shape so the ``'base-'``
   * prefix stays private to this module.
   *
   * @param {string} areaId
   * @returns {boolean}
   */
  function isBaseLayerAreaId(areaId) {
    return typeof areaId === 'string' && areaId.indexOf('base-') === 0;
  }

  /**
   * The basemap a base-layer area id belongs to (SNOW-863).
   *
   * The inverse of ``areaIdForBaseLayer``, and the only sanctioned way to
   * read a key back out of an id — the ``'base-'`` prefix stays private to
   * this module, exactly as ``'region-'`` and ``'custom-'`` do.
   *
   * It exists because the BUCKET has to be able to describe itself. A
   * base layer's ``meta:app`` record is written by the page after the
   * service worker's warm resolves, so a reader who closes the tab in
   * between is left with a complete bucket and no record — and before
   * this function the only thing that could name that bucket's basemap
   * was the record that is missing. The result was a row labelled with a
   * raw bucket id under "Unknown basemap", offering to delete the shared
   * overview map.
   *
   * @param {string} areaId
   * @returns {string} The ``settings.BASEMAP_STYLES`` key, or ``''`` for
   *   an id that is not a base layer's.
   */
  function baseLayerBasemapKey(areaId) {
    return isBaseLayerAreaId(areaId) ? areaId.slice('base-'.length) : '';
  }

  /**
   * The overlap of two ``[minLon, minLat, maxLon, maxLat]`` boxes.
   *
   * @param {number[]} a
   * @param {number[]} b
   * @returns {number[]|null} ``null`` when they do not overlap, or when
   *   either is not a well-formed 4-number box.
   */
  function intersectBBox(a, b) {
    const ok = (box) => Array.isArray(box) && box.length === 4 && box.every(Number.isFinite);
    if (!ok(a)) return null;
    if (!ok(b)) return a;
    const out = [
      Math.max(a[0], b[0]),
      Math.max(a[1], b[1]),
      Math.min(a[2], b[2]),
      Math.min(a[3], b[3]),
    ];
    return out[0] < out[2] && out[1] < out[3] ? out : null;
  }

  /**
   * The ground a basemap's base layer covers (SNOW-856).
   *
   * ``cameraBBox`` is the authority and ``styleBounds`` only ever
   * narrows it. That order is the whole design:
   *
   *   - The CAMERA bbox (``MAX_BOUNDS`` in static/js/map.js — passed in
   *     rather than duplicated here, so there is one definition of where
   *     this map can go) is what makes the layer SUFFICIENT. The reader
   *     cannot pan outside it, so a layer covering it cannot leave a hole.
   *   - The STYLE's declared bounds are what make it FINITE. Deriving the
   *     extent from those alone — the first design this ticket had —
   *     works for the three national styles and blows up on the default
   *     one: OpenFreeMap Liberty is global, and z0-9 worldwide is roughly
   *     350,000 tiles. Intersecting instead means a global style is
   *     bounded by the camera and a national one is bounded by its own
   *     coverage, and neither ever asks a provider for ground it does not
   *     serve.
   *
   * @param {number[]} cameraBBox ``[minLon, minLat, maxLon, maxLat]``.
   * @param {number[]|null|undefined} styleBounds The source's TileJSON
   *   ``bounds``, in the same order. Absent or malformed leaves
   *   ``cameraBBox`` unnarrowed — a style that declares no coverage is
   *   claiming all of it, and the camera is still a bound.
   * @returns {number[]|null} ``null`` when the style covers no part of
   *   the map's own extent, which is a style nothing here should be
   *   downloading a base layer for.
   */
  function baseLayerBBox(cameraBBox, styleBounds) {
    return intersectBBox(cameraBBox, styleBounds);
  }

  /**
   * The base layer's blob for one basemap (SNOW-856).
   *
   * Deliberately ``buildBlob`` rather than a bespoke shape: the result
   * is then interchangeable with a region's server-computed blob and a
   * custom area's locally-built one, so ``rangesToTileURLs``,
   * ``blobFullyCached`` and the byte estimate all work on it unchanged.
   * A rectangle is also the right shape here — unlike a region, there is
   * no boundary to clip to.
   *
   * @param {number[]} cameraBBox See ``baseLayerBBox``.
   * @param {number[]|null|undefined} styleBounds See ``baseLayerBBox``.
   * @param {string} [basemapKey] SNOW-868: whose band to build. Omitted
   *   keeps ``BASE_LAYER_BAND``, the default — see ``baseLayerBand``.
   * @returns {Object|null} ``null`` when there is no overlap.
   */
  function baseLayerBlob(cameraBBox, styleBounds, basemapKey) {
    const bbox = baseLayerBBox(cameraBBox, styleBounds);
    if (!bbox) return null;
    const band = baseLayerBand(basemapKey);
    return buildBlob(bbox, band[0], band[1]);
  }

  /**
   * Every tile URL a basemap's base layer needs (SNOW-856).
   *
   * One URL per tile PER SOURCE, each from the host MapLibre will
   * actually ask that source for — this goes through ``rangesToTileURLs``
   * precisely so the ``urls[(x + y) % urls.length]`` rotation is the same
   * one the area download and the live map both use. A base layer stored
   * under a host the map never asks is a bucket full of tiles that never
   * serve, which is the SNOW-843 failure repeated one layer down.
   *
   * @param {string | string[][]} spec The style's tile sources.
   * @param {number[]} cameraBBox See ``baseLayerBBox``.
   * @param {number[]|null|undefined} styleBounds See ``baseLayerBBox``.
   * @param {string} [basemapKey] SNOW-868: whose band to build. Omitted
   *   keeps ``BASE_LAYER_BAND``, the default — see ``baseLayerBand``.
   * @returns {string[]}
   */
  function baseLayerTileURLs(spec, cameraBBox, styleBounds, basemapKey) {
    const blob = baseLayerBlob(cameraBBox, styleBounds, basemapKey);
    return blob ? rangesToTileURLs(spec, blob) : [];
  }

  // SNOW-929: the tail every tile URL these styles emit has, and that no
  // document they emit has — ``/{z}/{x}/{y}.{ext}``, three numeric path
  // segments and a tile extension.
  //
  // Host-independent and path-only on purpose. The hosts rotate
  // (``tileURLForSource``), OpenFreeMap's tileset path carries a dated
  // build id that changes under us (``planet/20260906_080001_pt/…``), and
  // a tile may arrive with a query string or an API key appended — none of
  // which this can be allowed to care about. What it must get right is the
  // NEAR MISSES, which all fail on the numeric triple:
  //
  //   /fonts/Noto%20Sans%20Bold/0-255.pbf   glyph range — ``0-255`` is one
  //                                         segment, not three, and not a
  //                                         number
  //   /sprites/ofm_f384/ofm@2x.png          sprite — ``ofm@2x`` is not
  //   /styles/liberty                       style document — no extension
  //   /planet, /basemapvectorneu/root.json  TileJSON
  //
  // ``.jpg``/``.jpeg`` are here for completeness rather than for a basemap
  // this project ships: every current style serves ``.pbf``/``.mvt`` vector
  // tiles, and the natural-earth relief raster is ``.webp`` on our own
  // origin (snowdesk-tiles transcodes it) and ``.png`` on OpenFreeMap's —
  // and in any bucket pinned before the switch.
  const TILE_ENTRY_PATH = /\/\d+\/\d+\/\d+\.(?:pbf|mvt|png|webp|jpg|jpeg)$/i;

  /**
   * Whether ``url`` names a TILE rather than one of the documents that
   * draw it (SNOW-929).
   *
   * A pinned bucket holds both since SNOW-929 put the base layer's style,
   * TileJSON, sprite and glyph ranges in beside its tiles, so any check
   * over a bucket's contents now has to be able to tell the two apart.
   * The one that needs it is ``baseLayerStaleEntries`` below — see there
   * for what goes wrong if a document is judged as a tile.
   *
   * Decided from the PATH alone, so a query string, a fragment or an API
   * key never changes the answer — see ``TILE_ENTRY_PATH`` above for the
   * near misses this has to reject and why each one does.
   *
   * @param {string} url A cache entry's url, absolute or relative.
   * @returns {boolean} ``false`` for a non-string, an unparseable url, or
   *   anything without the numeric-triple tail — "not provably a tile",
   *   which every caller reads as "leave it alone".
   */
  function isTileEntryURL(url) {
    if (typeof url !== 'string' || !url) return false;
    try {
      // A base is supplied so a relative entry still parses to a path;
      // its host is never read, and an absolute url ignores it outright.
      return TILE_ENTRY_PATH.test(new URL(url, 'https://snowdesk.info').pathname);
    } catch (_e) {
      return false;
    }
  }

  /**
   * Which of a base-layer bucket's ``entries`` are tiles the current band
   * does not ask for (SNOW-929) — the pure half of the re-banding check.
   *
   * SNOW-863 evicts a base-layer bucket whole when it holds anything
   * outside the current band's url set, because SNOW-856 shipped z0-9 and
   * the default band is z0-7: without that migration every device that
   * ever ran the old band keeps its z8 and z9 tiles for good (they are a
   * superset, so the missing-url plan is empty and nothing re-warms).
   * That check lived inline in ``map_basemap_downloads.js`` and judged
   * EVERY entry.
   *
   * SNOW-929 put the documents that draw the band into the same bucket,
   * which ends that. Folding the document list into the expected set
   * instead would hand a provider the ability to bin a 21 MB band by
   * renaming a sprite path or adding a fontstack — the expected documents
   * are derived from the LIVE style, so they move whenever the provider
   * moves them, while the tile set is a pure function of band, camera and
   * style. So the judgement is tiles only, and a document the current
   * plan happens not to name is left exactly where it is: it is at worst
   * a few tens of kilobytes, and it may well be the thing making the
   * band renderable.
   *
   * Pure, exported and given a truth table of its own
   * (``tests/js/test_basemap_base_layer.js``) rather than staying inline,
   * because the cost of ``isTileEntryURL`` mis-reading a tile as a
   * document is silent: SNOW-863's migration would stop firing and the
   * oversized bucket would sit there with no path out short of a reset.
   *
   * @param {string[]} entries The bucket's entry urls, as
   *   ``cache.keys()`` reports them.
   * @param {Set<string> | string[]} expectedTiles Every tile url the
   *   current band asks for, in either shape — the same contract
   *   ``blobFullyCached`` and ``missingRenderDependencies`` take.
   * @returns {string[]} The stale tile entries, in the order given.
   *   ``[]`` for an empty or unusable bucket ("there is nothing to throw
   *   away") AND for an empty ``expectedTiles``: failing to enumerate the
   *   band must never read as evidence that everything on disk is stale.
   */
  function baseLayerStaleEntries(entries, expectedTiles) {
    if (!Array.isArray(entries) || entries.length === 0) return [];
    const wanted = expectedTiles instanceof Set ? expectedTiles : new Set(expectedTiles || []);
    if (!wanted.size) return [];
    const stale = [];
    for (const entry of entries) {
      if (!isTileEntryURL(entry)) continue;
      if (wanted.has(entry)) continue;
      stale.push(entry);
    }
    return stale;
  }

  /**
   * Decide whether an incoming download fits the standing budget and,
   * when it doesn't, which areas to evict (oldest first) to make it fit.
   *
   * SNOW-586: replaces the old pinned cache's entry-count FIFO trim,
   * which evicted individual cache ENTRIES with no notion of which
   * download they belonged to — perforating whichever area happened to
   * hold the oldest-inserted tiles. Evicting whole AREAS instead means a
   * download can only ever be entirely present or entirely gone.
   *
   * A re-download of an area already in ``areas`` (``incoming.id``
   * matches an existing entry) is treated as a REPLACEMENT: that entry's
   * bytes leave the standing total before the incoming run's bytes are
   * added back in, so re-downloading an area never counts its own old
   * copy against itself.
   *
   * ``incoming.bytes`` exceeding what the budget has left ONCE the
   * un-evictable floor is accounted for is refused outright
   * (``impossible: true``, ``evict: []``) rather than evicting every other
   * area and still failing — no amount of eviction could ever make it fit.
   *
   * SNOW-856: that floor is the shared base layers. They are counted in
   * the standing total (real disk) and excluded from the candidate list
   * (shared, and not the user's to be offered) — see the inline comment.
   *
   * @param {Array<{id: string, bytes: number, savedAt?: string}>} areas
   *   Areas currently on disk, most fields best-effort (a record with no
   *   usable ``bytes``/``savedAt`` is treated as ``0``/unset). May include
   *   ``base-`` entries, which this counts but never evicts.
   * @param {{id: string, bytes: number}} incoming The run being planned.
   * @param {number} budgetBytes The standing budget, in bytes.
   * @returns {{fits: boolean, impossible: boolean, evict: string[],
   *   projectedBytes: number}} ``fits`` is true only when the incoming run
   *   already sits under budget with NO eviction needed — the caller's
   *   "run unchanged" case. ``evict`` lists area ids in the order they
   *   should be removed; a caller only removing some of them (a
   *   cancelled confirm, say) doesn't need to know that, since none of
   *   this function's own state depends on it. ``projectedBytes`` is the
   *   standing total once the plan runs (or, in the ``impossible`` case,
   *   the standing total as it stands today, since nothing changes).
   */
  function planEviction(areas, incoming, budgetBytes) {
    const budget = Number(budgetBytes) || 0;
    const list = Array.isArray(areas) ? areas : [];
    const incomingId = incoming && incoming.id;
    const incomingBytes = Number((incoming && incoming.bytes) || 0);

    // The base layers are not in this arithmetic at all — not as
    // candidates, and (SNOW-XXX) not as bytes either.
    //
    // They were counted, on the reasoning that they are real disk and a
    // budget ignoring real disk is a lie. What that missed is WHOSE budget
    // it is. The z0-9 layer is the app's own map data: fetched once per
    // basemap, shared by every area, never chosen and never removable on
    // its own. Charging it to the user's download budget spends up to
    // 100 MB of a 500 MB allowance on something they cannot point at,
    // cannot delete, and did not ask for — and on a 200 MB budget it can
    // make their SECOND download impossible. It is accounted for where the
    // app's own storage is: the Reset local data summary in account
    // settings.
    //
    // It still goes when the last area under its basemap goes
    // (`evictBasemapAreas`), which is the only moment nothing needs it.
    const others = list.filter(
      (a) => a && a.id !== incomingId && !isBaseLayerAreaId(a.id),
    );
    const evictable = others;

    // Nothing un-evictable is left in the total now, so exhausting the
    // candidate list always leaves exactly the incoming run — which is the
    // guarantee this check restores from before SNOW-856.
    if (incomingBytes > budget) {
      const standing = others.reduce((sum, a) => sum + (Number(a.bytes) || 0), 0);
      return { fits: false, impossible: true, evict: [], projectedBytes: standing };
    }

    let total = others.reduce((sum, a) => sum + (Number(a.bytes) || 0), 0) + incomingBytes;

    if (total <= budget) {
      return { fits: true, impossible: false, evict: [], projectedBytes: total };
    }

    // Oldest savedAt first; id is a deterministic tiebreak for equal or
    // missing timestamps, so a re-run of the same standing set always
    // proposes the same eviction order.
    const sorted = evictable.slice().sort((a, b) => {
      const ta = Date.parse(a.savedAt) || 0;
      const tb = Date.parse(b.savedAt) || 0;
      if (ta !== tb) return ta - tb;
      return String(a.id).localeCompare(String(b.id));
    });
    const evict = [];
    for (const area of sorted) {
      if (total <= budget) break;
      total -= Number(area.bytes) || 0;
      evict.push(area.id);
    }
    return { fits: false, impossible: false, evict: evict, projectedBytes: total };
  }

  /**
   * Normalise one zoom level's ``z`` entry to ``{"<y>": [xmin, xmax]}``,
   * whichever of the two shapes it arrived in (SNOW-583).
   *
   * A full blob's ``z[zoom]`` is one of:
   *   - a 4-int rectangle ``[xmin, xmax, ymin, ymax]`` — ``buildBlob``'s
   *     own shape (the custom-area download, always a rectangle) and
   *     what a region response served from its stale window can still be
   *     (SNOW-902) — expanded here into one identical span per row.
   *   - an object ``{"<y>": [xmin, xmax]}`` — a clipped region blob's
   *     shape (``apps.regions.services.basemap_tiles.build_region_blob``),
   *     taken as given.
   *
   * Every consumer of a blob's ``z`` below (``rangesToTileURLs``,
   * ``tileCount``, ``tileGridPlan``, ``blobFullyCached``) routes through
   * this rather than assuming either shape directly.
   *
   * @param {number[] | Object<string, number[]> | undefined} zEntry
   * @returns {Object<string, [number, number]>}
   */
  function zoomRows(zEntry) {
    if (!zEntry) return {};
    if (Array.isArray(zEntry)) {
      const [xmin, xmax, ymin, ymax] = zEntry;
      const rows = {};
      for (let y = ymin; y <= ymax; y++) rows[String(y)] = [xmin, xmax];
      return rows;
    }
    return zEntry;
  }

  /**
   * Normalise a tile-source spec to ``string[][]`` — one entry per vector
   * source in the style, each holding that source's own URL templates
   * (SNOW-843).
   *
   * A basemap is not one tile URL. A style declares one or more vector
   * SOURCES (the swisstopo winter style has two: ``ch.swisstopo.relief.vt``
   * and ``ch.swisstopo.base.vt``), and each source can list SEVERAL URLs
   * that differ only by hostname, which MapLibre round-robins between per
   * tile. Everything downstream of here — the download's URL list, the
   * cached-tiles overlay, the done-probe — has to agree with MapLibre about
   * both, or the tiles land in the cache under keys nothing will ever ask
   * for. That is exactly the bug this shape exists to close: a download that
   * pinned ``tiles[0]`` of the FIRST source alone kept a fifth of one of the
   * two layers, and the map came up blank offline over a full bucket.
   *
   * Accepted inputs, so a record written before SNOW-843 still resolves:
   *
   *   - a plain string — one source, one URL: ``[[url]]``;
   *   - ``string[][]`` — the current shape, taken as given (empty inner
   *     lists dropped);
   *   - ``string[]`` — read as one single-URL source each, which is what a
   *     flat list of distinct templates means.
   *
   * @param {string | string[] | string[][] | null | undefined} spec
   * @returns {string[][]} Empty for anything unusable — every caller
   *   already treats "no sources" as "nothing to do".
   */
  function tileSources(spec) {
    if (!spec) return [];
    if (typeof spec === 'string') return [[spec]];
    if (!Array.isArray(spec)) return [];
    const out = [];
    for (const entry of spec) {
      if (typeof entry === 'string' && entry) {
        out.push([entry]);
      } else if (Array.isArray(entry)) {
        const urls = entry.filter((url) => typeof url === 'string' && url);
        if (urls.length) out.push(urls);
      }
    }
    return out;
  }

  /**
   * How many vector sources ``spec`` names — the factor by which one
   * tile's worth of ground costs more than a single-source style's
   * (SNOW-843).
   *
   * @param {string | string[] | string[][] | null | undefined} spec
   * @returns {number} ``0`` when nothing resolves.
   */
  function tileSourceCount(spec) {
    return tileSources(spec).length;
  }

  /**
   * A stable string identifying ``spec``, for the equality tests that used
   * to compare two template STRINGS (SNOW-843).
   *
   * Several callers ask "was this area downloaded under the basemap that is
   * on screen now?" — the download record's sources against the live
   * style's. With a string on both sides that was ``===``; with a nested
   * array it needs a canonical form, and this is it. A legacy string record
   * and a live single-source single-URL style still produce the same key, so
   * an OpenFreeMap area downloaded before this ticket keeps matching.
   *
   * @param {string | string[] | string[][] | null | undefined} spec
   * @returns {string} ``''`` when nothing resolves — never equal to a real
   *   key, which is what makes an unresolved style fail the comparison
   *   rather than accidentally matching everything.
   */
  function tileSourcesKey(spec) {
    const sources = tileSources(spec);
    if (!sources.length) return '';
    return JSON.stringify(sources);
  }

  /**
   * The URL one source serves tile ``(z, x, y)`` from — MapLibre's own
   * choice, not ours (SNOW-843).
   *
   * MapLibre picks ``urls[(x + y) % urls.length]`` (``CanonicalTileID.url``
   * in ``static/js/maplibre-gl.min.js``). A download that stored every tile
   * under ``urls[0]`` therefore matched only the tiles whose indices happen
   * to sum to a multiple of ``urls.length`` — one in five for swisstopo's
   * five ``vectortilesN.geo.admin.ch`` hosts. Mirroring the selection here
   * is what makes a pinned tile findable: Cache Storage matches on the whole
   * URL, so the hostname is part of the key.
   *
   * Kept honest by ``tests/js/test_basemap_download_core.js``, which asserts
   * the rotation against the same worked example the SNOW-843 trace showed.
   *
   * @param {string[]} urls One source's URL templates, in style order.
   * @param {number} z
   * @param {number} x
   * @param {number} y
   * @returns {string}
   */
  function tileURLForSource(urls, z, x, y) {
    const template = urls.length === 1 ? urls[0] : urls[(x + y) % urls.length];
    return template
      .replace('{z}', String(z))
      .replace('{x}', String(x))
      .replace('{y}', String(y));
  }

  /**
   * Every URL one tile needs — one per source (SNOW-843).
   *
   * @param {string[][]} sources Normalised by ``tileSources``.
   * @param {number} z
   * @param {number} x
   * @param {number} y
   * @returns {string[]}
   */
  function tileURLs(sources, z, x, y) {
    const urls = [];
    for (const source of sources) urls.push(tileURLForSource(source, z, x, y));
    return urls;
  }

  /**
   * Which basemap's per-tile figure prices ``spec`` (SNOW-868).
   *
   * Resolved from the source template's HOST, deliberately, and NOT from
   * ``activeBasemapKey()``. That function reads the picker's DOM, which
   * ``map_basemap_picker.js`` updates synchronously on click — so between
   * the click and MapLibre finishing ``setStyle()`` it LEADS the render,
   * while ``activeBasemapTileSources`` still returns the outgoing style's
   * templates. Its own comment (``map_basemap_downloads.js``) says that
   * mismatch is harmless precisely because it is display-only and nothing
   * there feeds a decision. Pricing off it would end that guarantee, and in
   * that window would apply the incoming basemap's constant to the outgoing
   * basemap's tiles. Matching the host instead makes the estimate a
   * function of what will actually be fetched.
   *
   * The key returned is a PRICING representative, not an identity. Both
   * swisstopo styles serve from the same ``vectortilesN.geo.admin.ch``
   * hosts, so the host cannot tell winter from light — harmless only
   * because the table gives both the same figure. Do not read this as
   * "which basemap is on screen"; ``activeBasemapKey`` answers that, and
   * ``baseLayerBasemapKey`` answers it for a stored area.
   *
   * @param {string | string[] | string[][] | null | undefined} spec
   * @returns {string} ``''`` when no host matches — including OpenFreeMap,
   *   whose origin is deployment-dependent (see ``BYTES_PER_TILE_BY_BASEMAP``).
   */
  function basemapKeyForTileSources(spec) {
    const sources = tileSources(spec);
    for (const source of sources) {
      for (const url of source) {
        for (const [fragment, key] of BASEMAP_HOST_KEYS) {
          if (url.indexOf(fragment) !== -1) return key;
        }
      }
    }
    return '';
  }

  /**
   * What one tile of ``key``'s basemap costs, in bytes (SNOW-868).
   *
   * @param {string} key A ``BASEMAP_STYLES`` key.
   * @returns {number} ``WORST_CASE_BYTES_PER_TILE`` for an unknown key —
   *   which is also OpenFreeMap's own measured figure, so the default
   *   basemap is priced correctly by the fallback.
   */
  function bytesPerTileForBasemap(key) {
    const bytes = BYTES_PER_TILE_BY_BASEMAP[key];
    return Number.isFinite(bytes) ? bytes : WORST_CASE_BYTES_PER_TILE;
  }

  /**
   * What one tile costs for the style ``spec`` describes (SNOW-868) — the
   * composition of ``basemapKeyForTileSources`` and
   * ``bytesPerTileForBasemap``, and what the two frame-sizing call sites
   * pass to ``budgetScaleForBBox``.
   *
   * @param {string | string[] | string[][] | null | undefined} spec
   * @returns {number} Bytes per tile PER SOURCE.
   */
  function bytesPerTileForSources(spec) {
    return bytesPerTileForBasemap(basemapKeyForTileSources(spec));
  }

  /**
   * What a blob costs on the basemap ``spec`` describes, in megabytes
   * (SNOW-843, re-based per basemap by SNOW-868).
   *
   * A blob's ``mb`` is computed per TILE at ``WORST_CASE_BYTES_PER_TILE`` —
   * server-side for a region, ``buildBlob`` for a custom area — and neither
   * knows which basemap will be fetched. Two things follow from that, and
   * this is where both are corrected:
   *
   *   - a multi-source style fetches one tile per source per cell, so it
   *     costs a multiple of the ground (SNOW-843); and
   *   - a national style's tiles are simply fatter than the default
   *     basemap's — 60.8 KB against 25.2 measured — so the same tile count
   *     costs more (SNOW-868). See ``BYTES_PER_TILE_BY_BASEMAP``.
   *
   * Given ``count`` this recomputes from the tile count rather than scaling
   * ``mb``, because ``mb`` already has ``DOWNLOAD_DOCUMENTS_MB`` folded in
   * and scaling it would inflate the allowance too — the pre-SNOW-868 code
   * charged the documents once PER SOURCE. Every blob carries ``count``
   * (``{band, count, mb, over_ceiling, centre_tile, z}``, and it is one of
   * ``basemap_tiles._SUMMARY_KEYS``), so the ``mb``-only path below is a
   * fallback for a caller holding nothing but the number.
   *
   * @param {number} mb The blob's own per-tile estimate.
   * @param {string | string[] | string[][] | null | undefined} spec
   * @param {number} [count] The blob's tile count, when the caller has it.
   * @returns {number} ``mb`` unchanged when the style is UNRESOLVED — an
   *   unknown basemap must not inflate an estimate on a guess. Note this is
   *   an unresolved-spec test, not the single-source one it was before
   *   SNOW-868: a single-source NATIONAL style (ign_plan, basemap_at) still
   *   costs more than the fallback and must be priced.
   */
  function sourceScaledMb(mb, spec, count) {
    const sources = tileSourceCount(spec);
    if (!Number.isFinite(mb) || sources <= 0) return mb;
    const bytesPerTile = bytesPerTileForSources(spec);
    const bytesPerMb = 1024 * 1024;
    if (Number.isFinite(count) && count >= 0) {
      return Math.ceil((count * sources * bytesPerTile) / bytesPerMb) + DOWNLOAD_DOCUMENTS_MB;
    }
    // No count: scale the TILE half of ``mb`` only, then put the documents
    // allowance back. Exactly a no-op when the fallback figure applies to a
    // single-source style, which is the arithmetic ``buildBlob`` did.
    const tileMb = Math.max(0, mb - DOWNLOAD_DOCUMENTS_MB);
    return (
      Math.ceil((tileMb * sources * bytesPerTile) / WORST_CASE_BYTES_PER_TILE) +
      DOWNLOAD_DOCUMENTS_MB
    );
  }

  /**
   * Expand a full basemap_download blob's ``z`` ranges into tile URLs.
   *
   * SNOW-843: one URL per tile PER SOURCE, each from the host MapLibre will
   * ask that source for — see ``tileSources`` and ``tileURLForSource``.
   *
   * @param {string | string[][]} spec The style's tile sources — a
   *   ``{z}``/``{x}``/``{y}`` template string (one source, one host) or the
   *   ``string[][]`` shape ``tileSources`` normalises to.
   * @param {{z?: Object<string, number[] | Object<string, number[]>>}} blob
   *   The full blob — either fetched from
   *   ``/api/region-basemap-tiles/?id=...`` or built locally by
   *   ``buildBlob`` (``{band, count, mb, over_ceiling, centre_tile, z}``
   *   — see ``regions/services/basemap_tiles.py``'s module docstring).
   *   Each zoom's ``z[zoom]`` is either shape ``zoomRows`` accepts.
   * @returns {string[]}
   */
  function rangesToTileURLs(spec, blob) {
    const urls = [];
    const sources = tileSources(spec);
    if (!sources.length || !blob || !blob.z) return urls;
    for (const zKey of Object.keys(blob.z)) {
      const z = Number(zKey);
      const rows = zoomRows(blob.z[zKey]);
      for (const yKey of Object.keys(rows)) {
        const y = Number(yKey);
        const [xmin, xmax] = rows[yKey];
        for (let x = xmin; x <= xmax; x++) {
          for (const url of tileURLs(sources, z, x, y)) urls.push(url);
        }
      }
    }
    return urls;
  }


  /**
   * Web Mercator ``[x, y]`` tile indices for ``(lon, lat)`` at zoom ``z``.
   *
   * Deliberate re-port of ``basemap_tiles.lon_lat_to_tile`` — see the
   * module header above for why. Not clamped to the valid
   * ``[0, 2**z - 1]`` range; ``tileRangesForBBox`` clamps explicitly,
   * matching the Python.
   *
   * @param {number} lon Longitude in degrees.
   * @param {number} lat Latitude in degrees.
   * @param {number} z Zoom level.
   * @returns {[number, number]}
   */
  function lonLatToTile(lon, lat, z) {
    const n = Math.pow(2, z);
    const [wx, wy] = lonLatToWorld(lon, lat);
    return [Math.floor(wx * n), Math.floor(wy * n)];
  }

  /**
   * ``(lon, lat)`` as UNFLOORED Web Mercator world coordinates — the same
   * projection ``lonLatToTile`` floors, expressed as fractions of the
   * whole world in ``[0, 1]`` (x eastward from the antimeridian, y
   * southward from the north pole). Multiply by ``2**z`` for fractional
   * tile indices at zoom ``z``.
   *
   * Factored out of ``lonLatToTile`` (whose arithmetic it reproduces
   * operation-for-operation, so the golden vector is unaffected) because
   * ``budgetScaleForBBox`` below needs the projection WITHOUT the floor:
   * a rectangle's tile cost has to vary continuously with its size for
   * the frame to resize smoothly.
   *
   * @param {number} lon Longitude in degrees.
   * @param {number} lat Latitude in degrees.
   * @returns {[number, number]}
   */
  function lonLatToWorld(lon, lat) {
    const x = (lon + 180.0) / 360.0;
    const latRad = (lat * Math.PI) / 180.0;
    const y = (1.0 - Math.log(Math.tan(latRad) + 1.0 / Math.cos(latRad)) / Math.PI) / 2.0;
    return [x, y];
  }

  /**
   * Tile-index ranges covering ``bbox`` for every zoom in ``[minZ, maxZ]``.
   *
   * Deliberate re-port of ``basemap_tiles.tile_ranges``.
   *
   * @param {[number, number, number, number]} bbox ``[west, south, east,
   *   north]`` in degrees.
   * @param {number} minZ Shallowest zoom level (inclusive).
   * @param {number} maxZ Deepest zoom level (inclusive).
   * @returns {Object<string, [number, number, number, number]>}
   *   ``{"<z>": [xmin, xmax, ymin, ymax]}`` — one entry per zoom level,
   *   with indices clamped to the valid ``[0, 2**z - 1]`` range.
   */
  function tileRangesForBBox(bbox, minZ, maxZ) {
    const [west, south, east, north] = bbox;
    const ranges = {};
    for (let z = minZ; z <= maxZ; z++) {
      const [x0, y0] = lonLatToTile(west, north, z);
      const [x1, y1] = lonLatToTile(east, south, z);
      let xmin = Math.min(x0, x1);
      let xmax = Math.max(x0, x1);
      let ymin = Math.min(y0, y1);
      let ymax = Math.max(y0, y1);
      const maxIndex = Math.pow(2, z) - 1;
      xmin = Math.max(0, Math.min(xmin, maxIndex));
      xmax = Math.max(0, Math.min(xmax, maxIndex));
      ymin = Math.max(0, Math.min(ymin, maxIndex));
      ymax = Math.max(0, Math.min(ymax, maxIndex));
      ranges[String(z)] = [xmin, xmax, ymin, ymax];
    }
    return ranges;
  }

  /**
   * Total tile count across every zoom level in ``ranges``.
   *
   * Deliberate re-port of ``basemap_tiles.tile_count`` (rectangle
   * ranges) — but, via ``zoomRows``, also correct for a clipped region
   * blob's row-span ``z`` (SNOW-583's ``row_tile_count`` counterpart),
   * so one function serves both shapes.
   *
   * @param {Object<string, number[] | Object<string, number[]>>} ranges
   *   The ``{"<z>": ...}`` shape returned by ``tileRangesForBBox``, or a
   *   full blob's ``z``.
   * @returns {number}
   */
  function tileCount(ranges) {
    let total = 0;
    for (const key of Object.keys(ranges)) {
      const rows = zoomRows(ranges[key]);
      for (const y of Object.keys(rows)) {
        const [xmin, xmax] = rows[y];
        total += xmax - xmin + 1;
      }
    }
    return total;
  }

  /**
   * The tile at ``bbox``'s centre point, at zoom ``z``. Recorded on a
   * download's blob as ``centre_tile``; ``map.js``'s ``_probeDone`` reads
   * it back off the stored record rather than re-deriving a URL for it.
   *
   * Deliberate re-port of ``basemap_tiles.centre_tile``.
   *
   * @param {[number, number, number, number]} bbox ``[west, south, east,
   *   north]`` in degrees.
   * @param {number} z Zoom level — the download's detail floor
   *   (``MICRO_BAND[1]``).
   * @returns {{z: number, x: number, y: number}}
   */
  function centreTile(bbox, z) {
    const [west, south, east, north] = bbox;
    const centreLon = (west + east) / 2.0;
    const centreLat = (south + north) / 2.0;
    const [x, y] = lonLatToTile(centreLon, centreLat, z);
    return { z: z, x: x, y: y };
  }

  /**
   * Build the full download blob for ``bbox`` — the SAME shape
   * ``rangesToTileURLs`` consumes, and the same shape
   * ``/api/region-basemap-tiles/`` serves for a region download.
   *
   * Deliberate re-port of ``basemap_tiles.build_blob``.
   *
   * @param {[number, number, number, number]} bbox ``[west, south, east,
   *   north]`` in degrees.
   * @param {number} minZ The shallowest zoom level (``MICRO_BAND[0]``).
   * @param {number} maxZ The detail floor (``MICRO_BAND[1]``).
   * @returns {{band: [number, number], count: number, mb: number,
   *   over_ceiling: boolean, centre_tile: {z: number, x: number, y:
   *   number}, z: Object<string, number[]>}}
   */
  function buildBlob(bbox, minZ, maxZ, ceilingMb) {
    const ranges = tileRangesForBBox(bbox, minZ, maxZ);
    const count = tileCount(ranges);
    const totalBytes = count * WORST_CASE_BYTES_PER_TILE;
    // Plus the run's non-tile documents — see DOWNLOAD_DOCUMENTS_MB. Added
    // after the round-up so the two terms cannot both round the same
    // megabyte up.
    const mb = Math.ceil(totalBytes / (1024 * 1024)) + DOWNLOAD_DOCUMENTS_MB;
    return {
      band: [minZ, maxZ],
      count: count,
      mb: mb,
      over_ceiling: mb > resolveCeilingMb(ceilingMb),
      centre_tile: centreTile(bbox, maxZ),
      z: ranges,
    };
  }

  /**
   * Build a download blob for a CIRCLE rather than a box (hack mode).
   *
   * Same shape as ``buildBlob`` and interchangeable with it everywhere —
   * the ``z`` map is written as row spans (``{"<z>": {"<y>": [xmin,
   * xmax]}}``) instead of a rectangle, which every consumer already
   * handles: ``zoomRows`` normalises the two, and row spans are how a
   * REGION download clips its tiles to the region's boundary
   * (``basemap_tiles.build_region_blob``). This is the same trick against
   * a shape whose clipping needs no polygon maths.
   *
   * Why it is worth doing at all. The drop zone draws a circle, and a
   * circle is what the user chose; downloading its bounding box fetched a
   * fifth more tiles than they asked for and — the part that showed — drew
   * a SQUARE on the map afterwards. The downloaded-tiles overlay does not
   * render the stored bbox: it reads the real cached tiles out of Cache
   * Storage and draws one square per tile (``map.js``'s
   * ``refreshDownloadedOverlay``), so the shape on screen is exactly the
   * shape of what was fetched. Clipping here is therefore the whole fix —
   * no overlay change, no new geometry to store.
   *
   * Per row, the widest part of the circle within that row's latitude band
   * is at the latitude NEAREST the centre (the band's own edge, or the
   * centre's latitude for the row containing it). Taking the span there
   * over-includes a tile whose corner clips the circle, which is the right
   * direction: a tile the circle touches is a tile the map will ask for.
   *
   * Equirectangular, matching ``map_drop_zone.js``'s own circle geometry —
   * the ring drawn on screen and the tiles fetched under it have to agree
   * with each other more than either has to be geodesic.
   *
   * Client-only, like ``budgetScaleForBBox``: the server never sizes one of
   * these, and there is no ``basemap_tiles.py`` twin to keep it honest
   * against.
   *
   * @param {number} lat Centre latitude.
   * @param {number} lon Centre longitude.
   * @param {number} radiusKm Radius in kilometres.
   * @param {number} minZ Shallowest zoom (inclusive).
   * @param {number} maxZ Detail floor (inclusive).
   * @param {number} [ceilingMb] What ``over_ceiling`` is measured against;
   *   defaults to ``DOWNLOAD_CEILING_MB``.
   * @returns {{band: [number, number], count: number, mb: number,
   *   over_ceiling: boolean, centre_tile: {z: number, x: number, y:
   *   number}, z: Object<string, Object<string, [number, number]>>}}
   */
  function circleBlob(lat, lon, radiusKm, minZ, maxZ, ceilingMb) {
    const latDelta = radiusKm / KM_PER_DEGREE_LAT;
    const bbox = [
      lon - radiusKm / (KM_PER_DEGREE_LAT * Math.cos((lat * Math.PI) / 180)),
      lat - latDelta,
      lon + radiusKm / (KM_PER_DEGREE_LAT * Math.cos((lat * Math.PI) / 180)),
      lat + latDelta,
    ];
    const ranges = {};
    let count = 0;
    for (let z = minZ; z <= maxZ; z++) {
      const [, southY] = lonLatToTile(bbox[0], bbox[1], z);
      const [, northY] = lonLatToTile(bbox[0], bbox[3], z);
      const rows = {};
      // Mercator tile y runs southward, so the north edge has the lower y.
      for (let y = northY; y <= southY; y++) {
        const [, tileSouth, , tileNorth] = tileBounds(z, 0, y);
        // The latitude in this row closest to the centre — where the
        // circle is at its widest within the row.
        const nearLat = Math.min(Math.max(lat, tileSouth), tileNorth);
        const dLatKm = Math.abs(nearLat - lat) * KM_PER_DEGREE_LAT;
        if (dLatKm > radiusKm) continue;
        const halfKm = Math.sqrt(radiusKm * radiusKm - dLatKm * dLatKm);
        const cos = Math.cos((nearLat * Math.PI) / 180);
        // A row at the pole would divide by ~0; nothing this control is for
        // goes there, and clamping is cheaper than reasoning about it.
        const halfLon = halfKm / (KM_PER_DEGREE_LAT * Math.max(cos, 1e-6));
        const [xmin] = lonLatToTile(lon - halfLon, nearLat, z);
        const [xmax] = lonLatToTile(lon + halfLon, nearLat, z);
        rows[String(y)] = [xmin, xmax];
        count += xmax - xmin + 1;
      }
      ranges[String(z)] = rows;
    }
    const mb =
      Math.ceil((count * WORST_CASE_BYTES_PER_TILE) / (1024 * 1024)) + DOWNLOAD_DOCUMENTS_MB;
    return {
      band: [minZ, maxZ],
      count: count,
      mb: mb,
      over_ceiling: mb > resolveCeilingMb(ceilingMb),
      centre_tile: centreTile(bbox, maxZ),
      z: ranges,
    };
  }

  /**
   * SNOW-1136: the drop-zone blob for a STORED box — ``circleBlob`` over the
   * circle ``bbox`` bounds.
   *
   * A drop zone's account row carries only its ``bbox`` and ``shape:
   * 'circle'``; no centre or radius is synced, because the box already
   * says both. ``map_drop_zone.js`` stores ``circleBBox(centre, radius)``,
   * which is ``radius / KM_PER_DEGREE_LAT`` degrees either side of the
   * centre in latitude — so the centre is the box's midpoint and the
   * radius is half its north–south extent, in the same equirectangular
   * arithmetic ``circleBlob`` itself uses. Restoring through this fetches
   * the same clipped tile set the drop fetched, not the box around it.
   *
   * @param {number[]} bbox ``[west, south, east, north]`` in (lon, lat).
   * @param {number} minZ Shallowest zoom (inclusive).
   * @param {number} maxZ Detail floor (inclusive).
   * @param {number} [ceilingMb] As ``circleBlob``.
   * @returns {ReturnType<typeof circleBlob>}
   */
  function circleBlobForBBox(bbox, minZ, maxZ, ceilingMb) {
    const lat = (bbox[1] + bbox[3]) / 2;
    const lon = (bbox[0] + bbox[2]) / 2;
    const radiusKm = ((bbox[3] - bbox[1]) / 2) * KM_PER_DEGREE_LAT;
    return circleBlob(lat, lon, radiusKm, minZ, maxZ, ceilingMb);
  }

  /**
   * The largest factor in ``[0, 1]`` by which ``bbox`` may be scaled
   * about its centre while a ``[minZ, maxZ]`` download of the result
   * still fits under ``DOWNLOAD_CEILING_MB``. ``1`` when ``bbox`` already
   * fits, so a caller can treat "1" as "no cap needed".
   *
   * Why closed-form rather than shrinking until ``buildBlob`` comes in
   * under the ceiling: ``buildBlob``'s count is a STEP function of the
   * box, because the tile indices are floored. Two boxes of identical
   * size sitting a few metres apart on the tile grid can differ by a
   * whole row and column of tiles, so inverting that count by search
   * returns a size that depends on where the box is, not just how big it
   * is — the framing rectangle then shimmers as the map pans beneath it
   * and stutters as it zooms (SNOW-566). This models the cost with the
   * floors removed, which makes the answer a smooth, monotone function of
   * the box alone.
   *
   * The model is a strict UPPER bound on the true count, so the box it
   * sizes never exceeds the ceiling. Per axis, a span of ``t`` fractional
   * tiles covers ``floor(a + t) - floor(a) + 1 < t + 2`` whole ones — so
   * summing ``(sx*2**z + 2) * (sy*2**z + 2)`` over the band bounds the
   * blob's count for scale ``s``, and setting that equal to the budget
   * leaves a quadratic in ``s`` to solve directly. Being an upper bound it
   * leaves roughly a tile's worth of headroom per axis (a few percent of
   * the ceiling) unspent, which is the price of a frame that resizes
   * smoothly — and cheap against a per-tile byte estimate that is itself
   * a worst case.
   *
   * Scaling is assumed to scale the ground footprint linearly, which is
   * exact for the un-pitched view this map is used in. Under pitch the
   * footprint grows faster than the frame does, so the linear model
   * OVER-states the cost of a shrunken frame — the answer stays under the
   * ceiling, it just leaves more headroom.
   *
   * @param {[number, number, number, number]} bbox ``[west, south, east,
   *   north]`` in degrees, at scale 1.
   * @param {number} minZ Shallowest zoom level (inclusive).
   * @param {number} maxZ Deepest zoom level (inclusive).
   * @param {number} [sourceCount] SNOW-843: how many vector sources the
   *   active style fetches per tile. A two-source style costs twice the
   *   ground, so the frame it may draw is the one whose HALVED tile budget
   *   still fits the ceiling. Defaults to 1 — the single-source case, and
   *   the shape the golden vector asserts.
   * @param {number} [ceilingMb] The ceiling to size against; defaults to
   *   ``DOWNLOAD_CEILING_MB``.
   * @param {number} [bytesPerTile] SNOW-868: what one tile of the active
   *   basemap costs, per source — ``bytesPerTileForSources``. Defaults to
   *   ``WORST_CASE_BYTES_PER_TILE``, which leaves the golden vector and
   *   the default basemap untouched.
   *
   *   This MUST move in step with ``sourceScaledMb``: sizing the frame at
   *   50 KB a tile while pricing the same box at 96 KB means the frame the
   *   control lets you draw is always over the ceiling, and
   *   ``map_custom_download.js``'s ``confirmBtn.disabled = overCeiling ||
   *   …`` then latches Download off for good on every national basemap.
   * @returns {number} A factor in ``(0, 1]``.
   */
  function budgetScaleForBBox(bbox, minZ, maxZ, sourceCount, ceilingMb, bytesPerTile) {
    const [west, south, east, north] = bbox;
    // Whole tiles, not MB: buildBlob rounds bytes UP to the next MB, so a
    // count at exactly this budget is the largest that still reports
    // ``mb <= ceiling``. The documents come off the ceiling first — they
    // are fetched whatever the area's size, so they are not part of what
    // scaling the box can trade away.
    const sources = Number.isFinite(sourceCount) && sourceCount > 1 ? sourceCount : 1;
    const tileBudgetMb = Math.max(1, resolveCeilingMb(ceilingMb) - DOWNLOAD_DOCUMENTS_MB);
    const perTile =
      Number.isFinite(bytesPerTile) && bytesPerTile > 0 ? bytesPerTile : WORST_CASE_BYTES_PER_TILE;
    const budget = (tileBudgetMb * 1024 * 1024) / (perTile * sources);
    // World-fraction spans. Longitude is linear in the projection and
    // latitude is not, hence the Mercator y difference rather than a
    // degree one.
    const spanX = Math.abs(east - west) / 360.0;
    const spanY = Math.abs(lonLatToWorld(west, south)[1] - lonLatToWorld(west, north)[1]);
    // Coefficients of the cost quadratic a*s^2 + b*s + c, summed over the
    // band: a from the two spans together, b from each span against the
    // per-axis slack, c from the slack alone (the cost of a box small
    // enough to be a point — one to four tiles at every level).
    let a = 0;
    let b = 0;
    let c = 0;
    for (let z = minZ; z <= maxZ; z++) {
      const n = Math.pow(2, z);
      a += spanX * n * spanY * n;
      b += 2 * (spanX * n + spanY * n);
      c += 4;
    }
    if (a + b + c <= budget) return 1;
    if (a <= 0) {
      // A degenerate (zero-area) box can only exceed the budget through
      // its slack term, which no amount of scaling removes.
      return b > 0 ? Math.max(0, Math.min(1, (budget - c) / b)) : 0;
    }
    const scale = (-b + Math.sqrt(b * b + 4 * a * (budget - c))) / (2 * a);
    return Math.max(0, Math.min(1, scale));
  }

  /**
   * SNOW-568: whether a download of ``mb`` megabytes fits in the origin's
   * remaining storage quota.
   *
   * Takes the already-resolved ``navigator.storage.estimate()`` result
   * rather than calling it, so this stays a pure function of its
   * arguments (and unit-testable without a Storage API).
   *
   * The estimate is deliberately conservative on both sides. ``mb`` is the
   * download's own worst case (``WORST_CASE_BYTES_PER_TILE`` per tile —
   * real vector tiles are far smaller), and it is required to fit inside
   * ``STORAGE_HEADROOM_FACTOR`` of what's left rather than all of it: a
   * browser starts evicting an origin's storage as it approaches the
   * quota, and an area download that lands exactly at the limit would be
   * the first thing evicted. Refusing early costs the user a smaller
   * frame; not refusing costs them a download that appears to succeed and
   * is gone by the time they are offline and need it.
   *
   * Returns true when the estimate is unusable (Storage API absent, or a
   * browser reporting no quota) — an unknown quota must not block a
   * download that would have worked. The run's own ``QuotaExceededError``
   * handling is the backstop for that case.
   *
   * @param {{quota?: number, usage?: number}|null|undefined} estimate
   * @param {number} mb Estimated download size in megabytes.
   * @returns {boolean}
   */
  /**
   * The largest download this device may hold, in megabytes.
   *
   * The ceiling, and the answer to "how big may one download be": as much
   * as the device can take. Nothing else about the app has an opinion —
   * an app-chosen cap either refuses a download a phone had room for, or
   * waves through one it did not, and only the device knows which.
   *
   * This is the exact inverse of ``hasStorageHeadroom`` below, deliberately
   * so: the largest ``mb`` that function will pass is the number this one
   * returns, which is what keeps the frame a user is offered and the
   * pre-flight that accepts it from ever disagreeing. ``STORAGE_HEADROOM_
   * FACTOR`` is not an app cap in disguise — it is the margin a browser
   * needs before it starts evicting the origin, and a download that lands
   * exactly at the quota is the first thing it takes back.
   *
   * Pure, like its inverse: takes the resolved estimate rather than calling
   * ``navigator.storage.estimate()``.
   *
   * Falls back to ``DOWNLOAD_CEILING_MB`` when the device will not say
   * (no Storage API, or a browser reporting no quota) — an unknown device
   * gets the old constant rather than an unbounded download.
   *
   * Floored at 1 MB: a device with nothing left yields a ceiling that no
   * area could ever meet, and every surface that reads this would have to
   * grow a second empty state to say so. The quota pre-flight refuses that
   * download on its own, with a message about storage, which is the honest
   * place for it.
   *
   * @param {{quota?: number, usage?: number}|null|undefined} estimate
   * @returns {number} Megabytes.
   */
  function deviceCeilingMb(estimate) {
    if (!estimate) return DOWNLOAD_CEILING_MB;
    const quota = Number(estimate.quota);
    const usage = Number(estimate.usage);
    if (!Number.isFinite(quota) || quota <= 0) return DOWNLOAD_CEILING_MB;
    if (!Number.isFinite(usage) || usage < 0) return DOWNLOAD_CEILING_MB;
    const free = Math.max(0, quota - usage) * STORAGE_HEADROOM_FACTOR;
    return Math.max(1, Math.floor(free / (1024 * 1024)));
  }

  /**
   * Read a caller-supplied ceiling, falling back to the constant.
   *
   * One place, so ``buildBlob`` and ``budgetScaleForBBox`` can never
   * disagree about what a missing, zero or nonsense ceiling means — the
   * frame a user is offered and the flag that disables the button are the
   * same question asked twice.
   *
   * @param {number|null|undefined} ceilingMb
   * @returns {number} Megabytes.
   */
  function resolveCeilingMb(ceilingMb) {
    const mb = Number(ceilingMb);
    return Number.isFinite(mb) && mb > 0 ? mb : DOWNLOAD_CEILING_MB;
  }

  function hasStorageHeadroom(estimate, mb) {
    if (!estimate) return true;
    const quota = Number(estimate.quota);
    const usage = Number(estimate.usage);
    if (!Number.isFinite(quota) || quota <= 0) return true;
    if (!Number.isFinite(usage) || usage < 0) return true;
    const needed = Number(mb) * 1024 * 1024;
    if (!Number.isFinite(needed) || needed <= 0) return true;
    return needed <= (quota - usage) * STORAGE_HEADROOM_FACTOR;
  }


  /**
   * ``bbox`` as a GeoJSON Polygon, wound anticlockwise from its
   * south-west corner and explicitly closed.
   *
   * @param {[number, number, number, number]} bbox ``[west, south, east,
   *   north]`` in degrees.
   * @returns {{type: string, coordinates: number[][][]}}
   */
  function bboxPolygon(bbox) {
    const [west, south, east, north] = bbox;
    return {
      type: 'Polygon',
      coordinates: [
        [
          [west, south],
          [east, south],
          [east, north],
          [west, north],
          [west, south],
        ],
      ],
    };
  }

  /**
   * Which tiles of ``cachedURLs`` belong to ``template``, as ``{z, x, y}``.
   *
   * The inverse of the substitution ``rangesToTileURLs`` performs: the
   * cache stores URLs, and the "cached tiles" overlay needs the tile
   * indices back so it can draw each one's footprint. Reading them out of
   * the URL is what makes the overlay honest — it renders what Cache
   * Storage actually holds, not what a download record claims.
   *
   * Matching is per-template, so switching basemap changes the answer:
   * tiles cached for one basemap's origin are genuinely not cached for
   * another's.
   *
   * The placeholder order is read from each template rather than assumed —
   * see ``_tileMatcher`` below.
   *
   * SNOW-843: a tile counts as cached only when EVERY source holds it. A
   * two-source style whose relief tiles are down but whose base tiles are
   * not has nothing usable on that ground, and a square drawn for it would
   * be the overlay telling the same lie the download record used to.
   *
   * @param {string | string[][]} spec The style's tile sources — a template
   *   string or the ``string[][]`` shape ``tileSources`` normalises to.
   * @param {Iterable<string>} cachedURLs URLs present in the cache.
   * @param {number} [zoom] Keep only tiles at this zoom. Omit for all of
   *   them — but note a download spans a whole band, so an unfiltered
   *   result overlaps itself five deep.
   * @returns {Array<{z: number, x: number, y: number}>}
   */
  function cachedTilesFromURLs(spec, cachedURLs, zoom) {
    const out = [];
    const sources = tileSources(spec);
    if (!sources.length || !cachedURLs) return out;
    // One matcher per URL of every source; a source whose templates are all
    // unusable can never be satisfied, so the whole answer is empty — the
    // same answer as "no tiles cached for this basemap".
    const matchers = [];
    for (const source of sources) {
      const forSource = [];
      for (const template of source) {
        const matcher = _tileMatcher(template);
        if (matcher) forSource.push(matcher);
      }
      if (!forSource.length) return out;
      matchers.push(forSource);
    }
    // key -> {tile, sources: Set<number>}: a tile is kept once every source
    // index has matched it.
    const seen = new Map();
    for (const url of cachedURLs) {
      for (let i = 0; i < matchers.length; i++) {
        for (const matcher of matchers[i]) {
          const tile = matcher(url);
          if (!tile) continue;
          if (typeof zoom === 'number' && tile.z !== zoom) continue;
          const key = tile.z + '/' + tile.x + '/' + tile.y;
          let entry = seen.get(key);
          if (!entry) {
            entry = { tile: tile, sources: new Set() };
            seen.set(key, entry);
          }
          entry.sources.add(i);
        }
      }
    }
    for (const entry of seen.values()) {
      if (entry.sources.size === matchers.length) out.push(entry.tile);
    }
    return out;
  }

  /**
   * A function reading ``{z, x, y}`` back out of a URL that ``template``
   * could have produced, or ``null`` for a template that cannot be turned
   * into a pattern at all.
   *
   * The placeholder ORDER is read from the template rather than assumed.
   * Most templates are ``{z}/{x}/{y}``, but an ESRI VectorTileServer source
   * is ``{z}/{y}/{x}`` (see ``map.js``'s style normalisation), and reading
   * those transposed would draw every square in the wrong place.
   *
   * @param {string} template
   * @returns {(function(string): ({z: number, x: number, y: number}|null))|null}
   */
  function _tileMatcher(template) {
    if (typeof template !== 'string' || !template) return null;
    const order = [];
    template.replace(/\{(z|x|y)\}/g, (match, key) => {
      order.push(key);
      return match;
    });
    if (order.length !== 3) return null;
    const pattern = template
      .replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
      .replace(/\\\{(z|x|y)\\\}/g, '(\\d+)');
    let re;
    try {
      re = new RegExp('^' + pattern + '$');
    } catch (_e) {
      return null;
    }
    return (url) => {
      const match = re.exec(url);
      if (!match) return null;
      const tile = {};
      for (let i = 0; i < order.length; i++) tile[order[i]] = Number(match[i + 1]);
      return tile;
    };
  }

  /**
   * The ``[west, south, east, north]`` bounds of one Web Mercator tile.
   *
   * The inverse of ``lonLatToTile``: that floors a projected position to
   * a tile index, this returns the ground the whole index covers. Round
   * tripping is therefore one-way-exact — ``lonLatToTile`` of any point
   * inside these bounds gives back ``(x, y)``, but the bounds are the
   * tile's full extent, not the point that produced it.
   *
   * Client-only, like the rest of the tile-grid group: the server
   * enumerates tile INDICES and never needs to know where they sit.
   *
   * @param {number} z Zoom level.
   * @param {number} x Tile x index.
   * @param {number} y Tile y index.
   * @returns {[number, number, number, number]} ``[west, south, east,
   *   north]`` in degrees.
   */
  function tileBounds(z, x, y) {
    const n = Math.pow(2, z);
    const west = (x / n) * 360.0 - 180.0;
    const east = ((x + 1) / n) * 360.0 - 180.0;
    // Mercator y runs southward, so y+1 is the SOUTHERN edge.
    const north = _mercatorYToLat(y / n);
    const south = _mercatorYToLat((y + 1) / n);
    return [west, south, east, north];
  }

  /**
   * A Web Mercator world y (``[0, 1]``, southward) back to a latitude.
   *
   * The inverse of ``lonLatToWorld``'s y term, factored out because
   * ``tileBounds`` needs it for both of a tile's horizontal edges.
   *
   * @param {number} y World y in ``[0, 1]``.
   * @returns {number} A latitude in degrees.
   */
  function _mercatorYToLat(y) {
    return (Math.atan(Math.sinh(Math.PI * (1 - 2 * y))) * 180) / Math.PI;
  }

  /* ------------------------------------------------------------------ *
   * SNOW-924: what an area's boundary CONTAINS.
   *
   * A download stopped at the tiles; everything else a user needs in the
   * field arrived only if they happened to tap the overlay that draws it.
   * These five functions answer "which bulletins and which weather sit
   * inside this area", and they are all here rather than in `map.js`
   * because they are pure functions of geometry — the same reason
   * `bboxPolygon` and `tileGridPlan` are.
   *
   * THE CONTRACT, and the reason this group looks cruder than it could:
   * inside the boundary, everything; outside, whatever happens to be
   * there. Under-fetching is the only defect — a bulletin the user needed
   * and does not have. Over-fetching is not: the content half is
   * kilobytes against a tile half measured in megabytes.
   *
   * So the tests below are RECTANGLES, and deliberately so. A rectangle
   * test can only ever select a SUPERSET of what true geometry would,
   * which is the correct side to fail on, and it costs no
   * point-in-polygon, no polygon clipping, no shared-edge or antimeridian
   * cases. `tests/js/test_basemap_download_core.js` pins the superset
   * property against real region boundaries; a future reader "fixing"
   * this into exact geometry would be trading a free over-selection for
   * a class of bug that leaves someone without a bulletin.
   * ------------------------------------------------------------------ */

  /**
   * The lon/lat box a GeoJSON Polygon or MultiPolygon covers.
   *
   * SNOW-924 moved this out of `map.js`, where it had been since SNOW-811
   * serving the region popup's fit and `pwaMapFocus.region()`. It is a
   * pure function of coordinates, so it belongs with the rest of the
   * geometry group; `map.js` keeps a one-line adapter because MapLibre's
   * `fitBounds` wants the nested `[[w, s], [e, n]]` pair while everything
   * here speaks the flat `[west, south, east, north]` this file uses
   * throughout.
   *
   * @param {Object|null} feature A GeoJSON Feature.
   * @returns {[number, number, number, number]|null} ``null`` for a
   *   feature with no usable geometry, which every caller reads as
   *   "cannot say" rather than "empty".
   */
  function featureBBox(feature) {
    const geometry = feature && feature.geometry;
    if (!geometry || !Array.isArray(geometry.coordinates)) return null;
    const rings =
      geometry.type === 'Polygon'
        ? geometry.coordinates
        : geometry.type === 'MultiPolygon'
          ? geometry.coordinates.flat()
          : null;
    if (!rings) return null;
    let w = Infinity;
    let s = Infinity;
    let e = -Infinity;
    let n = -Infinity;
    for (const ring of rings) {
      if (!Array.isArray(ring)) continue;
      for (const position of ring) {
        const lon = position && position[0];
        const lat = position && position[1];
        if (!Number.isFinite(lon) || !Number.isFinite(lat)) continue;
        if (lon < w) w = lon;
        if (lon > e) e = lon;
        if (lat < s) s = lat;
        if (lat > n) n = lat;
      }
    }
    return Number.isFinite(w) && Number.isFinite(s) ? [w, s, e, n] : null;
  }

  /**
   * The ground a blob's tile ranges cover, as a lon/lat box.
   *
   * The way to a rectangle for a REGION area, which stores none: SNOW-583
   * replaced a region record's `bbox` with `z`, the row spans its tiles
   * were clipped to, on the reasoning that the region id is the whole
   * definition. True for re-fetching it; not enough for asking what is
   * inside it, which is what this ticket needs.
   *
   * Reads the DEEPEST zoom present, matching `gridZoomFor`'s choice and
   * for the same reason — the finest tiles give the tightest box. Any
   * zoom would be safe, since they all cover the same ground and a
   * coarser one only over-states it; deepest is simply the least
   * over-inclusive answer still on the correct side of the contract.
   *
   * Goes through `zoomRows`, as everything walking a blob's `z` must, so
   * both the rectangle and the clipped row-span shapes work here.
   *
   * @param {Object|null} z A blob's ``z`` ranges.
   * @returns {[number, number, number, number]|null} ``null`` for ranges
   *   that yield no tiles.
   */
  function bboxFromZoomRanges(z) {
    if (!z || typeof z !== 'object') return null;
    const zooms = Object.keys(z)
      .map((key) => parseInt(key, 10))
      .filter(Number.isFinite);
    if (zooms.length === 0) return null;
    const zoom = Math.max(...zooms);
    const rows = zoomRows(z[String(zoom)] !== undefined ? z[String(zoom)] : z[zoom]);
    let minX = Infinity;
    let maxX = -Infinity;
    let minY = Infinity;
    let maxY = -Infinity;
    for (const key of Object.keys(rows || {})) {
      const y = parseInt(key, 10);
      const span = rows[key];
      if (!Number.isFinite(y) || !Array.isArray(span)) continue;
      if (y < minY) minY = y;
      if (y > maxY) maxY = y;
      if (span[0] < minX) minX = span[0];
      if (span[1] > maxX) maxX = span[1];
    }
    if (!Number.isFinite(minX) || !Number.isFinite(minY)) return null;
    // Mercator y runs southward, so the NORTHERN edge comes from the
    // smallest y and the southern from the largest.
    const [west, , , north] = tileBounds(zoom, minX, minY);
    const [, south, east] = tileBounds(zoom, maxX, maxY);
    return [west, south, east, north];
  }

  /**
   * The rectangle an area covers, from its stored record alone.
   *
   * Two area kinds, one answer. A custom or drop-zone area IS its `bbox`;
   * a region area has only `z`, so it goes through `bboxFromZoomRanges`.
   * Taking the stored box first matters beyond being cheaper: it is the
   * box the user actually framed, where the derived one is the tiles that
   * box happened to land on, which is a hair larger.
   *
   * @param {Object|null} area A stored area record, or anything carrying
   *   a `bbox` or a `z`.
   * @returns {[number, number, number, number]|null}
   */
  function areaBBox(area) {
    if (!area || typeof area !== 'object') return null;
    const stored = area.bbox;
    if (Array.isArray(stored) && stored.length === 4 && stored.every(Number.isFinite)) {
      return [stored[0], stored[1], stored[2], stored[3]];
    }
    return bboxFromZoomRanges(area.z);
  }

  // SNOW-1312: an ISO date key, the shape every day below is held in.
  const DATE_KEY_RE = /^\d{4}-\d{2}-\d{2}$/;
  const MS_PER_DAY = 86400000;

  // SNOW-1312: the one country map.js's boot asks the DATED ratings feed
  // for (`RATINGS_URL + '?d=' + day + '&country=ch'`, which map.html also
  // preloads). The other countries paint from their season payloads, which
  // the download already warms whole. The worker answers the feed on its
  // exact url, so the warmed url is built in the boot's own parameter order.
  const BOOT_RATINGS_COUNTRY = 'ch';

  // SNOW-1379: the problem-terrain feed the map paints the day's slopes
  // from — map.js's `refreshBulletinTerrainDay` asks for
  // `/api/problem-terrain/?d=<day>` and nothing else, and the worker
  // answers it offline on that exact url ('public-json'), so the warmed url
  // is built the same way, byte for byte.
  const PROBLEM_TERRAIN_URL = '/api/problem-terrain/';

  // SNOW-1379: the countries the terrain-class tiles cover, by the prefix
  // of a region id ("CH-4115" → "CH"). The same list as `TERRAIN_COUNTRIES`
  // in map_slopes_notice_core.js and apps/map/problem_terrain.py; held
  // here rather than imported because this core loads on pages that load
  // neither.
  const TERRAIN_COUNTRIES = Object.freeze(['CH']);

  /**
   * The days a download takes its content for: today and forward only
   * (SNOW-1312).
   *
   * "You're looking forward out in the field, not back" (Hugo,
   * 2026-10-30). Today's bulletin, tomorrow's once it is issued, and any
   * forecast day the pipeline already holds — `ceiling` is that last known
   * day, which the caller reads off the season ratings with
   * `pwaCalendarCore.latestKnownDate` (SNOW-927) so the evening issue is
   * picked up the moment it is published. SNOW-953's reach backwards is
   * gone: a past day is history, and the map no longer saves it.
   *
   * The day on screen joins the list only when it is today or later,
   * because a visitor who scrubbed to a forward day and then downloaded
   * meant that day; a past day on screen is not saved.
   *
   * Shared by the map's download and `/offline/`'s Update, so the two can
   * never save different days for the same area.
   *
   * @param {string} today The server's today, as an ISO key.
   * @param {string} [ceiling] The latest known day; today when absent,
   *   malformed or earlier.
   * @param {string|null} [onScreen] The day the map is showing.
   * @returns {string[]} ISO keys, oldest first; empty for an unreadable
   *   `today`.
   */
  function forwardContentDays(today, ceiling, onScreen) {
    if (typeof today !== 'string' || !DATE_KEY_RE.test(today)) return [];
    const todayMs = Date.parse(today);
    if (!Number.isFinite(todayMs)) return [];
    const end =
      typeof ceiling === 'string' && DATE_KEY_RE.test(ceiling) && ceiling > today
        ? ceiling
        : today;
    const endMs = Date.parse(end);
    const days = [];
    for (let ms = todayMs; ms <= endMs; ms += MS_PER_DAY) {
      days.push(new Date(ms).toISOString().slice(0, 10));
    }
    if (
      typeof onScreen === 'string' &&
      DATE_KEY_RE.test(onScreen) &&
      onScreen >= today &&
      !days.includes(onScreen)
    ) {
      days.push(onScreen);
      days.sort();
    }
    return days;
  }

  /**
   * One region sheet's url for one day (SNOW-1312).
   *
   * The map's own partial, `/partials/region-sheet/<id>/?d=<day>`, as
   * `map_region_sheet.js` asks for it: the id LOWERCASED (the view 301s
   * any other case) and `d` first. The sheet may add `r=` after it — the
   * reports cache-buster, SNOW-1295 — which the worker ignores when it
   * keys the entry, so the url warmed here is the key the offline read
   * looks up whatever `r` the sheet sends.
   *
   * @param {string} template A url carrying ``XX-0000``, as `#map`'s
   *   `data-region-sheet-url` does.
   * @param {string} regionId The region's EAWS id.
   * @param {string} day An ISO date key.
   * @returns {string}
   */
  function regionSheetURL(template, regionId, day) {
    return (
      template.replace('XX-0000', encodeURIComponent(String(regionId).toLowerCase())) +
      '?d=' +
      encodeURIComponent(day)
    );
  }

  /**
   * One resort's place-sheet url for one day (SNOW-1318).
   *
   * The map's own request, as `map_place_sheet.js` makes it: the slug in
   * place of the template's ``__SLUG__``, then `?d=<day>`. The worker
   * keeps the sheet under its path and `d` ('public-partial'), the key the
   * offline read looks up.
   *
   * @param {string} template A url carrying ``__SLUG__``, as `#map`'s
   *   `data-resort-sheet-url` does.
   * @param {string} slug The resort's slug.
   * @param {string} day An ISO date key.
   * @returns {string}
   */
  function resortSheetURL(template, slug, day) {
    return (
      template.replace('__SLUG__', encodeURIComponent(String(slug))) +
      '?d=' +
      encodeURIComponent(day)
    );
  }

  /**
   * The urls for what an area's boundary contains, from the server's answer.
   *
   * SNOW-953 replaced `areaContentPlan`, which made the SELECTION here —
   * walking `regions.geojson`'s features and testing each one's bounding
   * box against the area's. Doing that meant loading every country's
   * outlines first and awaiting them (SNOW-931), which is 764 KB over the
   * wire to discover roughly 55 KB of pages, on the thin connection the
   * whole feature exists to serve. `/api/area-content/` answers the same
   * question from the boundaries it already holds, in one small request,
   * and the failure mode SNOW-931 closed cannot recur — there is no
   * "which countries are loaded" state left for the answer to depend on.
   *
   * What stays here is the url composition, which is a client concern:
   * the day window comes from the caller (`forwardContentDays`: today to
   * the last published day, SNOW-1312), and the templates come from the
   * page's dataset.
   *
   * A bulletin URL is `/<region_id>/<slug>/<date>/`. The id is LOWERCASED
   * because `bulletin_detail` is wrapped in `@lowercase_region_id` and
   * 301s a mixed-case one — a redirect the service worker would cache as
   * the entry for a URL nothing ever requests again.
   *
   * SNOW-1312: and, per region and day, the map's region sheet
   * (`regionSheetURL`) — the body the sheet shows when a downloaded
   * region is tapped offline — and, per day, the dated ratings feed the
   * map boots its colours from (`?d=<day>&country=ch`). Each is a url
   * the run warms and tallies, so a sheet or a feed that fails to land
   * counts against the download exactly as a bulletin page does.
   *
   * SNOW-1318: and, per resort and day, the resort's place sheet
   * (`resortSheetURL`) — what a resort tapped offline opens. Tallied the
   * same way, so a resort sheet that fails to warm makes the download
   * short.
   *
   * SNOW-1379: and, per day, the problem-terrain feed the map paints the
   * day's slopes from (`/api/problem-terrain/?d=<day>`) — only for an area
   * downloaded WITH terrain tiles (`options.terrain`) whose regions
   * include one in a terrain country (`TERRAIN_COUNTRIES`, read off the
   * region ids the endpoint answered with). Without the tiles there is
   * nothing for the feed to paint on, and outside those countries the
   * feed describes no slope of the area's.
   *
   * A weather sheet is ONE URL per location, not one per day: a forward
   * `?date=` opens the same week as today's — today's row and the rows
   * after it (SNOW-1337) — and the day picker selects among them
   * client-side — see
   * `docs/decisions/weather-day-picker-is-a-selector-not-navigation.md`.
   * Fetching a URL per day would cache the same week seven times.
   *
   * SNOW-965: that one URL carries `?date=<weatherDay>` when the caller
   * names the day — today — because it is the URL the map's weather
   * sheet asks for (`map_weather_detail.js` always sends the map's day),
   * and the service worker serves a sheet offline on an EXACT match
   * only. An undated entry would be today's sheet stored under a key
   * nothing ever reads. See `weatherDetailURL`.
   *
   * @param {Object} options
   * @param {Array<{id?: string, slug?: string}>} [options.regions] The
   *   endpoint's `regions` list. Absent or empty yields no bulletins.
   * @param {Array<{short_id?: string}>} [options.weather] The endpoint's
   *   `weather` list.
   * @param {Array<{slug?: string}>} [options.resorts] SNOW-1318: the
   *   endpoint's `resorts` list.
   * @param {string[]} [options.days] Date keys to take a bulletin for,
   *   supplied by the caller from `forwardContentDays`, never from a
   *   clock in here.
   * @param {string} [options.weatherDetailTemplate] A URL carrying
   *   ``__SHORTID__``, as `#map`'s `data-weather-detail-url` does.
   * @param {string} [options.weatherDay] SNOW-965: the ISO day each sheet
   *   is taken for — today. Omitted, the sheets are undated.
   * @param {string} [options.regionSheetTemplate] SNOW-1312: a url
   *   carrying ``XX-0000``, as `#map`'s `data-region-sheet-url` does.
   *   Omitted, no region sheets.
   * @param {string} [options.resortSheetTemplate] SNOW-1318: a url
   *   carrying ``__SLUG__``, as `#map`'s `data-resort-sheet-url` does.
   *   Omitted, no resort sheets.
   * @param {string} [options.ratingsUrl] SNOW-1312: the ratings feed's
   *   base url (`/api/ratings/`). Omitted, no dated ratings.
   * @param {string} [options.subdivisionsUrl] SNOW-1529: the sub-level
   *   feed's base url (`/api/rating-subdivisions/`), dated per day like the
   *   ratings, which the map's boot asks for beside them. Omitted, none.
   * @param {boolean} [options.terrain] SNOW-1379: whether the area was
   *   downloaded with terrain tiles (the area record's `terrain`). Omitted
   *   or false, no problem-terrain feed.
   * @returns {{bulletinUrls: string[], weatherDetailUrls: string[],
   *   regionSheetUrls: string[], resortSheetUrls: string[],
   *   ratingsUrls: string[], subdivisionsUrls: string[],
   *   problemTerrainUrls: string[]}} Each list
   *   deduplicated and stable in the server's order, so a run's URL list
   *   is reproducible. The sheet, ratings and problem-terrain lists are
   *   empty without days.
   */
  function areaContentURLs(options) {
    const opts = options || {};
    const out = {
      bulletinUrls: [],
      weatherDetailUrls: [],
      regionSheetUrls: [],
      resortSheetUrls: [],
      ratingsUrls: [],
      subdivisionsUrls: [],
      problemTerrainUrls: [],
    };

    const days = Array.isArray(opts.days) ? Array.from(new Set(opts.days.filter(Boolean))) : [];
    const sheetTemplate = opts.regionSheetTemplate || '';
    const seenRegion = new Set();
    let inTerrainCountry = false;
    for (const region of opts.regions || []) {
      const regionId = region && region.id;
      const slug = region && region.slug;
      if (!regionId || !slug) continue;
      // Deduplicated on the LOWERCASED id: the url is lowercase, so two
      // spellings of one region would otherwise name one url twice.
      const key = String(regionId).toLowerCase();
      if (seenRegion.has(key)) continue;
      seenRegion.add(key);
      if (TERRAIN_COUNTRIES.includes(key.split('-')[0].toUpperCase())) inTerrainCountry = true;
      for (const day of days) {
        out.bulletinUrls.push('/' + key + '/' + slug + '/' + day + '/');
        if (sheetTemplate) out.regionSheetUrls.push(regionSheetURL(sheetTemplate, key, day));
      }
    }

    const resortTemplate = opts.resortSheetTemplate || '';
    if (resortTemplate) {
      const seenResort = new Set();
      for (const resort of opts.resorts || []) {
        const slug = resort && resort.slug;
        if (!slug || seenResort.has(slug)) continue;
        seenResort.add(slug);
        for (const day of days) out.resortSheetUrls.push(resortSheetURL(resortTemplate, slug, day));
      }
    }

    if (opts.ratingsUrl) {
      for (const day of days) {
        out.ratingsUrls.push(
          opts.ratingsUrl + '?d=' + encodeURIComponent(day) + '&country=' + BOOT_RATINGS_COUNTRY,
        );
      }
    }

    if (opts.subdivisionsUrl) {
      for (const day of days) {
        out.subdivisionsUrls.push(
          opts.subdivisionsUrl + '?d=' + encodeURIComponent(day) + '&country=' + BOOT_RATINGS_COUNTRY,
        );
      }
    }

    if (opts.terrain && inTerrainCountry) {
      for (const day of days) out.problemTerrainUrls.push(problemTerrainURL(day));
    }

    const template = opts.weatherDetailTemplate;
    if (template) {
      const seenLocation = new Set();
      for (const point of opts.weather || []) {
        const shortId = point && point.short_id;
        if (!shortId || seenLocation.has(shortId)) continue;
        seenLocation.add(shortId);
        out.weatherDetailUrls.push(weatherDetailURL(template, shortId, opts.weatherDay));
      }
    }

    return out;
  }

  /**
   * The problem-terrain feed's url for one day (SNOW-1379).
   *
   * The url map.js's `refreshBulletinTerrainDay` fetches —
   * `/api/problem-terrain/?d=<day>`, `d` alone — so the copy a download
   * warms is the one the worker finds offline.
   *
   * @param {string} day An ISO date key.
   * @returns {string}
   */
  function problemTerrainURL(day) {
    return PROBLEM_TERRAIN_URL + '?d=' + encodeURIComponent(day);
  }

  /**
   * One location's weather-sheet URL, dated when a day is given (SNOW-965).
   *
   * The map's weather sheet always asks with the map's day
   * (`map_weather_detail.js`), and the service worker answers a sheet
   * offline only on an exact match — an undated sheet names no day of its
   * own ("Today" is relative), so serving it for another day would be a
   * stale forecast claiming to be today's. Dating the warmed URL with the
   * day it is warmed on makes it the URL the map reads on that day.
   *
   * @param {string} template A URL carrying ``__SHORTID__``.
   * @param {string} shortId The location's short id.
   * @param {string} [day] An ISO date key, or nothing for an undated URL.
   * @returns {string}
   */
  function weatherDetailURL(template, shortId, day) {
    const url = template.replace('__SHORTID__', shortId);
    return day ? url + '?date=' + encodeURIComponent(day) : url;
  }

  // SNOW-1313: the placeholder `#map`'s `data-favourite-sheet-url` carries
  // (`_map_embed.html` reverses the route with the nil uuid), the same one
  // `map_place_sheet.js` replaces.
  const NIL_UUID = '00000000-0000-0000-0000-000000000000';

  /**
   * One saved pin's place-sheet url for one day (SNOW-1313).
   *
   * The map's own request, as `map_place_sheet.js` makes it: the uuid in
   * place of the template's nil uuid, then `?d=<day>`. The worker keeps
   * the sheet under its path and `d` ('private-partial'), so the day is
   * required — an undated url could never be found offline, and gives
   * ``null``.
   *
   * @param {string} template A url carrying the nil uuid, as `#map`'s
   *   `data-favourite-sheet-url` does.
   * @param {string} uuid The pin's uuid.
   * @param {string} [day] An ISO date key.
   * @returns {?string}
   */
  function favouriteSheetURL(template, uuid, day) {
    if (!template || !uuid || !day || template.indexOf(NIL_UUID) === -1) return null;
    return template.replace(NIL_UUID, encodeURIComponent(uuid)) + '?d=' + encodeURIComponent(day);
  }

  /**
   * The urls for the reader's own things inside an area (SNOW-965).
   *
   * Composes over `/api/area-items/`'s answer, as `areaContentURLs` does
   * over `/api/area-content/`'s: each trip's page and its `route.geojson`,
   * then the weather sheet each pin borrows its forecast from — which can
   * sit outside the area, and is the reason this exists. The trip page is
   * page HTML, so the worker stamps it with the principal its body names;
   * the route is principal-stamped JSON (`'private-json'` in
   * `basemap_cache_core.js`); the sheet is public.
   *
   * SNOW-1313: and each pin's own place sheet, for the day the weather
   * sheet is taken for — the sheet a pin tapped offline opens, whose
   * "Full forecast" opens that borrowed weather sheet. It is the reader's
   * own HTML, stamped by the worker with the principal the answer names
   * ('private-partial'). A pin's sheet is asked for whether or not it
   * borrows a forecast.
   *
   * A missing template drops its group rather than the whole answer: a
   * page that cannot compose a trip's page can still carry its route.
   *
   * @param {{trips?: Array<{uuid?: string}>,
   *   pins?: Array<{uuid?: string, forecast?: {short_id?: string}|null}>}|null} items The
   *   endpoint's answer.
   * @param {{tripPage?: string, tripRoute?: string, weatherDetail?: string,
   *   weatherDay?: string, favouriteSheet?: string}} templates ``__UUID__``
   *   templates for the two trip urls, the ``__SHORTID__`` weather
   *   template, the day each sheet is taken for, and (SNOW-1313) the
   *   nil-uuid place-sheet template.
   * @param {Iterable<string>} [alreadyPlanned] Urls the area-content plan
   *   already holds; none of them is repeated.
   * @returns {string[]} Deduplicated, in the answer's order.
   */
  function areaItemURLs(items, templates, alreadyPlanned) {
    const seen = new Set(alreadyPlanned || []);
    const out = [];
    // SNOW-1308: composed per item by `areaItemExpectation`, so the urls a
    // download fetches and the urls the `/offline/` panels expect to find
    // are one composition and cannot drift.
    const expected = areaItemExpectation(items, templates);
    for (const item of expected.trips.concat(expected.pins)) {
      for (const url of item.urls) {
        if (seen.has(url)) continue;
        seen.add(url);
        out.push(url);
      }
    }
    return out;
  }

  /**
   * The reader's own things inside an area, each by name with its urls
   * (SNOW-1308).
   *
   * The same composition `areaItemURLs` flattens — a trip's page then its
   * `route.geojson`; a pin's own place sheet then the weather sheet it
   * borrows — kept per item, so a sync can STAMP it onto the area record
   * and the `/offline/` panels can later ask, by name, whether each one is
   * in Cache Storage. `/api/area-items/` is never cached, so without the
   * stamp the page could not know offline what it should expect.
   *
   * @param {{trips?: Array<{uuid?: string, name?: string}>,
   *   pins?: Array<{uuid?: string, name?: string,
   *   forecast?: {short_id?: string}|null}>}|null} items The endpoint's
   *   answer.
   * @param {{tripPage?: string, tripRoute?: string, weatherDetail?: string,
   *   weatherDay?: string, favouriteSheet?: string}} templates As
   *   `areaItemURLs`.
   * @returns {{trips: Array<{uuid: string, name: string, urls: string[]}>,
   *   pins: Array<{uuid: string, name: string, urls: string[]}>}} In the
   *   answer's order; an item with no uuid is dropped. A missing template
   *   drops that url, never the item.
   */
  function areaItemExpectation(items, templates) {
    const tpl = templates || {};
    const name = (item) => (item && typeof item.name === 'string' ? item.name : '');
    const trips = [];
    for (const trip of (items && Array.isArray(items.trips) && items.trips) || []) {
      const uuid = trip && trip.uuid;
      if (!uuid) continue;
      const urls = [];
      if (tpl.tripPage) urls.push(tpl.tripPage.replace('__UUID__', uuid));
      if (tpl.tripRoute) urls.push(tpl.tripRoute.replace('__UUID__', uuid));
      trips.push({ uuid: uuid, name: name(trip), urls: urls });
    }
    const pins = [];
    for (const pin of (items && Array.isArray(items.pins) && items.pins) || []) {
      const uuid = pin && pin.uuid;
      if (!uuid) continue;
      const urls = [];
      // SNOW-1313: the pin's own sheet, then the forecast it borrows.
      const sheet = favouriteSheetURL(tpl.favouriteSheet || '', uuid, tpl.weatherDay);
      if (sheet) urls.push(sheet);
      const shortId = pin.forecast && pin.forecast.short_id;
      if (tpl.weatherDetail && shortId) {
        urls.push(weatherDetailURL(tpl.weatherDetail, shortId, tpl.weatherDay));
      }
      pins.push({ uuid: uuid, name: name(pin), urls: urls });
    }
    return { trips: trips, pins: pins };
  }

  /**
   * Whose names an expectation is (SNOW-1308).
   *
   * `/api/area-items/` names its viewer in `X-Snowdesk-Principal`
   * (`attest_principal`), and that — not the page's render-time
   * `pwa-user-id` — is whose trips and pins it listed: a sign-in in
   * another tab leaves a page's meta stale while its cookie answers for
   * the new account. The names are attributed only when the answer's
   * account IS the page's; a missing header (anonymous) or a mismatch
   * stamps no principal, which the `/offline/` panels read as unknown and
   * name nothing. Never attributed to the wrong account.
   *
   * @param {{trips: Array<Object>, pins: Array<Object>}|null} expectation
   *   From `areaItemExpectation`.
   * @param {string|null|undefined} attested The answer's
   *   `X-Snowdesk-Principal`.
   * @param {string|null|undefined} pagePrincipal The page's `pwa-user-id`.
   * @returns {{trips: Array<Object>, pins: Array<Object>, principal: string}|null}
   */
  function attestedExpectation(expectation, attested, pagePrincipal) {
    if (!expectation) return null;
    const agreed = !!attested && attested === pagePrincipal;
    return Object.assign({}, expectation, { principal: agreed ? String(attested) : '' });
  }

  /**
   * An expectation with the problem-terrain urls a sync warmed (SNOW-1379).
   *
   * The `/offline/` panel's Conditions stage counts the area's saved
   * problem-terrain days, and like the reader's own things it cannot ask
   * offline what it should expect — so the urls ride the expectation a
   * sync stamps (`stampContentRecord`). Unlike those things they are
   * public and every reader's, so a signed-out sync, which has no things
   * to stamp, still carries them: a null expectation becomes one holding
   * the urls alone.
   *
   * @param {Object|null} expectation From `attestedExpectation`, or null.
   * @param {string[]|null|undefined} urls The plan's `problemTerrainUrls`.
   * @returns {Object} A new expectation.
   */
  function withProblemTerrain(expectation, urls) {
    return Object.assign({}, expectation || {}, {
      problemTerrain: Array.isArray(urls) ? urls.slice() : [],
    });
  }

  // SNOW-1417: the widest rectangle `/api/ski-tours.geojson` answers, in
  // degrees each way (`SKI_NETWORK_MAX_SPAN_DEG` in apps/map/api.py).
  const SKI_TOURS_MAX_SPAN_DEG = 0.5;

  /**
   * Round to the metre-ish precision a tour box is written in, so the url
   * a download warms and the url the map asks offline are one string.
   *
   * @param {number} value
   * @returns {number}
   */
  function round3(value) {
    return Math.round(value * 1000) / 1000;
  }

  /**
   * An area's rectangle cut into boxes the SAC tours endpoint answers
   * (SNOW-1417).
   *
   * The endpoint refuses a box wider than `maxSpan` either way, and an
   * area can be wider than that. So the rectangle, rounded outward to
   * three places, is cut into equal columns and rows, each comfortably
   * under the cap even after its edges are rounded. Neighbouring boxes
   * share an edge, and the endpoint answers every tour that touches a box,
   * so a tour on a seam is in both answers (de-duplicated by uuid in
   * `tourPlan`).
   *
   * @param {number[]|null|undefined} bbox `[west, south, east, north]`.
   * @param {number} [maxSpan] Defaults to the endpoint's cap.
   * @returns {Array<[number, number, number, number]>} West-to-east, then
   *   south-to-north. Empty for an unreadable rectangle.
   */
  function tourBoxes(bbox, maxSpan) {
    if (!Array.isArray(bbox) || bbox.length !== 4 || !bbox.every(Number.isFinite)) return [];
    const cap = Number.isFinite(maxSpan) ? Number(maxSpan) : SKI_TOURS_MAX_SPAN_DEG;
    const west = Math.floor(bbox[0] * 1000) / 1000;
    const south = Math.floor(bbox[1] * 1000) / 1000;
    const east = Math.ceil(bbox[2] * 1000) / 1000;
    const north = Math.ceil(bbox[3] * 1000) / 1000;
    if (!(east > west) || !(north > south)) return [];
    // Two thousandths of slack, so rounding an edge can never push a box
    // past the cap.
    const usable = Math.max(cap - 0.002, 0.001);
    const cols = Math.ceil(round3(east - west) / usable);
    const rows = Math.ceil(round3(north - south) / usable);
    const edges = (from, to, n) => {
      const out = [];
      for (let i = 0; i <= n; i += 1) out.push(i === n ? to : round3(from + ((to - from) * i) / n));
      return out;
    };
    const xs = edges(west, east, cols);
    const ys = edges(south, north, rows);
    /** @type {Array<[number, number, number, number]>} */
    const boxes = [];
    for (let r = 0; r < rows; r += 1) {
      for (let c = 0; c < cols; c += 1) boxes.push([xs[c], ys[r], xs[c + 1], ys[r + 1]]);
    }
    return boxes;
  }

  /**
   * One SAC tours box's url, as ski_tours.js asks for it (SNOW-1417).
   *
   * @param {string} base `/api/ski-tours.geojson`.
   * @param {number[]} box
   * @returns {string}
   */
  function tourBoxURL(base, box) {
    return base + '?bbox=' + box.join(',');
  }

  /**
   * The SAC tours inside an area, from the answers to its boxes
   * (SNOW-1417).
   *
   * Each tour once, by uuid, in first-seen order, with its name and the
   * two urls a tap and the route panel ask for: its Feature and its
   * height profile. An answer that is missing, malformed or says
   * `truncated` makes the plan short, so the area is never stamped
   * complete over a partial set of tours.
   *
   * @param {Array<any>} answers One per box, null where the fetch failed.
   * @param {{feature?: string, terrain?: string}} templates Each with
   *   `__UUID__`.
   * @returns {{tours: Array<{uuid: string, name: string, urls: string[]}>,
   *   short: boolean}}
   */
  function tourPlan(answers, templates) {
    const tpl = templates || {};
    let short = false;
    const seen = new Set();
    const tours = [];
    for (const answer of answers || []) {
      if (!answer || !Array.isArray(answer.features) || answer.truncated) {
        short = true;
        if (!answer || !Array.isArray(answer.features)) continue;
      }
      for (const feature of answer.features) {
        const props = (feature && feature.properties) || {};
        if (props.kind !== 'tour' || !props.uuid || seen.has(props.uuid)) continue;
        seen.add(props.uuid);
        const uuid = String(props.uuid);
        const urls = [];
        if (tpl.feature) urls.push(tpl.feature.replace('__UUID__', encodeURIComponent(uuid)));
        if (tpl.terrain) urls.push(tpl.terrain.replace('__UUID__', encodeURIComponent(uuid)));
        tours.push({ uuid: uuid, name: typeof props.name === 'string' ? props.name : '', urls: urls });
      }
    }
    return { tours: tours, short: short };
  }

  /**
   * The community reports inside an area's rectangle (SNOW-1417).
   *
   * Edge-inclusive, as the rest of an area's content is chosen by its
   * crude rectangle. The id is the report's `submission`; the newest is
   * the latest `observed_at` among them.
   *
   * @param {any} feed The `/api/community-reports.geojson` answer.
   * @param {number[]|null|undefined} bbox
   * @returns {{ids: string[], newestAt: string|null}|null} Null for an
   *   unreadable feed or rectangle.
   */
  function reportsInBox(feed, bbox) {
    if (!feed || !Array.isArray(feed.features)) return null;
    if (!Array.isArray(bbox) || bbox.length !== 4 || !bbox.every(Number.isFinite)) return null;
    const ids = [];
    let newest = null;
    let newestMs = -Infinity;
    for (const feature of feed.features) {
      const coords = feature && feature.geometry && feature.geometry.coordinates;
      const props = (feature && feature.properties) || {};
      if (!Array.isArray(coords) || !props.submission) continue;
      const [lon, lat] = coords;
      if (!(lon >= bbox[0] && lon <= bbox[2] && lat >= bbox[1] && lat <= bbox[3])) continue;
      ids.push(String(props.submission));
      const ms = typeof props.observed_at === 'string' ? Date.parse(props.observed_at) : NaN;
      if (Number.isFinite(ms) && ms > newestMs) {
        newestMs = ms;
        newest = props.observed_at;
      }
    }
    return { ids: ids, newestAt: newest };
  }

  /**
   * The reader's routes whose line enters an area's rectangle (SNOW-1418).
   *
   * From the routes overlay feed a sync already fetches. A route counts
   * when any vertex of its line is inside the rectangle, edge-inclusive,
   * as the reports and the rest of an area's content are chosen.
   *
   * @param {any} feed The routes feed (`/routes/geojson`).
   * @param {number[]|null|undefined} bbox
   * @returns {Array<{uuid: string}>|null} Null for an unreadable feed or
   *   rectangle.
   */
  function routesInBox(feed, bbox) {
    if (!feed || !Array.isArray(feed.features)) return null;
    if (!Array.isArray(bbox) || bbox.length !== 4 || !bbox.every(Number.isFinite)) return null;
    const isPoint = (point) =>
      Array.isArray(point) && Number.isFinite(point[0]) && Number.isFinite(point[1]);
    // Liang–Barsky: whether the segment a→b has any part inside the
    // rectangle, so a route that only passes through a small area (no
    // vertex inside it) still counts. A one-point line is a = b.
    const crosses = (a, b) => {
      const dx = b[0] - a[0];
      const dy = b[1] - a[1];
      let lo = 0;
      let hi = 1;
      const edges = [
        [-dx, a[0] - bbox[0]],
        [dx, bbox[2] - a[0]],
        [-dy, a[1] - bbox[1]],
        [dy, bbox[3] - a[1]],
      ];
      for (const [p, q] of edges) {
        if (p === 0) {
          if (q < 0) return false;
          continue;
        }
        const t = q / p;
        if (p < 0) lo = Math.max(lo, t);
        else hi = Math.min(hi, t);
        if (lo > hi) return false;
      }
      return true;
    };
    const enters = (line) => {
      if (!Array.isArray(line)) return false;
      const points = line.filter(isPoint);
      if (points.length === 1) return crosses(points[0], points[0]);
      for (let i = 1; i < points.length; i += 1) {
        if (crosses(points[i - 1], points[i])) return true;
      }
      return false;
    };
    const routes = [];
    const seen = new Set();
    for (const feature of feed.features) {
      const geometry = feature && feature.geometry;
      const uuid = feature && feature.properties && feature.properties.uuid;
      if (!geometry || !uuid || seen.has(String(uuid))) continue;
      const lines =
        geometry.type === 'MultiLineString'
          ? geometry.coordinates
          : geometry.type === 'LineString'
            ? [geometry.coordinates]
            : [];
      if (!Array.isArray(lines)) continue;
      if (lines.some(enters)) {
        seen.add(String(uuid));
        routes.push({ uuid: String(uuid) });
      }
    }
    return routes;
  }

  /**
   * The resorts an area's content answer names, each with the place-sheet
   * urls its plan saves (SNOW-1418), for the stamp's `items.resorts`.
   *
   * @param {Array<{slug?: string}>|null|undefined} resorts The endpoint's
   *   `resorts` list.
   * @param {string} template A url carrying ``__SLUG__``, as `#map`'s
   *   `data-resort-sheet-url` does; empty gives each resort no urls.
   * @param {string[]} days The plan's days.
   * @returns {Array<{slug: string, urls: string[]}>|null} Null when the
   *   answer named no list.
   */
  function resortItems(resorts, template, days) {
    if (!Array.isArray(resorts)) return null;
    const out = [];
    const seen = new Set();
    for (const resort of resorts) {
      const slug = resort && resort.slug;
      if (!slug || seen.has(slug)) continue;
      seen.add(slug);
      const urls = template ? (days || []).map((day) => resortSheetURL(template, slug, day)) : [];
      out.push({ slug: String(slug), urls: urls });
    }
    return out;
  }

  /**
   * An expectation with an area's public things on it (SNOW-1417): its SAC
   * tours and the community reports inside it.
   *
   * Like the problem-terrain urls (`withProblemTerrain`) these are every
   * reader's, so a signed-out sync carries them too. A field that was not
   * read this time (`undefined`) is left off, so the stamp keeps whatever
   * the record held for it.
   *
   * @param {Object|null} expectation
   * @param {{tours?: Array<Object>, tourBoxes?: string[],
   *   resorts?: Array<Object>,
   *   reports?: {ids: string[], newestAt: string|null}|null,
   *   reportsAt?: string}} extras
   * @returns {Object} A new expectation.
   */
  function withPublicItems(expectation, extras) {
    const out = Object.assign({}, expectation || {});
    const e = extras || {};
    if (Array.isArray(e.tours)) out.tours = e.tours.slice();
    if (Array.isArray(e.tourBoxes)) out.tourBoxes = e.tourBoxes.slice();
    // SNOW-1418: the resorts inside it, with their sheets.
    if (Array.isArray(e.resorts)) out.resorts = e.resorts.slice();
    if (e.reports) {
      out.reports = e.reports.ids.map((id) => ({ id: id }));
      out.reportsNewestAt = e.reports.newestAt || null;
      out.reportsAt = e.reportsAt || null;
    }
    return out;
  }

  // SNOW-1417: the public fields an expectation may carry, stamped onto
  // `items` beside the reader's own things and kept when a sync did not
  // read them.
  const PUBLIC_ITEM_FIELDS = [
    'problemTerrain',
    'tours',
    'tourBoxes',
    'resorts',
    'reports',
    'reportsAt',
    'reportsNewestAt',
  ];

  /**
   * One area record after a content sync — the ONE stamping rule
   * (SNOW-1308).
   *
   * Every writer of a content outcome goes through this: the map's region
   * roundel (`_stampRegionContent`), the map's Manage downloads sheet
   * (`_stampAreaContent`) and `/offline/`'s Sync now (`stampAreaContent`).
   * The rule is SNOW-932's: success SETS `contentAt` and DELETES
   * `contentIncomplete`; failure sets `contentIncomplete` and leaves
   * `contentAt` alone. SNOW-1308 adds the third field: a successful sync
   * that asked `/api/area-items/` stamps what it expects of the reader's
   * own things (`areaItemExpectation`) as `items`. A sync that did not ask
   * (signed out) or fell short leaves `items` as it was.
   *
   * The expectation carries the SYNCING session's principal
   * (`expectation.principal`, the `pwa-user-id` the caller read), stamped
   * as `items.principal`. It is not the area's own `principal`: an area
   * one account downloaded can be synced by another signed in on the same
   * device, and the names written are the syncing account's. The
   * `/offline/` panels show them only to that account (SNOW-1308 review).
   *
   * SNOW-1379: an expectation carrying `problemTerrain`
   * (`withProblemTerrain`) stamps it as `items.problemTerrain` — with the
   * things when there are some, and on its own (keeping whatever things
   * the record already held) when a signed-out sync had none to stamp.
   *
   * Synchronous, because every caller runs it inside a `readModifyWrite`
   * mutator, which must not await.
   *
   * @param {Object} entry The stored record.
   * @param {boolean} complete Whether the content half landed in full.
   * @param {{trips?: Array<Object>, pins?: Array<Object>,
   *   routes?: Array<Object>, principal?: string,
   *   problemTerrain?: string[]}|null} [expectation]
   *   With the syncing session's principal.
   * @param {string} [nowIso] The stamp; the clock when absent.
   * @returns {Object} A new record.
   */
  function stampContentRecord(entry, complete, expectation, nowIso) {
    if (!complete) return Object.assign({}, entry, { contentIncomplete: true });
    const next = Object.assign({}, entry);
    // Deleted rather than set false: absence is the one representation of
    // "nothing wrong" every reader shares.
    delete next.contentIncomplete;
    next.contentAt = nowIso || new Date().toISOString();
    // SNOW-1417: every public field this sync read, and only those.
    /** @type {Object<string, any>} */
    const publicFields = {};
    for (const field of PUBLIC_ITEM_FIELDS) {
      if (expectation && expectation[field] !== undefined) publicFields[field] = expectation[field];
    }
    if (expectation && Array.isArray(expectation.trips) && Array.isArray(expectation.pins)) {
      // The reader's things replace the old ones whole; a public field this
      // sync did not read keeps the record's.
      const kept = {};
      for (const field of PUBLIC_ITEM_FIELDS) {
        if (next.items && next.items[field] !== undefined) kept[field] = next.items[field];
      }
      next.items = Object.assign(
        kept,
        {
          trips: expectation.trips,
          pins: expectation.pins,
          principal: typeof expectation.principal === 'string' ? expectation.principal : null,
        },
        // SNOW-1418: the reader's routes in the area, beside their trips
        // and pins and under the same principal. A sync that did not read
        // the routes feed writes none, rather than another account's.
        Array.isArray(expectation.routes) ? { routes: expectation.routes } : {},
        publicFields,
      );
    } else if (Object.keys(publicFields).length > 0) {
      next.items = Object.assign({}, next.items || {}, publicFields);
    }
    return next;
  }

  /**
   * The zoom level to draw a download's progress grid at: the deepest in
   * the blob.
   *
   * The download spans a whole band (z10-14 — see ``MICRO_BAND``) and
   * every level covers the SAME ground, so the grid has to pick one zoom
   * or it would paint the same area five times over. It picks the band's
   * detail floor, which makes each square a REAL tile — the finest unit
   * the run actually fetches (~1.7 km across in the Alps at z14), and
   * mostly one tile per square.
   *
   * Deepest rather than a "give me at least N squares" rule: cell count
   * quadruples per level, so any such threshold lands on a different
   * level for different-sized areas — a big region drew 27 km blocks
   * while a small one drew 3 km ones, which read as an inconsistent
   * animation rather than a scale. Deepest is both the finest grid
   * available and the only choice that needs no tuning constant.
   *
   * @param {{z?: Object<string, number[]>}} blob A full download blob.
   * @returns {number | null} A zoom level, or ``null`` for a blob with no
   *   ranges to draw.
   */
  function gridZoomFor(blob) {
    if (!blob || !blob.z) return null;
    const zooms = Object.keys(blob.z)
      .map(Number)
      .filter((z) => Number.isFinite(z));
    if (!zooms.length) return null;
    return Math.max.apply(null, zooms);
  }

  /**
   * The grid cell a tile belongs to, in cell-index space at ``gridZ``.
   *
   * A tile deeper than the grid sits inside exactly one cell, found by
   * shifting its indices right. A tile SHALLOWER than the grid (every
   * level above the band's floor, which is where the grid is drawn) spans
   * many cells; it is assigned to the north-westmost one it covers, so
   * every tile lands in exactly one cell and the per-cell totals sum to
   * the run's tile count.
   *
   * That assignment is deliberately not "the cells this tile covers".
   * The grid is a progress indicator, not a coverage map — one tile
   * completing several cells would let squares light up for ground whose
   * own detail tiles have not been fetched yet.
   *
   * ``gridRows`` clamps the result into the grid's own footprint. A
   * coarse tile starts WEST and NORTH of the area it was fetched for (its
   * indices floor to a wider grid), so its north-westmost fine cell can
   * fall outside the rows the grid draws — which showed up as a lattice
   * of stray squares scattered off the edge of the download area, over
   * ground the run does not cover. Clamping folds those onto the edge
   * cell the tile actually overlaps.
   *
   * SNOW-583: a clipped region blob's grid rows are no longer necessarily
   * CONTIGUOUS in y (a concave boundary can leave a gap between two
   * present rows), so the old single clamp — bound ``cx``/``cy`` each
   * independently into the grid zoom's own rectangle — could land a cell
   * on a row that has no tiles at all. The clamp is therefore two steps,
   * row first: ``cy`` snaps to the nearest row ``gridRows`` actually has,
   * THEN ``cx`` clamps into that row's own ``[xmin, xmax]`` span. For a
   * rectangular grid (every row present, one shared span) this reduces to
   * exactly the old single clamp — the ``buildBlob``/custom-area path is
   * untouched in substance, only in shape of the arithmetic.
   *
   * @param {number} z The tile's zoom level.
   * @param {number} x The tile's x index.
   * @param {number} y The tile's y index.
   * @param {number} gridZ The grid's zoom level.
   * @param {Object<string, [number, number]>} gridRows The grid zoom's own
   *   ``{"<y>": [xmin, xmax]}`` rows (``zoomRows(blob.z[gridZ])``).
   * @returns {[number, number]} ``[cellX, cellY]``.
   */
  function _cellForTile(z, x, y, gridZ, gridRows) {
    const shift = z - gridZ;
    let cx;
    let cy;
    if (shift >= 0) {
      const step = Math.pow(2, shift);
      cx = Math.floor(x / step);
      cy = Math.floor(y / step);
    } else {
      const scale = Math.pow(2, -shift);
      cx = x * scale;
      cy = y * scale;
    }
    cy = _nearestRow(cy, gridRows);
    const [xmin, xmax] = gridRows[String(cy)];
    cx = Math.max(xmin, Math.min(cx, xmax));
    return [cx, cy];
  }

  /**
   * The row (``y``) in ``gridRows`` closest to ``cy`` — exact when ``cy``
   * is itself present, otherwise the nearest neighbour. Ties (equidistant
   * above and below) resolve to the smaller ``y``, i.e. the row further
   * NORTH — an arbitrary but deterministic choice; a boundary narrow
   * enough to produce one is already a rare, single-row sliver.
   *
   * @param {number} cy A candidate row index, possibly absent from
   *   ``gridRows``.
   * @param {Object<string, [number, number]>} gridRows The grid zoom's
   *   own rows.
   * @returns {number} A row index guaranteed present in ``gridRows``.
   */
  function _nearestRow(cy, gridRows) {
    let best = null;
    let bestDistance = Infinity;
    for (const key of Object.keys(gridRows)) {
      const y = Number(key);
      const distance = Math.abs(y - cy);
      if (distance < bestDistance || (distance === bestDistance && y < best)) {
        best = y;
        bestDistance = distance;
      }
    }
    return best;
  }

  /**
   * Plan a download as a grid of cells plus the tile URLs that fill them.
   *
   * Returns the URL list to hand to the service worker AND the squares
   * the map draws, with the two tied together: ``urls[i]`` belongs to
   * ``cells[cellOfURL[i]]``, and a cell is complete once all ``total`` of
   * its tiles have settled.
   *
   * **The URLs come back grouped by cell**, which is the whole point.
   * ``rangesToTileURLs`` emits them zoom-major, so a run works through
   * every z10 tile, then every z11, and so on — five passes over the same
   * ground, with no cell finishing until the last pass reaches it.
   * Grouping instead means a cell's tiles are fetched consecutively and
   * the square lights up when they land, so the grid fills in cell by
   * cell. The SET of URLs is identical either way, so ordering costs the
   * download nothing; it is purely what makes the progress legible.
   *
   * Cells are ordered **bottom-up in a boustrophedon**: rows from the
   * south northwards, and each row runs the opposite way to the one below
   * it — west to east, then east to west, and so on. That matches the
   * download roundel, which fills from its bottom edge upwards; the map
   * and the icon are two readouts of one run, so they fill in the same
   * direction.
   *
   * Alternating rather than restarting every row at the west edge because
   * a plain raster scan jumps the length of the area at each row end,
   * which reads as a repeating wipe. Serpentine keeps consecutive cells
   * adjacent, so the filled area grows like something pouring in.
   *
   * Note rows are ordered by DESCENDING cell y: Web Mercator tile y
   * increases southward, so the southernmost row is the highest y and has
   * to come first. Deterministic, so a re-run of the same area fills in
   * the same order.
   *
   * SNOW-843: a cell's ``total`` counts one tile PER SOURCE, and the URL
   * list carries them all, so the grid fills as the ground is actually
   * covered rather than reporting a two-source area complete at half.
   *
   * @param {string | string[][]} spec The style's tile sources — a template
   *   string or the ``string[][]`` shape ``tileSources`` normalises to.
   * @param {{z?: Object<string, number[] | Object<string, number[]>>}} blob
   *   A full download blob — fetched from
   *   ``/api/region-basemap-tiles/?id=...`` (rectangle or clipped row
   *   spans — either shape, via ``zoomRows``) or built by ``buildBlob``
   *   (always a rectangle).
   * @returns {{gridZ: number, cells: Array<{x: number, y: number, bbox:
   *   [number, number, number, number], total: number}>, urls: string[],
   *   cellOfURL: number[]} | null} ``null`` when there is nothing to draw.
   */
  function tileGridPlan(spec, blob) {
    const gridZ = gridZoomFor(blob);
    const sources = tileSources(spec);
    if (!sources.length || gridZ === null) return null;

    // Bucket every tile in the blob by the cell it lands in, keyed on the
    // cell's own indices so the two loops below agree on identity.
    const gridRows = zoomRows(blob.z[String(gridZ)]);
    const buckets = new Map();
    for (const key of Object.keys(blob.z)) {
      const z = Number(key);
      if (!Number.isFinite(z)) continue;
      const rows = zoomRows(blob.z[key]);
      for (const rowKey of Object.keys(rows)) {
        const y = Number(rowKey);
        const [xmin, xmax] = rows[rowKey];
        for (let x = xmin; x <= xmax; x++) {
          const [cx, cy] = _cellForTile(z, x, y, gridZ, gridRows);
          const cellKey = cx + ':' + cy;
          let bucket = buckets.get(cellKey);
          if (!bucket) {
            bucket = { x: cx, y: cy, tiles: [] };
            buckets.set(cellKey, bucket);
          }
          bucket.tiles.push([z, x, y]);
        }
      }
    }
    if (!buckets.size) return null;

    // Group into rows, then walk them south to north, reversing every
    // other row so the sweep never jumps back across the area.
    const byRow = new Map();
    for (const bucket of buckets.values()) {
      if (!byRow.has(bucket.y)) byRow.set(bucket.y, []);
      byRow.get(bucket.y).push(bucket);
    }
    // Descending y: the southernmost row is the highest tile index.
    const rowKeys = Array.from(byRow.keys()).sort((a, b) => b - a);
    const ordered = [];
    rowKeys.forEach((y, rowIndex) => {
      const row = byRow.get(y).sort((a, b) => a.x - b.x);
      if (rowIndex % 2 === 1) row.reverse();
      for (const bucket of row) ordered.push(bucket);
    });
    const cells = [];
    const urls = [];
    const cellOfURL = [];
    ordered.forEach((bucket, index) => {
      for (const [z, x, y] of bucket.tiles) {
        // SNOW-843: one URL per SOURCE, all attributed to the same cell —
        // a square is a patch of ground, and the ground is not covered
        // until every layer over it is down.
        for (const url of tileURLs(sources, z, x, y)) {
          urls.push(url);
          cellOfURL.push(index);
        }
      }
      cells.push({
        x: bucket.x,
        y: bucket.y,
        bbox: tileBounds(gridZ, bucket.x, bucket.y),
        total: bucket.tiles.length * sources.length,
      });
    });
    return { gridZ: gridZ, cells: cells, urls: urls, cellOfURL: cellOfURL };
  }

  /**
   * Whether EVERY tile in ``blob``'s own ``z`` is present in ``cached`` —
   * "is this download actually available offline?" (SNOW-570; widened by
   * SNOW-583 from a bbox rectangle to whatever tile set the blob itself
   * carries, via ``zoomRows`` — a clipped region blob is checked against
   * exactly the tiles its download fetched, not a bbox super-set of them).
   *
   * Deliberately not the centre-tile proxy an earlier version of the
   * roundel's own done-probe used. That proxy is fair only for a question
   * that only ever asks about a download the user made AS THAT DOWNLOAD:
   * the centre tile is then a witness that that particular run completed.
   * It is NOT fair when two download shapes write to one pinned cache over
   * the same zoom band with the same URL template, so their tiles are
   * indistinguishable strings — a custom-area download whose frame merely
   * crosses a region's centre caches that region's centre tile, and a
   * centre-tile probe would then read the whole region as downloaded on
   * the strength of one tile it never covered (and would equally MISS a
   * region almost entirely covered whose centre falls outside the frame).
   *
   * Full coverage is the honest question and it is nearly free: the caller
   * has already paid for the answer with one ``cache.keys()`` pass, and
   * every tile after the first is a Set lookup. A download is at most a
   * few hundred tiles across the micro band, so the whole check costs
   * single-digit milliseconds — which is why this checks all of them
   * rather than sampling. It is also the RIGHT answer whoever cached the
   * tiles: an area wholly inside a larger download genuinely is available
   * offline, and should say so.
   *
   * @param {string | string[][]} spec The ACTIVE basemap's tile sources —
   *   which is what makes the answer per-basemap. A template string or the
   *   ``string[][]`` shape ``tileSources`` normalises to.
   * @param {{z?: Object<string, number[] | Object<string, number[]>>}} blob
   *   A full download blob — fetched from
   *   ``/api/region-basemap-tiles/?id=...`` or built locally by
   *   ``buildBlob`` (custom area).
   * @param {Set<string> | string[]} cached The pinned cache's URLs.
   * @returns {boolean} ``false`` for a falsy template or blob (or one with
   *   no ``z``), and for an empty tile set — "nothing is cached" must
   *   never read as "all of nothing is cached, so yes".
   */
  function blobFullyCached(spec, blob, cached) {
    const sources = tileSources(spec);
    if (!sources.length || !blob || !blob.z) return false;
    const cachedSet = cached instanceof Set ? cached : new Set(cached || []);
    let seen = 0;
    for (const zKey of Object.keys(blob.z)) {
      const z = Number(zKey);
      const rows = zoomRows(blob.z[zKey]);
      for (const yKey of Object.keys(rows)) {
        const y = Number(yKey);
        const [xmin, xmax] = rows[yKey];
        for (let x = xmin; x <= xmax; x++) {
          // SNOW-843: every source, at the host MapLibre will ask for it.
          // One layer of a multi-source style being present is not the area
          // being available offline.
          for (const url of tileURLs(sources, z, x, y)) {
            if (!cachedSet.has(url)) return false;
            seen++;
          }
        }
      }
    }
    return seen > 0;
  }

  /**
   * Which of ``depURLs`` are NOT in ``cached`` — an area's missing render
   * dependencies (SNOW-844).
   *
   * ``blobFullyCached`` above answers "are the tiles here?", and until
   * this ticket that was the ONLY question any surface asked about a
   * downloaded area. It is not the question. A pinned area renders offline
   * only if its bucket also holds the style JSON, the TileJSON document
   * each vector source is declared by (SNOW-843 — without it MapLibre
   * cannot learn a single tile URL, so a perfect tile set is unreachable),
   * and the sprite JSON+PNG at 1x and 2x. A download fetches all four; it
   * is the VERIFICATION that was tile-only, which is why an area
   * downloaded before SNOW-843 — one that never fetched its TileJSON at
   * all — still reads ``done`` today.
   *
   * Returns the missing URLs rather than a boolean because the caller
   * repairs from them: ``basemap_download_runner.js``'s ``repair`` warms
   * exactly this list into the area's own bucket, and warming the whole
   * dependency list instead would re-fetch documents already on disk.
   *
   * Glyph ranges are deliberately NOT dependencies here. MapLibre requests
   * only the unicode ranges its labels use, so the honest list is not
   * derivable without re-deriving MapLibre's own glyph logic — SNOW-742
   * PROMOTES whatever was already cached instead, which means the set in
   * the bucket is legitimately partial and any check over it would report
   * a permanent, unrepairable failure. Pinning the ranges an area actually
   * needs is SNOW-847's job; see this ticket's decision doc.
   *
   * @param {string[]} depURLs The area's dependency URLs — from its own
   *   stored record, or derived live from the active style
   *   (``activeBasemapRenderDependencyURLs``, map_basemap_downloads.js).
   * @param {Set<string> | string[]} cached The pinned cache's URLs, in
   *   either shape — same contract as ``blobFullyCached``'s own argument.
   * @returns {string[]} The subset of ``depURLs`` that is absent, in the
   *   order given, deduplicated. ``[]`` for an empty or unusable
   *   ``depURLs`` — "nothing was claimed", which callers read as UNKNOWN
   *   and must never paint as a fault; see the three-row resolution rule
   *   in docs/decisions/a-downloaded-area-is-verified-by-what-it-renders.md.
   */
  function missingRenderDependencies(depURLs, cached) {
    if (!Array.isArray(depURLs) || depURLs.length === 0) return [];
    var cachedSet = cached instanceof Set ? cached : new Set(cached || []);
    var missing = [];
    var seen = new Set();
    for (var i = 0; i < depURLs.length; i += 1) {
      var url = depURLs[i];
      if (typeof url !== 'string' || !url) continue;
      if (seen.has(url)) continue;
      seen.add(url);
      if (!cachedSet.has(url)) missing.push(url);
    }
    return missing;
  }

  /* ------------------------------------------------------------------ *
   * SNOW-1583: what a downloaded area holds, part by part.
   *
   * A run is counted part by part. `map` is the map — the basemap's area
   * tiles, the shared base layer below them and the documents they draw
   * with (style, TileJSON, sprite, glyphs) — and every other key is "the
   * rest". `areaOutcome` turns the counts into the one of three answers
   * the Downloads sheet's dot shows. It replaced SNOW-649's
   * `downloadSucceeded`, and SNOW-932's `contentOutcome` as the amber
   * predicate, which judged the whole run as one, so one missing tour
   * marked a fully saved map Incomplete.
   * docs/decisions/the-map-decides-whether-an-area-works-offline.md has
   * the why.
   * ------------------------------------------------------------------ */

  /**
   * Every part of a download, the map first. The keys are the ones
   * `offline_journey_core.js`'s `inventoryFor` lists.
   */
  var AREA_PARTS = Object.freeze([
    'map',
    // SNOW-1583 review: the shared base layer below z10, counted apart
    // from the area's own tiles so a sync that cannot plan it (another
    // basemap on screen) keeps what the last top-up left. It is the map:
    // `areaOutcome` reads a failure here as the map's, and the inventory
    // shows it in the map's row.
    'base',
    'swiss',
    'terrain',
    'boundaries',
    'bulletin',
    'weather',
    'resorts',
    'tours',
    'routes',
    'trips',
    'places',
    'reports',
  ]);

  /** The failure kinds a retry can mend (`pwaDownloadRunLogCore.failureKind`). */
  var RETRYABLE_KINDS = Object.freeze(['connection', 'server', 'stopped']);

  /**
   * One part's count, read defensively: a negative, absent or non-number
   * count is zero.
   *
   * @param {*} part
   * @param {'ok'|'failed'} field
   * @returns {number}
   */
  function partCount(part, field) {
    var value = part && typeof part === 'object' ? part[field] : 0;
    return typeof value === 'number' && value > 0 ? value : 0;
  }

  /**
   * SNOW-1583: what a run, or a record's parts, means for the area.
   *
   *   - `complete` — no part has a failure.
   *   - `usable` — the map has no failure and some other part does, the
   *     Swiss map included: a missing Swiss map is not the map.
   *   - `unusable` — the map has a failure, or nothing of it landed. The
   *     base layer (`base`) is the map: a failure there is the map's.
   *
   * A map with nothing fetched is unusable rather than complete: a
   * vacuous run (no tile sources, no worker) must never claim the area is
   * downloaded — the clause `downloadSucceeded`'s `ok > 0` carried.
   *
   * @param {Object<string, {ok?: number, failed?: number}>|null|undefined} parts
   * @returns {'complete'|'usable'|'unusable'}
   */
  function areaOutcome(parts) {
    if (!parts || typeof parts !== 'object') return 'unusable';
    var map = parts.map;
    if (partCount(map, 'failed') > 0 || partCount(parts.base, 'failed') > 0 || partCount(map, 'ok') === 0) {
      return 'unusable';
    }
    var keys = Object.keys(parts);
    for (var i = 0; i < keys.length; i += 1) {
      if (partCount(parts[keys[i]], 'failed') > 0) return 'usable';
    }
    return 'complete';
  }

  /**
   * SNOW-1583: whether a fetch landed whole — something landed and no
   * part has a failure. What a repair (a handful of documents, or one
   * content delta) is judged by, where there is no map part to weigh.
   *
   * @param {Object<string, {ok?: number, failed?: number}>|null|undefined} parts
   * @returns {boolean}
   */
  function fetchLanded(parts) {
    if (!parts || typeof parts !== 'object') return false;
    var ok = 0;
    var keys = Object.keys(parts);
    for (var i = 0; i < keys.length; i += 1) {
      if (partCount(parts[keys[i]], 'failed') > 0) return false;
      ok += partCount(parts[keys[i]], 'ok');
    }
    return ok > 0;
  }

  /**
   * SNOW-1583: whether retrying can mend any of these failures — no
   * connection, a temporary server error (5xx, 429), or a download the
   * device stopped part way. A 403, 404 or 410 never is, and neither is
   * full storage.
   *
   * @param {Array<string|{kind?: string}>|null|undefined} failures Kinds,
   *   or failures carrying one.
   * @returns {boolean}
   */
  function retryableFrom(failures) {
    if (!Array.isArray(failures)) return false;
    return failures.some(function (failure) {
      var kind = typeof failure === 'string' ? failure : failure && failure.kind;
      return RETRYABLE_KINDS.indexOf(String(kind || '')) !== -1;
    });
  }

  /**
   * SNOW-1583: one run's parts laid over a record's.
   *
   * Only the parts the run fetched change: each one's `failed` becomes
   * what this run still could not fetch, and its `ok` adds what it did.
   * Every other part is the record's, as it was.
   *
   * @param {Object|null|undefined} prior The record's `parts`.
   * @param {Object|null|undefined} run The run's `parts`.
   * @returns {Object<string, {ok: number, failed: number}>}
   */
  function mergeParts(prior, run) {
    var out = {};
    var before = prior && typeof prior === 'object' ? prior : {};
    var now = run && typeof run === 'object' ? run : {};
    Object.keys(before).forEach(function (key) {
      out[key] = { ok: partCount(before[key], 'ok'), failed: partCount(before[key], 'failed') };
    });
    Object.keys(now).forEach(function (key) {
      var had = out[key] || { ok: 0, failed: 0 };
      out[key] = { ok: had.ok + partCount(now[key], 'ok'), failed: partCount(now[key], 'failed') };
    });
    return out;
  }

  /**
   * SNOW-1583: a record's outcome — the one it stores, or, for a record
   * written before `outcome` existed (an older cached shell writes them
   * still, mid-rollout), the one its other fields and the probes already
   * taken imply:
   *
   *   | A legacy record with                                | Is read as |
   *   |-----------------------------------------------------|------------|
   *   | probes that find a render dependency or tiles gone  | unusable   |
   *   | a Winter map with no part past the border it needs  | unusable   |
   *   | `contentIncomplete`, missing terrain or Swiss map   | usable     |
   *   | everything present                                  | complete   |
   *   | no record at all (an orphaned pinned bucket)        | unusable   |
   *
   * `probes` are what the caller has read: `depsMissing` (the sheet's
   * `markIncompleteRows`, over the map's own documents), `partsMissing`
   * (the same, over another part's), `tilesHeld` (a tile reading, null
   * unread), `terrainMissing` and `swissMissing`. SNOW-1473 adds
   * `beyondMissing`: a Winter area past the border saved without the map
   * that draws there (a download from before the ticket), or whose overview
   * past the border is short. That is the map, so it reads red, as
   * `depsMissing` does. The record's own `verified` map
   * answer stands in for a tile probe the caller did not take. With
   * nothing read at all, a legacy record has no outcome (null): the
   * honest answer for an area nothing has checked.
   *
   * The probes are evidence of what the device holds NOW, so they speak
   * for a record with an `outcome` too: a probe that finds the map short
   * makes any record unusable, and a Swiss map or terrain still to add
   * makes a complete one usable.
   *
   * @param {Object|null|undefined} record
   * @param {{depsMissing?: boolean, tilesHeld?: (boolean|null),
   *   terrainMissing?: boolean, swissMissing?: boolean, partsMissing?: boolean,
   *   beyondMissing?: boolean}} [probes]
   * @returns {'complete'|'usable'|'unusable'|null}
   */
  function recordOutcome(record, probes) {
    if (!record || typeof record !== 'object') return 'unusable';
    var p = probes || {};
    // A probe's evidence outranks what was stored: a map the device has
    // since lost part of does not draw, whatever the run that saved it
    // found, and a Swiss map or terrain still to add is still missing.
    // SNOW-1473: and a Winter map short of its part past the border is a
    // map that does not draw there.
    if (p.depsMissing === true || p.tilesHeld === false || p.beyondMissing === true) return 'unusable';
    // SNOW-1583 review: and a part's documents the bucket lacks — the
    // Swiss map's, the terrain's — leave the map drawing: amber.
    var addition = p.terrainMissing === true || p.swissMissing === true || p.partsMissing === true;
    var stored = record.outcome;
    if (stored === 'complete' || stored === 'usable' || stored === 'unusable') {
      return stored === 'complete' && addition ? 'usable' : stored;
    }
    var verified = record.verified && typeof record.verified === 'object' ? record.verified : {};
    if (verified.map === 'no' && verified.reason !== 'terrain') return 'unusable';
    if (record.contentIncomplete || addition) return 'usable';
    if (p.tilesHeld === true || verified.map === 'yes') return 'complete';
    return null;
  }


  /**
   * SNOW-932: read a run's CONTENT tally into the two facts a record's
   * content stamp keeps — `contentAt` (fetched in full) and
   * `contentIncomplete` (fell short).
   *
   * SNOW-1583: no longer the amber-roundel predicate — what an area holds
   * is `areaOutcome`'s, part by part. This is the stamp rule alone: an
   * older cached shell still reads `contentAt` and `contentIncomplete`
   * mid-rollout, and the sheet's legacy reading does too.
   *
   * It is not a negation because of the third state. A run with nothing
   * to fetch — an area whose boundary contains no bulletins, or a shell
   * whose deps bundle predates the content phase — is neither complete nor
   * incomplete. It has nothing to say, and it must record NEITHER field.
   *
   * `short` is SNOW-931's channel, opened by SNOW-932. A plan assembled
   * while a planning request could not be read is missing urls it should
   * have listed, so its tally can read a clean `ok === total` over a list
   * that was never whole.
   *
   * @param {{ok?: number, total?: number, short?: boolean} | null |
   *   undefined} content The run's content tally, from `finish`'s extras.
   * @returns {{complete: boolean, incomplete: boolean}} Both false for a
   *   run with nothing to fetch and a whole plan. Never both true.
   */
  function contentOutcome(content) {
    var total = (content && content.total) || 0;
    var ok = (content && content.ok) || 0;
    var short = !!(content && content.short);
    return {
      complete: !short && total > 0 && ok === total,
      incomplete: short || (total > 0 && ok < total),
    };
  }

  /* ------------------------------------------------------------------ *
   * SNOW-1478: which maps a download saves, and from what.
   *
   * Until SNOW-1478 a download saved the map on screen and nothing else,
   * so an area saved on OpenFreeMap and then viewed on Swisstopo drew only
   * what browsing had left behind (Hugo, airplane mode, 8 Nov 2026). See
   * docs/decisions/swiss-downloads-save-the-swisstopo-map.md.
   * ------------------------------------------------------------------ */

  /**
   * The map a download outside Switzerland saves when the one on screen
   * does not cover it: the Winter map, which draws past the border itself
   * (SNOW-1460). OpenFreeMap until SNOW-1615 retired it as a choice.
   */
  var FALLBACK_BASEMAP_KEY = ELEVATION_BASEMAP_KEY;

  /** The countries Swisstopo's own data covers (``swisstopo_extent.js``). */
  var SWISS_COUNTRIES = Object.freeze(['ch', 'li']);

  /** Points per side when a box is placed against Switzerland, corners included. */
  var GROUND_SAMPLES = 5;

  /**
   * Even-odd: whether ``[x, y]`` is inside one ring.
   *
   * @param {Array} ring
   * @param {number} x
   * @param {number} y
   * @returns {boolean}
   */
  function inRing(ring, x, y) {
    var inside = false;
    for (var i = 0, j = ring.length - 1; i < ring.length; j = i, i += 1) {
      var xi = ring[i][0];
      var yi = ring[i][1];
      var xj = ring[j][0];
      var yj = ring[j][1];
      if (yi > y !== yj > y && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) inside = !inside;
    }
    return inside;
  }

  /**
   * Whether ``[x, y]`` is inside polygons whose first ring is the outer
   * one and whose others are holes (``swisstopo_extent.js``'s shape).
   *
   * @param {Array} polygons
   * @param {number} x
   * @param {number} y
   * @returns {boolean}
   */
  function inPolygons(polygons, x, y) {
    return polygons.some(function (polygon) {
      if (!inRing(polygon[0], x, y)) return false;
      return !polygon.slice(1).some(function (hole) {
        return inRing(hole, x, y);
      });
    });
  }

  /**
   * Where a box of ground sits against Switzerland.
   *
   * Sampled on a five-by-five grid, corners included. A box with no
   * sample inside is still ``cross`` when a vertex of the border falls
   * inside it: a small box over a bend in the border.
   *
   * @param {number[] | null | undefined} bbox ``[west, south, east, north]``.
   * @param {Array | null | undefined} extent ``pwaSwisstopoExtent.EXTENT``.
   * @returns {'inside' | 'outside' | 'cross' | null} Null for a box or an
   *   extent it cannot read.
   */
  function groundInSwitzerland(bbox, extent) {
    if (!Array.isArray(bbox) || bbox.length !== 4 || !bbox.every(Number.isFinite)) return null;
    if (!Array.isArray(extent) || extent.length === 0) return null;
    var west = bbox[0];
    var south = bbox[1];
    var east = bbox[2];
    var north = bbox[3];
    var inside = 0;
    var total = 0;
    for (var i = 0; i < GROUND_SAMPLES; i += 1) {
      for (var j = 0; j < GROUND_SAMPLES; j += 1) {
        var x = west + ((east - west) * i) / (GROUND_SAMPLES - 1);
        var y = south + ((north - south) * j) / (GROUND_SAMPLES - 1);
        total += 1;
        if (inPolygons(extent, x, y)) inside += 1;
      }
    }
    if (inside === total) return 'inside';
    if (inside > 0) return 'cross';
    var vertexInside = extent.some(function (polygon) {
      return polygon[0].some(function (point) {
        return point[0] >= west && point[0] <= east && point[1] >= south && point[1] <= north;
      });
    });
    return vertexInside ? 'cross' : 'outside';
  }

  /** @type {{extent: *, held: Map<string, boolean>, test: CoveragePredicate} | null} */
  var swissTiles = null;

  /**
   * A test of whether a tile holds Swiss ground (SNOW-1728): the
   * ``coverage`` predicate for the steepest-ground-within-40-m tiles, which
   * answer 204 past the border. Its answers are kept, because a size
   * readout asks again on every frame of a pan and the border is 2,339
   * points long.
   *
   * @param {Array | null | undefined} extent ``pwaSwisstopoExtent.EXTENT``.
   * @returns {CoveragePredicate | null} Null without an extent, and then
   *   the tileset's rectangle alone decides.
   */
  function swissTileTest(extent) {
    if (!Array.isArray(extent) || extent.length === 0) return null;
    if (swissTiles && swissTiles.extent === extent) return swissTiles.test;
    /** @type {Map<string, boolean>} */
    var held = new Map();
    var test = function (/** @type {number} */ z, /** @type {number} */ x, /** @type {number} */ y) {
      var key = z + '/' + x + '/' + y;
      var known = held.get(key);
      if (known !== undefined) return known;
      var box = tileBounds(z, x, y);
      // The middle first: it settles most tiles in one look.
      var swiss =
        inPolygons(extent, (box[0] + box[2]) / 2, (box[1] + box[3]) / 2) ||
        groundInSwitzerland(box, extent) !== 'outside';
      held.set(key, swiss);
      return swiss;
    };
    swissTiles = { extent: extent, held: held, test: test };
    return test;
  }

  /**
   * The map a download saves over ground outside Switzerland: the one on
   * screen when it covers every foreign country the ground touches, the
   * Winter map (``FALLBACK_BASEMAP_KEY``) otherwise.
   *
   * @param {string | null | undefined} activeKey
   * @param {string[]} countries The ground's countries beyond Switzerland,
   *   lower case. Empty when they are not known, and then the Winter map,
   *   which draws every country the map carries, is the only safe answer.
   * @param {Object<string, string[]> | null | undefined} countriesByKey
   * @returns {string}
   */
  function foreignBasemapKey(activeKey, countries, countriesByKey) {
    if (!activeKey || activeKey === ELEVATION_BASEMAP_KEY) return FALLBACK_BASEMAP_KEY;
    if (!countries.length) return FALLBACK_BASEMAP_KEY;
    var covered = (countriesByKey && countriesByKey[activeKey]) || [];
    var all = countries.every(function (code) {
      return covered.indexOf(code) >= 0;
    });
    return all ? activeKey : FALLBACK_BASEMAP_KEY;
  }

  /**
   * The countries of the region features a box overlaps, lower case. Each
   * feature is judged by its own bounding box, so a box near a border may
   * name a neighbour it only nearly touches; that errs towards the
   * Winter map, which draws every country (``foreignBasemapKey``).
   *
   * @param {number[] | null | undefined} bbox ``[west, south, east, north]``.
   * @param {Array<Object> | null | undefined} features GeoJSON features
   *   carrying ``properties.country``.
   * @returns {string[]} Empty when the box is unusable or nothing meets it.
   */
  function countriesForBBox(bbox, features) {
    if (!Array.isArray(bbox) || bbox.length !== 4 || !Array.isArray(features)) return [];
    var found = [];
    features.forEach(function (feature) {
      var country = feature && feature.properties && feature.properties.country;
      if (typeof country !== 'string' || !country) return;
      var box = featureBBox(feature);
      if (!box) return;
      var meets = box[0] <= bbox[2] && box[2] >= bbox[0] && box[1] <= bbox[3] && box[3] >= bbox[1];
      var code = country.toLowerCase();
      if (meets && found.indexOf(code) < 0) found.push(code);
    });
    return found;
  }

  /**
   * The maps a download over this ground saves, primary first.
   *
   * Ground in Switzerland saves Swisstopo (``ELEVATION_BASEMAP_KEY``),
   * whatever is on screen. Ground outside it saves the map on screen when
   * that map covers its country, and the Winter map otherwise (Hugo, 9 Nov
   * 2026; OpenFreeMap until SNOW-1615). Ground across the border saves
   * both, Swisstopo first, or the Winter map once when it is both. A region
   * names its country, which settles it; a drawn area or drop zone names a
   * box, placed against ``extent``, and the countries of the regions it
   * overlaps (``countries``). A box whose foreign countries are not known
   * saves the Winter map there. Ground that cannot be placed saves the
   * map on screen, the behaviour before SNOW-1478.
   *
   * SNOW-1473: with the Winter map on screen, ground outside or across the
   * border saves the Winter map alone, past the border included
   * (``beyondAreaUrls``): it draws OpenStreetMap there itself. Since
   * SNOW-1615 that holds for every reader, with no flag.
   *
   * @param {{country?: string | null, bbox?: number[] | null, countries?: string[] | null} | null} ground
   * @param {string | null | undefined} activeKey The map on screen.
   * @param {Object<string, string[]> | null | undefined} countriesByKey
   *   Each map's countries, lower case (``BASEMAP_COUNTRIES``).
   * @param {Array | null | undefined} extent ``pwaSwisstopoExtent.EXTENT``.
   * @returns {string[]} Never empty, and never the same map twice.
   */
  function basemapsForGround(ground, activeKey, countriesByKey, extent) {
    var country =
      ground && typeof ground.country === 'string' && ground.country
        ? ground.country.toLowerCase()
        : null;
    var listed = country
      ? [country]
      : ground && Array.isArray(ground.countries)
        ? ground.countries
        : [];
    var foreign = listed
      .filter(function (code) {
        return typeof code === 'string' && code;
      })
      .map(function (code) {
        return code.toLowerCase();
      })
      .filter(function (code, index, all) {
        return SWISS_COUNTRIES.indexOf(code) < 0 && all.indexOf(code) === index;
      });
    var place = groundPlace(ground, extent);
    // SNOW-1473: the Winter map draws past the border itself.
    var beyond = activeKey === ELEVATION_BASEMAP_KEY;
    if (place === 'inside') return [ELEVATION_BASEMAP_KEY];
    if (place === 'cross') {
      if (beyond) return [ELEVATION_BASEMAP_KEY];
      var across = foreignBasemapKey(activeKey, foreign, countriesByKey);
      // SNOW-1615: the fallback is the Winter map itself, saved once.
      return across === ELEVATION_BASEMAP_KEY
        ? [ELEVATION_BASEMAP_KEY]
        : [ELEVATION_BASEMAP_KEY, across];
    }
    if (place === 'outside') {
      if (beyond) return [ELEVATION_BASEMAP_KEY];
      return [foreignBasemapKey(activeKey, foreign, countriesByKey)];
    }
    return [activeKey || FALLBACK_BASEMAP_KEY];
  }

  /**
   * SNOW-1473: where some ground sits against Switzerland — a region by
   * its country, a drawn box placed against ``extent``
   * (``groundInSwitzerland``). Lifted out of ``basemapsForGround`` so the
   * beyond part asks the same question the map choice does.
   *
   * @param {{country?: string | null, bbox?: number[] | null} | null | undefined} ground
   * @param {Array | null | undefined} extent ``pwaSwisstopoExtent.EXTENT``.
   * @returns {'inside' | 'outside' | 'cross' | null} Null for ground it
   *   cannot place.
   */
  function groundPlace(ground, extent) {
    var country =
      ground && typeof ground.country === 'string' && ground.country
        ? ground.country.toLowerCase()
        : null;
    if (country) return SWISS_COUNTRIES.indexOf(country) >= 0 ? 'inside' : 'outside';
    return groundInSwitzerland(ground ? ground.bbox : null, extent);
  }

  /**
   * The maps one stored area holds, primary first: its ``basemaps`` list
   * where a download since SNOW-1478 wrote one, otherwise one entry read
   * from its top-level ``basemapKey``, ``template`` and ``deps``. Nothing
   * is migrated in place; every reader that judges completeness asks this.
   *
   * @param {Object | null | undefined} record A ``basemap.regions`` /
   *   ``basemap.customAreas`` entry, or a row normalised from one.
   * @returns {Array<{key: string | null, template: *, deps: string[], beyond?: Object}>}
   *   Empty for a record that names no map and no template. ``beyond``
   *   (SNOW-1473) is carried only on an entry that has one.
   */
  function recordBasemaps(record) {
    if (!record || typeof record !== 'object') return [];
    if (Array.isArray(record.basemaps) && record.basemaps.length > 0) {
      return record.basemaps
        .filter(function (entry) {
          return entry && typeof entry === 'object';
        })
        .map(function (entry) {
          var out = {
            key: typeof entry.key === 'string' && entry.key ? entry.key : null,
            template: entry.template || null,
            deps: Array.isArray(entry.deps) ? entry.deps : [],
          };
          // SNOW-1473: the Winter map's part past the border, where the
          // download saved one. A record without it has none.
          if (entry.beyond && typeof entry.beyond === 'object') out.beyond = entry.beyond;
          // And what the run that wrote it knew of that part, so a record
          // from before the part existed can be told from one it did not
          // apply to (`beyondMapMissing` in map_basemap_downloads.js).
          if (entry.beyondChecked && typeof entry.beyondChecked === 'object') {
            out.beyondChecked = entry.beyondChecked;
          }
          return out;
        });
    }
    var key = typeof record.basemapKey === 'string' && record.basemapKey ? record.basemapKey : null;
    if (!key && !record.template) return [];
    return [
      {
        key: key,
        template: record.template || null,
        deps: Array.isArray(record.deps) ? record.deps : [],
      },
    ];
  }

  /**
   * How many vector sources each basemap's style declares, for pricing a
   * map that is not on screen (the live style counts its own). Swisstopo's
   * two styles declare relief and base; every other basemap one.
   */
  var BASEMAP_SOURCE_COUNTS = Object.freeze({ swisstopo_winter: 2, swisstopo_light: 2 });

  /**
   * @param {string | null | undefined} key
   * @returns {number}
   */
  function basemapSourceCount(key) {
    return (key && BASEMAP_SOURCE_COUNTS[key]) || 1;
  }

  /**
   * ``sourceScaledMb`` for a basemap named by key rather than by a live
   * spec: its declared source count at its own per-tile figure.
   *
   * @param {number} mb
   * @param {string | null | undefined} key
   * @param {number} [count]
   * @returns {number}
   */
  function basemapScaledMb(mb, key, count) {
    if (!Number.isFinite(mb)) return mb;
    var sources = basemapSourceCount(key);
    var bytesPerTile = bytesPerTileForBasemap(key);
    var bytesPerMb = 1024 * 1024;
    if (Number.isFinite(count) && count >= 0) {
      return Math.ceil((count * sources * bytesPerTile) / bytesPerMb) + DOWNLOAD_DOCUMENTS_MB;
    }
    var tileMb = Math.max(0, mb - DOWNLOAD_DOCUMENTS_MB);
    return (
      Math.ceil((tileMb * sources * bytesPerTile) / WORST_CASE_BYTES_PER_TILE) +
      DOWNLOAD_DOCUMENTS_MB
    );
  }

  /**
   * Whether a stored area holds every map in ``keys``.
   *
   * @param {Object | null | undefined} record
   * @param {string[]} keys
   * @returns {boolean}
   */
  function recordHoldsBasemaps(record, keys) {
    var held = recordBasemaps(record).map(function (entry) {
      return entry.key;
    });
    return (keys || []).every(function (key) {
      return held.indexOf(key) >= 0;
    });
  }

  /**
   * Whether the service worker can fetch a tile template: an http(s) URL,
   * or one relative to the page. A page-side MapLibre protocol
   * (SNOW-1460's ``osmclip://``) is drawn by the map alone, and a fetch of
   * it fails on the scheme, so a download must never list it.
   *
   * @param {*} url
   * @returns {boolean}
   */
  function isFetchableTileTemplate(url) {
    if (typeof url !== 'string' || !url) return false;
    var scheme = /^([a-z][a-z0-9+.-]*):/i.exec(url);
    if (!scheme) return true;
    var name = scheme[1].toLowerCase();
    return name === 'http' || name === 'https';
  }

  /**
   * A basemap's tile sources, from its style document and the TileJSON
   * each vector source's ``url`` names — the shape
   * ``activeBasemapTileSources`` reads off a live map, for a map that is
   * not on screen. A source with inline ``tiles`` keeps them, as MapLibre
   * does.
   *
   * @param {Object | null | undefined} styleJson
   * @param {Object<string, Object> | null | undefined} tileJsons By source id.
   * @returns {string[][] | null} Null for a style with no vector source
   *   this can resolve.
   */
  function tileSourcesFromStyleDocuments(styleJson, tileJsons) {
    if (!styleJson || typeof styleJson !== 'object' || !styleJson.sources) return null;
    var sources = [];
    Object.keys(styleJson.sources).forEach(function (id) {
      var source = styleJson.sources[id];
      if (!source || source.type !== 'vector') return;
      var doc = tileJsons && tileJsons[id];
      var tiles = Array.isArray(source.tiles)
        ? source.tiles
        : doc && Array.isArray(doc.tiles)
          ? doc.tiles
          : null;
      var urls = (tiles || []).filter(isFetchableTileTemplate);
      if (urls.length) sources.push(urls);
    });
    return sources.length ? sources : null;
  }

  /**
   * Every render dependency of a basemap from its documents — the list
   * ``activeBasemapRenderDependencyURLs`` reads off a live map: the style
   * document's own URL, its sprite JSON and PNG at 1x and 2x, each vector
   * source's TileJSON, and the glyph ranges (``glyphURLs``). Relative URLs
   * resolve against the style's own.
   *
   * @param {string} styleUrl Where ``styleJson`` was fetched from.
   * @param {Object | null | undefined} styleJson
   * @returns {string[]} Empty for a style it cannot read, which every
   *   caller reads as UNKNOWN.
   */
  function renderDependencyUrlsFromStyle(styleUrl, styleJson) {
    if (!styleUrl || !styleJson || typeof styleJson !== 'object') return [];
    var resolve = function (url) {
      try {
        return new URL(url, styleUrl).toString();
      } catch (_err) {
        return null;
      }
    };
    var urls = [styleUrl];
    var sprite = styleJson.sprite;
    var bases = Array.isArray(sprite)
      ? sprite.map(function (s) {
          return s && s.url;
        })
      : [sprite];
    bases.forEach(function (base) {
      if (typeof base !== 'string' || !base) return;
      var absolute = resolve(base);
      if (!absolute) return;
      urls.push(absolute + '.json', absolute + '.png', absolute + '@2x.json', absolute + '@2x.png');
    });
    Object.keys(styleJson.sources || {}).forEach(function (id) {
      var source = styleJson.sources[id];
      if (!source || source.type !== 'vector' || typeof source.url !== 'string') return;
      var absolute = resolve(source.url);
      if (absolute) urls.push(absolute);
    });
    return urls.concat(glyphURLs(styleJson));
  }

  /**
   * The prefix every glyph request for a style shares — its ``glyphs``
   * template cut at the first placeholder; ``''`` when it has none.
   *
   * @param {Object | null | undefined} styleJson
   * @returns {string}
   */
  function glyphPrefixFromStyle(styleJson) {
    var glyphs = styleJson && styleJson.glyphs;
    if (typeof glyphs !== 'string') return '';
    var brace = glyphs.indexOf('{');
    return brace > 0 ? glyphs.slice(0, brace) : '';
  }

  /* ------------------------------------------------------------------ *
   * SNOW-1473: the Winter map's part past the Swiss border.
   *
   * Online, past the border the Winter style is spliced with three
   * page-side protocol sources (static/js/beyond_switzerland_core.js),
   * each answered by a worker that fetches real URLs: `osmclip://`
   * (OpenFreeMap's tiles, static/js/osm_clip_worker.js), `alpinerelief://`
   * (our elevation tiles, AWS Terrarium where ours have none,
   * static/js/alpine_relief_worker.js) and `dem-contours://` (our
   * elevation tiles only, static/js/contour_worker.js). A download on the
   * Winter map saves those URLs, so the workers find them offline. What is
   * saved is the "beyond part", stored on the Winter entry of the record's
   * `basemaps` list:
   *
   *   {osm: {template, deps}, relief: {primary, fallback, fallbackCells},
   *    contours: boolean, overview: {osmBand, reliefBand}}
   *
   * Everything below reads that stored part, never the live style:
   * OpenFreeMap's build id in the tile template rotates, and an area saved
   * under last month's is still whole.
   * docs/decisions/winter-downloads-past-the-border-save-the-osm-and-dem-tiles.md
   * has the why.
   * ------------------------------------------------------------------ */

  /**
   * The Alpine gate the contour worker draws inside — a copy of
   * `beyond_switzerland_core.js`'s `ALPINE_GATE`, which loads only with
   * the flag and never on /offline/. A Vitest holds the two equal.
   */
  var BEYOND_GATE = Object.freeze([
    Object.freeze([5.0, 43.7]),
    Object.freeze([16.6, 43.7]),
    Object.freeze([16.6, 48.3]),
    Object.freeze([5.0, 48.3]),
    Object.freeze([5.0, 43.7]),
  ]);

  /**
   * The relief's second source — a copy of `alpine_relief_core.js`'s
   * `DEM_FALLBACK_TILE_URL`, which loads only with the flag. A Vitest
   * holds the two equal.
   */
  var BEYOND_RELIEF_FALLBACK = 'https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png';

  /** The base layer id the overview past the border is filed under. */
  var BEYOND_OVERVIEW_ID = 'swisstopo_winter-beyond';

  /**
   * The picker map a stored basemap key draws under: the Winter map for
   * the overview past the border, the key itself for any other. What the
   * Downloads sheet names a row and its budget segment by, so the overview
   * reads as the Winter map's rather than as an unknown one.
   *
   * @param {string|null|undefined} key
   * @returns {string} ``''`` for no key.
   */
  function pickerBasemapKey(key) {
    if (typeof key !== 'string' || !key) return '';
    return key === BEYOND_OVERVIEW_ID ? ELEVATION_BASEMAP_KEY : key;
  }

  // The overview's bands, over the gate. Measured on 2 Dec 2026: OpenFreeMap
  // z0-7 is 12.7 MB (z8 adds 14.5, z9 38.1); our relief z6-7 is 4.2 MB
  // (z8 adds 9.5, z9 25.6), AWS's 1.8 MB. z8-9 would cost 35 MB of relief
  // alone, so both stop at z7 and MapLibre draws z8-9 from the z7 tile, as
  // it does under OpenFreeMap's own base layer (`BASE_LAYER_BAND`).
  var BEYOND_OSM_BAND = Object.freeze([0, 7]);
  var BEYOND_RELIEF_BAND = Object.freeze([6, 7]);

  // What that overview costs a device that does not hold it yet, in MB:
  // the measured 12.7 MB of OpenFreeMap and 4.2 MB of our relief, plus the
  // 1.8 MB AWS's relief costs if every tile fell back, rounded up — 19 MB.
  // A one-off: once the overview is held, a download pays nothing for it.
  var BEYOND_OVERVIEW_MB = Math.ceil(12.7 + 4.2 + 1.8);

  /** The band an area's part past the border covers: the download's own. */
  var BEYOND_AREA_BAND = MICRO_BAND;

  /** The shallowest zoom the contour worker draws (`CONTOUR_MIN_ZOOM`). */
  var BEYOND_CONTOUR_MIN_ZOOM = 11;

  // The contour worker reads each tile's eight neighbours as well as the
  // tile. The tile itself is a relief tile already, so only the ring adds:
  // an a-by-b block of cells gains 2a + 2b + 4 tiles, which is at most half
  // the block for any block of 8 by 8 or more. z14 dominates every area's
  // count, and an area too small for that is priced mostly by its
  // documents allowance anyway.
  var BEYOND_RING_SHARE = 0.5;

  // What one Swisstopo tile costs over ground wholly past the border: the
  // two sources answer near-empty tiles there (209 bytes over St Anton at
  // z12). Priced at the full 96 KB, a Chamonix region would read about 2.5
  // times its real size and the ceiling would refuse it.
  var BEYOND_SWISS_OUTSIDE_BYTES_PER_TILE = 4 * 1024;

  // What one OpenStreetMap tile past the border costs: OpenFreeMap's
  // measured figure (mean 25.2 KB, worst-region p99 34.7 KB, see
  // ``BYTES_PER_TILE_BY_BASEMAP``'s comment) at the 50 KB it was priced at
  // while OpenFreeMap was a map choice. Its own constant since SNOW-1615
  // repointed ``FALLBACK_BASEMAP_KEY`` at the Winter map, so the part past
  // the border keeps its price.
  var BEYOND_OSM_BYTES_PER_TILE = 50 * 1024;

  /** Points per side when a tile is placed against the extent. */
  var TILE_SAMPLES = 5;

  /** Per extent, which tiles are wholly inside it, by `z/x/y`. */
  var WHOLLY_INSIDE = new WeakMap();

  /**
   * Whether a download over this ground saves the Winter map's part past
   * the border: the Winter map is the only map saved, and the ground is
   * outside Switzerland or across its border. No flag since SNOW-1615.
   *
   * @param {{country?: string | null, bbox?: number[] | null} | null | undefined} ground
   * @param {string[] | null | undefined} keys The maps the download saves.
   * @param {Array | null | undefined} extent ``pwaSwisstopoExtent.EXTENT``.
   * @returns {boolean}
   */
  function beyondApplies(ground, keys, extent) {
    if (!Array.isArray(keys) || keys.length !== 1) return false;
    if (keys[0] !== ELEVATION_BASEMAP_KEY) return false;
    var place = groundPlace(ground, extent);
    return place === 'outside' || place === 'cross';
  }

  /**
   * Whether a tile lies wholly inside the extent, where the OSM worker
   * answers it empty without a fetch.
   *
   * Conservative: every point of a five-by-five grid over the tile is
   * inside, and no vertex of the extent (a hole's included) lies inside the
   * tile. A tile on the border is never "inside", so a tile the worker
   * would fetch is never skipped; the cost of erring is a few bytes. A tile
   * whose parent is wholly inside is too. Remembered per extent.
   *
   * @param {number} z
   * @param {number} x
   * @param {number} y
   * @param {Array | null | undefined} extent ``pwaSwisstopoExtent.EXTENT``.
   * @returns {boolean} False without an extent.
   */
  function tileWhollyInside(z, x, y, extent) {
    if (!Array.isArray(extent) || extent.length === 0) return false;
    var memo = WHOLLY_INSIDE.get(extent);
    if (!memo) {
      memo = new Map();
      WHOLLY_INSIDE.set(extent, memo);
    }
    var key = z + '/' + x + '/' + y;
    if (memo.has(key)) return memo.get(key);
    var inside;
    if (z > 0 && tileWhollyInside(z - 1, Math.floor(x / 2), Math.floor(y / 2), extent)) {
      inside = true;
    } else {
      inside = _tileWhollyInside(tileBounds(z, x, y), extent);
    }
    memo.set(key, inside);
    return inside;
  }

  /**
   * `tileWhollyInside`'s test, for one tile's bounds.
   *
   * @param {number[]} bounds ``[west, south, east, north]``.
   * @param {Array} extent
   * @returns {boolean}
   */
  function _tileWhollyInside(bounds, extent) {
    var west = bounds[0];
    var south = bounds[1];
    var east = bounds[2];
    var north = bounds[3];
    for (var i = 0; i < TILE_SAMPLES; i += 1) {
      for (var j = 0; j < TILE_SAMPLES; j += 1) {
        var px = west + ((east - west) * i) / (TILE_SAMPLES - 1);
        var py = south + ((north - south) * j) / (TILE_SAMPLES - 1);
        if (!inPolygons(extent, px, py)) return false;
      }
    }
    return !extent.some(function (polygon) {
      return polygon.some(function (ring) {
        return ring.some(function (point) {
          return point[0] > west && point[0] < east && point[1] > south && point[1] < north;
        });
      });
    });
  }

  /**
   * One tile's URL under a template, built as the workers build it
   * (`osm_clip_core.tileUrl`, `alpine_relief_core.tileUrl`): one
   * `replace` per placeholder.
   *
   * @param {string} template
   * @param {number} z
   * @param {number} x
   * @param {number} y
   * @returns {string}
   */
  function _beyondTileURL(template, z, x, y) {
    return _overlayTileURL(template, z, x, y);
  }

  /**
   * Every tile of a blob inside the area band, once each.
   *
   * @param {Object | null | undefined} blob
   * @returns {Array<number[]>} ``[z, x, y]`` triples.
   */
  function _beyondCells(blob) {
    var cells = [];
    var seen = new Set();
    _eachOverlayTile(blob, null, BEYOND_AREA_BAND[0], BEYOND_AREA_BAND[1], null, function (z, x, y) {
      var key = z + '/' + x + '/' + y;
      if (seen.has(key)) return;
      seen.add(key);
      cells.push([z, x, y]);
    });
    return cells;
  }

  /**
   * Whether a tile touches a gate's box — `contour_core.intersectsGate`'s
   * test, strict on every edge as it is.
   *
   * @param {number} z
   * @param {number} x
   * @param {number} y
   * @param {Array | null | undefined} gate A closed ring of ``[lng, lat]``.
   * @returns {boolean}
   */
  function _tileIntersectsGate(z, x, y, gate) {
    if (!Array.isArray(gate) || gate.length === 0) return false;
    var box = _gateBBox(gate);
    var b = tileBounds(z, x, y);
    return b[2] > box[0] && b[0] < box[2] && b[3] > box[1] && b[1] < box[3];
  }

  /**
   * A gate ring's bounding box.
   *
   * @param {Array} gate
   * @returns {number[]} ``[west, south, east, north]``.
   */
  function _gateBBox(gate) {
    var lngs = gate.map(function (point) {
      return point[0];
    });
    var lats = gate.map(function (point) {
      return point[1];
    });
    return [
      Math.min.apply(null, lngs),
      Math.min.apply(null, lats),
      Math.max.apply(null, lngs),
      Math.max.apply(null, lats),
    ];
  }

  /**
   * A tile's 3x3 block, the tile in the middle, as
   * `contour_core.neighbours` builds it: wrapped east and west, cut at the
   * poles.
   *
   * @param {number} z
   * @param {number} x
   * @param {number} y
   * @returns {Array<number[]>} ``[z, x, y]`` triples.
   */
  function _neighbourTiles(z, x, y) {
    var n = Math.pow(2, z);
    var out = [];
    for (var dy = -1; dy <= 1; dy += 1) {
      for (var dx = -1; dx <= 1; dx += 1) {
        var ny = y + dy;
        if (ny < 0 || ny >= n) continue;
        out.push([z, (((x + dx) % n) + n) % n, ny]);
      }
    }
    return out;
  }

  /**
   * Whether a stored beyond part names the templates the URLs are built
   * from.
   *
   * @param {*} beyond
   * @returns {boolean}
   */
  function _beyondReadable(beyond) {
    return (
      !!beyond &&
      typeof beyond === 'object' &&
      !!beyond.osm &&
      typeof beyond.osm.template === 'string' &&
      !!beyond.osm.template &&
      !!beyond.relief &&
      typeof beyond.relief.primary === 'string' &&
      !!beyond.relief.primary &&
      typeof beyond.relief.fallback === 'string' &&
      !!beyond.relief.fallback
    );
  }

  /**
   * The URLs one area's part past the border is made of, over its blob.
   *
   *   - `osm` — OpenFreeMap's tile for every cell not wholly inside the
   *     extent (the OSM worker answers those empty without a fetch).
   *   - `relief` — one elevation tile per cell, ours first (`url`) and
   *     AWS's where ours has none (`fallback`), as the relief worker reads
   *     them. Inside the extent too: the worker fetches there and erases.
   *   - `contours` — with contours on, for each cell at z11 and deeper that
   *     touches the gate and is not wholly inside: the cell and its eight
   *     neighbours, ours only (the contour worker never asks AWS).
   *   - `deps` — the OSM style and TileJSON the OSM worker reads its
   *     template from.
   *
   * @param {Object | null | undefined} beyond The stored part.
   * @param {Object | null | undefined} blob The area's tile blob.
   * @param {Array | null | undefined} extent ``pwaSwisstopoExtent.EXTENT``.
   * @param {Array | null | undefined} gate ``BEYOND_GATE``.
   * @returns {{osm: string[], relief: Array<{url: string, fallback: string, cell: string}>,
   *   contours: string[], deps: string[]}} Every list empty for a part it
   *   cannot read.
   */
  function beyondAreaUrls(beyond, blob, extent, gate) {
    var out = { osm: [], relief: [], contours: [], deps: [] };
    if (!_beyondReadable(beyond) || !blob) return out;
    var osmTemplate = beyond.osm.template;
    var primary = beyond.relief.primary;
    var fallback = beyond.relief.fallback;
    var contourSeen = new Set();
    _beyondCells(blob).forEach(function (cell) {
      var z = cell[0];
      var x = cell[1];
      var y = cell[2];
      var inside = tileWhollyInside(z, x, y, extent);
      if (!inside) out.osm.push(_beyondTileURL(osmTemplate, z, x, y));
      out.relief.push({
        url: _beyondTileURL(primary, z, x, y),
        fallback: _beyondTileURL(fallback, z, x, y),
        cell: z + '/' + x + '/' + y,
      });
      if (!beyond.contours || z < BEYOND_CONTOUR_MIN_ZOOM || inside) return;
      if (!_tileIntersectsGate(z, x, y, gate)) return;
      _neighbourTiles(z, x, y).forEach(function (tile) {
        var url = _beyondTileURL(primary, tile[0], tile[1], tile[2]);
        if (contourSeen.has(url)) return;
        contourSeen.add(url);
        out.contours.push(url);
      });
    });
    out.deps = Array.isArray(beyond.osm.deps) ? beyond.osm.deps.slice() : [];
    return out;
  }

  /**
   * Every URL an area's bucket must hold for its part past the border to
   * draw: the OSM tiles, each relief cell under the template that answered
   * it (AWS for the cells in `relief.fallbackCells`, ours otherwise), the
   * contour tiles and the OSM documents, once each.
   *
   * @param {Object | null | undefined} beyond The stored part.
   * @param {Object | null | undefined} blob
   * @param {Array | null | undefined} extent
   * @param {Array | null | undefined} gate
   * @returns {string[] | null} `[]` for no part; null for a part it cannot
   *   read, or no blob or extent to read it over, which every caller reads
   *   as UNKNOWN, never as complete.
   */
  function beyondExpectedUrls(beyond, blob, extent, gate) {
    if (!beyond) return [];
    if (!_beyondReadable(beyond) || !blob || !blob.z) return null;
    if (!Array.isArray(extent) || extent.length === 0) return null;
    var parts = beyondAreaUrls(beyond, blob, extent, gate);
    var fellBack = new Set(Array.isArray(beyond.relief.fallbackCells) ? beyond.relief.fallbackCells : []);
    var urls = parts.osm.concat(
      parts.relief.map(function (entry) {
        return fellBack.has(entry.cell) ? entry.fallback : entry.url;
      }),
      parts.contours,
      parts.deps,
    );
    return urls.filter(function (url, index) {
      return urls.indexOf(url) === index;
    });
  }

  /**
   * The overview past the border: the zoomed-out OSM and relief tiles over
   * the gate, which the area's own tiles stop short of. Filed in its own
   * base-layer bucket (`BEYOND_OVERVIEW_ID`) and shared by every area past
   * the border. Built from the stored part alone, never the live style.
   *
   * @param {Object | null | undefined} beyond The stored part.
   * @param {Array | null | undefined} gate ``BEYOND_GATE``.
   * @param {Array | null | undefined} extent ``pwaSwisstopoExtent.EXTENT``.
   * @returns {{osm: string[], relief: Array<{url: string, fallback: string, cell: string}>,
   *   deps: string[], bbox: number[]} | null} Null for a part it cannot read.
   */
  function beyondOverviewPlan(beyond, gate, extent) {
    if (!_beyondReadable(beyond) || !Array.isArray(gate) || gate.length === 0) return null;
    var overview = beyond.overview && typeof beyond.overview === 'object' ? beyond.overview : {};
    var osmBand = _band(overview.osmBand, BEYOND_OSM_BAND);
    var reliefBand = _band(overview.reliefBand, BEYOND_RELIEF_BAND);
    var bbox = _gateBBox(gate);
    var osm = [];
    var relief = [];
    _eachRange(tileRangesForBBox(bbox, osmBand[0], osmBand[1]), function (z, x, y) {
      if (!tileWhollyInside(z, x, y, extent)) osm.push(_beyondTileURL(beyond.osm.template, z, x, y));
    });
    _eachRange(tileRangesForBBox(bbox, reliefBand[0], reliefBand[1]), function (z, x, y) {
      relief.push({
        url: _beyondTileURL(beyond.relief.primary, z, x, y),
        fallback: _beyondTileURL(beyond.relief.fallback, z, x, y),
        cell: z + '/' + x + '/' + y,
      });
    });
    return {
      osm: osm,
      relief: relief,
      deps: Array.isArray(beyond.osm.deps) ? beyond.osm.deps.slice() : [],
      bbox: bbox,
    };
  }

  /**
   * A stored band, or the default.
   *
   * @param {*} band
   * @param {number[]} fallback
   * @returns {number[]}
   */
  function _band(band, fallback) {
    return Array.isArray(band) && band.length === 2 && band.every(Number.isFinite) ? band : fallback;
  }

  /**
   * Visit every tile of rectangle ranges.
   *
   * @param {Object<string, number[]>} ranges ``tileRangesForBBox``'s shape.
   * @param {function(number, number, number): void} visit
   * @returns {void}
   */
  function _eachRange(ranges, visit) {
    Object.keys(ranges).forEach(function (zKey) {
      var z = Number(zKey);
      var r = ranges[zKey];
      for (var y = r[2]; y <= r[3]; y += 1) {
        for (var x = r[0]; x <= r[1]; x += 1) visit(z, x, y);
      }
    });
  }

  /**
   * What one cell of the part past the border costs: an OpenStreetMap
   * tile from OpenFreeMap (`BEYOND_OSM_BYTES_PER_TILE`), an elevation tile
   * for the relief (`ELEVATION_BYTES_PER_TILE`) and, with contours on, the
   * share of the neighbour ring the contour tiles add
   * (`BEYOND_RING_SHARE`). The contour tiles themselves are the relief's.
   *
   * @param {boolean} contours
   * @returns {number} Bytes.
   */
  function beyondBytesPerCell(contours) {
    return (
      BEYOND_OSM_BYTES_PER_TILE +
      ELEVATION_BYTES_PER_TILE +
      (contours ? ELEVATION_BYTES_PER_TILE * BEYOND_RING_SHARE : 0)
    );
  }

  /**
   * What the part past the border costs over a blob of ``count`` tiles, in
   * MB, rounded up. No documents allowance: the run's own covers the two
   * OSM documents.
   *
   * @param {number} count
   * @param {boolean} contours
   * @returns {number} 0 for no tiles.
   */
  function beyondScaledMb(count, contours) {
    var n = Number(count);
    if (!Number.isFinite(n) || n <= 0) return 0;
    return Math.ceil((n * beyondBytesPerCell(!!contours)) / (1024 * 1024));
  }

  /**
   * What one cell of a Winter download past the border costs, its part
   * past the border included: Swisstopo's two sources (near-empty tiles
   * over ground wholly outside, `BEYOND_SWISS_OUTSIDE_BYTES_PER_TILE`) and
   * `beyondBytesPerCell`.
   *
   * @param {'outside' | 'cross' | string | null} place `groundPlace`'s answer.
   * @param {boolean} contours
   * @returns {number} Bytes.
   */
  function beyondDownloadPerCell(place, contours) {
    var swissPerTile =
      place === 'outside'
        ? BEYOND_SWISS_OUTSIDE_BYTES_PER_TILE
        : bytesPerTileForBasemap(ELEVATION_BASEMAP_KEY);
    return basemapSourceCount(ELEVATION_BASEMAP_KEY) * swissPerTile + beyondBytesPerCell(!!contours);
  }

  self.pwaBasemapDownloadCore = Object.freeze({
    // SNOW-1583: what a downloaded area holds, part by part.
    AREA_PARTS: AREA_PARTS,
    areaOutcome: areaOutcome,
    contentOutcome: contentOutcome,
    fetchLanded: fetchLanded,
    retryableFrom: retryableFrom,
    mergeParts: mergeParts,
    recordOutcome: recordOutcome,
    zoomRows: zoomRows,
    tileSources: tileSources,
    tileSourceCount: tileSourceCount,
    tileSourcesKey: tileSourcesKey,
    tileURLs: tileURLs,
    basemapKeyForTileSources: basemapKeyForTileSources,
    bytesPerTileForBasemap: bytesPerTileForBasemap,
    bytesPerTileForSources: bytesPerTileForSources,
    sourceScaledMb: sourceScaledMb,
    rangesToTileURLs: rangesToTileURLs,
    lonLatToTile: lonLatToTile,
    tileRangesForBBox: tileRangesForBBox,
    tileCount: tileCount,
    centreTile: centreTile,
    buildBlob: buildBlob,
    circleBlob: circleBlob,
    circleBlobForBBox: circleBlobForBBox,
    budgetScaleForBBox: budgetScaleForBBox,
    hasStorageHeadroom: hasStorageHeadroom,
    deviceCeilingMb: deviceCeilingMb,
    bboxPolygon: bboxPolygon,
    tileBounds: tileBounds,
    featureBBox: featureBBox,
    bboxFromZoomRanges: bboxFromZoomRanges,
    areaBBox: areaBBox,
    areaContentURLs: areaContentURLs,
    resortSheetURL: resortSheetURL,
    forwardContentDays: forwardContentDays,
    regionSheetURL: regionSheetURL,
    areaItemURLs: areaItemURLs,
    areaItemExpectation: areaItemExpectation,
    attestedExpectation: attestedExpectation,
    withProblemTerrain: withProblemTerrain,
    // SNOW-1417: SAC tours and community reports in an area.
    tourBoxes: tourBoxes,
    tourBoxURL: tourBoxURL,
    tourPlan: tourPlan,
    reportsInBox: reportsInBox,
    routesInBox: routesInBox,
    resortItems: resortItems,
    withPublicItems: withPublicItems,
    problemTerrainURL: problemTerrainURL,
    stampContentRecord: stampContentRecord,
    favouriteSheetURL: favouriteSheetURL,
    weatherDetailURL: weatherDetailURL,
    cachedTilesFromURLs: cachedTilesFromURLs,
    gridZoomFor: gridZoomFor,
    tileGridPlan: tileGridPlan,
    blobFullyCached: blobFullyCached,
    missingRenderDependencies: missingRenderDependencies,
    styleFontstacks: styleFontstacks,
    glyphURLs: glyphURLs,
    terrainClassTileURLs: terrainClassTileURLs,
    areaTerrainClassTileURLs: areaTerrainClassTileURLs,
    terrainClassTileCount: terrainClassTileCount,
    terrainClassMb: terrainClassMb,
    terrainMsaMb: terrainMsaMb,
    terrainScaledBytesPerTile: terrainScaledBytesPerTile,
    elevationTileURLs: elevationTileURLs,
    elevationTileCount: elevationTileCount,
    elevationMb: elevationMb,
    areaElevationTileURLs: areaElevationTileURLs,
    elevationAreaBoxes: elevationAreaBoxes,
    areaIdForRegion: areaIdForRegion,
    regionIdForArea: regionIdForArea,
    generateCustomAreaId: generateCustomAreaId,
    isCustomAreaId: isCustomAreaId,
    areaIdForBaseLayer: areaIdForBaseLayer,
    isBaseLayerAreaId: isBaseLayerAreaId,
    baseLayerBasemapKey: baseLayerBasemapKey,
    intersectBBox: intersectBBox,
    baseLayerBBox: baseLayerBBox,
    baseLayerBand: baseLayerBand,
    baseLayerBlob: baseLayerBlob,
    baseLayerTileURLs: baseLayerTileURLs,
    isTileEntryURL: isTileEntryURL,
    baseLayerStaleEntries: baseLayerStaleEntries,
    pinnedCacheName: pinnedCacheName,
    planEviction: planEviction,
    MICRO_BAND: MICRO_BAND,
    BASE_LAYER_BAND: BASE_LAYER_BAND,
    BASE_LAYER_BANDS: BASE_LAYER_BANDS,
    WORST_CASE_BYTES_PER_TILE: WORST_CASE_BYTES_PER_TILE,
    BYTES_PER_TILE_BY_BASEMAP: BYTES_PER_TILE_BY_BASEMAP,
    DOWNLOAD_CEILING_MB: DOWNLOAD_CEILING_MB,
    DOWNLOAD_DOCUMENTS_MB: DOWNLOAD_DOCUMENTS_MB,
    TERRAIN_CLASS_BYTES_PER_TILE: TERRAIN_CLASS_BYTES_PER_TILE,
    TERRAIN_MSA_BYTES_PER_TILE: TERRAIN_MSA_BYTES_PER_TILE,
    ELEVATION_BYTES_PER_TILE: ELEVATION_BYTES_PER_TILE,
    ELEVATION_BAND: ELEVATION_BAND,
    ELEVATION_PARENT_MIN_ZOOM: ELEVATION_PARENT_MIN_ZOOM,
    ELEVATION_BASEMAP_KEY: ELEVATION_BASEMAP_KEY,
    elevationBasemap: elevationBasemap,
    // SNOW-1478: which maps a download saves, and from what.
    FALLBACK_BASEMAP_KEY: FALLBACK_BASEMAP_KEY,
    SWISS_COUNTRIES: SWISS_COUNTRIES,
    groundInSwitzerland: groundInSwitzerland,
    swissTileTest: swissTileTest,
    basemapsForGround: basemapsForGround,
    countriesForBBox: countriesForBBox,
    recordBasemaps: recordBasemaps,
    recordHoldsBasemaps: recordHoldsBasemaps,
    basemapSourceCount: basemapSourceCount,
    basemapScaledMb: basemapScaledMb,
    isFetchableTileTemplate: isFetchableTileTemplate,
    tileSourcesFromStyleDocuments: tileSourcesFromStyleDocuments,
    renderDependencyUrlsFromStyle: renderDependencyUrlsFromStyle,
    glyphPrefixFromStyle: glyphPrefixFromStyle,
    // SNOW-1473: the Winter map's part past the Swiss border.
    groundPlace: groundPlace,
    beyondApplies: beyondApplies,
    tileWhollyInside: tileWhollyInside,
    beyondAreaUrls: beyondAreaUrls,
    beyondExpectedUrls: beyondExpectedUrls,
    beyondOverviewPlan: beyondOverviewPlan,
    beyondBytesPerCell: beyondBytesPerCell,
    beyondScaledMb: beyondScaledMb,
    beyondDownloadPerCell: beyondDownloadPerCell,
    BEYOND_GATE: BEYOND_GATE,
    BEYOND_RELIEF_FALLBACK: BEYOND_RELIEF_FALLBACK,
    BEYOND_OVERVIEW_MB: BEYOND_OVERVIEW_MB,
    pickerBasemapKey: pickerBasemapKey,
    BEYOND_OVERVIEW_ID: BEYOND_OVERVIEW_ID,
    BEYOND_OSM_BAND: BEYOND_OSM_BAND,
    BEYOND_RELIEF_BAND: BEYOND_RELIEF_BAND,
    BEYOND_AREA_BAND: BEYOND_AREA_BAND,
    BEYOND_CONTOUR_MIN_ZOOM: BEYOND_CONTOUR_MIN_ZOOM,
    BEYOND_RING_SHARE: BEYOND_RING_SHARE,
    BEYOND_SWISS_OUTSIDE_BYTES_PER_TILE: BEYOND_SWISS_OUTSIDE_BYTES_PER_TILE,
    BEYOND_OSM_BYTES_PER_TILE: BEYOND_OSM_BYTES_PER_TILE,
    STORAGE_HEADROOM_FACTOR: STORAGE_HEADROOM_FACTOR,
    DOWNLOAD_BUDGET_MB: DOWNLOAD_BUDGET_MB,
    PINNED_CACHE_PREFIX: PINNED_CACHE_PREFIX,
    CUSTOM_AREA_ID: CUSTOM_AREA_ID,
    GLYPH_RANGES: GLYPH_RANGES,
  });
})();
