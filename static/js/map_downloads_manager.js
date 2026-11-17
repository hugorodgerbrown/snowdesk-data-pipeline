/*
 * static/js/map_downloads_manager.js — the "Manage downloads" sheet
 * (SNOW-588; the way in rewritten by SNOW-634; SNOW-635 adds Rename and
 * lets more than one custom area be listed).
 *
 * The DOM half of the surface that answers "what have I stored offline on
 * this device, and what is it costing me". Every piece of arithmetic and
 * ordering lives in static/js/basemap_manage_core.js, which is unit-tested
 * directly; this file is what turns that into a sheet, and deliberately
 * holds no logic worth testing without a DOM.
 *
 * Markup: apps/map/templates/public/partials/_map_downloads_sheet.html.
 * SNOW-1518: the sheet is Saved's fifth tab, Saved › Downloads
 * (docs/decisions/saved-is-one-panel-on-every-screen.md). It is attached
 * through ``window.MapSheet.attach``, as the other four Saved sheets are,
 * for its detents, drag, hand-off and its place in the one-overlay
 * registry, and ``window.pwaDownloadsSheet`` (``{open, close, isOpen}``)
 * is the controller saved_panel.js switches to. Every way in from outside
 * Saved goes through ``window.pwaSavedPanel.switchTo('downloads')``:
 * ``#map-custom-download-control`` (the Saved rail's Downloads roundel —
 * public/partials/_map_custom_download_control.html; since SNOW-1520 its
 * click belongs to saved_panel.js, ``window.pwaSavedPanel.openAt``),
 * the layers menu's Downloaded areas row and the account menu's Downloads
 * (``[data-downloads-open]``, public/partials/_map_layers_downloads_row.html),
 * the restore notice, the region control's Sync confirm
 * (``window.pwaDownloadsManager.sync``) and the two URLs: ``?downloads=open``,
 * the account menu's link from another page, which ``_openFromUrl`` below
 * reads, and ``?panel=downloads``, which map.js's panel bridge reads.
 * ``window.pwaDownloadsManager`` keeps the operations other modules call:
 * ``refresh``, ``sync`` and the roundel's ``toggle``.
 * SNOW-588 through SNOW-632 reached this sheet only via a
 * ``[data-menu-action="manage-downloads"]`` row buried in the layers menu,
 * while the roundel opened a DIFFERENT surface directly (the "Download a
 * custom area" framing overlay); SNOW-634 collapsed the two — that menu
 * row is gone, and "Download a custom area" moved INTO this sheet instead,
 * as the ``[data-panel-add]`` trigger handled below.
 *
 * ## What it reads and writes
 *
 * Everything here is device-local by nature: Cache Storage is per-browser,
 * so the same account on a phone and a laptop has two independent sets of
 * downloads and two independent budgets.
 *
 * The downloads themselves live in TWO ``meta:app`` rows, and this module
 * reads NEITHER directly — it goes through ``map.js``'s
 * ``basemapDownloadedAreas()`` (see the bridges section below):
 *
 *   basemap.regions      An array, one entry per downloaded region, keyed
 *                        by ``region_id``. Written by the per-region
 *                        download control.
 *   basemap.customAreas  An array (SNOW-635 — was a single row through
 *                        SNOW-634), one entry per user-framed area.
 *                        Written by the custom-area control.
 *
 * Neither key is the Cache Storage bucket id — that is
 * ``areaIdForRegion(region_id)`` or the custom area's own minted id
 * (``generateCustomAreaId`` / ``isCustomAreaId``) — which is the single
 * most important reason not to read them here. An earlier version of this
 * module read a ``basemap.areas`` row that no writer has ever produced,
 * and every test passed, because the tests seeded that row themselves. The
 * area list and the delete now both go through the code the download
 * controls and the eviction planner already use, so this surface cannot
 * disagree with them about what is on disk.
 *
 *   basemap.budgetMb    The standing budget, read by SNOW-586's eviction
 *                       planner. This surface is the only thing that ever
 *                       writes it, and the one row it touches directly.
 *
 * ## A row can be listed and still not render (SNOW-844)
 *
 * Until that ticket the only question any surface asked about a download
 * was tile coverage, so an area whose bucket held every tile and none of
 * the documents MapLibre needs to draw them — the style JSON, each vector
 * source's TileJSON, the sprite — was listed as a normal download and came
 * up blank offline. ``markIncompleteRows`` below asks the other half of
 * the question, and such a row takes the same "Incomplete" line an orphan
 * does plus a Repair control an orphan does not get: there IS a record
 * behind it, and it names exactly what to fetch.
 *
 * The rule deciding WHICH dependency list a row is judged against is not
 * this module's — both download roundels apply it too, so it lives once in
 * map_basemap_downloads.js (``areaRenderDependencyUrls``) and is reached
 * through the bridge. Its third case is the one that matters here: this
 * sheet lists rows for basemaps that are not on screen, and for a record
 * that names no dependencies those URLs are unknowable, so the row is
 * skipped rather than accused.
 *
 * ## Deleting is a bucket delete, not a tile sweep
 *
 * SNOW-586 gives every download its own cache
 * (``snowdesk-basemap-pinned-<areaId>``), so removing one is a single
 * ``caches.delete()`` plus the matching record entry — atomic per area,
 * where the custom-area control previously had to re-derive the old URL
 * set from ``buildBlob`` and delete entry by entry, silently leaving
 * orphan tiles if it failed part-way. That is why this ticket depends on
 * that one: an itemised list with a working delete is only honest if
 * deleting cannot half-succeed.
 *
 * Both halves are ``map.js``'s ``evictBasemapAreas``, which this module
 * calls rather than reimplements. Deleting an area means taking an area
 * id back to the right half of the right record — the region array or the
 * custom-area array — and the eviction path already does exactly that, for
 * the budget planner. A second implementation here would be the same
 * decision made twice, and the one that ran less often would be the one
 * that rotted.
 *
 * ``evictBasemapAreas`` is best-effort per area and reports nothing, so
 * the outcome is confirmed by re-reading the area list and checking the
 * id is gone — which is a stronger check than a return value anyway: it
 * verifies the state, not the attempt.
 *
 * ## Renaming (SNOW-635)
 *
 * A custom area's default label is "Custom area N" — filled into
 * ``area.name`` by ``map.js``'s ``basemapDownloadedAreas()`` itself, from
 * the record's ``ordinal``, in memory only and never persisted (storing
 * the interpolated string would freeze the user's language at download
 * time). By the time a row reaches this module, ``row.label`` is already
 * the right text to show — stored name or numbered default, uniformly —
 * so this module needs no ``ordinal``-aware fallback of its own; it just
 * renders ``row.label``.
 *
 * SNOW-658 (Hugo's map-panel design): renaming happens IN PLACE on the
 * row's label, opened by the row's PENCIL — the label itself was a second
 * trigger for a day and is inert again (see static/js/inline_rename.js's
 * ``rowFor``). The pencil reveals the editor the row template already
 * rendered; ``window.pwaInlineRename`` owns the
 * interaction — shared with the favourites panel, which renames the same
 * way — and this module supplies only the commit:
 * ``window.pwaBasemapDownloads.rename(areaId, name)`` (map.js's own
 * bridge — see the bridges section below), then a re-render. The
 * ``window.prompt`` this replaces was defended as "no new markup, no
 * focus trap, no Escape handling"; the design's answer is that a modal
 * browser dialogue covering the row it renames is not a saving.
 *
 * Only a ``renameable`` row (a custom area with a real record behind it,
 * per ``basemap_manage_core.js``'s ``manageRows``) shows the pencil or
 * carries the editor — a region's name is its real name, and an orphaned
 * bucket has no record entry left to write one onto. ``buildRow`` strips
 * both from every other row.
 *
 * ## Why it re-clones its body on every open
 *
 * The sheet is rebuilt from its ``<template>`` each time it opens rather
 * than being updated in place. Downloads and evictions both happen while
 * this sheet is closed (a download run, or SNOW-586 evicting to make room),
 * so anything cached in the DOM between opens is a stale row waiting to be
 * shown. Rebuilding is a few dozen nodes and removes the whole class of
 * bug.
 *
 * ## Offline gating is applied at render time (SNOW-637)
 *
 * Everything this sheet does to what is ALREADY stored — listing, sizing,
 * renaming, deleting — works offline, and must: storage pressure is felt
 * exactly when there is no connection to relieve it. Starting a NEW
 * download is the one thing that cannot, so ``[data-panel-add]`` is
 * disabled and relabelled while the app is not using the network, keeping the
 * control visible rather than hiding it (the treatment
 * map_layer_sync_status.js established for uncached rows offline). SNOW-748:
 * "not using the network" is ``networkInUse()``, not ``navigator.onLine`` —
 * a mode the user forced from the network menu's "Offline mode" row leaves
 * the interface up and the network out of bounds.
 *
 * That gating lives inside ``render()`` because of the re-clone above: a
 * listener or attribute bound to the trigger at boot is thrown away with
 * the previous body on the next open. A ``snowdesk:connectivity-changed``
 * listener re-renders an OPEN sheet so a connection dropped mid-use lands
 * immediately, and the click handler keeps its own ``networkInUse()``
 * check as the race guard for the gap between paint and tap.
 *
 * ## Its map.js dependencies are four narrow bridges
 *
 * Everything this module needs from static/js/map.js is module scope
 * there, so it reaches it through four small frozen globals that file
 * exposes:
 *
 *   window.pwaDownloadedOverlay  (SNOW-645 review) ``show()``, ``hide()``
 *                                and ``isEnabled()`` for the downloaded-
 *                                tiles map overlay (SNOW-658 review: its
 *                                ``isVisible()`` answers from the drawn
 *                                layers instead, which is the roundel
 *                                ring's question, not this switch's).
 *                                ``open()`` calls
 *                                ``show()`` unconditionally; the in-sheet
 *                                "Available offline" toggle's own change
 *                                handler is the ONLY thing that ever calls
 *                                ``hide()`` — closing the sheet does not,
 *                                because it is bottom-docked and
 *                                full-width on mobile
 *                                (includes/_overlay_sheet.html), and
 *                                binding visibility to "sheet is open"
 *                                left the squares this overlay draws
 *                                permanently covered by the thing showing
 *                                them. ``render()`` reads ``isVisible()``
 *                                back to paint the toggle, rather than
 *                                keeping a flag of its own that could
 *                                drift from it.
 *   window.pwaBasemapDownloads   ``areas()``, ``evict(ids)``, (SNOW-635)
 *                                ``rename(areaId, name)``, (SNOW-645)
 *                                ``basemapLabel(key)`` and (SNOW-832)
 *                                ``basemapOrder()`` — the read, the
 *                                delete, the rename, and the two halves
 *                                of a group heading: what a basemap is
 *                                called and where it sits in the picker's
 *                                own order. Without it the sheet opens
 *                                and honestly reports that it can see
 *                                nothing, which is the truthful answer
 *                                when the module that owns the records
 *                                hasn't loaded.
 *                                SNOW-832 dropped a fourth call this
 *                                module used to make, for an orphaned
 *                                bucket's inferred basemap: it existed to
 *                                tint that row's left-edge rule, and
 *                                identity moved to the group heading,
 *                                which is a claim about belonging that an
 *                                inference may not make. The inference
 *                                went with the rule, so the bridge no
 *                                longer offers it.
 *   window.pwaMapOverlays        ``register()`` + ``opening()`` (SNOW-658).
 *                                This sheet used to close ONE named
 *                                sibling on its way in
 *                                (``window.pwaLayersMenu.close()``) and
 *                                nothing else, and nothing closed it. It
 *                                now registers with the shared map-overlay
 *                                registry
 *                                (static/js/map_overlay_exclusivity.js)
 *                                and announces its own open, so it closes
 *                                every other overlay and every other
 *                                overlay closes it, without either naming
 *                                the other. Optional — without it the
 *                                overlays simply stop being exclusive.
 *   window.pwaCustomAreaDownload SNOW-634's third bridge: ``openFraming()``,
 *                                called by ``[data-panel-add]`` below
 *                                once this sheet has hidden itself. Optional
 *                                — without it the trigger is a dead click,
 *                                which is no worse than the sheet failing
 *                                to open at all when its OWN bridge is
 *                                missing.
 *
 * The budget row (``basemap.budgetMb``) is the one piece of storage this
 * module touches directly, because it is the only thing that ever writes
 * it; ``map.js``'s ``basemapDownloadBudgetBytes()`` is the reader.
 *
 * ## Its one non-map dependency (SNOW-749)
 *
 * ``window.pwaDownloadsSync`` (static/js/downloads_sync.js) — the account
 * half. Three uses: an account-only row's Forget calls ``forget()``
 * (SNOW-1135 — the trash on a row this device holds is local only and
 * never touches the account), ``isEnabled()`` decides nothing on its own
 * (see ``_handleDeleteClick``, which keys its copy off the ROW), and this
 * module owns the one call to ``adopt()``, on DOMContentLoaded. That last
 * one is here rather than in ``downloads_sync.js`` itself because a module
 * that self-invokes on load is a module whose behaviour cannot be reasoned
 * about from its call sites — and because this file already computes the
 * flag-and-session pair the call is conditional on. Optional throughout:
 * without it the sheet is exactly what it was before that ticket.
 */

(function mapDownloadsManagerInit() {
  'use strict';

  var SHEET_ID = 'map-downloads-sheet';
  var BODY_TEMPLATE_ID = 'map-downloads-body-template';
  var ROW_TEMPLATE_ID = 'map-downloads-row-template';
  // SNOW-832: one basemap group, cloned per group that has rows. A
  // sibling of the row template rather than nested inside the body one —
  // see the sheet template's own comment for why.
  var GROUP_TEMPLATE_ID = 'map-downloads-group-template';

  // The one storage row this module touches directly. The downloads
  // themselves live in two records read through window.pwaBasemapDownloads
  // (see the module header); this is the only one nothing else writes.
  var BUDGET_KEY = 'basemap.budgetMb';

  var sheet = document.getElementById(SHEET_ID);
  var bodyTemplate = document.getElementById(BODY_TEMPLATE_ID);
  var rowTemplate = document.getElementById(ROW_TEMPLATE_ID);
  var groupTemplate = document.getElementById(GROUP_TEMPLATE_ID);
  if (!sheet || !bodyTemplate || !rowTemplate || !groupTemplate) return;
  if (!window.MapSheet || typeof window.MapSheet.attach !== 'function') return;

  // SNOW-1518: Saved › Downloads is attached like the other four Saved
  // sheets: detents, drag and hand-off on a phone, the desktop's left
  // dock, Escape and a tap outside, and the one-overlay registry
  // (window.pwaMapOverlays). The frame roundel is its trigger, so its own
  // second tap is not read as a tap outside. The body is re-cloned by
  // render() on every open, so the controller's emptying on close costs
  // nothing.
  var controller = window.MapSheet.attach(sheet, {
    triggerSelector: '#map-custom-download-control',
    // SNOW-1518: a Saved tab; every Saved roundel opens or switches it.
    savedTab: true,
  });

  /**
   * SNOW-748: true when the app is actually using the network — the interface
   * is up AND no offline mode is in force.
   *
   * The gating below used ``navigator.onLine``, which stays true under a mode
   * the user forced from the network menu's "Offline mode" row: the sheet went
   * on offering "Add an area" while the header symbol said the app was offline
   * and the worker refused the run. ``pwa_offline.js`` owns the answer, and its
   * ``snowdesk:connectivity-changed`` broadcast (listened for below) is what
   * re-renders an open sheet when it changes.
   *
   * @returns {boolean}
   */
  function networkInUse() {
    var connectivity = window.pwaConnectivity;
    return connectivity ? connectivity.isOnline() : navigator.onLine !== false;
  }

  /**
   * Translated strings, lifted out of the strings template.
   *
   * ``makemessages`` only scans templates and Python, so every string this
   * module renders is server-rendered into a hidden template and read back
   * here rather than written as a JS literal — which would ship
   * untranslatable English to every locale.
   *
   * SNOW-620: this module was the reference implementation, and its reader
   * is now the shared one in static/js/i18n_strings.js — eight more
   * surfaces needed it, and its two non-obvious details (whitespace
   * collapsed rather than trimmed; substitution by name rather than
   * position) are exactly the kind that get lost in a re-implementation.
   *
   * @type {Object<string, string>}
   */
  var STRINGS = self.pwaStrings.read('map-downloads-strings-template', {
    // SNOW-645 review: an orphaned row (SNOW-612) is labelled by what it
    // IS — the leftovers of a download that never finished — with no
    // resume affordance (considered and dropped: a custom-area orphan has
    // no record to rebuild from, and a link that silently does nothing
    // for one of the two row kinds is worse than no link for either).
    // "Incomplete download" shortened to "Incomplete" in a later review
    // pass, matching Hugo's second mock.
    'kind-incomplete': 'Incomplete',
    // 12 Nov 2026 (Hugo): what the "Incomplete" popover on the row says.
    'incomplete-title-failed': 'Download failed',
    'incomplete-body-region':
      "This area has not been fully downloaded. Choose Retry in the … menu to get the rest.",
    'incomplete-body-custom':
      "This area has not been fully downloaded. Remove it and frame the area again.",
    'incomplete-title-missing': 'Part of the map is missing',
    'incomplete-body-missing':
      "This area has not been fully downloaded. Choose Sync now in the … menu to get the rest.",
    'complete-download-row-label': 'Retry downloading %(name)s',
    // SNOW-832: what KIND of download a row is. It used to be said by the
    // heading the row sat under (SNOW-645's REGIONS / CUSTOM AREAS); the
    // headings now name basemaps, so the kind moved into the row's own
    // meta line beside the size — "Region · 5.1 MB". The separator lives
    // inside `row-meta` rather than being concatenated here, matching how
    // every server-rendered meta line on the other panels is written
    // (favourites' "{{ region }} · saved {{ when }}").
    // SNOW-951: the Sync now control's accessible name, and the toast for
    // a run where either half fell short. One pair in place of the two
    // (Repair's and Refresh's) this ticket removed — the control is one
    // control now, and a user who cannot tell the halves apart cannot act
    // on being told which of them missed. Same pattern as every other row
    // action: a row cloned from a <template> has no name until buildRow
    // fills it.
    'sync-row-label': 'Sync %(name)s now',
    // SNOW-1487: the toast a sync ends on, one clause per area, in place
    // of SNOW-951's one "couldn't be brought up to date" — see
    // `syncOutcomeToast`.
    'sync-done-ready': '%(name)s: up to date',
    'sync-done-unfinished': "%(name)s: didn't finish",
    'sync-done-stopped': '%(name)s: stopped',
    'sync-done-absent': '%(name)s: download it again',
    // SNOW-1487: the line under Sync all — see `paintSyncFoot`.
    'sync-foot': 'Last synced %(when)s',
    'sync-foot-unfinished-one': "Last synced %(when)s · 1 area didn't finish",
    'sync-foot-unfinished': "Last synced %(when)s · %(count)s areas didn't finish",
    // SNOW-1487: the row a sync is on, and the rows still to come — see
    // `paintRowProgress`.
    'row-step-map': 'Saving the map',
    'row-step-terrain': 'Saving terrain',
    'row-step-bulletins': 'Saving bulletins',
    'row-step-weather': 'Saving weather',
    'row-step-things': 'Saving your trips and pins',
    'row-step-counts': '%(done)s of %(total)s',
    'row-waiting': 'Waiting',
    // SNOW-1487: the notice under a row whose last sync could not add the
    // Swiss map or the terrain data — see `paintStepNotices`.
    'step-part-basemap': 'The Swiss map',
    'step-part-terrain': 'Terrain',
    'step-notice-network': "%(part)s didn't finish: the connection dropped.",
    'step-notice-interrupted': '%(part)s stopped part way.',
    'step-notice-budget': '%(part)s would take you over your download limit.',
    'step-notice-quota': "%(part)s won't fit: this phone is nearly full.",
    'step-notice-plan': "%(part)s couldn't be reached.",
    'step-remedy-network': 'Try again',
    'step-remedy-interrupted': 'Carry on',
    'step-remedy-plan': 'Try again',
    'step-remedy-budget': 'Change limit',
    // SNOW-1488: the header menu's Copy report.
    'report-copied': 'Report copied. Paste it into a message to send it.',
    'report-copy-failed': "The report couldn't be copied.",
    // SNOW-1420: each row's offline answer — see `paintRowAnswer`.
    'area-status-ready': 'Works offline',
    'area-reason-conditions': 'Bulletins out of date',
    'area-reason-things': 'Some trips or pins missing',
    'area-reason-terrain': 'Terrain not saved',
    'area-status-open-map': 'Map data missing',
    'area-status-unknown': 'Not checked yet',
    'area-status-running': 'Syncing…',
    // SNOW-1418: the inventory under a row — see `fillInventory`.
    'inventory-toggle-label': "What's in %(name)s",
    'inventory-map': 'Map',
    'inventory-terrain': 'Terrain',
    'inventory-bulletin': 'Avalanche bulletin',
    'inventory-weather': 'Weather',
    'inventory-routes': 'Your routes',
    'inventory-trips': 'Trips',
    'inventory-places': 'Saved places',
    'inventory-tours': 'SAC tours',
    'inventory-resorts': 'Ski resorts',
    'inventory-reports': 'Community reports',
    'inventory-today': 'Today',
    'inventory-never': 'Not saved',
    'inventory-at': '%(day)s %(time)s',
    'inventory-status-yes': 'Works offline',
    'inventory-status-partial': 'Needs a sync',
    'inventory-status-missing': 'Missing',
    'inventory-status-unknown': 'Not checked yet',
    // SNOW-1487: the Swisstopo map an area in Switzerland still lacks.
    'inventory-swiss': 'Swiss map',
    'inventory-not-added': 'Not added yet',
    // SNOW-932: the subtitle clause for a row whose CONTENT half fell
    // short. A separate word from 'kind-incomplete' on purpose — this
    // row's map DRAWS and the area IS available offline; it is the
    // bulletins that are behind.
    'kind-content-incomplete': 'Bulletins not saved',
    // SNOW-1139: the clause for a row whose bulletins are from an earlier
    // day — the record's `contentAt`, dated. Absent for today's.
    'kind-content-saved': 'Bulletins saved %(date)s',
    // SNOW-1133: an account-only area nobody named — see unnamedAreaLabel.
    'unnamed-area': 'Area saved %(date)s',
    'unnamed-area-undated': 'Unnamed area',
    'kind-region': 'Region',
    'kind-custom': 'Custom area',
    // SNOW-856: the shared z0-9 overview map. "Shared" rather than a
    // second copy of the row's own title, because the fact worth stating
    // on this line is why it has no Remove control.
    'kind-base': 'Shared',
    'row-meta': '%(kind)s · %(basemap)s',
    // A drop zone is a circle around where you were standing; a
    // custom area is a box you framed. Both are yours, both renameable —
    // and which one a row is is worth a word.
    'kind-dropzone': 'Drop zone',
    // The "…" trigger names the row it acts on — the glyph
    // alone names nothing to a screen reader.
    'row-actions-label': 'Actions for %(name)s',
    // The two lists. Uppercased by the eyebrow's own styling, so the
    // strings are sentence case and a locale that does not uppercase is
    // not fighting the CSS.
    'group-device': 'On this device',
    'group-account': 'Not on this device',
    // SNOW-832: the group of rows whose basemap cannot be named — a
    // record written before SNOW-645, an orphaned bucket, an account row
    // with no basemap. Named rather than left blank: an unlabelled
    // heading over real rows reads as a rendering fault.
    'group-unknown': 'Unknown basemap',
    // SNOW-646/832: the budget bar's accessible equivalent. Segmented by
    // basemap, the bar states a composition the panel says nowhere else,
    // so it is a `role="img"` with a description rather than decoration.
    // Built per render from budgetSegments() — see render().
    'budget-bar-label': 'Space used, by basemap: %(segments)s',
    'budget-bar-empty': 'Nothing downloaded on this device',
    'budget-segment': '%(basemap)s %(size)s',
    // SNOW-1135: Remove means THIS device, and only this device. Two
    // messages, keyed off the row's own `synced`: an area the account
    // knows about stays listed under "Not on this device", and saying so
    // is the reassurance worth giving; one it does not know about has no
    // such row to point at.
    'confirm-remove':
      'Remove the offline map for %(name)s? This frees %(size)s on this ' +
      'device. You can download it again whenever you like.',
    'confirm-remove-kept':
      'Remove the offline map for %(name)s from this device? This frees ' +
      '%(size)s. It stays in your list under "Not on this device", so you ' +
      'can download it again.',
    'remove-failed': "That download couldn't be removed. Try again.",
    // SNOW-1135: Forget — the account-only row's destructive verb. It
    // takes the area off the ACCOUNT; it cannot reach another device's
    // tiles, and a device still holding them puts the row back.
    'confirm-forget':
      'Forget %(name)s? It is removed from your account. A device that ' +
      'still has it downloaded will add it back.',
    'forget-row-label': 'Forget %(name)s',
    'forget-failed': "That area couldn't be forgotten. Try again.",
    // SNOW-634: [data-panel-add]'s offline refusal.
    'add-offline': "You're offline — connect to download a new area.",
    'sync-offline': 'Syncing needs a connection.',
    // SNOW-637: the same refusal as the disabled trigger's own label — the
    // toast above is phrased as a reply to a tap, which reads wrong on a
    // control nobody has touched yet.
    'add-disabled': 'Downloading needs a connection',
    // SNOW-749: the same pair again for the signed-out refusal. Two more
    // strings rather than reusing the offline pair, because the reason is
    // different and the remedy is different — one waits for a signal, the
    // other is one tap away — and a control that says the wrong thing about
    // why it will not run is worse than one that says nothing.
    'add-signin': 'Sign in to download a new area.',
    'add-signin-disabled': 'Downloading needs an account',
    // SNOW-658: the rename PROMPT's copy is gone with the prompt — the
    // inline editor's aria-label is server-rendered on the row itself.
    // Only the failure line is still written from here. The default
    // "Custom area N" label lives in map.js's MAP_STRINGS
    // (_map_embed.html), not here — see this module's "Renaming" header
    // note for why.
    'rename-failed': "That name couldn't be saved. Try again.",
    // SNOW-658: each row action names the row it acts on. "Rename" alone
    // names nothing with a list of areas on screen — the same reason the
    // "…" trigger this replaces carried a per-row label. The favourite and
    // observation rows interpolate theirs in the template; a row cloned
    // from a <template> has no name at render time, so it is done here.
    'rename-row-label': 'Rename %(name)s',
    'remove-row-label': 'Remove %(name)s',
    // SNOW-811: the row's NAME frames its area, as on the other three
    // panels. Same reason as the two above for being interpolated here.
    'focus-row-label': 'Zoom to %(name)s',
    'download-here-row-label': 'Download %(name)s to this device',
    'download-here-failed': "That download couldn't be started here. Try again.",
    // SNOW-863: the refusal a user actually reaches. One roundel drives
    // every region download, so a second tap while a run is going is
    // refused — and "try again" was false, because it fails identically
    // until the first finishes.
    'download-here-busy': 'Another download is still running — try again when it finishes.',
    'download-here-already': 'That area is already downloaded on this device.',
    // SNOW-1136: a restore fetches the stored area as stored, so it can be
    // too big for this device where it fitted the one that made it.
    'download-here-too-big': 'That area is larger than this device can hold.',
    // SNOW-1136: a region restored under a basemap other than its own.
    'confirm-other-basemap':
      '%(name)s was downloaded for %(stored)s. Download it for %(active)s on this device?',
    // SNOW-1140: "Download all" — one confirm for the whole queue. The
    // second form replaces the per-row basemap question for a queue that
    // holds areas saved for another basemap. `count` is always 2 or more.
    'confirm-download-all':
      'Download %(count)s areas to this device? They download one at a time.',
    'confirm-download-all-other':
      'Download %(count)s areas to this device? They download one at a time. ' +
      '%(other)s of them were saved for another basemap and will download with %(active)s.',
    // SNOW-1140: the one-time map notice's title (the banner's body and
    // CTA are server-rendered on the banner itself).
    'restore-notice': "%(count)s of your downloads aren't on this device",
    'restore-notice-one': "%(count)s of your downloads isn't on this device",
  });

  var interpolate = self.pwaStrings.interpolate;

  // SNOW-951: which areas have a "Sync now" still running, by area id.
  //
  // Module state rather than a flag on the button, because the button does
  // not survive: a sync ends by calling `render()`, which re-clones every
  // row from the <template>, and a sync started from one render is
  // frequently still going when another (a connectivity flip, a rename, a
  // second area's run finishing) repaints the sheet underneath it. The
  // control would come back live, and a second press would dispatch a
  // second warm run for the documents the first is already fetching.
  // `buildRow` re-applies the disabled attribute from this set on every
  // render, and `_handleSyncClick` refuses a press it already holds.
  //
  // Per AREA, not one global flag: two areas may legitimately be syncing
  // at once — they are separate buckets and separate fetches — and one
  // running run must not disable every other row's control. They do not
  // run SIMULTANEOUSLY, and cannot: `pwaWarmCache` queues (SNOW-951
  // review, sw_register.js), so the second press starts its fetches when
  // the first has finished with the worker. Both rows still say "running"
  // throughout, which is what is true of both.
  var syncing = new Set();

  // SNOW-1140: the rows the last render offered for restoring here, in
  // the order they were listed — what "Download all" queues. Module state
  // for the same reason `syncing` is: the delegated click handler sees a
  // cloned button, not the rows it was built from.
  /** @type {Array<Object>} */
  var restorable = [];

  // SNOW-1140: true while a "Download all" queue is running. A second
  // press would start a second queue racing the first for the one
  // download lock; `buildGroup` re-applies `disabled` from this on every
  // render, because the button that was pressed is re-cloned.
  var restoreQueueRunning = false;

  // SNOW-749: the sign-in gate's configuration, read off the roundel that
  // opens this sheet (#map-custom-download-control — see its own template
  // comment for why that one element carries the wiring for every download
  // surface). Read once at parse time: the session is fixed for the life
  // of the document, unlike `navigator.onLine`, which is why the offline
  // branch below is re-evaluated on every render and this is not.
  var DOWNLOADS_CONFIG_EL = document.getElementById('map-custom-download-control');
  var DOWNLOADS_CONFIG = DOWNLOADS_CONFIG_EL ? DOWNLOADS_CONFIG_EL.dataset : {};
  var DOWNLOADS_ELIGIBLE = DOWNLOADS_CONFIG.downloadsEligible === 'true';
  var DOWNLOADS_SIGNIN_URL = DOWNLOADS_CONFIG.signinUrl || '';
  // Authentication is the whole gate. SNOW-749 briefly paired this with a
  // `downloadsSync` rollout-flag attribute; the flag was dropped before
  // merge on query cost, and with it the only state in which "gate off"
  // and "gate passed" were different things.
  //
  // A page with no config element applies no gate and does not sync — see
  // `_adoptLocalAreas` for why that matters there specifically.
  var NEEDS_SIGNIN = !!DOWNLOADS_CONFIG_EL && !DOWNLOADS_ELIGIBLE;

  /**
   * Send the visitor to sign in.
   *
   * A navigation rather than an in-sheet CTA panel: this sheet's list is
   * still true and still useful for a signed-out visitor — everything on
   * it is on THIS device and reading it is never gated — so replacing the
   * body with a gate would take away something that works to explain
   * something that does not. Only the add-trigger changes.
   *
   * @returns {void}
   */
  function goToSignIn() {
    // SNOW-903: back to the map url as it is now, not as it was at load.
    if (DOWNLOADS_SIGNIN_URL) {
      const cta = window.snowdeskSigninCta;
      window.location.assign(cta && cta.withNext ? cta.withNext(DOWNLOADS_SIGNIN_URL) : DOWNLOADS_SIGNIN_URL);
    }
  }

  /** @returns {Object|null} The pure core, once it has loaded. */
  function manageCore() {
    return window.pwaBasemapManageCore || null;
  }

  /** @returns {Object|null} basemap_download_core.js's exports. */
  function downloadCore() {
    return window.pwaBasemapDownloadCore || null;
  }

  /**
   * SNOW-844: mark every row whose area is on this device but cannot
   * RENDER — the tiles are pinned and something the map needs to draw them
   * (the style document, a vector source's TileJSON, the sprite) is not.
   *
   * Until this ticket the only question any surface asked about a download
   * was tile coverage, so an area downloaded before SNOW-843 — which never
   * fetched a TileJSON at all — was listed as a normal download and came
   * up blank offline. It is not an orphan (there is a record, and the
   * tiles are real) and it is not a failure (nothing failed); it is a
   * download with a hole in it, and one tap fills the hole.
   *
   * Which dependency list a row is judged against is NOT decided here —
   * `window.pwaBasemapDownloads.areaRenderDependencyUrls` owns that rule,
   * because both roundels apply it too. Its third case is the one that
   * matters on this surface: this sheet lists rows for basemaps that are
   * not the one on screen, and for those an unrecorded dependency list is
   * unknowable, so the row is skipped rather than accused.
   *
   * Rows already labelled by something stronger are skipped outright: an
   * ORPHAN has no record at all, and an ACCOUNT-ONLY row holds nothing on
   * this device for anything to be missing from.
   *
   * Best-effort — an unreadable Cache Storage leaves every row as it was,
   * which is the pre-SNOW-844 listing rather than a sheet that fails to
   * open.
   *
   * @param {Array<Object>} rows `manageRows`' own rows, mutated in place.
   * @returns {Promise<void>}
   */
  async function markIncompleteRows(rows) {
    const core = downloadCore();
    const bridge = window.pwaBasemapDownloads;
    if (!core || typeof core.missingRenderDependencies !== 'function') return;
    if (!bridge || typeof bridge.pinnedCacheUrls !== 'function') return;
    if (typeof bridge.areaRenderDependencyUrls !== 'function') return;

    let cached;
    try {
      cached = await bridge.pinnedCacheUrls();
    } catch (_err) {
      return;
    }
    const activeKey = bridge.activeBasemapKey?.() || '';

    for (const row of rows) {
      if (row.orphaned || row.onDevice === false) continue;
      const isActive = !!activeKey && row.basemapKey === activeKey;
      const depURLs = [
        // SNOW-1478: over every map the row holds, where the bridge can.
        ...(typeof bridge.areaAllRenderDependencyUrls === 'function'
          ? bridge.areaAllRenderDependencyUrls(row)
          : bridge.areaRenderDependencyUrls(row.deps, isActive)),
        // SNOW-1072: and the terrain-class tiles, for a row whose area
        // includes terrain data. Empty for every other row, so an area
        // downloaded without the opt-in is never judged on them. Derived
        // from the row's own record rather than read from `deps`, and
        // appended to whatever the three-row rule yields — including the
        // empty UNKNOWN case, since the class tileset is one layer on one
        // host whatever the basemap, so a row for an inactive basemap can
        // still be judged on them. The base layer is excluded: it is the
        // shared z0-9 world ground, below the tileset's z12-14 band.
        // (SNOW-692's swisstopo slope tiles were judged here the same way
        // until SNOW-1073 removed that layer.)
        ...(row.kind !== 'base' && typeof bridge.areaTerrainClassTileUrls === 'function'
          ? bridge.areaTerrainClassTileUrls(row)
          : []),
        // SNOW-1453: and the elevation tiles, which ride on the same flag
        // and are judged on the same terms. An area downloaded before they
        // joined terrain data reads incomplete until a sync fetches them.
        ...(row.kind !== 'base' && typeof bridge.areaElevationTileUrls === 'function'
          ? bridge.areaElevationTileUrls(row)
          : []),
      ];
      const missing = core.missingRenderDependencies(depURLs, cached);
      if (missing.length === 0) continue;
      row.incomplete = true;
      // SNOW-951: the missing LIST is no longer carried onto the row. It
      // existed to be stamped onto the Repair control as JSON, and Sync
      // now — the one control that replaced it — resolves its own list
      // inside `syncArea` at the moment it runs. That list is the fresher
      // of the two: a sheet left open while an eviction ran elsewhere
      // renders an answer from before it. What survives here is the FACT,
      // which is what the row's own status line says.
    }
  }

  // SNOW-645: `basemapLabel` (the picker-label lookup used by `buildRow`
  // below) now lives in static/js/map_basemap_downloads.js, shared with
  // the region roundel's "downloaded under another basemap" state
  // (map_region_download.js) — a second copy here would be the same
  // lookup written twice. Called lazily (only once the sheet is actually
  // opened), so it is safe to reference as a bare identifier regardless of
  // this file's own position in the document relative to that one's
  // <script> tag: by the time a user can open this sheet, every deferred
  // script on the page — including map_basemap_downloads.js — has already
  // run. tests/map/test_map_script_order.py's own docstring lists this
  // file as one of the eight map*.js modules deliberately outside
  // MAP_BUNDLE's load-order contract, which only binds modules that need
  // each other AT PARSE TIME.

  /**
   * Read a ``meta:app`` row's value (the budget row — see ``BUDGET_KEY``).
   *
   * Best-effort: IndexedDB can be unavailable (private mode, a blocked
   * upgrade — see db.js's ``reset_required``), and a manage surface that
   * throws on open is worse than one that falls back to the default
   * budget.
   *
   * @param {string} key
   * @returns {Promise<any>} ``undefined`` when absent or unreadable.
   */
  async function readMeta(key) {
    try {
      const row = await window.pwaDb?.get('meta:app', key);
      return row ? row.value : undefined;
    } catch (_err) {
      return undefined;
    }
  }

  /**
   * Write a ``meta:app`` row.
   *
   * @param {string} key
   * @param {any} value
   * @returns {Promise<boolean>} Whether the write landed — the budget
   *   control needs to know, since a silently-dropped budget would leave
   *   the select showing a setting the eviction planner never sees.
   */
  async function writeMeta(key, value) {
    try {
      await window.pwaDb?.put('meta:app', { key: key, value: value });
      return true;
    } catch (_err) {
      return false;
    }
  }

  /**
   * Every recorded area, via map.js's normalising reader.
   *
   * @returns {Promise<Array<Object>>} Empty when the bridge is absent or
   *   the read fails — the sheet then honestly reports an empty device
   *   rather than throwing on open.
   */
  async function readAreas() {
    try {
      const areas = await window.pwaBasemapDownloads?.areas();
      return Array.isArray(areas) ? areas : [];
    } catch (_err) {
      return [];
    }
  }

  // SNOW-749: area ids forgotten from the ACCOUNT during this session.
  //
  // The forget is a queued mutation, so the account row survives the
  // re-render that follows the tap — sometimes by milliseconds, sometimes
  // (offline) until the device next has signal. Without this the row the
  // user just forgot reappears immediately, which reads as the Forget
  // having failed. The set is the optimistic half of the same shape the
  // favourites panel's pending pin uses, and it is deliberately
  // session-scoped: the next page load re-reads the truth, by which point
  // the queue has drained.
  const FORGOTTEN = new Set();

  /**
   * Evict one area from THIS DEVICE — its pinned bucket and its record.
   *
   * Delegates to map.js's ``evictBasemapAreas``, which already knows how
   * to take an area id back to the right half of the right record (the
   * ``basemap.regions`` array or the ``basemap.customAreas`` array). It is
   * best-effort and returns nothing, so the outcome is confirmed by
   * re-reading the area list — verifying the state rather than trusting
   * the attempt.
   *
   * The whole of the trash (SNOW-1135): Remove means this device. It
   * leaves the account row alone, so a synced area drops into "Not on
   * this device" and stays one tap from coming back — the same outcome
   * SNOW-586's automatic budget eviction has always had, through the same
   * call. Taking an area off the ACCOUNT is ``forgetArea``'s job, offered
   * only on the account-only row.
   *
   * @param {string} areaId
   * @returns {Promise<boolean>} Whether the area's local copy is now
   *   genuinely gone.
   */
  async function evictArea(areaId) {
    if (!window.pwaBasemapDownloads) return false;
    try {
      await window.pwaBasemapDownloads.evict([areaId]);
    } catch (_err) {
      return false;
    }

    const remaining = await readAreas();
    // An area still listed as ON THIS DEVICE means the eviction did not
    // land. One listed as account-only did land — that is the row this
    // verb is meant to leave behind, not a failure.
    if (remaining.some((area) => area && area.id === areaId && area.onDevice !== false)) {
      return false;
    }

    // evictBasemapAreas already refreshes the downloaded-areas overlay.
    // The layers-menu dots are this module's to refresh: they claim the
    // basemap is available offline, which one fewer pinned bucket can
    // change.
    window.pwaLayerSyncStatus?.refresh();
    // SNOW-658 removed a `window.pwaCustomAreaDownload?.refresh()` here.
    // SNOW-634 added it so a delete could take the roundel that opens this
    // sheet from "done" back to "idle"; that state is gone (the roundel
    // says whether its overlay is on the map, not what is on disk), and
    // this sheet's own re-render is what reports the delete.
    return true;
  }

  /**
   * Forget one area from the ACCOUNT (SNOW-1135).
   *
   * Offered only on an account-only row, so there is nothing on this
   * device to evict alongside it. The account half is queued (so it
   * survives a tap made with no signal), which is why the id is
   * remembered in ``FORGOTTEN`` rather than the row being trusted to
   * disappear from the next read.
   *
   * It cannot reach another device's tiles: a device that still holds the
   * area re-asserts the row on its next sheet open (``_reassertHeldAreas``),
   * and the confirmation says so.
   *
   * @param {string} areaId
   * @returns {Promise<boolean>} Whether the forget was queued.
   */
  async function forgetArea(areaId) {
    const sync = window.pwaDownloadsSync;
    if (!sync || typeof sync.forget !== 'function') return false;
    let queued = false;
    try {
      queued = !!(await sync.forget(areaId));
    } catch (_err) {
      queued = false;
    }
    if (!queued) return false;
    FORGOTTEN.add(areaId);
    return true;
  }

  /**
   * 12 Nov 2026 (Hugo): the name of a row a failed download left behind.
   *
   * Nothing recorded its name, so a region is named from its id by the
   * region the map holds, and a custom area by its kind. Either falls back
   * to the kind, never to the bucket id the row used to show.
   *
   * @param {{custom: boolean, regionId: string}} orphan
   * @returns {string}
   */
  function orphanAreaLabel(orphan) {
    const named = orphan && orphan.regionId ? window.pwaRegionDownload?.name?.(orphan.regionId) : '';
    if (orphan && orphan.regionId && !named) awaitRegionNames();
    return named || kindLabel(orphan && orphan.custom ? 'custom' : 'region');
  }

  // The map loads its regions after the sheet can first render — a page
  // opened at /map/?downloads=open renders before them — so a row named
  // by its kind is named again once they arrive: once when the map's first
  // regions are in, and on every later country's `snowdesk:regions-loaded`.
  var regionNamesMissed = false;
  var regionNamesWaited = false;

  /**
   * Note that a row could not be named yet, and render once more when the
   * map's first regions are loaded. Only once: a region the map still does
   * not hold then waits for `snowdesk:regions-loaded`.
   *
   * @returns {void}
   */
  function awaitRegionNames() {
    regionNamesMissed = true;
    if (regionNamesWaited) return;
    const bridge = window.pwaRegionDownload;
    if (!bridge || typeof bridge.ready !== 'function') return;
    regionNamesWaited = true;
    bridge.ready().then(function () {
      if (regionNamesMissed && !sheet.hidden) render();
    });
  }

  document.addEventListener('snowdesk:regions-loaded', function () {
    if (regionNamesMissed && !sheet.hidden) render();
  });

  /**
   * A label for an account-only area that has no name.
   *
   * SNOW-1133: an unrenamed custom area's "Custom area N" is built from an
   * ordinal only the device that made it holds, so another device has no
   * name to show. The day the account recorded it tells two such rows
   * apart, where a raw `custom-<uuid>` told the user nothing — and the
   * time of day with it, so two saved on the same day still differ.
   *
   * @param {{savedAt?: string}} area
   * @returns {string} '' when there is no usable date, so the caller falls
   *   back as before.
   */
  function unnamedAreaLabel(area) {
    const when = area && area.savedAt ? new Date(area.savedAt) : null;
    if (!when || Number.isNaN(when.getTime())) return STRINGS['unnamed-area-undated'] || '';
    let date;
    try {
      date = new Intl.DateTimeFormat(document.documentElement.lang || undefined, {
        day: 'numeric',
        month: 'short',
        year: 'numeric',
        hour: '2-digit',
        minute: '2-digit',
      }).format(when);
    } catch (_e) {
      date = when.toISOString().slice(0, 16).replace('T', ' ');
    }
    return interpolate(STRINGS['unnamed-area'], { date: date });
  }

  /**
   * Tell the account about areas this device holds that it does not know
   * about.
   *
   * A repair, not a refcount. Since SNOW-1135 removing an area here never
   * touches the account, so the account loses a held area only when a
   * user Forgets it from another device (or the row is lost some other
   * way). This puts it back while this device still has the area, which
   * is what the Forget confirmation promises.
   *
   * Deliberately not `adopt()`, which guards on this device's own
   * `basemap.syncedAreaIds` markers — an area pushed once is marked
   * forever, so `adopt` would never re-push one another device deleted.
   * That marker answers "has this device ever told the account", and the
   * question here is "does the account know NOW".
   *
   * SNOW-1142: and only for an area the signed-in account may record — on
   * a shared browser the device holds other people's areas too, and they
   * are listed here but never pushed (``pwaDownloadsSync.recordHeld``).
   *
   * @param {Array<Object>} areas The reconciled list, carrying `onDevice`
   *   and `synced`.
   * @returns {void} Fire-and-forget: the panel must render at the speed of
   *   the local read, never at the speed of a queued mutation.
   */
  function _reassertHeldAreas(areas) {
    const sync = window.pwaDownloadsSync;
    // `recordHeld` is checked as well as the module: an older cached shell
    // can have a sync bridge that predates it, and a render that throws
    // here would take the whole panel down over a background repair.
    // SNOW-1142: and a bridge without it is skipped outright rather than
    // fallen back to a bare `push` — that bridge has no ownership rule,
    // and pushing every held area to whoever is signed in is the bug.
    if (!sync || typeof sync.recordHeld !== 'function' || !sync.isEnabled()) return;
    const connectivity = window.pwaConnectivity;
    const online = connectivity ? connectivity.isOnline() : navigator.onLine !== false;
    if (!online) return;
    for (const area of areas) {
      if (!area || !area.id || area.synced) continue;
      // Not held here: there is nothing to assert.
      if (area.onDevice === false) continue;
      // SNOW-1142: everything else — whose area this is (another
      // account's is never pushed; a legacy or anonymous one is claimed
      // once), and the orphan / base-layer / box-less exclusions `adopt`
      // makes — is `recordHeld`'s, so the two callers share one rule.
      sync.recordHeld(area);
    }
  }

  /**
   * The areas this sheet lists: everything the reader returned, less what
   * was forgotten this session and the shared overview maps.
   *
   * @param {Array<Object>} allAreas As ``readAreas`` returns them.
   * @returns {Array<Object>}
   */
  function listedAreas(allAreas) {
    const isBaseLayerAreaId = downloadCore()?.isBaseLayerAreaId;
    return allAreas.filter(
      // SNOW-749: drop anything the user has forgotten this session whose
      // queued mutation has not drained yet — see FORGOTTEN's own comment.
      // An area forgotten and then RE-DOWNLOADED here is back on the
      // device, so it is listed again: the local record is newer than the
      // pending forget, and the user is looking at the thing they just made.
      (area) => !FORGOTTEN.has(area.id) || area.onDevice !== false,
    ).filter(
      // The shared overview maps are the app's own map data, not
      // downloads — see basemap_manage_core.js's `manageRows`. Filtered
      // once, here, so the rows, the segments, the legend and the "Using X
      // of Y" total all describe the same set: what the user downloaded.
      // Their size is stated in account settings, under Reset local data.
      (area) => !(isBaseLayerAreaId && isBaseLayerAreaId(String(area.id || ''))),
    );
  }

  /**
   * The sheet's rows for ``list``, through the manage core.
   *
   * One place, because the sheet and the boot-time restore notice
   * (SNOW-1140) must agree about which rows exist.
   *
   * @param {Object} core ``pwaBasemapManageCore``.
   * @param {Array<Object>} list As ``listedAreas`` returns it.
   * @returns {Array<Object>}
   */
  function manageRowsFor(core, list) {
    return core.manageRows(list, {
      // SNOW-635: a predicate, not a single id — see manageRows's own
      // docstring for why. No `customLabel` any more either — a custom
      // row's label is `area.name`, already filled by the reader.
      isCustomAreaId: downloadCore()?.isCustomAreaId,
      // SNOW-856: the shared overview map, listed but never deletable.
      isBaseLayerAreaId: downloadCore()?.isBaseLayerAreaId,
      // SNOW-1133: an account-only area with no stored name is named by
      // the day it was saved, rather than by its raw id.
      unnamedLabel: unnamedAreaLabel,
      // 12 Nov 2026: and an area a failed download left behind is named
      // too, never by its raw bucket id.
      regionIdForArea: downloadCore()?.regionIdForArea,
      orphanLabel: orphanAreaLabel,
    });
  }

  /**
   * SNOW-1140: the rows that can be restored onto this device — on the
   * account, not here, and carrying enough (a region id or a box) for
   * "Download here" to act on. Exactly the rows that get that control.
   *
   * @param {Array<Object>} rows ``manageRows``' own rows.
   * @returns {Array<Object>} In list order.
   */
  function restorableRows(rows) {
    return rows.filter((row) => row && row.onDevice === false && !!row.redownloadable);
  }

  /**
   * Populate the budget ``<select>`` from the core's offered choices.
   *
   * Built here rather than server-rendered so the offered sizes live in
   * one place — next to the floor that pins the smallest of them to
   * ``DOWNLOAD_CEILING_MB``. The labels are numerals plus "MB", so
   * generating them costs no translatable text.
   *
   * @param {HTMLSelectElement} select
   * @param {number} selectedMb
   */
  function renderBudgetOptions(select, selectedMb) {
    const core = manageCore();
    if (!core) return;
    select.textContent = '';
    for (const mb of core.BUDGET_CHOICES_MB) {
      const option = document.createElement('option');
      option.value = String(mb);
      option.textContent = core.formatMegabytes(core.megabytesToBytes(mb));
      if (mb === selectedMb) option.selected = true;
      select.appendChild(option);
    }
  }

  /**
   * A fresh copy of the sheet's body (SNOW-1518 review).
   *
   * The body carries Saved's tab row, whose Downloads option is checked,
   * and all five Saved sheets share that ``name="saved-tab"`` radio group.
   * Putting a checked radio in the document unchecks the visible tab, so a
   * render while this sheet is hidden (a background sync's refresh while
   * Places is open, or one finishing after a switch away) would strip the
   * open tab's fill and label. While hidden the copy's radio is unchecked;
   * open() clones a checked one again as it shows the sheet.
   *
   * @param {boolean} [showing] The sheet is about to show (open()).
   * @returns {DocumentFragment}
   */
  function cloneBody(showing) {
    const body = /** @type {DocumentFragment} */ (bodyTemplate.content.cloneNode(true));
    if (!showing && !controller.isOpen()) {
      body.querySelectorAll('input[name="saved-tab"]:checked').forEach(function (radio) {
        /** @type {HTMLInputElement} */ (radio).checked = false;
      });
    }
    return body;
  }

  /**
   * Rebuild the sheet's contents from the current records.
   *
   * @param {function(): boolean} [stillWanted] Asked after each read; when
   *   it answers false (the sheet ``open()`` painted for has closed, or
   *   opened again since), nothing is painted.
   * @returns {Promise<void>}
   */
  async function render(stillWanted) {
    regionNamesMissed = false;
    const core = manageCore();
    if (!core) return;
    const wanted = typeof stillWanted === 'function' ? stillWanted : function () { return true; };

    const [allAreas, budgetMb, records] = await Promise.all([
      readAreas(),
      readMeta(BUDGET_KEY),
      // SNOW-1420: the stored records each row's offline answer is read from.
      window.pwaDownloadsSyncAll ? window.pwaDownloadsSyncAll.records() : new Map(),
    ]);
    if (!wanted()) return;
    areaRecords = records;
    // SNOW-749: drop anything the user has forgotten this session whose
    // queued mutation has not drained yet — see FORGOTTEN's own comment.
    // An area forgotten and then RE-DOWNLOADED here is back on the device,
    // so it is listed again: the local record is newer than the pending
    // forget, and the user is looking at the thing they just made.
    const list = listedAreas(allAreas);
    // Re-assert what this device holds.
    //
    // A row this device HAS and the account does not know about is pushed
    // back. Removing an area here leaves the account alone (SNOW-1135), so
    // what this repairs is a Forget made on ANOTHER device while this one
    // still holds the area — the Forget confirmation tells the user so.
    //
    // Online only. `synced` is false for every row when the account list
    // could not be read at all (offline, anonymous, flag off), and pushing
    // the lot on that reading would queue a mutation per area per open.
    _reassertHeldAreas(list);

    const chosenMb = core.clampBudgetMb(budgetMb);
    const summary = core.budgetSummary(list, core.megabytesToBytes(chosenMb));
    const rows = manageRowsFor(core, list);
    // SNOW-1140: what "Download all" would queue, in list order.
    restorable = restorableRows(rows);
    listedRows = rows;
    // SNOW-844: and which of them are on this device but cannot render.
    // Awaited before the rows are built, not after: the flag decides the
    // row's subtitle and whether it carries a Repair control, and a
    // second pass over already-rendered rows would be a second place that
    // has to agree with this one.
    await markIncompleteRows(rows);
    if (!wanted()) return;

    // SNOW-832 removed a pre-pass here. SNOW-645 resolved every orphaned
    // row's basemap by INFERENCE — opening the orphan's own pinned bucket
    // and matching its cached tile URLs against the templates on record —
    // purely to give its left-edge rule a pale version of that colour
    // instead of a flat neutral.
    //
    // That rule is gone: basemap identity belongs to the GROUP HEADING
    // now, and a group is a claim about which basemap a download BELONGS
    // to, which is exactly the claim a decoration read off whatever
    // happens to be on disk may not make. So an orphan keeps its empty
    // `basemapKey` and lands in the unnamed group, which is the group for
    // rows whose basemap is not recorded. Its own "Incomplete" meta line
    // still says what it is. The inference itself was deleted with the
    // rule — it had no other caller.

    // Re-clone rather than update in place — see the module header.
    sheet.textContent = '';
    sheet.appendChild(cloneBody());
    // The "Show on the map" switch at the foot starts unchecked in the
    // clone; seed it from window.pwaDownloadedOverlay.isEnabled() (the
    // tri-state's derived answer — reading it writes nothing).
    window.pwaPanelOverlaySwitch?.sync();

    // SNOW-645 review: the budget figure itself is no longer stated in
    // this text — it now lives in the <select> right after it ("40.3 MB
    // of [500 MB ⌄]"), part of the same header row (see the sheet's own
    // template comment for the layout). The used FIGURE and the word "of"
    // are two separately-styled spans now, reconciled against the design
    // (number+unit in mono/medium/text-1, "of" in plain text-2) — only
    // the figure needs JS at all: `core.formatMegabytes()` is a
    // locale-invariant numeral, not translatable text, so it is set
    // directly rather than through the STRINGS/interpolate path "of"
    // itself still uses as a static `{% trans %}` node in the template.
    const summaryValue = sheet.querySelector('[data-downloads-summary-value]');
    if (summaryValue) summaryValue.textContent = core.formatMegabytes(summary.usedBytes);

    const segments = core.budgetSegments(list);

    const bar = sheet.querySelector('[data-downloads-bar]');
    if (bar) {
      bar.style.width = summary.pct + '%';
      // One neutral fill. It was one coloured segment per basemap
      // (SNOW-645 review), keyed by a dot on each row; the dot went
      // because dots in the offline surfaces mean "will it work offline?"
      // (SNOW-1415's connection panel), and with no row dot the colours
      // had no key. The row's meta line names the basemap in words, and
      // the track's aria-label below still lists the composition.
    }

    const track = sheet.querySelector('[data-downloads-track]');
    if (track) {
      // The bar itself can no longer turn solid red once it is carrying
      // real basemap colours (SNOW-645 review) — the over-budget signal
      // moves to the track that holds it instead. Still toggled, not a
      // one-way class: coming back under budget (a delete, or raising the
      // budget) has to clear it on the next render.
      track.classList.toggle('ring-2', summary.overBudget);
      track.classList.toggle('ring-status-error-text', summary.overBudget);
      // SNOW-646/832: the bar's accessible equivalent. The template marks
      // it `role="img"`; the description is built here because it is the
      // composition of THIS device's downloads, which no static string
      // can state. Each segment is named with its share — the same list
      // that paints the bar, in the same order, so what a screen reader
      // hears and what a sighted reader sees cannot disagree.
      //
      // Not a `progressbar`: the reading is "what is in it", not "how far
      // along". The "Using X of Y" sentence beside it already carries the
      // proportion, which is why this one carries only the parts.
      track.setAttribute('aria-label', budgetBarLabel(segments));
    }

    const over = sheet.querySelector('[data-downloads-over]');
    if (over) over.hidden = !summary.overBudget;

    const empty = sheet.querySelector('[data-downloads-empty]');
    if (empty) empty.hidden = rows.length > 0;

    // SNOW-904 removed SNOW-832's empty-list guard here, which hid the
    // overlay switch when this panel had nothing to display. The switch is
    // back (bound to the layers menu's downloads row), but the guard is
    // not: the menu row it mirrors is shown whatever is downloaded, and
    // two controls over one setting should not disagree about whether it
    // exists.

    // Two groups — what is on this device, and what is only on
    // the account. SNOW-832's per-basemap headings are gone; the basemap
    // is a dot and a word on each row now. See `groupRowsByPresence` for
    // why the split moved, and `buildGroup` for what a heading carries.
    const groupHost = sheet.querySelector('[data-downloads-groups]');
    if (groupHost && groupTemplate) {
      for (const group of core.groupRowsByPresence(rows)) {
        groupHost.appendChild(buildGroup(groupTemplate, group, core));
      }
    }

    const select = /** @type {HTMLSelectElement|null} */ (
      sheet.querySelector('[data-downloads-budget]')
    );
    if (select) renderBudgetOptions(select, chosenMb);

    // SNOW-637: offline-integrity for the add-trigger. Listing and deleting
    // what is already stored needs no connection, but STARTING a download
    // does, so the control is disabled and relabelled rather than left live
    // to fail on tap — the disabled-but-visible treatment
    // map_layer_sync_status.js already established for uncached rows
    // offline, not a second one.
    //
    // Applied here rather than bound once at init because the body is
    // re-cloned from its <template> on every render (see the module
    // header), which discards anything bound to the previous copy. Only the
    // offline branch needs writing for the same reason: the next render
    // starts from a pristine clone, so coming back online restores the
    // enabled control and its original label without an else.
    //
    // SNOW-749 adds the signed-out branch alongside it, and puts it FIRST:
    // a signed-out visitor with no connection cannot download for two
    // reasons, and the account is the one they can act on now. Unlike the
    // offline branch this one is NOT disabled — the control stays live and
    // its tap goes to sign-in, because a gate the visitor can pass is an
    // affordance, not a dead end. Only the label changes.
    //
    // SNOW-1414: the "Download a region" trigger is disabled offline with
    // it, and stays visible for the same reason. It keeps its own label:
    // the custom area's relabel, directly under it, already says why, and
    // one sentence is enough.
    // SNOW-1518: the + beside the Saved tabs carries `data-panel-add` too.
    // It is disabled with the foot's button and keeps its glyph: only the
    // foot's labelled button is relabelled.
    const addButton = sheet.querySelector('[data-panel-foot] [data-panel-add]');
    const headerAdd = sheet.querySelector('[data-saved-tab-row] [data-panel-add]');
    const regionButton = sheet.querySelector('[data-panel-add-region]');
    if (addButton && NEEDS_SIGNIN) {
      addButton.textContent = STRINGS['add-signin-disabled'] || '';
    } else if (!networkInUse()) {
      for (const button of [addButton, headerAdd, regionButton]) {
        if (!button) continue;
        button.setAttribute('disabled', '');
        // Alongside the native property, not instead of it: `disabled` is
        // what stops the click, `aria-disabled` is what a screen reader
        // announces before the user reaches for it.
        button.setAttribute('aria-disabled', 'true');
      }
      if (addButton) addButton.textContent = STRINGS['add-disabled'] || '';
    }

    paintSyncAll(rows);
  }

  /**
   * SNOW-1420: the foot's Sync all — every area on this device, one at a
   * time (`map_downloads_sync_all.js`).
   *
   * Hidden with nothing on this device to sync. Disabled while a run is
   * going and while the app is not using the network — disabled rather
   * than hidden, because a control that vanishes offline reads as a bug —
   * with the run's progress as its label while it runs.
   *
   * @param {Array<{id: string, onDevice?: boolean, orphaned?: boolean}>} rows
   * @returns {void}
   */
  function paintSyncAll(rows) {
    const button = /** @type {HTMLButtonElement|null} */ (
      sheet.querySelector('[data-downloads-sync-all]')
    );
    if (!button) return;
    const syncAll = window.pwaDownloadsSyncAll;
    const ids = syncableIds(rows);
    button.hidden = !syncAll || ids.length === 0;
    const state = syncAll ? syncAll.state() : { running: false, label: '' };
    button.disabled = state.running || !networkInUse();
    const idle = button.querySelector('[data-sync-all-state="idle"]');
    const running = button.querySelector('[data-sync-all-state="running"]');
    if (idle) idle.classList.toggle('hidden', state.running);
    if (running) {
      running.classList.toggle('hidden', !state.running);
      if (state.running && state.label) running.textContent = state.label;
    }
    // SNOW-1487: Stop, while it runs.
    const stop = /** @type {HTMLElement|null} */ (sheet.querySelector('[data-downloads-sync-stop]'));
    if (stop) stop.hidden = button.hidden || !state.running;
    paintSyncFoot(rows, button.hidden || state.running);
  }

  /**
   * SNOW-1487: the line under Sync all — when the areas on this device
   * were last synced (the newest `verified.at`) and how many of them did
   * not finish (a non-empty `verified.steps`). Read from the records, so
   * it says the same after a reload; hidden while a run is going, and
   * with nothing synced yet.
   *
   * @param {Array<{id: string, onDevice?: boolean, orphaned?: boolean}>} rows
   * @param {boolean} hide
   * @returns {void}
   */
  function paintSyncFoot(rows, hide) {
    const foot = /** @type {HTMLElement|null} */ (sheet.querySelector('[data-downloads-sync-foot]'));
    if (!foot) return;
    const stamp = window.pwaCachedStampCore;
    let newest = '';
    let unfinished = 0;
    for (const id of syncableIds(rows)) {
      const record = /** @type {any} */ (areaRecords.get(id));
      const verified = record && record.verified;
      if (!verified || typeof verified.at !== 'string') continue;
      if (Date.parse(verified.at) > (Date.parse(newest) || 0)) newest = verified.at;
      if (Array.isArray(verified.steps) && verified.steps.length > 0) unfinished += 1;
    }
    const when = newest && stamp ? stamp.formatStamp(newest) : '';
    foot.hidden = hide || !when;
    if (foot.hidden) {
      foot.textContent = '';
      return;
    }
    let key = 'sync-foot';
    if (unfinished === 1) key = 'sync-foot-unfinished-one';
    else if (unfinished > 1) key = 'sync-foot-unfinished';
    foot.textContent = interpolate(STRINGS[key], { when: when, count: unfinished });
  }

  /**
   * SNOW-1487: the name a row is listed under, for the closing toast.
   *
   * @param {string} id
   * @returns {string}
   */
  function listedLabel(id) {
    const row = listedRows.find((entry) => entry && entry.id === id);
    return (row && row.label) || id;
  }

  /**
   * SNOW-1487: one area's outcome after a sync — `pwaDownloadsSyncAll`'s
   * reading where it has loaded, else the two halves' own answer.
   *
   * @param {any} result `syncArea`'s answer, or null.
   * @returns {string}
   */
  function syncOutcome(result) {
    const syncAll = window.pwaDownloadsSyncAll;
    if (syncAll && typeof syncAll.outcomeOf === 'function' && result) return syncAll.outcomeOf(result);
    const ok = !!result && (result.tiles === 'ok' || result.tiles === 'none') && !!result.content;
    return ok ? 'ready' : 'unfinished';
  }

  /**
   * SNOW-1487: the toast a sync ends on — each area by name, with how it
   * went ("Verbier: up to date. Zermatt: didn't finish"), then the queue
   * line when edits are still waiting.
   *
   * @param {Array<{id: string, outcome: string}>} areas
   * @param {string} [queue]
   * @returns {string}
   */
  function syncOutcomeToast(areas, queue) {
    const parts = areas
      .map((area) => interpolate(STRINGS['sync-done-' + area.outcome] || '', { name: listedLabel(area.id) }))
      .filter(Boolean);
    if (queue) parts.push(queue);
    return parts.join('. ');
  }

  /**
   * SNOW-1420: the bucket ids Sync all runs over — every row on this
   * device with a record to sync, in the sheet's order.
   *
   * @param {Array<{id: string, onDevice?: boolean, orphaned?: boolean}>} rows
   * @returns {Array<string>}
   */
  function syncableIds(rows) {
    return rows.filter((row) => row.onDevice !== false && !row.orphaned).map((row) => row.id);
  }

  // SNOW-1420: the rows the last render listed, for Sync all's press —
  // the delegated click handler sees a cloned button, not the rows.
  /** @type {Array<Object>} */
  var listedRows = [];

  /**
   * SNOW-1420: Sync all pressed.
   *
   * Refused offline with the same toast every other fetching control on
   * this sheet gives. The sheet repaints after every step, so the row
   * being synced shows it; a run that left any area short says so once,
   * in a toast, when it ends.
   *
   * @param {MouseEvent} event
   * @returns {boolean} Whether this click was Sync all.
   */
  function _handleSyncAllClick(event) {
    const target = /** @type {HTMLElement} */ (event.target);
    if (!target || !target.closest || !target.closest('[data-downloads-sync-all]')) return false;
    const syncAll = window.pwaDownloadsSyncAll;
    if (!syncAll) return true;
    if (!networkInUse()) {
      window.MapSheet?.toast(STRINGS['sync-offline']);
      return true;
    }
    const ids = syncableIds(listedRows);
    if (ids.length === 0) return true;
    // SNOW-1487: a move of the counts alone repaints the row it is on.
    const onChange = (/** @type {any} */ change) => {
      if (change && change.progress) repaintRowProgress();
      else render();
    };
    syncAll.press(ids, onChange).then((result) => {
      if (result && typeof syncAll.closing === 'function') {
        const closing = syncAll.closing(result, ids);
        const text = syncOutcomeToast(closing.areas, closing.queue);
        if (text) window.MapSheet?.toast(text);
      }
      window.pwaLayerSyncStatus?.refresh();
      window.pwaRegionDownload?.refreshState();
    });
    return true;
  }

  /**
   * SNOW-1487: Stop, under Sync all while it runs.
   *
   * @param {MouseEvent} event
   * @returns {boolean} Whether this click was Stop.
   */
  function _handleSyncStopClick(event) {
    const target = /** @type {HTMLElement} */ (event.target);
    if (!target || !target.closest || !target.closest('[data-downloads-sync-stop]')) return false;
    window.pwaDownloadsSyncAll?.stop?.();
    return true;
  }

  /**
   * SNOW-1487: the remedy on a row's step notice — Try again or Carry on
   * syncs that row, as its own Sync now does; Change limit takes the
   * reader to the download limit in the header.
   *
   * @param {MouseEvent} event
   * @returns {boolean} Whether this click was a remedy.
   */
  function _handleStepRemedyClick(event) {
    const target = /** @type {HTMLElement} */ (event.target);
    const button = target && target.closest ? target.closest('[data-row-step-remedy]') : null;
    if (!button) return false;
    if (button.getAttribute('data-row-step-remedy') === 'budget') {
      /** @type {HTMLElement|null} */ (document.getElementById('map-downloads-budget'))?.focus();
      return true;
    }
    const areaId = button.getAttribute('data-area-id') || '';
    if (areaId) syncRow(areaId, /** @type {HTMLElement} */ (button));
    return true;
  }

  /**
   * The picker's basemap order, through map.js's own bridge (SNOW-832).
   *
   * Reached through ``window.pwaBasemapDownloads`` rather than as a bare
   * identifier for the same load-order reason ``basemapLabel`` is — see
   * the note above ``readMeta``. Optional throughout: with no bridge (or
   * an older cached shell whose bridge predates this ticket) the groups
   * fall back to first-appearance order, which is an order, just not the
   * curated one.
   *
   * @returns {string[]}
   */
  function basemapOrder() {
    return window.pwaBasemapDownloads?.basemapOrder?.() || [];
  }

  /**
   * A basemap key's own name, or the "cannot be named" string (SNOW-832).
   *
   * One place, because the group heading and the budget bar's description
   * both have to answer it and must answer it the same way — a bar
   * segment called "Unknown basemap" over a group heading left blank
   * would read as two different facts.
   *
   * @param {string} key '' for the keyless group.
   * @returns {string}
   */
  function basemapName(key) {
    const label = key
      ? window.pwaBasemapDownloads?.basemapLabel?.(key) || ''
      : '';
    // Also covers a key the PICKER no longer offers (a deployment
    // BASEMAP= override, a style since retired): the rows are real and
    // still deletable, so they get the honest heading rather than a raw
    // key nobody outside this codebase has seen.
    return label || STRINGS['group-unknown'] || '';
  }

  /**
   * The budget bar's accessible description (SNOW-646/832).
   *
   * @param {Array<{basemapKey: string, bytes: number}>} segments As
   *   ``budgetSegments`` returns them — largest first, keyless last, which
   *   is the order the bar paints, so this describes the bar rather than
   *   the record behind it.
   * @returns {string} A whole sentence, never a bare list: a `role="img"`
   *   with a fragment for a name is worse than one with none.
   */
  function budgetBarLabel(segments) {
    const core = manageCore();
    if (!core || !segments.length) return STRINGS['budget-bar-empty'] || '';
    const parts = segments.map((segment) =>
      interpolate(STRINGS['budget-segment'], {
        basemap: basemapName(segment.basemapKey),
        size: core.formatMegabytes(segment.bytes),
      }),
    );
    // ', ' is punctuation, not prose — the two translatable halves are the
    // segment format above and the sentence below.
    return interpolate(STRINGS['budget-bar-label'], { segments: parts.join(', ') });
  }

  /**
   * A row's kind, in words.
   *
   * Four, where the meta line used to compose three: a DROP ZONE is its
   * own kind rather than a custom area with a particular name — it is a
   * circle around where the user was standing, and a custom area is a box
   * they framed. Both are theirs and both are renameable; what they are
   * is still worth saying.
   *
   * @param {string} kind
   * @returns {string}
   */
  function kindLabel(kind) {
    if (kind === 'base') return STRINGS['kind-base'] || '';
    if (kind === 'dropzone') return STRINGS['kind-dropzone'] || '';
    if (kind === 'custom') return STRINGS['kind-custom'] || '';
    return STRINGS['kind-region'] || '';
  }

  /**
   * Build one group: its heading and its rows
   * (SNOW-832).
   *
   * @param {HTMLTemplateElement} template The group `<template>`.
   * @param {{basemapKey: string, rows: Array<Object>, totalBytes: number}}
   *   group As ``groupRowsByBasemap`` returns it.
   * @param {Object} core ``pwaBasemapManageCore``, for the byte formatting.
   * @returns {DocumentFragment}
   */
  function buildGroup(template, group, core) {
    const fragment = /** @type {DocumentFragment} */ (
      template.content.cloneNode(true)
    );

    const label = fragment.querySelector('[data-hook="group-label"]');
    if (label) {
      label.textContent =
        group.key === 'account'
          ? STRINGS['group-account'] || ''
          : STRINGS['group-device'] || '';
    }

    // A heading is a label and nothing else now. SNOW-832 gave it a
    // basemap swatch, a coloured rule and a running total, all of which
    // said "this basemap" — a claim that belongs to the ROW, since these
    // groups no longer sort by basemap. The total went with them: the
    // panel already states what this device holds, once, at the top, and
    // a second figure per group invited the reader to add them up.
    for (const mark of fragment.querySelectorAll(
      '[data-group-swatch], [data-group-rule]',
    )) {
      mark.remove();
    }
    const total = fragment.querySelector('[data-group-total]');
    if (total) total.remove();

    // SNOW-1140: "Download all" heads the "Not on this device" group, and
    // only when two or more of its rows can be restored here — with one,
    // that row's own "Download here" is the action, and a second control
    // for the same tap is noise. Removed rather than disabled everywhere
    // else, because a disabled control still says "this is a thing you
    // could do". Disabled (not removed) while a queue is running, so a
    // reopened sheet shows the action as taken.
    const action = fragment.querySelector('[data-hook="group-action"]');
    if (action) {
      const count = group.key === 'account' ? restorableRows(group.rows).length : 0;
      if (count < 2) {
        action.remove();
      } else if (restoreQueueRunning) {
        action.setAttribute('disabled', '');
      }
    }

    const rows = fragment.querySelector('[data-group-rows]');
    if (rows) {
      for (const row of group.rows) rows.appendChild(buildRow(row));
    }
    return fragment;
  }

  /**
   * Stamp a cloned row's label with what the map should frame (SNOW-811).
   *
   * The row template renders the `<button>` label with an EMPTY
   * `data-row-focus`, the same value-less-here shape the rename and delete
   * hooks use; this fills it, per row, after the clone.
   *
   * Two shapes, because a downloaded area is recorded two ways. A custom
   * area carries its own `bbox`, which is exactly what
   * `includes/_ugc_panel_row.html`'s `focus_target` slot expects — four
   * comma-separated ordinates, west,south,east,north. A region carries a
   * `regionId` and NO bbox on purpose (`reconcileAreas`: its tiles come
   * from the real boundary server-side, so a box would be a second,
   * coarser answer), so it is stamped on `data-row-focus-region` instead
   * and resolved against the map's own polygon at press time.
   *
   * `toFixed(6)` rather than plain interpolation, matching the `%f` the
   * server's `{% focus_target %}` writes for the other three panels: six
   * decimals is ~11cm, and a fixed shape means one attribute format for
   * `row_focus.js` to parse whether the row came from a template or from
   * here. (`Number.prototype.toFixed` is locale-independent — this is not
   * the `toLocaleString` trap `map_focus.py` exists to avoid.)
   *
   * A row with NEITHER — an orphaned bucket (SNOW-612), which has no
   * record left to name a region or a box — has both attributes removed,
   * so `row_focus.js`'s `[data-row-focus]` selector does not match it and
   * the click falls through to the other row controls. Its affordance
   * classes go with them: a label that cannot be pressed must not look
   * pressable. Remove is the only action an orphan gets, and that is still
   * true.
   *
   * A THIRD attribute since SNOW-835: `data-row-focus-basemap`, the
   * basemap the area was downloaded against. The downloaded-squares
   * overlay filters to the ACTIVE basemap's tile template
   * (`refreshDownloadedOverlay` in map.js), so framing a Swisstopo area
   * while the map is on OpenFreeMap arrives at ground with nothing drawn
   * on it. Carrying the key lets `row_focus.js` switch the basemap on the
   * way — the group heading directly above the row already names it
   * (SNOW-832), which is why the swap needs no announcement of its own.
   *
   * WITHHELD, never written empty, in two cases:
   *
   *   a KEYLESS row  a record from before SNOW-645, or an orphan — it
   *     reads "downloaded, basemap unknown", and there is nothing to
   *     switch to.
   *   an ACCOUNT-ONLY row (SNOW-749)  its `basemapKey` is a fact about
   *     another device. The tiles are not here either way, so switching
   *     THIS device's persisted preference would be a side effect with
   *     nothing to show for it.
   *
   * Withholding is enough on its own: the row template renders no
   * `data-row-focus-basemap` for a clone to inherit (unlike
   * `data-row-focus`, which it renders empty), so there is nothing to
   * remove on the rows that do not get one.
   *
   * @param {HTMLElement} label The cloned row's `[data-row-label]`.
   * @param {{label: string, orphaned?: boolean, bbox?: number[]|null,
   *   regionId?: string, basemapKey?: ?string, onDevice?: boolean}} row
   * @returns {void}
   */
  function applyRowFocus(label, row) {
    const bbox = Array.isArray(row.bbox) && row.bbox.length === 4
      ? row.bbox
      : null;
    const framable = bbox
      ? bbox.every((n) => Number.isFinite(Number(n)))
      : Boolean(row.regionId);

    if (!framable) {
      label.removeAttribute('data-row-focus');
      label.removeAttribute('aria-label');
      label.classList.remove('hover-affordance');
      return;
    }

    if (bbox) {
      label.setAttribute(
        'data-row-focus',
        bbox.map((n) => Number(n).toFixed(6)).join(','),
      );
    } else {
      label.removeAttribute('data-row-focus');
      label.setAttribute('data-row-focus-region', row.regionId);
    }
    // SNOW-835: and which basemap to be on when it lands. `onDevice` is
    // tested against `false` rather than for truthiness, matching every
    // other reader of it on this row — the flag is absent on a row that
    // predates the account sync, and absent means "on this device".
    if (row.basemapKey && row.onDevice !== false) {
      label.setAttribute('data-row-focus-basemap', row.basemapKey);
    }

    label.setAttribute(
      'aria-label',
      interpolate(STRINGS['focus-row-label'], { name: row.label }),
    );
  }

  // SNOW-1420: the dot each verdict paints, in the design system's
  // offline-availability family (`sync-*`), never the status colours.
  // `running` is the one interaction colour: a sync in flight on this row.
  const VERDICT_DOT = Object.freeze({
    ready: 'bg-sync-ok',
    refresh: 'bg-sync-partial',
    'open-map': 'bg-sync-blocked',
    unknown: 'bg-sync-off',
    running: 'bg-accent animate-pulse',
    // SNOW-1487: a row Sync all has still to reach.
    waiting: 'bg-sync-off',
    // 12 Nov 2026: a download that did not finish. Amber and no reason
    // line: "Incomplete" on the meta line says it (Hugo).
    incomplete: 'bg-sync-partial',
  });

  // SNOW-1420: the stored area records, keyed by bucket id, as the last
  // render read them. Module state for the same reason `syncing` is: the
  // rows are re-cloned on every render and answer from what render read.
  /** @type {Map<string, Object>} */
  var areaRecords = new Map();

  /**
   * SNOW-1420: one row's answer — running while a sync is on it, else its
   * stored record's verdict — or null for a row with nothing to answer
   * for: an account-only row holds nothing here, and an orphaned bucket
   * has no record.
   *
   * @param {{id: string, onDevice?: boolean, orphaned?: boolean}} row
   * @returns {{verdict: string, reason: string}|null}
   */
  function rowAnswer(row) {
    if (row.onDevice === false) return null;
    // 12 Nov 2026 (Hugo): a download that failed part way is amber, with
    // nothing more to say than its meta line's "Incomplete".
    if (row.orphaned) return { verdict: 'incomplete', reason: '' };
    const syncAll = window.pwaDownloadsSyncAll;
    // A shell cached before SNOW-1420 has no verdict module: no answer,
    // rather than a "Not checked yet" nothing on that page can change.
    if (!syncAll) return null;
    const state = syncAll.state();
    if (syncing.has(row.id) || state.current === row.id) {
      return { verdict: 'running', reason: '' };
    }
    // SNOW-1487: a row Sync all has still to reach says so.
    if (state.running && Array.isArray(state.pending) && state.pending.indexOf(row.id) >= 0) {
      return { verdict: 'waiting', reason: '' };
    }
    return syncAll.verdict(areaRecords.get(row.id));
  }

  // SNOW-1487: the stage and counts a single row's own Sync now is on, by
  // area id. Sync all keeps its own (`pwaDownloadsSyncAll.state().step`).
  /** @type {Map<string, {name: string, done: (number|null), total: (number|null)}>} */
  var rowSteps = new Map();

  /**
   * SNOW-1487: the stage and counts the sync running on one row is on, or
   * null when none is, or it has not said yet.
   *
   * @param {string} id
   * @returns {{name: string, done: (number|null), total: (number|null)}|null}
   */
  function rowStep(id) {
    const syncAll = window.pwaDownloadsSyncAll;
    const state = syncAll ? syncAll.state() : null;
    if (state && state.running && state.current === id && state.step) return state.step;
    return rowSteps.get(id) || null;
  }

  /**
   * SNOW-1487: paint the step, "212 of 528" and a bar under the row a
   * sync is on, from `map-downloads-row-progress-template`, in place of
   * its "Syncing…" line. Anything else loses it.
   *
   * @param {ParentNode} root The row's fragment, or its rendered `<li>`.
   * @param {string} id
   * @param {boolean} running Whether a sync is on this row.
   * @returns {void}
   */
  function paintRowProgress(root, id, running) {
    const template = /** @type {HTMLTemplateElement|null} */ (
      document.getElementById('map-downloads-row-progress-template')
    );
    const existing = root.querySelector('[data-row-progress]');
    const step = running ? rowStep(id) : null;
    const label = step ? STRINGS['row-step-' + step.name] || '' : '';
    if (!template || !step || !label) {
      if (existing) existing.remove();
      return;
    }
    let progress = existing;
    if (!progress) {
      const notice = root.querySelector('[data-row-notice]');
      if (!notice) return;
      const clone = /** @type {DocumentFragment} */ (template.content.cloneNode(true));
      progress = clone.querySelector('[data-row-progress]');
      if (!progress) return;
      notice.after(progress);
      // The step says it in words; "Syncing…" would say it twice.
      notice.classList.add('hidden');
    }
    const counted = Number.isFinite(step.done) && Number.isFinite(step.total) && Number(step.total) > 0;
    const stepEl = progress.querySelector('[data-row-progress-step]');
    if (stepEl) stepEl.textContent = label;
    const counts = progress.querySelector('[data-row-progress-counts]');
    if (counts) {
      counts.textContent = counted
        ? interpolate(STRINGS['row-step-counts'], { done: step.done, total: step.total })
        : '';
    }
    const pct = counted ? Math.min(100, Math.round((Number(step.done) / Number(step.total)) * 100)) : 0;
    const track = progress.querySelector('[data-row-progress-track]');
    if (track) {
      track.setAttribute('aria-valuenow', String(pct));
      track.setAttribute('aria-label', label);
    }
    const bar = /** @type {HTMLElement|null} */ (progress.querySelector('[data-row-progress-bar]'));
    if (bar) bar.style.width = pct + '%';
  }

  /**
   * SNOW-1487: repaint the progress of every row a sync is on, in place —
   * what a move of the counts alone needs, rather than a whole render.
   *
   * @returns {void}
   */
  function repaintRowProgress() {
    for (const item of sheet.querySelectorAll('li[data-row-area]')) {
      const id = item.getAttribute('data-row-area') || '';
      const answer = rowAnswer({ id: id });
      paintRowProgress(item, id, !!answer && answer.verdict === 'running');
    }
  }

  /**
   * SNOW-1487: the notice under a row whose last sync could not add the
   * Swiss map or the terrain data, one per step, from
   * `map-downloads-step-notice-template`. The map the area holds still
   * draws, so the dot is left as it reads
   * (docs/decisions/a-failed-addition-never-hides-a-working-map.md); the
   * notice says why, with the one thing to do:
   *
   *   network, plan    Try again — Sync now, for this row
   *   interrupted      Carry on — the same; what landed is kept
   *   budget           Change limit — focuses the limit in the header
   *   quota            nothing: the phone needs space this sheet cannot free
   *
   * @param {DocumentFragment} fragment
   * @param {{id: string}} row
   * @param {{verdict: string}|null} answer The row's answer.
   * @returns {void}
   */
  function paintStepNotices(fragment, row, answer) {
    const template = /** @type {HTMLTemplateElement|null} */ (
      document.getElementById('map-downloads-step-notice-template')
    );
    const notice = fragment.querySelector('[data-row-notice]');
    if (!template || !notice || !answer) return;
    if (answer.verdict === 'running' || answer.verdict === 'waiting') return;
    const record = /** @type {any} */ (areaRecords.get(row.id));
    const steps = record && record.verified && Array.isArray(record.verified.steps) ? record.verified.steps : [];
    let after = notice;
    for (const step of steps) {
      if (!step || (step.step !== 'basemap' && step.step !== 'terrain')) continue;
      const text = STRINGS['step-notice-' + step.reason];
      if (!text) continue;
      const clone = /** @type {DocumentFragment} */ (template.content.cloneNode(true));
      const item = clone.querySelector('[data-row-step-notice]');
      if (!item) continue;
      item.setAttribute('data-step', step.step);
      item.setAttribute('data-reason', step.reason);
      const words = item.querySelector('[data-row-step-notice-text]');
      if (words) words.textContent = interpolate(text, { part: STRINGS['step-part-' + step.step] || '' });
      const remedy = item.querySelector('[data-row-step-remedy]');
      if (remedy) {
        const label = STRINGS['step-remedy-' + step.reason];
        if (!label) {
          remedy.remove();
        } else {
          remedy.textContent = label;
          remedy.setAttribute('data-row-step-remedy', step.reason === 'budget' ? 'budget' : 'sync');
          remedy.setAttribute('data-area-id', row.id);
        }
      }
      after.after(item);
      after = item;
    }
  }

  /**
   * SNOW-1420: paint one row's dot and reason line from its answer, or
   * remove both when it has none.
   *
   * The reason's words are the sheet's own strings: "Bulletins out of
   * date", "Some trips or pins missing", "Terrain not saved", "Map data missing", "Not checked
   * yet", "Syncing…". A yes says nothing on screen, and "Works offline" to
   * a screen reader.
   *
   * @param {DocumentFragment} fragment
   * @param {{verdict: string, reason: string}|null} answer
   * @returns {void}
   */
  function paintRowAnswer(fragment, answer) {
    const dot = fragment.querySelector('[data-row-status]');
    const notice = fragment.querySelector('[data-row-notice]');
    if (!answer) {
      if (dot) dot.remove();
      if (notice) notice.remove();
      return;
    }
    if (dot) {
      dot.classList.remove('bg-sync-off');
      dot.classList.add(...VERDICT_DOT[answer.verdict].split(' '));
      dot.setAttribute('data-area-verdict', answer.verdict);
    }
    if (!notice) return;
    let key =
      answer.verdict === 'refresh' ? `area-reason-${answer.reason}` : `area-status-${answer.verdict}`;
    if (answer.verdict === 'waiting') key = 'row-waiting';
    notice.textContent = answer.verdict === 'incomplete' ? '' : STRINGS[key] || '';
    notice.classList.toggle('hidden', !notice.textContent);
    // A yes has no visible line; a screen reader still hears it.
    notice.classList.toggle('sr-only', answer.verdict === 'ready');
    if (answer.verdict === 'ready') notice.classList.remove('hidden');
  }

  /**
   * 12 Nov 2026 (Hugo): the meta line of a row that is not a usable
   * download — "Region · Incomplete", the word amber and opening a popover
   * that says what happened and what to do.
   *
   * An orphan is a download that failed: a region can be completed, a
   * custom area cannot. A recorded area that is incomplete is missing a
   * file, which Sync now fetches. A shell cached before the template
   * existed keeps the plain word.
   *
   * @param {HTMLElement} subtitle The row's `[data-row-meta]`.
   * @param {{id: string, kind: string, orphaned?: boolean,
   *   completable?: boolean}} row
   * @returns {void}
   */
  function paintIncompleteMeta(subtitle, row) {
    const template = /** @type {HTMLTemplateElement|null} */ (
      document.getElementById('map-downloads-incomplete-template')
    );
    if (!template) {
      subtitle.textContent = STRINGS['kind-incomplete'] || '';
      return;
    }
    const clone = /** @type {DocumentFragment} */ (template.content.cloneNode(true));
    const kind = clone.querySelector('[data-incomplete-kind]');
    if (kind) kind.textContent = kindLabel(row.kind);
    let title = 'incomplete-title-missing';
    let body = 'incomplete-body-missing';
    if (row.orphaned) {
      title = 'incomplete-title-failed';
      body = row.completable ? 'incomplete-body-region' : 'incomplete-body-custom';
    }
    const heading = clone.querySelector('[data-incomplete-title]');
    if (heading) heading.textContent = STRINGS[title] || '';
    const words = clone.querySelector('[data-incomplete-body]');
    if (words) words.textContent = STRINGS[body] || '';
    // One popover per row: the template's own id is empty, and two rows
    // sharing one would open the first row's from the second.
    const popoverId = 'downloads-incomplete-' + row.id;
    const def = clone.querySelector('[data-incomplete-def]');
    if (def) def.id = popoverId;
    const term = clone.querySelector('[data-incomplete-term]');
    if (term) term.setAttribute('popovertarget', popoverId);
    subtitle.textContent = '';
    // The popover sits on the row, not in the meta line: that line is one
    // truncated line in the mono face, and the popover would inherit both.
    const item = subtitle.closest('li');
    if (def && item) item.appendChild(def);
    subtitle.appendChild(clone);
  }

  /**
   * Build one list row.
   *
   * The title is the row's plain name (SNOW-645 review reversed an
   * earlier "Verbier (Region)" fold-in), and everything a row says about
   * itself beyond that is one meta line: "Region · 5.1 MB" (SNOW-832),
   * "Incomplete" for an orphan, "On your account — not downloaded here"
   * for a row this device does not hold.
   *
   * SNOW-832 took two things OFF the row. The coloured left-edge rule
   * carrying the basemap identity moved up to the group heading, which
   * says it once for a group instead of once per row; and the trailing
   * size column folded into the meta line above, which is why the row
   * template no longer renders ``[data-row-value]`` for a JS-filled row.
   *
   * @param {{id: string, kind: string, orphaned?: boolean, label: string,
   *   renameable?: boolean, size: string, basemapKey?: string,
   *   incomplete?: boolean, contentAt?: string,
   *   contentIncomplete?: boolean}} row SNOW-1139's `contentAt` is when
   *   the area's bulletins were fetched, '' when never — dated on the meta
   *   line when it is an earlier day than today. SNOW-844's `incomplete`
   *   is set by `markIncompleteRows`, never by the manage core —
   *   answering it needs Cache Storage, which that module deliberately
   *   never touches. SNOW-932's `contentIncomplete` comes the OTHER way,
   *   from the manage core and ultimately from the area's own record: no
   *   cache read can tell a bulletin absent because the boundary contains
   *   none from one absent because the fetch fell over, so the run that
   *   knew wrote it down.
   * @returns {DocumentFragment}
   */
  function buildRow(row) {
    const fragment = /** @type {DocumentFragment} */ (
      rowTemplate.content.cloneNode(true)
    );

    // SNOW-635 review: `row.label` is already the right text — a stored
    // name, or an unrenamed custom area's numbered default, filled in
    // upstream by map.js's basemapDownloadedAreas() — so this module has
    // no ordinal-aware fallback of its own to build any more. For an
    // orphaned row (SNOW-612) it is the bare bucket id — manageRows falls
    // back to `id` only when there is no record at all — which is exactly
    // what buildRow shows: an orphan is labelled by what it IS.
    //
    // SNOW-645 review: an orphaned row's title dims to `text-text-2` (the
    // template's own default is `text-text-1`) — reconciled against the
    // design, which dims the WHOLE row (title, size, and the rule's own
    // opacity below), not just the rule, for a row that never finished.
    const label = fragment.querySelector('[data-row-label]');
    if (label) {
      label.textContent = row.label;
      // SNOW-749: an account-only row dims exactly as an orphan does. Both
      // are "listed, but not offline here", which is what the dimming has
      // always meant on this sheet — the difference between them is the
      // subtitle and the controls, not the weight.
      // SNOW-844: an `incomplete` row dims with them. All three mean the
      // same thing on this sheet — listed, but not usable offline here —
      // and this one is the newest member of that set: its tiles are real
      // and its map is blank.
      //
      // SNOW-932: `contentIncomplete` is deliberately NOT in this set. The
      // dimming means "listed, but not available offline", and an area
      // whose content fell short IS available offline — its tiles are
      // whole, its map draws, and the bulletins it holds are simply older
      // than today's. Dimming it would say the download failed, which is
      // the opposite of what its Refresh control is there to offer.
      if (row.orphaned || row.onDevice === false || row.incomplete) {
        label.classList.remove('text-text-1');
        label.classList.add('text-text-2');
      }
      applyRowFocus(label, row);
    }

    // SNOW-832: the meta line is "<kind> · <size>" — "Region · 5.1 MB".
    // It used to name the row's BASEMAP, which the group heading above it
    // now says once for the whole group instead of once per row; the kind
    // came the other way, down from SNOW-645's REGIONS / CUSTOM AREAS
    // headings.
    //
    // Two rows say something else entirely, and keep the whole line for
    // it, because in both cases the kind and the size are not the fact
    // worth stating:
    //
    //   an ORPHAN (SNOW-612)  "Incomplete", with no link. SNOW-645 review
    //     considered a "resume" affordance and dropped it: a region
    //     orphan's bucket id could in principle drive one, but a
    //     custom-area orphan has no record — no bbox, no band — to
    //     rebuild from, and a link that silently does nothing for one of
    //     the two row kinds is worse than no link for either. Remove is
    //     the only action an orphan gets.
    //   an ACCOUNT-ONLY row (SNOW-749)  "On your account — not downloaded
    //     here". It costs this device nothing, so a size would be "0.0 MB"
    //     — a download that somehow takes no space rather than one that is
    //     not here.
    // SNOW-1420: the row's answer to "will this work offline?" — a
    // traffic-light dot and, for anything but a yes, one line saying why
    // (docs/decisions/downloads-is-the-home-for-offline.md). A row with
    // nothing to answer for (account-only, orphaned) has neither.
    const answer = rowAnswer(row);
    paintRowAnswer(fragment, answer);
    // SNOW-1487: and what a sync on it is doing, or what its last sync
    // could not add.
    const rowItem = fragment.querySelector('li');
    if (rowItem) rowItem.setAttribute('data-row-area', row.id);
    paintRowProgress(fragment, row.id, !!answer && answer.verdict === 'running');
    paintStepNotices(fragment, row, answer);
    // Hugo, 2026-11-04: a row whose reason line shows says nothing more
    // about its bulletins in the meta — the reason is the one caveat.
    const reasonShown = !!answer && answer.verdict !== 'ready';

    const subtitle = fragment.querySelector('[data-row-meta]');
    // SNOW-1139: read at paint time, not at IIFE time — base.html loads it
    // in <head>, but a row is only ever built long after both have run.
    const stamp = window.pwaCachedStampCore;
    if (subtitle) {
      // SNOW-844: a row that cannot render takes the same "Incomplete"
      // line an orphan does, and for a reason the reader does not need
      // spelling out twice: in both cases what this device holds is not a
      // usable download. The kind and the size are not the fact worth
      // stating on either. Unlike an orphan it gets a Repair control
      // below — there IS a record behind it, and it names exactly what to
      // fetch.
      if (row.orphaned || row.incomplete) {
        paintIncompleteMeta(subtitle, row);
      } else if (row.onDevice === false) {
        // The kind alone. This row is under a heading that
        // already says these are not here, and it has no size (nothing of
        // it is on this device) and no basemap (nothing has been stored,
        // so no basemap has been chosen — naming one would imply a colour
        // this row deliberately does not carry).
        subtitle.textContent = kindLabel(row.kind);
      } else {
        // Kind and basemap — "Region · Swisstopo (CH)". Hugo (4 Nov
        // 2026) moved the size into the inventory under the row, where it
        // is split into map and terrain. The basemap moved here from the group heading it used
        // to sort under, so the fact survives the grouping change. The
        // word is the whole of it: the row carries no basemap dot, because
        // a dot in these surfaces means offline status.
        subtitle.textContent = interpolate(STRINGS['row-meta'], {
          kind: kindLabel(row.kind),
          basemap: basemapName(row.basemapKey),
        });
        // SNOW-932: and a CLAUSE when this area's content half fell short
        // — appended to the ordinary line rather than replacing it, which
        // is the whole difference between this condition and the two
        // above. "Incomplete" replaces the line because a row in that
        // state has nothing useful to say about itself: it is not a usable
        // download, so its kind and size are not the fact worth stating.
        // This row IS a usable download — its tiles are whole, its map
        // draws, it opens offline — and what is missing is what the map
        // draws ON. So it keeps its kind, its basemap and its size and
        // takes a caveat: "Custom area · OpenFreeMap · 12.0 MB ·
        // Bulletins not saved". The same caveat-on-a-Yes shape the row is
        // not dimmed for, and for the same reason.
        if (reasonShown) {
          // SNOW-1420: the reason line under the meta already says it.
        } else if (row.contentIncomplete) {
          subtitle.textContent += ' · ' + (STRINGS['kind-content-incomplete'] || '');
        } else if (stamp && row.contentAt && stamp.isBeforeToday(row.contentAt)) {
          // SNOW-1139: the bulletins this area holds were fetched on an
          // earlier day. Same clause shape as the shortfall above, and
          // never beside it — a row whose content fell short already says
          // so, and dating the older run it kept would be a second caveat
          // about the same half. Today's content says nothing: a fresh
          // download is the normal case, and the line is for the other.
          subtitle.textContent +=
            ' · ' +
            interpolate(STRINGS['kind-content-saved'], {
              date: stamp.formatDay(row.contentAt),
            });
        }
      }
      // No per-branch dimming here any more (SNOW-832). SNOW-645 dimmed
      // the SIZE COLUMN to `text-text-3` for an orphan, alongside the
      // title and the rule; the size lives on this line now, and the
      // line's own default already IS `text-text-3`. The title's drop to
      // `text-text-2` above is what still carries "this row is not
      // available offline".
    }

    // Which SHAPE this row's actions take, decided before any of
    // them are stamped. More than one action is a "…"; exactly one is a
    // bare icon. Hugo reversed SNOW-658's ruling (a visible trash on every
    // row) for every panel on 2026-09-07 — see
    // includes/_map_downloads_row_actions.html.
    //
    //   region here            Sync now and Remove     → menu (SNOW-951)
    //   custom area / drop     Sync, Rename and Remove → menu
    //   not here               Download and Forget     → menu (SNOW-1135)
    //   not here, too little   Forget alone            → bare forget
    //     to re-download
    //   base layer / orphan    see below
    const renameable = row.renameable && row.onDevice !== false;
    // SNOW-951: one UNCONDITIONAL action replaces SNOW-844's Repair and
    // SNOW-932's Refresh, both of which were gated on a fault having
    // already happened (`incomplete` / `contentIncomplete`). Neither was
    // on the row at the moment a user actually wants it — the one before
    // they leave the signal, when nothing is wrong yet and everything is
    // about to be needed — so every row that this device holds now offers
    // it, and `syncArea` decides which halves have anything to do.
    //
    // An ORPHAN is excluded, keeping SNOW-612's remove-only treatment: it
    // has no record, so there is no boundary to resolve content against
    // and no dependency list to check tiles against. An ACCOUNT-ONLY row
    // holds nothing here to bring up to date; its one action is "Download
    // here". A BASE LAYER is not an area at all — it is the shared z0-9
    // world ground every download reads, and it has no boundary and so no
    // content half (`_areaRecordById` finds no record for one).
    const syncable = row.onDevice !== false && !row.orphaned && row.kind !== 'base';
    const deletable = row.deletable !== false && row.onDevice !== false;
    // SNOW-1135: an account-only row's own destructive verb. Remove is
    // this device only, so the one way to take an area off the account is
    // from the row that has nothing but the account behind it.
    const forgettable = row.onDevice === false;
    const redownloadable = forgettable && !!row.redownloadable;
    // A REGION row on this device is now ALWAYS a menu: Sync now and
    // Remove are two actions, and design-system rule 5 collapses two into
    // a "…". That is the rule applying rather than an exception to it —
    // see the row-menu partial's own comment. An account-only row that
    // can be fetched here is the same rule again: Download here and
    // Forget.
    // 12 Nov 2026 (Hugo): a region a failed download left behind can be
    // completed, so it has two actions too — Retry and Remove.
    const completable = !!row.completable && row.onDevice !== false;
    const useMenu =
      (deletable && (renameable || syncable || completable)) || (forgettable && redownloadable);

    // `useMenu` is also gated on the template ACTUALLY carrying a menu: an
    // older cached shell whose row template predates it would otherwise
    // have its inline controls removed in favour of a menu that is not
    // there, leaving the row with no actions at all.
    const menu = fragment.querySelector('[data-overflow-menu]');
    const showMenu = useMenu && !!menu;
    if (menu) {
      if (!showMenu) {
        menu.remove();
      } else {
        // The partial's ids are fixed in the template it is rendered from
        // ONCE; every clone must carry its own, or `aria-controls` on the
        // second row points at the first row's menu. The open/close logic
        // itself is scoped by DOM traversal and never reads these.
        const trigger = menu.querySelector('[aria-controls]');
        const list = menu.querySelector('[role="menu"]');
        if (trigger && list) {
          const menuId = 'downloads-row-actions-menu-' + row.id;
          const triggerId = 'downloads-row-actions-' + row.id;
          trigger.id = triggerId;
          trigger.setAttribute('aria-controls', menuId);
          trigger.setAttribute(
            'aria-label',
            interpolate(STRINGS['row-actions-label'], { name: row.label }),
          );
          list.id = menuId;
          list.setAttribute('aria-labelledby', triggerId);
        }
        // Inside the menu, the same three controls the row would otherwise
        // have carried inline — so everything below stamps whichever copy
        // survived, and neither branch needs to know which that was.
      }
    }

    // The inline copies, kept only for the single-action rows. Selected by
    // "not inside the menu" rather than by position: the actions partial
    // renders both shapes as siblings under whatever wrapper the row
    // template provides, so a `:scope >` selector matches neither and
    // leaves the row carrying the same action twice — an inline trash
    // stamped with the area id AND a menu item without one.
    if (showMenu) {
      for (const inline of fragment.querySelectorAll(
        // SNOW-951: `[data-downloads-sync]` is in the list in place of the
        // two it replaced. An action missing from it keeps its inline copy
        // through the swap, and the stamping below (which takes the FIRST
        // match) then fills that one while the menu item keeps the
        // value-less attribute the template renders — leaving the row
        // carrying the action twice, once dead.
        //
        // SNOW-1135: and the account-only row's pair, for the same reason.
        '[data-downloads-delete], [data-downloads-sync], [data-row-rename], ' +
          '[data-downloads-here], [data-downloads-forget], [data-downloads-complete]',
      )) {
        if (inline.closest('[data-overflow-menu]')) continue;
        inline.remove();
      }
    }

    const button = fragment.querySelector('[data-downloads-delete]');
    // Which verbs a row gets is decided by one fact — is this area on
    // THIS device.
    //
    //   not here → "Download here" and Forget (SNOW-1135). There is
    //     nothing here to remove; what there is to take away is the
    //     account row itself, and that is Forget's job.
    //   here → Remove, and no "Download here" (there is nothing to fetch —
    //     that half was already true). Remove is this device only: the
    //     account row stays, and a synced area drops into "Not on this
    //     device" (SNOW-1135).
    //
    // SNOW-856 removes it for another reason that still stands: the base
    // layer is shared by every area under its basemap, so there is no such
    // thing as deleting "just" it. Removed rather than disabled in both
    // cases, because a disabled button still says "this is a thing you
    // could do to this row".
    if (button && (row.deletable === false || row.onDevice === false)) {
      button.remove();
    } else if (button) {
      button.setAttribute('data-downloads-delete', row.id);
      // Carried on the element so the delegated handler can name the area
      // in its confirmation without re-reading the record.
      button.setAttribute('data-downloads-label', row.label);
      button.setAttribute('data-downloads-size', row.size);
      // SNOW-1135: and whether the account knows this area, read off the
      // ROW rather than off a global — a download made before the flag
      // was opened, or one whose push has not landed, is `synced: false`
      // on a page where sync is on and working, and the confirmation must
      // not promise it a "Not on this device" row it will not get.
      button.setAttribute('data-downloads-synced', String(!!row.synced));
      // SNOW-658: and the control names the row it acts on. A server-
      // rendered panel interpolates this in its own template; a row cloned
      // from a <template> has no name until here.
      button.setAttribute(
        'aria-label',
        interpolate(STRINGS['remove-row-label'], { name: row.label }),
      );
    }

    // SNOW-749: "Download here" — the only constructive action a row has,
    // and the reason an account-only row is listed at all. Stripped from
    // every row already on this device (nothing to fetch) and from an
    // account-only row carrying too little to act on — `redownloadable`
    // is false without a region id or a bbox, and a control that silently
    // does nothing is worse than no control.
    const hereBtn = fragment.querySelector('[data-downloads-here]');
    if (hereBtn) {
      if (redownloadable) {
        hereBtn.setAttribute('data-downloads-here', row.id);
        hereBtn.setAttribute('data-downloads-region', row.regionId || '');
        // The box travels as JSON on the element rather than through a
        // closure, for the same reason every other value here does: the
        // handler is delegated on the sheet and the row is a clone.
        hereBtn.setAttribute(
          'data-downloads-bbox',
          Array.isArray(row.bbox) ? JSON.stringify(row.bbox) : '',
        );
        // SNOW-1072: the account row's terrain-data choice, so the
        // download it starts here fetches the same tile families.
        hereBtn.setAttribute('data-downloads-terrain', row.terrain ? 'true' : 'false');
        // SNOW-1136: what a restore needs to bring back the SAME area —
        // its kind (a drop zone is a circle, not the box it is stored as),
        // its stored name ('' when never renamed, never the localised
        // label), the basemap it was downloaded for, and the label to name
        // it by in a confirm.
        hereBtn.setAttribute('data-downloads-kind', row.kind || '');
        hereBtn.setAttribute('data-downloads-name', row.storedName || '');
        hereBtn.setAttribute('data-downloads-basemap', row.basemapKey || '');
        hereBtn.setAttribute('data-downloads-label', row.label || '');
        hereBtn.setAttribute(
          'aria-label',
          interpolate(STRINGS['download-here-row-label'], { name: row.label }),
        );
      } else {
        hereBtn.remove();
      }
    }

    // 12 Nov 2026 (Hugo): "Retry" — a region a failed
    // download left behind. It runs the same download "Download here"
    // does, through the same handler; the run keeps the tiles already
    // saved and fetches the rest.
    const completeBtn = fragment.querySelector('[data-downloads-complete]');
    if (completeBtn) {
      if (completable) {
        completeBtn.setAttribute('data-downloads-complete', row.id);
        completeBtn.setAttribute('data-downloads-region', row.regionId || '');
        completeBtn.setAttribute('data-downloads-label', row.label || '');
        completeBtn.setAttribute(
          'aria-label',
          interpolate(STRINGS['complete-download-row-label'], { name: row.label }),
        );
      } else {
        completeBtn.remove();
      }
    }

    // SNOW-1135: Forget — take an account-only area off the account. Last
    // in the menu, as the destructive item is on every list; the bare
    // icon when it is the row's only action.
    const forgetBtn = fragment.querySelector('[data-downloads-forget]');
    if (forgetBtn) {
      if (forgettable) {
        forgetBtn.setAttribute('data-downloads-forget', row.id);
        forgetBtn.setAttribute('data-downloads-label', row.label);
        forgetBtn.setAttribute(
          'aria-label',
          interpolate(STRINGS['forget-row-label'], { name: row.label }),
        );
      } else {
        forgetBtn.remove();
      }
    }

    // SNOW-951: "Sync now" — mend this area's tiles if any are missing,
    // then refetch the bulletins and weather inside its boundary whatever
    // the record claims about their age. Carried by every row this device
    // holds, which is the whole change: the two controls it replaces were
    // remedies, offered only once something had already gone wrong.
    //
    // No url list travels on the element, unlike the Repair it replaces.
    // Both halves are resolved from the area's own record at the moment
    // the press lands — which is fresher than anything this render could
    // stamp on — so the id is the whole payload.
    const syncBtn = fragment.querySelector('[data-downloads-sync]');
    if (syncBtn) {
      if (syncable) {
        syncBtn.setAttribute('data-downloads-sync', row.id);
        syncBtn.setAttribute(
          'aria-label',
          interpolate(STRINGS['sync-row-label'], { name: row.label }),
        );
        // The sheet re-clones every row on each render, and a sync that is
        // still running would come back with a live control — so a second
        // press could dispatch a second run for the documents the first is
        // already fetching. The in-flight set is module state precisely
        // because the DOM it was disabled on no longer exists.
        if (syncing.has(row.id)) syncBtn.setAttribute('disabled', '');
      } else {
        syncBtn.remove();
      }
    }

    // SNOW-635: only a renameable row (a custom area with a real record
    // behind it — see manageRows's own docstring) can be renamed. A
    // region's name is its real name, and an orphaned bucket has no record
    // entry left to write one onto.
    //
    // SNOW-658: what that gates is now the whole inline-edit affordance,
    // not just a button — the pencil, the row's own `data-row-renameable`
    // marker (which is what static/js/inline_rename.js recognises) and the
    // hidden editor. The template renders all three unconditionally,
    // because one <template> serves both kinds of row; a row that cannot
    // be renamed sheds them here.
    //
    // The label is no longer in that list. It used to carry a
    // `cursor-text` + hover-border pair stripped on this branch, because
    // clicking it opened the editor; Hugo's "we have inline editing & the
    // pencil - choose one" left the pencil as the only trigger, so the
    // label now looks and behaves the same on every row of every panel and
    // there is nothing here to take off it.
    const renameBtn = fragment.querySelector('[data-downloads-rename]');
    const editor = fragment.querySelector('[data-row-rename-input]');
    const item = fragment.querySelector('li');
    if (row.renameable) {
      if (item) item.setAttribute('data-row-renameable', '');
      if (renameBtn) {
        renameBtn.setAttribute('data-downloads-rename', row.id);
        renameBtn.setAttribute(
          'aria-label',
          interpolate(STRINGS['rename-row-label'], { name: row.label }),
        );
      }
      if (editor) editor.value = row.label;
    } else {
      if (renameBtn) renameBtn.remove();
      if (editor) editor.remove();
    }
    wireInventory(fragment, row, syncable);
    return fragment;
  }

  // SNOW-1418: the inventory under a row — what the area holds, row by
  // row (`pwaOfflineJourneyCore.inventoryFor`). One row is open at a time,
  // by id, in module state for the same reason `syncing` is: the sheet
  // re-clones every row on each render, and an open row must stay open.
  var INVENTORY_TEMPLATE_ID = 'map-downloads-inventory-template';
  var openInventory = '';
  // What the worker and the overlay cache were last read to hold, by
  // area id: `{held: Set<string>|null, overlayIds: {routes, reports}}`.
  /** @type {Map<string, Object>} */
  var inventoryReadings = new Map();
  var INVENTORY_DOT = Object.freeze({
    yes: 'bg-sync-ok',
    partial: 'bg-sync-partial',
    missing: 'bg-sync-blocked',
    unknown: 'bg-sync-off',
  });

  /**
   * SNOW-1418: give a row its inventory disclosure, or take it away.
   *
   * Only an area this device holds has anything to list: an account-only
   * row, an orphaned bucket and the shared base layer shed the chevron and
   * its panel. Each clone gets its own ids, or every row's `aria-controls`
   * would point at the first row's panel.
   *
   * @param {DocumentFragment} fragment
   * @param {{id: string, label: string, size: string}} row
   * @param {boolean} listable Whether the row is an area on this device.
   * @returns {void}
   */
  function wireInventory(fragment, row, listable) {
    const toggle = fragment.querySelector('[data-row-disclosure]');
    const panel = fragment.querySelector('[data-row-panel]');
    const journey = window.pwaOfflineJourneyCore;
    const canList =
      listable && !!document.getElementById(INVENTORY_TEMPLATE_ID) && !!journey &&
      typeof journey.inventoryFor === 'function';
    if (!canList) {
      if (toggle) toggle.remove();
      if (panel) panel.remove();
      return;
    }
    if (!toggle || !panel) return;
    const panelId = 'downloads-row-inventory-' + row.id;
    panel.id = panelId;
    toggle.setAttribute('aria-controls', panelId);
    toggle.setAttribute('data-row-disclosure', row.id);
    toggle.setAttribute(
      'aria-label',
      interpolate(STRINGS['inventory-toggle-label'], { name: row.label }),
    );
    const open = openInventory === row.id;
    toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
    if (open) {
      fillInventory(panel, row.id);
      // A render follows a sync or a removal, either of which can change
      // what is held, so the open row is read again.
      readInventory(row.id);
    }
  }

  /**
   * The reader's account, as the queue is set for it — the same reading
   * the row's verdict takes (`pwa-user-id`).
   *
   * @returns {string}
   */
  function readerPrincipal() {
    const meta = document.querySelector('meta[name="pwa-user-id"]');
    return (meta && meta.getAttribute('content')) || '';
  }

  /**
   * One inventory value, in words: a size, a day, a time or a count.
   *
   * @param {{key: string, status?: string, count?: number, at?: string}} item
   * @param {{map: string, terrain: string}} size `inventorySizes`.
   * @returns {string}
   */
  function inventoryValue(item, size) {
    if (item.key === 'map') return size.map || '';
    if (item.key === 'swiss') return STRINGS['inventory-not-added'] || '';
    if (item.key === 'terrain') {
      return item.status === 'missing' ? STRINGS['inventory-never'] || '' : size.terrain;
    }
    if (item.key === 'bulletin' || item.key === 'weather') {
      const stamp = window.pwaCachedStampCore;
      if (!item.at || !stamp) return STRINGS['inventory-never'] || '';
      const today = !stamp.isBeforeToday(item.at) && !!stamp.formatDay(item.at);
      if (item.key === 'bulletin') {
        return today ? STRINGS['inventory-today'] || '' : stamp.formatDay(item.at);
      }
      if (!today) return stamp.formatStamp(item.at);
      return interpolate(STRINGS['inventory-at'], {
        day: STRINGS['inventory-today'] || '',
        time: stamp.formatStamp(item.at),
      });
    }
    return typeof item.count === 'number' ? String(item.count) : '';
  }

  /**
   * The map and terrain sizes the inventory shows.
   *
   * SNOW-1487: measured from the area's bucket by URL class
   * (`pwaBasemapDownloads.measureAreaInventory`), never split from the
   * record's one total by an estimate, which read "0 MB" for a map
   * whenever the estimate ran over the total. Until the bucket has been
   * measured, and for a class with nothing measured in it, no size is
   * shown: a blank is true, a zero is not.
   *
   * @param {{mapBytes?: number, terrainBytes?: number}|null|undefined} measured
   * @returns {{map: string, terrain: string}}
   */
  function inventorySizes(measured) {
    const core = manageCore();
    /** @param {number|undefined} bytes */
    const size = (bytes) => (core && Number(bytes) > 0 ? core.formatMegabytes(Number(bytes)) : '');
    if (!measured) return { map: '', terrain: '' };
    return { map: size(measured.mapBytes), terrain: size(measured.terrainBytes) };
  }

  /**
   * Fill one row's panel with its inventory, from the stored record and
   * whatever the device was last read to hold.
   *
   * @param {Element} panel
   * @param {string} id
   * @returns {void}
   */
  function fillInventory(panel, id) {
    const template = /** @type {HTMLTemplateElement|null} */ (
      document.getElementById(INVENTORY_TEMPLATE_ID)
    );
    const journey = window.pwaOfflineJourneyCore;
    if (!template || !journey) return;
    const principal = readerPrincipal();
    const readings = inventoryReadings.get(id) || {};
    const record = areaRecords.get(id);
    const bridge = window.pwaBasemapDownloads;
    // SNOW-1483: the Terrain row only where the area should hold terrain
    // data, the same test the row's dot reads, so the two cannot disagree
    // and an area outside the tiles' coverage lists no row it cannot fill.
    const terrainAvailable = !!(
      bridge && typeof bridge.terrainExpected === 'function' && bridge.terrainExpected(record)
    );
    const measured = readings.measured || null;
    const sizes = inventorySizes(measured);
    const rows = journey.inventoryFor(record, new Date(), {
      terrainAvailable: terrainAvailable,
      // SNOW-1487: the terrain row's own reading, and the Swiss map line.
      terrainHeld: measured ? measured.terrainHeld : null,
      swissMissing: !!(bridge && typeof bridge.swissMapMissing === 'function' && bridge.swissMapMissing(record)),
      signedIn: !!principal,
      principal: principal,
      origin: window.location.origin,
      held: readings.held || null,
      overlayIds: readings.overlayIds || null,
    });
    const list = /** @type {DocumentFragment} */ (template.content.cloneNode(true));
    const ul = list.querySelector('[data-inventory-list]');
    const proto = list.querySelector('[data-inventory-item]');
    if (!ul || !proto) return;
    proto.remove();
    ul.setAttribute(
      'aria-label',
      interpolate(STRINGS['inventory-toggle-label'], { name: rowLabelFor(id) }),
    );
    for (const item of rows) {
      const li = /** @type {Element} */ (proto.cloneNode(true));
      li.setAttribute('data-inventory-item', item.key);
      li.setAttribute('data-inventory-state', item.status);
      const dot = li.querySelector('[data-inventory-dot]');
      if (dot) {
        dot.classList.remove('bg-sync-off');
        dot.classList.add(INVENTORY_DOT[item.status] || 'bg-sync-off');
      }
      const label = li.querySelector('[data-inventory-label]');
      if (label) label.textContent = STRINGS['inventory-' + item.key] || '';
      const value = li.querySelector('[data-inventory-value]');
      if (value) value.textContent = inventoryValue(item, sizes);
      const status = li.querySelector('[data-inventory-status]');
      if (status) status.textContent = STRINGS['inventory-status-' + item.status] || '';
      ul.appendChild(li);
    }
    panel.replaceChildren(list);
  }

  /**
   * One row's chevron, by area id. Matched by value rather than through a
   * selector, so no id needs escaping.
   *
   * @param {string} id
   * @returns {Element|null}
   */
  function toggleFor(id) {
    for (const toggle of sheet.querySelectorAll('[data-row-disclosure]')) {
      if (toggle.getAttribute('data-row-disclosure') === id) return toggle;
    }
    return null;
  }

  /**
   * The label a row is shown under, read back off the rendered row.
   *
   * @param {string} id
   * @returns {string}
   */
  function rowLabelFor(id) {
    const toggle = toggleFor(id);
    const item = toggle && toggle.closest('li');
    const label = item && item.querySelector('[data-row-label]');
    return (label && label.textContent) || '';
  }

  /**
   * SNOW-1418: read what the device holds for one area's inventory — the
   * worker's answer for its stamped urls, and the route and report ids in
   * the map's overlay cache — then repaint its panel if it is still open.
   *
   * Each reading that fails is null, which `inventoryFor` reads as "not
   * read": the row follows its stage rather than saying No.
   *
   * @param {string} id
   * @returns {Promise<void>}
   */
  async function readInventory(id) {
    // One reading at a time per area: renders can come in a burst.
    if (inventoryInFlight.has(id)) return;
    inventoryInFlight.add(id);
    try {
      await takeInventoryReading(id);
    } finally {
      inventoryInFlight.delete(id);
    }
  }

  /** @type {Set<string>} */
  var inventoryInFlight = new Set();

  /**
   * The reading `readInventory` takes, once.
   *
   * @param {string} id
   * @returns {Promise<void>}
   */
  async function takeInventoryReading(id) {
    const journey = window.pwaOfflineJourneyCore;
    const downloads = window.pwaBasemapDownloads;
    const cache = window.pwaMapOverlayCache;
    const record = areaRecords.get(id);
    if (!journey || !record) return;
    const urls =
      typeof journey.inventoryUrls === 'function'
        ? journey.inventoryUrls(record, window.location.origin)
        : [];
    /** @param {string} resource @param {string} field */
    const idsIn = async (resource, field) => {
      // `readOverlay` tells "nothing cached" (an empty set: every stamped
      // item is missing) from "the store could not be read" (null: keep
      // the stage reading). `getOverlay` folds both into null, so without
      // `readOverlay` there is no reading to take.
      if (!cache || typeof cache.readOverlay !== 'function') return null;
      try {
        const read = await cache.readOverlay(resource);
        if (!read) return null;
        const feed = read.geojson;
        if (!feed) return new Set();
        if (!Array.isArray(feed.features)) return null;
        const ids = new Set();
        for (const feature of feed.features) {
          const value = feature && feature.properties && feature.properties[field];
          if (value) ids.add(String(value));
        }
        return ids;
      } catch (_err) {
        return null;
      }
    };
    // SNOW-1487: and the bucket itself, measured by URL class.
    const measure = async () => {
      if (!downloads || typeof downloads.measureAreaInventory !== 'function') return null;
      try {
        return await downloads.measureAreaInventory(id, record);
      } catch (_err) {
        return null;
      }
    };
    // The measurement walks the bucket, so it is not waited for: the
    // panel paints from the other readings, and again once it lands.
    const measuring = measure();
    const [held, routes, reports] = await Promise.all([
      urls.length && downloads && typeof downloads.heldContent === 'function'
        ? downloads.heldContent(urls)
        : Promise.resolve(null),
      idsIn('routes', 'uuid'),
      idsIn('community_reports', 'submission'),
    ]);
    const reading = {
      held: held,
      overlayIds: { routes: routes, reports: reports },
      measured: /** @type {any} */ (null),
    };
    inventoryReadings.set(id, reading);
    repaintInventory(id);
    const measured = await measuring;
    if (!measured || inventoryReadings.get(id) !== reading) return;
    reading.measured = measured;
    repaintInventory(id);
  }

  /**
   * Refill one row's panel in place, when it is the open one.
   *
   * @param {string} id
   * @returns {void}
   */
  function repaintInventory(id) {
    if (openInventory !== id) return;
    const toggle = toggleFor(id);
    const item = toggle && toggle.closest('li');
    const panel = item && item.querySelector('[data-row-panel]');
    if (panel) fillInventory(panel, id);
  }

  /**
   * Open or close one row's inventory. Opening it closes any other, and
   * starts the reading of what the device holds for it.
   *
   * @param {Element} toggle The row's chevron.
   * @returns {void}
   */
  function toggleInventory(toggle) {
    const id = toggle.getAttribute('data-row-disclosure') || '';
    if (!id) return;
    const opening = openInventory !== id;
    for (const other of sheet.querySelectorAll('[data-row-disclosure][aria-expanded="true"]')) {
      other.setAttribute('aria-expanded', 'false');
      const panel = other.closest('li') && other.closest('li').querySelector('[data-row-panel]');
      if (panel) panel.replaceChildren();
    }
    openInventory = opening ? id : '';
    if (!opening) return;
    toggle.setAttribute('aria-expanded', 'true');
    repaintInventory(id);
    readInventory(id);
  }

  /** Bumped by every open() and close(): a render for an earlier one stops. */
  let openToken = 0;

  /**
   * Open the sheet, as Saved's Downloads tab: what saved_panel.js calls
   * through ``window.pwaDownloadsSheet``. Every opener outside Saved goes
   * through ``window.pwaSavedPanel.switchTo('downloads')``, which lands
   * here (``show()``). It is on screen when this returns; its rows land
   * when the device has been read.
   *
   * @returns {Promise<void>}
   */
  async function open() {
    // SNOW-656: opening the sheet no longer turns the overlay on.
    //
    // SNOW-645 called `show()` unconditionally here, on the reasoning that a
    // user who opens "Manage downloads" wants to see what they have, and an
    // overlay nobody knows about is an overlay nobody uses. It stopped being
    // cheap when the squares and the danger choropleth became mutually
    // exclusive, and the auto-show has not come back: the overlay is the
    // switch's business, and render() paints the switch from
    // window.pwaDownloadedOverlay.isEnabled() on every open.
    //
    // SNOW-1140: the notice points at this sheet; once it is open the
    // notice has nothing left to say.
    hideRestoreNotice();
    const token = ++openToken;
    if (!controller.isOpen()) {
      // SNOW-1518: shown in the same task as the call, as the other four
      // Saved sheets are, so a tab switch from Places never leaves the box
      // empty while IndexedDB answers. The body is painted first (its
      // header, the Saved tabs and the foot, the list not yet filled in),
      // then MapSheet.attach's open announces this sheet to
      // window.pwaMapOverlays (closing whatever else is up), places it on a
      // desktop (window.pwaOverlayBounds), opens its detents on a phone and
      // focuses it. render() then re-clones the body with the rows in it;
      // map_sheet.js puts the handle back and re-fits the detent on that
      // swap.
      sheet.textContent = '';
      sheet.appendChild(cloneBody(true));
      controller.open();
    }
    // A close, or another open, landing while the device is read wins: the
    // render this open asked for paints nothing into a sheet shut since.
    await render(function () {
      return token === openToken && controller.isOpen();
    });
  }

  /**
   * Close the sheet, through the controller, which hides it and empties it
   * (the body is re-cloned on the next open).
   *
   * @returns {void}
   */
  function close() {
    openToken += 1;
    controller.close();
  }

  /**
   * Open the sheet as Saved › Downloads from outside Saved: the Saved tab
   * switch where Saved is on the page (the map always), so the star, the
   * tab row and the tab Saved reopens on agree; the sheet's own open
   * otherwise.
   *
   * @returns {void}
   */
  function show() {
    if (window.pwaSavedPanel) window.pwaSavedPanel.switchTo('downloads');
    // After the click that asked, as switchTo opens: the sheet shows in
    // the same task as its open() call, and a sheet open during a click on
    // something outside it would read that click as one to close on.
    else window.setTimeout(open, 0);
  }

  /**
   * Open Saved › Downloads, or close it when it is already open (SNOW-658).
   *
   * What ``#map-custom-download-control`` called until SNOW-1520, when
   * saved_panel.js took that roundel's tap (``openAt('downloads')``). A roundel that opens a
   * surface closes it on the second tap — the layers pill has always
   * behaved that way, and Hugo's report is that the panels should behave
   * alike.
   *
   * @returns {void}
   */
  function toggle() {
    if (controller.isOpen()) {
      close();
      return;
    }
    show();
  }

  // Delegated on the sheet: cloned along with the body template on every
  // render, so a per-element listener would have to be rebound each time.
  //
  // SNOW-634: "Download a custom area" — offline refuses with a toast (no
  // read/write of the area list needs a connection, but STARTING a new
  // download does, mirroring #map-frame-overlay's own Download button).
  // SNOW-637 disables the trigger outright while offline (see render()), so
  // this branch is now the race guard rather than the primary refusal: it
  // covers a connection lost between the paint and the tap, which no
  // render-time check can catch. Online hides this sheet and hands off to
  // map.js's own bridge, which
  // opens framing exactly as the roundel's own click used to. SNOW-1518:
  // the + beside the Saved tabs carries the same hook, so it does the same.
  // The sheet closes through its controller; it does not reopen when framing
  // closes — SNOW-632 already ends a run on an in-overlay "23.4 MB
  // downloaded" + Close, so there is nothing here for a re-open to add.
  // SNOW-1518: an Escape that cancels a rename or closes the "Incomplete"
  // popover is that control's, not the sheet's. MapSheet.attach closes the
  // sheet on an Escape reaching the document, so it stops here, on its way
  // up from the input or the term; one with nothing to cancel still closes
  // the sheet. (A row's "…" menu stops its own: static/js/overflow_menu.js.)
  sheet.addEventListener('keydown', function (event) {
    if (event.key !== 'Escape') return;
    const target = event.target instanceof Element ? event.target : null;
    let popoverOpen = false;
    try {
      popoverOpen = !!sheet.querySelector('[popover]:popover-open');
    } catch (_err) {
      // A browser without :popover-open has no open popover to close.
    }
    if (popoverOpen || (target && target.closest('[data-row-rename-input]'))) {
      event.stopPropagation();
    }
  });

  // SNOW-1418: a row's chevron opens what the area holds. The shared
  // disclosure is an `<a role="button">` with no href, so Enter and Space
  // are answered here as a button's would be.
  sheet.addEventListener('keydown', function (event) {
    const target = /** @type {HTMLElement} */ (event.target);
    if (event.key !== 'Enter' && event.key !== ' ') return;
    const toggle = target && target.closest && target.closest('[data-row-disclosure]');
    if (!toggle) return;
    event.preventDefault();
    toggleInventory(toggle);
  });

  sheet.addEventListener('click', function (event) {
    const target = /** @type {HTMLElement} */ (event.target);
    if (!target || !target.closest) return;
    const inventoryToggle = target.closest('[data-row-disclosure]');
    if (inventoryToggle) {
      event.preventDefault();
      toggleInventory(inventoryToggle);
      return;
    }
    // SNOW-1488: the header menu's Copy report. Works with no signal: the
    // report reads only what this device holds.
    if (target.closest('[data-downloads-copy-report]')) {
      copyOfflineReport();
      return;
    }
    // SNOW-1414: "Download a region" — the same two gates as the custom
    // area below, then the pick task (static/js/map_region_pick.js).
    if (target.closest('[data-panel-add-region]')) {
      if (NEEDS_SIGNIN) {
        window.MapSheet.toast(STRINGS['add-signin']);
        goToSignIn();
        return;
      }
      if (!networkInUse()) {
        window.MapSheet.toast(STRINGS['add-offline']);
        return;
      }
      if (!window.pwaRegionPick) return;
      close();
      window.pwaRegionPick.open();
      return;
    }
    const addButton = target.closest('[data-panel-add]');
    if (addButton) {
      // SNOW-749: the account gate, before the connection one. Both are
      // reasons a download cannot start; this is the one the visitor can
      // do something about, and doing it needs the connection anyway.
      if (NEEDS_SIGNIN) {
        window.MapSheet.toast(STRINGS['add-signin']);
        goToSignIn();
        return;
      }
      // SNOW-748: the mode, not the radio — a forced offline mode keeps
      // `navigator.onLine` true, and a download is network use.
      if (!networkInUse()) {
        window.MapSheet.toast(STRINGS['add-offline']);
        return;
      }
      close();
      // SNOW-645 review: hiding the sheet here does NOT hide the
      // downloaded-tiles overlay — only the in-sheet toggle's own change
      // handler ever calls hide() now (see this module's header and
      // open()'s own comment for why closing no longer implies off).
      window.pwaCustomAreaDownload?.openFraming();
      return;
    }
    // SNOW-811: the row's name frames its area. First of the row tests,
    // matching the order the other three panels use — the label is the
    // widest target on the row, so a press that IS a focus must be claimed
    // before the action hooks are offered it.
    //
    // The overlay handed over is this panel's own, so a press switches the
    // downloaded-areas squares on through the same bridge the "Display on
    // the map" switch uses (persisting the preference), and `close` is
    // this module's own: below `sm` the sheet covers the map, so a flight
    // behind it would be invisible on the device most likely to be holding
    // the panel open.
    if (
      window.pwaRowFocus?.handleClick(event, {
        overlay: window.pwaDownloadedOverlay,
        close: close,
      })
    ) {
      return;
    }
    if (_handleDownloadAllClick(event)) return;
    if (_handleSyncAllClick(event)) return;
    if (_handleSyncStopClick(event)) return;
    if (_handleStepRemedyClick(event)) return;
    if (_handleSyncClick(event)) return;
    if (_handleDownloadHereClick(event)) return;
    if (_handleRenameClick(event)) return;
    if (_handleForgetClick(event)) return;
    _handleDeleteClick(event);
  });

  /**
   * SNOW-1488: the header menu's Copy report — the offline report
   * /offline/ gives, on the clipboard, toasted either way. The installed
   * app has no address bar, so this is how its reader reaches the report.
   *
   * Collected against the sheet's hidden `[data-offline-audit-host]`
   * (`_map_downloads_sheet.html`), which carries the inputs /offline/'s
   * panel does, so both copies run the same checks.
   *
   * @returns {Promise<void>}
   */
  async function copyOfflineReport() {
    const audit = window.pwaOfflineAudit;
    const host = /** @type {HTMLElement|null} */ (document.querySelector('[data-offline-audit-host]'));
    const copied = audit && typeof audit.copyReport === 'function' ? await audit.copyReport(host) : false;
    window.MapSheet?.toast(STRINGS[copied ? 'report-copied' : 'report-copy-failed']);
  }

  /**
   * SNOW-951: "Sync now" — make one area wholly current, both halves, in
   * one press.
   *
   * Replaces SNOW-844's Repair and SNOW-932's Refresh, which mended one
   * half each and were each offered only to a row already in a fault
   * state. What the user wants before they lose signal is not a remedy but
   * a guarantee, so this runs on every row this device holds and
   * `syncArea` decides which halves have anything to do — see its
   * docstring in map_basemap_downloads.js for the ordering and for why the
   * content refetch is unconditional.
   *
   * NO WHOLE DOWNLOAD IS STARTED, which is the promise both replaced
   * controls made and this one inherits: `syncArea` goes through
   * `repair`, never `run`, so no tile the device already holds is fetched
   * again and no eviction confirm can destroy another area to make room.
   * A repair of what is genuinely missing is a handful of documents; the
   * content half is kilobytes of HTML over the very connection the
   * download existed for.
   *
   * It carries no url list. Both halves resolve from the area's own record
   * when the press lands, which is fresher than anything the render that
   * drew this button could have stamped on it.
   *
   * Offline refuses, like every other control on this sheet that starts a
   * fetch: listing and deleting what is stored needs no connection, and
   * this is not that.
   *
   * @param {MouseEvent} event
   * @returns {boolean} Whether this click was a Sync.
   */
  function _handleSyncClick(event) {
    const target = /** @type {HTMLElement} */ (event.target);
    if (!target || !target.closest) return false;
    const button = target.closest('[data-downloads-sync]');
    if (!button) return false;

    const areaId = button.getAttribute('data-downloads-sync');
    if (!areaId) return true;
    syncRow(areaId, /** @type {HTMLElement} */ (button));
    return true;
  }

  /**
   * Sync one row's area: its Sync now, and SNOW-1487's Try again and
   * Carry on on a step notice.
   *
   * @param {string} areaId
   * @param {HTMLElement} button The control pressed, disabled while it runs.
   * @returns {void}
   */
  function syncRow(areaId, button) {
    // SNOW-748: the mode, not the radio — a forced offline mode leaves
    // `navigator.onLine` true, and a sync is network use.
    if (!networkInUse()) {
      window.MapSheet?.toast(STRINGS['sync-offline']);
      return;
    }

    // Already running for this area: a second press would dispatch a
    // second warm run for documents the first is still fetching. Tracked
    // by AREA rather than by element, because the render below re-clones
    // the row and the element this one disabled is gone by then.
    if (syncing.has(areaId)) return;
    syncing.add(areaId);
    button.setAttribute('disabled', '');

    /**
     * Settle the press: forget the run, say so if it fell short, and
     * repaint every surface it could have changed.
     *
     * Shared by the fulfilled and the REJECTED path, and the sharing is
     * the point. `syncArea` reaches Cache Storage, IndexedDB,
     * `window.pwaMapCountries` and several feed fetches, any of which can
     * throw rather than resolve false — and before SNOW-951 a thrown
     * error cost only the one disabled element, which the next `render()`
     * replaced. Now that `buildRow` re-applies `disabled` from `syncing`
     * on every render, an entry never deleted leaves that row's control
     * dead until a full page reload. The area is in the same condition
     * either way: not current, and worth pressing again.
     *
     * @param {{tiles: string, content: boolean}|null|undefined} result
     *   Absent for a rejection, and for a page whose download bridge has
     *   not loaded — both are "nothing landed".
     * @returns {void}
     */
    const settleSync = (result) => {
      syncing.delete(areaId);
      rowSteps.delete(areaId);
      // One toast, naming the area, for anything short of up to date
      // (SNOW-1487; SNOW-951 said the same without the name). The tile
      // half is judged on what it CLAIMS, not on the absence of a
      // failure: `'unknown'` and `'absent'` are both "this was never
      // established", and reporting either as a success is the false
      // all-clear the whole control exists to avoid (SNOW-951 review).
      const outcome = syncOutcome(result || null);
      if (outcome !== 'ready') window.MapSheet?.toast(syncOutcomeToast([{ id: areaId, outcome: outcome }]));
      // Re-render either way, from real cache state and the record as it
      // stands now — a run that half landed has still changed what is on
      // disk, and the row must say what is true now rather than what it
      // said before the press.
      render();
      // The layers menu is a live cache-state dashboard, and both halves
      // write into a pinned bucket.
      window.pwaLayerSyncStatus?.refresh();
      // SNOW-932 review: and the region roundel behind this sheet, which
      // reads the same record. Without it a sync of the FOCUSED region
      // cleared the stored shortfall and left the roundel painted
      // 'partial' until an unrelated region, basemap or connectivity event
      // happened by — and a tap meanwhile ran a second, redundant fetch.
      // The control re-probes rather than being told an answer, so this
      // cannot make the two disagree.
      window.pwaRegionDownload?.refreshState();
    };

    // SNOW-1487: the row says what the sync is saving, and how far.
    const onStage = (/** @type {string} */ name, /** @type {any} */ counts) => {
      const known = !!counts && Number.isFinite(counts.done) && Number.isFinite(counts.total);
      rowSteps.set(areaId, {
        name: name,
        done: known ? counts.done : null,
        total: known ? counts.total : null,
      });
      repaintRowProgress();
    };

    // `Promise.resolve` around the call, not a bare `.then`: an older
    // cached shell can carry a bridge with no `syncArea` at all, and
    // `?.syncArea(areaId)` yields `undefined` there — on which `.then`
    // throws synchronously, out of a click handler, leaving the row in
    // `syncing` for the life of the page.
    // SNOW-1416: the press takes the one content run, waiting for a
    // background sync to finish the area it is on, and gives it back
    // however the sync ends.
    const contentRun = window.pwaBasemapDownloads?.contentRun;
    render();
    Promise.resolve(contentRun ? contentRun.take() : true)
      .then((took) => {
        if (!took) return null;
        return Promise.resolve(window.pwaBasemapDownloads?.syncArea(areaId, onStage)).finally(() =>
          contentRun?.release('user'),
        );
      })
      .then(settleSync)
      .catch(() => settleSync(null));
  }

  /**
   * SNOW-749: "Download here" — fetch an account-only area onto this
   * device.
   *
   * Hands off to whichever start control owns the kind of area it is,
   * rather than reimplementing a run: a region goes to
   * ``window.pwaRegionDownload.start`` (map_region_download.js), a custom
   * area or drop zone to ``window.pwaCustomAreaDownload.restoreArea``
   * (map_custom_download.js). Both run through the same pinned-download
   * runner the roundel and the framing overlay use, so the budget check,
   * the eviction confirm and the recording cannot drift from them.
   *
   * SNOW-1136: a custom area is RESTORED — the account row's own id,
   * stored name, box and kind — rather than framed again, which minted a
   * second area for the same place. A region whose account row names a
   * basemap other than the active one is confirmed first
   * (``_confirmOtherBasemap``), since the run fetches the one on screen.
   *
   * The sheet hides on the way out, mirroring the add-trigger: a region
   * run paints its progress on the ribbon roundel behind this sheet, and a
   * restore fits the map to the area and fills in its grid there.
   *
   * @param {MouseEvent} event
   * @returns {boolean} Whether this click was a "Download here".
   */
  /**
   * The strings key for a refused "Download here" (SNOW-863).
   *
   * Only the reasons a user can actually reach get their own sentence.
   * `'busy'` is the one that matters — a single shared roundel means a
   * second tap while a run is going is refused, and the generic "try
   * again" was a lie there. `'done'`/`'incomplete'` are reachable when
   * the row's account state lags what this device holds. Everything else
   * (an unloaded country, over the ceiling, a state that raced) keeps the
   * generic message: a sentence per state nobody hits is copy to
   * translate and maintain for no reader.
   *
   * @param {string} reason From `pwaRegionDownload.start`.
   * @returns {string} A key of `STRINGS`.
   */
  function _downloadHereMessage(reason) {
    // SNOW-1414: the decision is shared with "Download a region"
    // (pwaRegionPickCore.refusalKind); the strings stay this sheet's own.
    const core = self.pwaRegionPickCore;
    const kind = core ? core.refusalKind({ started: false, reason: reason }) : null;
    if (kind === 'busy') return 'download-here-busy';
    if (kind === 'already') return 'download-here-already';
    return 'download-here-failed';
  }

  function _handleDownloadHereClick(event) {
    const target = /** @type {HTMLElement} */ (event.target);
    if (!target || !target.closest) return false;
    // 12 Nov 2026: "Retry" on a failed region is the same act.
    const button = target.closest('[data-downloads-here], [data-downloads-complete]');
    if (!button) return false;

    const areaId =
      button.getAttribute('data-downloads-here') || button.getAttribute('data-downloads-complete');
    if (!areaId) return true;

    // Offline-integrity, same as the add-trigger: listing costs nothing,
    // starting a download needs a connection.
    //
    // SNOW-748: the mode, not the radio. A forced offline mode leaves
    // ``navigator.onLine`` true, and starting a download there would be
    // the app contradicting the switch the user just set.
    if (!networkInUse()) {
      window.MapSheet?.toast(STRINGS['add-offline']);
      return true;
    }

    const regionId = button.getAttribute('data-downloads-region') || '';
    let bbox = null;
    try {
      const raw = button.getAttribute('data-downloads-bbox');
      bbox = raw ? JSON.parse(raw) : null;
    } catch (_err) {
      bbox = null;
    }

    // SNOW-1072: the row's own terrain-data choice. Every download now
    // includes terrain where it is available, so this can only add it.
    const terrain = button.getAttribute('data-downloads-terrain') === 'true';

    // SNOW-1136: asked BEFORE the sheet hides, so a "no" leaves the user
    // where they were, looking at the row they tapped.
    if (regionId && window.pwaRegionDownload && !_confirmOtherBasemap(button)) {
      return true;
    }

    close();
    if (regionId && window.pwaRegionDownload) {
      window.pwaRegionDownload.start(regionId, { terrain: terrain }).then(function (outcome) {
        // A refusal is silent on the roundel — it settles into whatever
        // state it settled into — so say so here rather than leaving the
        // tap unanswered.
        //
        // SNOW-863: and say WHICH refusal. This used to toast "That
        // download couldn't be started here. Try again." for every one of
        // them, which is false for the only refusal a user actually
        // reaches: the region control is a single shared roundel, so a
        // second "Download here" while the first is still running is
        // refused, and trying again fails identically until it finishes.
        if (outcome && outcome.started) return;
        const reason = (outcome && outcome.reason) || '';
        // Already sent to sign-in — they are looking at another page, and
        // a toast would be talking to nobody.
        if (reason === 'signin') return;
        window.MapSheet?.toast(STRINGS[_downloadHereMessage(reason)]);
      });
      return true;
    }
    if (Array.isArray(bbox) && window.pwaCustomAreaDownload?.restoreArea) {
      // SNOW-1136: restored as the SAME area — the account row's own id,
      // stored name, box and kind — rather than framed again, which minted
      // a second area and left this row behind as "Not on this device".
      window.pwaCustomAreaDownload
        .restoreArea({
          areaId: areaId,
          bbox: bbox,
          name: button.getAttribute('data-downloads-name') || '',
          type: button.getAttribute('data-downloads-kind') === 'dropzone' ? 'dropzone' : 'custom',
          terrain: terrain,
        })
        .then(function (outcome) {
          // A run that started has already answered for itself: the grid
          // on the map, and the shared download-error toast for a failure.
          if (outcome && outcome.started) return;
          const reason = (outcome && outcome.reason) || '';
          if (reason === 'signin') return;
          window.MapSheet?.toast(STRINGS[_restoreMessage(reason)]);
        });
      return true;
    }
    window.MapSheet?.toast(STRINGS['download-here-failed']);
    return true;
  }

  /**
   * SNOW-1136: the strings key for a refused custom-area restore.
   *
   * `_downloadHereMessage`'s mapping plus the two refusals only a restore
   * reaches: offline (the network can drop between the tap and the run's
   * own check) and a stored area too big for this device.
   *
   * @param {string} reason From `pwaCustomAreaDownload.restoreArea`.
   * @returns {string} A key of `STRINGS`.
   */
  function _restoreMessage(reason) {
    if (reason === 'offline') return 'add-offline';
    if (reason === 'over-ceiling') return 'download-here-too-big';
    return _downloadHereMessage(reason);
  }

  /**
   * SNOW-1140: "Download all" — restore every restorable row, one at a
   * time, through the same two start paths each row's "Download here"
   * uses.
   *
   * The ordering and the stop rules are
   * ``window.pwaDownloadsRestoreQueueCore``'s
   * (static/js/downloads_restore_queue_core.js); this supplies the real
   * effects and words the stop. One confirm up front, in place of the
   * per-row basemap question (``_confirmDownloadAll``). The sheet hides
   * on the way out, as it does for one row: a region run paints its
   * progress on the roundel behind it, a restore fills its grid on the map.
   *
   * @param {MouseEvent} event
   * @returns {boolean} Whether this click was a "Download all".
   */
  function _handleDownloadAllClick(event) {
    const target = /** @type {HTMLElement} */ (event.target);
    if (!target || !target.closest) return false;
    const button = target.closest('[data-hook="group-action"]');
    if (!button) return false;

    if (restoreQueueRunning) return true;
    // SNOW-748: the mode, not the radio — as every other start here.
    if (!networkInUse()) {
      window.MapSheet?.toast(STRINGS['add-offline']);
      return true;
    }
    const items = restorable.map(restoreItem);
    if (items.length < 2) return true;
    const queueCore = window.pwaDownloadsRestoreQueueCore;
    if (!queueCore) {
      window.MapSheet?.toast(STRINGS['download-here-failed']);
      return true;
    }
    // Asked BEFORE the sheet hides, so a "no" leaves the user where they
    // were — the same rule the per-row confirm keeps.
    if (!_confirmDownloadAll(items)) return true;

    close();
    _runDownloadAll(queueCore, items);
    return true;
  }

  /**
   * SNOW-1140: what the queue carries for one row — the same fields the
   * row's own "Download here" control is stamped with.
   *
   * @param {Object} row A restorable ``manageRows`` row.
   * @returns {{areaId: string, regionId: string, bbox: ?Array<number>,
   *   terrain: boolean, kind: string, name: string, basemapKey: string,
   *   label: string}}
   */
  function restoreItem(row) {
    return {
      areaId: row.id,
      regionId: row.regionId || '',
      bbox: Array.isArray(row.bbox) ? row.bbox : null,
      terrain: !!row.terrain,
      kind: row.kind || '',
      name: row.storedName || '',
      basemapKey: row.basemapKey || '',
      label: row.label || '',
    };
  }

  /**
   * SNOW-1140: the one confirm "Download all" asks.
   *
   * States the count, and — when any of the areas were saved for a
   * basemap other than the one on screen — that they will download with
   * the current one. Both start paths fetch the active basemap whatever
   * the account row names, so this counts custom areas as well as
   * regions; the per-row question is never asked on this path.
   *
   * @param {Array<{basemapKey: string}>} items
   * @returns {boolean} Whether to start.
   */
  function _confirmDownloadAll(items) {
    if (typeof window.confirm !== 'function') return true;
    const activeKey = window.pwaBasemapDownloads?.activeBasemapKey?.() || '';
    const other = activeKey
      ? items.filter((item) => item.basemapKey && item.basemapKey !== activeKey).length
      : 0;
    const message = other
      ? interpolate(STRINGS['confirm-download-all-other'], {
          count: String(items.length),
          other: String(other),
          active: basemapName(activeKey),
        })
      : interpolate(STRINGS['confirm-download-all'], { count: String(items.length) });
    return window.confirm(message);
  }

  /**
   * SNOW-1140: start one queued restore through its row's own start path.
   *
   * @param {ReturnType<typeof restoreItem>} item
   * @returns {Promise<{started: boolean, reason: string, ok?: boolean}>}
   */
  function _startRestore(item) {
    if (item.regionId && window.pwaRegionDownload) {
      return window.pwaRegionDownload.start(item.regionId, { terrain: item.terrain });
    }
    if (Array.isArray(item.bbox) && window.pwaCustomAreaDownload?.restoreArea) {
      return window.pwaCustomAreaDownload.restoreArea({
        areaId: item.areaId,
        bbox: item.bbox,
        name: item.name,
        type: item.kind === 'dropzone' ? 'dropzone' : 'custom',
        terrain: item.terrain,
      });
    }
    return Promise.resolve({ started: false, reason: 'invalid' });
  }

  /**
   * SNOW-1140: the strings key for a queue that stopped, or '' for none.
   *
   * @param {{stopped: string|null, silent: boolean}} result
   * @returns {string}
   */
  function _queueStopMessage(result) {
    if (!result.stopped || result.silent) return '';
    // Already sent to sign in — nobody is looking at this page.
    if (result.stopped === 'signin') return '';
    // A run that never let go of the lock: the queue gave up waiting.
    if (result.stopped === 'timeout') return 'download-here-busy';
    return _restoreMessage(result.stopped);
  }

  /**
   * SNOW-1140: run the queue with the page's real effects.
   *
   * @param {Object} queueCore ``window.pwaDownloadsRestoreQueueCore``.
   * @param {Array<Object>} items
   * @returns {Promise<void>}
   */
  async function _runDownloadAll(queueCore, items) {
    restoreQueueRunning = true;
    const deps = {
      online: networkInUse,
      isBusy: () => !!window.pwaBasemapDownloads?.isBusy?.(),
      subscribe: (/** @type {() => void} */ listener) => {
        document.addEventListener('snowdesk:downloads-changed', listener);
        return () => document.removeEventListener('snowdesk:downloads-changed', listener);
      },
      presentIds: async () =>
        new Set(
          (await readAreas())
            .filter((area) => area && area.onDevice !== false)
            .map((area) => area.id),
        ),
      start: _startRestore,
    };
    let result;
    try {
      result = await queueCore.runQueue(items, deps);
    } catch (_err) {
      result = { stopped: 'failed', silent: false };
    } finally {
      restoreQueueRunning = false;
    }
    const key = _queueStopMessage(result);
    if (key) window.MapSheet?.toast(STRINGS[key]);
    // A sheet reopened mid-queue showed the action disabled; it is free
    // again, and the rows have moved.
    if (!sheet.hidden) render();
  }

  /**
   * SNOW-1136: whether a region restore may go ahead under the active
   * basemap.
   *
   * A region download fetches the basemap on screen, whatever the account
   * row says it was downloaded for. When the two differ the user is asked
   * first — naming both — and a "no" does nothing. When either is unknown
   * (a row recorded before SNOW-645, or no picker) there is nothing to
   * contrast, so it goes ahead as it always did.
   *
   * @param {HTMLElement} button The row's "Download here" control.
   * @returns {boolean} Whether to start the download.
   */
  function _confirmOtherBasemap(button) {
    const storedKey = button.getAttribute('data-downloads-basemap') || '';
    const activeKey = window.pwaBasemapDownloads?.activeBasemapKey?.() || '';
    if (!storedKey || !activeKey || storedKey === activeKey) return true;
    // No dialog to ask with (an embedded view that stubs it away) reads as
    // no question to answer — the same guard Remove's confirm makes.
    if (typeof window.confirm !== 'function') return true;
    return window.confirm(
      interpolate(STRINGS['confirm-other-basemap'], {
        name: button.getAttribute('data-downloads-label') || '',
        stored: basemapName(storedKey),
        active: basemapName(activeKey),
      }),
    );
  }

  /**
   * The rename half of the sheet's delegated click handler (SNOW-635;
   * rebuilt on Hugo's design by SNOW-658), factored out so the listener
   * above can dispatch to it after ruling out the add-trigger.
   *
   * The row's pencil opens its own inline editor.
   * window.pwaInlineRename owns that interaction — shared with the
   * favourites panel — and calls back once with a name worth writing:
   * Escape, an unchanged name and an emptied field never reach here.
   *
   * @param {MouseEvent} event
   * @returns {boolean} Whether this click was a rename — tells the caller
   *   not to also try the delete handler.
   */
  function _handleRenameClick(event) {
    const row = window.pwaInlineRename?.rowFor(event.target);
    if (!row) return false;

    const button = row.querySelector('[data-downloads-rename]');
    const areaId = button ? button.getAttribute('data-downloads-rename') : '';
    if (!areaId || !window.pwaBasemapDownloads) return true;

    window.pwaInlineRename.begin(row, function (name) {
      window.pwaBasemapDownloads.rename(areaId, name).then(function (ok) {
        if (ok) {
          render();
          return;
        }
        // The name did not land, so it is not shown: the editor has
        // already closed and the label still reads what the record says.
        // A toast rather than text written onto the failing control — the
        // shape delete uses — because that control is now a glyph, and
        // there is nowhere on it for a sentence to go.
        window.MapSheet?.toast(STRINGS['rename-failed']);
      });
    });
    return true;
  }

  /**
   * SNOW-1135: Forget — take an account-only area off the account.
   *
   * Confirmed with ``window.confirm``, the same idiom as Remove, because
   * it is the one verb on this sheet that reaches beyond this device. The
   * copy says what it cannot do as well as what it does: another device
   * that still holds the area puts the row back (``_reassertHeldAreas``).
   *
   * @param {MouseEvent} event
   * @returns {boolean} Whether this click was a Forget.
   */
  function _handleForgetClick(event) {
    const target = /** @type {HTMLElement} */ (event.target);
    if (!target || !target.closest) return false;
    const button = target.closest('[data-downloads-forget]');
    if (!button) return false;

    const areaId = button.getAttribute('data-downloads-forget');
    if (!areaId) return true;

    const name = button.getAttribute('data-downloads-label') || areaId;
    const message = interpolate(STRINGS['confirm-forget'], { name: name });
    if (typeof window.confirm === 'function' && !window.confirm(message)) {
      return true;
    }

    forgetArea(areaId).then(function (ok) {
      if (ok) {
        render();
        return;
      }
      // Nothing was queued, so the row stays and says so — a toast, as
      // rename's failure does, because the control may be a menu item
      // that has already closed.
      window.MapSheet?.toast(STRINGS['forget-failed']);
    });
    return true;
  }

  /**
   * The delete-button half of the sheet's delegated click handler,
   * factored out so the listener above can dispatch to it after ruling
   * out the add-trigger and the rename button.
   *
   * @param {MouseEvent} event
   * @returns {void}
   */
  function _handleDeleteClick(event) {
    const target = /** @type {HTMLElement} */ (event.target);
    if (!target || !target.closest) return;
    // SNOW-1135: Remove means THIS device. It evicts the local copy and
    // leaves the account row alone, so a synced area drops into "Not on
    // this device" and stays one tap from coming back. Taking an area off
    // the account is Forget, on that row (`_handleForgetClick`).
    const button = target.closest('[data-downloads-delete]');
    if (!button) return;

    const areaId = button.getAttribute('data-downloads-delete');
    if (!areaId) return;

    const name = button.getAttribute('data-downloads-label') || areaId;
    const size = button.getAttribute('data-downloads-size') || '';
    // Keyed off THIS ROW's `synced`, not off `pwaDownloadsSync.isEnabled()`:
    // an area downloaded before the flag opened, or one whose queued push
    // has not drained, is unsynced on a page where the feature is fully
    // on, and it will not reappear under "Not on this device" — so it must
    // not be promised that it will.
    const synced = button.getAttribute('data-downloads-synced') === 'true';
    const message = interpolate(
      STRINGS[synced ? 'confirm-remove-kept' : 'confirm-remove'],
      { name: name, size: size },
    );
    // window.confirm, matching pwa_reset.js's destructive-action idiom —
    // the copy names what goes and what it frees, so the choice can be
    // judged before it is made.
    if (typeof window.confirm === 'function' && !window.confirm(message)) {
      return;
    }

    evictArea(areaId).then(function (ok) {
      if (ok) {
        render();
        return;
      }
      // Nothing was removed, so the row must stay. Say so on the button
      // itself rather than in a toast: it is the control that failed, and
      // the next render (any re-open) clears it.
      button.textContent = STRINGS['remove-failed'] || '';
      button.setAttribute('disabled', '');
    });
  }

  // The budget is written on change, not behind a Save — there is nothing
  // to batch, and a setting that needs confirming reads as riskier than it
  // is. Lowering it below current usage is allowed: refusing would leave a
  // user on a full device unable to say how much room they want to give up.
  sheet.addEventListener('change', function (event) {
    const target = /** @type {HTMLSelectElement} */ (event.target);
    if (!target || !target.matches || !target.matches('[data-downloads-budget]')) {
      return;
    }
    const core = manageCore();
    if (!core) return;
    const mb = core.clampBudgetMb(target.value);
    writeMeta(BUDGET_KEY, mb).then(function () {
      // Re-render for the running total and the over-budget line, both of
      // which are stated against the budget that just changed.
      render();
    });
  });

  // The sheet's "Show on the map" switch is wired by
  // static/js/map_panel_overlay_switch.js — the change handler that drives
  // it through the layers menu's "Display downloaded areas" row, and the
  // read-back that keeps it honest when something else (a placement flow,
  // a connectivity flip) moves the overlay.

  // SNOW-637: a sheet left open when the connection drops has to reflect it
  // there and then — waiting for the next open would leave a live-looking
  // trigger on screen for as long as the user keeps the sheet up. Same
  // broadcast, same reaction as the two surfaces that already do this:
  // map_layer_sync_status.js's menu dots and map.js's download roundel.
  //
  // Skipped while hidden: open() renders on its own way in, and re-rendering
  // a closed sheet would re-read IndexedDB on every transition for a surface
  // nobody is looking at.
  document.addEventListener('snowdesk:connectivity-changed', function () {
    if (sheet.hidden) return;
    render();
  });

  // SNOW-658: one open map overlay at a time. SNOW-1518: registered by
  // MapSheet.attach above, as every Saved sheet is.

  /**
   * SNOW-749: push every local area the account has not been told about.
   *
   * The migration path, and the only one there is. ``push()`` fires from
   * the two places a download is RECORDED, so it covers downloads made
   * from here on and nothing else — while every existing user's areas were
   * downloaded before this ticket, when the product had no account gate at
   * all. Without this call they would sign in and their areas would never
   * reach the account, never appear on a second device, and never be
   * retried, because nothing else ever looks at them again.
   *
   * Runs for any signed-in visitor. Fire-and-forget: it is a background
   * reconciliation, nothing on screen waits for it, and a failure costs
   * one more attempt on the next load rather than anything the user can
   * see. Idempotent through
   * ``downloads_sync.js``'s own ``basemap.syncedAreaIds`` marker plus the
   * endpoint's ``update_or_create`` on ``(user, area_id)``, so calling it
   * on every load is a no-op after the first.
   *
   * Deferred to DOMContentLoaded rather than run at parse time, and the
   * reason is load order: this module is loaded from the sheet's own
   * partial in the page CONTENT, while ``window.pwaBasemapDownloads`` — the
   * bridge ``adopt()`` reads the local areas through — is published by
   * ``map_basemap_downloads.js`` in ``extra_js``. Deferred classic scripts
   * run in document order, so at this file's parse time that bridge does
   * not exist yet and ``adopt()`` would silently find nothing and mark
   * nothing, which is exactly the permanent no-op this call exists to
   * prevent.
   *
   * @returns {void}
   */
  async function _adoptLocalAreas() {
    // Guarded here as well as inside `adopt()` itself. The duplication is
    // deliberate: this states the precondition at the CALL site, where a
    // reader asks "when does this run", rather than leaving the answer two
    // modules away.
    if (!DOWNLOADS_ELIGIBLE) return;
    // SNOW-1140: ONE read for both boot-time consumers. The list carries
    // the account's areas (a request, when online), and `adopt` used to
    // make that read itself; the restore notice needs the same list, so it
    // is read here and handed to both rather than fetched twice.
    const areas = await readAreas();
    window.pwaDownloadsSync?.adopt(areas);
    _maybeShowRestoreNotice(areas);
  }

  // ---- SNOW-1140: the one-time "not on this device" notice ---------------

  var NOTICE_ID = 'map-downloads-restore-notice';
  var NOTICE_KEY_PREFIX = 'snowdesk.downloadsRestoreNotice.';

  // The last-resort memory, for a device whose Web Storage is unreadable:
  // without it a blocked localStorage would repeat the notice on every
  // load, which is the one thing it must not do. sessionStorage is tried
  // before it, so the session is usually covered beyond this page.
  var noticeShownHere = false;

  /**
   * The signed-in account's id — the ``pwa-user-id`` meta tag, through
   * db.js's reader where it has loaded. '' when there is none.
   *
   * @returns {string}
   */
  function currentAccountId() {
    try {
      const id = window.pwaDb?.context?.().user_id;
      if (id) return String(id);
    } catch (_err) {
      // Fall through to the tag itself.
    }
    const meta = document.querySelector('meta[name="pwa-user-id"]');
    return (meta && meta.getAttribute('content')) || '';
  }

  /**
   * Whether the notice has already been shown for ``key``.
   *
   * Every access is guarded: Web Storage throws outright in some private
   * modes and under a blocked-cookies policy.
   *
   * @param {string} key
   * @returns {boolean}
   */
  function noticeShown(key) {
    if (noticeShownHere) return true;
    for (const name of ['localStorage', 'sessionStorage']) {
      try {
        if (window[name].getItem(key) === '1') return true;
      } catch (_err) {
        // Unreadable; try the next, then the page's own flag.
      }
    }
    return false;
  }

  /**
   * Remember that the notice was shown for ``key`` — on this device for
   * good when localStorage takes the write, for the session otherwise.
   *
   * @param {string} key
   * @returns {void}
   */
  function markNoticeShown(key) {
    noticeShownHere = true;
    try {
      window.localStorage.setItem(key, '1');
      return;
    } catch (_err) {
      // Fall back to the session.
    }
    try {
      window.sessionStorage.setItem(key, '1');
    } catch (_err) {
      // The page flag above is all there is.
    }
  }

  /**
   * SNOW-1140: tell a signed-in user, once, that their account holds
   * areas this device does not — the only way they would otherwise learn
   * it is to open this sheet and spot the dimmed group.
   *
   * Shown when: the visitor is signed in, the app is using the network,
   * the account lists at least one area this device can restore, the
   * sheet is not already open, and the notice has not been shown for
   * this account on this device. It downloads nothing; its CTA opens the
   * sheet. "Shown" is remembered on reveal, not on dismissal — a notice
   * ignored is a notice seen.
   *
   * @param {Array<Object>} areas The reconciled list, as ``readAreas``
   *   returns it.
   * @returns {void}
   */
  function _maybeShowRestoreNotice(areas) {
    if (!DOWNLOADS_ELIGIBLE || !networkInUse()) return;
    const core = manageCore();
    const banner = document.getElementById(NOTICE_ID);
    if (!core || !banner || !sheet.hidden) return;
    const accountId = currentAccountId();
    // Nothing to remember it against: a notice that cannot be remembered
    // would repeat, so it is not shown at all.
    if (!accountId) return;
    const count = restorableRows(manageRowsFor(core, listedAreas(areas))).length;
    if (count === 0) return;
    const key = NOTICE_KEY_PREFIX + accountId;
    if (noticeShown(key)) return;

    const title = document.getElementById(NOTICE_ID + '-title');
    if (title) {
      title.textContent = interpolate(
        STRINGS[count === 1 ? 'restore-notice-one' : 'restore-notice'],
        { count: String(count) },
      );
    }
    banner.classList.remove('hidden');
    markNoticeShown(key);
  }

  /** @returns {void} */
  function hideRestoreNotice() {
    document.getElementById(NOTICE_ID)?.classList.add('hidden');
  }

  // Two openers carry `data-downloads-open`: the layers menu's Downloaded
  // areas row, whose left half opens Saved › Downloads
  // (public/partials/_map_layers_downloads_row.html), and the account
  // menu's Downloads link (includes/_account_menu_items.html). The link is
  // an anchor to `/map/?downloads=open` so it works from every page; here,
  // on the map, it opens Saved › Downloads in place and closes its menu
  // instead. In the installed app, which hides the frame roundel, the Saved
  // tab reaches Downloads too (SNOW-1518).
  document.addEventListener('click', function (event) {
    var target = event.target instanceof Element ? event.target : null;
    var opener = target ? target.closest('[data-downloads-open]') : null;
    if (!opener) return;
    if (opener.tagName === 'A') event.preventDefault();
    var menu = opener.closest('details');
    if (menu) menu.removeAttribute('open');
    show();
  });

  /**
   * Open the sheet when the page was reached with `?downloads=open`, the
   * account menu's Downloads link from a page other than the map, and drop
   * the parameter so a reload or a shared link does not reopen it.
   *
   * @returns {void}
   */
  function _openFromUrl() {
    var url;
    try {
      url = new URL(window.location.href);
    } catch (_err) {
      return;
    }
    if (url.searchParams.get('downloads') !== 'open') return;
    url.searchParams.delete('downloads');
    try {
      window.history.replaceState(window.history.state, '', url.pathname + url.search + url.hash);
    } catch (_err) {
      // A sandboxed frame can refuse; the sheet still opens.
    }
    show();
  }

  // The CTA opens Saved › Downloads; the × is overlays.js's shared dismiss.
  document.getElementById(NOTICE_ID + '-open')?.addEventListener('click', function () {
    hideRestoreNotice();
    show();
  });

  // Only ``'complete'`` runs it now; every other state waits for
  // DOMContentLoaded.
  //
  // NOT the ``readyState === 'loading'`` idiom used elsewhere in this
  // codebase (``mutation_queue.js``'s ``_wireLifecycle``), which would be
  // wrong here and silently so. The parser sets ``readyState`` to
  // ``'interactive'`` BEFORE it runs deferred scripts, not after — so
  // during this file's own execution the state is ``'interactive'``, that
  // idiom takes its else branch, and the call fires immediately: before
  // ``map_basemap_downloads.js`` (a later deferred script) has published
  // the bridge ``adopt()`` needs. It would find no areas, mark nothing and
  // never run again, which is precisely the permanent no-op above.
  // DOMContentLoaded is the first moment every deferred script has run.
  if (document.readyState === 'complete') {
    _adoptLocalAreas();
    _openFromUrl();
  } else {
    document.addEventListener('DOMContentLoaded', _adoptLocalAreas);
    document.addEventListener('DOMContentLoaded', _openFromUrl);
  }

  /**
   * Hugo, 12 Nov 2026: open the sheet and Sync one area, as its row's Sync
   * does — the region control's "Sync it to add the Swiss map?" confirm.
   * SNOW-1518: opened as Saved › Downloads (``show()``), as every other
   * way in from outside Saved is, so Saved remembers the tab.
   *
   * @param {string} areaId
   * @returns {void}
   */
  function syncFromOutside(areaId) {
    show();
    // `syncRow` disables the control it was pressed from; the row's own
    // re-renders take that from `syncing`, so a detached stand-in is enough.
    // Started now: the sheet's open renders the row from `syncing`, as
    // syncing.
    syncRow(areaId, document.createElement('button'));
  }

  // SNOW-1516: the frame roundel's open state. SNOW-1518: saved_panel.js
  // paints it with the other Saved roundels, true while Saved shows
  // Downloads, so a tab switch moves the inversion and no two disagree.

  // SNOW-1518: Saved › Downloads' controller, for saved_panel.js.
  window.pwaDownloadsSheet = Object.freeze({
    open: open,
    close: close,
    isOpen: controller.isOpen,
  });

  // The operations other modules call. `open`, `toggle` and `sync` reach
  // the sheet as Saved › Downloads (`show`).
  window.pwaDownloadsManager = Object.freeze({
    open: show,
    toggle: toggle,
    refresh: render,
    sync: syncFromOutside,
  });
})();
