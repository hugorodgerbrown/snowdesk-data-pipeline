/*
 * static/js/mutation_queue.js — Client mutation-queue surface (SNOW-376).
 *
 * Fills in the real queue behind the frozen ``window.pwaMutationQueue``
 * surface stubbed in SNOW-384 — no call-site changes required for any
 * existing adopter. Writes to the ``queue:mutations`` IndexedDB store
 * (SNOW-375, ``static/js/db.js``) and replays it with exponential backoff,
 * an ``Idempotency-Key`` header identical across every retry (server
 * contract: ``core/idempotency.py``), and Background Sync registration so
 * a queued mutation can still flush after the tab has closed (Android
 * Chromium; feature-detected — a no-op on browsers without
 * ``SyncManager``, e.g. iOS Safari).
 *
 * Ships ONLY the machinery. Scope decision (ticket comment): the existing
 * HTMX (``hx-post``) subscription/push call sites are NOT converted to JS
 * calls in this ticket — the real consumer is future field-observation
 * submission (SNOW-330).
 *
 * Row shape (``queue:mutations``, see docs/mutation-queue.md):
 *
 *   { id, idempotency_key, method, url, headers, body, created_at,
 *     attempts, status, next_attempt_at, principal }
 *
 *   status ∈ 'queued' | 'retry-scheduled' | 'failed'
 *   next_attempt_at — epoch ms; the row is eligible for replay once
 *   ``Date.now() >= next_attempt_at``.
 *   principal — the ``<meta name="pwa-user-id">`` value (or ``null`` for
 *   anonymous) at ENQUEUE time (SNOW-462). Stamped so a mutation queued
 *   by one account can never replay under a different one on the same
 *   browser — see "Account-change partitioning" below.
 *
 * Classification / backoff (static/js/mutation_queue_core.js):
 *
 *   - 2xx                              → success: delete the row.
 *   - {408, 429}, 5xx, network error    → retry: attempts += 1,
 *     next_attempt_at = now + backoffDelayMs(attempts)
 *     (2/4/8/…/256s, then capped at 300s from attempt 9).
 *     attempts >= MAX_ATTEMPTS (20) without a 2xx → 'failed', no
 *     further retry.
 *   - any other 4xx                     → 'failed' on the FIRST attempt,
 *     no further retry — the request itself is wrong, not the connection.
 *
 * A permanently failed row (either branch above) emits the critical
 * ``pwa.mutation.failed_permanent`` event, reveals the full-width
 * ``#mutation-queue-toast`` banner (``templates/includes/_toast_banner.html``),
 * and refreshes the nav sync badge into its error colouring.
 *
 * Drain triggers (mirrors static/js/telemetry.js's ``_wireLifecycle``):
 * ``online``, ``visibilitychange`` → visible, a periodic timer,
 * ``pagehide``, and immediately after ``enqueue`` when the app is using the
 * network. All of them funnel through one in-flight guard
 * (``_drainInFlight``) so concurrent triggers never double-POST the same
 * row, and through one connectivity guard in ``drain()`` so an offline
 * trigger cannot spend a row's retry budget on a POST that can only fail.
 *
 * SNOW-748: that guard asks ``_networkInUse()``, not ``navigator.onLine``.
 * The interface being up is only half the question — a mode the user forced
 * from the network menu's "Offline mode" row leaves ``onLine`` true, and
 * replaying a queued
 * mutation over a connection they asked the app not to spend is the same
 * defect as downloading tiles under it. A forced mode leaves the row
 * queued, which is the state the queue is built around.
 *
 * Public API — attached to ``window.pwaMutationQueue``:
 *
 *   enqueue(operation)            Persist one mutation to the queue,
 *                                  mint its Idempotency-Key, stamp the
 *                                  enqueue-time principal, emit
 *                                  ``pwa.mutation.enqueued``, drain
 *                                  immediately if online, and
 *                                  feature-detect a Background Sync
 *                                  registration.
 *   drain()                       Replay every eligible row. Emits
 *                                  ``pwa.mutation.drained`` with the
 *                                  REAL count of rows removed by a 2xx.
 *   markFailed(operation, reason) Caller-driven permanent-failure report
 *                                  (for a mutation attempted outside the
 *                                  queue). Emits
 *                                  ``pwa.mutation.failed_permanent`` and
 *                                  reveals the same toast + badge state
 *                                  as an internally-failed row.
 *   clear()                       Empty the entire ``queue:mutations``
 *                                  store and refresh the nav badge
 *                                  (SNOW-462) — used internally by the
 *                                  account-change reconcile below, and
 *                                  available to any other caller that
 *                                  needs to discard the whole queue.
 *
 * SNOW-1262 added four, without changing any of the above (the surface is
 * frozen — additive changes only):
 *
 *   list({kind})                  The current principal's rows, optionally
 *                                  of one ``kind``, as plain copies (no
 *                                  headers): ``{idempotency_key, kind,
 *                                  status, created_at, body, attempts,
 *                                  last_status, last_error}``.
 *   acknowledged(key)             The acknowledgement a successful replay
 *                                  of the row with this Idempotency-Key
 *                                  left (``{kind, uuid, at}``), or null.
 *   discard(key)                  Delete the current principal's row with
 *                                  this Idempotency-Key, refresh the badge.
 *   principal()                   The current principal, as stamped on a
 *                                  row (``null`` for anonymous).
 *
 * and ``enqueue`` takes two optional fields and resolves to the key:
 * ``idempotencyKey`` (the caller's own key, used instead of a minted one,
 * so a caller can tag its own state with it BEFORE the row exists) and
 * ``kind`` (a short name — ``'route-create'`` — a reader filters on, and
 * which makes a successful replay leave an acknowledgement in ``meta:app``;
 * see docs/mutation-queue.md). Every change to the set of rows — enqueue,
 * a drain pass, discard, clear — dispatches ``pwa:mutation-queue-changed``
 * on ``document``, so a surface listing rows can re-read them.
 *
 * ``operation`` is caller-supplied metadata describing the mutation (e.g.
 * ``{method: 'POST', url: '/account/', headers: {...}, body: '...'}``).
 * Callers must not include any of the PII keys the server-side telemetry
 * receiver blocks (``email``, ``ip``, ``token``, ``credential_id``) — the
 * same rule as every other ``window.pwaTelemetry.emit`` call site.
 *
 * Account-change partitioning (SNOW-462)
 * ---------------------------------------
 * Offline mutations carry no principal binding by default, so a browser
 * shared across a sign-out/sign-in — user A queues offline, signs out,
 * user B signs in before reconnect — could otherwise replay A's mutation
 * attributed to B. Defence in depth, two layers:
 *
 *   1. **Reconcile on load** — ``_reconcilePrincipal()`` runs first thing
 *      in ``_wireLifecycle()`` (fire-and-forget). It compares the current
 *      ``<meta name="pwa-user-id">`` principal against the last-seen one
 *      persisted in ``meta:app`` under the key ``mutations.principal``.
 *      On a mismatch it clears the ENTIRE queue (emitting
 *      ``pwa.mutation.discarded`` — ``reason: 'account_change'`` when a
 *      previous principal was recorded and genuinely differs, or
 *      ``reason: 'principal_uninitialised'`` when no ``mutations.principal``
 *      row existed yet — when at least one row was present) and persists
 *      the new principal.
 *   2. **Drain-guard** — ``_processRow()`` re-checks each row's stamped
 *      ``principal`` against the CURRENT principal immediately before
 *      replay; a mismatch deletes the row without a network request and
 *      emits ``pwa.mutation.discarded`` with ``reason:
 *      'principal_mismatch'``. This is the race backstop for the window
 *      between an account change and the next reconcile (e.g. a
 *      Background-Sync firing from the service worker — see
 *      ``static/js/sw.js``'s best-effort ``storedPrincipal`` guard, which
 *      discards silently and does NOT emit telemetry: it only runs with
 *      no tab open, so ``_postTelemetry``'s ``clients.matchAll`` is a
 *      guaranteed no-op there).
 *
 * Every method is defensive — wrapped in try/catch, optional chaining on
 * ``window.pwaTelemetry?.emit`` and guarded ``window.pwaDb`` access — so a
 * missing IndexedDB / telemetry module (this file loads on admin pages
 * too) or ``pwaDb.isResetRequired()`` can never break the caller's
 * mutation flow; the operation is simply not queued.
 */

(function () {
  'use strict';

  var STORE = 'queue:mutations';

  // Batch cap per drain pass — mirrors telemetry.js's BATCH_SIZE
  // convention so one drain trigger can't process an unbounded backlog in
  // a single synchronous run.
  var BATCH_SIZE = 50;

  // Periodic drain cadence — same 30s cadence as telemetry.js's flush
  // timer, only while the tab is visible (browsers throttle background
  // timers hard, same rationale as telemetry.js).
  var DRAIN_INTERVAL_MS = 30 * 1000;

  // Auto-dismiss the failure toast after 10s (ticket-resolved design
  // decision) — the "×" button and a fresh failure both also dismiss/
  // re-arm it.
  var TOAST_AUTO_DISMISS_MS = 10 * 1000;

  var TOAST_ID = 'mutation-queue-toast';
  // The event every change to the set of rows raises (SNOW-1262).
  var CHANGED_EVENT = 'pwa:mutation-queue-changed';
  var BADGE_SELECTOR = '[data-sync-badge]';

  // Matches _toast_banner.html's `duration-300` Tailwind class. The
  // `transitionend` listener is the primary signal that the slide-up has
  // finished; this is only the fallback for browsers/states where it
  // doesn't fire (e.g. the element was already mid-transition, or
  // `prefers-reduced-motion` short-circuits the animation).
  var TOAST_TRANSITION_MS = 300;

  // Drain-in-progress guard — mirrors telemetry.js's _flushInFlight so
  // overlapping triggers (online + visibilitychange + timer all firing
  // close together) can't double-POST the same row.
  var _drainInFlight = null;

  // Handle for the toast's auto-dismiss timer so a second failure while
  // the first toast is still showing resets the 10s window instead of
  // stacking timers.
  var _toastDismissTimer = null;

  // Handles for the in-progress dismiss transition, so a second dismiss
  // (or a fresh reveal) while one is already playing cancels the stale
  // listener/timer rather than piling up duplicates.
  var _toastHideFallbackTimer = null;
  var _toastHideTransitionEndHandler = null;

  /**
   * Best-effort telemetry emit — never throws.
   * @param {string} event
   * @param {object} [properties]
   */
  function emitTelemetry(event, properties) {
    try {
      window.pwaTelemetry?.emit(event, properties || {});
    } catch (_err) {
      // Ignore — telemetry must never break a mutation call site.
    }
  }

  /**
   * SNOW-748: true when the app is actually using the network — the interface
   * is up AND no offline mode is in force.
   *
   * ``pwa_offline.js`` owns the answer; ``navigator.onLine`` stays the
   * fallback for a page where that module has not run (this file loads on
   * admin pages too).
   *
   * @returns {boolean}
   */
  function _networkInUse() {
    var connectivity = window.pwaConnectivity;
    return connectivity ? connectivity.isOnline() : navigator.onLine !== false;
  }

  /**
   * The current principal — the ``<meta name="pwa-user-id">`` value read
   * via ``window.pwaDb.context().user_id``, normalised so an empty
   * string / ``undefined`` reads as ``null`` (anonymous), matching the
   * value a signed-out session stamps on a queued row. Guarded end to
   * end: returns ``null`` on any throw, or when ``window.pwaDb`` isn't
   * available at all (this file loads on admin pages too).
   * @returns {string|null}
   */
  function _currentPrincipal() {
    try {
      if (typeof window.pwaDb !== 'object') return null;
      var userId = window.pwaDb.context().user_id;
      return userId === undefined || userId === '' ? null : userId;
    } catch (_e) {
      return null;
    }
  }

  /**
   * Generate an idempotency key. ``crypto.randomUUID`` is available on
   * every browser this queue targets; the hex fallback mirrors
   * ``db.js``'s ``_randomHex`` for the rare runtime without it.
   * @returns {string}
   */
  function _mintIdempotencyKey() {
    try {
      if (typeof crypto !== 'undefined' && crypto.randomUUID) {
        return crypto.randomUUID();
      }
      var bytes = new Uint8Array(16);
      crypto.getRandomValues(bytes);
      var out = '';
      for (var i = 0; i < bytes.length; i++) {
        out += bytes[i].toString(16).padStart(2, '0');
      }
      return out;
    } catch (_e) {
      // No crypto at all — fall back to a low-entropy but still-unique-
      // enough value so the queue keeps working rather than throwing.
      return 'mut-' + Date.now().toString(16) + '-' + Math.floor(Math.random() * 1e9).toString(16);
    }
  }

  /**
   * SNOW-1262: whether a caller-supplied key is one the server will take —
   * a non-empty string no longer than core/idempotency.py's
   * ``MAX_KEY_LENGTH`` (128). Anything else is ignored and a key minted.
   * @param {*} key
   * @returns {boolean}
   */
  function _isUsableKey(key) {
    return typeof key === 'string' && key.length > 0 && key.length <= 128;
  }

  /**
   * SNOW-1262: tell any surface listing rows that the set has changed.
   * Queue-neutral, like the drain's own announcements: the reader filters.
   */
  function _announceChanged() {
    try {
      document.dispatchEvent(new CustomEvent(CHANGED_EVENT));
    } catch (_e) {
      // Non-fatal.
    }
  }

  // The toast's English copy (SNOW-1262): the fallback for the strings
  // ``<template>`` ``includes/_toast_banner.html`` renders, and the copy
  // itself on a page that loads no ``i18n_strings.js``.
  var TOAST_FALLBACKS = {
    failed: "Some changes couldn't be saved and won't be retried.",
    'route-discarded': 'A route drawn offline under another account was discarded.',
  };

  /**
   * The toast's translated copy, read on use rather than at load —
   * ``i18n_strings.js`` is a deferred script like this one.
   * @returns {{failed: string, 'route-discarded': string}}
   */
  function _strings() {
    try {
      if (self.pwaStrings) {
        return self.pwaStrings.read('mutation-queue-strings-template', TOAST_FALLBACKS);
      }
    } catch (_e) {
      // Fall through to the English copy.
    }
    return TOAST_FALLBACKS;
  }

  // -------------------------------------------------------------------
  // Toast (full-width, top-of-page — templates/includes/_toast_banner.html)
  // -------------------------------------------------------------------

  function _toastEl() {
    try {
      return document.getElementById(TOAST_ID);
    } catch (_e) {
      return null;
    }
  }

  /**
   * Cancel any in-progress dismiss transition — its `transitionend`
   * listener and fallback timer — without touching the element's classes.
   * Called before both a fresh reveal and a fresh hide so repeated calls
   * never leave stale listeners/timers behind.
   */
  function _cancelToastHideTransition(el) {
    if (_toastHideFallbackTimer) {
      clearTimeout(_toastHideFallbackTimer);
      _toastHideFallbackTimer = null;
    }
    if (_toastHideTransitionEndHandler) {
      try {
        el?.removeEventListener('transitionend', _toastHideTransitionEndHandler);
      } catch (_e) {
        // Non-fatal.
      }
      _toastHideTransitionEndHandler = null;
    }
  }

  /**
   * Reveal the permanent-failure toast and (re)arm its 10s auto-dismiss
   * timer. Uses a Tailwind class toggle (not custom CSS) for the
   * slide-down reveal: remove ``hidden`` first, force a layout flush so
   * the browser doesn't collapse the ``hidden``-removal and the
   * transform/opacity flip into the same frame (which would skip the
   * transition entirely), then flip the transform/opacity classes.
   *
   * SNOW-1262: the same banner carries a second message — a route drawn
   * offline under another account was discarded — so the body is written
   * on every reveal, the failure line by default.
   *
   * @param {string} [message] The line to show; the failure line if omitted.
   */
  function _revealToast(message) {
    try {
      var el = _toastEl();
      if (!el) return;
      var body = el.querySelector('[data-toast-body]');
      if (body) body.textContent = message || _strings().failed;
      // A reveal always wins over an in-progress dismiss.
      _cancelToastHideTransition(el);
      el.classList.remove('hidden');
      el.offsetWidth; // force layout — see comment above.
      el.classList.remove('-translate-y-full', 'opacity-0');
      el.classList.add('translate-y-0', 'opacity-100');
      if (_toastDismissTimer) clearTimeout(_toastDismissTimer);
      _toastDismissTimer = setTimeout(_hideToast, TOAST_AUTO_DISMISS_MS);
    } catch (_e) {
      // Non-fatal — a broken toast must never break the mutation flow.
    }
  }

  /**
   * Dismiss the toast — played from both the "×" button and the 10s
   * auto-dismiss timer. The reveal and dismiss are symmetric: this plays
   * the slide-up/fade-out transition FIRST, and only adds ``hidden``
   * (display:none) once that transition has actually finished — via a
   * ``transitionend`` listener, with a ``setTimeout`` fallback matching
   * the template's ``duration-300`` in case ``transitionend`` never fires
   * (browser quirk, or the element was already mid-transition). Flipping
   * both class changes in the same tick — as an earlier version of this
   * function did — collapses the animation to nothing; ``hidden`` sets
   * ``display: none`` immediately, so the browser never gets a frame in
   * which to render the transform/opacity in flight.
   */
  function _hideToast() {
    try {
      var el = _toastEl();
      if (_toastDismissTimer) {
        clearTimeout(_toastDismissTimer);
        _toastDismissTimer = null;
      }
      if (!el || el.classList.contains('hidden')) return;
      _cancelToastHideTransition(el);

      el.classList.remove('translate-y-0', 'opacity-100');
      el.classList.add('-translate-y-full', 'opacity-0');

      var finish = function () {
        _cancelToastHideTransition(el);
        el.classList.add('hidden');
      };
      _toastHideTransitionEndHandler = finish;
      el.addEventListener('transitionend', finish);
      _toastHideFallbackTimer = setTimeout(finish, TOAST_TRANSITION_MS + 50);
    } catch (_e) {
      // Non-fatal.
    }
  }

  function _wireToast() {
    try {
      var el = _toastEl();
      if (!el) return;
      el.querySelector('[data-action="dismiss"]')?.addEventListener('click', _hideToast);
    } catch (_e) {
      // Non-fatal — markup may be absent on pages that don't include the
      // partial (e.g. admin).
    }
  }

  // -------------------------------------------------------------------
  // Nav sync badge (templates/includes/nav.html [data-sync-badge])
  // -------------------------------------------------------------------

  /**
   * Refresh the nav badge from the live ``queue:mutations`` depth: text
   * shows the non-``failed`` count (singular/plural), hidden entirely
   * when that count is zero, coloured into the status-error tokens when
   * any row in the store has failed.
   * @returns {Promise<void>}
   */
  async function _updateBadge() {
    try {
      var el = document.querySelector(BADGE_SELECTOR);
      if (!el) return;
      if (typeof window.pwaDb !== 'object' || window.pwaDb.isResetRequired()) {
        el.classList.add('hidden');
        el.classList.remove('inline-flex');
        return;
      }
      var rows = (await window.pwaDb.getAll(STORE)) || [];
      var pending = rows.filter(function (r) {
        return r.status !== 'failed';
      });
      var anyFailed = rows.some(function (r) {
        return r.status === 'failed';
      });
      if (pending.length === 0) {
        el.classList.add('hidden');
        el.classList.remove('inline-flex');
        return;
      }
      // i18n: English-only pre-launch (docs/i18n.md) — plain JS string,
      // not wrapped, matching every other dynamically-generated JS
      // string in the PWA layer today.
      el.textContent =
        pending.length === 1 ? '1 change queued' : pending.length + ' changes queued';
      // SNOW-445: swap `hidden` for `inline-flex` so the two display utilities
      // are never both present (which would otherwise leak an empty pill).
      el.classList.remove('hidden');
      el.classList.add('inline-flex');
      if (anyFailed) {
        el.classList.remove('bg-tag', 'text-text-3', 'border-border');
        el.classList.add('bg-status-error-bg', 'text-status-error-text', 'border-status-error-text');
      } else {
        el.classList.remove('bg-status-error-bg', 'text-status-error-text', 'border-status-error-text');
        el.classList.add('bg-tag', 'text-text-3', 'border-border');
      }
    } catch (_e) {
      // Non-fatal — a badge refresh failure must never break the queue.
    }
  }

  // -------------------------------------------------------------------
  // Background Sync registration (feature-detected)
  // -------------------------------------------------------------------

  /**
   * Register the shared Background Sync tag so Android Chromium can
   * replay the queue even after every tab has closed. Wrapped end-to-end
   * in a promise chain that swallows every rejection — browsers without
   * ``SyncManager`` (notably iOS Safari) simply skip this with no error,
   * relying entirely on the page-lifecycle drain triggers instead.
   */
  function _registerBackgroundSync() {
    try {
      if (!('serviceWorker' in navigator)) return;
      var tag = window.pwaMutationQueueCore ? window.pwaMutationQueueCore.SYNC_TAG : 'mutation-queue';
      navigator.serviceWorker.ready
        .then(function (registration) {
          if ('sync' in registration) {
            return registration.sync.register(tag);
          }
          return undefined;
        })
        .catch(function () {
          // Feature not supported, or registration failed transiently —
          // the lifecycle drain triggers are the fallback path either way.
        });
    } catch (_e) {
      // Non-fatal.
    }
  }

  // -------------------------------------------------------------------
  // Row processing
  // -------------------------------------------------------------------

  /**
   * Mark a row (and, separately, any caller-supplied operation metadata)
   * as permanently failed: persist ``status: 'failed'``, emit the
   * critical telemetry event, reveal the toast, and refresh the badge.
   *
   * @param {object} row The stored queue row.
   * @param {string} reason Short machine-identifier for the failure.
   */
  async function _markRowFailed(row, reason) {
    // `status: 'failed'` is stamped by core's `nextRowState` for the drain
    // path; re-asserted here because `markFailed()` (the caller-driven
    // report for a mutation attempted outside the queue) does not go
    // through it.
    var updated = Object.assign({}, row, { status: 'failed' });
    try {
      // SNOW-1262: not if the other drain has already landed it — then
      // there is no failure to report.
      if (!(await _writeBack(updated))) return false;
    } catch (_e) {
      // Non-fatal — still surface the failure below even if the write
      // itself couldn't be persisted.
    }
    emitTelemetry('pwa.mutation.failed_permanent', {
      method: row.method,
      url: row.url,
      idempotency_key: row.idempotency_key,
      attempts: updated.attempts,
      reason: reason,
    });
    // Generic DOM signal so a consumer can undo its optimistic UI for the
    // failed mutation (SNOW-479: favourites.js drops the pending pin when a
    // queued create is permanently rejected, e.g. the 409 at the favourites
    // cap). Kept queue-neutral — the payload names the row, consumers filter.
    try {
      document.dispatchEvent(
        new CustomEvent('pwa:mutation-failed-permanent', {
          // SNOW-1262 added the row's kind, key and what the server said.
          detail: {
            method: row.method,
            url: row.url,
            reason: reason,
            kind: row.kind || null,
            idempotency_key: row.idempotency_key,
            status: updated.last_status === undefined ? null : updated.last_status,
            error: updated.last_error === undefined ? null : updated.last_error,
          },
        }),
      );
    } catch (_e) {
      // Non-fatal — the toast + badge below are the primary user signal.
    }
    _revealToast();
    _updateBadge().catch(function () {});
    return true;
  }

  /**
   * Write a replayed row back — rescheduled or failed — unless it has gone
   * meanwhile (SNOW-1262).
   *
   * Two drains can hold the same row: this page's and the service worker's
   * (or another tab's). A ``put`` is an upsert by id, so a drain that read
   * the row, lost the race and wrote its stale answer back RE-CREATED a row
   * the winner had already replayed and deleted — a ghost "failed" or
   * "waiting" route the server already has. So the acknowledgement is
   * checked first (the winner writes it before deleting), and then the row
   * is re-read and written in ONE readwrite transaction (``readModifyWrite``),
   * which the browser serialises against every other connection: absent
   * means gone, and nothing is written.
   *
   * @param {object} row The row to write.
   * @returns {Promise<boolean>} Whether it was written.
   */
  async function _writeBack(row) {
    if (row.idempotency_key && (await acknowledged(row.idempotency_key))) return false;
    var written = false;
    await window.pwaDb.readModifyWrite(STORE, row.id, function (current) {
      if (current === undefined) return undefined;
      written = true;
      return row;
    });
    return written;
  }

  /**
   * Replay one eligible row. Returns
   * ``'success' | 'failed' | 'retry' | 'discarded' | 'gone'`` describing the
   * outcome so ``drain()`` can count real successes — a ``'discarded'``
   * row never left this device, so it must not count as either.
   *
   * ``'gone'`` (SNOW-1262): another drain replayed and deleted the row
   * while this one was waiting on its answer; nothing was written back.
   *
   * @param {object} row
   * @returns {Promise<'success'|'failed'|'retry'|'discarded'|'gone'>}
   */
  async function _processRow(row) {
    // SNOW-462 drain-guard: the row's enqueue-time principal must still
    // match the current one — the race backstop for the window between
    // an account change and the next reconcile (see _reconcilePrincipal
    // and the module header's "Account-change partitioning" section).
    if (row.principal !== _currentPrincipal()) {
      try {
        await window.pwaDb.delete(STORE, row.id);
      } catch (_e) {
        // Non-fatal — still report the discard below even if the delete
        // itself couldn't be persisted.
      }
      emitTelemetry('pwa.mutation.discarded', {
        method: row.method,
        url: row.url,
        idempotency_key: row.idempotency_key,
        reason: 'principal_mismatch',
      });
      // SNOW-1262: a discarded route is work the user believes they did.
      _tellDiscarded([row]);
      return 'discarded';
    }

    var core = window.pwaMutationQueueCore;
    if (!core) {
      // The shared helper script didn't load — treat as a transient
      // condition rather than guessing at classification logic here.
      return 'retry';
    }

    var headers = Object.assign({}, row.headers || {}, {
      // Identical value across every replay of this row — the server-side
      // contract (core/idempotency.py) relies on that to deduplicate.
      'Idempotency-Key': row.idempotency_key,
    });

    var outcome;
    var status = null;
    var body = null;
    try {
      var response = await fetch(row.url, {
        method: row.method,
        headers: headers,
        body: row.body != null ? row.body : undefined,
      });
      status = response.status;
      // SNOW-1262: read for three things — a created route's uuid (the
      // acknowledgement below), a refusal's ``error`` (kept on the row),
      // and the idempotency middleware's in-flight 409, which is a retry.
      body = await response.json().catch(function () {
        return null;
      });
      outcome = core.classifyStatus(
        response.status,
        row.done_statuses,
        body && typeof body.error === 'string' ? body.error : null,
      );
    } catch (_networkErr) {
      outcome = 'retry';
    }

    // SNOW-617: the transition itself is core's, not this file's — see
    // `nextRowState`. This function keeps only the IO around it.
    // SNOW-1262: with the response's status and error recorded on the row.
    var now = Date.now();
    var transition = core.nextRowState(
      row,
      outcome,
      now,
      core.failureDetail ? core.failureDetail(status, body) : undefined,
    );

    if (transition.action === 'delete') {
      // SNOW-1262: acknowledge BEFORE deleting, so no reader ever finds
      // neither the row nor its acknowledgement — "never sent" — for a
      // mutation that landed. The worker's drain does the same.
      var ack = core.ackRecord ? core.ackRecord(row, body, now) : null;
      if (ack) {
        try {
          await window.pwaDb.put('meta:app', ack);
        } catch (_e) {
          // Non-fatal: the reader falls back to "keep the draft and its
          // key", and the server's 24 h replay window covers a re-save.
        }
      }
      await window.pwaDb.delete(STORE, row.id);
      return 'success';
    }
    if (transition.action === 'fail') {
      // SNOW-1262: a row the other drain landed meanwhile is neither.
      return (await _markRowFailed(transition.row, transition.reason)) ? 'failed' : 'gone';
    }
    return (await _writeBack(transition.row)) ? 'retry' : 'gone';
  }

  // -------------------------------------------------------------------
  // Public surface
  // -------------------------------------------------------------------

  /**
   * Enqueue one mutation. Mints a fresh Idempotency-Key, persists the row,
   * drains immediately when online, and feature-detects a Background
   * Sync registration for the offline/tab-closed case.
   *
   * @param {object} [operation] Caller-supplied mutation descriptor:
   *   ``{method, url, headers, body, doneStatuses, idempotencyKey, kind}``.
   *   ``method`` defaults to ``'POST'``. SNOW-1132: ``doneStatuses`` is an
   *   optional list of response codes that mean the mutation is already
   *   applied (a 404 on a delete); the drain treats them as success.
   *   SNOW-1262: ``idempotencyKey`` is the caller's own key (minted here
   *   when absent or unusable); a row with that key already queued is not
   *   queued twice. ``kind`` names what the row is for a reader of
   *   ``list()``, and makes a successful replay leave an acknowledgement.
   * @returns {Promise<?string>} The row's Idempotency-Key, or null when
   *   nothing was queued (no IndexedDB, or Reset Required). Callers from
   *   before SNOW-1262 ignore it.
   */
  async function enqueue(operation) {
    var op = operation || {};
    // SNOW-1262: the body and headers stay out of the event. A drawn
    // route's body runs to thousands of points — past the telemetry
    // receiver's 32 KiB batch cap — and the headers carry a CSRF token.
    emitTelemetry('pwa.mutation.enqueued', _telemetryProps(op));
    try {
      if (typeof window.pwaDb !== 'object' || window.pwaDb.isResetRequired()) {
        return null;
      }
      var key = _isUsableKey(op.idempotencyKey) ? op.idempotencyKey : _mintIdempotencyKey();
      if (_isUsableKey(op.idempotencyKey)) {
        var existing = (await window.pwaDb.getAll(STORE)) || [];
        var already = existing.some(function (r) {
          return r.idempotency_key === key;
        });
        if (already) return key;
      }
      var row = {
        idempotency_key: key,
        method: (op.method || 'POST').toUpperCase(),
        url: op.url,
        headers: op.headers || {},
        body: op.body !== undefined ? op.body : null,
        created_at: new Date().toISOString(),
        attempts: 0,
        status: 'queued',
        next_attempt_at: Date.now(),
        principal: _currentPrincipal(),
        done_statuses: Array.isArray(op.doneStatuses) ? op.doneStatuses.slice() : [],
        kind: typeof op.kind === 'string' && op.kind ? op.kind : null,
      };
      await window.pwaDb.put(STORE, row);
      await _updateBadge();
      _announceChanged();
      if (_networkInUse()) {
        drain().catch(function () {});
      }
      _registerBackgroundSync();
      return key;
    } catch (_e) {
      // Non-fatal — enqueue must never throw for the caller.
      return null;
    }
  }

  /**
   * The enqueue event's properties: the operation minus its body, headers
   * and key (SNOW-1262 — see ``enqueue``).
   * @param {object} op
   * @returns {object}
   */
  function _telemetryProps(op) {
    var props = {};
    Object.keys(op).forEach(function (name) {
      if (name === 'body' || name === 'headers' || name === 'idempotencyKey') return;
      props[name] = op[name];
    });
    return props;
  }

  /**
   * Drain every eligible row, replaying it with its identical
   * Idempotency-Key. Serialised — a call while one is already in flight
   * returns the same promise so concurrent triggers can't double-POST.
   *
   * @returns {Promise<void>}
   */
  function drain() {
    // Offline-integrity: don't replay to the network while offline — the
    // POST can only fail, and each failure classifies as 'retry', spends one
    // of the row's MAX_ATTEMPTS and lengthens its backoff. Rows stay queued;
    // the ``online`` lifecycle trigger drains them on reconnect. Mirrors
    // telemetry.js's flush() guard and the connectivity check enqueue()
    // already makes before its own drain.
    if (!_networkInUse()) {
      return Promise.resolve();
    }
    if (_drainInFlight) return _drainInFlight;
    _drainInFlight = (async () => {
      var drained = 0;
      var touched = 0;
      var routesLanded = false;
      try {
        if (typeof window.pwaDb !== 'object' || window.pwaDb.isResetRequired()) {
          return;
        }
        var core = window.pwaMutationQueueCore;
        // SNOW-617: read every row and let core pick the batch, rather
        // than reading the oldest BATCH_SIZE and filtering those. A
        // permanently-failed row is never deleted — the nav badge's error
        // state is defined on its presence (docs/mutation-queue.md) — so
        // under the old order BATCH_SIZE failed rows at the head of the
        // store occupied every slot in every pass, and each eligible row
        // behind them starved indefinitely, with no error and no telemetry
        // to say why. Unbounded read matches `_updateBadge`, which already
        // does one.
        var rows = (await window.pwaDb.getAll(STORE)) || [];
        var now = Date.now();
        var eligible = core
          ? core.selectDrainBatch(rows, now, BATCH_SIZE)
          : rows.filter(function (row) {
              return row.status !== 'failed';
            }).slice(0, BATCH_SIZE);
        for (const row of eligible) {
          // Sequential, not parallel — keeps replay order stable and
          // avoids concurrent writes to the same store racing each other.
          var result = await _processRow(row);
          touched += 1;
          if (result === 'success') {
            drained += 1;
            if (row.kind === 'route-create') routesLanded = true;
          }
        }
      } catch (_e) {
        // Non-fatal — a drain failure must never break the caller.
      } finally {
        emitTelemetry('pwa.mutation.drained', { count: drained });
        // SNOW-479: once ≥1 row synced we are online and server state has
        // moved, so tell the map to refetch the overlays that draw it. The
        // favourites announcement is what replaces an offline-created pin's
        // synthetic "pending" marker with the authoritative server pin; the
        // reports one is what puts a filed field observation onto the
        // community-reports layer, which nothing else did — an accepted
        // report was listed in its panel and absent from the map until the
        // page was reloaded.
        //
        // Both are deliberately fired for ANY successful drain rather than
        // being matched to what actually replayed: this queue carries no
        // per-operation kind, and map.js's listeners are gated on their own
        // overlay being loaded and eligible, so the wrong-kind case costs one
        // cheap refetch and never a wrong picture. Matching would mean
        // teaching the queue what its rows mean, which is the coupling the
        // queue exists to avoid.
        //
        // SNOW-1262: and the routes one, so a route drawn offline turns from
        // the panel's "Waiting to sync" row and the map's plain line into
        // the route itself. Fired, like the other two, for any successful
        // drain; flagged as an upload only when a route-create row landed,
        // because that is the one write map.js re-reads later for its
        // terrain (see routes.js's announceRoutesChanged).
        if (drained > 0) {
          for (const name of [
            'snowdesk:favourites-changed',
            'snowdesk:reports-changed',
            'snowdesk:routes-changed',
          ]) {
            try {
              var detail = name === 'snowdesk:routes-changed' && routesLanded ? { uploaded: true } : null;
              document.dispatchEvent(new CustomEvent(name, { detail: detail }));
            } catch (_e2) {
              // Non-fatal — the drain itself already succeeded.
            }
          }
        }
        _drainInFlight = null;
        _updateBadge().catch(function () {});
        if (touched > 0) _announceChanged();
      }
    })();
    return _drainInFlight;
  }

  /**
   * Caller-driven permanent-failure report for a mutation attempted
   * outside the queue. Emits the critical ``pwa.mutation.failed_permanent``
   * event and surfaces the same toast + badge state as an internally
   * failed row.
   *
   * @param {object} [operation] Caller-supplied mutation descriptor.
   * @param {string} [reason] Short machine-identifier for the failure.
   * @returns {Promise<void>}
   */
  async function markFailed(operation, reason) {
    emitTelemetry('pwa.mutation.failed_permanent', {
      ...(operation || {}),
      reason: reason || 'unknown',
    });
    _revealToast();
    await _updateBadge().catch(function () {});
  }

  /**
   * Empty the entire ``queue:mutations`` store and refresh the nav
   * badge. Guarded/non-fatal — used internally by
   * ``_reconcilePrincipal()`` on an account change, and available to any
   * other caller that needs to discard the whole queue outright.
   *
   * @returns {Promise<void>}
   */
  async function clear() {
    try {
      if (typeof window.pwaDb !== 'object' || window.pwaDb.isResetRequired()) {
        return;
      }
      await window.pwaDb.clear(STORE);
      await _updateBadge();
      _announceChanged();
    } catch (_e) {
      // Non-fatal — clear() must never throw for the caller.
    }
  }

  // -------------------------------------------------------------------
  // SNOW-1262: reading the queue, and the acknowledgements it leaves.
  // -------------------------------------------------------------------

  /**
   * The current principal's rows, optionally of one kind, as plain copies
   * without their headers (which carry a CSRF token no reader needs).
   * Principal-scoped like every other read of user data on the device: a
   * row another account queued is never listed, even in the moment before
   * the reconcile discards it.
   *
   * @param {{kind?: string}} [filter]
   * @returns {Promise<Array<object>>} Oldest first; empty on any failure.
   */
  async function list(filter) {
    try {
      if (typeof window.pwaDb !== 'object' || window.pwaDb.isResetRequired()) return [];
      var kind = filter && filter.kind;
      var principal = _currentPrincipal();
      var rows = (await window.pwaDb.getAll(STORE)) || [];
      return rows
        .filter(function (r) {
          return r.principal === principal && (!kind || r.kind === kind);
        })
        .map(function (r) {
          return {
            idempotency_key: r.idempotency_key,
            kind: r.kind || null,
            status: r.status,
            created_at: r.created_at,
            body: r.body,
            attempts: r.attempts,
            last_status: r.last_status === undefined ? null : r.last_status,
            last_error: r.last_error === undefined ? null : r.last_error,
          };
        });
    } catch (_e) {
      return [];
    }
  }

  /**
   * The acknowledgement the successful replay of ``key``'s row left, or
   * null — never replayed, not a ``kind`` row, pruned, or unreadable.
   *
   * @param {string} key An Idempotency-Key.
   * @returns {Promise<?{kind: string, uuid: ?string, at: number}>}
   */
  async function acknowledged(key) {
    try {
      if (!key || typeof window.pwaDb !== 'object' || window.pwaDb.isResetRequired()) return null;
      var prefix = window.pwaMutationQueueCore ? window.pwaMutationQueueCore.ACK_KEY_PREFIX : 'mutations.ack:';
      var record = await window.pwaDb.get('meta:app', prefix + key);
      return record && record.value ? record.value : null;
    } catch (_e) {
      return null;
    }
  }

  /**
   * Delete the current principal's row with this key — the user throwing
   * away a mutation that failed for good — and refresh the badge.
   *
   * @param {string} key An Idempotency-Key.
   * @returns {Promise<boolean>} Whether a row was deleted.
   */
  async function discard(key) {
    try {
      if (!key || typeof window.pwaDb !== 'object' || window.pwaDb.isResetRequired()) return false;
      var principal = _currentPrincipal();
      var rows = (await window.pwaDb.getAll(STORE)) || [];
      var gone = false;
      for (const r of rows) {
        if (r.idempotency_key !== key || r.principal !== principal) continue;
        await window.pwaDb.delete(STORE, r.id);
        gone = true;
      }
      if (gone) {
        await _updateBadge();
        _announceChanged();
      }
      return gone;
    } catch (_e) {
      return false;
    }
  }

  /**
   * Tell the user that rows they were waiting on were discarded because
   * the account changed (SNOW-1262). Only a route drawn offline has a line
   * of its own today; any other kind is the queue's business alone.
   *
   * @param {Array<object>} rows The discarded rows (or ``{kind}`` stubs).
   */
  function _tellDiscarded(rows) {
    var routes = rows.some(function (r) {
      return r && r.kind === 'route-create';
    });
    if (routes) _revealToast(_strings()['route-discarded']);
  }

  /**
   * Show, then delete, the notice the worker's drain guard leaves when it
   * discards a ``kind`` row with no page open (SNOW-1262), and prune every
   * acknowledgement past its week.
   *
   * @returns {Promise<void>}
   */
  async function _readNoticesAndPrune() {
    var core = window.pwaMutationQueueCore;
    if (!core) return;
    var records = (await window.pwaDb.getAll('meta:app')) || [];
    var now = Date.now();
    for (const record of records) {
      if (record.key === core.DISCARD_NOTICE_KEY) {
        var kinds = (record.value && record.value.kinds) || [];
        _tellDiscarded(
          kinds.map(function (k) {
            return { kind: k };
          }),
        );
        await window.pwaDb.delete('meta:app', record.key);
      } else if (core.ackExpired(record, now)) {
        await window.pwaDb.delete('meta:app', record.key);
      }
    }
  }

  // -------------------------------------------------------------------
  // Account-change reconcile (SNOW-462) — see the module header's
  // "Account-change partitioning" section.
  // -------------------------------------------------------------------

  /**
   * Compare the current principal against the last-seen one persisted in
   * ``meta:app`` (key ``mutations.principal``). On a mismatch — the
   * browser signed in as someone else since the last page load — clear
   * the whole queue (so nothing queued under the previous principal can
   * ever replay) and persist the new principal. Run first thing in
   * ``_wireLifecycle()``, fire-and-forget: the drain-guard in
   * ``_processRow()`` is the race backstop, so this must not block
   * wiring the rest of the lifecycle.
   *
   * The ``pwa.mutation.discarded`` ``reason`` distinguishes two mismatch
   * causes so the logs can tell them apart: ``'account_change'``
   * when a ``mutations.principal`` row already existed and genuinely
   * differs from the current principal, versus
   * ``'principal_uninitialised'`` when no such row existed yet (first
   * load after this ticket shipped, or a fresh DB) — any pre-existing,
   * principal-less row is untrustworthy and cleared on general
   * principle, not because an actual account change was observed.
   *
   * Entirely guarded/non-fatal — a failure here leaves the drain-guard
   * as the sole (still airtight, if less proactive) protection.
   *
   * @returns {Promise<void>}
   */
  async function _reconcilePrincipal() {
    try {
      if (typeof window.pwaDb !== 'object' || window.pwaDb.isResetRequired()) {
        return;
      }
      // SNOW-1262: the worker's discard notice and the week-old
      // acknowledgements first — independent of whether the principal
      // moved, and best effort.
      await _readNoticesAndPrune().catch(function () {});
      var current = _currentPrincipal();
      var stored = await window.pwaDb.get('meta:app', 'mutations.principal');
      var wasUninitialised = stored === undefined;
      var storedValue = wasUninitialised ? undefined : stored.value;
      if (!wasUninitialised && storedValue === current) {
        return;
      }
      var rows = (await window.pwaDb.getAll(STORE)) || [];
      if (rows.length > 0) {
        await clear();
        emitTelemetry('pwa.mutation.discarded', {
          count: rows.length,
          reason: wasUninitialised ? 'principal_uninitialised' : 'account_change',
        });
        // SNOW-1262: an account change always involves a page load, so this
        // is where the user hears that a route they drew offline went.
        _tellDiscarded(rows);
      }
      // SNOW-1760: the account that has gone takes its offline copies with
      // it, before the row that says it was here is written over.
      if (storedValue) await window.pwaForgetAccount?.(storedValue);
      await window.pwaDb.put('meta:app', { key: 'mutations.principal', value: current });
    } catch (_e) {
      // Non-fatal — see the docstring above.
    }
  }

  // -------------------------------------------------------------------
  // Lifecycle triggers — mirrors telemetry.js's _wireLifecycle, plus the
  // load drain at the end, which telemetry.js has no equivalent of (a
  // buffered event costs nothing by waiting; a queued mutation is work the
  // user believes they have done).
  // -------------------------------------------------------------------

  function _wireLifecycle() {
    // SNOW-462: fire-and-forget — must not block wiring the rest of the
    // lifecycle. The drain-guard in _processRow is the race backstop.
    // SNOW-860 keeps the handle so the load drain below can wait for it.
    var reconciled = _reconcilePrincipal().catch(() => {});
    try {
      window.addEventListener('online', () => {
        drain().catch(() => {});
      });
    } catch (_e) {
      // Non-fatal.
    }
    try {
      document.addEventListener('visibilitychange', () => {
        if (document.visibilityState === 'visible') {
          drain().catch(() => {});
        }
      });
    } catch (_e) {
      // Non-fatal.
    }
    try {
      setInterval(() => {
        if (document.visibilityState === 'visible') {
          drain().catch(() => {});
        }
      }, DRAIN_INTERVAL_MS);
    } catch (_e) {
      // Non-fatal.
    }
    try {
      // Best-effort drain as the tab tears down, and the only trigger that
      // runs regardless of visibility. Unlike telemetry.js's mirror of this
      // trigger there is no ``keepalive`` counterpart: a replay carries a
      // body and an Idempotency-Key, so a fetch cut short by the teardown
      // leaves the row queued for the next load or for the Background Sync
      // registration made at enqueue time, and the server deduplicates a
      // replay that did reach it.
      window.addEventListener('pagehide', () => {
        drain().catch(() => {});
      });
    } catch (_e) {
      // Non-fatal.
    }
    _wireToast();
    // Reflect any rows left over from a previous session/tab close.
    _updateBadge().catch(() => {});

    // SNOW-860: and TRY TO SEND THEM. Load was not a drain trigger, so a
    // row left over from a previous session was painted onto the badge
    // and then sat there: `online` fires only on an offline→online
    // transition and never for a tab that opened online, and
    // `visibilitychange` needs a tab switch, which left the 30s timer as
    // the first real attempt — a timer created fresh on every load, so
    // refreshing repeatedly restarted the only clock that would have
    // sent the row. The badge read "1 change queued" indefinitely while
    // nothing was ever tried.
    //
    // Chained onto the reconcile rather than fired beside it: a mismatched
    // principal clears the whole queue, and there is no point replaying
    // rows that are about to be discarded. `_processRow`'s drain-guard
    // would catch them anyway; this just avoids the pointless work.
    //
    // Safe to call unconditionally — `drain()` returns an already-resolved
    // promise when offline, when `window.pwaDb` is absent (this file loads
    // on admin pages too) or when a reset is required, and `_drainInFlight`
    // serialises it against every other trigger.
    reconciled.then(() => drain()).catch(() => {});
  }

  Object.defineProperty(window, 'pwaMutationQueue', {
    value: Object.freeze({
      enqueue,
      drain,
      markFailed,
      clear,
      // SNOW-1262 — additive.
      list,
      acknowledged,
      discard,
      principal: _currentPrincipal,
      // SNOW-1760: the banner, for a save this queue does not hold.
      announce: _revealToast,
    }),
    writable: false,
    configurable: false,
  });

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', _wireLifecycle);
  } else {
    _wireLifecycle();
  }
})();
