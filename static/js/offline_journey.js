/*
 * static/js/offline_journey.js — paint one panel per downloaded area on
 * /offline/ and static/offline.html (SNOW-1308).
 *
 * A reading layer over what `offline_audit.js` already collects. It takes
 * no storage walk of its own: the audit announces every collection as
 * `snowdesk:offline-readings` (and answers `pwaOfflineAudit.latest()`),
 * and this module paints from that — on load it asks the audit for one
 * read, so every panel is answered before anyone runs the check.
 *
 * The one reading the audit does not take is arithmetic, not storage:
 * whether every basemap tile an area's ground implies is in its bucket,
 * which `offline_journey_core.js`'s `tileReading` asks of
 * `pwaBasemapDownloadCore.blobFullyCached` over the bucket entries the
 * audit already listed. Where that core is absent (static/offline.html)
 * the reading is unknown, and the map stage says "Can't tell" rather than
 * guessing.
 *
 * ## Two controls per panel, both existing verbs
 *
 *   - **Sync now** — the audit's own (`pwaOfflineAudit.syncArea`), offered
 *     exactly where the report used to offer it: a host that can fetch,
 *     and an area whose tiles verify. A "Needs a refresh — tap to fix"
 *     verdict is the same control; on a page opened with `?sync=all` it
 *     runs the whole "Get ready for offline" instead. On a host that
 *     cannot fetch, the verdict links to `/offline/?sync=<id>`.
 *   - **Remove** — `pwaBasemapAreaRemoval.evict`, the removal the map's
 *     Manage downloads sheet uses, for a recorded area and an orphaned
 *     bucket alike. Offered only where that module and what it needs are
 *     loaded. Afterwards the audit re-reads storage, and the panels are
 *     repainted from what is actually there.
 *
 * ## Each area's last download (SNOW-1582)
 *
 * A panel ends on its area's "Last download": the latest run of its
 * download log (`log:download_runs`, read by the audit as `downloadRuns`),
 * each stage with its counts and every failed request by its kind and
 * path, a Copy for the whole entry, and up to four earlier runs folded
 * below. The panel is `id="area-<id>"`, and a page opened at that hash —
 * the map's "View log" — opens its log and brings it into view.
 *
 * ## No class strings, no innerHTML
 *
 * Every element is cloned from a `<template>` in the host
 * (templates/includes/_offline_journey.html, or its inline copy in
 * static/offline.html) and filled through `textContent` and attributes.
 * The classes live in the templates, where ds-lint reads them; the
 * fallback page's copy carries none and styles by attribute.
 */

(function () {
  'use strict';

  var ROOT_SELECTOR = '[data-offline-journey]';

  // English copy, for static/offline.html, where `pwaStrings` is absent —
  // and the fallback wherever a key is missing from the strings template.
  var FALLBACKS = {
    'verdict-ready': 'Ready for offline',
    'verdict-refresh': 'Needs a refresh — tap to fix',
    'verdict-open-map': 'Needs a refresh — open the map',
    'verdict-unknown': 'Can’t tell',
    // SNOW-1582: a panel that is only a failed download's log.
    'verdict-failed': 'Download failed',
    'stage-map': 'The map',
    'stage-conditions': 'Bulletins and weather',
    'stage-things': 'User data',
    'answer-yes': 'Yes',
    'answer-no': 'No',
    'answer-unknown': '—',
    'note-map-tiles': 'some of its map tiles are missing',
    'note-map-incomplete': 'what the map needs to draw it is incomplete',
    'note-map-missing': 'recorded as downloaded, but nothing is stored',
    'note-map-orphaned': 'an unfinished download taking up space — remove it',
    'note-map-unreadable': 'this device’s storage did not answer',
    'note-map-unverifiable': 'downloaded before the app recorded what an area needs',
    'note-map-tiles-unread': 'its map tiles could not be checked here',
    'note-conditions-stale': 'from %(day)s, an earlier day',
    'note-conditions-never': 'never saved',
    // SNOW-1379: the conditions stage's problem-terrain line.
    'line-problem-terrain': 'Problem terrain',
    'problem-terrain-count': '%(held)s of %(total)s days saved',
    // SNOW-1417: the conditions stage's tours and reports lines.
    'line-tours': 'SAC tours',
    'tours-count': '%(held)s of %(total)s saved',
    'line-reports': 'Community observations',
    'reports-count': '%(held)s of %(total)s saved',
    'note-things-unrecorded': 'not recorded yet — sync this area to list them',
    'note-things-none': 'None in this area',
    'note-things-other-account': 'saved by another account',
    'unnamed-trip': 'Unnamed trip',
    'unnamed-pin': 'Unnamed pin',
    'label-dropzone': '%(name)s (drop zone)',
    'label-custom': '%(name)s (area you drew)',
    'default-custom-name': 'Custom area %(n)s',
    sync: 'Sync now',
    'sync-label': 'Sync the bulletins and weather saved inside %(name)s',
    remove: 'Remove',
    'remove-label': 'Remove %(name)s from this device',
    // SNOW-1308 review: the Manage downloads sheet's own confirmation
    // (map_downloads_manager.js `confirm-remove`), word for word, so the
    // one removal asks the same question on both surfaces. The unsized form
    // is for an area with no recorded size — an unfinished download.
    'confirm-remove':
      'Remove the offline map for %(name)s? This frees %(size)s on this ' +
      'device. You can download it again whenever you like.',
    'confirm-remove-unsized':
      'Remove the offline map for %(name)s? You can download it again whenever you like.',
    // SNOW-1582: the Last download block.
    'log-title': 'Last download',
    'log-copy': 'Copy',
    'log-copied': 'Copied',
    'log-earlier': 'Earlier downloads',
    'log-summary': '%(outcome)s · %(kind)s · %(when)s',
    'log-outcome-ok': 'Finished',
    'log-outcome-failed': 'Download failed',
    'log-outcome-cancelled': 'Cancelled',
    'log-outcome-stopped': 'Stopped by the device',
    'log-outcome-running': 'Running',
    'log-run-region': 'Region',
    'log-run-custom': 'Area',
    'log-run-sync': 'Sync',
    'log-run-complete': 'Retry',
    'log-stage-plan': 'Planning',
    'log-stage-documents': 'Map documents',
    'log-stage-content-plan': 'List of bulletins, weather and your things',
    'log-stage-warm': 'Saving',
    'log-stage-base-layer': 'Overview map',
    'log-stage-verify': 'Checking',
    'log-stage-record': 'Recording the download',
    'log-stage-counts': '%(ok)s of %(planned)s',
    'log-stage-failed': '%(count)s failed',
    'log-kind-connection': 'No connection',
    'log-kind-server': 'Server error %(status)s',
    'log-kind-not-found': 'Not found on the server',
    'log-kind-storage': 'Storage full',
    'log-kind-stopped': 'Download stopped by the device',
    'log-kind-other': 'Other error %(status)s',
  };

  // Which note a stage's reason reads as.
  var MAP_NOTES = {
    tiles: 'note-map-tiles',
    incomplete: 'note-map-incomplete',
    missing: 'note-map-missing',
    orphaned: 'note-map-orphaned',
    unreadable: 'note-map-unreadable',
    unverifiable: 'note-map-unverifiable',
    'tiles-unread': 'note-map-tiles-unread',
  };
  var THINGS_NOTES = {
    unrecorded: 'note-things-unrecorded',
    'none-here': 'note-things-none',
    'other-account': 'note-things-other-account',
  };

  /**
   * The translated copy, or the English fallbacks.
   *
   * @returns {Record<string, string>}
   */
  function strings() {
    if (self.pwaStrings && typeof self.pwaStrings.read === 'function') {
      return self.pwaStrings.read('offline-journey-strings-template', FALLBACKS);
    }
    return FALLBACKS;
  }

  /**
   * One string, filled.
   *
   * @param {Record<string, string>} t
   * @param {string} key
   * @param {Record<string, string>} [values]
   * @returns {string}
   */
  function say(t, key, values) {
    var template = String(t[key] || FALLBACKS[key] || '');
    return template.replace(/%\((\w+)\)s/g, function (_m, name) {
      return values && Object.prototype.hasOwnProperty.call(values, name) ? values[name] : '';
    });
  }

  /**
   * The first element a template holds, cloned.
   *
   * @param {Document} doc
   * @param {string} id
   * @returns {HTMLElement|null}
   */
  function clone(doc, id) {
    var template = /** @type {HTMLTemplateElement|null} */ (doc.getElementById(id));
    if (!template || !template.content) return null;
    var first = template.content.firstElementChild;
    return first ? /** @type {HTMLElement} */ (first.cloneNode(true)) : null;
  }

  /**
   * Set one slot's text, by its data attribute.
   *
   * @param {HTMLElement} el
   * @param {string} attr
   * @param {string} text
   * @returns {HTMLElement|null}
   */
  function fillSlot(el, attr, text) {
    var slot = /** @type {HTMLElement|null} */ (el.querySelector('[' + attr + ']'));
    if (slot) slot.textContent = text;
    return slot;
  }

  /**
   * The day content was fetched on, as the downloads surfaces date it
   * (SNOW-1139's `pwaCachedStampCore.formatDay`), or its ISO date where
   * that core is absent (static/offline.html).
   *
   * @param {string|null} contentAt
   * @returns {string}
   */
  function contentDay(contentAt) {
    if (!contentAt) return '';
    var stamp = self.pwaCachedStampCore;
    if (stamp && typeof stamp.formatDay === 'function') {
      var day = stamp.formatDay(contentAt);
      if (day) return day;
    }
    return String(contentAt).slice(0, 10);
  }

  /**
   * A panel's label: its name, and its kind where that is not obvious.
   *
   * @param {Object} panel
   * @param {Record<string, string>} t
   * @returns {string}
   */
  function panelLabel(panel, t) {
    if (panel.kind === 'dropzone') return say(t, 'label-dropzone', { name: panel.name });
    if (panel.kind === 'custom') return say(t, 'label-custom', { name: panel.name });
    return panel.name;
  }

  /**
   * One stage row.
   *
   * @param {Document} doc
   * @param {string} id
   * @param {Object} stage
   * @param {string} note
   * @param {Record<string, string>} t
   * @returns {HTMLElement|null}
   */
  function renderStage(doc, id, stage, note, t) {
    var el = clone(doc, 'offline-journey-stage-template');
    if (!el) return null;
    el.setAttribute('data-journey-stage', id);
    el.setAttribute('data-journey-status', stage.status);
    fillSlot(el, 'data-journey-stage-label', say(t, 'stage-' + id));
    fillSlot(el, 'data-journey-stage-value', say(t, 'answer-' + stage.status));
    var noteEl = fillSlot(el, 'data-journey-stage-note', note);
    if (noteEl) noteEl.hidden = !note;
    var list = /** @type {HTMLElement|null} */ (el.querySelector('[data-journey-things]'));
    var rows = Array.isArray(stage.rows) ? stage.rows : [];
    if (list && rows.length) {
      rows.forEach(function (row) {
        var item = clone(doc, 'offline-journey-thing-template');
        if (!item) return;
        item.setAttribute('data-journey-thing', row.kind);
        item.setAttribute('data-journey-status', row.status);
        fillSlot(
          item,
          'data-journey-thing-name',
          row.name || say(t, row.kind === 'trip' ? 'unnamed-trip' : 'unnamed-pin'),
        );
        fillSlot(item, 'data-journey-thing-value', say(t, 'answer-' + row.status));
        list.appendChild(item);
      });
      list.hidden = false;
    }
    return el;
  }

  /**
   * The conditions stage's "Problem terrain" line (SNOW-1379): the days
   * of the feed the last sync saved that are still on the device, in the
   * stage's own list, as a thing is in its stage.
   *
   * @param {Document} doc
   * @param {HTMLElement} row The conditions stage row.
   * @param {{status: string, held: number, total: number}} line
   * @param {Record<string, string>} t
   * @returns {void}
   */
  function renderTerrainLine(doc, row, line, t) {
    renderCountLine(doc, row, line, t, 'problem-terrain');
  }

  /**
   * One counted line under the conditions stage: the problem-terrain days
   * (SNOW-1379), the SAC tours or the community reports (SNOW-1417). Its
   * name is the `line-<kind>` string and its count `<kind>-count`.
   *
   * @param {Document} doc
   * @param {HTMLElement} row The conditions stage row.
   * @param {{status: string, held: number, total: number}} line
   * @param {Record<string, string>} t
   * @param {'problem-terrain'|'tours'|'reports'} kind
   * @returns {void}
   */
  function renderCountLine(doc, row, line, t, kind) {
    var list = /** @type {HTMLElement|null} */ (row.querySelector('[data-journey-things]'));
    var item = clone(doc, 'offline-journey-thing-template');
    if (!list || !item) return;
    item.setAttribute('data-journey-thing', kind);
    item.setAttribute('data-journey-status', line.status);
    fillSlot(item, 'data-journey-thing-name', say(t, 'line-' + kind));
    fillSlot(
      item,
      'data-journey-thing-value',
      line.status === 'unknown'
        ? say(t, 'answer-unknown')
        : say(t, kind + '-count', { held: String(line.held), total: String(line.total) }),
    );
    list.appendChild(item);
    list.hidden = false;
  }

  /**
   * SNOW-1582: one line of a run — a name on the left, a value on the
   * right.
   *
   * @param {Document} doc
   * @param {string} hook The line's role: 'stage' or 'failure'.
   * @param {string} name
   * @param {string} value
   * @returns {HTMLElement|null}
   */
  function logLine(doc, hook, name, value) {
    var line = clone(doc, 'offline-journey-log-line-template');
    if (!line) return null;
    line.setAttribute('data-journey-log-line', hook);
    fillSlot(line, 'data-journey-log-line-name', name);
    fillSlot(line, 'data-journey-log-line-value', value);
    return line;
  }

  /**
   * SNOW-1582: one run of an area's download log — what it came to, then
   * each stage it reached, then every failure by its kind and path.
   *
   * @param {Document} doc
   * @param {Object} run A `LogRun` (offline_journey_core.js).
   * @param {Record<string, string>} t
   * @returns {HTMLElement|null}
   */
  function renderRun(doc, run, t) {
    var el = clone(doc, 'offline-journey-log-run-template');
    if (!el) return null;
    el.setAttribute('data-journey-log-run', run.outcome);
    fillSlot(
      el,
      'data-journey-log-run-summary',
      say(t, 'log-summary', {
        outcome: say(t, 'log-outcome-' + run.outcome) || run.outcome,
        kind: say(t, 'log-run-' + run.kind) || run.kind,
        when: runWhen(run.startedAt),
      }),
    );
    var stages = /** @type {HTMLElement|null} */ (el.querySelector('[data-journey-log-run-stages]'));
    if (stages) {
      run.stages.forEach(function (/** @type {any} */ stage) {
        var value = say(t, 'log-stage-counts', { ok: String(stage.ok), planned: String(stage.planned) });
        if (stage.failed > 0) value += ' · ' + say(t, 'log-stage-failed', { count: String(stage.failed) });
        if (stage.reason) value += ' · ' + stage.reason;
        var line = logLine(doc, 'stage', say(t, 'log-stage-' + stage.stage) || stage.stage, value);
        if (line) {
          line.setAttribute('data-journey-log-stage', stage.stage);
          stages.appendChild(line);
        }
      });
    }
    var failures = /** @type {HTMLElement|null} */ (el.querySelector('[data-journey-log-run-failures]'));
    if (failures) {
      run.failures.forEach(function (/** @type {any} */ failure) {
        var status = failure.status === null ? '' : String(failure.status);
        var kind = say(t, 'log-kind-' + failure.kind, { status: status }).trim() || failure.kind;
        var line = logLine(doc, 'failure', kind, failure.path);
        if (line) {
          line.setAttribute('data-journey-log-kind', failure.kind);
          failures.appendChild(line);
        }
      });
    }
    return el;
  }

  /**
   * SNOW-1582: when a run began, as the downloads surfaces date a day and
   * the clock time beside it.
   *
   * @param {string} startedAt
   * @returns {string}
   */
  function runWhen(startedAt) {
    if (!startedAt) return '';
    var day = contentDay(startedAt);
    var date = new Date(startedAt);
    if (isNaN(date.getTime())) return day;
    var hh = String(date.getHours()).padStart(2, '0');
    var mm = String(date.getMinutes()).padStart(2, '0');
    return day + ' ' + hh + ':' + mm;
  }

  /**
   * SNOW-1582: a panel's Last download block, or null for an area with no
   * log.
   *
   * @param {Document} doc
   * @param {Object} panel
   * @param {Record<string, string>} t
   * @returns {HTMLElement|null}
   */
  function renderLog(doc, panel, t) {
    if (!panel.log) return null;
    var block = clone(doc, 'offline-journey-log-template');
    if (!block) return null;
    block.setAttribute('data-journey-log-block', panel.id);
    fillSlot(block, 'data-journey-log-title', say(t, 'log-title'));
    var latest = /** @type {HTMLElement|null} */ (block.querySelector('[data-journey-log-latest]'));
    var run = renderRun(doc, panel.log.latest, t);
    if (latest && run) latest.appendChild(run);
    var copy = /** @type {HTMLButtonElement|null} */ (block.querySelector('[data-journey-log-copy]'));
    if (copy) {
      copy.textContent = say(t, 'log-copy');
      copy.setAttribute('data-journey-log-copy', panel.id);
      copy.setAttribute('data-journey-log-text', panel.log.latest.text);
    }
    var earlier = /** @type {HTMLElement|null} */ (block.querySelector('[data-journey-log-earlier]'));
    var list = /** @type {HTMLElement|null} */ (block.querySelector('[data-journey-log-earlier-list]'));
    if (earlier && list && panel.log.earlier.length) {
      fillSlot(earlier, 'data-journey-log-earlier-title', say(t, 'log-earlier'));
      panel.log.earlier.forEach(function (/** @type {any} */ older) {
        var el = renderRun(doc, older, t);
        if (el) list.appendChild(el);
      });
      earlier.hidden = false;
    }
    return block;
  }

  /**
   * SNOW-1582: the area a page's hash names — `#area-<id>`, the map's
   * View log — or '' for none.
   *
   * @returns {string}
   */
  function hashedArea() {
    var hash = (self.location && self.location.hash) || '';
    if (hash.indexOf('#area-') !== 0) return '';
    try {
      return decodeURIComponent(hash.slice('#area-'.length));
    } catch (_err) {
      return '';
    }
  }

  /**
   * SNOW-1582: open the log of the panel the hash names, and bring it into
   * view. Once per hash: a repaint after a sync does not scroll again.
   *
   * @param {HTMLElement} output
   * @param {{opened: string}} state
   * @returns {void}
   */
  function openHashed(output, state) {
    var areaId = hashedArea();
    if (!areaId) return;
    var panels = output.querySelectorAll('[data-journey-panel]');
    for (var i = 0; i < panels.length; i += 1) {
      var panel = /** @type {HTMLElement} */ (panels[i]);
      if (panel.getAttribute('data-journey-panel') !== areaId) continue;
      var block = /** @type {HTMLDetailsElement|null} */ (panel.querySelector('[data-journey-log-block]'));
      if (block) block.open = true;
      if (state.opened !== areaId && typeof panel.scrollIntoView === 'function') {
        panel.scrollIntoView({ block: 'start' });
      }
      state.opened = areaId;
      return;
    }
  }

  /**
   * Paint one panel.
   *
   * @param {Document} doc
   * @param {Object} panel From `buildPanels`.
   * @param {Record<string, string>} t
   * @param {{canRemove: boolean, mapUrl: string, offlineUrl: string,
   *   canFetch: boolean}} host
   * @returns {HTMLElement|null}
   */
  function renderPanel(doc, panel, t, host) {
    var el = clone(doc, 'offline-journey-panel-template');
    if (!el) return null;
    var label = panelLabel(panel, t);
    el.setAttribute('data-journey-panel', panel.id);
    // SNOW-1582: the anchor the map's View log opens.
    el.id = 'area-' + panel.id;
    el.setAttribute('data-journey-verdict-state', panel.verdict);
    fillSlot(el, 'data-journey-name', label);

    var verdictEl = /** @type {HTMLElement|null} */ (el.querySelector('[data-journey-verdict]'));
    if (verdictEl) {
      var text = say(t, 'verdict-' + panel.verdict);
      var fix = null;
      if (panel.verdict === 'open-map' && host.mapUrl) {
        fix = clone(doc, 'offline-journey-fix-link-template');
        if (fix) fix.setAttribute('href', host.mapUrl);
      } else if (panel.verdict === 'refresh' && panel.canSync) {
        fix = clone(doc, 'offline-journey-fix-button-template');
        if (fix) fix.setAttribute('data-journey-fix', panel.id);
      } else if (panel.verdict === 'refresh' && !host.canFetch && host.offlineUrl) {
        // The fallback page cannot fetch; the page that can is one link
        // away, and runs this area's Sync now on arrival (SNOW-951).
        fix = clone(doc, 'offline-journey-fix-link-template');
        if (fix) {
          fix.setAttribute('href', host.offlineUrl + '?sync=' + encodeURIComponent(panel.id));
        }
      }
      if (fix) {
        fix.textContent = text;
        verdictEl.appendChild(fix);
      } else {
        verdictEl.textContent = text;
      }
    }

    var stages = /** @type {HTMLElement|null} */ (el.querySelector('[data-journey-stages]'));
    // SNOW-1582: a log-only panel has no stages to answer — nothing of it
    // is on the device — and no control but its log's Copy.
    if (stages && panel.logOnly) stages.hidden = true;
    if (stages && !panel.logOnly) {
      var map = panel.stages.map;
      var mapNote = map.status === 'yes' ? '' : say(t, MAP_NOTES[map.reason] || '');
      var mapRow = renderStage(doc, 'map', map, mapNote, t);
      if (mapRow) stages.appendChild(mapRow);

      var conditions = panel.stages.conditions;
      var conditionsNote = '';
      if (conditions.reason === 'stale') {
        conditionsNote = say(t, 'note-conditions-stale', { day: contentDay(panel.contentAt) });
      } else if (conditions.reason === 'never') {
        conditionsNote = say(t, 'note-conditions-never');
      }
      var conditionsRow = renderStage(doc, 'conditions', conditions, conditionsNote, t);
      if (conditionsRow) {
        if (conditions.terrain) renderTerrainLine(doc, conditionsRow, conditions.terrain, t);
        if (conditions.tours) renderCountLine(doc, conditionsRow, conditions.tours, t, 'tours');
        if (conditions.reports) renderCountLine(doc, conditionsRow, conditions.reports, t, 'reports');
        stages.appendChild(conditionsRow);
      }

      var things = panel.stages.things;
      if (things) {
        var thingsNote = things.reason ? say(t, THINGS_NOTES[things.reason] || '') : '';
        var thingsRow = renderStage(doc, 'things', things, thingsNote, t);
        if (thingsRow) stages.appendChild(thingsRow);
      }
    }

    var sync = /** @type {HTMLButtonElement|null} */ (el.querySelector('[data-journey-sync]'));
    if (sync) {
      sync.hidden = !panel.canSync;
      sync.textContent = say(t, 'sync');
      sync.setAttribute('aria-label', say(t, 'sync-label', { name: label }));
      sync.setAttribute('data-journey-sync', panel.id);
    }
    var remove = /** @type {HTMLButtonElement|null} */ (el.querySelector('[data-journey-remove]'));
    if (remove) {
      remove.hidden = !host.canRemove || !!panel.logOnly;
      remove.textContent = say(t, 'remove');
      remove.setAttribute('aria-label', say(t, 'remove-label', { name: label }));
      remove.setAttribute('data-journey-remove', panel.id);
      remove.setAttribute('data-journey-confirm', confirmText(panel, label, t));
    }
    var logSlot = /** @type {HTMLElement|null} */ (el.querySelector('[data-journey-log]'));
    var log = renderLog(doc, panel, t);
    if (logSlot && log) {
      logSlot.appendChild(log);
      logSlot.hidden = false;
    }
    return el;
  }

  /**
   * The question Remove asks before it deletes anything — the Manage
   * downloads sheet's, naming the area and what it frees.
   *
   * @param {Object} panel
   * @param {string} label
   * @param {Record<string, string>} t
   * @returns {string}
   */
  function confirmText(panel, label, t) {
    var audit = self.pwaOfflineAuditCore;
    var size = panel.bytes > 0 && audit ? audit.formatBytes(panel.bytes) : '';
    return size
      ? say(t, 'confirm-remove', { name: label, size: size })
      : say(t, 'confirm-remove-unsized', { name: label });
  }

  /**
   * SNOW-1417: the community report ids the map's overlay cache holds —
   * the feed a download saved, read straight from IndexedDB (`pwaDb`,
   * `data:map_overlays`), because this page loads no map code.
   *
   * @returns {Promise<Set<string>|null>} Null when it could not be read.
   */
  function readReportIds() {
    var db = window.pwaDb;
    if (!db || typeof db.get !== 'function') return Promise.resolve(null);
    return Promise.resolve()
      .then(function () {
        return db.get('data:map_overlays', 'community_reports');
      })
      .then(function (row) {
        var features = row && row.geojson && row.geojson.features;
        if (!Array.isArray(features)) return row ? null : new Set();
        var ids = new Set();
        features.forEach(function (feature) {
          var id = feature && feature.properties && feature.properties.submission;
          if (id) ids.add(String(id));
        });
        return ids;
      })
      .catch(function () {
        return null;
      });
  }

  /**
   * Each area's tile reading, by id.
   *
   * @param {Object} readings
   * @returns {Record<string, boolean|null>}
   */
  function tileReadings(readings) {
    var core = self.pwaOfflineJourneyCore;
    var audit = self.pwaOfflineAuditCore;
    var out = {};
    if (!core || !audit || !readings) return out;
    var download = self.pwaBasemapDownloadCore || null;
    audit.chosenAreas(readings).forEach(function (area) {
      out[area.id] = core.tileReading(area, download);
    });
    return out;
  }

  /**
   * Whether this page can remove an area.
   *
   * @returns {boolean}
   */
  function canRemove() {
    var removal = self.pwaBasemapAreaRemoval;
    return !!(removal && typeof removal.available === 'function' && removal.available());
  }

  /**
   * SNOW-1415: write what each panel read back onto its area's record
   * (`verified`), so the header's connection panel can answer for the
   * area on pages that cannot read tiles. Not while a sync is running:
   * the readings are mid-change, and the settled re-read stamps them.
   * Only Yes and No are written (`verifiedFromStages`), so a host that
   * cannot read tiles leaves the map answer as it was.
   *
   * @param {Array<Object>} panels From `buildPanels`.
   * @param {Object} detail The audit's announcement.
   * @returns {void}
   */
  function stampVerified(panels, detail) {
    var core = self.pwaOfflineJourneyCore;
    var audit = self.pwaOfflineAudit;
    if (detail.running || !core || !audit || typeof audit.stampVerified !== 'function') return;
    var at = new Date().toISOString();
    var meta = document.querySelector('meta[name="pwa-user-id"]');
    var principal = (meta && meta.getAttribute('content')) || '';
    panels.forEach(function (panel) {
      if (panel.orphaned) return;
      var verified = core.verifiedFromStages(panel.stages, at, principal);
      if (verified) audit.stampVerified(panel.id, verified);
    });
  }

  /**
   * SNOW-1582: copy one run's whole log to the clipboard, and say so on
   * the control.
   *
   * @param {HTMLElement} button
   * @param {Record<string, string>} t
   * @returns {Promise<void>}
   */
  async function copyLog(button, t) {
    var text = button.getAttribute('data-journey-log-text') || '';
    var clipboard = navigator.clipboard;
    if (!text || !clipboard || typeof clipboard.writeText !== 'function') return;
    try {
      await clipboard.writeText(text);
      button.textContent = say(t, 'log-copied');
    } catch (_err) {
      // Nothing to undo: the control keeps saying Copy.
    }
  }

  /**
   * Bind one host.
   *
   * @param {HTMLElement} root
   * @returns {void}
   */
  function bind(root) {
    var doc = root.ownerDocument;
    var output = /** @type {HTMLElement|null} */ (root.querySelector('[data-journey-output]'));
    var empty = /** @type {HTMLElement|null} */ (root.querySelector('[data-journey-empty]'));
    var waiting = /** @type {HTMLElement|null} */ (root.querySelector('[data-journey-waiting]'));
    if (!output) return;
    var t = strings();
    var busy = false;
    var lastDetail = null;

    // SNOW-1417: the community report ids the map's overlay cache holds —
    // IndexedDB, not Cache Storage, so read beside the audit's readings.
    // Painted at once with the last ids read (none at first, which the core
    // reads as unread), then again when a fresh read differs. The latest
    // paint wins.
    var reportIds = null;
    var paintToken = 0;
    var sameIds = function (a, b) {
      if (!a || !b) return a === b;
      if (a.size !== b.size) return false;
      var same = true;
      a.forEach(function (id) {
        if (!b.has(id)) same = false;
      });
      return same;
    };
    var paint = function (detail) {
      var core = self.pwaOfflineJourneyCore;
      if (!core || !detail || !detail.readings) return;
      lastDetail = detail;
      paintWith(core, detail, Object.assign({}, detail.readings, { reportIds: reportIds }));
      var token = ++paintToken;
      readReportIds().then(function (ids) {
        if (token !== paintToken || sameIds(ids, reportIds)) return;
        reportIds = ids;
        paintWith(core, detail, Object.assign({}, detail.readings, { reportIds: reportIds }));
      });
    };

    var paintWith = function (core, detail, readings) {
      var panels = core.buildPanels(readings, t, {
        tiles: tileReadings(readings),
        origin: self.location ? self.location.origin : '',
        canFetch: !!detail.canFetch,
      });
      var host = {
        canRemove: canRemove(),
        canFetch: !!detail.canFetch,
        mapUrl: root.getAttribute('data-map-downloads-url') || '',
        offlineUrl: root.getAttribute('data-offline-url') || '',
      };
      output.textContent = '';
      panels.forEach(function (panel) {
        var el = renderPanel(doc, panel, t, host);
        if (el) output.appendChild(el);
      });
      if (waiting) waiting.hidden = true;
      if (empty) empty.hidden = panels.length > 0;
      setBusy(busy || !!detail.running);
      stampVerified(panels, detail);
      openHashed(output, hashState);
    };

    // SNOW-1582: which hash has been scrolled to, so a repaint does not
    // pull the page back to it.
    var hashState = { opened: '' };
    if (typeof self.addEventListener === 'function') {
      self.addEventListener('hashchange', function () {
        hashState.opened = '';
        openHashed(output, hashState);
      });
    }

    var setBusy = function (on) {
      var controls = output.querySelectorAll(
        '[data-journey-sync], [data-journey-remove], button[data-journey-fix]',
      );
      for (var i = 0; i < controls.length; i += 1) {
        /** @type {HTMLButtonElement} */ (controls[i]).disabled = on;
      }
    };

    var audit = function () {
      return self.pwaOfflineAudit;
    };

    var act = async function (work) {
      if (busy) return;
      busy = true;
      setBusy(true);
      try {
        await work();
      } catch (_err) {
        // The re-read below says what is true either way.
      } finally {
        busy = false;
      }
      if (lastDetail) setBusy(false);
    };

    var sync = function (areaId) {
      return act(async function () {
        var api = audit();
        if (!api) return;
        var detail = api.latest ? api.latest() : null;
        if (detail && detail.syncAllRequested) await api.syncAll();
        else await api.syncArea(areaId);
      });
    };

    var removeArea = function (areaId) {
      return act(async function () {
        var removal = self.pwaBasemapAreaRemoval;
        if (removal && typeof removal.evict === 'function') {
          await removal.evict([areaId]);
        }
        // Never trust the attempt: read storage again, and the panels
        // repaint from what is actually there.
        var api = audit();
        if (api && typeof api.refresh === 'function') await api.refresh();
      });
    };

    output.addEventListener('click', function (event) {
      var target = /** @type {HTMLElement} */ (event.target);
      if (!target || !target.closest) return;
      // SNOW-1582: Copy, on a panel's Last download.
      var copyButton = target.closest('[data-journey-log-copy]');
      if (copyButton) {
        copyLog(/** @type {HTMLElement} */ (copyButton), t);
        return;
      }
      var syncButton = target.closest('[data-journey-sync], button[data-journey-fix]');
      if (syncButton) {
        var id = syncButton.getAttribute('data-journey-sync') ||
          syncButton.getAttribute('data-journey-fix');
        if (id) sync(id);
        return;
      }
      var removeButton = target.closest('[data-journey-remove]');
      if (removeButton) {
        var removeId = removeButton.getAttribute('data-journey-remove');
        if (!removeId) return;
        // window.confirm, as the Manage downloads sheet asks it: the copy
        // names what goes and what it frees, so the choice is judged first.
        var question = removeButton.getAttribute('data-journey-confirm') || '';
        if (question && typeof window.confirm === 'function' && !window.confirm(question)) {
          return;
        }
        removeArea(removeId);
      }
    });

    doc.addEventListener('snowdesk:offline-readings', function (event) {
      paint(/** @type {CustomEvent} */ (event).detail);
    });

    var api = audit();
    if (!api || typeof api.latest !== 'function') return;
    var current = api.latest();
    if (current && current.readings) {
      paint(current);
    } else if (!current || !current.running) {
      // No read yet, and none on its way: ask for one. A run already in
      // flight (`?sync=`) announces its own readings when it lands.
      api.refresh();
    }
  }

  /**
   * Bind every host on the page.
   *
   * @returns {void}
   */
  function init() {
    var roots = document.querySelectorAll(ROOT_SELECTOR);
    for (var i = 0; i < roots.length; i += 1) {
      bind(/** @type {HTMLElement} */ (roots[i]));
    }
  }

  self.pwaOfflineJourney = Object.freeze({ init: init });

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
